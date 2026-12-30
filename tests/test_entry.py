from theon.jobs.entry import add_macros, check_entry, coverage, left_out, macro_lines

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


def test_an_article_must_mark_up_its_authors():
    def check(xml, authors):
        return check_entry("ch1", "chapter", xml, MAIN, MAIN, None, range(15, 17), authors=authors)
    byline = GOOD.replace("<!-- page 1 (PDF 15) -->", "<!-- page 1 (PDF 15) --><p>By H. Bateman.</p>")
    rep = check(byline, ["H. Bateman"])
    assert not rep.ok and "no <author>" in rep.errors[0] and "H. Bateman" in rep.errors[0]
    marked = GOOD.replace("</title>", "</title><author>H. Bateman</author>")
    assert check(marked, ["H. Bateman"]).ok and not check(marked, ["H. Bateman"]).warnings
    # The survey may have miscounted, so a different number is only pointed out.
    rep = check(marked, ["H. Bateman", "A. Other"])
    assert rep.ok and any("survey names 2" in w for w in rep.warnings)
    # An <author> deeper in the article (a poem's, say) is not the article's.
    assert not check(GOOD.replace("More words here.", "<author>X</author>"), ["H. Bateman"]).ok
    assert check(GOOD, []).ok and check(GOOD, None).ok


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


def test_coverage_ignores_accents():
    """A French article in a German volume: the text layer, read as German, drops the accents."""
    rows = ["page\tblock\tline\tconf\tleft\ttop\twidth\theight\ttext"]
    for w in ["serie", "zero", "designant", "möthode", "omise"] * 5:
        rows.append(f"1\t1\t1\t95\t0\t0\t1\t1\t{w}")
    cov = coverage("\n".join(rows), range(1, 2), "La série zéro, désignant une méthode")
    assert cov["overall"] == 0.6      # neither a wrong letter nor a word left out is forgiven


def test_coverage_takes_the_scans_f_for_a_long_s():
    """The 1637 pages of Descartes's Geometry: the text layer has every long s as f."""
    scan = {1: "problefmes eftoit lefquelles connoift " * 5 + "foible sage " * 5}
    assert coverage(_tsv(scan), range(1, 2), "problesmes estoit lesquelles connoist foible sage")["overall"] == 1
    assert coverage(_tsv(scan), range(1, 2), "probleſmes eſtoit leſquelles connoiſt foible ſage")["overall"] == 0.833
    # Only that way round, and a word left out is still missed.
    assert coverage(_tsv({1: "soible estoit " * 10}), range(1, 2), "foible eftoit")["overall"] == 0
    assert coverage(_tsv(scan), range(1, 2), "problesmes estoit foible sage")["overall"] == 0.667


def _tsv(pages):
    rows = ["page\tblock\tline\tconf\tleft\ttop\twidth\theight\ttext"]
    for p, text in pages.items():
        rows += [f"{p}\t1\t1\t95\t0\t0\t1\t1\t{w}" for w in text.split()]
    return "\n".join(rows)


def test_a_page_shared_with_the_next_entry_is_cut_at_its_heading():
    mine = " ".join(f"alpha{c}" for c in "abcdefghijklmnopqrstuvwxy")          # 25 words, all transcribed
    theirs = " ".join(f"omega{c}" for c in "abcdefghijklmnopqrstuvwxy" * 2)      # 50 words, not ours
    page62 = f"48 APPLICATIONS {mine[:6 * 7]} APPENDIX. IL A SKETCH OF SOME APPLICATIONS*, WITH REFERENCES. {theirs}"
    tsv = _tsv({61: mine, 62: mine + " APPENDIX. IL A SKETCH OF SOME APPLICATIONS*, WITH REFERENCES. " + theirs})
    text = mine
    plain = coverage(tsv, range(61, 63), text)
    assert plain["overall"] < 0.85
    cut = coverage(tsv, range(61, 63), text, next_title="A sketch of some applications, with references")
    assert cut["by_page"][62] == 1.0 and cut["overall"] == 1.0 and 62 in cut["cut"]
    assert page62  # (the shape of Hardy's PDF 62)


def test_a_first_page_shared_with_the_previous_entry_starts_at_the_heading():
    mine = " ".join(f"alpha{c}" for c in "abcdefghijklmnopqrstuvwxy")
    theirs = " ".join(f"omega{c}" for c in "abcdefghijklmnopqrstuvwxy")
    tsv = _tsv({10: theirs + " CHAPTER III LOGARITHMICO-EXPONENTIAL SCALES " + mine, 11: mine})
    cov = coverage(tsv, range(10, 12), "Logarithmico-exponential scales " + mine,
                   own_title="Logarithmico-exponential scales")
    assert cov["by_page"][10] == 1.0 and cov["overall"] == 1.0


def test_a_shared_page_without_its_heading_is_left_out_of_the_total():
    mine = " ".join(f"alpha{c}" for c in "abcdefghijklmnopqrstuvwxy")
    theirs = " ".join(f"omega{c}" for c in "abcdefghijklmnopqrstuvwxy" * 2)
    tsv = _tsv({61: mine, 62: mine[:30] + " " + theirs})   # the next heading is on the next page after all
    cov = coverage(tsv, range(61, 63), mine, next_title="Some numerical illustrations")
    assert cov["heading_not_found"] == [62] and cov["overall"] == 1.0


def test_an_earlier_failed_run_is_set_aside(tmp_path):
    from theon.jobs.entry import _set_aside
    root = tmp_path / "job"
    work = root / "book"
    jobdir = work / "transcription" / "entries" / "ch2"
    (jobdir / "zoom").mkdir(parents=True)
    (jobdir / "job.yml").write_text("{}")
    (jobdir / "retry-blockers.md").write_text("gave up")
    (jobdir / "zoom" / "a.png").write_bytes(b"x")
    (work / "assets").mkdir()
    (work / "assets" / "ch2-figure-1.pdf").write_bytes(b"x")
    (work / "assets" / "ch3-figure-1.pdf").write_bytes(b"x")
    (work / "source" / "entries").mkdir(parents=True)
    (work / "source" / "entries" / "ch2.ptx").write_text("half done")
    (work / "source" / "main.ptx").write_text("with a macro")
    runs = root / "agent-runs.json"
    runs.write_text("[{}, {}]")
    aside = _set_aside(root, work, "ch2", "BASE MAIN", "BASE ENTRY", runs)
    assert sorted(p.name for p in aside.iterdir()) == ["agent-runs.json", "ch2-figure-1.pdf", "ch2.ptx",
                                                       "retry-blockers.md", "zoom"]
    assert sorted(p.name for p in jobdir.iterdir()) == ["job.yml", "zoom"] and not any((jobdir / "zoom").iterdir())
    assert (work / "source" / "entries" / "ch2.ptx").read_text() == "BASE ENTRY"
    assert (work / "source" / "main.ptx").read_text() == "BASE MAIN"
    assert [p.name for p in (work / "assets").iterdir()] == ["ch3-figure-1.pdf"] and not runs.exists()


def test_a_reserved_entry_id_gets_another_root_xml_id():
    good = GOOD.replace('xml:id="ch1"', 'xml:id="book-index"').replace('ch1-p', 'index-p')
    new_main = add_macros(MAIN, ["\\newcommand{\\b}{b}"])
    assert check_entry("index", "chapter", good, MAIN, new_main, None, range(15, 17)).ok
    kept = good.replace('xml:id="book-index"', 'xml:id="index"')
    rep = check_entry("index", "chapter", kept, MAIN, new_main, None, range(15, 17))
    assert "reserved by PreTeXt" in " ".join(rep.errors)


def test_a_retried_job_refreshes_its_copy_of_the_book(tmp_path):
    import subprocess
    from theon.jobs.entry import _refresh, _extract, _base_of
    repo = tmp_path / "repo"
    (repo / "source" / "entries").mkdir(parents=True)
    main = MAIN
    (repo / "source" / "main.ptx").write_text(main)
    (repo / "source" / "entries" / "ch1.ptx").write_text("placeholder")
    (repo / "source" / "entries" / "ch7.ptx").write_text("<title>I\u2014V</title>")
    git = lambda *a: subprocess.run(["git", "-C", str(repo), *a], check=True, capture_output=True)
    git("init", "-q"); git("add", "."); git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qm", "a")
    work = tmp_path / "job" / "book"
    work.mkdir(parents=True)
    _extract(repo, "HEAD", work)
    assert _base_of(work) is None
    (work / "source" / "entries" / "ch1.ptx").write_text("my work")
    (work / "source" / "main.ptx").write_text(add_macros(main, ["\\newcommand{\\b}{b}"]))
    (work / "transcription" / "entries" / "ch1").mkdir(parents=True)
    (work / "transcription" / "entries" / "ch1" / "notes.md").write_text("notes")
    (repo / "source" / "entries" / "ch7.ptx").write_text("<title>I<ndash/>V</title>")
    git("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-qam", "fix")
    _refresh(repo, "HEAD", work, "ch1")
    assert (work / "source" / "entries" / "ch7.ptx").read_text() == "<title>I<ndash/>V</title>"
    assert (work / "source" / "entries" / "ch1.ptx").read_text() == "my work"
    assert (work / "transcription" / "entries" / "ch1" / "notes.md").read_text() == "notes"
    assert "\\newcommand{\\b}{b}" in macro_lines((work / "source" / "main.ptx").read_text())


def test_text_beside_a_nested_list():
    import xml.etree.ElementTree as ET
    from theon.jobs.entry import loose_list_text
    def loose(items):
        return loose_list_text(ET.fromstring(f"<p><ul>{items}</ul></p>"))
    assert loose("<li>Base 28 <ul><li>canonical 239</li></ul></li>") == ["Base 28"]
    assert loose("<li><p>Base 28 <ul><li><m>K</m>- 91</li></ul></p></li><li>Betti <m>n</m> 35</li>") == []
    rep = check_entry("ch1", "chapter", GOOD.replace("</chapter>", "<p><ul><li>a<ul><li>b</li></ul></li></ul></p></chapter>"),
                      MAIN, MAIN, None, range(15, 17))
    assert any("nested list" in e for e in rep.errors)


def test_left_without_right():
    import xml.etree.ElementTree as ET
    from theon.jobs.entry import unpaired_delimiters
    def unpaired(tex):
        return unpaired_delimiters(ET.fromstring(f"<p><md><mrow>{tex}</mrow></md></p>"))
    assert unpaired(r"\left(\frac{a}{m}x' \pm \left(b\right)y'") == [r"\left(\frac{a}{m}x' \pm \left(b\right)y'"]
    assert unpaired(r"\left.\frac{a}{b}\right| \leftarrow c \rightarrow \biggl(d") == []
    rep = check_entry("ch1", "chapter", GOOD.replace("</chapter>", r"<p><m>\left(a</m></p></chapter>"),
                      MAIN, MAIN, None, range(15, 17))
    assert any("without its \\right" in e for e in rep.errors)


def test_panels_wider_than_the_page():
    import xml.etree.ElementTree as ET
    from theon.jobs.entry import wide_sidebysides
    def wide(attrs, group=""):
        s = f"<sidebyside {attrs}><!-- two --><p/><p/></sidebyside>"
        return wide_sidebysides(ET.fromstring(f"<section>{f'<sbsgroup {group}>{s}</sbsgroup>' if group else s}</section>"))
    assert wide('widths="48% 54%" valign="bottom"') == ['widths="48% 54%" (102% in all)']
    assert wide('width="51%"') and wide('widths="48% 48%" margins="5%"') and wide("", 'widths="60% 50%"')
    for fits in ('widths="45% 51%"', 'widths="45% 45%" margins="5%"', 'widths="48% 48%" margins="4% 0%"',
                 'widths="33.4% 33.3%"', 'width="50%"', 'margins="10%"', 'widths="45% 45%" margins="auto"'):
        assert wide(fits) == []
    assert wide('widths="40% 40%"', 'widths="60% 50%"') == []
    rep = check_entry("ch1", "chapter", GOOD.replace("</chapter>", '<sidebyside widths="48% 54%"><p>a</p><p>b</p></sidebyside></chapter>'),
                      MAIN, MAIN, None, range(15, 17))
    assert any("wider than the page" in e for e in rep.errors)


def test_a_crops_picture_is_kept_in_short_lines():
    import base64
    from theon.jobs.entry import short_lines
    data = base64.b64encode(bytes(range(256)) * 3)
    lines = b"\n".join(data[i:i + 64] for i in range(0, len(data), 64))
    svg = b'<svg><image xlink:href="data:image/png;base64,\n' + lines + b'"/><path d="M104 126.7H232V253.7H104Z' + b"M1 2" * 20 + b'"/></svg>'
    short = short_lines(svg)
    start, end = short.index(b"base64,") + 7, short.index(b'"/><path')
    assert base64.b64decode(short[start:end]) == bytes(range(256)) * 3
    assert max(map(len, short[start:end].split(b"\n"))) == 32
    assert short[end:] == svg[svg.index(b'"/><path'):] and short_lines(short) == short


def test_the_reviews_of_the_books_other_entries(tmp_path):
    from theon.jobs.entry import other_reviews
    d = tmp_path / "transcription" / "review"
    d.mkdir(parents=True)
    (d / "ch1.yml").write_text("entry: ch1\ndecisions: []\n")
    (d / "ch2.yml").write_text("entry: ch2\ndecisions: []\n")
    (d / "ch3.yml").write_text('entry: "ch3\n')
    assert [r["entry"] for r in other_reviews(tmp_path, "ch1")] == ["ch2"]
    assert other_reviews(tmp_path / "none", "ch1") == []


def test_commands_run_together_and_marks_in_text():
    import xml.etree.ElementTree as ET
    from theon.jobs.entry import marks_in_text, run_together
    def root(tex):
        return ET.fromstring(f"<p><md><mrow>{tex}</mrow></md></p>")
    assert run_together(root(r"PN \cdotON + BC \cdotS_A \cdots \cdot A \\alphabet"), []) == [r"\cdotON", r"\cdotS"]
    assert run_together(root(r"\Sigmastar \amp = \alpha"), [r"\newcommand{\Sigmastar}{\Sigma^*}"]) == []
    assert len(marks_in_text(root(r"f(x) \amp = \tan x + \text{\amp c.}"))) == 1
    assert marks_in_text(root(r"\umbral{1 \amp 2} \amp = \text{\&amp;c.}")) == []
    rep = check_entry("ch1", "chapter", GOOD.replace("</chapter>", r"<p><m>a \cdotB + \text{\amp c.}</m></p></chapter>"),
                      MAIN, MAIN, None, range(15, 17))
    assert any("\\cdotB" in e for e in rep.errors) and any("inside \\text" in e for e in rep.errors)


def test_text_of_another_part_on_an_edge_page_is_not_missing_once_listed():
    """Richardson's errata: under the end of the contents, and on a slip over the first page."""
    mine = " ".join(f"alpha{c}" for c in "abcdefghijklmnopqrstuvwxy")
    theirs = "VII. THE ARRANGEMENT OF POINTS " + " ".join(f"omega{c}" for c in "abcdefghijklmnopqrstuvwxy" * 2) + " INDEX OF SUBSIDIARY SUBJECTS"
    tsv = _tsv({16: theirs + " " + mine, 17: mine})
    assert coverage(tsv, range(16, 18), mine)["overall"] < 0.7
    listed = left_out('- {pdf_page: 16, first_words: "VII. The arrangement of points", last_words: "index of subsidiary subjects", what: "the contents"}')
    cov = coverage(tsv, range(16, 18), mine, elsewhere=listed)
    assert cov["overall"] == 1.0 and "the contents" in cov["left_out"][0]
    # only on the first and last page, and only words that are there
    assert coverage(_tsv({15: mine, 16: theirs, 17: mine}), range(15, 18), mine, elsewhere=listed)["left_out"] == []
    absent = left_out('- {pdf_page: 16, first_words: "nothing like this stands here", last_words: "nor does this one", what: "x"}')
    assert coverage(tsv, range(16, 18), mine, elsewhere=absent)["left_out"] == []
    for bad in (None, "", "- [", "just text", "- {pdf_page: 16}"):
        assert left_out(bad) == []
