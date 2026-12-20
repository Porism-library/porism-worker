import sys
from pathlib import Path

import pytest

from theon.jobs.entry import prompt_text

sys.path.insert(0, str(Path(__file__).parent.parent / "theon" / "tools"))
import scantool  # noqa: E402


def test_bands_cover_the_page_and_fit_an_image():
    ink = (60.0, 40.0, 660.0, 1140.0)                 # a 600 by 1100 px text block
    bands = scantool.closeup_bands(ink)
    assert len(bands) == 2
    assert bands[0][1] == 40.0 and abs(bands[-1][3] - 1140.0) < 1e-6
    assert bands[0][3] - bands[1][1] == pytest.approx(scantool.CLOSEUP_OVERLAP)
    for left, top, right, bottom in bands:
        assert (bottom - top) * scantool.CLOSEUP_SCALE <= scantool.MAX_SIDE
    assert scantool.closeup_bands((0.0, 0.0, 600.0, 500.0)) == [(0.0, 0.0, 600.0, 500.0)]
    # A wide page is shown at the largest scale its width allows, in bands of that scale.
    wide = scantool.closeup_bands((0.0, 0.0, 1000.0, 1500.0))
    assert all((b[3] - b[1]) * 1.3 <= scantool.MAX_SIDE + 1e-6 for b in wide)


def test_closeups_are_rendered(tmp_path):
    pymupdf = pytest.importorskip("pymupdf")
    doc = pymupdf.open()
    for n in range(3):
        page = doc.new_page(width=340, height=570)
        for y in range(60, 520, 20):
            page.insert_text((40, y), f"line at {y} of page {n + 1}: f(x + a) = e", fontsize=10)
    doc.save(tmp_path / "scan.pdf")
    files = scantool.closeups(pymupdf, str(tmp_path / "scan.pdf"), 2, 9, str(tmp_path / "out"))
    assert [Path(f).name for f in files] == ["002-1.png", "002-2.png", "003-1.png", "003-2.png"]
    pix = pymupdf.Pixmap(files[0])
    assert max(pix.width, pix.height) <= scantool.MAX_SIDE and pix.width > 500


def test_the_prompt_reads_by_zoom_unless_closeups_were_made():
    assert "work from zooms" in prompt_text("ch1") and "closeups/" not in prompt_text("ch1")
    with_closeups = prompt_text("ch1", True)
    assert "transcription/entries/ch1/closeups/" in with_closeups and "work from zooms" not in with_closeups
    assert "READING" not in with_closeups + prompt_text("ch1")


def test_the_glyph_reference_joins_the_closeups_only():
    assert "glyphs.png" not in prompt_text("ch1", True) and "glyphs.png" not in prompt_text("ch1", False, True)
    both = prompt_text("ch1", True, True)
    assert "transcription/entries/ch1/glyphs.png" in both and "--dpi 600" in both
