"""A review job from the queue: review and correct someone's entry, and hand it in.

The catalog queues a review job for every entry whose pull request was submitted.  The
worker that claims it runs the same finishing pass as `theon finish` (fresh reviewers
against the scan, a fixing agent that settles each finding on the page image, the check of
its edits, validation), pushes the corrections and the record of the review, and comments
`/submit` on the job.  It never merges: the catalog's bot does, as the organization's
GitHub App, when the pull request's checks pass and the review record is in it.
"""
from __future__ import annotations

from theon.catalog import Job
from theon.config import Config
from theon.jobs.entry import Outcome


def run(cfg: Config, job: Job, *, model: str | None = None, dry_run: bool = False,
        max_usd: float | None = None, log=print, pacer=None) -> Outcome:
    from theon.jobs import finish, fix
    if job.kind != "review" or not job.entry_id or not job.pr:
        return Outcome(False, f"{job.job_id} is not a review job with a pull request")
    if dry_run:
        return Outcome(True, f"dry run: would review {job.pr} and hand it in for the bot to merge")
    if fix_of(job):
        return fix.run_review(cfg, job, model=model, max_usd=max_usd, log=log)
    res = finish.run(cfg, job.book_id, job.entry_id, int(job.pr.rstrip("/").split("/")[-1]),
                     reviewers=cfg.reviewers, merge=False, model=model, max_usd=max_usd, log=log)
    why = handed_in(res)
    if why:
        return Outcome(False, why)
    return Outcome(True, f"reviewed {res['pr_url']}: {res.get('decisions')} finding(s) settled, "
                         f"{res.get('questions')} left as questions", pr=res["pr_url"])


def fix_of(job: Job) -> bool:
    """Whether the job reviews a fix (`<book>/<entry>/fix-<n>/review`), not a new entry."""
    parts = job.job_id.split("/")
    return job.kind == "review" and len(parts) == 4 and parts[2].startswith("fix-")


def handed_in(res: dict) -> str | None:
    """Why a finished review is not handed in for merging; None when it is."""
    if not res.get("ok"):
        return res.get("message") or "the book does not validate after the review's corrections; left for a person"
    if res.get("unexplained_edits") or res.get("unmade_fixes"):
        return (f"the fixing agent's edits and its decisions do not match ({res.get('unexplained_edits')} "
                f"unexplained edit(s), {res.get('unmade_fixes')} fix(es) not made): see the pull request; "
                "left for a person")
    if not res.get("pr_url"):
        return "the review produced no pull request to hand in"
    return None
