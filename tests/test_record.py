from theon.record import dumps, merge_contents, yaml

REC = """id: hardy
title: "Orders of Infinity"
survey: {done: false}
status: in-progress
contents:
  - id: ch1
    kind: chapter
    number: "I"
    title: Introduction
    pages: "1-4"
    status: in-progress
    note: Drafted.
editions: []
"""


def test_merge_keeps_people_and_adds_wanted():
    rec = yaml().load(REC)
    survey = {"contents": [
        {"id": "ch1", "kind": "chapter", "number": "I", "title": "Introduction", "pages": "1-5", "pdf_pages": "9-13"},
        {"id": "ch2", "kind": "chapter", "number": "II", "title": "Scales of infinity", "pages": "6-12", "pdf_pages": "14-20"},
    ]}
    notes = merge_contents(rec, survey, 1)
    text = dumps(rec)
    assert text.startswith(REC.split("contents:")[0].replace("{done: false}", "{done: true, issue: 1}"))
    assert '  - id: ch2\n    kind: chapter\n    number: "II"' in text
    assert "survey: {done: true, issue: 1}" in text
    assert rec["contents"][0]["status"] == "in-progress" and rec["contents"][0]["pages"] == "1-4"
    assert rec["contents"][1]["status"] == "wanted" and rec["contents"][1]["number"] == "II"
    assert "pdf_pages" not in text
    assert len(notes) == 1 and "1-5" in notes[0]
    assert 'title: "Orders of Infinity"' in text


def test_record_scan():
    from theon.record import record_scan
    rec = yaml().load("scans:\n  - provider: internet-archive\n    provider_id: cu1\n    note: x\n")
    record_scan(rec, "internet-archive", "cu1", "a" * 64, 80)
    assert "    pages: 80\n    quality: {gate: pass}\n" in dumps(rec)


def test_pages_that_are_not_a_range_are_left_out():
    # "unnumbered" for a divisional title failed the catalog's validation (catalog PR 385).
    rec = yaml().load("id: x\ncontents: []\n")
    pages = {"works": "unnumbered", "ch1": "1–55", "intro": "xv", "pref": "[v]-[viii]", "toc": None}
    merge_contents(rec, {"contents": [
        {"id": i, "kind": "part", "title": i, "pages": p, "pdf_pages": "1-2"} for i, p in pages.items()]}, 1)
    got = {e["id"]: e.get("pages") for e in rec["contents"]}
    assert got == {"works": None, "ch1": "1-55", "intro": "xv", "pref": "[v]-[viii]", "toc": None}
    assert "unnumbered" not in dumps(rec)
