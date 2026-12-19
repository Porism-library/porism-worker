from theon.sources.links import ScanLinks


def test_deep_links_when_viewer_matches_pdf():
    l = ScanLinks("internet-archive", "cu31924001523426", 84, 84)
    assert l.page(15) == "https://archive.org/details/cu31924001523426/page/n14"
    assert l.md_range("15-21") == "[15-21](https://archive.org/details/cu31924001523426/page/n14)"
    h = l.header(9, [13], "https://archive.org/download/cu31924001523426/cu31924001523426.pdf")
    assert "[title page (PDF p. 9)](https://archive.org/details/cu31924001523426/page/n8)" in h
    assert "contents (PDF p. [13](https://archive.org/details/cu31924001523426/page/n12))" in h and "differently" not in h


def test_no_page_links_when_counts_differ():
    l = ScanLinks("internet-archive", "x", 84, 86)
    assert l.page(15) is None and l.md_range("15-21") == "15-21"
    assert "differently" in l.header(9, [13]) and "[x on Internet Archive](https://archive.org/details/x)" in l.header()
