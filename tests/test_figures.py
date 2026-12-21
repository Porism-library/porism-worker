import json
from pathlib import Path

import pytest

from theon import agent
from theon.agent import AgentResult
from theon.config import Config
from theon.jobs import figures as F

import importlib.util

_spec = importlib.util.spec_from_file_location("fig", F.FIGTOOL)
figtool = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(figtool)

ENTRY = """<?xml version="1.0" encoding="UTF-8"?>
<chapter xml:id="ch1">
    <title>Introduction</title>
    <!-- page 3 (PDF 17) -->
    <p>The curves <m>\\phi_1</m> and <m>\\phi_2</m> of <xref ref="ch1-figure-1"/> meet at <m>P_1</m>.</p>
    <!-- Original: Fig. 1 -->
    <figure xml:id="ch1-figure-1">
        <caption/>
        <image source="ch1-figure-1" width="35%">
            <description>
                <p>Two curves and a staircase.</p>
            </description>
        </image>
    </figure>
    <p>Later on we meet with cases of this kind.</p>
    <figure xml:id="ch1-figure-gone">
        <image source="ch1-photo"/>
    </figure>
</chapter>
"""

DIAGRAM = """<diagram dimensions="(100,80)" margins="(0,0,0,0)">
  <coordinates bbox="(0,0,100,80)">
    <line at="axis" endpoints="((10,10),(90,10))"/>
  </coordinates>
  <annotations><annotation ref="figure" text="An axis."/></annotations>
</diagram>
"""


def book(tmp_path):
    (tmp_path / "source" / "entries").mkdir(parents=True)
    (tmp_path / "assets").mkdir()
    (tmp_path / "assets" / "ch1-figure-1.pdf").write_bytes(b"%PDF")
    (tmp_path / "source" / "entries" / "ch1.ptx").write_text(ENTRY)
    return tmp_path


def test_find_figures_takes_crops_with_their_context(tmp_path):
    figs = F.find_figures(book(tmp_path))
    assert [f.source for f in figs] == ["ch1-figure-1"]        # ch1-photo has no crop in assets/
    f = figs[0]
    assert (f.entry, f.figure_id, f.original, f.printed_page, f.pdf_page, f.width) == \
        ("ch1", "ch1-figure-1", "Fig. 1", "3", 17, "35%")
    assert f.description == "Two curves and a staircase."
    assert "$\\phi_1$" in f.before and "[see ch1-figure-1]" in f.before
    assert f.after.startswith("Later on")


def test_splice_puts_the_diagram_in_and_keeps_the_description(tmp_path):
    b = book(tmp_path)
    f = F.find_figures(b)[0]
    new = F.splice(ENTRY, f, DIAGRAM)
    assert 'source="ch1-figure-1"' not in new and '<image width="35%">' in new
    assert "<p>Two curves and a staircase.</p>" in new
    assert '<prefigure xmlns="https://prefigure.org" label="ch1-figure-1-diagram">' in new
    assert "assets/ch1-figure-1.pdf, which stays beside it" in new
    (b / "source" / "entries" / "ch1.ptx").write_text(new)
    assert F.find_figures(b) == []                              # no crop left standing
    again = F.find_figures(b, redrawn=True)
    assert [g.source for g in again] == ["ch1-figure-1"] and again[0].diagram.strip() == DIAGRAM.strip()
    # Redrawing a redrawn figure replaces its diagram, and only once.
    newer = F.splice(new, again[0], DIAGRAM.replace("An axis.", "The axis."))
    assert newer.count("<prefigure") == 1 and "The axis." in newer and newer.count("Redrawn in PreFigure") == 1
    import xml.etree.ElementTree as ET
    ET.fromstring(newer.split("?>", 1)[1])                       # still well-formed


def test_state_settles_after_a_redraw_or_two_tries():
    state = {"a": {"status": "redrawn"}, "b": {"status": "crop", "jobs": 1}, "c": {"status": "crop", "jobs": 2},
             "d": {"status": "crop", "not_redrawable": True}}
    assert [k for k, v in state.items() if F.settled(v)] == ["a", "c", "d"]
    text = F.dump_state(state)
    assert "count: 4" in text and "settled: 3" in text
    assert F.load_state(text)["b"]["jobs"] == 1


def test_read_review_counts_must_fix(tmp_path):
    p = tmp_path / "review.yml"
    assert F.read_review(p)["ok"] is False
    p.write_text("figure: x\nfindings:\n  - {kind: label, severity: minor}\n  - {kind: missing, severity: must-fix}\n"
                 "  - {kind: place}\nsummary: two to fix\n")
    r = F.read_review(p)
    assert r["ok"] and r["must_fix"] == 2 and len(r["findings"]) == 3


def result(**kw):
    return AgentResult(ok=True, text="", cost_usd=0.5, usage={}, turns=3, seconds=1.0, log=Path("x"),
                       session_id=None, model="m", **kw)


def test_redraw_one_reviews_blind_and_redraws_once_after_a_must_fix(tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path / "state"))
    cfg = Config()
    work = tmp_path / "job" / "book"
    b = book(work)
    f = F.find_figures(b)[0]
    calls, reviews = [], iter(["findings:\n  - {kind: missing, severity: must-fix, where: dot}\n", "findings: []\n"])

    def fake_run(prompt, workdir, log, **kw):
        d = workdir / "transcription" / "figures" / "ch1-figure-1"
        if "review.yml" in kw["writable"][0]:
            calls.append(("review", (d / "notes.md").exists()))
            (d / "review.yml").write_text(next(reviews))
        else:
            calls.append(("draw", "A reviewer compared" in prompt))
            (d / "diagram.xml").write_text(DIAGRAM)
            (d / "notes.md").write_text("measured")
        return result()

    monkeypatch.setattr(agent, "run", fake_run)
    monkeypatch.setattr(F, "fig", lambda work, *a: type("R", (), {"returncode": 0, "stdout": "built", "stderr": ""})())
    r = F.redraw_one(cfg, work, f, py="python3", prefig="prefig", log=lambda *a: None)
    assert calls == [("draw", False), ("review", False), ("draw", True), ("review", False)]
    assert r["passed"] and r["changed"] and r["diagram"] == DIAGRAM and len(r["runs"]) == 4
    assert (work / "transcription" / "figures" / "ch1-figure-1" / "notes.md").exists()   # put back after review


def test_redraw_one_keeps_a_redraw_the_review_finds_faithful(tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path / "state"))
    work = tmp_path / "job" / "book"
    f = F.find_figures(book(work))[0]
    f.diagram = DIAGRAM
    roles = []

    def fake_run(prompt, workdir, log, **kw):
        roles.append(kw["writable"][0].rsplit("/", 1)[-1])
        (workdir / "transcription" / "figures" / "ch1-figure-1" / "review.yml").write_text("findings: []\n")
        return result()

    monkeypatch.setattr(agent, "run", fake_run)
    monkeypatch.setattr(F, "fig", lambda work, *a: type("R", (), {"returncode": 0, "stdout": "built", "stderr": ""})())
    r = F.redraw_one(Config(), work, f, py="python3", prefig="prefig", log=lambda *a: None, reports="It is wrong.")
    assert roles == ["review.yml"]                    # no drawing: the review found nothing to fix
    assert r["passed"] and not r["changed"]
    job = json.loads((work / "transcription" / "figures" / "ch1-figure-1" / "job.yml").read_text())
    assert job["readers_reports"] == "It is wrong."


def test_figtool_runs_and_match():
    np = pytest.importorskip("numpy")
    line = np.array([0, 1, 1, 0, 0, 1, 0, 0, 0, 0, 1, 1, 1, 1], dtype=bool)
    assert figtool.runs(line) == [(1.5, 2), (5.0, 1), (11.5, 4)]
    a = np.zeros((20, 20), dtype=bool)
    b = np.zeros((20, 20), dtype=bool)
    a[10, 2:18] = True
    b[12, 2:18] = True                 # two pixels off
    assert figtool.match(a, b, 3) == {"scan_ink_matched": 1.0, "redraw_ink_matched": 1.0}
    assert figtool.match(a, b, 1)["scan_ink_matched"] == 0.0
    frame = np.zeros((40, 40), dtype=bool)
    frame[:, 39] = True                # the edge of the cut
    frame[20, 5:30] = True
    assert figtool.frame_lines(frame)[:, 39].all() and not figtool.frame_lines(frame)[20, 10]


def test_wrapped_diagram_is_what_pretext_reads():
    w = figtool.wrapped('<?xml version="1.0"?>\n' + DIAGRAM, "x-diagram")
    assert w.startswith('<prefigure xmlns="https://prefigure.org" label="x-diagram">\n<diagram')


def test_render_svg_draws_dashes(tmp_path):
    """MuPDF drew every dashed line solid, and the reviewers flagged it as the diagram's fault."""
    pytest.importorskip("numpy")
    pytest.importorskip("PIL")
    if figtool.svg_renderer() == "mupdf":
        pytest.skip("no rsvg-convert or resvg-py here")
    svg = tmp_path / "d.svg"
    svg.write_text('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="50">'
                   '<line x1="0" y1="25" x2="200" y2="25" stroke="black" stroke-width="3" '
                   'stroke-dasharray="20 20"/></svg>')
    row = figtool.render_svg(str(svg), 200, 50)[25] < figtool.INK
    assert row[5:15].all() and not row[25:35].any()


def test_redraw_one_corrects_twice_then_gives_up(tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path / "state"))
    work = tmp_path / "job" / "book"
    f = F.find_figures(book(work))[0]
    calls = []
    must = "findings:\n  - {kind: missing, severity: must-fix, where: dot}\n"

    def fake_run(prompt, workdir, log, **kw):
        d = workdir / "transcription" / "figures" / "ch1-figure-1"
        if "review.yml" in kw["writable"][0]:
            calls.append("review")
            (d / "review.yml").write_text(must)
        else:
            calls.append("draw")
            (d / "diagram.xml").write_text(DIAGRAM)
        return result()

    monkeypatch.setattr(agent, "run", fake_run)
    monkeypatch.setattr(F, "fig", lambda work, *a: type("R", (), {"returncode": 0, "stdout": "built", "stderr": ""})())
    r = F.redraw_one(Config(), work, f, py="python3", prefig="prefig", log=lambda *a: None)
    assert calls == ["draw", "review"] * (F.CORRECTIONS + 1)
    assert not r["passed"] and r["review"]["must_fix"] == 1


def test_redraw_one_starts_a_crop_from_a_draft_and_reviews_first(tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path / "state"))
    work = tmp_path / "job" / "book"
    f = F.find_figures(book(work))[0]
    f.draft = DIAGRAM
    roles = []

    def fake_run(prompt, workdir, log, **kw):
        roles.append(kw["writable"][0].rsplit("/", 1)[-1])
        (workdir / "transcription" / "figures" / "ch1-figure-1" / "review.yml").write_text("findings: []\n")
        return result()

    monkeypatch.setattr(agent, "run", fake_run)
    monkeypatch.setattr(F, "fig", lambda work, *a: type("R", (), {"returncode": 0, "stdout": "built", "stderr": ""})())
    r = F.redraw_one(Config(), work, f, py="python3", prefig="prefig", log=lambda *a: None)
    assert roles == ["review.yml"]                    # straight to review: no drawing
    assert r["passed"] and r["changed"] and r["diagram"] == DIAGRAM   # a crop, so passing changes the book


def test_fig_works_on_an_image_outside_the_worker(tmp_path):
    """The skill stands alone: `fig.py init` on a PNG sets up a folder whose ./fig measures it."""
    pytest.importorskip("numpy")
    from PIL import Image, ImageDraw
    img = Image.new("RGB", (120, 80), "white")
    ImageDraw.Draw(img).line((10, 40, 110, 40), fill=(180, 180, 180), width=2)   # a pale grey line
    img.save(tmp_path / "fig.png")
    figtool.main(["init", str(tmp_path / "fig.png"), str(tmp_path / "work")])
    s = figtool.load(str(tmp_path / "work" / ".fig.json"))
    assert figtool.size_units(s) == (120, 80)
    ink = figtool.scan_ink(s, figtool.render_source(s, figtool.SHOW))
    assert ink[:, 100].any()                       # grey 180 counts as ink
    assert (tmp_path / "work" / "fig").stat().st_mode & 0o111
