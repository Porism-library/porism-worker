"""Rounds: one job each, until stopped.

A round takes the first step that has work, so unfinished business beats new work:
  1. keep leases alive: /renew every job this worker holds once 6 hours have passed;
  2. resume a job this worker holds but has not submitted;
  3. new work, by kind in the worker plan's order (review, fix, entry, figures, survey),
     for the kinds this version can do.  A book's first entry goes alone; its other entries
     wait until it is merged.  An entry's pull request is then reviewed, fixed and merged
     by the same worker (theon.jobs.finish).
Before starting a job, the pacer must agree that the volunteer's plan has room.

Stopping: Ctrl-C (or `theon stop`) lets the current step finish, then exits; a second
Ctrl-C stops at once, gives the job back with /release, and exits.
"""
from __future__ import annotations

import os
import re
import shutil
import signal
import threading
import time
import traceback
from dataclasses import replace
from datetime import datetime

from theon import __version__, billing, catalog, gh, models
from theon.claims import SAME_FAILURE, parse_time
from theon.config import Config
from theon.disk import DiskCheck
from theon.version import UpdateCheck

SUPPORTED = ("review", "skill", "fix", "entry", "figures", "survey", "scout")
MAX_FAILURES_IN_A_ROW = 3          # then stop: something is wrong with this machine, not the jobs
IDLE_SLEEP_S = (10 * 60, 20 * 60, 40 * 60, 60 * 60)


def log(msg: str) -> None:
    print(f"{datetime.now().strftime('%H:%M:%S')}  {msg}", flush=True)


class Stopper:
    """First Ctrl-C or a stop file: finish the step, then stop.  Second Ctrl-C: stop now."""

    def __init__(self, cfg: Config):
        self.file = cfg.state / "stop"
        self.file.unlink(missing_ok=True)
        self.soft = False
        self._prev = signal.signal(signal.SIGINT, self._on_sigint)

    def _on_sigint(self, signum, frame):
        if self.soft:
            raise KeyboardInterrupt
        self.soft = True
        log("Stopping after this step (Ctrl-C again to stop now and give the job back).")

    @property
    def requested(self) -> bool:
        if self.file.exists():
            self.soft = True
        return self.soft

    def sleep(self, seconds: float, every=None) -> None:
        """Sleep, waking early to stop; call `every` about each 10 minutes."""
        end = time.monotonic() + seconds
        last = time.monotonic()
        while not self.requested and time.monotonic() < end:
            time.sleep(min(5.0, max(0.0, end - time.monotonic())))
            if every and time.monotonic() - last > 600:
                every()
                last = time.monotonic()

    def restore(self) -> None:
        signal.signal(signal.SIGINT, self._prev)


def renew_held(cfg: Config, jobs: list[catalog.Job] | None = None) -> None:
    me = gh.login()
    for j in jobs if jobs is not None else catalog.list_jobs(cfg.catalog):
        if j.claim.status == "claimed" and j.claim.by == me and catalog.needs_renewal(j.claim):
            catalog.renew(cfg.catalog, j)
            log(f"renewed the lease on #{j.issue} ({j.job_id})")


def renew_idle(cfg: Config) -> None:
    """renew_held while the loop sleeps: a failure waits for the next round, 10 minutes on."""
    try:
        with gh.no_waiting():
            renew_held(cfg)
    except (gh.RateLimited, gh.GitHubError) as e:
        log(f"could not look for leases to renew: {str(e)[:200]}")


class LeaseKeeper:
    """While a job runs, /renew it every 6 hours from a background thread."""

    def __init__(self, cfg: Config, job: catalog.Job, every_s: float = 6 * 3600):
        self.cfg, self.job, self.every_s = cfg, job, every_s
        self._stop = threading.Event()
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self._stop.wait(self.every_s):
            try:
                catalog.renew(self.cfg.catalog, self.job)
                log(f"renewed the lease on #{self.job.issue}")
            except Exception as e:                      # keep working; the next try may succeed
                log(f"could not renew #{self.job.issue}: {e}")

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *exc):
        self._stop.set()


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def locked_here(cfg: Config, job: catalog.Job) -> bool:
    """Whether another worker process on this machine is doing the job (same GitHub login, so
    the claim alone cannot tell two of our own workers apart)."""
    f = cfg.work / f"{job.slug}.lock"
    try:
        return _alive(int(f.read_text().strip()))
    except (OSError, ValueError):
        return False


class JobLock:
    """One worker process per job on this machine: an O_EXCL lock file holding our pid."""

    def __init__(self, cfg: Config, job: catalog.Job):
        self.path = cfg.work / f"{job.slug}.lock"

    def acquire(self) -> bool:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        for _ in range(2):
            try:
                fd = os.open(self.path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            except FileExistsError:
                try:
                    pid = int(self.path.read_text().strip())
                except (OSError, ValueError):
                    pid = 0
                if pid and _alive(pid):
                    return False
                self.path.unlink(missing_ok=True)          # stale: its worker is gone
                continue
            os.write(fd, str(os.getpid()).encode())
            os.close(fd)
            return True
        return False

    def release(self) -> None:
        try:
            if int(self.path.read_text().strip()) == os.getpid():
                self.path.unlink()
        except (OSError, ValueError):
            pass


def pick(cfg: Config, jobs: list[catalog.Job], *, dry_run: bool, book: str | None = None,
         only: tuple[str, ...] = SUPPORTED, skip: set[str] | None = None,
         cannot: dict[str, str] | None = None) -> catalog.Job | None:
    """The next job to do.  `skip`: job ids not to take again this session (they failed here).
    `cannot`: filled with the jobs this machine can't do and why (e.g. a missing language)."""
    from theon.jobs import reviewjob
    from theon.sources import fetch
    me = None if dry_run else gh.login()
    candidates = [j for j in jobs if j.kind in only and (j.kind in ("scout", "skill") or (j.rights_basis and j.scan))]
    if book:
        candidates = [j for j in candidates if j.book_id == book]
    if skip:
        candidates = [j for j in candidates if j.job_id not in skip]
    # Review jobs are for the catalog's reviewers (reviewers.yml); anyone else's claim would be
    # refused by the claim bot, so a volunteer's worker leaves them alone.
    if me:
        for j in [j for j in candidates if j.rule and not j.rule(me)]:
            candidates.remove(j)
            if cannot is not None:
                cannot[j.job_id] = f"{j.kind} jobs are for the catalog's reviewers (reviewers.yml), and {me} is not one"
    able = []
    for j in candidates:
        why = precheck(j) or (billing.active.never(j) if billing.active else None)
        if why is None and j.keeps_failing and j.claim.status == "open":
            why = f"it failed the same check {SAME_FAILURE} times in a row, so a person should look at it: {j.keeps_failing}"
        if why is None:
            able.append(j)
        elif cannot is not None:
            cannot[j.job_id] = why
    candidates = [j for j in able if not locked_here(cfg, j)]

    # A maintainer's worker finishes its own entries on the spot (finish_entry), so it leaves
    # their review jobs alone: taking one would review the same pull request twice.  One that is
    # still open half a day later is left over from a finish that failed or was stopped, and
    # nobody else may be able to review it, so it is taken.  A fix is not finished on the spot,
    # so its review job is taken like any other.
    candidates = [j for j in candidates if not (j.kind == "review" and not reviewjob.fix_of(j) and me and cfg.finish
                                                and j.transcribed_by == me and not left_over(cfg, j) and finishes_own(cfg, j))]
    mine = [j for j in candidates if me and j.claim.status == "claimed" and j.claim.by == me]
    if mine:
        return mine[0]
    candidates = [j for j in candidates if pilot_allows(cfg, j, jobs, cannot)]
    usable = [j for j in candidates if j.claim.status == "open"
              and (j.scan is None or j.scan.fetch == "auto" or fetch.cached(cfg, j.scan))]
    # The catalog's priority wins: a still-cited scout batch (priority 1) goes before work on an
    # unranked book (0), and ordinary scouting (-1) comes last.  At equal priority, finish books
    # one at a time: prefer a book whose scan is already here, and books before scouting.
    # Figures never go before transcription of equal rank: a book's text comes first.
    usable.sort(key=lambda j: (-j.priority, j.kind == "scout", j.kind == "figures",
                               j.scan is None or fetch.cached(cfg, j.scan) is None))
    if billing.active:      # a job there is money for now, before waiting for room for a bigger one
        left = billing.active.left()
        usable = [j for j in usable if billing.active.need(j) <= left] or usable
    return usable[0] if usable else None


LEFT_OVER_AFTER_S = 12 * 3600


def left_over(cfg: Config, review: catalog.Job) -> bool:
    """Whether a review job of our own entry is one that finishing on the spot did not settle:
    open for half a day, and no worker on this machine still at the entry."""
    if not review.opened or time.time() - parse_time(review.opened).timestamp() < LEFT_OVER_AFTER_S:
        return False
    return not locked_here(cfg, replace(review, job_id=review.job_id.removesuffix("/review")))


_pilot_cache: dict[str, tuple[float, str]] = {}


def pilot_allows(cfg: Config, job: catalog.Job, jobs: list[catalog.Job], cannot: dict[str, str] | None) -> bool:
    """A book's first entry goes alone: until one entry is merged (with the conventions its
    review settled), the book's other entries wait, so that the entries transcribed in
    parallel afterwards all follow the same rules."""
    if job.kind != "entry":
        return True
    from theon.jobs.entry import book_repo
    from theon.jobs.finish import entry_prs, pilot_entries, pilot_state
    repo = book_repo(cfg, job)
    eligible = pilot_entries(job.record)
    cached = _pilot_cache.get(repo)
    if cached and cached[1] == "open":
        state = "open"
    elif cached and time.time() - cached[0] < 300:
        state = cached[1]
    else:
        try:
            state = pilot_state(entry_prs(repo), eligible)
        except gh.GitHubError:
            state = "open"          # no repository to ask: the catalog's queue decides
        _pilot_cache[repo] = (time.time(), state)
    if state == "pilot":
        # The pilot is the book's first chapter (or article) that nobody holds yet; once one
        # is claimed, the rest wait.  When the catalog ranks one article above the rest of its
        # volume (curated.yml), that one goes first.
        book_jobs = {str(j.entry_id): j for j in jobs if j.kind == "entry" and j.book_id == job.book_id}
        held = [e for e in eligible if e in book_jobs and book_jobs[e].claim.status == "claimed"]
        free = [e for e in eligible if e in book_jobs and book_jobs[e].claim.status == "open"]
        free.sort(key=lambda e: -book_jobs[e].priority)      # stable: equal ranks keep the book's order
        if not held and free and str(job.entry_id) == free[0]:
            return True
    if state != "open" and cannot is not None:
        cannot[job.job_id] = "waiting for the book's first entry and its conventions to be merged"
    return state == "open"


def precheck(job: catalog.Job) -> str | None:
    """Why this machine cannot do the job, checked before claiming it; None if it can."""
    from theon import tesseract
    if job.kind in ("survey", "entry", "review", "fix"):
        lang = tesseract.lang_for(job.language)
        if not tesseract.has(lang):
            return tesseract.missing_message(lang)
    if job.kind in ("entry", "review", "fix", "figures") and not shutil.which("jing"):
        return (f"{job.kind} jobs validate PreTeXt offline with jing, which is not installed; "
                "on macOS: `brew install jing-trang`")
    if job.kind == "figures" and not (shutil.which("node") and shutil.which("npm")):
        return "figures jobs build PreFigure diagrams, whose labels need Node.js; on macOS: `brew install node`"
    return None


def do_job(cfg: Config, job: catalog.Job, *, model=None, dry_run=False, max_usd=None, pacer=None) -> str:
    """Claim, run, and submit or release one job.  Returns "done" (submitted, or a dry run that
    passed), "declined" (the job's own outcome said no, e.g. a poor scan; released with a note),
    "skipped" (not claimed), "limit" (not claimed: this login holds as many jobs as it may) or "error" (the worker failed; released)."""
    from theon.jobs import entry, figures, fix, reviewjob, scout, skilljob, survey
    runner = {"entry": entry.run, "survey": survey.run, "scout": scout.run, "review": reviewjob.run,
              "figures": figures.run, "fix": fix.run, "skill": skilljob.run}[job.kind]
    log(f"job {job.job_id} (#{job.issue}): {job.title}")
    lock = JobLock(cfg, job)
    if not lock.acquire():
        log("another worker on this machine is doing it")
        return "skipped"
    try:
        return _do_job(cfg, job, runner, model=model, dry_run=dry_run, max_usd=max_usd, pacer=pacer)
    finally:
        lock.release()


def _do_job(cfg: Config, job: catalog.Job, runner, *, model=None, dry_run=False, max_usd=None, pacer=None) -> str:
    why = precheck(job)
    if why:
        log(f"not taking it: {why}")
        return "skipped"
    if not dry_run:
        try:
            catalog.claim(cfg.catalog, job)
        except catalog.ClaimLimit as e:
            log(f"the catalog turned down the claim on #{job.issue}: {e}")
            return "limit"
        except catalog.ClaimLost as e:
            log(f"not ours: {e}")
            return "skipped"
        log(f"claimed #{job.issue}")
    try:
        if dry_run:
            out = runner(cfg, job, model=model, dry_run=True, max_usd=max_usd, log=log, pacer=pacer)
        else:
            with LeaseKeeper(cfg, job):
                out = runner(cfg, job, model=model, dry_run=False, max_usd=max_usd, log=log, pacer=pacer)
    except KeyboardInterrupt:
        if not dry_run:
            catalog.release(cfg.catalog, job, "Stopped by the volunteer before finishing; nothing submitted. "
                                              "Work so far is kept on their machine.")
            log(f"released #{job.issue}")
        raise
    except Exception as e:
        import traceback
        detail = str(e).strip() or type(e).__name__
        log(f"job failed: {detail}")
        tb = traceback.format_exc()
        log("details: " + tb.strip().splitlines()[-1])
        try:
            cfg.logs.mkdir(parents=True, exist_ok=True)
            tb_file = cfg.logs / f"{time.strftime('%Y-%m-%dT%H%M%S')}-{job.slug}-traceback.txt"
            tb_file.write_text(tb)
            log(f"traceback: {tb_file}")
        except OSError:
            pass
        if not dry_run:
            try:
                catalog.release(cfg.catalog, job, f"The worker failed:\n\n```\n{detail[:1500]}\n```")
                log(f"released #{job.issue} after an error")
            except Exception as e2:  # noqa: BLE001
                log(f"could not release #{job.issue}: {e2}")
        return "error"
    log(out.message)
    if dry_run:
        return "done" if out.ok else "declined"
    if out.ok and out.pr:
        if job.kind == "entry":
            facts = out.report.facts if out.report else {}
            cov = (facts.get("coverage") or {}).get("overall")
            note = (f"Transcribed by porism-worker {__version__}; validation {facts.get('validation')}"
                    + (f", {cov:.0%} of the scan's prose words found" if cov is not None else "") + ".")
        elif job.kind == "review":
            note = f"Reviewed by porism-worker {__version__}: {out.message}. Ready for the bot to merge."
        elif job.kind == "fix":
            note = f"Corrections by porism-worker {__version__}: {out.message.split(': ', 1)[-1]}. Ready for its review."
        elif job.kind == "figures":
            note = (f"Figures by porism-worker {__version__}: {out.message.split(': ', 1)[-1]}; each redraw was "
                    "reviewed against the scan by a fresh agent (record in figures.yml). Ready for the bot to merge.")
        elif job.kind == "skill":
            note = (f"Skill change drafted by porism-worker {__version__}: {out.message}. "
                    "A person reviews and merges it; no bot merges a skill change.")
        elif job.kind == "survey":
            facts = out.report.facts if out.report else {}
            note = (f"Survey done by porism-worker {__version__}: {facts.get('entries')} entries, "
                    f"{facts.get('figures')} figures, {facts.get('uncertain')} doubts noted for the reviewer.")
        else:
            note = f"Scouted by porism-worker {__version__}: {out.message.split(';')[0]}."
        catalog.submit(cfg.catalog, job, out.pr, note)
        log(f"submitted on #{job.issue}")
        if job.kind == "entry" and cfg.finish and finishes_own(cfg, job):
            finish_entry(cfg, job, out.pr, model=model, max_usd=max_usd)
        elif job.kind == "entry" and cfg.finish:
            log("the review is a job of its own in the queue: any worker, this one included, can take it")
        elif job.kind == "survey" and cfg.finish:
            finish_survey(cfg, job, out.pr, model=model, max_usd=max_usd)
        return "done"
    catalog.release(cfg.catalog, job, out.message[:1500])
    log(f"released #{job.issue} with a note")
    return "declined"


_push_cache: dict[str, bool] = {}


def tell_skipped(cannot: dict[str, str], told: set[str]) -> None:
    """Say once why jobs are passed over: one by one when a reason is rare, else as a count (a
    small budget rules out hundreds)."""
    alike: dict[str, list[str]] = {}
    for jid, why in cannot.items():
        if jid not in told:
            told.add(jid)
            alike.setdefault(re.sub(r"\$[\d.]+", "$", why), []).append(jid)
    for jids in alike.values():
        if len(jids) <= 3:
            for jid in jids:
                log(f"skipping {jid}: {cannot[jid]}")
        else:
            log(f"skipping {len(jids)} jobs, such as {jids[0]}: {cannot[jids[0]]}")


def finishes_own(cfg: Config, job: catalog.Job) -> bool:
    """Whether this worker reviews and merges its own entries on the spot: only someone who
    may push to the book repository (a maintainer) can.  Everyone else's entries are reviewed
    through the queue's review jobs and merged by the catalog's bot."""
    from theon.jobs.entry import book_repo
    repo = book_repo(cfg, job)
    if repo not in _push_cache:
        try:
            _push_cache[repo] = bool(((gh.api(f"repos/{repo}") or {}).get("permissions") or {}).get("push"))  # type: ignore[union-attr]
        except gh.GitHubError:
            _push_cache[repo] = False
    return _push_cache[repo]


def tell_unfinished(cfg: Config, pr_url: str, e: Exception) -> None:
    """An error while finishing would otherwise show only on this machine's screen, and the
    pull request would sit unmerged with no word of why: keep the traceback in the logs and
    say so on the pull request.  The comment names only the kind of error, since a message
    can hold paths of this machine."""
    try:
        repo, number = pr_url.rstrip("/").split("github.com/")[1].split("/pull/")
        cfg.logs.mkdir(parents=True, exist_ok=True)
        name = f"{datetime.now():%Y-%m-%dT%H%M%S}-unfinished--{repo.split('/')[-1]}-{number}.txt"
        (cfg.logs / name).write_text("".join(traceback.format_exception(e)))
        gh.comment(repo, int(number), f"The worker stopped with an error ({type(e).__name__}) while reviewing or "
                                      f"fixing this, so it is not merged. The details are in `{name}` in the logs of "
                                      "the machine that ran it.\n\n---\n_Generated by porism-worker_")
    except Exception as again:  # noqa: BLE001
        log(f"could not say so on {pr_url}: {str(again).strip() or type(again).__name__}")


def finish_entry(cfg: Config, job: catalog.Job, pr_url: str, *, model=None, max_usd=None) -> None:
    """Review, fix and merge the entry's pull request (theon.jobs.finish).  A failure here
    leaves the pull request open for `theon finish` or a person; the job stays submitted."""
    from theon.jobs import finish
    try:
        res = finish.run(cfg, job.book_id, str(job.entry_id), int(pr_url.rstrip("/").split("/")[-1]),
                         reviewers=cfg.reviewers, model=model, max_usd=max_usd, log=log)
        log(f"finish: {res}")
    except Exception as e:  # noqa: BLE001
        log(f"finishing {pr_url} failed: {str(e).strip() or type(e).__name__}; left open for `theon finish`")
        tell_unfinished(cfg, pr_url, e)


def finish_survey(cfg: Config, job: catalog.Job, pr_url: str, *, model=None, max_usd=None) -> None:
    """Review the survey's pull request, fix what the review confirms, and merge it."""
    from theon.jobs import finish
    try:
        res = finish.run_survey(cfg, job, int(pr_url.rstrip("/").split("/")[-1]), model=model,
                                max_usd=max_usd, log=log)
        log(f"finish: {res}")
    except Exception as e:  # noqa: BLE001
        log(f"finishing {pr_url} failed: {str(e).strip() or type(e).__name__}; left open for `theon finish-survey`")
        tell_unfinished(cfg, pr_url, e)


def run_loop(cfg: Config, *, pacer, model=None, max_usd=None, book=None, once=False, dry_run=False,
             job_id: str | None = None, kinds: tuple[str, ...] = SUPPORTED) -> int:
    stopper = Stopper(cfg)
    log(f"theon {__version__}")
    newer = UpdateCheck(__version__)
    room = DiskCheck(cfg)
    # Asked once, before any claim; each agent run checks again what really answered.
    name = models.running(cfg.agent, model, cfg.state) if set(kinds) & set(models.KINDS) else None
    light = models.problem(name, cfg.agent) if name is not None else None
    if name:
        log(f"model: {name}")
    if light and dry_run:
        log(f"{light} This dry run goes on, but its result will not be handed in.")
    elif light and not job_id:
        log(f"not starting: {light} Or choose jobs that any model may do: "
            f"--kinds {','.join(k for k in SUPPORTED if k not in models.KINDS and k != 'skill')}")
        stopper.restore()
        return 1
    if cfg.transcriber and "entry" in kinds:
        name = models.running(cfg.agent, cfg.transcriber, cfg.state)
        why = models.problem(name, cfg.agent, transcribing=True) if name is not None else None
        if why and not dry_run:
            log(f"not starting: {why}")
            stopper.restore()
            return 1
        log(f"transcribing with: {name or cfg.transcriber}")
    idle = 0
    unanswered = 0                    # times in a row GitHub gave an error between jobs
    failed: set[str] = set()          # jobs that failed on this machine: not retried this session
    told: set[str] = set()            # jobs we already said we can't do
    failures = 0
    try:
        while not stopper.requested:
            if note := room(time.monotonic()):
                log(note)
            try:
                with gh.no_waiting():
                    if note := newer(time.monotonic()):
                        log(note)
                    jobs = catalog.list_jobs(cfg.catalog)
                    if not dry_run:
                        renew_held(cfg, jobs)
                    if job_id:
                        job = next((j for j in jobs if j.job_id == job_id or str(j.issue) == job_id.lstrip("#")), None)
                        if job is None:
                            log(f"no open job {job_id}")
                            return 1
                        if light and not dry_run and job.kind in models.KINDS:
                            log(f"not starting: {light}")
                            return 1
                    else:
                        cannot: dict[str, str] = {}
                        job = pick(cfg, jobs, dry_run=dry_run, book=book, only=kinds, skip=failed, cannot=cannot)
                        tell_skipped(cannot, told)
            except gh.RateLimited as e:
                log(f"{e}; waiting until then")
                stopper.sleep(e.wait_s)
                continue
            except gh.GitHubError as e:
                if once or job_id:
                    raise
                wait = IDLE_SLEEP_S[min(unanswered, len(IDLE_SLEEP_S) - 1)]
                unanswered += 1
                log(f"GitHub did not answer ({str(e)[:200]}); trying again in {wait // 60} minutes")
                stopper.sleep(wait)
                continue
            unanswered = 0
            if job is None:
                if once:
                    log("no job this worker can take right now")
                    return 0
                wait = IDLE_SLEEP_S[min(idle, len(IDLE_SLEEP_S) - 1)]
                idle += 1
                log(f"no job this worker can take; looking again in {wait // 60} minutes")
                stopper.sleep(wait, every=None if dry_run else (lambda: renew_idle(cfg)))
                continue
            idle = 0
            verdict = pacer.check(job=job) if pacer else None
            if verdict is not None and not verdict.ok:
                if once or (job_id and verdict.final):
                    log(f"not starting: {verdict.reason}")
                    return 2
                if verdict.final:
                    log(f"stopping: {verdict.reason}")
                    return 0
                log(f"pausing {verdict.wait_s / 60:.0f} minutes: {verdict.reason}")
                stopper.sleep(min(verdict.wait_s, 3600), every=None if dry_run else (lambda: renew_idle(cfg)))
                continue
            if verdict is not None:
                log(f"usage: {verdict.reason}")
            if billing.active:
                billing.active.begin(job)
            result = do_job(cfg, job, model=model, dry_run=dry_run, max_usd=max_usd, pacer=pacer)
            if billing.active and billing.active.refused:
                log(f"stopping, since every job would fail: Claude said \"{billing.active.refused}\". Look at the key and "
                    "its credit at https://platform.claude.com, then start again.")
                return 1
            if once or job_id:
                return 0 if result == "done" else 1
            if result == "limit":         # the next job would be refused too: wait for one to be handed in
                log("looking again in an hour")
                stopper.sleep(3600, every=lambda: renew_idle(cfg))
                continue
            if result != "done":
                failed.add(job.job_id)
            if result == "error":
                failures += 1
            else:
                failures = 0
            if failures >= MAX_FAILURES_IN_A_ROW:
                log(f"{failures} jobs in a row failed with an error; stopping so you can look. "
                    "Run `theon doctor`, then start again.")
                return 1
        log("stopped")
        return 0
    except KeyboardInterrupt:
        log("stopped")
        return 130
    finally:
        stopper.restore()
