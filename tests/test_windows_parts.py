import json
import re
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

from theon import windows as w
from theon.jobs import entry

FULL = """<?xml version="1.0" encoding="UTF-8"?>
<chapter xml:id="ch1"><title>Scales</title>
<!-- page 1 (PDF 11) -->
<!-- Original: § 1 -->
<section xml:id="ch1-sec-1"><title/>
<p>The notions of greatness or smallness when applied to functions require careful definition before anything is proved about them.</p>
<!-- page 2 (PDF 12) -->
<p>Consider therefore increasing functions which tend to infinity together with their argument, as in § 2<!-- XREF: ch1, § 2 -->.</p>
@@
<!-- page 3 (PDF 13) -->
<p>Several consequences follow: together functions before which argument tend their careful requires proved definition nothing smallness about.</p>
</section>
<!-- Original: § 2 -->
<section xml:id="ch1-sec-2"><title/>
<!-- page 4 (PDF 14) -->
<p>Logarithms increase slower than every positive power, however small that power might reasonably have been taken.</p>
</section>
</chapter>
"""
PLAN = [(11, 12), (13, 14)]
A, B = FULL.split("@@\n")
PAGES = [""] * 10 + [w.strip_tags(x) for x in re.split(r"<!-- page [234] ", FULL.replace("@@", ""))]


def check(*parts, **kw):
    return w.check_part(list(parts), PLAN, PAGES, **kw)


def test_plan():
    assert w.plan(1, 11, 8) == [(1, 11)] and w.plan(5, 100, 0) == [(5, 100)]
    got = w.plan(21, 50, 8)
    assert got[0][0] == 21 and got[-1][1] == 50 and len(got) == 4
    assert all(b + 1 == c for (_, b), (c, _) in zip(got, got[1:])) and all(6 <= b - a + 1 <= 9 for a, b in got)


def test_parts_join_to_the_entry_they_were_cut_from():
    assert w.join([A, B]) == FULL.replace("@@\n", "")
    assert check(A).clean and check(A, B).clean, (check(A), check(A, B))
    # Joined halfway, what is open is closed, so the book can be validated.
    assert w.join([A]).endswith("</section>\n</chapter>\n")


def test_what_the_next_session_is_told():
    s = w.state([A], PLAN, 2)
    assert s["open_elements"] == ["chapter ch1", "section ch1-sec-1"] and s["pages_begun"] == [11, 12]
    assert s["ids_used"] == ["ch1", "ch1-sec-1 (§ 1)"] and "Consider therefore" in s["text_before"]
    text = w.prompt_text("ch1", PLAN, 2, 3)
    assert "part 2 of 2" in text and "parts/part-2.ptx" in text and "number 3" in text and "PDF 13-14" in text
    assert not re.search(r"\b(ENTRY|PARTS?|START|END|NEXTFIGURE|FIRST-LAST)\b", text)


def test_bad_joins_are_caught():
    assert "does not fit" in check(A, B.replace("</section>\n<!-- Orig", "</subsection>\n<!-- Orig", 1)).errors[0]
    assert "used twice" in " ".join(check(A, B.replace("ch1-sec-2", "ch1-sec-1")).errors)
    assert "already has" in " ".join(check(A, "<!-- page 2 (PDF 12) -->\n" + B).errors)
    assert "stops inside <p>" in " ".join(check(A.rstrip().removesuffix("</p>")).errors)
    assert "closes the root" in " ".join(check(A + "</section></chapter>").errors)
    assert "open" in check(A, B.replace("</chapter>", "")).errors[0]
    assert "no page comment for PDF 14" in check(A, B.replace("<!-- page 4 (PDF 14) -->", "")).doubts[0]


def test_text_twice_or_missing_at_the_join_is_caught():
    again = re.search(r"<p>Consider.*?</p>", A, re.S).group(0)
    assert "already ends with" in check(A, again + B).doubts[0]
    gone = re.sub(r"<p>Several.*?</p>", "", B)
    assert "neither part has" in check(A, gone).doubts[0] and "several consequences" in check(A, gone).doubts[0]
    assert "neither part has" in check(A.replace(again, "<p/>"), B).doubts[0]


def workspace(tmp_path):
    work = tmp_path / "book"
    (work / "source" / "entries").mkdir(parents=True)
    (work / "transcription" / "entries" / "ch1" / "parts").mkdir(parents=True)
    return work


def test_the_agents_validate_joins_the_parts_first(tmp_path):
    work = workspace(tmp_path)
    w.part_path(work, "ch1", 1).write_text(A)
    subprocess.run([sys.executable, "-m", "theon.windows", "ch1"], cwd=work, check=True)
    assert (work / "source/entries/ch1.ptx").read_text() == w.join([A])
    w.part_path(work, "ch1", 2).write_text("</p>")
    bad = subprocess.run([sys.executable, "-m", "theon.windows", "ch1"], cwd=work, capture_output=True, text=True)
    assert bad.returncode != 0 and "do not join" in bad.stderr


def drive(work, answers):
    """run_windows with sessions that write the given texts; what was asked of each."""
    asked = []
    todo = list(answers)

    def session(told, tag, writable):
        asked.append((tag, told, writable))
        text = todo.pop(0)
        k = int(re.match(r"part(\d+)", tag).group(1))
        if text is not None:
            w.part_path(work, "ch1", k).write_text(text)
            (work / f"transcription/entries/ch1/notes-{k}.md").write_text(f"notes of {k}")
        return SimpleNamespace(ok=True, text="cannot")
    told_window = []
    ok, notes = entry.run_windows(None, SimpleNamespace(entry_id="ch1"), work, PLAN, session, instructions="DO IT",
                                  set_window=told_window.append, page_texts=PAGES,
                                  progress=work / "transcription/entries/ch1/parts/progress.json", log=lambda *_: None)
    return ok, notes, asked, told_window


def test_the_parts_are_run_joined_and_linked(tmp_path):
    work = workspace(tmp_path)
    twice = B.replace("ch1-sec-2", "ch1-sec-1")
    ok, notes, asked, told = drive(work, [A, twice, B])
    assert ok and not notes and [a[0] for a in asked] == ["part1-1", "part2-1", "part2-2"]
    assert "used twice" in asked[2][1] and all("part-1.ptx" not in p for p in asked[1][2])
    text = (work / "source/entries/ch1.ptx").read_text()
    assert '<xref ref="ch1-sec-2" text="custom">§ 2</xref>.' in text and "XREF" not in text
    notes_md = (work / "transcription/entries/ch1/notes.md").read_text()
    assert "Part 2: PDF 13-14" in notes_md and "notes of 1" in notes_md
    assert told[0]["part"] == 1 and told[-1] is None


def test_a_job_cut_short_carries_on(tmp_path):
    work = workspace(tmp_path)
    ok, notes, _, _ = drive(work, [A, None])
    assert not ok and "wrote nothing" in notes[0]
    saved = json.loads((work / "transcription/entries/ch1/parts/progress.json").read_text())
    assert saved["parts"] == [A]
    ok, _, asked, _ = drive(work, [B])
    assert ok and [a[0] for a in asked] == ["part2-1"]


def test_windows_are_off_by_default(monkeypatch):
    from theon.config import Config
    monkeypatch.delenv("THEON_WINDOW_PAGES", raising=False)
    assert Config().window_pages == 0
    monkeypatch.setenv("THEON_WINDOW_PAGES", "8")
    assert Config().window_pages == 8


def test_a_finished_chapter_cut_anywhere_between_blocks_joins_cleanly():
    """Nothing is reported at a join that is right: Hardy's text as the scan's OCR has it."""
    texts = (Path(__file__).parent / "fixtures" / "hardy-original.txt").read_text().split("\f")
    page = texts[21]
    assert w.left_out(page, "<p>" + " ".join(w.prose(page)) + "</p>") is None
    words = page.split()
    without = " ".join(words[:60] + words[120:])
    assert w.left_out(page, f"<p>{without.replace('<', ' ').replace('&', ' ')}</p>")
