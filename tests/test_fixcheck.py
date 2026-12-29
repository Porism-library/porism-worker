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


def test_one_decision_may_cover_several_pages():
    after = BEFORE.replace("cquation", "equation").replace("Further remarks", "Further remark")
    listed = [{"pdf_page": 20, "pdf_pages": [20, 22], "verdict": "fixed"}]
    named = [{"pdf_page": 20, "verdict": "fixed", "note": "same fix on PDF 22 and PDF 30"}]
    assert fixcheck.decision_pages(named[0]) == {20, 22, 30}
    assert fixcheck.decision_pages({"where": "PDF 449, 474"}) == {449, 474}
    for decisions in (listed, named):
        assert fixcheck.unexplained(BEFORE, after, decisions) == []
        assert fixcheck.unmade(BEFORE, after, decisions) == []


def test_a_fix_of_one_space_was_made():
    before = BEFORE.replace("Hence the result.", "<m>x</m>,<pubtitle>Annals</pubtitle>")
    after = before.replace(",<pubtitle>", ", <pubtitle>")
    decisions = [{"pdf_page": 21, "verdict": "fixed"}]
    assert fixcheck.unmade(before, after, decisions) == []
    # Nor is it an edit to report where no decision names it; and lines broken elsewhere fix nothing.
    assert fixcheck.unexplained(before, after, []) == []
    assert fixcheck.unmade(BEFORE, BEFORE.replace("Hence the", "Hence\n   the"), decisions) == decisions


def test_an_edit_to_a_comment_alone_is_not_a_change_to_report():
    after = BEFORE.replace("Further remarks.", "<!-- faint: kept as read -->Further remarks.")
    assert fixcheck.changes(BEFORE, after) and fixcheck.unexplained(BEFORE, after, []) == []
    reworded = after.replace("faint: kept", "worn: kept")
    assert fixcheck.unexplained(after, reworded, []) == []
    # Text put into a comment is gone from the page.
    hidden = BEFORE.replace("<p>Further remarks.</p>", "<!-- <p>Further remarks.</p> -->")
    assert len(fixcheck.unexplained(BEFORE, hidden, [])) == 1


def test_a_quiet_repair_put_back_as_printed_is_explained_by_its_misprint():
    before = BEFORE.replace("f &lt; g", "(f_{x_2} - f_{x_1})^2")
    after = BEFORE.replace("f &lt; g", "(f - f_{x_1})^2")
    slip = {"pdf_page": 19, "verdict": "misprint", "printed": "(f - f_{x_1})^2",
            "corrected": "(f_{x_2} - f_{x_1})^2"}
    assert fixcheck.unexplained(before, after, [slip]) == []
    assert len(fixcheck.unexplained(before, after, [])) == 1
    # Any other change in the same place is still one to look at.
    assert len(fixcheck.unexplained(before, after.replace("^2", "^3"), [slip])) == 1
