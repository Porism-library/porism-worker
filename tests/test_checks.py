from theon.checks import check_survey, int_to_roman, ocr_quality, printed_number, roman_to_int, title_on_page

PM = [{"pdf_first": 1, "pdf_last": 4, "printed_first": "i", "style": "roman"},
      {"pdf_first": 5, "pdf_last": 12, "printed_first": "1", "style": "arabic"}]


def survey(**kw):
    s = {"book_id": "b", "pdf_pages": 12, "page_map": PM,
         "contents": [{"id": "ch1", "kind": "chapter", "title": "Introduction", "pages": "1-4", "pdf_pages": "5-8"},
                      {"id": "ch2", "kind": "chapter", "title": "Scales of infinity", "pages": "5-8", "pdf_pages": "9-12"}]}
    s.update(kw)
    return s


def texts():
    t = ["" for _ in range(12)]
    t[0] = "iii"
    for p in range(5, 13):
        t[p - 1] = f"{p - 4}\nbody text\nmore\n"
    t[4] = "1\nCHAPTER I\nINTRODUCTION\n" + t[4]
    t[8] = "5\nCHAPTER II\nSCALES OF INFINITY\n"
    return t


def test_roman():
    assert roman_to_int("xiv") == 14 and int_to_roman(14) == "xiv"


def test_printed_number():
    assert printed_number(PM, 3) == "iii"
    assert printed_number(PM, 5) == "1"
    assert printed_number(PM, 12) == "8"


def test_good_survey_passes():
    r = check_survey(survey(), 12, texts(), {"ch1"})
    assert r.ok, r.errors
    assert not any("title" in w for w in r.warnings)


def test_page_range_must_agree_with_map():
    s = survey()
    s["contents"][1]["pages"] = "6-8"
    r = check_survey(s, 12)
    assert any("which the page map numbers 5" in e for e in r.errors)


def test_overlap_and_bounds():
    s = survey()
    s["contents"][1]["pdf_pages"] = "7-13"
    r = check_survey(s, 12)
    assert any("outside" in e for e in r.errors)
    s["contents"][1]["pdf_pages"] = "7-12"
    s["contents"][1]["pages"] = "3-8"
    r = check_survey(s, 12)
    assert any("overlaps" in e for e in r.errors)


def test_bad_ids_and_kinds():
    s = survey()
    s["contents"][0]["id"] = "Chapter 1"
    s["contents"][1]["kind"] = "section"
    r = check_survey(s, 12)
    assert len(r.errors) == 2


def test_wrong_map_is_caught_by_printed_numbers():
    s = survey(page_map=[{"pdf_first": 5, "pdf_last": 12, "printed_first": "3", "style": "arabic"}])
    for e in s["contents"]:
        e.pop("pages")
    r = check_survey(s, 12, texts())
    assert any("probably off" in e for e in r.errors)


def test_existing_ids_reported():
    r = check_survey(survey(), 12, None, {"ch1", "preface"})
    assert any("preface" in w for w in r.warnings)


def test_title_match_tolerates_ocr():
    assert title_on_page("Introduction", "1\nCHAPTER I\nINTRODUCTI0N\n") > 0.8


def test_ocr_quality_judges_prose_only():
    rows = ["page\tblock\tline\tconf\tleft\ttop\twidth\theight\ttext"]
    for p in range(1, 7):
        rows += [f"{p}\t1\t1\t{90 if p != 3 else 60}\t0\t0\t1\t1\tinfinity" for _ in range(25)]
        rows += [f"{p}\t1\t1\t10\t0\t0\t1\t1\t$(x)" for _ in range(200)]     # mathematics: ignored
    q = ocr_quality("\n".join(rows))
    assert q["median_prose_confidence"] == 90 and q["weak_pages"] == [3]
    assert ocr_quality(rows[0])["median_prose_confidence"] is None


def test_real_scan_hardy():
    """The Hardy scan's own OCR text, with a survey written by hand from it."""
    from pathlib import Path
    from theon.record import yaml
    here = Path(__file__).parent / "fixtures"
    s = yaml().load((here / "hardy-survey.yml").read_text())
    texts = (here / "hardy-original.txt").read_text().split("\f")
    r = check_survey(s, 84, texts, {"ch1"})
    assert r.ok, r.errors
    assert r.facts["page_numbers_found"].startswith("6")
    # Shift the arabic numbering by one page, a classic survey mistake: caught.
    s["page_map"][1]["pdf_first"] = 16
    for e in s["contents"]:
        e.pop("pages")
    assert any("probably off" in e for e in check_survey(s, 84, texts).errors)


def test_inferred_front_matter_numbers():
    pm = [{"pdf_first": 1, "pdf_last": 4, "printed_first": "i", "style": "roman", "inferred": True},
          {"pdf_first": 5, "pdf_last": 12, "printed_first": "1", "style": "arabic"}]
    assert printed_number(pm, 3) == "[iii]"
    s = survey(page_map=pm)
    s["contents"].insert(0, {"id": "preface", "kind": "front-matter", "title": "Preface",
                             "pages": "[iii]-[iv]", "pdf_pages": "3-4"})
    r = check_survey(s, 12, texts())
    assert r.ok, r.errors
    s["contents"][0]["pages"] = "iii-iv"          # unbracketed, but the map says inferred
    assert not check_survey(s, 12).ok


def test_page_map_off_by_one_is_named():
    pm = [{"pdf_first": 1, "pdf_last": 4, "printed_first": "i", "style": "roman"},
          {"pdf_first": 6, "pdf_last": 12, "printed_first": "1", "style": "arabic"}]   # truly starts at 5
    t = ["" for _ in range(12)]
    for p in range(5, 13):
        t[p - 1] = f"{p - 4}\\nbody text\\n"
    r = check_survey(survey(page_map=pm), 12, t)
    msg = " ".join(r.errors)
    assert "probably off by -1" in msg


def test_numbers_found_in_the_library_layer_count():
    blank = ["" for _ in range(12)]
    r = check_survey(survey(), 12, blank, library_texts=texts())
    assert not any("page map" in e for e in r.errors)


def test_poorly_read_numbers_with_no_better_shift_only_warn():
    t = texts()
    for p in (6, 7, 10, 11):              # half the arabic numbers unread
        t[p - 1] = "body text\n"
    r = check_survey(survey(), 12, t)
    assert not any("page map" in e for e in r.errors)
    assert any("page map" in w for w in r.warnings)


def test_glyph_census_is_checked():
    good = survey(conventions=[{"glyphs": "a / α", "rule": "tail", "reference_pdf_pages": [6], "settled": True},
                               {"glyphs": "v / ν", "rule": "unclear", "settled": False}])
    r = check_survey(good, 12, texts())
    assert r.ok and r.facts["conventions"] == 2 and r.facts["conventions_unsettled"] == 1
    bad = survey(conventions=[{"glyphs": "a / α", "rule": "tail", "reference_pdf_pages": [99]}])
    assert not check_survey(bad, 12, texts()).ok
    assert any("glyph census" in w for w in check_survey(survey(), 12, texts()).warnings)
    assert any("no crops" in w and "a / α" in w and "v / ν" not in w for w in r.warnings)
    crops = survey(conventions=[{"glyphs": "a / α", "rule": "tail", "settled": True,
                                 "crops": [{"pdf_page": 6, "box": [108, 308, 112, 30], "shows": "a"}]}])
    r = check_survey(crops, 12, texts())
    assert r.ok and not any("no crops" in w for w in r.warnings)
    crops["conventions"][0]["crops"][0]["box"] = [108, 308, 112]
    assert not check_survey(crops, 12, texts()).ok


def test_html_chunking():
    r = check_survey(survey(), 12, texts())
    assert r.facts["html_chunking"] == 1 and any("html_chunking" in w for w in r.warnings)
    r = check_survey(survey(html_chunking={"level": 1, "reason": "short chapters"}), 12, texts())
    assert r.ok and not any("html_chunking" in w for w in r.warnings)
    r = check_survey(survey(html_chunking={"level": 2, "reason": "long sections"}), 12, texts())
    assert r.ok and any("differs" in w for w in r.warnings)
    assert not check_survey(survey(html_chunking={"level": 3}), 12, texts()).ok
    r = check_survey(survey(html_chunking={"level": 1, "reason": "short", "section_list": "all"}), 12, texts())
    assert r.ok and r.facts["section_list"] == "all"
    r = check_survey(survey(html_chunking={"level": 1, "reason": "short"}), 12, texts())
    assert r.facts["section_list"] == "titled"
    assert not check_survey(survey(html_chunking={"level": 1, "reason": "short", "section_list": "yes"}), 12, texts()).ok
    long = [{"id": f"ch{i}", "kind": "chapter", "title": "x", "pdf_pages": f"{i*40}-{i*40+39}"} for i in range(1, 4)]
    from theon.checks import suggest_chunking
    assert suggest_chunking(long) == 2


def with_parts(*kinds):
    s = survey()
    s["contents"] = [{"id": f"e{i}", "kind": k, "title": "T", "pages": f"{i}-{i}", "pdf_pages": f"{i + 4}-{i + 4}"}
                     for i, k in enumerate(kinds, 1)]
    return check_survey(s, 12).errors


def test_parts_hold_chapters():
    assert with_parts("front-matter", "part", "chapter", "chapter", "part", "chapter", "appendix") == []
    assert any("e1 has no chapter before the next part" in e for e in with_parts("part", "part", "chapter"))
    assert any("e3 has no chapter after it" in e for e in with_parts("part", "chapter", "part", "appendix"))
    assert any("before the first part" in e for e in with_parts("chapter", "part", "chapter"))


def test_a_page_map_segment_without_numbers():
    def with_last(**seg):
        return survey(pdf_pages=13, page_map=PM + [{"pdf_first": 13, "pdf_last": 13, **seg}])
    assert check_survey(with_last(style="none"), 13, texts() + [""]).ok
    # A fixing agent wrote this one, and the check crashed on it (catalog PR 2570).
    r = check_survey(with_last(printed_first="", style="unnumbered"), 13, texts() + [""])
    assert any("page_map[2]: style 'unnumbered'" in e and "none" in e for e in r.errors)
    assert printed_number([{"pdf_first": 1, "pdf_last": 1, "printed_first": "?", "style": "roman"}], 1) is None
