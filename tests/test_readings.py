import xml.etree.ElementTree as ET

from theon import fixcheck, readings
from theon.jobs import finish
from theon.sources.links import ScanLinks

TEXT = """<chapter xml:id="ch1"><p>
<!-- page 3 (PDF 9) -->
Six numbers such that <!-- READING 1 -->
<me>q = v_1</me> and more<!-- READING 2 -->.
</p></chapter>
"""
Q = [{"verdict": "question", "severity": "meaning", "pdf_page": 9, "reading": 1, "where": "(1)",
      "note": "1 or 4", "reader_note": "Blotted: we read $v_1 < 2$ & not 4."},
     {"verdict": "question", "severity": "minor", "pdf_page": 9, "reading": 2, "reader_note": "x"}]


def test_a_note_stands_at_its_mark_and_links_to_the_question():
    out, made = readings.with_notes(TEXT, "ch1", Q, "https://github.com/o/r/issues/7")
    assert made == [1] and "READING" not in out
    fn = ET.fromstring(out).find(".//fn")
    assert fn.get("{http://www.w3.org/XML/1998/namespace}id") == "ch1-reading-1"
    assert fn.find("m").text == "v_1 < 2" and fn.find("url").get("href").endswith("/7")
    assert "such that<fn" in out
    # A later review numbers its notes after those already there.
    again, _ = readings.with_notes(out.replace(" and more", " and more<!-- READING 1 -->"), "ch1", Q, "u")
    assert 'xml:id="ch1-reading-2"' in again


def test_marks_are_not_stray_edits():
    before = readings.without_marks(TEXT)
    assert fixcheck.unexplained(before, readings.without_marks(TEXT), Q) == []


def test_a_note_the_schema_refuses_is_left_out():
    both = [Q[0], {**Q[1], "severity": "meaning"}]
    assert readings.misplaced(TEXT, "ch1", both, lambda t: True) == set()
    assert readings.misplaced(TEXT, "ch1", both, lambda t: "more<fn" not in t) == {2}


def test_the_issue_is_opened_once(monkeypatch):
    calls, there = [], []
    monkeypatch.setattr(finish.gh, "api_all", lambda path: there)
    monkeypatch.setattr(finish.gh, "api", lambda path, method="GET", body=None:
                        calls.append((method, path, body)) or {"html_url": "u"})
    links = ScanLinks("internet-archive", "x", 10)
    assert finish.ask("o/r", "T", "#5", Q, links) == "u"
    method, _, body = calls[0]
    assert method == "POST" and body["body"].count(finish.MEANING) == 1
    there.append({"number": 7, "title": "T", "body": body["body"], "html_url": "u7"})
    assert finish.ask("o/r", "T", "#5", Q, links) == "u7" and calls[1][0] == "PATCH"
    finish.ask("o/r", "T", "#55", Q, links)
    assert calls[2][0] == "POST"


def test_a_cut_off_photograph_is_fetched_again(monkeypatch, tmp_path):
    import io
    from theon.sources import ia
    answers = [b"\xff\xd8abc", b"\xff\xd8abc\xff\xd9"]
    monkeypatch.setattr(ia.time, "sleep", lambda s: None)
    monkeypatch.setattr(ia, "_open", lambda url: io.BytesIO(answers.pop(0)))
    assert ia.page_photo("x", 9, tmp_path / "f" / "009.jpg")
    assert (tmp_path / "f" / "009.jpg").read_bytes().endswith(b"\xff\xd9") and not answers


def test_a_note_names_a_formula_without_a_number_by_its_label():
    entry = ('<p xml:id="p-1">a</p><md><mrow xml:id="a">x \\tag{14}</mrow><mrow xml:id="b">y</mrow></md>'
             '<md xml:id="c">z \\tag{$\\alpha$}</md><md number="yes"><mrow xml:id="d">w</mrow></md>'
             '<md><mrow xml:id="e">v \\tag*{\\text{[A]}}</mrow></md><theorem xml:id="t"/>')

    def ref(target):
        return readings.plain_ptx(f"[[{target}]]", entry)
    assert ref("a") == '<xref ref="a" text="custom">(14)</xref>'
    assert ref("b") == '<xref ref="b" text="custom">this formula</xref>'
    assert ref("c") == '<xref ref="c" text="custom">(<m>\\alpha</m>)</xref>'
    assert ref("e") == '<xref ref="e" text="custom">[A]</xref>'
    assert ref("p-1") == '<xref ref="p-1" text="custom">this paragraph</xref>'
    # What PreTeXt numbers itself, it also names itself.
    assert ref("d") == '<xref ref="d"/>' and ref("t") == '<xref ref="t"/>'


def test_a_quotation_with_mathematics_in_it_is_marked_whole():
    out = readings.note_ptx("n", 'The original prints "faces $S$", an apparent misprint. The same '
                                 'statement reads "faces of $S$ with points" and “sphere” elsewhere.')
    assert "prints <q>faces <m>S</m></q>, an apparent" in out
    assert "reads <q>faces of <m>S</m> with points</q> and <q>sphere</q> elsewhere" in out
    assert "<q>see <xref " in readings.note_ptx("n", 'Compare "see [[ch1-p]]".', entry='<p xml:id="ch1-p">')
