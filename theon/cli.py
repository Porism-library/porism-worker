"""theon: the Porism conversion worker.

  theon doctor                 check tools and logins
  theon jobs                   list the catalog's open jobs and who holds them
  theon work --once            claim one job, do it, and submit it (v1: survey jobs)
  theon work --once --dry-run  do a job locally without claiming or submitting
  theon claim|renew|release JOB
  theon add-scan PROVIDER:ID FILE.pdf --certify TEXT
"""
from __future__ import annotations

import argparse
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from theon import __version__, catalog, gh
from theon.config import Config

SUPPORTED = ("survey",)


def _run(cmd: list[str]) -> tuple[bool, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    out = (r.stdout or r.stderr).strip().splitlines()
    return r.returncode == 0, out[0] if out else ""


def doctor(cfg: Config, args) -> int:
    ok = True
    def line(good: bool, what: str, detail: str = "", required: bool = True):
        nonlocal ok
        ok = ok and (good or not required)
        mark = "ok  " if good else ("MISSING" if required else "absent ")
        print(f"  {mark:8} {what}{': ' + detail if detail else ''}")
    print(f"theon {__version__}; state in {cfg.state}; catalog {cfg.catalog}")
    for prog, need in (("git", True), ("gh", True), ("claude", True), ("tesseract", True), ("xelatex", False)):
        good, detail = _run([prog, "--version"]) if shutil.which(prog) else (False, "not on PATH")
        line(good, prog, detail, need)
    if platform.system() == "Linux":
        for prog in ("bwrap", "socat"):
            line(shutil.which(prog) is not None, prog, "needed by Claude Code's sandbox on Linux")
    try:
        line(True, "GitHub login", gh.login())
        repo = gh.api(f"repos/{cfg.catalog}")
        line(isinstance(repo, dict), "catalog reachable", cfg.catalog)
    except gh.GitHubError as e:
        line(False, "GitHub login", f"run `gh auth login` ({e})")
    skill_ok = (cfg.skill / "SKILL.md").exists()
    line(skill_ok, "pdf-to-pretext skill", str(cfg.skill) if skill_ok else "run `theon setup`", required=False)
    if not ok:
        print("Not ready: see MISSING above.")
    return 0 if ok else 1


def setup(cfg: Config, args) -> int:
    from theon import skill
    cfg.ensure()
    skill.ensure(cfg, update_pretext=True)
    return 0


def jobs(cfg: Config, args) -> int:
    for j in catalog.list_jobs(cfg.catalog):
        who = "open" if j.claim.status == "open" else f"{j.claim.status} by {j.claim.by}"
        scan = f"{j.scan.provider}:{j.scan.provider_id} ({j.scan.fetch})" if j.scan else "no scan"
        print(f"#{j.issue:<4} {j.job_id:55} {who:28} {scan}")
    return 0


def _find(cfg: Config, job_id: str) -> catalog.Job:
    for j in catalog.list_jobs(cfg.catalog):
        if j.job_id == job_id or str(j.issue) == job_id.lstrip("#"):
            return j
    sys.exit(f"no open job {job_id}")


def pick(cfg: Config, args) -> catalog.Job | None:
    from theon.sources import fetch
    if args.job:
        return _find(cfg, args.job)
    me = None if args.dry_run else gh.login()
    candidates = [j for j in catalog.list_jobs(cfg.catalog) if j.kind in SUPPORTED and j.rights_basis and j.scan]
    if args.book:
        candidates = [j for j in candidates if j.book_id == args.book]
    mine = [j for j in candidates if j.claim.status == "claimed" and j.claim.by == me]
    if mine:
        return mine[0]                          # unfinished business first
    usable = [j for j in candidates if j.claim.status == "open"
              and (j.scan.fetch == "auto" or fetch.cached(cfg, j.scan))]
    return usable[0] if usable else None


def work(cfg: Config, args) -> int:
    if not args.once:
        sys.exit("v1 does one job per run: use `theon work --once`. The loop comes next.")
    from theon.jobs import survey
    cfg.ensure()
    job = pick(cfg, args)
    if job is None:
        print("No job this worker can take right now.")
        return 0
    if job.kind not in SUPPORTED:
        sys.exit(f"{job.job_id} is a {job.kind} job; this version does only {', '.join(SUPPORTED)}")
    print(f"Job {job.job_id} (#{job.issue}): {job.title}")
    if not args.dry_run:
        try:
            catalog.claim(cfg.catalog, job)
        except catalog.ClaimLost as e:
            print(f"Not ours: {e}")
            return 1
        print(f"Claimed #{job.issue}.")
    try:
        out = survey.run(cfg, job, model=args.model, dry_run=args.dry_run, max_usd=args.max_usd)
    except KeyboardInterrupt:
        if not args.dry_run:
            catalog.release(cfg.catalog, job, "Stopped by the volunteer before finishing; nothing submitted.")
        raise
    except Exception as e:
        if not args.dry_run:
            catalog.release(cfg.catalog, job, f"The worker failed: {str(e)[:400]}")
        raise
    print(out.message)
    if args.dry_run:
        return 0 if out.ok else 1
    if out.ok and out.pr:
        facts = out.report.facts if out.report else {}
        catalog.submit(cfg.catalog, job, out.pr,
                       f"Survey done by porism-worker {__version__}: {facts.get('entries')} entries, "
                       f"{facts.get('figures')} figures, {facts.get('uncertain')} doubts noted for the reviewer.")
        print(f"Submitted on #{job.issue}.")
        return 0
    catalog.release(cfg.catalog, job, out.message[:1500])
    print(f"Released #{job.issue} with a note.")
    return 1


def claim_cmd(cfg: Config, args) -> int:
    job = _find(cfg, args.job)
    if args.cmd == "claim":
        st = catalog.claim(cfg.catalog, job)
        print(f"claimed until {st.expires}")
    elif args.cmd == "renew":
        catalog.renew(cfg.catalog, job)
    else:
        catalog.release(cfg.catalog, job, args.note or "")
    return 0


def add_scan(cfg: Config, args) -> int:
    from theon.catalog import Scan
    from theon.sources import fetch
    provider, _, ident = args.scan.partition(":")
    if not ident:
        sys.exit("name the scan as PROVIDER:ID, as the catalog records it (e.g. hathitrust:uc1.b4084466)")
    cfg.ensure()
    pdf = fetch.add_manual(cfg, Scan(provider, ident, "manual"), Path(args.file), args.certify)
    print(f"added {pdf} (sha256 {fetch.scan_info(cfg, Scan(provider, ident, 'manual'))['sha256']})")
    return 0


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="theon", description="The Porism conversion worker.")
    p.add_argument("--version", action="version", version=f"theon {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="check tools and logins").set_defaults(fn=doctor)
    sub.add_parser("setup", help="fetch the pinned skill and set up PreTeXt").set_defaults(fn=setup)
    sub.add_parser("jobs", help="list open jobs").set_defaults(fn=jobs)
    w = sub.add_parser("work", help="do a job")
    w.add_argument("--once", action="store_true", help="one round, then stop")
    w.add_argument("--dry-run", action="store_true", help="no claim, no pull request, no comments")
    w.add_argument("--job", help="a job id or issue number")
    w.add_argument("--book", help="only jobs of this book")
    w.add_argument("--model", help="the model for the agent (default: Claude Code's own default)")
    w.add_argument("--max-usd", type=float, help="stop the agent past this cost (API-key users)")
    w.set_defaults(fn=work)
    for name in ("claim", "renew", "release"):
        c = sub.add_parser(name, help=f"/{name} a job by hand")
        c.add_argument("job")
        if name == "release":
            c.add_argument("--note")
        c.set_defaults(fn=claim_cmd)
    a = sub.add_parser("add-scan", help="add a scan you downloaded by hand")
    a.add_argument("scan", help="PROVIDER:ID as the catalog records it")
    a.add_argument("file")
    a.add_argument("--certify", required=True, help="who supplies it and on what rights basis")
    a.set_defaults(fn=add_scan)
    args = p.parse_args(argv)
    sys.exit(args.fn(Config(), args))
