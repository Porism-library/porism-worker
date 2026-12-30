from theon import freechecks as fc
from theon.jobs.entry import check_entry

BOOK = ("the equation that we then have been considering is that equation " * 30
        + "these considerations are general considerations and further considerations "
        + "he said that he would be there and be glad " * 30 + "et seq. " * 20 + "in " * 60)
ENTRY = """<chapter xml:id="ch1"><title>T</title>
<!-- page 1 (PDF 5): begins mid-page --><p>The cquation tbat we have becn given, et scq., is
<m>a \\geq b</m>; he will be glad.</p>
<!-- page 2 (PDF 6) --><p>Further considcrations iu the text; more tban<!-- Misprint in the
original: "tban" for "than"; kept as printed --> that.</p></chapter>
"""


def test_ocr_damage_is_found_by_the_books_own_vocabulary():
    found = {(f["pdf_page"], f["transcribed"]) for f in fc.ocr_damage(ENTRY, BOOK)}
    assert found == {(5, "cquation"), (5, "tbat"), (5, "becn"), (5, "scq"), (6, "considcrations"), (6, "iu")}


def test_real_words_and_kept_misprints_are_not_reported():
    words = {f["transcribed"] for f in fc.ocr_damage(ENTRY, BOOK)}
    assert not words & {"be", "he", "tban", "that"}


def _tsv(lines):
    rows = ["page\tblock\tline\tconf\tleft\ttop\twidth\theight\ttext"]
    for n, (page, left, right, conf, words) in enumerate(lines):
        step = (right - left) // max(len(words), 1)
        rows += [f"{page}\t1\t{n}\t{conf}\t{left + i * step}\t{100 + 40 * n}\t{step - 4}\t20\t{w}"
                 for i, w in enumerate(words)]
    return "\n".join(rows)


def _page(p, displays):
    prose = (p, 100, 1100, 95, "these words fill the whole measure of the page".split())
    display = (p, 400, 800, 50, ["f(x)", "=", "2x"])
    lines = [prose] * 2
    for _ in range(displays):
        lines += [display, prose, prose, prose]
    return lines + [prose] * 4


def test_a_page_of_displays_with_none_transcribed_is_reported():
    tsv = _tsv(_page(5, 0) + _page(6, 3) + _page(7, 0))
    assert fc.display_lines(tsv, range(5, 8)) == {5: 0, 6: 3, 7: 0}
    inline = '<c><!-- page 1 (PDF 5) --><p>a</p><!-- page 2 (PDF 6) --><p><m>f(x)=2x</m></p><!-- page 3 (PDF 7) --><p>b</p></c>'
    assert [f["pdf_page"] for f in fc.display_gaps(inline, tsv, range(5, 8))] == [6]
    assert fc.display_gaps(inline.replace("<m>f(x)=2x</m>", "<md>f(x)=2x</md>"), tsv, range(5, 8)) == []


def test_relation_signs_the_conventions_do_not_name():
    conv = "| slanted | `\\geqslant`, `\\leqslant` |\n| ≻ | `\\succ` |"
    assert [f["transcribed"] for f in fc.unruled_symbols(ENTRY, conv)] == ["\\geq"]
    assert fc.unruled_symbols(ENTRY, None) == [] and fc.unruled_symbols(ENTRY, "no signs here") == []
    assert fc.unruled_symbols(ENTRY.replace("\\geq", "\\geqslant"), conv) == []


def test_a_macro_defined_twice_differently_is_an_error():
    a = "\\newcommand{\\asympbar}{\\mathrel{\\asymp}}"
    b = "\\newcommand{\\asympbar}{\\mathrel{\\bar\\asymp}}"
    assert fc.macro_clashes([a, a.replace("}{", "} {")]) == [] and fc.macro_clashes([a, b]) == ["asympbar"]
    main = "<pretext><docinfo><macros>\n%s\n</macros></docinfo></pretext>"
    rep = check_entry("ch1", "chapter", ENTRY, main % a, main % (a + "\n" + b), None, range(5, 7), book_text=BOOK)
    assert any("asympbar" in e for e in rep.errors)


def test_pages_of_tables_figures_and_index_entries_are_not_judged_for_displays():
    tsv = _tsv(_page(5, 0) + _page(6, 3) + _page(7, 0))
    page = '<c><!-- page 1 (PDF 5) --><p>a</p><!-- page 2 (PDF 6) -->%s<!-- page 3 (PDF 7) --><p>b</p></c>'
    assert [f["pdf_page"] for f in fc.display_gaps(page % "<p><m>x</m></p><ul><li>a</li></ul>", tsv, range(5, 8))] == [6]
    for other in ("<tabular><row><cell>p = 97</cell></row></tabular>", '<figure><image source="f"/></figure>', "<li>Abel, 3</li>" * 20):
        assert fc.display_gaps(page % other, tsv, range(5, 8)) == []


def test_kept_spellings_descriptions_and_foreign_words_are_not_damage():
    def found(body):
        return [(f["pdf_page"], f["transcribed"]) for f in fc.ocr_damage(f"<c><!-- page 1 (PDF 5) -->{body}</c>", BOOK)]
    assert found("<p>the cquation</p>") == [(5, "cquation")]
    assert found('<p>the cquation</p><!-- As printed: "a cquation" (a worn e) -->') == []
    assert found('<p>the cquation</p><!-- "cquation": so printed. -->') == []
    assert found("<image><description><p>the cquation</p></description></image>") == []
    assert found('<p><foreign xml:lang="fr">cquation<!-- page 2 (PDF 6) --></foreign> tbat</p>') == [(6, "tbat")]


def test_a_word_on_several_pages_is_one_finding():
    got = fc.ocr_damage("<c><!-- page 1 (PDF 5) --><p>cquation cquation</p><!-- page 2 (PDF 6) --><p>cquation</p></c>", BOOK)
    assert len(got) == 1 and got[0]["pdf_page"] == 5 and "PDF 6" in got[0]["where"]


def test_what_an_earlier_review_found_right_is_not_asked_again():
    def review(**d):
        return [{"entry": "ch0", "decisions": [{"reviewers": ["checks"], "verdict": "rejected", "where": "", "note": "", **d}]}]
    conv = "| ≻ | `\\succ` |"
    entry = "<c><!-- page 1 (PDF 5) --><p>the cquation <m>a \\sim b</m></p></c>"
    def found(reviews):
        signs, words = fc.settled(reviews)
        return [f["transcribed"] for f in fc.ocr_damage(entry, BOOK, words) + fc.unruled_symbols(entry, conv, signs)]
    assert found([]) == ["cquation", "\\sim"]
    assert found(review(where="every \\sim in the entry", note="the ordinary negation sign")) == ["cquation"]
    assert found(review(where='footnote 2, "the cquation"')) == ["\\sim"]
    # Not settled: a misprint of that page, a correction, a reviewer's finding, a sign only in the note.
    assert len(found(review(where='"the cquation"', note="kept as printed"))) == 2
    assert len(found(review(where="every \\sim in the entry", verdict="fixed"))) == 2
    assert len(found(review(where="every \\sim in the entry", reviewers=["claude"]))) == 2
    assert len(found(review(where="*20", note="the page has \\prec, not \\sim"))) == 2


def test_suspect_words_and_unnamed_signs_are_not_reported():
    conv = "| ≻ | `\\succ` |"
    assert fc.ocr_damage(ENTRY, BOOK) and fc.unruled_symbols(ENTRY, conv)
    assert fc.all_findings(ENTRY, book_text=BOOK, tsv_text=None, pages=range(5, 7), conventions_md=conv) == []
