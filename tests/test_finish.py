from theon.jobs.finish import comment_md, pilot_state, prompt_text
from theon.sources.links import ScanLinks


def pr(state, merged=None):
    return {"state": state, "merged_at": merged, "head": {"ref": "entry/x"}}


def test_pilot_state():
    assert pilot_state([]) == "pilot"
    assert pilot_state([pr("open")]) == "waiting"
    assert pilot_state([pr("closed")]) == "pilot"            # closed unmerged: try again
    assert pilot_state([pr("closed", "2026-12-20"), pr("open")]) == "open"


def test_prompt_pilot_rules():
    assert "conventions.md` as a short rule" in prompt_text("ch1", True)
    assert "is a question" in prompt_text("ch1", False)
    assert "ENTRY" not in prompt_text("ch1", False) and "PILOT_RULES" not in prompt_text("ch1", True)


def test_comment_lists_fixes_and_questions():
    links = ScanLinks("internet-archive", "x", 10)
    md = comment_md("ch1", [{"agent": "claude", "findings": 3}],
                    [{"verdict": "fixed", "pdf_page": 2, "where": "§1", "note": "< to ≺"},
                     {"verdict": "rejected", "pdf_page": 3},
                     {"verdict": "question", "pdf_page": 4, "where": "(2)", "note": "faded slash"}],
                    True, links, "Good.")
    assert "1 fixed, 1 rejected" in md and "faded slash" in md and "validates" in md
