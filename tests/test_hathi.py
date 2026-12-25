import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from theon import skill, tools
from theon.catalog import Scan
from theon.config import Config
from theon.jobs.figures import find_figures
from theon.sources import fetch
from theon.sources.links import ScanLinks

pymupdf = pytest.importorskip("pymupdf")
VOLUME = "uc1.b123"


def download(path: Path, stamp: str, shade: int = 200, rights: str = "Public Domain, Google-digitized") -> Path:
    """A PDF laid out as HathiTrust's: a cover, then pages of one image and a stamp that is a
    form of its own."""
    stamped = pymupdf.open()
    stamped.new_page(width=300, height=400).insert_text((10, 390), stamp)
    doc = pymupdf.open()
    cover = doc.new_page()
    for y, line in enumerate(("A Book", f"Find this Book Online: https://hdl.handle.net/2027/{VOLUME}", rights,
                              f"{stamp} through HathiTrust")):
        cover.insert_text((40, 60 + 20 * y), line)
    for n in range(3):
        page = doc.new_page(width=300, height=400)
        pix = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 60, 80))
        pix.clear_with(shade - n)
        page.insert_image(pymupdf.Rect(0, 0, 300, 380), pixmap=pix)
        page.show_pdf_page(page.rect, stamped, 0)
    doc.save(path)
    return path


def test_two_downloads_of_one_volume_are_the_same_scan(tmp_path, monkeypatch):
    monkeypatch.setattr(skill, "ensure", lambda *a, **k: None)
    monkeypatch.setattr(skill, "python", lambda cfg: sys.executable)
    monkeypatch.setenv("THEON_STATE", str(tmp_path / "state"))
    cfg = Config()
    scan = Scan("hathitrust", VOLUME, "manual")
    shas = []
    for i, (stamp, shade) in enumerate((("Generated at A", 200), ("Generated at B", 200), ("Generated at A", 90))):
        fetch.add_manual(cfg, scan, download(tmp_path / f"{i}.pdf", stamp, shade), "me")
        shas.append(fetch.scan_info(cfg, scan)["sha256"])
    assert shas[0] == shas[1] != shas[2]
    copy = pymupdf.open(fetch.cached(cfg, scan))
    assert copy.page_count == 3 and not any("Generated" in p.get_text() for p in copy)
    assert fetch.images_stay_here(cfg, scan)
    with pytest.raises(fetch.ScanUnavailable, match="page images|sha256"):
        fetch.get(cfg, Scan("hathitrust", VOLUME, "manual", sha256=shas[0]))
    with pytest.raises(fetch.ScanUnavailable, match="names volume uc1.b123"):
        fetch.add_manual(cfg, Scan("hathitrust", "uc1.b12", "manual"), tmp_path / "0.pdf", "me")
    fetch.add_manual(cfg, scan, download(tmp_path / "own.pdf", "Generated at A", rights="Public Domain"), "me")
    assert not fetch.images_stay_here(cfg, scan)


def test_a_page_put_in_from_another_copy(tmp_path):
    src = pymupdf.open(download(tmp_path / "a.pdf", "Generated at A"))
    page = src.new_page(3, width=300, height=400)            # after the cover and two page images
    pix = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 60, 80))
    pix.clear_with(40)
    page.insert_image(page.rect, pixmap=pix)
    src.save(tmp_path / "b.pdf")
    def add(name):
        return json.loads(subprocess.run([sys.executable, str(tools.HATHI), str(tmp_path / name), VOLUME, str(tmp_path / "out.pdf")],
                                         capture_output=True, text=True, check=True).stdout)
    whole, plain = add("b.pdf"), add("a.pdf")
    assert (whole["pages"], whole["inserted"]) == (4, [3]) and (plain["pages"], plain["inserted"]) == (3, [])
    assert whole["sha256"] != plain["sha256"]
    links = ScanLinks.for_scan("hathitrust", VOLUME, 4, (3,))
    assert links.page(2).endswith("seq=2") and links.page(3) is None and links.page(4).endswith("seq=3")
    assert links.md(3) == "p. 3"


def test_links_go_to_hathitrust():
    links = ScanLinks.for_scan("hathitrust", "uc1.b123", 3)
    assert links.page(7) == "https://babel.hathitrust.org/cgi/pt?id=uc1.b123&seq=7"
    assert "[uc1.b123 on HathiTrust](https://babel.hathitrust.org/cgi/pt?id=uc1.b123)" in links.header(7)


def test_a_figure_is_published_as_a_stand_in_and_cut_again_from_the_scan(tmp_path):
    root = Path(os.environ.get("THEON_TEST_SKILL", Path.home() / "znorwood2/scan-to-pretext/skill/scan-to-pretext"))
    if not (root / "scripts/pdftool.py").exists():
        pytest.skip("no skill checkout")
    scan = tmp_path / "scan.pdf"
    doc = pymupdf.open()
    doc.new_page(width=300, height=400).draw_circle((100, 100), 40)
    doc.save(scan)
    place = {"pdf_page": 1, "box": [50.0, 50.0, 100.0, 100.0]}
    book = tmp_path / "book"
    (book / "assets").mkdir(parents=True)
    (book / "source/entries").mkdir(parents=True)
    (book / "source/entries/ch1.ptx").write_text('<chapter><image source="ch1-figure-1"/></chapter>')
    record = book / "assets/ch1-figure-1.json"
    record.write_text(json.dumps(place))
    tools.cut_again(book, sys.executable, root, scan, [record])
    crop = (book / "assets/ch1-figure-1.pdf").read_bytes()
    files = tools.stand_ins(sys.executable, book / "assets", "ch1-figure-", tmp_path / "out")
    assert sorted(files) == ["assets/ch1-figure-1.json", "assets/ch1-figure-1.pdf", "assets/ch1-figure-1.svg"]
    blank = pymupdf.open("pdf", files["assets/ch1-figure-1.pdf"])
    assert "not redrawn yet" in " ".join(blank[0].get_text().split())
    assert blank[0].rect == pymupdf.open("pdf", crop)[0].rect
    assert json.loads(files["assets/ch1-figure-1.json"]) == place
    assert [f.source for f in find_figures(book)] == ["ch1-figure-1"]
