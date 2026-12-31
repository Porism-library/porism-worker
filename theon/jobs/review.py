"""Review jobs: a fresh agent checks one transcribed entry against the scan and lists findings.

The reviewer never edits the book; it writes transcription/review/<entry>/findings.yml.  Run
from the catalog's review jobs later; for now from `theon review BOOK ENTRY --ref REF`, which
reviews the entry as it stands at any revision of the book repository (a pull request's
first commit, say), for experiments that measure what review catches.
"""
from __future__ import annotations

import datetime as dt
import json
import subprocess
from importlib import resources
from pathlib import Path

from theon import agent, skill, tools
from theon.catalog import Job, choose_scan, load_yaml, read_file
from theon.record import load_written
from theon.config import Config
from theon.jobs.entry import _link_scan, book_repo, pdf_range


def prompt_text(entry_id: str, light: str | None = None) -> str:
    """`light`: the lighter model that transcribed the entry, which asks for a closer look."""
    prompts = resources.files("theon").joinpath("prompts")
    text = prompts.joinpath("review.md").read_text()
    if light:
        closely = prompts.joinpath("review-closely.md").read_text().replace("MODEL", light)
        text = text.replace("## What to write\n", closely + "\n## What to write\n", 1)
    return text.replace("ENTRY", entry_id)


def job_for(cfg: Config, book_id: str, entry_id: str) -> Job:
    rec = load_yaml(read_file(cfg.catalog, f"books/{book_id}.yml"))
    sources = load_yaml(read_file(cfg.catalog, "sources.yml")) or {}
    return Job(job_id=f"{book_id}/{entry_id}/review", kind="review", issue=0, book_id=book_id,
               title=str(rec.get("title")), language=str(rec.get("language", "en")),
               rights_basis=(rec.get("rights") or {}).get("basis"), scan=choose_scan(rec, sources),
               record=rec, entry_id=entry_id)


def run(cfg: Config, job: Job, ref: str, *, tag: str = "", conventions_ref: str | None = None,
        model: str | None = None, light: str | None = None,
        max_usd: float | None = None, log=print) -> dict:
    from theon import submit
    from theon.jobs import survey as survey_job
    from theon.sources import fetch
    eid = job.entry_id
    assert eid and job.scan
    repo = book_repo(cfg, job)
    clone, _ = submit.checkout(cfg, repo)        # fetches main and every pull request's head
    sha = subprocess.run(["git", "-C", str(clone), "rev-parse", ref], capture_output=True, text=True,
                         check=True).stdout.strip()
    def show(rel: str) -> str | None:
        r = subprocess.run(["git", "-C", str(clone), "show", f"{sha}:{rel}"], capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None
    survey = load_yaml(show("survey.yml") or read_file(cfg.catalog, f"surveys/{job.book_id}.yml")) or {}
    se = next((e for e in survey.get("contents") or [] if str(e.get("id")) == eid), None)
    if se is None:
        raise SystemExit(f"the survey of {job.book_id} has no entry {eid}")
    first, last = pdf_range(se["pdf_pages"])

    pdf = fetch.get(cfg, job.scan)
    skill.ensure(cfg, update_pretext=False)
    scan_project = cfg.work / "books" / job.book_id / "scan"
    survey_job.prepare(cfg, job, pdf, model or f"{cfg.agent}-default", project=scan_project)

    name = f"review--{job.book_id}--{eid}--{sha[:8]}" + (f"--{tag}" if tag else "") + f"--{cfg.agent}"
    work = cfg.work / name / "book"
    if not (work / "source" / "main.ptx").exists():
        work.mkdir(parents=True, exist_ok=True)
        archive = subprocess.run(["git", "-C", str(clone), "archive", sha], capture_output=True, check=True)
        subprocess.run(["tar", "-x", "-C", str(work)], input=archive.stdout, check=True)
    _link_scan(scan_project, work)
    if conventions_ref:
        # The book's conventions as they stand now, for reviewing an entry written before them.
        text = subprocess.run(["git", "-C", str(clone), "show", f"{conventions_ref}:transcription/conventions.md"],
                              capture_output=True, text=True)
        if text.returncode == 0:
            (work / "transcription" / "conventions.md").write_text(text.stdout)
    rdir = work / "transcription" / "review" / eid
    scan_cmd = tools.install_scan(work, skill.python(cfg), cfg.skill, pdf="transcription/original.pdf",
                                  text="transcription/original.txt", zoom_dir=f"transcription/review/{eid}/zoom")
    (rdir / "job.yml").write_text(json.dumps({
        "book_id": job.book_id, "book_title": job.title, "language": job.language, "reviewing": sha,
        "entry": {"id": eid, "title": str(se.get("title")), "printed_pages": str(se.get("pages") or ""),
                  "pdf_pages": f"{first}-{last}", "file": f"source/entries/{eid}.ptx"},
        "skill": str(cfg.skill),
        "commands": {"pagetext": "./scan pagetext FIRST [LAST]",
                     "zoom": "./scan zoom N LEFT TOP WIDTH HEIGHT NAME"},
    }, indent=2, ensure_ascii=False) + "\n")
    before = (work / "source" / "entries" / f"{eid}.ptx").read_bytes()

    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    logfile = cfg.logs / f"{stamp}-{name}.jsonl"
    log(f"review of {eid} at {sha[:8]} ({repo}), PDF {first}-{last}, agent {cfg.agent}; log {logfile}")
    if light:
        log(f"transcribed by {light}: the reviewer is told to look more closely")
    res = agent.run(prompt_text(eid, light), work, logfile, readable=[cfg.skill],
                    writable=[f"transcription/review/{eid}/**"], commands=[scan_cmd],
                    model=model, max_usd=max_usd, backend=cfg.agent, floor=bool(light) and cfg.agent == "claude")
    if (work / "source" / "entries" / f"{eid}.ptx").read_bytes() != before:
        log("warning: the reviewer changed the transcription; its findings are kept, the change is not")
    findings_file = rdir / "findings.yml"
    findings = load_written(findings_file) if findings_file.exists() else None
    out_dir = cfg.state / "reviews"
    out_dir.mkdir(parents=True, exist_ok=True)
    result = {"book_id": job.book_id, "entry": eid, "reviewed": sha, "agent": cfg.agent, "model": res.model,
              "ok": res.ok, "turns": res.turns, "seconds": res.seconds, "cost_usd": res.cost_usd,
              "log": str(logfile), "findings_file": str(findings_file) if findings_file.exists() else None,
              "findings": len((findings or {}).get("findings") or []) if isinstance(findings, dict) else None}
    (out_dir / f"{name}.json").write_text(json.dumps(result, indent=2))
    if findings_file.exists():
        (out_dir / f"{name}.findings.yml").write_text(findings_file.read_text())
    log(f"review: ok={res.ok} turns={res.turns} {res.seconds}s cost=${res.cost_usd} "
        f"findings={result['findings']}; saved in {out_dir}/{name}.*")
    return result


def run_survey(cfg: Config, book_id: str, ref: str, *, tag: str = "", model: str | None = None,
               max_usd: float | None = None, log=print) -> dict:
    """Review a survey as it stands at REF of the catalog (a survey PR's branch or head)."""
    from theon.jobs import survey as survey_job
    from theon.sources import fetch
    rec = load_yaml(read_file(cfg.catalog, f"books/{book_id}.yml", ref))
    sources = load_yaml(read_file(cfg.catalog, "sources.yml")) or {}
    survey_text = read_file(cfg.catalog, f"surveys/{book_id}.yml", ref)
    job = Job(job_id=f"{book_id}/survey/review", kind="review", issue=0, book_id=book_id,
              title=str(rec.get("title")), language=str(rec.get("language", "en")),
              rights_basis=(rec.get("rights") or {}).get("basis"), scan=choose_scan(rec, sources), record=rec)
    assert job.scan
    pdf = fetch.get(cfg, job.scan)
    skill.ensure(cfg, update_pretext=False)
    scan_project = cfg.work / "books" / book_id / "scan"
    survey_job.prepare(cfg, job, pdf, model or f"{cfg.agent}-default", project=scan_project)
    safe_ref = "".join(c if c.isalnum() else "-" for c in ref)[:24]
    name = f"review-survey--{book_id}--{safe_ref}" + (f"--{tag}" if tag else "") + f"--{cfg.agent}"
    work = cfg.work / name / "project"
    work.mkdir(parents=True, exist_ok=True)
    _link_scan(scan_project, work)
    (work / "transcription" / "survey-under-review.yml").write_text(survey_text)
    rdir = work / "transcription" / "review"
    scan_cmd = tools.install_scan(work, skill.python(cfg), cfg.skill, pdf="transcription/original.pdf",
                                  text="transcription/original.txt", zoom_dir="transcription/review/zoom")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    logfile = cfg.logs / f"{stamp}-{name}.jsonl"
    log(f"survey review of {book_id} at {ref}, agent {cfg.agent}; log {logfile}")
    prompt = resources.files("theon").joinpath("prompts/review-survey.md").read_text()
    res = agent.run(prompt, work, logfile, readable=[cfg.skill], writable=["transcription/review/**"],
                    commands=[scan_cmd], model=model, max_usd=max_usd, backend=cfg.agent)
    findings_file = rdir / "findings.yml"
    findings = load_written(findings_file) if findings_file.exists() else None
    out_dir = cfg.state / "reviews"
    out_dir.mkdir(parents=True, exist_ok=True)
    result = {"book_id": book_id, "survey_ref": ref, "agent": cfg.agent, "model": res.model, "ok": res.ok,
              "turns": res.turns, "seconds": res.seconds, "cost_usd": res.cost_usd, "log": str(logfile),
              "findings_file": str(findings_file) if findings_file.exists() else None,
              "findings": len((findings or {}).get("findings") or []) if isinstance(findings, dict) else None}
    (out_dir / f"{name}.json").write_text(json.dumps(result, indent=2))
    if findings_file.exists():
        (out_dir / f"{name}.findings.yml").write_text(findings_file.read_text())
    log(f"survey review: ok={res.ok} turns={res.turns} {res.seconds}s cost=${res.cost_usd} "
        f"findings={result['findings']}; saved in {out_dir}/{name}.*")
    return result
