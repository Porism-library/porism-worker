"""The catalog side of a job: reading open jobs, and the /claim /renew /release /submit
comments on a job's issue.

Jobs are read from the catalog's open job issues (label `job`), each of which carries a
`<!-- porism-job: ID -->` marker, together with the book's record in `books/<id>.yml`.
This is the same information the catalog publishes as queue.json, read at the source, so
it works while the catalog's site is not published.
"""
from __future__ import annotations

import base64
import io
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone

from theon import __version__, gh, version
from theon.claims import LIMIT_MARKER, ClaimState, bot_state, claim_rule, keeps_failing, parse_time, replay

JOB_MARKER = re.compile(r"<!-- porism-job: (\S+) -->")
SCOUT_MARKER = re.compile(r"<!-- porism-scout: ([^>]*?) -->")
PRIORITY_MARKER = re.compile(r"<!-- porism-priority: (-?\d+) -->")
PR_MARKER = re.compile(r"<!-- porism-pr: (https://github\.com/[\w.-]+/[\w.-]+/pull/\d+) -->")
TRANSCRIBER_MARKER = re.compile(r"<!-- porism-transcriber: ([\w-]+) -->")
REPORTS_MARKER = re.compile(r"<!-- porism-reports: ([\d ]+) -->")
FIGURES_LIMIT_MARKER = re.compile(r"<!-- porism-figures-limit: (\d+) -->")
LESSON_ISSUE_MARKER = re.compile(r"<!-- porism-lesson-issue: (\d+) -->")
# The order a round takes work in (the worker plan's cascade; later kinds come later).
KIND_ORDER = ["review", "skill", "fix", "entry", "figures", "survey", "scout"]


@dataclass
class Scan:
    provider: str
    provider_id: str
    fetch: str                 # auto | manual
    sha256: str | None = None
    url: str | None = None
    inserted: tuple[int, ...] = ()     # PDF pages put in from another copy, which the provider lacks


@dataclass
class Job:
    job_id: str
    kind: str
    issue: int
    book_id: str
    title: str
    language: str
    rights_basis: str | None
    scan: Scan | None
    record: dict = field(repr=False, default_factory=dict)
    claim: ClaimState = field(default_factory=ClaimState)
    entry_id: str | None = None
    items: list[str] = field(default_factory=list)       # scout jobs: Internet Archive ids
    priority: int = 0      # the catalog's priority (curated > still cited > votes); higher first
    pr: str | None = None              # review jobs: the entry's pull request
    transcribed_by: str | None = None  # review jobs: who handed that pull request in
    reports: list[int] = field(default_factory=list)   # readers' report jobs: issues in the book repository
    reviewers: list[str] | None = None  # review, skill and fix jobs: who may claim them (the catalog's reviewers.yml)
    opened: str | None = None           # review jobs: when the catalog opened the issue
    limit: int | None = None            # figures jobs: how many figures of a big set to take this time (None: all)
    keeps_failing: str | None = None    # the check that stopped it each of the last few times
    lesson: int | None = None           # skill jobs: the catalog's skill-lesson issue

    @property
    def rule(self):
        return claim_rule(self.kind, self.reviewers)

    @property
    def slug(self) -> str:
        return self.job_id.replace("/", "--")


def read_file(repo: str, path: str, ref: str | None = None) -> str:
    q = f"?ref={ref}" if ref else ""
    res = gh.api(f"repos/{repo}/contents/{path}{q}")
    assert isinstance(res, dict)
    if res.get("encoding") == "base64" and res.get("content"):
        return base64.b64decode(res["content"]).decode("utf-8")
    return gh.raw(f"repos/{repo}/contents/{path}{q}")          # files over 1 MB


def load_reviewers(repo: str) -> list[str] | None:
    """The catalog's reviewers.yml: the only accounts that can claim review jobs and whose
    work the merge bots merge.  None when the catalog has no such file (nothing restricted)."""
    try:
        text = read_file(repo, "reviewers.yml")
    except gh.GitHubError:
        return None
    data = load_yaml(text) or {}
    return [str(u) for u in (data.get("reviewers") or [])]


def load_yaml(text: str):
    from theon.record import yaml
    return yaml().load(io.StringIO(text))


def choose_scan(record: dict, sources: dict) -> Scan | None:
    scans = record.get("scans") or []
    def mode(s):
        return (sources.get(s["provider"]) or {}).get("fetch", "manual")
    ordered = [s for s in scans if mode(s) == "auto"] + [s for s in scans if mode(s) != "auto"]
    if not ordered:
        return None
    s = ordered[0]
    src = sources.get(s["provider"]) or {}
    url = src.get("item_url", "").replace("{id}", str(s["provider_id"])) or None
    return Scan(s["provider"], str(s["provider_id"]), mode(s), s.get("sha256"), url,
                tuple(int(p) for p in s.get("inserted") or ()))


_records: dict[tuple[str, str], tuple[str, str]] = {}      # (repo, path): (blob sha, text)


def read_records(repo: str, book_ids: set[str]) -> dict[str, dict]:
    """The books' records.  One call lists the folder with each file's sha, and only files
    that changed since this process last read them are read again."""
    if not book_ids:
        return {}
    listing = gh.api(f"repos/{repo}/contents/books")
    assert isinstance(listing, list)
    shas = {f["path"]: f["sha"] for f in listing}
    out = {}
    for book_id in sorted(book_ids):
        path = f"books/{book_id}.yml"
        sha, had = shas.get(path), _records.get((repo, path))
        if sha and had and had[0] == sha:
            text = had[1]
        else:
            text = read_file(repo, path)
            if sha:
                _records[repo, path] = (sha, text)
        out[book_id] = load_yaml(text)
    return out


def kind_of(job_id: str, issue: dict) -> str:
    labels = [l["name"] for l in issue["labels"]]
    return next((l.split(":", 1)[1] for l in labels if l.startswith("job:")), job_id.split("/")[-1])


def read_claim(repo: str, issue: dict, job: Job) -> None:
    """Sets who holds a job, and whether it keeps failing, from its issue's comments.  Most open jobs
    have none, and the list of issues says so, which saves a call for each."""
    if issue.get("comments") == 0:
        return
    comments = [c for c in gh.issue_comments(repo, issue["number"]) if not c["is_bot"]]
    job.claim = replay(comments, can_claim=job.rule)[0]
    job.keeps_failing = keeps_failing(comments, version.made(__version__))


def list_jobs(repo: str, with_claims: bool = True) -> list[Job]:
    issues = gh.api_all(f"repos/{repo}/issues?state=open&labels=job")
    sources = load_yaml(read_file(repo, "sources.yml")) or {}
    reviewers = load_reviewers(repo)
    marked = [(m.group(1), i) for i in issues if "pull_request" not in i
              and (m := JOB_MARKER.search(i.get("body") or ""))]
    records = read_records(repo, {job_id.split("/")[0] for job_id, i in marked
                                  if kind_of(job_id, i) not in ("skill", "scout")})      # those are of no book
    jobs: list[Job] = []
    for job_id, issue in marked:
        kind = kind_of(job_id, issue)
        pm = PRIORITY_MARKER.search(issue.get("body") or "")
        priority = int(pm.group(1)) if pm else 0
        if kind == "skill":
            lm = LESSON_ISSUE_MARKER.search(issue.get("body") or "")
            job = Job(job_id=job_id, kind=kind, issue=issue["number"], book_id="", title=issue["title"],
                      language="", rights_basis=None, scan=None, priority=priority,
                      lesson=int(lm.group(1)) if lm else None, reviewers=reviewers)
            if with_claims:
                read_claim(repo, issue, job)
            jobs.append(job)
            continue
        if kind == "scout":
            sm = SCOUT_MARKER.search(issue.get("body") or "")
            job = Job(job_id=job_id, kind=kind, issue=issue["number"], book_id="", title=issue["title"],
                      language="", rights_basis=None, scan=None,
                      items=sm.group(1).split() if sm else [], priority=priority)
            if with_claims:
                read_claim(repo, issue, job)
            jobs.append(job)
            continue
        book_id = job_id.split("/")[0]
        rec = records[book_id]
        job = Job(job_id=job_id, kind=kind, issue=issue["number"], book_id=book_id,
                  title=str(rec.get("title")), language=str(rec.get("language", "en")),
                  rights_basis=(rec.get("rights") or {}).get("basis"),
                  scan=choose_scan(rec, sources), record=rec,
                  entry_id=job_id.split("/")[1] if kind in ("entry", "review") or job_id.count("/") >= 2 else None,
                  priority=priority)
        rm = REPORTS_MARKER.search(issue.get("body") or "")
        if rm:
            job.reports = [int(n) for n in rm.group(1).split()]
        if kind == "figures" and (fm := FIGURES_LIMIT_MARKER.search(issue.get("body") or "")):
            job.limit = int(fm.group(1))
        if kind == "fix":
            job.reviewers = reviewers
        if kind == "review":
            body = issue.get("body") or ""
            prm, tm = PR_MARKER.search(body), TRANSCRIBER_MARKER.search(body)
            job.pr, job.transcribed_by = (prm.group(1) if prm else None), (tm.group(1) if tm else None)
            job.reviewers = reviewers
            job.opened = issue.get("created_at")
        if with_claims:
            read_claim(repo, issue, job)
        jobs.append(job)
    # The catalog's priority first (curated > still cited > votes > scouting), then kind, then age.
    jobs.sort(key=lambda j: (-j.priority, KIND_ORDER.index(j.kind) if j.kind in KIND_ORDER else 99, j.issue))
    return jobs


class ClaimLost(RuntimeError):
    pass


class ClaimLimit(ClaimLost):
    """This login already holds as many jobs as the catalog allows: no other job can be claimed either."""


def claim(repo: str, job: Job, wait_s: int = 300, poll_s: int = 15) -> ClaimState:
    """Comment /claim and wait for the catalog's bot to name this worker as the holder."""
    me = gh.login()
    if job.rule and not job.rule(me):
        raise ClaimLost(f"{job.job_id}: {job.kind} jobs are for the catalog's reviewers (reviewers.yml), and {me} is not one")
    comments = gh.issue_comments(repo, job.issue)
    state, _ = replay([c for c in comments if not c["is_bot"]], can_claim=job.rule)
    if state.status == "claimed" and state.by == me:
        return state                                  # already ours (resuming)
    if state.status != "open":
        raise ClaimLost(f"{job.job_id} is {state.status} by {state.by}")
    mine = gh.comment(repo, job.issue, "/claim")
    gh.mute(repo, job.issue)
    posted = parse_time(mine["created_at"])
    deadline = time.monotonic() + wait_s
    while time.monotonic() < deadline:
        time.sleep(poll_s)
        comments = gh.issue_comments(repo, job.issue)
        published = bot_state(comments)
        if published and parse_time(published[1]) >= posted:
            bstate = published[0]
            if bstate.status == "claimed" and bstate.by == me:
                return bstate
            said = next((c["body"] for c in comments if c["id"] == mine["id"]), "")
            if LIMIT_MARKER in said:
                raise ClaimLimit(said.split(LIMIT_MARKER, 1)[1].strip())
            raise ClaimLost(f"the catalog gave {job.job_id} to {bstate.by}")
    # No word from the bot.  Do not start on a job nobody confirmed; give it back.
    local, _ = replay([c for c in gh.issue_comments(repo, job.issue) if not c["is_bot"]], can_claim=job.rule)
    if local.status == "claimed" and local.by == me:
        release(repo, job, "No reply from the catalog's claim bot within 5 minutes; not started.")
    raise ClaimLost(f"the catalog's claim bot did not answer on #{job.issue}")


def renew(repo: str, job: Job) -> None:
    gh.comment(repo, job.issue, "/renew")
    gh.mute(repo, job.issue)


def release(repo: str, job: Job, note: str) -> None:
    gh.comment(repo, job.issue, f"/release {note}".strip())
    gh.mute(repo, job.issue)


def submit(repo: str, job: Job, pr_url: str, summary: str) -> None:
    gh.comment(repo, job.issue, f"/submit {pr_url}\n\n{summary}".strip())
    gh.mute(repo, job.issue)


def needs_renewal(state: ClaimState, now: datetime | None = None, hours: float = 42) -> bool:
    """True when less than `hours` of the lease is left; 42 of 48 means renewing every 6 hours."""
    if state.status != "claimed" or not state.expires:
        return False
    now = now or datetime.now(timezone.utc)
    return (parse_time(state.expires) - now).total_seconds() < hours * 3600
