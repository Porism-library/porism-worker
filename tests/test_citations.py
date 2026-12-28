import xml.etree.ElementTree as ET

import pytest

from theon import citations as ci

FINDER = ci.Finder()


def find(body, own=""):
    return FINDER.find("b", "ch1", f'<chapter xml:id="ch1"><title>T</title><!-- page 9 (PDF 21) --><p>{body}</p></chapter>', own)


@pytest.mark.parametrize("body, want", [
    ("<pubtitle>Math. Annalen</pubtitle>, 69 (1910), p. 451.", ("Mathematische Annalen", "69", "", 1910, "451")),
    ("<pubtitle>Math. Ann.</pubtitle>, 2, 1870, 636<ndash/>642", ("Mathematische Annalen", "2", "", 1870, "636")),
    ("<pubtitle>Math. Annalen</pubtitle>, Bd. lviii. pp. 51<ndash/>69", ("Mathematische Annalen", "58", "", None, "51")),
    ("<pubtitle>Crelle</pubtitle> 82, S. 178", ("Journal für die reine und angewandte Mathematik", "82", "", None, "178")),
    ("<pubtitle>Ann. d. Phys.</pubtitle> 12. p. 591. 1903.", ("Annalen der Physik", "12", "", 1903, "591")),
    ("<pubtitle>Archiv Math. Phys.</pubtitle>, (3), 13, 1908, 91", ("Archiv der Mathematik und Physik", "13", "3", 1908, "91")),
    ("<pubtitle>Annals of Math.</pubtitle> (2) 14 (1913), 163<ndash/>178", ("Annals of Mathematics", "14", "2", 1913, "163")),
])
def test_journal_citations_as_books_print_them(body, want):
    (c,) = find(body)
    assert (c.work, c.volume, c.series, c.year, c.pages) == want and c.page == "9"


def test_a_volume_before_the_name_and_the_journal_itself():
    (c,) = find("(Band 38 dieser Annalen, pag. 228<ndash/>237)", own="Mathematische Annalen")
    assert (c.volume, c.pages) == ("38", "228")
    assert not find("Band 38 dieser Annalen, pag. 228")


def test_a_second_volume_after_the_first():
    a, b = find("<pubtitle>Acta Mathematica</pubtitle>, t. 18, p. 319 and t. 27, p. 177.")
    assert (b.work, b.volume, b.pages, b.printed) == ("Acta Mathematica", "27", "177", "27, p. 177")


def test_nothing_is_read_across_a_paragraph_or_a_footnote():
    assert not find("<pubtitle>Math. Annalen</pubtitle></p><p>69 (1910), p. 451")
    assert not find("in <pubtitle>Crelle's Journal</pubtitle><fn>12, p. 3</fn>")


def test_a_book_with_its_author_and_page():
    (c,) = find("Borel<fn><pubtitle>Leçons sur les fonctions entières</pubtitle>, p. 107.</fn> defined")
    assert (c.kind, c.author, c.work, c.pages) == ("book", "borel", "Leçons sur les fonctions entières", "107")
    (c,) = find("Gauss, <pubtitle>Disq. Arith.</pubtitle>, 1801, Art. 303.")
    assert (c.year, c.label) == (1801, "art 303")


# ---- links

CITED = """<article xml:id="riesz-1910"><title>Systeme</title><!-- page 449 (PDF 455) -->
<p>One.</p>
<p>Two <!-- page 450 (PDF 456) --> goes on.</p>
<!-- page 451 (PDF 457) -->
<p xml:id="riesz-1910-p-known">Three.</p>
</article>"""
ANNALEN = {"id": "mathematische-annalen-1910-v69", "type": "journal-volume", "title": "Mathematische Annalen",
           "periodical": {"title": "Mathematische Annalen", "volume": "69"}, "published": {"year": 1910},
           "contents": [{"id": "riesz-1910", "title": "Systeme integrierbarer Funktionen", "authors": ["Friedrich Riesz"], "pages": "449-497",
                         "status": "listed"},
                        {"id": "later-1910", "title": "Later", "authors": ["A. Later"], "pages": "498-500", "status": "wanted"}]}
LEBESGUE = {"id": "lebesgue-integration-1904", "type": "book", "title": "Leçons sur l'intégration et la recherche", "authors": ["Henri Lebesgue"],
            "cited_as": {"titles": ["Leçons sur l'intégration"], "holds": ["pages"], "until": 1927}, "published": {"year": 1904},
            "contents": [{"id": "ch7", "title": "VII", "pages": "98-120", "status": "listed"}]}
LEB7 = """<chapter xml:id="ch7"><title>VII</title><p>Intro.</p>
<section xml:id="ch7-section-one"><title>One</title><p>a</p><!-- page 102 (PDF 118) --><p>b</p></section></chapter>"""


def run(body, live=None, year=1912, **changes):
    text = f'<chapter xml:id="ch1"><title>T</title><!-- page 1 (PDF 1) --><p>{body}</p></chapter>'
    citing = ci.Volume({"id": "b", "type": "book", "title": "B", "authors": ["B"], "published": {"year": year},
                        "contents": [{"id": "ch1", "title": "T", "pages": "1-2", "status": "listed"}]}, {"ch1": text})
    lib = ci.Library([citing, ci.Volume({**ANNALEN, **changes}, {"riesz-1910": CITED}), ci.Volume(LEBESGUE, {"ch7": LEB7}, chunk=2)])
    out = ci.run(lib, FINDER, live)
    for texts in out.texts.values():
        for t in texts.values():
            ET.fromstring(t)
    return out, out.texts["b"]["ch1"].split("<p>")[1].split("</p>")[0]


BASE = "https://porism-library.org/mathematische-annalen-1910-v69/riesz-1910.html"


def test_a_page_links_to_the_paragraph_where_it_begins():
    out, got = run("Riesz, <pubtitle>Math. Annalen</pubtitle>, 69 (1910), p. 450.")
    assert got == f'Riesz, <url href="{BASE}#riesz-1910-page-450" visual=""><pubtitle>Math. Annalen</pubtitle>, 69 (1910), p. 450</url>.'
    assert '<p xml:id="riesz-1910-page-450">Two' in out.texts[ANNALEN["id"]]["riesz-1910"]
    _, got = run("<pubtitle>Math. Annalen</pubtitle>, 69 (1910), p. 451")
    assert "#riesz-1910-p-known" in got                    # an id that is there is used
    _, got = run("<pubtitle>Math. Annalen</pubtitle>, 69 (1910), p. 449")
    assert f'"{BASE}"' in got                              # the article's first page is the article


def test_without_a_page_the_author_or_the_title_says_which_article():
    assert f'"{BASE}"' in run("Riesz, <pubtitle>Math. Annalen</pubtitle>, Bd. 69")[1]
    out, got = run("see <pubtitle>Math. Annalen</pubtitle>, Bd. 69")
    assert "<url" not in got and "not clear" in out.citations[0].why


def test_no_link_to_another_series_a_later_volume_or_what_is_not_transcribed():
    for body, kw, why in (("<pubtitle>Math. Annalen</pubtitle>, 69 (1890), p. 450", {}, ci.NOT_HELD),
                          ("<pubtitle>Math. Annalen</pubtitle>, 69, p. 450", {"year": 1899}, ci.NOT_HELD),
                          ("<pubtitle>Math. Annalen</pubtitle>, 69, p. 499", {}, ci.WAITING),
                          ("<pubtitle>Math. Annalen</pubtitle>, 70, p. 450", {}, ci.NOT_HELD)):
        out, got = run(body, **kw)
        assert "<url" not in got and out.citations[0].why == why, body


def test_a_link_waits_until_its_place_is_on_the_site():
    body = "<pubtitle>Math. Annalen</pubtitle>, 69 (1910), p. 450"
    out, got = run(body, live=lambda url: "<p>no id</p>")
    assert "<url" not in got and out.waiting_for_site == 1
    assert 'xml:id="riesz-1910-page-450"' in out.texts[ANNALEN["id"]]["riesz-1910"]      # but the id is written
    assert "<url" in run(body, live=lambda url: '<div id="riesz-1910-page-450">')[1]
    assert "<url" not in run("<pubtitle>Math. Annalen</pubtitle>, 69 (1910), p. 449", live=lambda url: None)[1]


def test_a_books_page_counts_only_where_the_edition_is_sure():
    body = "Lebesgue, <pubtitle>Leçons sur l'intégration</pubtitle>, p. 102"
    _, got = run(body)
    assert 'href="https://porism-library.org/lebesgue-integration-1904/ch7-section-one.html#ch7-page-102"' in got
    _, got = run(body, year=1930)                          # after the second edition: the book, not the page
    assert 'href="https://porism-library.org/lebesgue-integration-1904/"' in got


def test_a_second_run_changes_nothing_and_still_counts_the_citation():
    out, _ = run("<pubtitle>Math. Annalen</pubtitle>, 69 (1910), p. 450")
    again = ci.Library([ci.Volume(v.record, out.texts[v.id], chunk=v.chunk) for v in
                        [ci.Volume({"id": "b", "type": "book", "title": "B", "published": {"year": 1912}, "contents": []}, out.texts["b"]),
                         ci.Volume(ANNALEN, out.texts[ANNALEN["id"]])]] )
    second = ci.run(again, FINDER)
    assert second.texts["b"] == out.texts["b"] and [c.why for c in second.citations] == ["already a link"]
    assert "linked" in ci.index_csv(second.citations)
