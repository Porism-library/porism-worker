import xml.etree.ElementTree as ET

from theon import xrefs

CH1 = """<chapter xml:id="ch1"><title>One</title>
<!-- Original: § 5·3 --> <!-- small type -->
<section xml:id="ch1-section-limits"><title>Limits</title>
  <p xml:id="ch1-p-first">By BODY and so on.</p></section>
</chapter>
"""
CH2 = """<chapter xml:id="ch2"><title>Two</title>
<!-- Original: § 5·32 -->
<section xml:id="ch2-section-test"><title>A test</title>
  <!-- Original: Ex. 1 --><exercise xml:id="ch2-ex-a"><statement><p>x</p></statement></exercise>
  <!-- Original: Theorem 4 --><theorem xml:id="ch2-thm-four"><statement><p>x</p></statement></theorem>
  <!-- Original: 78) --><p><md>x</md></p>
  <!-- Original: (9) --><md>y</md>
</section>
<!-- Original: § 5·4 --> <section xml:id="ch2-section-other"><title>Other</title>
  <!-- Original: footnote 60 --><p>z<fn xml:id="ch2-fn-60">n</fn></p>
  <!-- Original: Ex. 2 --><exercise xml:id="ch2-ex-b"><statement><p>x</p></statement></exercise>
  <!-- Original: Theorem 7 --><theorem xml:id="ch2-thm-7a"><statement><p>x</p></statement></theorem>
  <!-- Original: Theorem 7 --><theorem xml:id="ch2-thm-7b"><statement><p>x</p></statement></theorem>
</section>
</chapter>
"""
CH3 = '<chapter xml:id="ch3"><title>Three</title><p>Not yet transcribed.</p></chapter>'


def run(body, **kw):
    texts = {"ch1": CH1.replace("BODY", body), "ch2": CH2, "ch3": CH3}
    res = xrefs.link(texts, numbers={"ch1": "I", "ch2": "II", "ch3": "III"}, **kw)
    for t in res.texts.values():
        ET.fromstring(t.encode())
    got = res.texts["ch1"].split("By ", 1)[1].split(" and so on")[0]
    return got, res


def test_a_named_section_becomes_a_link_and_the_words_stay():
    got, res = run("§ 5·32<!-- XREF: ch2, § 5·32 -->")
    assert got == '<xref ref="ch2-section-test" text="custom">§ 5·32</xref>'
    assert len(res.links) == 1 and not res.left and res.changed({"ch1": "", "ch2": CH2, "ch3": CH3}) == ["ch1"]
    # A second run finds nothing to do.
    assert not xrefs.link(res.texts).links


def test_several_numbers_are_linked_together_or_not_at_all():
    got, _ = run("§§ 5·4, 5·32<!-- XREF: ch2, §§ 5·4, 5·32 -->")
    assert got == ('<xref ref="ch2-section-other" text="custom">§§ 5·4</xref>, '
                   '<xref ref="ch2-section-test" text="custom">5·32</xref>')
    body = "§§ 5·4, 5·9<!-- XREF: ch2, §§ 5·4, 5·9 -->"
    got, res = run(body)
    assert got == body and "no element(s) labelled § 5·9" in res.left[0].reason


def test_a_number_is_never_taken_from_a_longer_one_or_from_another_thing():
    for body in ("§ 5·41<!-- XREF: ch2, § 5·4 -->", "p. 4<!-- XREF: ch2, Theorem 4 -->",
                 "Theorem 14<!-- XREF: ch2, Theorem 4 -->"):
        got, res = run(body)
        assert got == body and "do not carry the number" in res.left[0].reason, body


def test_what_is_not_settled_stays_a_comment():
    for body, why in (("§ 1<!-- XREF: ch3, § 1 -->", "not transcribed yet"),
                      ("Theorem 7<!-- XREF: ch2, Theorem 7 -->", "2 element(s)"),
                      ("p. 9<!-- XREF: page 9 (PDF 21), ch2 -->", "a page number"),
                      ("*117·2<!-- XREF: *117·2, in Volume II, not in this book -->", "outside this book"),
                      ("§ 5·4<!-- XREF: probably § 5·4 (ch2) -->", "not sure"),
                      ("§ 5·4<!-- XREF: § 5·4 -->", "names no entry")):
        got, res = run(body)
        assert got == body and why in res.left[0].reason and not res.links, (body, res.left)


def test_an_exercise_must_stand_in_the_section_the_comment_names():
    got, _ = run("§ 5·4, Ex. 2<!-- XREF: ch2, § 5·4, Ex. 2 -->")
    assert got.count("<xref") == 2 and "ch2-ex-b" in got
    # The entry's only labelled Ex. 1 is in § 5·32, not in § 5·4: only the section is linked.
    got, _ = run("§ 5·4, Ex. 1<!-- XREF: ch2, § 5·4, Ex. 1 -->")
    assert got == '<xref ref="ch2-section-other" text="custom">§ 5·4</xref>, Ex. 1'


def test_explicit_ids_chapters_and_page_words():
    assert run("p. 30<!-- XREF: page 30 (PDF 44), the test, ch2-section-test -->")[0] == \
        '<xref ref="ch2-section-test" text="custom">p. 30</xref>'
    assert run("Chapter II<!-- XREF: ch2 -->")[0] == '<xref ref="ch2" text="custom">Chapter II</xref>'
    assert run("Chapter III<!-- XREF: ch2 -->")[1].left


def test_labels_written_as_mathematics():
    fn = '<!-- Original: footnote 60 --><fn xml:id="ch2-fn-60">n</fn>'
    global CH2
    old, CH2 = CH2, CH2.replace('<!-- Original: footnote 60 --><p>z<fn xml:id="ch2-fn-60">n</fn></p>', f"<p>z{fn}</p>")
    try:
        assert run("Elliott<m>{}^{60}</m><!-- XREF: footnote 60 of Chapter II (ch2) -->")[0] == \
            'Elliott<xref ref="ch2-fn-60" text="custom"><m>{}^{60}</m></xref>'
    finally:
        CH2 = old


def test_a_display_without_an_id_gets_one():
    got, res = run("(9)<!-- XREF: ch2, equation (9) -->")
    assert got == '<xref ref="ch2-eq-9" text="custom">(9)</xref>'
    assert '<md xml:id="ch2-eq-9">y</md>' in res.texts["ch2"] and res.ids_added == ["ch2-eq-9"]


def test_two_references_in_one_comment_can_part():
    got, res = run("§ 5·4 and § 1<!-- XREF: ch2, § 5·4; ch3, § 1 -->")
    assert got == '<xref ref="ch2-section-other" text="custom">§ 5·4</xref> and § 1<!-- XREF: ch3, § 1 -->'
    assert "1 reference(s)" in xrefs.report_md(res) and "not transcribed yet" in xrefs.report_md(res)


def test_principia_series():
    star = ('<chapter xml:id="star-50"><title>x</title><!-- Original: *50·64 --><p xml:id="star-50-prop-50-64">a</p>'
            '<!-- Original: *50·65 --><p xml:id="star-50-prop-50-65">b</p>'
            '<!-- Original: *50·64, stated in the summary --><p>c</p></chapter>')
    user = '<chapter xml:id="star-9"><title>x</title><p>By *50·64·65<!-- XREF: *50·64 and *50·65, in star-50 --></p></chapter>'
    res = xrefs.link({"star-50": star, "star-9": user})
    assert ('<xref ref="star-50-prop-50-64" text="custom">*50·64</xref>'
            '<xref ref="star-50-prop-50-65" text="custom">·65</xref>') in res.texts["star-9"]


def test_no_link_inside_a_title_or_a_link_or_across_entries():
    texts = {"ch1": '<chapter xml:id="ch1"><title>After § 5·4<!-- XREF: ch2, § 5·4 --></title><p>x</p></chapter>', "ch2": CH2}
    assert "may not stand here" in xrefs.link(texts).left[0].reason
    assert "another entry" in run("§ 5·4<!-- XREF: ch2, § 5·4 -->", within=True)[1].left[0].reason
