from importlib import resources

from theon import corrections, readings, fixcheck
from theon.jobs import fix
from theon.jobs.finish import comment_md
from theon.sources.links import ScanLinks

ENTRY = r"""<chapter xml:id="ch9">
<!-- page 102 (PDF 126) -->
<p>Now tben<!-- CORRECTED 1 --> we have, since<!-- CORRECTED 2 -->
<!-- Original: (325) -->
<!-- As printed: a plus, where a minus is meant -->
<md xml:id="ch9-eq-325" number="yes">\frac{\psi + \bar{\epsilon}}{\Theta} = \bar{\eta},</md>
the rest.<fn xml:id="ch9-fn-1">Author's.</fn></p>
<p><md xml:id="ch9-eq-331" number="yes">d\psi = \Theta\, d\bar{\eta}</md></p>
</chapter>
"""


def word(**kw):
    return {"verdict": "misprint", "correction": 1, "pdf_page": 126, "where": "l. 3", "severity": "minor",
            "source": "page", "printed": "Now tben", "corrected": "Now then", "prints": '"tben"', "means": '"then"',
            "note": "printed so", **kw}


def sign(**kw):
    return {"verdict": "misprint", "correction": 2, "pdf_page": 126, "where": "(325)", "severity": "meaning",
            "source": "page", "printed": r"\psi + \bar{\epsilon}", "corrected": r"\psi - \bar{\epsilon}",
            "prints": r"$\psi + \bar{\epsilon}$", "means": r"$\psi - \bar{\epsilon}$",
            "reason": "Equation [[ch9-eq-331]] requires the minus sign.", "note": "a plus", **kw}


def check(**kw):
    return {"place": 2, "page_prints_it": True, "misprint": True, "certain": True,
            "corrected": r"\psi - \bar\epsilon".replace(r"\bar\epsilon", r"\bar{\epsilon}"), "why": "(331)", **kw}


def settle(ds, second=None, valid=lambda t: True, text=ENTRY, **kw):
    return corrections.settle(text, "ch9", ds, valid, second, log=lambda *_: None, **kw)


def test_a_word_and_an_agreed_formula_are_corrected_with_notes():
    ds, seen = [word(), sign()], []
    out = settle(ds, lambda asked: seen.extend(asked) or [check()])
    assert 'Now then<fn xml:id="ch9-corrected-1">The original prints <q>tben</q>, an apparent typo for <q>then</q>.</fn> we' in out
    assert r"\frac{\psi - \bar{\epsilon}}" in out and "CORRECTED" not in out
    assert (r'<fn xml:id="ch9-corrected-2">The original prints <m>\psi + \bar{\epsilon}</m>, an apparent misprint for '
            r'<m>\psi - \bar{\epsilon}</m>. '
            r'Equation <xref ref="ch9-eq-331"/> requires the minus sign.</fn>') in out
    # Only the formula goes to the second agent, which is not told the correction or the reason.
    assert [p["place"] for p in seen] == [2]
    assert set(seen[0]) == {"place", "pdf_page", "where", "printed"}
    assert ds[1]["confirmed"]
    # The review of a fix accounts for the change by the decision; the structure is the same.
    before = corrections.without_marks(ENTRY)
    assert not fixcheck.unexplained(before, out, ds, ("fixed", "misprint")) and fixcheck.unexplained(before, out, ds)
    assert fix.structure(before) == fix.structure(out)


def test_a_note_says_what_the_misprint_stands_for_unless_it_does_so_already():
    assert corrections.note(word()) == 'The original prints "tben", an apparent typo for "then".'
    assert corrections.note(word(prints="no closing parenthesis", means="a closing parenthesis")) == (
        "The original prints no closing parenthesis, an apparent typo.")
    assert corrections.note(word(prints="$x$ in the exponent", means="$z$", reason="")) == (
        "The original prints $x$ in the exponent, an apparent misprint for $z$.")


def test_the_second_agent_sees_no_hint():
    text = corrections.blind(ENTRY.replace("(325) -->", "(325); printed with a plus -->"))
    assert "As printed" not in text and "a plus" not in text and "CORRECTED" not in text
    assert "page 102 (PDF 126)" in text and "Original: (325)" in text


def test_a_formula_not_agreed_stays_as_printed_with_a_note_of_the_doubt():
    for c in (check(misprint=False), check(certain=False), check(page_prints_it=False),
              check(corrected=r"\psi + \epsilon"), check(place=9)):
        ds = [sign()]
        out = settle(ds, lambda asked: [c])
        assert r"\psi + \bar{\epsilon}" in out and "<!-- READING 1 -->" in out and "corrected-" not in out
        assert ds[0]["verdict"] == "question" and ds[0]["reading"] == 1
        assert ds[0]["reader_note"].startswith(r"The original prints $\psi + \bar{\epsilon}$, perhaps a misprint for")


def test_spacing_and_needless_braces_are_no_disagreement():
    n = corrections.normal
    assert n(r"\left( x_{1} \right)\, y") == n("(x_1) y") and n(r"a \lt b") == n("a &lt; b")
    assert n(r"\nu h") != n(r"\nuh") and n("x^{12}") != n("x^12") and n("x_{1}") != n("x_{2}")
    assert n(r"a \ltimes b") != n(r"a < imes b")


def test_the_authors_errata_need_no_second_agent():
    ds = [sign(source="errata", reason="")]
    def nobody(asked):
        raise AssertionError("asked")
    out = settle(ds, nobody)
    assert "The author's own list of errata corrects it to <m>\\psi - \\bar{\\epsilon}</m>.</fn>" in out and "apparent" not in out
    survey = {"contents": [{"id": "ch1", "title": "One", "pdf_pages": "1-2"},
                           {"id": "back", "title": "Berichtigungen", "pdf_pages": "9"}]}
    assert corrections.errata_entries(survey) == [{"entry": "back", "pdf_pages": "9"}]


def test_what_the_worker_cannot_do_is_left_as_printed():
    bare = corrections.without_marks(ENTRY)
    for bad in (sign(printed=r"\Theta", corrected=r"\Phi"), sign(correction=7), sign(prints=""),
                sign(corrected=r"\psi + \bar{\epsilon}"), sign(reason="See [[ch1-eq-1]]."),
                sign(printed="the rest.", corrected="the <em>rest</em>.")):
        ds = [bad]
        out = settle(ds, lambda asked: [check()])
        assert ds[0]["verdict"] == "question"
        assert corrections.readings.without_marks(corrections.without_marks(out)) == bare
    # A number in the prose counts as a formula; a fix job leaves what fails to a person.
    assert corrections.is_formula({"printed": "page 12", "corrected": "page 21"}, "see page 12")
    ds = [sign(correction=7)]
    settle(ds, verdict="person")
    assert ds[0]["verdict"] == "person" and "reading" not in ds[0]


def test_never_a_correction_without_its_note():
    ds = [word(), sign()]
    out = settle(ds, lambda asked: [check()], valid=lambda t: "corrected-2" not in t and "minus sign.</fn>" not in t)
    assert "Now then<fn" in out and r"\psi + \bar{\epsilon}" in out and "READING" not in out
    assert [d["verdict"] for d in ds] == ["misprint", "question"]


def test_the_pull_request_lists_what_was_corrected():
    md = comment_md("ch9", [{"agent": "claude", "findings": 1}], [sign()], True,
                    ScanLinks("internet-archive", "x", 200), "")
    assert "Slips of the original" in md and r"Corrected from $\psi + \bar{\epsilon}$ to" in md


def test_the_prompts_agree_with_the_code():
    text = {n: resources.files("theon").joinpath(f"prompts/{n}.md").read_text()
            for n in ("fix", "fix-report", "review-fix", "review", "second-look")}
    for n in ("fix", "fix-report"):
        assert all(w in text[n] for w in ("<!-- CORRECTED 1 -->", "printed:", "corrected:", "prints:", "means:", "[["))
    assert all("-corrected-" in text[n] for n in ("fix", "fix-report", "review-fix", "review"))
    assert all(w in text["second-look"] for w in ("page_prints_it", "misprint:", "certain:", "places.yml"))


def test_an_accent_with_and_without_braces_is_the_same():
    assert corrections.normal(r"\Delta_{\dot q}") == corrections.normal(r"\Delta_{\dot{q}}")
    assert corrections.normal(r"\bar{q}") != corrections.normal(r"\dot{q}")
    assert corrections.normal(r"\bar{pq}") != corrections.normal(r"\bar{p}q")


def test_a_note_has_plain_apostrophes():
    assert "the p's" in readings.note_ptx("x", "over the p\u2019s")


def test_a_missing_space_between_words_is_a_change():
    d = {"printed": "attract eachother", "corrected": "attract each other", "correction": 1, "prints": "x", "means": "y"}
    assert corrections.unusable(d, "will attract eachother<!-- CORRECTED 1 -->") is None
    d = {**d, "printed": "\\alpha x", "corrected": "\\alpha\\, x"}
    assert "nothing" in corrections.unusable(d, "\\alpha x<!-- CORRECTED 1 -->")


def test_a_note_in_a_table_is_a_table_note():
    d = {"verdict": "misprint", "correction": 1, "printed": "5677", "corrected": "5627", "prints": "5677", "means": "5627"}
    text = "<tabular><row><cell>5677<!-- CORRECTED 1 --></cell></row></tabular>"
    out = corrections.made(text, "tables", [d])
    assert "<cell>5627<tn>Corrected (Porism note, not in the original). The original prints 5677" in out
    assert out.endswith("</tn></cell></row></tabular>") and "<fn" not in out


def test_a_wrong_reference_is_corrected_with_its_target():
    text = ('<article><p xml:id="s3">a</p><p xml:id="s4">b</p><p>gegen <xref ref="s4" text="custom">Satz 4</xref>'
            '<!-- CORRECTED 1 -->.</p></article>')
    def slip(to="s3"):
        return word(severity="meaning", printed='<xref ref="s4" text="custom">Satz 4</xref>',
                    corrected=f'<xref ref="{to}" text="custom">Satz 3</xref>', prints='"Satz 4"', means='"Satz 3"')
    # The second reviewer gives the words; the target is this decision's.
    seen = check(place=1, corrected='<xref ref="s4" text="custom">Satz 3</xref>')
    d = slip()
    out = settle([d], lambda asked: [seen], text=text)
    assert '<xref ref="s3" text="custom">Satz 3</xref><fn xml:id="ch9-corrected-1">' in out and d["verdict"] == "misprint"
    d = slip("s9")
    assert "Satz 4</xref>" in settle([d], lambda asked: [seen], text=text) and d["verdict"] == "question"
