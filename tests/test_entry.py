from theon.jobs.entry import add_macros, check_entry, coverage, macro_lines

MAIN = """<pretext>
    <docinfo>
        <macros>
        \\newcommand{\\a}{a}
        </macros>
    </docinfo>
    <book><xi:include href="entries/ch1.ptx"/></book>
</pretext>
"""
GOOD = """<?xml version="1.0"?>
<chapter xml:id="ch1"><title>Introduction</title>
<!-- page 1 (PDF 15) --><p>The notions of order of greatness are important.</p>
<!-- page 2 (PDF 16) --><p xml:id="ch1-p1">More words here.</p></chapter>
"""


def test_macros_are_added_once_and_never_removed():
    m = add_macros(MAIN, ["\\newcommand{\\b}{b}", "\\newcommand{\\a}{a}"])
    assert macro_lines(m) == ["\\newcommand{\\a}{a}", "\\newcommand{\\b}{b}"]
    assert "</macros>" in m and m.count("\\newcommand{\\b}") == 1
    assert add_macros(m, ["\\newcommand{\\b}{b}"]) == m


def test_a_good_entry_passes():
    new_main = add_macros(MAIN, ["\\newcommand{\\b}{b}"])
    rep = check_entry("ch1", "chapter", GOOD, MAIN, new_main, None, range(15, 17))
    assert rep.ok, rep.errors
    assert rep.facts["macros_added"] == ["\\newcommand{\\b}{b}"] and rep.facts["page_comments"] == 2


def test_entry_rules():
    bad = GOOD.replace('xml:id="ch1-p1"', 'xml:id="p1"').replace("<chapter", "<section").replace("</chapter>", "</section>")
    other_main = MAIN.replace("<book>", "<book><title>x</title>")
    rep = check_entry("ch1", "chapter", bad, MAIN, other_main, None, range(15, 17))
    text = " ".join(rep.errors)
    assert "<section>" in text and '"ch1-"' in text and "outside docinfo/macros" in text
    assert not check_entry("ch1", "chapter", "<chapter", MAIN, MAIN, None, range(1, 2)).ok
    removed = MAIN.replace("\\newcommand{\\a}{a}", "")
    assert "removed" in " ".join(check_entry("ch1", "chapter", GOOD, MAIN, removed, None, range(15, 17)).errors)


def test_coverage_counts_inner_pages():
    rows = ["page\tblock\tline\tconf\tleft\ttop\twidth\theight\ttext"]
    for p in (1, 2, 3):
        for i in range(25):
            rows.append(f"{p}\t1\t1\t95\t0\t0\t1\t1\t{'alpha' if p != 2 or i < 10 else 'omega'}{i % 3}x")
    tsv = "\n".join(rows).replace("0x", "a").replace("1x", "b").replace("2x", "c")
    cov = coverage(tsv, range(1, 4), "alphaa alphab alphac")
    assert cov["by_page"][1] == 1.0 and cov["by_page"][2] == 0.4 and cov["overall"] == 0.4
