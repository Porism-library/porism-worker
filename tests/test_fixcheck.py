from theon import fixcheck

BEFORE = """<section xml:id="x-1">
<!-- page 5 (PDF 19) -->
<p>If <m>f \\prec g</m> then</p>
<md>f &lt; g</md>
<!-- page 6 (PDF 20) -->
<p>The cquation holds.</p>
<!-- page 7 (PDF 21) -->
<p>Hence the result.</p>
<!-- page 8 (PDF 22) -->
<p>Further remarks.</p>
</section>
"""


def test_a_fix_on_its_page_is_explained():
    after = BEFORE.replace("cquation", "equation")
    decisions = [{"pdf_page": 20, "verdict": "fixed"}]
    assert len(fixcheck.changes(BEFORE, after)) == 1
    assert fixcheck.unexplained(BEFORE, after, decisions) == []
    assert fixcheck.unmade(BEFORE, after, decisions) == []


def test_an_edit_no_finding_names_is_reported():
    after = BEFORE.replace("cquation", "equation").replace("Further remarks", "Further remark")
    decisions = [{"pdf_page": 20, "verdict": "fixed"}, {"pdf_page": 22, "verdict": "rejected"}]
    stray = fixcheck.unexplained(BEFORE, after, decisions)
    assert [c["pdf_pages"] for c in stray] == [[22]]
    assert "Further remark" in fixcheck.report_md(stray, [])


def test_a_fix_that_was_not_made_is_reported():
    decisions = [{"pdf_page": 19, "verdict": "fixed", "where": "display", "note": "prec"}]
    assert fixcheck.unmade(BEFORE, BEFORE, decisions) == decisions
    assert "unchanged" in fixcheck.report_md([], decisions)


def test_white_space_is_not_a_change_and_a_paragraph_may_run_over_the_break():
    after = BEFORE.replace("<p>Hence the result.</p>", "<p>Hence\n  the result.</p>")
    assert fixcheck.changes(BEFORE, after) == []
    after = BEFORE.replace("f \\prec g", "f \\succ g")
    assert fixcheck.unexplained(BEFORE, after, [{"pdf_page": 20, "verdict": "fixed"}]) == []
    assert fixcheck.report_md([], []) == ""
