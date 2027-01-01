"""theon: the Porism conversion worker.

  theon doctor                 check tools and logins
  theon jobs                   list the catalog's open jobs and who holds them
  theon work --once            claim one job, do it, and submit it (v1: survey jobs)
  theon work --loop            keep taking jobs, within the usage you allow, until stopped
  theon work --once --dry-run  do a job locally without claiming or submitting
  theon stop                   ask a running worker to stop after its current step
  theon clean                  delete old logs and job folders, after asking
  theon usage                  your plan's usage, and whether the worker would start
  theon claim|renew|release JOB
  theon add-scan PROVIDER:ID FILE.pdf --certify TEXT
"""
from __future__ import annotations

import argparse
import json
import os
import re
import platform
import shutil
import subprocess
import sys
from pathlib import Path

from theon import __version__, billing, catalog, gh
from theon.config import TESSERACT_LANG, Config


# Claude Code's sandbox runs on macOS, Linux and WSL2, not on native Windows, and the worker
# never runs an agent unsandboxed (agent.py sets failIfUnavailable).  Windows users run the
# worker inside WSL2, where it is an ordinary Linux machine (.github/workflows/windows.yml).
WINDOWS_NOTE = ("the worker does not run on native Windows: Claude Code's sandbox needs macOS, Linux "
                "or WSL2. Install WSL2 with Ubuntu (`wsl --install` in PowerShell) and run the worker "
                "inside it, following the Windows steps at https://porism-library.org/lend-your-ai/#windows")


def native_windows() -> bool:
    return platform.system() == "Windows"


def windows_copy(path: str | None) -> bool:
    """Whether a program found inside WSL is Windows' own: WSL puts Windows' PATH after
    Linux's, so a missing Linux program can be answered by the one on the Windows side."""
    return bool(path) and platform.system() == "Linux" and re.match(r"/mnt/[a-z]/", path) is not None


def install_hint(brew: str, apt: str) -> str:
    return f"`sudo apt install {apt}`" if platform.system() == "Linux" else f"`brew install {brew}` on macOS"


def _run(cmd: list[str]) -> tuple[bool, str]:
    try:
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.TimeoutExpired) as e:
        return False, str(e)
    out = (r.stdout or r.stderr).strip().splitlines()
    return r.returncode == 0, out[0] if out else ""


MODEL_HELP = ("the model for the agent (default: with Codex THEON_CODEX_MODEL, else the agent's own default; "
              "entries need Claude Opus 5.5, GPT-6.1 Sol or stronger: a light model misreads look-alike symbols)")
EFFORT_HELP = "Codex's reasoning effort, e.g. medium (default: THEON_CODEX_EFFORT, else the model's own default)"


def choose_model(cfg: Config, args) -> None:
    """Make --model and --effort hold for every Codex run of this process, and refuse a
    choice Codex does not know before any job is claimed."""
    from theon import codex
    if not hasattr(args, "model"):          # a command that runs no agent
        return
    if args.effort and cfg.agent != "codex":
        sys.exit("--effort goes with --agent codex; for Codex reviews beside Claude Code set THEON_CODEX_EFFORT")
    if cfg.agent == "codex":
        if args.model:
            os.environ["THEON_CODEX_MODEL"] = args.model
        if args.effort:
            os.environ["THEON_CODEX_EFFORT"] = args.effort
        args.model = codex.choice()[0]
    path = codex.find()
    problem = codex.choice_problem(path) if path else None
    if problem:
        sys.exit(f"theon: {problem}")


def choose_billing(cfg: Config, args) -> None:
    """With --api, make every Claude Code run of this process bill the volunteer's key, within
    the budget they name (theon/billing.py)."""
    if not hasattr(args, "api"):            # a command that runs no agent
        return
    how = os.environ.get("THEON_BILLING", "plan")
    if how not in ("plan", "api"):
        sys.exit(f"THEON_BILLING is {how!r}: say plan or api")
    if not args.api and (how == "plan" or cfg.agent == "codex"):
        if args.budget or args.job_usd:
            sys.exit("--budget and --job-usd go with --api")
        return
    if cfg.agent == "codex":
        sys.exit("--api is for Claude Code so far; Codex runs on a ChatGPT plan")
    key = billing.api_key()
    if not key:
        sys.exit("--api needs a key from https://platform.claude.com: export ANTHROPIC_API_KEY, or "
                 "THEON_ANTHROPIC_API_KEY to keep it to the worker")
    spec = args.budget or os.environ.get("THEON_BUDGET")
    if not spec:
        sys.exit("--api spends real money, so say how much: --budget 20/day, 100/week, 300/month, or 50 for this run in all")
    try:
        limits = billing.parse_budget(spec)
    except ValueError as e:
        sys.exit(f"theon: {e}")
    if args.job_usd is not None and args.job_usd <= 0:
        sys.exit("--job-usd: want dollars above 0")
    billing.active = billing.Budget(cfg.state, limits, key, args.job_usd)


def doctor(cfg: Config, args) -> int:
    from theon import skill
    ok = True
    def line(good: bool, what: str, detail: str = "", required: bool = True):
        nonlocal ok
        ok = ok and (good or not required)
        mark = "ok  " if good else ("MISSING" if required else "absent ")
        print(f"  {mark:8} {what}{': ' + detail if detail else ''}")
    print(f"theon {__version__}; state in {cfg.state}; catalog {cfg.catalog}")
    print(f"agent: {cfg.agent} (choose with --agent or THEON_AGENT)")
    if native_windows():
        line(False, "Windows", WINDOWS_NOTE)
    from theon import codex
    codex_path = codex.find() if cfg.agent == "codex" else None
    for prog, need in (("git", True), ("gh", True), (cfg.agent, True), ("tesseract", True), ("jing", False),
                       ("node", False), ("rsvg-convert", False), ("xelatex", False)):
        if prog == "codex":     # may be the copy inside the Codex or ChatGPT app
            good, detail = _run([codex_path, "--version"]) if codex_path else (
                False, "not found: `npm i -g @openai/codex`, or set THEON_CODEX to the app's copy")
            if good and codex_path != shutil.which("codex"):
                detail += f" ({codex_path})"
        elif prog == "jing":      # prints no version; only needed for entry jobs (offline validation)
            good = shutil.which(prog) is not None
            detail = "for entry jobs" if good else "entry jobs need it: " + install_hint("jing-trang", "jing")
        elif prog == "node":      # PreFigure sets its labels with MathJax under Node.js
            good = shutil.which("node") is not None and shutil.which("npm") is not None
            detail = "for figures jobs (PreFigure labels)" if good else "figures jobs need it: " + install_hint("node", "nodejs npm")
        elif prog == "rsvg-convert":  # draws the redraw for `./fig build`; MuPDF drops dashes and arrowheads
            good = shutil.which(prog) is not None
            detail = ("for figures jobs (dashes and arrowheads in redraw.png)" if good else
                      "figures jobs need it, or dashed lines look solid to the agents: "
                      + install_hint("librsvg", "librsvg2-bin"))
        else:
            good, detail = _run([prog, "--version"]) if shutil.which(prog) else (False, "not on PATH")
        found = codex_path if prog == "codex" else shutil.which(prog)
        if windows_copy(found):
            good, detail = False, f"{found} is the Windows copy; install {prog} inside WSL too"
        line(good, prog, detail, need)
    from theon import tesseract
    if shutil.which("tesseract"):
        langs = sorted(set(TESSERACT_LANG.values()))
        have = [l for l in langs if tesseract.has(l)]
        miss = [l for l in langs if not tesseract.has(l)]
        line(not miss, "Tesseract languages", f"have {', '.join(have) or 'none'}" + (
            f"; missing {', '.join(miss)}: jobs in those languages are skipped; "
            + tesseract.install_hint(*miss) if miss else ""), required=False)
        line("eng" in have, "Tesseract English", "" if "eng" in have else tesseract.missing_message("eng"))
    if platform.system() == "Linux" and cfg.agent == "claude":
        for prog in ("bwrap", "socat"):
            line(shutil.which(prog) is not None, prog, "needed by Claude Code's sandbox on Linux")
    if platform.system() == "Linux":
        good, _ = _run(["python3", "-c", "import ensurepip"])
        line(good, "python3-venv", "" if good else "`theon setup` needs it: `sudo apt install python3-venv`")
    if codex_path:
        good, detail = _run([codex_path, "login", "status"])
        line(good, "Codex login", detail or "run `codex login`")
        problem = codex.choice_problem(codex_path)
        line(not problem, "Codex model", problem or codex.describe())
    from theon import models
    if codex_path if cfg.agent == "codex" else shutil.which("claude"):
        cfg.ensure()
        name = models.running(cfg.agent, None, cfg.state)
        why = models.problem(name, cfg.agent) if name is not None else "the agent did not say which model it runs"
        line(not why, "model for entries", why or str(name), required=False)
    try:
        line(True, "GitHub login", gh.login())
        repo = gh.api(f"repos/{cfg.catalog}")
        line(isinstance(repo, dict), "catalog reachable", cfg.catalog)
    except gh.GitHubError as e:
        line(False, "GitHub login", f"run `gh auth login` ({e})")
    from theon import version
    try:
        note = version.update_note(__version__, version.latest())
        print(f"  {'UPDATE' if note else 'ok':8} worker version: {note or 'the newest'}")
    except gh.GitHubError:
        print(f"  {'?':8} worker version: GitHub did not say whether there is a newer one")
    from theon import disk
    full = disk.note(cfg)
    print(f"  {'CLEAN UP' if full else 'ok':8} disk: "
          + (full or f"the worker's logs take {disk.size(disk.logs_size(cfg))}; {disk.size(disk.free(cfg))} free"))
    from theon import pacer
    p = pacer.Pacer(cfg.state, pacer.flat(50), agent=cfg.agent)
    if billing.active:
        why = billing.active.key_problem()
        line(not why, "Claude API key", why or f"{billing.active.describe()}")
    elif cfg.agent == "claude" and billing.api_key():
        line(True, "Claude API key", "found, but not used: the worker runs on your plan unless you say --api")
    got = p.probe() if not billing.active and (codex_path if cfg.agent == "codex" else shutil.which("claude")) else []
    if not billing.active:
        line(bool(got), "plan usage readable", ", ".join(f"{r.window} {r.used:.0f}%" for r in got)
         or ("`codex app-server` gave no reading; the worker will not start jobs until it does"
             if cfg.agent == "codex" else
             "`claude -p /usage` gave no reading, and the worker will not start jobs without one; "
             "is Claude Code logged in to a Pro or Max plan? (With an API key: --api)"),
             required=False)
    skill_ok = (cfg.skill / "SKILL.md").exists()
    line(skill_ok, "scan-to-pretext skill", str(cfg.skill) if skill_ok else "run `theon setup`", required=False)
    if skill_ok:
        python_ok = skill.python_ready(cfg)
        line(python_ok, "the skill's Python", "" if python_ok else "not set up: run `theon setup` again")
    pin = None if cfg.pretext_override else skill.books_pretext(cfg)
    here = bool(cfg.pretext_override) or bool(pin) and (cfg.state / "pretext" / pin["core"][:12] / "pretext" / "pretext").exists()
    line(here, "PreTeXt", f"your own, {cfg.pretext_override}" if cfg.pretext_override else
         f"{pin['pretext']}, the version the books build with" + ("" if here else ": the next job or `theon setup` gets it")
         if pin else "the catalog does not say which version the books use", required=False)
    redraw_ok = (cfg.redraw_skill / "SKILL.md").exists()
    line(redraw_ok, "prefigure-redraw skill", str(cfg.redraw_skill) if redraw_ok else "run `theon setup`",
         required=False)
    if not ok:
        print("Not ready: see MISSING above.")
    return 0 if ok else 1


def setup(cfg: Config, args) -> int:
    from theon import skill
    cfg.ensure()
    skill.ensure(cfg, update_pretext=True)
    skill.ensure_redraw(cfg)
    if not skill.python_ready(cfg):
        print("\ntheon: setup FAILED: the skill's Python environment is not there (the reason is above)."
              + (" On Debian and Ubuntu: `sudo apt install python3-venv python3-dev libcairo2-dev "
                 "pkg-config`, then `theon setup` again."
                 if platform.system() == "Linux" else ""))
        return 1
    print("\ntheon: setup is done. The worker does not need xelatex, whatever the report above says.")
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


def make_pacer(cfg: Config, args):
    from theon import pacer
    curve = pacer.parse_curve(args.pace) if args.pace else pacer.flat(args.max)
    cfg.pace = (curve, args.margin)       # also for a Codex reviewer beside a Claude Code that bills a key
    if billing.active:
        return billing.active
    return pacer.Pacer(cfg.state, curve, margin=args.margin, agent=cfg.agent)


def work(cfg: Config, args) -> int:
    from theon import loop
    if not (args.once or args.loop):
        sys.exit("say --once for one job, or --loop to keep going until stopped")
    if native_windows():
        sys.exit(f"theon: {WINDOWS_NOTE}")
    cfg.transcriber = args.transcriber or cfg.transcriber
    if cfg.transcriber and cfg.agent != "claude":
        sys.exit("--transcriber (or THEON_TRANSCRIBER) goes with Claude Code: with Codex, one model does every step")
    cfg.ensure()
    kinds = kinds_arg(args)
    if billing.active:
        if why := billing.active.key_problem():
            sys.exit(f"theon: not starting: {why}. Look at it at https://platform.claude.com")
        print(f"Claude Code bills your API key: {billing.active.describe()}; {billing.active.reach()}")
    elif cfg.agent == "claude" and billing.api_key():
        print("An API key is set, but the worker runs on your Claude plan; --api --budget 20/day would use the key.")
    from theon import codex
    if cfg.agent == "codex" or (cfg.finish and "codex" in cfg.reviewers and codex.find()):
        print(f"Codex runs, reviews included, use {codex.describe()}"
              + ("" if all(codex.choice()) else " (fix both with THEON_CODEX_MODEL and THEON_CODEX_EFFORT)"))
    return loop.run_loop(cfg, pacer=make_pacer(cfg, args), model=args.model, max_usd=args.max_usd,
                         book=args.book, once=args.once, dry_run=args.dry_run, job_id=args.job,
                         kinds=kinds)


def kinds_arg(args) -> tuple[str, ...]:
    from theon.loop import SUPPORTED
    kinds = tuple(k for k in (args.kinds or ",".join(SUPPORTED)).split(",") if k)
    kinds = tuple(k for k in kinds if k not in (args.skip_kinds or "").split(","))
    bad = [k for k in kinds if k not in SUPPORTED]
    if bad:
        sys.exit(f"unknown job kind(s) {', '.join(bad)}; this version does {', '.join(SUPPORTED)}")
    return kinds


def review(cfg: Config, args) -> int:
    from theon.jobs import review as review_job
    cfg.ensure()
    job = review_job.job_for(cfg, args.book, args.entry)
    res = review_job.run(cfg, job, args.ref, tag=args.tag or "", conventions_ref=args.conventions_from,
                         model=args.model, max_usd=args.max_usd)
    return 0 if res["ok"] and res["findings_file"] else 1


def review_survey(cfg: Config, args) -> int:
    from theon.jobs import review as review_job
    cfg.ensure()
    res = review_job.run_survey(cfg, args.book, args.ref, tag=args.tag or "", model=args.model,
                                max_usd=args.max_usd)
    return 0 if res["ok"] and res["findings_file"] else 1


def finish_cmd(cfg: Config, args) -> int:
    from theon.jobs import finish
    cfg.ensure()
    reviewers = tuple(r for r in (args.reviewers or ",".join(cfg.reviewers)).split(",") if r)
    res = finish.run(cfg, args.book, args.entry, args.pr, reviewers=reviewers, merge=not args.no_merge,
                     model=args.model, max_usd=args.max_usd)
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


def finish_survey_cmd(cfg: Config, args) -> int:
    from theon.catalog import Job, choose_scan, load_yaml, read_file
    from theon.jobs import finish
    cfg.ensure()
    rec = load_yaml(read_file(cfg.catalog, f"books/{args.book}.yml"))
    sources = load_yaml(read_file(cfg.catalog, "sources.yml")) or {}
    job = Job(job_id=f"{args.book}/survey", kind="survey", issue=(rec.get("survey") or {}).get("issue") or 0,
              book_id=args.book, title=str(rec.get("title")), language=str(rec.get("language", "en")),
              rights_basis=(rec.get("rights") or {}).get("basis"), scan=choose_scan(rec, sources), record=rec)
    res = finish.run_survey(cfg, job, args.pr, merge=not args.no_merge, model=args.model, max_usd=args.max_usd)
    print(json.dumps(res, indent=2))
    return 0 if res.get("ok") else 1


def figures_cmd(cfg: Config, args) -> int:
    """A figures job run by hand, with no claim: the book's crops (or one entry's figures,
    with --entry), drawn, reviewed and put into a pull request (none with --dry-run)."""
    from theon.catalog import Job, choose_scan, load_yaml, read_file
    from theon.jobs import figures
    cfg.ensure()
    rec = load_yaml(read_file(cfg.catalog, f"books/{args.book}.yml"))
    sources = load_yaml(read_file(cfg.catalog, "sources.yml")) or {}
    job = Job(job_id=f"{args.book}/{args.entry + '/figures-0' if args.entry else 'figures'}", kind="figures",
              issue=0, book_id=args.book, title=str(rec.get("title")), language=str(rec.get("language", "en")),
              rights_basis=(rec.get("rights") or {}).get("basis"), scan=choose_scan(rec, sources), record=rec,
              entry_id=args.entry, reports=[int(n) for n in (args.reports or "").split(",") if n])
    out = figures.run(cfg, job, model=args.model, dry_run=args.dry_run, max_usd=args.max_usd,
                      only=[s for s in (args.only or "").split(",") if s] or None, start_from=args.start_from)
    print(out.message)
    return 0 if out.ok else 1


def score_cmd(cfg: Config, args) -> int:
    """Score a book checkout's mathematics against its key: no agent, no tokens."""
    from importlib import resources
    from pathlib import Path
    from theon import score
    book_dir = Path(args.dir)
    book_id = args.book
    if not book_id:
        m = re.search(r"^book_id:\s*(\S+)", (book_dir / "porism.yml").read_text(), re.M) if (book_dir / "porism.yml").exists() else None
        book_id = m.group(1) if m else book_dir.resolve().name
    set_dir = Path(args.set) if args.set else Path(str(resources.files("theon").joinpath("evalsets", book_id)))
    if not (set_dir / "key.txt").exists():
        print(f"no scoring set for {book_id} ({set_dir}): it needs key.txt naming a LaTeX key")
        return 2
    scores, settled = score.score_book(book_dir, set_dir, cfg.state / "keys", only=args.entry)
    print(score.report(scores, limit=args.limit))
    if settled:
        print(f"\n{settled} difference(s) already settled on the page image are left out ({set_dir / 'accepted.txt'}).")
    return 1 if any(s.symbol_differences for s in scores.values()) else 0


def cost_cmd(cfg: Config, args) -> int:
    """Where the tokens of past agent runs went, from the worker's own logs."""
    from pathlib import Path
    from theon import costs, disk
    runs: dict = {} if args.logs else {r["log"]: r for r in disk.kept_costs(cfg)}     # their logs are deleted
    runs |= {f.name: f for f in Path(args.logs or cfg.logs).glob("*.jsonl")}
    names = [n for n in sorted(runs) if not args.match or args.match in n]
    print(costs.table([runs[n] if isinstance(runs[n], dict) else costs.summarize(runs[n]) for n in names[-args.last:]]))
    return 0


def xrefs_cmd(cfg: Config, args) -> int:
    """Turn a book checkout's XREF comments into links, where the target is there: no agent, no tokens."""
    from theon import xrefs
    res = xrefs.link_checkout(args.dir, write=args.write)
    if args.report:
        Path(args.report).write_text(xrefs.report_md(res))
    for l in res.links:
        print(f"{l.entry}:{l.line}: {l.printed} -> {l.ref}")
    print(f"{len(res.links)} link(s) {'made' if args.write else 'can be made (--write makes them)'}; "
          f"{len(res.left)} reference(s) stay as comments")
    for why, n in xrefs.reasons(res.left).most_common():
        print(f"  {n:4} {why}")
    if args.verbose:
        for x in res.left:
            print(f"{x.entry}:{x.line}: {x.comment} ({x.reason})")
    return 0


def citations_cmd(cfg: Config, args) -> int:
    """Read every citation in the library's books, link those to works it has: no agent, no tokens."""
    from collections import Counter
    from theon import citations
    out = citations.link_library(args.books, args.catalog, write=args.write, reports=args.reports,
                                 live=None if args.no_site else citations.fetcher())
    if args.csv:
        Path(args.csv).write_text(citations.index_csv(out.citations))
    for c in out.citations:
        if c.href:
            print(f"{c.book}/{c.entry}, p. {c.page}: {c.printed} -> {c.href}")
    made = sum(bool(c.href) for c in out.citations)
    print(f"{len(out.citations)} citation(s); {made} link(s) {'made' if args.write else 'can be made (--write makes them)'}")
    for why, n in Counter(c.why for c in out.citations if not c.href).most_common():
        print(f"  {n:5} {why}")
    return 0


def glyphs_cmd(cfg: Config, args) -> int:
    """Draw a glyph sheet from a survey (or any YAML with `conventions` that carry crops)."""
    from pathlib import Path
    from theon import skill, tools
    from theon.record import yaml
    survey = yaml().load(Path(args.survey).read_text()) or {}
    import json
    rules = json.loads(json.dumps(survey.get("conventions") or [], default=list))
    title = args.title or f"{survey.get('title') or survey.get('book_id') or Path(args.survey).stem}: glyph sheet"
    drawn = tools.glyph_sheet(args.python or skill.python(cfg), Path(args.scan), title, rules, Path(args.out))
    if not drawn:
        print("nothing drawn: the conventions carry no crops, or PyMuPDF is missing")
        return 1
    print(f"{args.out}: {drawn} place(s) from the scan")
    return 0


def questions_cmd(cfg: Config, args) -> int:
    """Draw the questions the reviews left about a book's entries, for someone with the scan."""
    from pathlib import Path
    from theon import catalog, gh, questions, skill, tools
    from theon.jobs import finish
    from theon.jobs.entry import book_repo
    from theon.jobs.review import job_for
    from theon.sources import fetch
    from theon.sources.links import ScanLinks
    cfg.ensure()
    job = job_for(cfg, args.book, args.entry or "")
    if job.scan is None:
        sys.exit(f"the catalog lists no scan of {args.book}")
    repo = book_repo(cfg, job)
    if args.entry:
        entries = [args.entry]
    else:
        listing = gh.api(f"repos/{repo}/contents/transcription/review")
        there = {str(e.get("id")) for e in job.record.get("contents") or []}
        entries = [f["name"][:-4] for f in listing  # type: ignore[union-attr,index]
                   if f["name"].endswith(".yml") and f["name"][:-4] in there]
    try:
        pdf = fetch.get(cfg, job.scan)
    except fetch.ScanUnavailable as e:
        sys.exit(str(e))
    skill.ensure(cfg, update_pretext=False)
    survey = catalog.load_yaml(catalog.read_file(repo, "survey.yml")) or {}
    pages = survey.get("pdf_pages") if isinstance(survey.get("pdf_pages"), int) else None
    links = ScanLinks.for_scan(job.scan.provider, job.scan.provider_id, pages, job.scan.inserted)
    out = Path(args.out or f"{args.book}-questions")
    drawn = 0
    for eid in entries:
        record = catalog.load_yaml(catalog.read_file(repo, f"transcription/review/{eid}.yml")) or {}
        asked = [d for d in record.get("decisions") or [] if isinstance(d, dict) and d.get("verdict") == "question"]
        cards = [c for d in asked if (c := questions.drawing(d, links, pages, alone=True))]
        if not cards:
            continue
        out.mkdir(parents=True, exist_ok=True)
        photos = out / "photographs"
        finish.photographs(job.scan, links, [], photos, more=questions.pages_of(cards))
        for f in tools.question_pictures(skill.python(cfg), pdf, [
                {"out": str(out / f"{eid}.png"), "cards": cards, "title": f"{job.title}: questions about {eid}"}],
                out / f"{eid}.json", photos):
            print(f)
            drawn += 1
    if not drawn:
        print("nothing to draw: no question there has a place on the page recorded")
    return 0 if drawn else 1


def stop(cfg: Config, args) -> int:
    cfg.ensure()
    (cfg.state / "stop").touch()
    print("A running worker will stop after its current step.")
    return 0


def clean_cmd(cfg: Config, args) -> int:
    """Delete old logs and job folders (theon/disk.py), after showing them and asking."""
    from theon import disk
    if args.days < 1:
        sys.exit("--days: at least 1, so that nothing a running worker still needs is deleted")
    what = disk.plan(cfg, args.days, scans=args.scans)
    print(f"In {cfg.state}, not used in the last {args.days} day(s):")
    print(f"  {len(what.logs):5} log file(s), {disk.size(disk.freed(what.logs))}")
    print(f"  {len(what.jobs):5} job folder(s), {disk.size(disk.freed(what.jobs))}")
    if args.scans:
        print(f"  {len(what.scans):5} scan folder(s), {disk.size(disk.freed(what.scans))}; "
              "they are downloaded and read again if a job needs them")
        if what.by_hand:
            print(f"        {what.by_hand} scan(s) you added by hand are kept")
        if disk.busy(cfg):
            print("        a worker is running, so downloaded scans are kept for now")
    if not what.all:
        print("Nothing to delete.")
        return 0
    if args.dry_run:
        print("Nothing deleted (--dry-run).")
        return 0
    print("Each run's turns and cost are kept in runs.csv, for `theon cost`. An unfinished job in these folders "
          "would start again from the beginning.")
    if not args.yes:
        if not sys.stdin.isatty():
            print("Nothing deleted: say --yes to delete without being asked.")
            return 1
        if input("Delete them for good? [y/N] ").strip().lower() not in ("y", "yes"):
            print("Nothing deleted.")
            return 1
    was = disk.free(cfg)
    failed = disk.clean(cfg, what, args.days)
    for f in failed:
        print(f"  not deleted: {f}")
    print(f"Done: {disk.size(max(0, disk.free(cfg) - was))} freed, {disk.size(disk.free(cfg))} free on this disk.")
    return 1 if failed else 0


def usage(cfg: Config, args) -> int:
    p = make_pacer(cfg, args)
    if billing.active:
        for period in ("day", "week", "month"):
            print(f"last {billing.PERIODS[period] // 86400:2} day(s): ${billing.active.spent(period):.2f} at list price")
        print(f"{billing.active.describe()}; {billing.active.reach()}")
        return 0
    p.probe()
    for w, r in sorted(p.load().items()):
        from datetime import datetime
        print(f"{w:10} {r.used:5.1f}% used, resets {datetime.fromtimestamp(r.resets_at):%a %H:%M}")
    v = p.check()
    print(("may start a job: " if v.ok else f"would wait {v.wait_s / 60:.0f} min: ") + v.reason)
    return 0 if v.ok else 2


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
    inserted = fetch.scan_info(cfg, Scan(provider, ident, "manual")).get("inserted")
    if inserted:
        print(f"pages put in from another copy: PDF {', '.join(map(str, inserted))}")
    return 0


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(prog="theon", description="The Porism conversion worker.")
    p.add_argument("--version", action="version", version=f"theon {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("doctor", help="check tools and logins").set_defaults(fn=doctor)
    sub.add_parser("setup", help="fetch the pinned skill and set up PreTeXt").set_defaults(fn=setup)
    sub.add_parser("jobs", help="list open jobs").set_defaults(fn=jobs)
    w = sub.add_parser("work", help="do a job")
    w.add_argument("--once", action="store_true", help="one job, then stop")
    w.add_argument("--loop", action="store_true", help="keep going until Ctrl-C or `theon stop`")
    w.add_argument("--dry-run", action="store_true", help="no claim, no pull request, no comments")
    w.add_argument("--job", help="a job id or issue number")
    w.add_argument("--book", help="only jobs of this book")
    w.add_argument("--kinds", help="only these job kinds, comma-separated (default: every kind this version does)")
    w.add_argument("--skip-kinds", help="never these job kinds, comma-separated, e.g. scout")
    w.add_argument("--model", help=MODEL_HELP)
    w.add_argument("--transcriber", metavar="MODEL",
                   help="let another Claude model transcribe entries, e.g. sonnet, which costs less; the main model "
                        "still does the rest, and the reviewer is told to look more closely (default: THEON_TRANSCRIBER, "
                        "else the main model)")
    w.add_argument("--effort", help=EFFORT_HELP)
    w.add_argument("--max-usd", type=float, help="stop any one agent run past this cost (Claude Code)")
    w.set_defaults(fn=work)
    d = sub.choices["doctor"]
    for parser in (w, u := sub.add_parser("usage", help="plan usage, and whether a job would start"), d):
        parser.add_argument("--agent", choices=("claude", "codex"),
                            help="the agent that does the work (default: THEON_AGENT, else claude)")
    for parser in (w, u):
        parser.add_argument("--max", type=float, default=50.0,
                            help="never let any usage window pass this percent (default 50)")
        parser.add_argument("--pace", help="a budget curve instead, time:budget points, e.g. 0:10,50:40,100:60")
        parser.add_argument("--margin", type=float, default=5.0,
                            help="percent kept free for the job about to start (default 5)")
    u.set_defaults(fn=usage)
    sub.add_parser("stop", help="stop a running worker after its step").set_defaults(fn=stop)
    cl = sub.add_parser("clean", help="delete old logs and job folders, after showing them and asking")
    cl.add_argument("--days", type=int, default=7, help="keep what was used in the last DAYS days (default 7, at least 1)")
    cl.add_argument("--scans", action="store_true",
                    help="also delete downloaded scans and their page images; scans you added by hand are kept")
    cl.add_argument("--dry-run", action="store_true", help="only show what would be deleted")
    cl.add_argument("--yes", action="store_true", help="delete without asking")
    cl.set_defaults(fn=clean_cmd)
    for name in ("claim", "renew", "release"):
        c = sub.add_parser(name, help=f"/{name} a job by hand")
        c.add_argument("job")
        if name == "release":
            c.add_argument("--note")
        c.set_defaults(fn=claim_cmd)
    r = sub.add_parser("review", help="have a fresh agent review an entry against the scan (no claim, no PR)")
    r.add_argument("book", help="the book's catalog id")
    r.add_argument("entry", help="the entry's id")
    r.add_argument("--ref", default="origin/main",
                   help="the revision of the book repository to review (a commit, a branch, origin/pr/N)")
    r.add_argument("--tag", help="a label for this run's folder and results")
    r.add_argument("--conventions-from", metavar="REF",
                   help="give the reviewer transcription/conventions.md as it is at REF (e.g. origin/main)")
    r.add_argument("--model", help=MODEL_HELP)
    r.add_argument("--effort", help=EFFORT_HELP)
    r.add_argument("--max-usd", type=float)
    r.add_argument("--agent", choices=("claude", "codex"))
    r.set_defaults(fn=review)
    f = sub.add_parser("finish", help="review an entry's pull request, fix what the reviews confirm, and merge it")
    f.add_argument("book", help="the book's catalog id")
    f.add_argument("entry", help="the entry's id")
    f.add_argument("pr", type=int, help="the pull request's number in the book repository")
    f.add_argument("--reviewers", help="comma-separated, default THEON_REVIEWERS or claude,codex")
    f.add_argument("--no-merge", action="store_true", help="push the fixes and report, but do not merge")
    f.add_argument("--model", help=MODEL_HELP)
    f.add_argument("--effort", help=EFFORT_HELP)
    f.add_argument("--max-usd", type=float)
    f.add_argument("--agent", choices=("claude", "codex"), help="the agent that fixes")
    f.set_defaults(fn=finish_cmd)
    fs = sub.add_parser("finish-survey", help="review a survey's pull request, fix what the review confirms, and merge it")
    fs.add_argument("book", help="the book's catalog id")
    fs.add_argument("pr", type=int, help="the survey pull request's number in the catalog")
    fs.add_argument("--no-merge", action="store_true")
    fs.add_argument("--model", help=MODEL_HELP)
    fs.add_argument("--effort", help=EFFORT_HELP)
    fs.add_argument("--max-usd", type=float)
    fs.add_argument("--agent", choices=("claude", "codex"))
    fs.set_defaults(fn=finish_survey_cmd)
    rs = sub.add_parser("review-survey", help="have a fresh agent review a survey against the scan")
    rs.add_argument("book", help="the book's catalog id")
    rs.add_argument("--ref", default="main", help="the catalog revision holding the survey (e.g. a survey PR's branch)")
    rs.add_argument("--tag")
    rs.add_argument("--model", help=MODEL_HELP)
    rs.add_argument("--effort", help=EFFORT_HELP)
    rs.add_argument("--max-usd", type=float)
    rs.add_argument("--agent", choices=("claude", "codex"))
    rs.set_defaults(fn=review_survey)
    fg = sub.add_parser("figures", help="redraw a book's figures in PreFigure, review them, open a pull request (no claim)")
    fg.add_argument("book", help="the book's catalog id")
    fg.add_argument("--entry", help="only this entry's figures, the redrawn ones included (as for a readers' report)")
    fg.add_argument("--reports", help="with --entry: comma-separated report issue numbers in the book repository")
    fg.add_argument("--only", help="comma-separated crop names, e.g. ch1-figure-1")
    fg.add_argument("--dry-run", action="store_true", help="no pull request; the work stays in the job's folder")
    fg.add_argument("--start-from", metavar="DIAGRAM_XML",
                    help="with --only and one crop: start from this diagram (e.g. a hand-corrected earlier try), review first")
    fg.add_argument("--model", help=MODEL_HELP)
    fg.add_argument("--effort", help=EFFORT_HELP)
    fg.add_argument("--max-usd", type=float, help="per agent run")
    fg.add_argument("--agent", choices=("claude", "codex"))
    fg.set_defaults(fn=figures_cmd)

    sc = sub.add_parser("score", help="score a book checkout's mathematics against a LaTeX key (no agent, no tokens)")
    sc.add_argument("dir", help="a checkout of the book repository")
    sc.add_argument("--book", help="the book's catalog id (default: from porism.yml)")
    sc.add_argument("--entry", help="only this entry")
    sc.add_argument("--set", help="the scoring set's folder (default: the one shipped for this book)")
    sc.add_argument("--limit", type=int, default=60, help="how many differences to list")
    sc.set_defaults(fn=score_cmd)
    co = sub.add_parser("cost", help="where past agent runs spent their tokens, from the logs")
    co.add_argument("--logs", help="the folder of .jsonl logs (default: the worker's own)")
    co.add_argument("--match", help="only logs whose name contains this (a book id, 'review', 'entry')")
    co.add_argument("--last", type=int, default=40, help="how many of the newest logs")
    co.set_defaults(fn=cost_cmd)
    xr = sub.add_parser("xrefs", help="turn a book checkout's XREF comments into links (no agent, no tokens)")
    xr.add_argument("dir", help="a checkout of the book repository")
    xr.add_argument("--write", action="store_true", help="change the entries (default: only say what would change)")
    xr.add_argument("--report", metavar="FILE", help="write what was done as Markdown, for a pull request")
    xr.add_argument("--verbose", action="store_true", help="list the references that stay comments, and why")
    xr.set_defaults(fn=xrefs_cmd)
    ci = sub.add_parser("citations", help="find the citations in the library's books, and link those to works it has (no agent, no tokens)")
    ci.add_argument("books", help="a folder of book checkouts, each named by its record id")
    ci.add_argument("catalog", help="a checkout of the catalog")
    ci.add_argument("--write", action="store_true", help="change the entries (default: only say what would change)")
    ci.add_argument("--csv", metavar="FILE", help="write every citation there, as the catalog's citations.csv")
    ci.add_argument("--reports", metavar="DIR", help="write one Markdown report per changed book there, for its pull request")
    ci.add_argument("--no-site", action="store_true", help="do not check that each place is on the site already")
    ci.set_defaults(fn=citations_cmd)
    gl = sub.add_parser("glyphs", help="draw a book's glyph sheet from its survey and scan (no agent, no tokens)")
    gl.add_argument("scan", help="the scan (PDF)")
    gl.add_argument("survey", help="the survey (YAML) whose conventions carry crops")
    gl.add_argument("out", help="the picture to write (PNG)")
    gl.add_argument("--title")
    gl.add_argument("--python", help="a Python with PyMuPDF (default: the skill's)")
    gl.set_defaults(fn=glyphs_cmd)
    qs = sub.add_parser("questions", help="draw the reviews' open questions beside the scan (no agent, no tokens)")
    qs.add_argument("book", help="the book's catalog id")
    qs.add_argument("entry", nargs="?", help="only this entry's")
    qs.add_argument("--out", help="the folder to write (default: BOOK-questions here)")
    qs.set_defaults(fn=questions_cmd)
    a = sub.add_parser("add-scan", help="add a scan you downloaded by hand")
    a.add_argument("scan", help="PROVIDER:ID as the catalog records it")
    a.add_argument("file")
    a.add_argument("--certify", required=True, help="who supplies it and on what rights basis")
    a.set_defaults(fn=add_scan)
    for parser in (w, u, d, r, f, fs, rs, fg):
        parser.add_argument("--api", action="store_true", help="bill Claude Code to your Anthropic API key "
                            "(ANTHROPIC_API_KEY) instead of a plan; needs --budget (default: THEON_BILLING)")
        parser.add_argument("--budget", metavar="USD", help="with --api, the most to spend: 20/day, 100/week, 300/month "
                            "(rolling), several with commas, or 50 for this run in all (default: THEON_BUDGET)")
        parser.add_argument("--job-usd", type=float, metavar="USD", help="with --api, the dollars that must be "
                            "left before a job starts (default: near the most such a job has cost, by kind and pages, e.g. 15 for a 20-page entry)")
    args = p.parse_args(argv)
    cfg = Config()
    if getattr(args, "agent", None):
        cfg.agent = args.agent
    if cfg.agent not in ("claude", "codex"):
        sys.exit(f"THEON_AGENT is {cfg.agent!r}: say claude or codex")
    choose_model(cfg, args)
    choose_billing(cfg, args)
    sys.exit(args.fn(cfg, args))
