import pytest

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


# What an agent wrote about Riemann's Selbstanzeige: primes of LaTeX as they are, in single quotes.
WITH_PRIMES = r"""entry: ch5
decisions:
  - pdf_page: 103
    where: "Anmerkung (2), 'in dem Viereck'"
    printed: 'a_{\gamma}'
    reason: 'The list names $\alpha_{\beta}, \ldots, \alpha'_{\gamma'}$ of Anmerkung (1).'
    means: '$f''$ and $g'$'
    note: 'it''s right, on
      two lines'
    prints: 'x''y'        # a comment
  - 'a list's item'
summary: "Both are slips."
"""


def test_apostrophes_in_single_quotes_are_mended(tmp_path):
    from theon.record import load_written, yaml
    with pytest.raises(Exception):
        yaml().load(WITH_PRIMES)
    f = tmp_path / "resolution.yml"
    f.write_text(WITH_PRIMES)
    d, item = load_written(f)["decisions"]
    assert d["reason"] == r"The list names $\alpha_{\beta}, \ldots, \alpha'_{\gamma'}$ of Anmerkung (1)."
    assert d["means"] == "$f''$ and $g'$"            # a double prime stays one
    assert d["note"] == "it's right, on two lines" and d["prints"] == "x'y" and d["printed"] == r"a_{\gamma}"
    assert d["where"] == "Anmerkung (2), 'in dem Viereck'" and item == "a list's item"
    assert yaml().load(f.read_text())["decisions"][0]["means"] == "$f''$ and $g'$"      # mended in the file too


def test_a_string_that_ends_in_a_prime_and_one_over_several_lines(tmp_path):
    from theon.record import parse_written
    data, _ = parse_written("means: '$\\alpha''\nwhy: 'the root's sign,\n  and its root''s'\nn: 1\n")
    assert data == {"means": "$\\alpha'", "why": "the root's sign, and its root''s", "n": 1}


def test_a_lone_double_mark_in_a_broken_list_is_not_guessed_at(tmp_path):
    from theon.record import load_written
    f = tmp_path / "x.yml"
    broken = "printed: '$b_{\\iota}$'\ncorrected: '$b_{\\iota''}$'\nreason: '$a'$ is meant'\n"
    f.write_text(broken)
    with pytest.raises(Exception):      # a double prime, or a prime written by YAML's rule?
        load_written(f)
    assert f.read_text() == broken


def test_a_list_that_parses_is_left_alone_and_a_broken_one_still_fails(tmp_path):
    from theon.record import load_written
    f = tmp_path / "x.yml"
    f.write_text("a: 'it''s'   # as it's written\n")
    assert load_written(f) == {"a": "it's"} and f.read_text() == "a: 'it''s'   # as it's written\n"
    f.write_text("a: [1, 2\nb: 'it's'\n")
    with pytest.raises(Exception):
        load_written(f)
    assert f.read_text() == "a: [1, 2\nb: 'it's'\n"


def test_a_block_whose_first_line_is_indented_most_is_mended(tmp_path):
    # Codex's findings on Newton's Principia, PR 12.
    from theon.record import load_written, yaml
    f = tmp_path / "findings.yml"
    f.write_text("findings:\n  - pdf_page: 209\n    transcribed: |-\n              Make $\\alpha$ \"\\beta\" as the\n"
                 "          </p>\n\n        <figure>\n    scan_shows: \"$\\psi$\"\n  - pdf_page: 210\nsummary: \"x\"\n")
    with pytest.raises(Exception):
        yaml().load(f.read_text())
    got = load_written(f)
    first, second = got["findings"]
    assert first["transcribed"] == "      Make $\\alpha$ \"\\beta\" as the\n  </p>\n\n<figure>"
    assert first["scan_shows"] == "$\\psi$" and second["pdf_page"] == 210 and got["summary"] == "x"
    assert yaml().load(f.read_text()) == got


def test_text_after_the_closing_mark_of_a_string_is_kept(tmp_path):
    # Claude's findings on Newton's Principia, PR 28.
    from theon.record import load_written, parse_written
    f = tmp_path / "findings.yml"
    f.write_text("findings:\n  - where: \"Figure 2\"   # a remark\n    transcribed: \"Circles F, G.\"  (Figure 2: \"five $\\psi$\")\n  - \"c\" or d\n")
    first, second = load_written(f)["findings"]
    assert first == {"where": "Figure 2", "transcribed": "\"Circles F, G.\"  (Figure 2: \"five $\\psi$\")"}
    assert second == '"c" or d'
    with pytest.raises(Exception):          # is the formula \psi, or a line break and psi?
        parse_written("a: \"$\\\\psi$\" (so printed)\n")
