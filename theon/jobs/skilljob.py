"""Skill jobs: turn a skill lesson from the catalog into a pull request on the skill.

The catalog's weekly Skill lessons run groups the review findings that keep coming back
(the same glyph misread, the same false alarm, the same figure mistake) into `skill-lesson`
issues.  A maintainer labels one `accepted`, and the queue gets a `skill/lesson-<n>` job,
which only the catalog's reviewers may claim.

The worker lays out, in one folder, the lesson, the books its examples come from (their
transcriptions, review records and conventions), and the skills a change could go in:
the scan-to-pretext skill (at the branch the worker pins), the worker's own prompts and
checks, and the figure-redraw skill.  An agent studies the examples and edits only the
skills' text files; it writes `proposal.md`.  The worker opens one pull request for each
repository the agent changed, each closing the lesson.  It never merges: a person reviews
every skill change, because a wrong rule would quietly affect every later job.
"""
from __future__ import annotations

import datetime as dt
import fnmatch
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from theon import __version__, agent, gh, submit
from theon.catalog import Job
from theon.config import SKILL_BRANCH, Config
from theon.jobs.entry import Outcome

BRANCH = "skill/lesson-{n}"
EXAMPLE_LINK = re.compile(r"https://github\.com/([\w.-]+)/([\w.-]+)/blob/[^/\s)]+/")
HIDDEN = re.compile(r"<!--.*?-->\n?", re.S)
NO_CHANGE = "# no change"


@dataclass
class Skill:
    folder: str              # its folder in the job's work folder
    repo: str                # owner/name
    base: str | None         # the branch pull requests go to (None: the repository's default)
    editable: tuple[str, ...]  # what the agent may change, relative to the repository (fnmatch: * spans folders)
    writable: tuple[str, ...]  # the same, as the agent's permission rules (gitignore-style globs)
    optional: bool = False   # a repository that may not exist yet
    note: str = ""           # said in its pull request


def skills(org: str) -> list[Skill]:
    return [
        Skill("scan-to-pretext", f"{org}/scan-to-pretext", SKILL_BRANCH, ("skill/scan-to-pretext/*.md",),
              ("skill/scan-to-pretext/**/*.md",),
              note="Workers run the skill at the commit `SKILL_COMMIT` in porism-worker's `theon/config.py`: "
                   "after merging, move that pin to the merge commit so that the change reaches them."),
        Skill("porism-worker", f"{org}/porism-worker", None,
              ("theon/prompts/*.md", "theon/skills/*.md", "theon/freechecks.py"),
              ("theon/prompts/*.md", "theon/skills/**/*.md", "theon/freechecks.py")),
        # The figure-redraw skill, in a repository of its own.
        Skill("prefigure-redraw", f"{org}/prefigure-redraw", None, ("*.md",), ("**/*.md",), optional=True,
              note="Workers run the skill at the commit `REDRAW_COMMIT` in porism-worker's `theon/config.py`: "
                   "after merging, move that pin to the merge commit so that the change reaches them."),
    ]


def _git(d: Path, *args: str) -> str:
    return subprocess.run(["git", *gh.git_credential_args(), "-C", str(d), *args],
                          capture_output=True, text=True, check=True).stdout


def _export(clone: Path, ref: str, dest: Path, paths: list[str] | None = None) -> None:
    """The tree at `ref` (only `paths`, those that exist) written out to `dest`, without git."""
    if dest.exists():
        shutil.rmtree(dest)
    dest.mkdir(parents=True)
    if paths is not None:
        listed = set(_git(clone, "ls-tree", "--name-only", ref).split())
        paths = [p for p in paths if p in listed]
        if not paths:
            return
    archive = subprocess.run(["git", "-C", str(clone), "archive", ref, *(paths or [])],
                             capture_output=True, check=True)
    subprocess.run(["tar", "-x", "-C", str(dest)], input=archive.stdout, check=True)


def lesson_text(issue: dict) -> str:
    return f"# {issue.get('title', '')}\n\n" + HIDDEN.sub("", issue.get("body") or "").strip() + "\n"


def example_repos(body: str, org: str) -> list[str]:
    """The book repositories the lesson's examples link to (in the catalog's organization)."""
    seen: dict[str, None] = {}
    for owner, name in EXAMPLE_LINK.findall(body or ""):
        if owner.lower() == org.lower():
            seen.setdefault(f"{owner}/{name}", None)
    return list(seen)


def editable(skill: Skill, rel: str) -> bool:
    return any(fnmatch.fnmatch(rel, pat) for pat in skill.editable)


def changes(skill: Skill, folder: Path, clone: Path, ref: str) -> dict[str, str]:
    """The files the agent changed or added in `folder` that it was allowed to, {path: text}."""
    out = {}
    for p in sorted(folder.rglob("*")):
        rel = p.relative_to(folder).as_posix()
        if not p.is_file() or not editable(skill, rel):
            continue
        res = subprocess.run(["git", "-C", str(clone), "show", f"{ref}:{rel}"], capture_output=True, text=True)
        text = p.read_text()
        if res.returncode != 0 or res.stdout != text:
            out[rel] = text
    return out


def read_proposal(path: Path) -> tuple[str, str] | None:
    """(title, body) of proposal.md; None when there is none."""
    if not path.exists():
        return None
    text = path.read_text().strip()
    first, _, rest = text.partition("\n")
    return first.lstrip("#").strip(), rest.strip()


def acceptor(catalog: str, lesson: int) -> str | None:
    """Who labelled the lesson `accepted` (last), to ask for their review."""
    try:
        events = gh.api_all(f"repos/{catalog}/issues/{lesson}/events")
    except gh.GitHubError:
        return None
    who = [e.get("actor", {}).get("login") for e in events
           if e.get("event") == "labeled" and (e.get("label") or {}).get("name") == "accepted"]
    return who[-1] if who else None


def pr_body(proposal_body: str, catalog: str, lesson: int, job: Job, skill: Skill, others: list[str],
            cost: float | None, agent_label: str) -> str:
    lines = [
        proposal_body,
        "",
        f"Lesson: https://github.com/{catalog}/issues/{lesson}",
        f"Closes {catalog}#{lesson}",
        "",
        f"Drafted by porism-worker {__version__} ({agent_label}"
        + (f", ${cost:.2f}" if cost is not None else "") + f") for the skill job {catalog}#{job.issue}. "
        "A person reviews and merges this pull request; no bot merges a skill change.",
    ]
    if skill.note:
        lines += ["", skill.note]
    if others:
        lines += ["", "The same lesson also changes: " + ", ".join(others)]
    return "\n".join(lines) + "\n"


def run(cfg: Config, job: Job, *, model: str | None = None, dry_run: bool = False,
        max_usd: float | None = None, log=print, pacer=None) -> Outcome:
    if job.kind != "skill" or not job.lesson:
        return Outcome(False, f"{job.job_id} is not a skill job with a lesson")
    catalog = cfg.catalog
    org = catalog.split("/")[0]
    issue = gh.api(f"repos/{catalog}/issues/{job.lesson}")
    assert isinstance(issue, dict)
    labels = [l["name"] for l in issue.get("labels") or []]
    if issue.get("state") != "open" or "accepted" not in labels:
        return Outcome(False, f"lesson #{job.lesson} is no longer open and accepted")
    if dry_run:
        return Outcome(True, f"dry run: would study lesson #{job.lesson} and open a pull request on the skill")

    work = cfg.work / job.slug
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    (work / "lesson.md").write_text(lesson_text(issue))

    # The books of the examples, as they stand now.
    for repo in example_repos(issue.get("body") or "", org):
        clone, base = submit.checkout(cfg, repo)
        _export(clone, f"origin/{base}", work / "books" / repo.split("/")[1], ["source", "transcription", "figures.yml"])
        log(f"book {repo}")

    # The skills, at the branch their pull requests go to.
    laid_out: list[tuple[Skill, Path, str]] = []
    for s in skills(org):
        try:
            clone, base = submit.checkout(cfg, s.repo, s.base)
        except (gh.GitHubError, subprocess.CalledProcessError):
            if s.optional:
                continue
            raise
        ref = f"origin/{base}"
        _export(clone, ref, work / s.folder)
        laid_out.append((s, clone, ref))
        s.base = base

    writable = [f"{s.folder}/{pat}" for s, _, _ in laid_out for pat in s.writable] + ["proposal.md"]
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    logfile = cfg.logs / f"{stamp}-{job.slug}.jsonl"
    log(f"studying lesson #{job.lesson}; log {logfile}")
    prompt = (Path(__file__).parent.parent / "prompts" / "skill.md").read_text()
    res = agent.run(prompt, work, logfile, readable=[], writable=writable, commands=[], model=model,
                    max_usd=max_usd, backend=cfg.agent)
    if pacer is not None:
        from theon.pacer import readings_from_event
        pacer.record([r for e in res.rate_limit_events or [] for r in readings_from_event(e, e["observed_at"])])
    proposal = read_proposal(work / "proposal.md")
    if not res.ok or proposal is None:
        return Outcome(False, f"the agent wrote no proposal.md (log {logfile})")
    title, body = proposal
    if title.lower().startswith(NO_CHANGE.lstrip("# ")):
        # Said on the lesson for the person who accepted it; the label comes off, so the job
        # leaves the queue (relabel to try again).
        gh.comment(catalog, job.lesson, f"A skill job studied this lesson and proposes no change:\n\n{body}")
        try:
            gh.api(f"repos/{catalog}/issues/{job.lesson}/labels/accepted", "DELETE")
        except gh.GitHubError:
            pass
        return Outcome(False, "no change proposed; the reason is on the lesson")

    changed = [(s, changes(s, work / s.folder, clone, ref)) for s, clone, ref in laid_out]
    changed = [(s, files) for s, files in changed if files]
    if not changed:
        return Outcome(False, "the proposal changes no skill file the job may change")
    urls: list[str] = []
    for i, (s, files) in enumerate(changed):
        others = [x.repo for x, _ in changed if x is not s]
        url = submit.open_pr(cfg, s.repo, BRANCH.format(n=job.lesson), files, f"Skill: {title}",
                             pr_body(body, catalog, job.lesson, job, s, others, res.cost_usd, f"{res.agent or 'agent'}, {res.model or 'model not recorded'}"),
                             f"Skill: {title}\n\nLesson: {catalog}#{job.lesson}", base=s.base)
        urls.append(url)
        log(f"opened {url} ({', '.join(files)})")
    who = acceptor(catalog, job.lesson)
    if who and who.lower() != gh.login().lower():
        for url in urls:
            repo, number = url.split("github.com/")[1].split("/pull/")
            try:
                gh.api(f"repos/{repo}/pulls/{number}/requested_reviewers", "POST", {"reviewers": [who]})
            except gh.GitHubError:
                pass
    return Outcome(True, f"opened {', '.join(urls)}", pr=urls[0])
