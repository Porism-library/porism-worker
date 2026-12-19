from theon.sources.ia import _host_ok, pick_pdf


def test_pick_pdf_prefers_item_named_original():
    files = [{"name": "x_bw.pdf", "format": "Additional Text PDF", "source": "derivative"},
             {"name": "x.pdf", "format": "Text PDF", "source": "original"},
             {"name": "x_djvu.txt"}]
    assert pick_pdf(files, "x")["name"] == "x.pdf"
    assert pick_pdf([{"name": "a.txt"}], "x") is None


def test_host_allowlist():
    assert _host_ok("https://archive.org/download/x/x.pdf")
    assert _host_ok("https://ia801606.us.archive.org/1/items/x/x.pdf")
    assert not _host_ok("https://archive.org.evil.example/x.pdf")
    assert not _host_ok("https://example.com/x.pdf")
