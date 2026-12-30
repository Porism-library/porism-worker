import dataclasses
import urllib.error

from theon.jobs.scout import judge, order_record, record_id
from theon.record import dumps

SUMMARY = {"ia_id": "cu31924086163726", "date": "1897", "contributor": "Cornell University Library", "oclc": None}
MSC = {"20", "01"}


def item(**kw):
    it = {"ia_id": "cu31924086163726", "decision": "propose", "reason": "Dated 1897 on the title page (PDF p. 7).",
          "type": "book", "title": "Theory of Groups of Finite Order", "authors": ["W. Burnside"],
          "published": {"year": 1897, "place": "Cambridge", "publisher": "Cambridge University Press"},
          "language": "en", "subjects": ["20", "99"], "title_page": 7, "imprint_page": 8,
          "dates_seen": [{"year": 1897, "pdf_page": 7, "of": "publication"},
                         {"year": 1952, "pdf_page": 2, "of": "stamp"}]}
    it.update(kw)
    return it


def j(it, taken=None):
    return judge(it, SUMMARY, set(), taken if taken is not None else set(), MSC, "a" * 64, 420, "porism-worker test")


def test_proposal_becomes_a_record():
    d = j(item())
    assert d.propose and d.record_id == "burnside-theory-groups-finite-1897"
    r = d.record
    assert r["status"] == "scan-ready" and r["subjects"] == ["20"]
    assert r["scans"][0] == {"provider": "internet-archive", "provider_id": "cu31924086163726", "sha256": "a" * 64,
                             "pages": 420, "note": "Cornell University Library copy."}
    text = dumps(order_record(r))
    assert 'title: "Theory of Groups of Finite Order"' in text and "published: {year: 1897" in text


def test_later_reprint_is_turned_back_even_if_proposed():
    d = j(item(dates_seen=[{"year": 1897, "pdf_page": 7, "of": "publication"},
                           {"year": 1955, "pdf_page": 8, "of": "reprint"}]))
    assert not d.propose and "reprint date 1955" in d.reason


def test_library_stamp_after_1930_is_ignored():
    assert j(item()).propose


def test_published_after_cutoff(monkeypatch):
    monkeypatch.setenv("PORISM_YEAR", "2026")
    d = j(item(published={"year": 1931}))
    assert not d.propose and "published 1931" in d.reason


def test_cutoff_rolls_forward(monkeypatch):
    monkeypatch.setenv("PORISM_YEAR", "2027")
    assert j(item(published={"year": 1931}, dates_seen=[])).propose
    monkeypatch.setenv("PORISM_YEAR", "2026")
    assert not j(item(published={"year": 1931}, dates_seen=[])).propose


def test_cutoff_by_date():
    import datetime as dt
    from theon.config import public_domain_cutoff
    assert public_domain_cutoff(dt.date(2026, 12, 31)) == 1931 and public_domain_cutoff(dt.date(2027, 1, 1)) == 1932


def test_missing_facts():
    d = j(item(authors=[], title_page=None, language="English"))
    assert not d.propose
    assert "no author" in d.reason and "title page" in d.reason and "ISO 639-1" in d.reason


def test_rejection_keeps_the_scouts_reason():
    d = j({"ia_id": "x", "decision": "reject", "reason": "a school arithmetic primer"})
    assert not d.propose and d.reason == "a school arithmetic primer"


def test_ids_unique_and_ascii():
    taken = {"burnside-theory-groups-finite-1897"}
    assert record_id(["W. Burnside"], "Theory of Groups of Finite Order", 1897, taken) == "burnside-theory-groups-finite-1897-2"
    assert record_id(["Richard Dedekind"], "Stetigkeit und irrationale Zahlen", 1872, set()) == "dedekind-stetigkeit-irrationale-zahlen-1872"
    assert record_id(["H. Lebesgue"], "Leçons sur l'intégration", 1904, set()) == "lebesgue-lecons-integration-1904"
    # two authors in the title page's order; three or more by the first
    assert record_id(["E. T. Whittaker", "G. N. Watson"], "A Course of Modern Analysis", 1915, set()) == "whittaker-watson-course-modern-analysis-1915"
    assert record_id(["D. Smith", "C. Jones", "B. Brown"], "Theory of Sets", 1899, set()) == "smith-et-al-theory-sets-1899"
    assert record_id(["A. N. Whitehead", "Bertrand Russell"], "Principia Mathematica, Volume III", 1927, set(), 3) == "whitehead-russell-principia-mathematica-v3-1927"


def test_ia_year_mismatch_is_a_warning():
    d = judge(item(), {**SUMMARY, "date": "1911"}, set(), set(), MSC, "a" * 64, 420, "t")
    assert d.propose and any("1911" in w for w in d.warnings)


def test_evidence_names_where_the_year_was_read():
    d = j(item(dates_seen=[{"year": 1897, "pdf_page": 8, "of": "copyright"}]))
    assert "Dated 1897 in the scan (copyright notice on PDF p. 8; title page on PDF p. 7" in d.record["rights"]["evidence"]


def journal(**kw):
    base = dict(type="journal-volume", title="Mathematische Annalen", authors=[],
                periodical={"title": "Mathematische Annalen", "volume": 69},
                published={"year": 1910, "place": "Leipzig", "publisher": "B. G. Teubner"},
                dates_seen=[{"year": 1910, "pdf_page": 1, "of": "publication"}])
    base.update(kw)
    return item(**base)


def test_journal_volume_gets_periodical_and_journal_id():
    d = j(journal(series="69. Band"))
    assert d.propose and d.record_id == "mathematische-annalen-1910-v69"
    assert d.record["periodical"] == {"title": "Mathematische Annalen", "volume": "69"}
    assert "series" not in d.record


def test_journal_issue_and_small_words_kept_in_id():
    d = j(journal(periodical={"title": "Annalen der Physik", "series": "4", "volume": "17", "issue": "5"}))
    assert d.record_id == "annalen-der-physik-1910-v17-5"


def test_journal_title_gives_series_volume_and_issue_in_english():
    def title(**p):
        return j(journal(title="as the scout wrote it", periodical={"title": "Mathematische Annalen", **p})).record["title"]
    assert title(volume="69") == "Mathematische Annalen, Volume 69"
    assert title(volume="77", issue="3") == "Mathematische Annalen, Volume 77, Number 3"
    assert title(volume="79", issue="1-2") == "Mathematische Annalen, Volume 79, Numbers 1 and 2"
    assert title(volume="80", issue="2-4") == "Mathematische Annalen, Volume 80, Numbers 2 to 4"
    assert title(title="Annals of Mathematics", series="2", volume="14") == "Annals of Mathematics, Second Series, Volume 14"
    assert title(title="Journal", series="B", volume="3") == "Journal, Series B, Volume 3"
    assert title(volume="1910") == "Mathematische Annalen, 1910"      # named by its year


def test_journal_volume_without_periodical_is_turned_back():
    for p in (None, {"title": "Mathematische Annalen"}, {"volume": "69"}):
        d = j(journal(periodical=p))
        assert not d.propose and "no periodical" in d.reason


def test_a_scout_gets_the_skill_before_it_uses_its_python(tmp_path, monkeypatch):
    """A scout can be the first job after the skill's pin moves, when that version is not here yet."""
    import pytest
    from theon import skill
    from theon.catalog import Job
    from theon.config import Config
    from theon.jobs import scout

    class Reached(Exception):
        pass

    cfg = Config(state=tmp_path, skill_override=None)
    with pytest.raises(skill.SkillError, match="theon setup"):      # says what is missing
        skill.python(cfg)

    def check_out(repo, commit, dest):
        there = cfg.skill / "scripts"
        there.mkdir(parents=True)
        (cfg.skill / "SKILL.md").write_text("")
        (there / "pretext-location.sh").write_text("PRETEXT_PYTHON=/its/python3\n")
    monkeypatch.setattr(skill, "_check_out", check_out)

    def read_file(*a):
        assert skill.python(cfg) == "/its/python3"
        raise Reached
    monkeypatch.setattr(scout, "read_file", read_file)
    with pytest.raises(Reached):
        scout.run(cfg, Job("scout/a", "scout", 1, "", "t", "", None, None, items=["a"]))


def scout_run(monkeypatch, tmp_path, failures):
    """Run a scout over items `a` and `b` whose downloads fail as `failures` says ({item: [errors in turn]});
    the other steps are stand-ins.  Returns the outcome, the waits and the resulting folder."""
    import types
    from pathlib import Path
    from theon.catalog import Job
    from theon.config import Config
    from theon.jobs import scout

    files = {"backlog.csv": "ia_id,title,status,record,note\na,A,new,,\nb,B,new,,\n", "msc.yml": "{}"}
    left, waits = {k: list(v) for k, v in failures.items()}, []

    def get(cfg, scan):
        if left.get(scan.provider_id):
            raise left[scan.provider_id].pop(0)
        return Path("x.pdf")

    def excerpt(cfg, pdf, out):
        out.mkdir(parents=True)
        return 9

    def reader(prompt, work, logfile, **kw):
        ids = prompt.rsplit(": ", 1)[1].rstrip(".").split(", ")
        (work / "scout.yml").write_text("items:\n" + "".join(f"- {{ia_id: {i}, decision: reject, reason: too new}}\n" for i in ids))
        return AgentStandIn(log=logfile)
    monkeypatch.setattr(scout.skill, "ensure", lambda *a, **k: None)
    monkeypatch.setattr(scout, "read_file", lambda repo, path: files[path])
    monkeypatch.setattr(scout.gh, "api", lambda *a: [])
    monkeypatch.setattr(scout.ia_check, "metadata", lambda i: {})
    monkeypatch.setattr(scout.ia_check, "check", lambda meta, i: (None, {"ia_id": i}))
    monkeypatch.setattr(scout.fetch, "get", get)
    monkeypatch.setattr(scout.fetch, "scan_info", lambda *a: {"sha256": "0"})
    monkeypatch.setattr(scout, "excerpt", excerpt)
    monkeypatch.setattr(scout.agent, "run", reader)
    monkeypatch.setattr(scout, "time", types.SimpleNamespace(sleep=waits.append))
    cfg = Config(state=tmp_path)
    cfg.ensure()
    job = Job("scout/a", "scout", 1, "", "t", "", None, None, items=["a", "b"])
    return scout.run(cfg, job, dry_run=True), waits, cfg.work / job.slug / "result"


@dataclasses.dataclass
class AgentStandIn:
    log: object
    ok: bool = True
    turns: int = 1
    seconds: float = 1
    cost_usd: float | None = 0.0
    usage: dict | None = None
    agent: str = "Claude Code"
    model: str | None = None
    rate_limit_events: list | None = None


def http_error(code):
    return urllib.error.HTTPError("https://archive.org/x", code, "no", {}, None)


def test_a_passing_failure_is_tried_again(monkeypatch, tmp_path):
    out, waits, _ = scout_run(monkeypatch, tmp_path, {"a": [http_error(500)]})
    assert waits == [10] and [d.reason for d in out.decisions] == ["too new", "too new"]


def test_a_scan_the_archive_cannot_send_now_is_left_for_later(monkeypatch, tmp_path):
    from theon.sources.fetch import DownloadCut
    out, _, result = scout_run(monkeypatch, tmp_path, {"a": [http_error(502), TimeoutError("timed out"), DownloadCut("cut")]})
    assert out.ok and out.message.startswith("dry run: 0 proposed, 1 turned back, 1 left for later")
    assert (result / "backlog.csv").read_text().splitlines()[1:] == ["a,A,new,,", "b,B,rejected,,too new"]
    body = (result / "PR.md").read_text()
    assert "Left for a later scout" in body and body.index("details/b") < body.index("Left for") < body.index("details/a")


def test_a_scan_that_is_not_there_is_turned_back_at_once(monkeypatch, tmp_path):
    from theon.sources.fetch import ScanUnavailable
    out, waits, _ = scout_run(monkeypatch, tmp_path, {"a": [http_error(404)], "b": [ScanUnavailable("b has no PDF")]})
    assert waits == [] and not any(d.later or d.propose for d in out.decisions)


def test_nothing_is_handed_in_when_the_archive_is_down(monkeypatch, tmp_path):
    out, _, result = scout_run(monkeypatch, tmp_path, {i: [http_error(503)] * 3 for i in "ab"})
    assert not out.ok and "nothing is decided" in out.message and not result.exists()


HEATH = {"id": "euclid-thirteen-books-euclid-1908", "type": "book", "title": "The thirteen books of Euclid's Elements",
         "subtitle": "Translated from the text of Heiberg. Volume III: Books X–XIII and appendix",
         "published": {"year": 1908}, "identifiers": {"oclc": "1147517"}, "scans": [{"provider_id": "thirteenbookseu03heibgoog"}]}


def euclid(subtitle, records, **kw):
    it = item(title="The Thirteen Books of Euclid's Elements", subtitle=subtitle, authors=["Euclid", "T. L. Heath"],
              published={"year": 1908}, dates_seen=[], **kw)
    return judge(it, {**SUMMARY, "date": "1908", "oclc": "1147517"}, set(), {r["id"] for r in records}, MSC, "a" * 64, 575,
                 "test", records)


def test_a_volume_the_catalog_has_from_another_scan_is_turned_back():
    d = euclid("Volume III: Books X-XIII and appendix", [HEATH])
    assert not d.propose and "already has this volume" in d.reason and HEATH["id"] in d.reason


def test_another_volume_of_the_set_is_proposed():
    d = euclid("Volume I: Introduction and Books I, II", [HEATH])
    assert d.propose and d.warnings == []
    d = euclid("Volume I", [{**HEATH, "title": "The Thirteen Books of Euclid's Elements, Volume II", "subtitle": None}])
    assert d.propose and d.warnings == []


def test_a_volume_that_may_be_the_same_is_noted():
    d = euclid("Translated from the text of Heiberg", [HEATH])       # names no volume
    assert d.propose and "may be the same volume" in d.warnings[0]
    d = euclid("Volume III", [{**HEATH, "scans": []}])
    assert d.propose and "no scan yet" in d.warnings[0]


def test_journal_volumes_are_told_apart_by_volume_and_issue():
    from theon.jobs.scout import compare
    def vol(**p):
        return {"id": "x", "type": "journal-volume", "title": "t", "published": {"year": 1910}, "scans": [{}],
                "periodical": {"title": "Mathematische Annalen", **p}}
    assert compare(vol(volume="69"), [vol(volume="69")])[0] == "x"
    assert compare(vol(volume="69"), [vol(volume="68")]) == (None, [])
    assert compare(vol(volume="69"), [vol(volume="69", issue="3")]) == (None, [])
