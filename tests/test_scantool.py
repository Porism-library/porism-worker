import json
import subprocess
import sys
from pathlib import Path

import pytest

from theon import tools
from theon.tools import scantool


def test_zoom_dpi_caps_the_longer_side():
    assert scantool.zoom_dpi(400, 200, 300) == 300                  # 800 px: as asked
    assert scantool.zoom_dpi(1275, 1650, 300) == int(1300 * 150 / 1650)   # a whole page
    assert scantool.zoom_dpi(1275, 300, 600) == int(1300 * 150 / 1275)
    assert scantool.zoom_dpi(50, 40, 600) == 600
    assert scantool.zoom_dpi(100000, 10, 300) == 36


def test_install_scan_and_pagetext(tmp_path):
    work = tmp_path / "book"
    (work / "transcription").mkdir(parents=True)
    (work / "transcription" / "original.txt").write_text("one\fTwo words\fthree\n")
    prefix = tools.install_scan(work, sys.executable, tmp_path / "skill", pdf="transcription/original.pdf",
                                text="transcription/original.txt", zoom_dir="transcription/entries/ch1/zoom",
                                assets="assets/ch1", validate="true")
    assert prefix == "./scan"
    assert (work / "transcription/entries/ch1/zoom").is_dir() and (work / "assets").is_dir()
    settings = json.loads((work / ".scan.json").read_text())
    assert settings["skill_scripts"] == str(tmp_path / "skill" / "scripts")
    out = subprocess.run(["./scan", "pagetext", "2", "3"], cwd=work, capture_output=True, text=True, check=True)
    assert out.stdout == "===== PDF page 2 =====\nTwo words\n===== PDF page 3 =====\nthree\n"
    library = ["./scan", "pagetext", "2", "3", "library"]
    none = subprocess.run(library, cwd=work, capture_output=True, text=True)
    assert none.returncode != 0 and "no text of its own" in none.stderr
    (work / "transcription" / "library.txt").write_text("I\fduo verba\ftres\n")
    out = subprocess.run(library, cwd=work, capture_output=True, text=True, check=True)
    assert out.stdout == "===== PDF page 2 =====\nduo verba\n===== PDF page 3 =====\ntres\n"
    assert subprocess.run(["./scan", "validate"], cwd=work).returncode == 0
    bad = subprocess.run(["./scan", "pagetext", "x"], cwd=work, capture_output=True, text=True)
    assert bad.returncode != 0 and "pagetext takes" in bad.stderr


def test_zoom_with_the_skill(tmp_path):
    import os
    skill = Path(os.environ.get("THEON_TEST_SKILL", Path.home() / "znorwood2/scan-to-pretext/skill/scan-to-pretext"))
    if not (skill / "scripts/pdftool.py").exists():
        pytest.skip("no skill checkout")
    try:
        import pymupdf  # noqa: F401
    except ImportError:
        pytest.skip("no PyMuPDF in this Python")
    import pymupdf
    work = tmp_path / "book"
    (work / "transcription").mkdir(parents=True)
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_text((72, 72), "Hello")
    doc.save(work / "transcription/original.pdf")
    tools.install_scan(work, sys.executable, skill, pdf="transcription/original.pdf",
                       text="transcription/original.txt", zoom_dir="z", assets="assets/ch1")
    out = subprocess.run(["./scan", "zoom", "1", "0", "0", "1275", "1650", "whole", "--dpi", "600"],
                         cwd=work, capture_output=True, text=True, check=True).stdout
    assert "lowered from 600 dpi" in out
    pix = pymupdf.Pixmap(str(work / "z/whole.png"))
    assert max(pix.width, pix.height) <= 1300
    subprocess.run(["./scan", "crop", "1", "60", "50", "100", "40", "1"], cwd=work, check=True)
    assert (work / "assets/ch1-figure-1.svg").exists()


def test_contact_sheet(tmp_path):
    try:
        import pymupdf
    except ImportError:
        pytest.skip("no PyMuPDF in this Python")
    doc = pymupdf.open()
    for i in range(25):
        doc.new_page(width=300, height=500).insert_text((50, 50), f"page {i + 1}")
    pdf = tmp_path / "a.pdf"
    doc.save(pdf)
    out = tmp_path / "s.png"
    assert scantool.contact_sheet(pymupdf, str(pdf), 3, 30, str(out)) == 22
    pix = pymupdf.Pixmap(str(out))
    assert pix.width == scantool.MAX_SIDE
