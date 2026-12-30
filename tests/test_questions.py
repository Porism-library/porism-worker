import copy
import sys

import pytest

from theon import corrections, questions as q, readings, tools
from theon.jobs import finish, fix
from theon.record import dumps
from theon.sources.links import ScanLinks

LINKS = ScanLinks("internet-archive", "x", 20, 20)
ENTRY = """<chapter xml:id="ch1">
<!-- page 3 (PDF 9) -->
<p>Six numbers such that<!-- READING 1 -->
<me>q = v_1</me> and more.</p>
<!-- page 4 (PDF 10) -->
<p>The end of it.</p>
</chapter>
"""
CARD = {"ask": "Is it a 1 or a 4?", "place": "§ 1, first display", "after": "numbers such that", "box": [60, 80, 200, 40],
        "marks": [[100, 90, 10, 20]], "compare": [{"pdf_page": 1, "box": [60, 80, 90, 40], "shows": "certainly 1", "place": "p. 1"},
                                                  {"pdf_page": 99, "box": [1, 1, 9, 9]}, {"pdf_page": 1, "box": "no"}],
        "ours": "$v_1$", "choices": ["A 1. The text stays.", "A 4. The text changes to $v_4$."], "suggest": "a", "why": "The foot."}


def question(**kw):
    return {"pdf_page": 9, "where": "(1)", "severity": "meaning", "verdict": "question", "note": "1 or 4",
            "reading": 1, "reader_note": "Blotted.", "card": copy.deepcopy(CARD), **kw}


def test_a_question_has_signposts_letters_and_a_place_for_its_picture():
    ds = [question()]
    q.number(ds, ENTRY)
    text = q.body(ds, "#5", LINKS, eid="ch1", pages=20, command="theon questions b ch1", drawn={1})
    assert "### 1. Is it a 1 or a 4?" in text
    assert ("**Printed page 3**, § 1, first display, after “numbers such that”, "
            "[page 9 of 20 of the scan](https://archive.org/details/x/page/n8). " + q.MEANING) in text
    assert "<!-- picture ch1-q1 -->" in text and "theon questions" not in text
    assert "**1B** A 4. The text changes to $`v_4`$.\n**1C** I can't tell from this." in text
    assert "**The AI suggests 1A.** The foot." in text
    # Without pictures that may be published, the command that draws them stands there.
    bare = q.body(ds, "#5", LINKS, eid="ch1", pages=20, command="theon questions b ch1")
    assert "`theon questions b ch1` draws" in bare and "<!-- picture" not in bare


def test_a_question_without_a_card_still_has_its_words():
    ds = [question(card=None, note="1 or 4 @ann <b>")]
    text = q.body(ds, "#5", LINKS, eid="ch1")
    assert "### 1. (1)" in text and "1 or 4 &#64;ann &lt;b>" in text and "1A**" not in text
    assert q.picture(ds[0]) is None and q.choices(question(card={"choices": ["only one"]})) == []


def test_letters_are_spelled_out_for_the_fix_job():
    ds = [question(), question()]
    text = q.body(ds, "#5", LINKS, eid="ch1")
    assert q.chosen(text, "1a, 2B. The rest I'd leave") == ["1A: A 1. The text stays.", "2B: A 4. The text changes to $`v_4`$."]
    assert q.chosen(text, "9A is a printed 1 and page 12 agrees") == []
    r = fix.Request(3, "T", text, [("ann", "2B")], True)
    assert "- 2B: A 4. The text changes" in fix.requests_md([r]) and r.pages == {9}


def test_doubts_go_where_they_belong(monkeypatch):
    issues = {}

    def api(path, method="GET", body=None):
        if method == "POST":
            n = len(issues) + 1
            issues[n] = {"number": n, "html_url": f"https://github.com/o/r/issues/{n}", "title": body["title"], "body": body["body"],
                         "labels": body["labels"]}
            return issues[n]
        n = int(path.rsplit("/", 1)[1])
        issues[n].update(body or {})
        return issues[n]
    monkeypatch.setattr(q.gh, "api", api)
    monkeypatch.setattr(q.gh, "api_all", lambda path: [i for i in issues.values() if path.endswith("labels=" + i["labels"][0])])
    ds = [question(), question(about="rule", rule="Raised decimal point"), question(note="Possible mathematical error: false for 0")]
    q.number(ds, ENTRY)
    urls = finish.put_questions("o/r", "ch1", "#5", ds, LINKS, pages=20, command="c", drawn={1, 2})
    assert len(urls) == 3 and [d["asked"][-1] for d in ds] == ["1", "2", "3"]
    assert issues[2]["title"] == q.RULES_TITLE and issues[3]["labels"] == ["mathematics"]
    # Another entry with the same rule adds a line, once; a new rule becomes question 2.
    more = [question(about="rule", rule="raised decimal-point"), question(about="rule", rule="long s")]
    q.number(more, ENTRY)
    for _ in range(2):
        q.ask_rules("o/r", "#6", more, LINKS, eid="ch2", pages=20)
    body = issues[2]["body"]
    assert body.count("Also in #6") == 1 and body.count("\n### ") == 2 and "### 2. " in body and body.count(q.FOOTER) == 1
    # A picture is shown from the commit that holds it.
    q.show_pictures("o/r", urls[1], "abc", "ch1", [1, 2])
    assert "raw.githubusercontent.com/o/r/abc/transcription/review/pictures/ch1-q2.jpg" in issues[2]["body"]
    # Where pictures are not let through, there is a link.
    issues[2]["body"] = body
    monkeypatch.setattr(q.gh, "api", lambda path, m="GET", b=None: api(path, m, b and {"body": b["body"].replace("<img", "&lt;img")}))
    q.show_pictures("o/r", urls[1], "abc", "ch1", [1, 2])
    assert "](https://github.com/o/r/blob/abc/transcription/review/pictures/ch1-q2.jpg)" in issues[2]["body"]
    # Each note in the text links to its own issue.
    out, made = readings.with_notes(ENTRY, "ch1", [{**ds[2]}], "u")
    assert made == [1] and "issues/3" in out


def look(tmp_path, change, decisions, valid=lambda t: True):
    work = tmp_path / "book"
    entry = work / "source" / "entries" / "ch1.ptx"
    entry.parent.mkdir(parents=True, exist_ok=True)
    rdir = work / "transcription" / "review" / "ch1"
    rdir.mkdir(parents=True, exist_ok=True)

    def run(prompt):
        assert "ENTRY" not in prompt and "PHOTO_NOTE" not in prompt
        text, ds = change(entry.read_text(), copy.deepcopy(decisions))
        entry.write_text(text)
        (rdir / "resolution.yml").write_text(dumps({"entry": "ch1", "decisions": ds}))
        return True
    return finish.last_look(work, "ch1", ENTRY, decisions, run, valid, photos=[9], log=lambda *_: None)


def test_the_last_look_settles_or_writes_cards(tmp_path):
    ds = [{"pdf_page": 9, "verdict": "fixed", "note": "x"}, question(card=None), question(card=None, pdf_page=10, reading=2)]

    def change(text, d):
        d[0]["note"] = "not mine to change"
        d[1].update(verdict="fixed", note="a 4")
        d[2]["card"] = CARD
        return text.replace("v_1", "v_4").replace("<!-- READING 1 -->", ""), d
    text, out = look(tmp_path, change, ds)
    assert "v_4" in text and [d["verdict"] for d in out] == ["fixed", "fixed", "question"]
    assert out[0]["note"] == "x" and out[2]["card"]["ask"]
    # A correction that breaks the book is dropped; the cards are kept.
    text, out = look(tmp_path, change, ds, valid=lambda t: False)
    assert text == ENTRY and [d["verdict"] for d in out] == ["fixed", "question", "question"] and out[2]["card"]


def test_the_last_look_may_not_edit_elsewhere(tmp_path):
    ds = [question(card=None)]
    text, out = look(tmp_path, lambda t, d: (t.replace("The end", "An end"), d), ds)
    assert text == ENTRY
    text, out = look(tmp_path, lambda t, d: (t, []), ds)
    assert out is ds


def test_a_slip_the_worker_cannot_mark_is_not_a_question():
    text = '<p>Jounal<!-- CORRECTED 1 --></p>'
    d = {"verdict": "misprint", "correction": 1, "pdf_page": 9, "severity": "minor", "printed": "Jounal", "corrected": "Journal",
         "prints": '"Jounal"', "means": '"Journal"', "note": "n"}
    out = corrections.settle(text, "b", [d], lambda t: "<fn" not in t, lambda asked: [], log=lambda *_: None)
    assert out == "<p>Jounal</p>" and d["verdict"] == corrections.AS_PRINTED
    said = finish.comment_md("b", [], [d], True, LINKS, "")
    assert "stay as printed" in said and "0 left as questions" in said


def test_pictures_are_drawn_from_the_scan(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    for n in range(20):
        doc.new_page(width=340, height=570).insert_text((40, 50), f"q = v_1 on page {n + 1}", fontsize=12)
    doc.save(tmp_path / "scan.pdf")
    ds = [question()]
    q.number(ds, ENTRY)
    card = q.drawing(ds[0], LINKS, 20)
    assert card["side"] == ["Printed page 3", "§ 1, first display", "after “numbers such that”", "Page 9 of 20 of the scan"]
    assert len(card["compare"]) == 1 and q.pages_of([card]) == {1, 9}
    got = tools.question_pictures(sys.executable, tmp_path / "scan.pdf", [
        {"out": str(tmp_path / "q.jpg"), "cards": [card]},
        {"out": str(tmp_path / "s.png"), "cards": [q.drawing(ds[0], LINKS, 20, alone=True)], "title": "T"}], tmp_path / "spec.json")
    assert len(got) == 2
    small, sheet = (pymupdf.Pixmap(g) for g in got)
    assert small.width == 1840 and 400 < small.height < sheet.height < 2000


def test_pictures_wait_for_the_books_check(tmp_path):
    assert not finish.takes_pictures(tmp_path)
    check = tmp_path / ".github" / "scripts" / "check_pr.py"
    check.parent.mkdir(parents=True)
    check.write_text('f"transcription/review/pictures/{eid}-q*.jpg"')
    assert finish.takes_pictures(tmp_path)


def test_the_command_draws_the_open_questions(tmp_path, monkeypatch, capsys):
    pymupdf = pytest.importorskip("pymupdf")
    from types import SimpleNamespace
    from theon import catalog, cli, gh, skill
    from theon.config import Config
    from theon.jobs import entry, review
    from theon.sources import fetch
    doc = pymupdf.open()
    for n in range(20):
        doc.new_page(width=340, height=570).insert_text((40, 50), f"q = v_1 on page {n + 1}")
    doc.save(tmp_path / "scan.pdf")
    # A scan whose images may not be published: HathiTrust's, made by Google.
    scan = catalog.Scan("hathitrust", "mdp.1", "manual", None, None, ())
    job = catalog.Job("b/ch1/review", "review", 0, "b", "B", "en", None, scan, {"contents": [{"id": "ch1"}, {"id": "ch2"}]}, entry_id="")
    asked = question()
    q.number([asked], ENTRY)
    files = {"survey.yml": "pdf_pages: 20\n", "transcription/review/ch1.yml": dumps({"decisions": [asked]}),
             "transcription/review/ch2.yml": "decisions: []\n"}
    monkeypatch.setattr(review, "job_for", lambda *a: job)
    monkeypatch.setattr(entry, "book_repo", lambda *a: "o/b")
    monkeypatch.setattr(gh, "api", lambda path: [{"name": "ch1.yml"}, {"name": "ch1-fix-3.yml"}, {"name": "ch2.yml"}])
    monkeypatch.setattr(catalog, "read_file", lambda repo, path, ref=None: files[path])
    monkeypatch.setattr(fetch, "get", lambda cfg, s: tmp_path / "scan.pdf")
    monkeypatch.setattr(skill, "ensure", lambda cfg, **kw: None)
    monkeypatch.setattr(skill, "python", lambda cfg: sys.executable)
    args = SimpleNamespace(book="b", entry=None, out=str(tmp_path / "out"))
    assert cli.questions_cmd(Config(state=tmp_path / "state"), args) == 0
    assert (tmp_path / "out" / "ch1.png").exists() and not (tmp_path / "out" / "ch2.png").exists()
    assert "ch1.png" in capsys.readouterr().out
