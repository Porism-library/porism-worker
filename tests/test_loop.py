from dataclasses import replace
from datetime import datetime, timedelta, timezone

import pytest

from theon import catalog, loop, skill, tesseract
from theon.catalog import Job, Scan
from theon.config import Config


@pytest.fixture(autouse=True)
def no_model_question(monkeypatch):
    """The loop asks the agent which model it runs: not in a test."""
    from theon import models
    monkeypatch.setattr(models, "running", lambda *a: None)


def job(n, lang="en", kind="survey"):
    return Job(job_id=f"book{n}/survey", kind=kind, issue=n, book_id=f"book{n}", title=f"Book {n}", language=lang,
               rights_basis="us-public-domain-by-age",
               scan=Scan(provider="internet-archive", provider_id=f"id{n}", fetch="auto", sha256=None))


@pytest.fixture
def only_english(monkeypatch):
    monkeypatch.setattr(tesseract, "installed", lambda: frozenset({"eng", "osd"}))


def test_precheck_names_the_missing_language(only_english):
    assert loop.precheck(job(1)) is None
    why = loop.precheck(job(2, "la"))
    assert "`lat`" in why and "language data" in why


def test_pick_skips_jobs_this_machine_cannot_do(only_english, tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    cannot = {}
    got = loop.pick(Config(), [job(4, "la"), job(5)], dry_run=True, cannot=cannot)
    assert got.job_id == "book5/survey" and "book4/survey" in cannot
    assert loop.pick(Config(), [job(4, "la"), job(5)], dry_run=True, skip={"book5/survey"}) is None


def test_a_failing_job_is_released_and_the_loop_goes_on(only_english, tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    jobs = [job(1), job(2), job(3)]
    released, ran = [], []
    monkeypatch.setattr(catalog, "list_jobs", lambda repo: [j for j in jobs if j.job_id not in done])
    monkeypatch.setattr(catalog, "claim", lambda repo, j: None)
    monkeypatch.setattr(catalog, "release", lambda repo, j, note: released.append((j.issue, note)))
    monkeypatch.setattr(loop, "renew_held", lambda *a, **k: None)
    monkeypatch.setattr(loop.gh, "login", lambda: "me")

    class Keeper:
        def __init__(self, *a): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
    monkeypatch.setattr(loop, "LeaseKeeper", Keeper)
    done = set()

    def fake_run(cfg, j, **kw):
        ran.append(j.issue)
        done.add(j.job_id)
        if j.issue == 1:
            raise skill.SkillError("Tesseract fails in `lat`: Failed loading language 'lat'\nTesseract says: ...")
        from theon.jobs.survey import Outcome
        return Outcome(False, "scan rejected")
    from theon.jobs import survey
    monkeypatch.setattr(survey, "run", fake_run)
    stops = iter([False, False, False, True])
    monkeypatch.setattr(loop.Stopper, "requested", property(lambda self: next(stops)))
    assert loop.run_loop(Config(), pacer=None) == 0
    assert ran == [1, 2, 3]
    assert released[0][0] == 1 and "Failed loading language 'lat'" in released[0][1]


def test_three_errors_in_a_row_stop_the_loop(only_english, tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    jobs = [job(n) for n in range(1, 6)]
    monkeypatch.setattr(catalog, "list_jobs", lambda repo: jobs)
    monkeypatch.setattr(loop, "do_job", lambda *a, **k: "error")
    assert loop.run_loop(Config(), pacer=None, dry_run=True) == 1


def test_skill_error_carries_tesseract_message(tmp_path, monkeypatch):
    script = tmp_path / "skill/scan-to-pretext/scripts"
    script.mkdir(parents=True)
    (script / "new-transcription.sh").write_text("echo 'reading it with Tesseract, language lat ...'; exit 1\n")
    monkeypatch.setenv("THEON_SKILL", str(tmp_path))
    monkeypatch.setattr(tesseract, "probe", lambda lang: "Failed loading language 'lat'\nCould not initialize tesseract.")
    with pytest.raises(skill.SkillError) as e:
        skill.new_transcription(Config(), tmp_path / "x.pdf", tmp_path / "p", "m", "lat")
    msg = str(e.value)
    assert msg.startswith("Tesseract fails in `lat`: Could not initialize tesseract.")
    assert "Failed loading language 'lat'" in msg and "reading it with Tesseract" in msg


def test_pick_follows_priority_across_kinds(only_english, tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    from theon.catalog import Job
    entry = job(1)                                                 # an unranked book: priority 0
    cited_scout = Job(job_id="scout/c", kind="scout", issue=64, book_id="", title="cited", language="",
                      rights_basis=None, scan=None, items=["c"], priority=1)
    plain_scout = Job(job_id="scout/p", kind="scout", issue=28, book_id="", title="plain", language="",
                      rights_basis=None, scan=None, items=["p"], priority=-1)
    assert loop.pick(Config(), [plain_scout, entry, cited_scout], dry_run=True).job_id == "scout/c"
    assert loop.pick(Config(), [plain_scout, entry], dry_run=True).job_id == "book1/survey"


def test_figures_wait_behind_transcription_of_equal_rank(only_english, tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    monkeypatch.setattr(loop, "pilot_allows", lambda *a: True)
    monkeypatch.setattr(loop.shutil, "which", lambda prog: "/usr/bin/" + prog)
    fig = job(1, kind="figures")
    fig.job_id = "book1/figures"
    entry = job(2, kind="survey")
    assert loop.pick(Config(), [fig, entry], dry_run=True).job_id == "book2/survey"
    fig.priority = 5                    # a ranked book's figures still beat an unranked book's work
    assert loop.pick(Config(), [fig, entry], dry_run=True).job_id == "book1/figures"


def test_precheck_figures_needs_node(only_english, monkeypatch):
    fig = job(1, kind="figures")
    monkeypatch.setattr(loop.shutil, "which", lambda prog: None if prog in ("node", "npm") else "/usr/bin/" + prog)
    assert "Node.js" in loop.precheck(fig)


def test_a_volunteer_who_is_not_a_reviewer_leaves_review_jobs_alone(only_english, tmp_path, monkeypatch):
    from theon import gh
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    monkeypatch.setattr(gh, "login", lambda: "volunteer")
    monkeypatch.setattr(loop, "pilot_allows", lambda *a, **k: True)
    monkeypatch.setattr(loop, "precheck", lambda j: None)
    review = job(7, kind="review")
    review.reviewers = ["znorwood2"]
    survey = job(8)
    cannot = {}
    got = loop.pick(Config(), [review, survey], dry_run=False, cannot=cannot)
    assert got.job_id == survey.job_id and "reviewers.yml" in cannot[review.job_id]
    review.reviewers = ["Volunteer"]
    assert loop.pick(Config(), [review], dry_run=False).job_id == review.job_id


def test_at_the_catalogs_claim_limit_the_loop_waits_instead_of_trying_every_job(only_english, tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    asked, slept = [], []

    def refuse(repo, j):
        asked.append(j.issue)
        raise catalog.ClaimLimit("already holds 3 jobs")
    monkeypatch.setattr(catalog, "list_jobs", lambda repo: [job(1), job(2)])
    monkeypatch.setattr(catalog, "claim", refuse)
    monkeypatch.setattr(loop, "renew_held", lambda *a, **k: None)
    monkeypatch.setattr(loop.gh, "login", lambda: "me")
    monkeypatch.setattr(loop.Stopper, "sleep", lambda self, s, every=None: slept.append(s))
    stops = iter([False, False, True])
    monkeypatch.setattr(loop.Stopper, "requested", property(lambda self: next(stops)))
    assert loop.run_loop(Config(), pacer=None) == 0
    assert asked == [1, 1] and slept == [3600, 3600]     # the same job again, an hour later


def test_a_maintainers_own_review_job_is_taken_only_once_it_is_left_over(only_english, tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    monkeypatch.setattr(loop.gh, "login", lambda: "me")
    monkeypatch.setattr(loop, "finishes_own", lambda cfg, j: True)
    monkeypatch.setattr(loop, "precheck", lambda j: None)
    cfg = Config()
    cfg.finish = True

    def review(hours, by="me"):
        opened = datetime.now(timezone.utc) - timedelta(hours=hours)
        return replace(job(1, kind="review"), job_id="book1/ch1/review", entry_id="ch1", transcribed_by=by,
                       opened=opened.strftime("%Y-%m-%dT%H:%M:%SZ"))
    assert loop.pick(cfg, [review(2)], dry_run=False) is None
    assert loop.pick(cfg, [review(2, by="ann")], dry_run=False)
    assert loop.pick(cfg, [review(13)], dry_run=False)
    # A worker on this machine is still at the entry.
    lock = loop.JobLock(cfg, replace(job(1), job_id="book1/ch1"))
    assert lock.acquire()
    assert loop.pick(cfg, [review(13)], dry_run=False) is None


def test_the_pilot_is_the_article_the_catalog_ranks_highest(tmp_path, monkeypatch):
    from theon.jobs import entry, finish
    monkeypatch.setattr(entry, "book_repo", lambda cfg, job: "porism-library/pilot-test")
    monkeypatch.setattr(finish, "entry_prs", lambda repo: [])
    monkeypatch.setattr(loop, "_pilot_cache", {})
    record = {"contents": [{"id": e, "kind": "article"} for e in ("a", "b", "c")]}
    jobs = [replace(job(n, kind="entry"), book_id="v", entry_id=e, record=record) for n, e in enumerate(("a", "b", "c"))]
    allowed = lambda js: [j.entry_id for j in js if loop.pilot_allows(Config(), j, js, None)]
    assert allowed(jobs) == ["a"]
    assert allowed([jobs[0], replace(jobs[1], priority=990), jobs[2]]) == ["b"]


def test_a_job_that_keeps_failing_is_left_for_a_person(only_english, tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    cannot = {}
    got = loop.pick(Config(), [replace(job(4), keeps_failing="only 37%"), job(5)], dry_run=True, cannot=cannot)
    assert got.job_id == "book5/survey" and "3 times in a row" in cannot["book4/survey"]


def test_jobs_skipped_for_the_same_reason_are_told_in_one_line(capsys):
    told = set()
    many = {f"b{n}/ch1": f"it may cost ${n}.50, more than the budget of $5 allows" for n in range(10, 50)}
    loop.tell_skipped({**many, "x/survey": "no jing"}, told)
    out = capsys.readouterr().out.splitlines()
    assert len(out) == 2 and "skipping 40 jobs, such as b10/ch1" in out[0] and "x/survey: no jing" in out[1]
    loop.tell_skipped(many, told)
    assert capsys.readouterr().out == ""


def test_an_error_while_finishing_is_told_on_the_pull_request(tmp_path, monkeypatch):
    from theon import gh
    from theon.jobs import finish
    monkeypatch.setenv("THEON_STATE", str(tmp_path))

    def crash(*a, **kw):
        raise ValueError("/Users/someone/private")
    said = []
    monkeypatch.setattr(finish, "run_survey", crash)
    monkeypatch.setattr(gh, "comment", lambda repo, n, body: said.append((repo, n, body)))
    cfg = Config()
    loop.finish_survey(cfg, job(1), "https://github.com/o/catalog/pull/7")
    assert [s[:2] for s in said] == [("o/catalog", 7)]
    assert "ValueError" in said[0][2] and "someone" not in said[0][2]
    assert "someone" in next(cfg.logs.glob("*-unfinished--catalog-7.txt")).read_text()
    monkeypatch.setattr(gh, "comment", crash)
    loop.finish_survey(cfg, job(1), "https://github.com/o/catalog/pull/7")       # no error gets out
