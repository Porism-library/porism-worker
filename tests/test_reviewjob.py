from theon import catalog
from theon.jobs import reviewjob
from theon.jobs.entry import Outcome

BODY = """<!-- porism-job: some-book-1900/ch2/review -->
<!-- porism-priority: 5 -->
**review job** for *Some Book*, Chapter II.

<!-- porism-pr: https://github.com/porism-library/some-book-1900/pull/7 -->
<!-- porism-transcriber: ann -->
Review https://github.com/porism-library/some-book-1900/pull/7 (transcribed by @ann) against the scan.
"""


def test_a_review_job_names_its_pull_request_and_transcriber():
    assert catalog.PR_MARKER.search(BODY).group(1) == "https://github.com/porism-library/some-book-1900/pull/7"
    assert catalog.TRANSCRIBER_MARKER.search(BODY).group(1) == "ann"
    assert catalog.PR_MARKER.search("<!-- porism-pr: https://evil.example/x/y/pull/1 -->") is None


def test_only_a_clean_review_is_handed_in():
    good = {"ok": True, "pr_url": "https://github.com/o/r/pull/7", "decisions": 3, "questions": 0,
            "unexplained_edits": 0, "unmade_fixes": 0}
    assert reviewjob.handed_in(good) is None
    assert "do not match" in reviewjob.handed_in({**good, "unexplained_edits": 2})
    assert "do not match" in reviewjob.handed_in({**good, "unmade_fixes": 1})
    assert "not open" in reviewjob.handed_in({"ok": False, "message": "o/r#7 is not open"})
    assert "validate" in reviewjob.handed_in({**good, "ok": False})


def test_a_review_job_without_a_pull_request_is_refused_and_a_dry_run_does_nothing():
    job = catalog.Job(job_id="b/ch2/review", kind="review", issue=9, book_id="b", title="B", language="en",
                      rights_basis="us-public-domain-by-age", scan=None, entry_id="ch2")
    out = reviewjob.run(None, job)
    assert isinstance(out, Outcome) and not out.ok
    job.pr = "https://github.com/porism-library/b/pull/7"
    assert reviewjob.run(None, job, dry_run=True).ok
