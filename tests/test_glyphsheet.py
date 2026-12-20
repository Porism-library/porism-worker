import json
import sys

import pytest

from theon import tools
from theon.checks import valid_crop

pymupdf = pytest.importorskip("pymupdf")


def scan(tmp_path):
    doc = pymupdf.open()
    for n in range(2):
        page = doc.new_page(width=340, height=570)   # 708 x 1188 px at 150 dpi
        page.insert_text((60, 100), f"where 0 < a < a on page {n + 1}", fontsize=12)
    path = tmp_path / "scan.pdf"
    doc.save(path)
    return path


def test_valid_crop():
    assert valid_crop({"pdf_page": 2, "box": [10, 20, 100, 30]}, 2)
    assert not valid_crop({"pdf_page": 3, "box": [10, 20, 100, 30]}, 2)
    assert not valid_crop({"pdf_page": 1, "box": [10, 20, 0, 30]}, 2)
    assert not valid_crop({"pdf_page": 1, "box": "10 20 100 30"}, 2)
    assert not valid_crop("PDF 1", 2)


def test_sheet_is_drawn_from_the_crops(tmp_path):
    rules = [{"glyphs": "a / α", "rule": "a has the longer tail", "latex": "a, \\alpha", "settled": True,
              "crops": [{"pdf_page": 1, "box": [110, 180, 200, 40], "shows": "0 < \\alpha < a"},
                        {"pdf_page": 2, "box": [110, 180, 200, 40], "shows": "a"},
                        {"pdf_page": 9, "box": [0, 0, 10, 10]}]},       # not a page: left out
             {"glyphs": "v / ν", "rule": "cannot be told apart", "settled": False}]
    out = tmp_path / "glyphs.png"
    assert tools.glyph_sheet(sys.executable, scan(tmp_path), "Test: glyph sheet", rules, out) == 2
    pix = pymupdf.Pixmap(str(out))
    assert pix.width == 1800 and 400 < pix.height < 1400
    assert json.loads(out.with_suffix(".json").read_text())["title"] == "Test: glyph sheet"


def test_no_crops_no_sheet(tmp_path):
    out = tmp_path / "glyphs.png"
    assert tools.glyph_sheet(sys.executable, scan(tmp_path), "t", [{"glyphs": "a / α", "rule": "r"}], out) == 0
    assert not out.exists()
