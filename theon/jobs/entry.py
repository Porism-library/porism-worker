"""The entry job: transcribe one entry (chapter, article, appendix, preface) of a surveyed
volume into its file in the volume's own repository, and open a pull request there.

The book repository already holds the skeleton the catalog seeded: `source/main.ptx` with
one `xi:include` per entry and `source/entries/<entry id>.ptx` holding a placeholder.  The
job replaces one placeholder, may add macros to `main.ptx`, may add cropped figures as
`assets/<entry id>-*`, and keeps its manifest and notes in `transcription/entries/<id>/`.
The scan and its renderings never leave the volunteer's machine.
"""
from __future__ import annotations

import csv
import dataclasses
import datetime as dt
import io
import json
import os
import re
import shutil
import subprocess
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from theon import __version__, agent, skill, tesseract, tools
from theon.catalog import Job, load_yaml, read_file
from theon.checks import PROSE_WORD
from theon.config import Config
from theon.sources import fetch
from theon.sources.links import ScanLinks

XML_ID = "{http://www.w3.org/XML/1998/namespace}id"
PLACEHOLDER = "Not yet transcribed"
# Files the agent's working papers may leave beside the scan; only these are linked in.
SCAN_FILES = ("original.pdf", "original.txt", "library.txt", "original-ocr.tsv", "original-ocr-report.md")
MIN_COVERAGE = 0.85        # share of the scan's prose words found in the transcription (tentative)


@dataclass
class Outcome:
    ok: bool
    message: str
    pr: str | None = None
    report: "EntryReport | None" = None
    files: dict = field(default_factory=dict)


@dataclass
class EntryReport:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    facts: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def book_repo(cfg: Config, job: Job) -> str:
    site = load_yaml(read_file(cfg.catalog, "site.yml")) or {}
    org = site.get("book_org")
    if not org:
        raise RuntimeError("the catalog's site.yml names no book_org")
    return f"{org}/{job.book_id}"


def pdf_range(text: str) -> tuple[int, int]:
    a, _, b = str(text).partition("-")
    return int(a), int(b or a)


def entry_element(survey_entry: dict, placeholder_text: str) -> str:
    root = ET.fromstring(placeholder_text.encode())
    return root.tag


# ---------------------------------------------------------------- checks

def macro_lines(main_text: str) -> list[str]:
    m = re.search(r"<macros>(.*?)</macros>", main_text, re.S)
    return [l.strip() for l in (m.group(1) if m else "").splitlines() if l.strip()]


def without_macros(main_text: str) -> str:
    return re.sub(r"<macros>.*?</macros>", "<macros/>", main_text, flags=re.S)


def add_macros(main_text: str, new: list[str]) -> str:
    """main.ptx with `new` macro lines added (those not already there), at the end of macros."""
    have = set(macro_lines(main_text))
    add = [l for l in new if l not in have]
    if not add:
        return main_text
    m = re.search(r"(<macros>)(.*?)(\n?)([ \t]*)(</macros>)", main_text, re.S)
    if not m:
        raise ValueError("source/main.ptx has no <macros> element")
    indent = m.group(4) + "    "
    lines = "".join(f"\n{indent}{l}" for l in add)
    return main_text[:m.start(2)] + m.group(2).rstrip() + lines + "\n" + m.group(4) + main_text[m.start(5):]


def words(text: str) -> list[str]:
    return [w.lower().strip(".,;:") for w in re.findall(r"[^\W\d_]{4,}[.,;:]?", text)]


def entry_text(xml_text: str) -> str:
    """The words of the transcription: element text, without comments or tags."""
    root = ET.fromstring(xml_text.encode())
    return " ".join(root.itertext())


def coverage(tsv_text: str, pages: range, transcribed: str) -> dict:
    """How many of the scan's prose words on these pages appear in the transcription, page by
    page.  A shared first or last page also holds a neighbour's words, so the total counts
    the inner pages when there are any."""
    have: dict[str, int] = {}
    for w in words(transcribed):
        have[w] = have.get(w, 0) + 1
    per_page: dict[int, list[str]] = {}
    for row in csv.DictReader(io.StringIO(tsv_text), delimiter="\t"):
        try:
            p = int(row["page"])
            conf = float(row["conf"])
        except (KeyError, ValueError, TypeError):
            continue
        word = row.get("text") or ""
        if p in pages and conf >= 80 and PROSE_WORD.fullmatch(word):
            per_page.setdefault(p, []).append(word.lower().strip(".,;:"))
    result = {}
    for p in pages:
        ws = per_page.get(p, [])
        if len(ws) < 20:
            continue
        found = sum(1 for w in ws if have.get(w))
        result[p] = round(found / len(ws), 3)
    inner = [p for p in pages if p not in (pages.start, pages.stop - 1)] if len(pages) > 2 else list(pages)
    counted = [result[p] for p in inner if p in result] or list(result.values())
    total = round(sum(counted) / len(counted), 3) if counted else None
    return {"by_page": result, "overall": total}


def check_entry(entry_id: str, element: str, entry_xml: str, base_main: str, new_main: str,
                tsv_text: str | None, pages: range) -> EntryReport:
    rep = EntryReport()
    try:
        root = ET.fromstring(entry_xml.encode())
    except ET.ParseError as e:
        rep.errors.append(f"source/entries/{entry_id}.ptx is not well-formed XML: {e}")
        return rep
    if root.tag != element:
        rep.errors.append(f"the root element is <{root.tag}>; it must stay <{element}>")
    if root.get(XML_ID) != entry_id:
        rep.errors.append(f'the root element\'s xml:id is "{root.get(XML_ID)}"; it must stay "{entry_id}"')
    if PLACEHOLDER in entry_xml:
        rep.errors.append("the placeholder paragraph is still there")
    bad = sorted({e.get(XML_ID) for e in root.iter() if e is not root and e.get(XML_ID)
                  and not e.get(XML_ID).startswith(entry_id + "-")})
    if bad:
        rep.errors.append(f"these xml:id values do not begin with \"{entry_id}-\": {', '.join(bad[:10])}")
    if without_macros(new_main) != without_macros(base_main):
        rep.errors.append("source/main.ptx was changed outside docinfo/macros")
    removed = [l for l in macro_lines(base_main) if l not in macro_lines(new_main)]
    if removed:
        rep.errors.append(f"macros already in source/main.ptx were changed or removed: {removed[:3]}")
    rep.facts["macros_added"] = list(dict.fromkeys(l for l in macro_lines(new_main) if l not in macro_lines(base_main)))
    rep.facts["page_comments"] = len(re.findall(r"<!--\s*page\s", entry_xml))
    rep.facts["unreadable"] = len(re.findall(r"UNREADABLE", entry_xml))
    rep.facts["xref_todo"] = len(re.findall(r"<!--\s*XREF:", entry_xml))
    if rep.facts["page_comments"] < max(1, len(pages) - 1):
        rep.warnings.append(f"only {rep.facts['page_comments']} page comments for {len(pages)} PDF pages")
    if tsv_text:
        cov = coverage(tsv_text, pages, entry_text(entry_xml))
        rep.facts["coverage"] = cov
        if cov["overall"] is not None and cov["overall"] < MIN_COVERAGE:
            rep.errors.append(f"only {cov['overall']:.0%} of the scan's prose words on these pages are in the "
                              f"transcription (want {MIN_COVERAGE:.0%}); low pages: "
                              + ", ".join(f"PDF {p} {c:.0%}" for p, c in cov["by_page"].items() if c < MIN_COVERAGE))
        low = [p for p, c in cov["by_page"].items() if c < 0.8 and p not in (pages.start, pages.stop - 1)]
        if low:
            rep.warnings.append("pages where under 80% of the scan's prose words were found: "
                                + ", ".join(f"PDF {p}" for p in low))
    return rep


def run_validation(cfg: Config, project: Path) -> tuple[bool, str]:
    res = subprocess.run(["bash", str(cfg.skill / "scripts" / "validate.sh"), str(project)],
                         capture_output=True, text=True)
    out = (res.stdout + res.stderr).strip()
    return res.returncode == 0, out


# ---------------------------------------------------------------- the job

def _link_scan(scan_project: Path, work: Path) -> None:
    """Hard-link the scan's transcription files into the working copy (they are gitignored
    there); hard links, so the agent's sandbox sees ordinary files inside its folder."""
    src, dst = scan_project / "transcription", work / "transcription"
    dst.mkdir(parents=True, exist_ok=True)
    def link(a: Path, b: Path):
        if b.exists():
            return
        try:
            os.link(a, b)
        except OSError:
            shutil.copy2(a, b)
    for name in SCAN_FILES:
        if (src / name).exists():
            link(src / name, dst / name)
    (dst / "pages").mkdir(exist_ok=True)
    for p in sorted((src / "pages").glob("*.png")):
        link(p, dst / "pages" / p.name)


def _git(d: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(d), *args], capture_output=True, text=True, check=True).stdout


def prompt_text(entry_id: str) -> str:
    return resources.files("theon").joinpath("prompts/entry.md").read_text().replace("ENTRY", entry_id)


def run(cfg: Config, job: Job, *, model: str | None = None, dry_run: bool = False,
        max_usd: float | None = None, log=print, pacer=None) -> Outcome:
    from theon import submit
    from theon.jobs import survey as survey_job
    if job.kind != "entry" or not job.entry_id:
        return Outcome(False, f"{job.job_id} is not an entry job")
    if job.scan is None or not job.rights_basis:
        return Outcome(False, f"{job.book_id} has no scan or no rights basis in the catalog")
    lang = tesseract.lang_for(job.language)
    if not tesseract.has(lang):
        return Outcome(False, tesseract.missing_message(lang))
    eid = job.entry_id
    repo = book_repo(cfg, job)

    # The book repository: its skeleton, its survey.
    clone, base = submit.checkout(cfg, repo)
    rev = f"origin/{base}"
    def at_base(rel: str) -> str | None:
        r = subprocess.run(["git", "-C", str(clone), "show", f"{rev}:{rel}"], capture_output=True, text=True)
        return r.stdout if r.returncode == 0 else None
    base_main = at_base("source/main.ptx")
    base_entry = at_base(f"source/entries/{eid}.ptx")
    survey_text = at_base("survey.yml") or read_file(cfg.catalog, f"surveys/{job.book_id}.yml")
    if base_main is None or base_entry is None:
        return Outcome(False, f"{repo} has no PreTeXt skeleton for {eid} yet (source/main.ptx, "
                              f"source/entries/{eid}.ptx); the catalog seeds it")
    survey = load_yaml(survey_text) or {}
    entries = list(survey.get("contents") or [])
    idx = next((i for i, e in enumerate(entries) if str(e.get("id")) == eid), None)
    if idx is None:
        return Outcome(False, f"the survey of {job.book_id} has no entry {eid}")
    se = entries[idx]
    first, last = pdf_range(se["pdf_pages"])
    element = entry_element(se, base_entry)
    log(f"entry {eid}: {se.get('title')} (printed {se.get('pages')}, PDF {first}-{last}), in {repo}")

    # The scan, laid out once per volume and shared by its entries.
    log(f"scan: {job.scan.provider} {job.scan.provider_id}")
    pdf = fetch.get(cfg, job.scan)
    skill.ensure(cfg, update_pretext=False)
    scan_project = cfg.work / "books" / job.book_id / "scan"
    survey_job.prepare(cfg, job, pdf, model or "claude-code-default", project=scan_project)

    # The working copy: the book at the base revision, plus the scan's files beside it.
    work = cfg.work / job.slug / "book"
    if not (work / "source" / "main.ptx").exists():
        work.mkdir(parents=True, exist_ok=True)
        archive = subprocess.run(["git", "-C", str(clone), "archive", rev], capture_output=True, check=True)
        subprocess.run(["tar", "-x", "-C", str(work)], input=archive.stdout, check=True)
    _link_scan(scan_project, work)
    jobdir = work / "transcription" / "entries" / eid
    py = skill.python(cfg)
    validate = f"bash {cfg.skill}/scripts/validate.sh"
    scan = tools.install_scan(work, py, cfg.skill, pdf="transcription/original.pdf",
                              text="transcription/original.txt",
                              zoom_dir=f"transcription/entries/{eid}/zoom",
                              assets=f"assets/{eid}", validate=f"{validate} .")
    neighbour = lambda e: e and {"id": str(e["id"]), "title": str(e.get("title")), "pdf_pages": str(e.get("pdf_pages"))}
    (jobdir / "job.yml").write_text(json.dumps({
        "job_id": job.job_id, "book_id": job.book_id, "book_title": job.title, "language": job.language,
        "entry": {"id": eid, "kind": str(se.get("kind")), "number": str(se.get("number") or ""),
                  "title": str(se.get("title")), "printed_pages": str(se.get("pages") or ""),
                  "pdf_pages": f"{first}-{last}", "file": f"source/entries/{eid}.ptx", "root_element": element},
        "entry_before": neighbour(entries[idx - 1] if idx > 0 else None),
        "entry_after": neighbour(entries[idx + 1] if idx + 1 < len(entries) else None),
        "skill": str(cfg.skill),
        "commands": {
            "pagetext": "./scan pagetext FIRST [LAST]   (OCR text of PDF pages, each headed)",
            "zoom": f"./scan zoom N LEFT TOP WIDTH HEIGHT NAME [--dpi D]   "
                    f"(writes transcription/entries/{eid}/zoom/NAME.png, at most 1300 px)",
            "lines": "./scan lines N",
            "fonts": "./scan fonts N",
            "crop": f"./scan crop N X Y WIDTH HEIGHT K   (writes assets/{eid}-figure-K.pdf and .svg)",
            "validate": "./scan validate",
        },
    }, indent=2, ensure_ascii=False) + "\n")

    entry_path = work / "source" / "entries" / f"{eid}.ptx"
    tsv = work / "transcription" / "original-ocr.tsv"
    tsv_text = tsv.read_text(errors="replace") if tsv.exists() else None
    pages = range(first, last + 1)

    def check() -> EntryReport:
        rep = check_entry(eid, element, entry_path.read_text(), base_main,
                          (work / "source" / "main.ptx").read_text(), tsv_text, pages)
        if rep.ok:
            ok, out = run_validation(cfg, work)
            rep.facts["validation"] = "clean" if ok else "failed"
            if not ok:
                rep.errors.append("validation of the whole book is not clean:\n" + out[-3000:])
        return rep

    runs_file = cfg.work / job.slug / "agent-runs.json"
    results: list[dict] = json.loads(runs_file.read_text()) if runs_file.exists() else []
    report: EntryReport | None = None
    attempts: tuple[int, ...] = (1, 2)
    if results and PLACEHOLDER not in entry_path.read_text():
        report = check()
        if report.ok:
            log("using the transcription from an earlier run, which passes the checks")
            attempts = ()
    instructions = prompt_text(eid)
    for attempt in attempts:
        if attempt == 2:
            assert report is not None
            instructions = (prompt_text(eid) + "\n\n## Your first transcription failed these checks\n\n"
                            + "\n".join(f"- {e}" for e in report.errors)
                            + f"\n\nYour work so far is in source/entries/{eid}.ptx. Correct it; keep what is right.")
        logfile = cfg.logs / f"{_now().replace(':', '')}-{job.slug}-entry-{attempt}.jsonl"
        log(f"agent: attempt {attempt}, log {logfile}")
        res = agent.run(instructions, work, logfile, readable=[cfg.skill],
                        writable=[f"source/entries/{eid}.ptx", "source/main.ptx", f"assets/{eid}-*",
                                  f"transcription/entries/{eid}/**"],
                        commands=[scan, validate],
                        model=model, max_usd=max_usd)
        if pacer is not None:
            from theon.pacer import readings_from_event
            pacer.record([r for e in res.rate_limit_events or [] for r in readings_from_event(e, e["observed_at"])])
        results.append({**dataclasses.asdict(res), "log": str(res.log), "finished": _now()})
        runs_file.write_text(json.dumps(results, indent=2))
        log(f"agent: ok={res.ok} turns={res.turns} {res.seconds}s cost=${res.cost_usd}")
        report = check()
        if report.ok or not res.ok:
            break
    assert report is not None
    if not report.ok:
        return Outcome(False, f"{eid} failed its checks:\n" + "\n".join(f"- {e}" for e in report.errors),
                       report=report)

    # What goes into the pull request: the entry, added macros, figures, working papers.
    files: dict[str, str | bytes] = {f"source/entries/{eid}.ptx": entry_path.read_text()}
    for p in sorted((work / "assets").glob(f"{eid}-figure-*")):
        if p.suffix.lower() in (".pdf", ".svg", ".png", ".jpg"):     # crops of the public-domain scan
            files[f"assets/{p.name}"] = p.read_bytes()
    for name in ("manifest.md", "notes.md"):
        if (jobdir / name).exists():
            files[f"transcription/entries/{eid}/{name}"] = (jobdir / name).read_text()
    spent = [r.get("cost_usd") for r in results if r.get("cost_usd") is not None]
    last_run = results[-1] if results else {}
    made = {"worker": f"porism-worker {__version__}", "skill": f"pdf-to-pretext {skill.commit(cfg)}",
            "agent": f"Claude Code {last_run.get('claude_version') or ''}".strip(), "model": last_run.get("model"),
            "agent_runs": len(results), "cost_usd": round(sum(spent), 2) if spent else None,
            "minutes": round(sum(r.get("seconds") or 0 for r in results) / 60, 1)}
    links = ScanLinks.for_scan(job.scan.provider, job.scan.provider_id, survey.get("pdf_pages"))
    body = summary_md(job, se, report, made, links, pages,
                      (jobdir / "notes.md").read_text() if (jobdir / "notes.md").exists() else "")
    result = cfg.work / job.slug / "result"
    result.mkdir(parents=True, exist_ok=True)
    (result / "PR.md").write_text(body)
    if dry_run:
        return Outcome(True, f"dry run: {eid} passes its checks; working copy {work}, PR text {result / 'PR.md'}",
                       report=report, files=files)

    def finish(d: Path) -> dict[str, str | bytes]:
        # main.ptx as it is now on the base branch, with this entry's macros added, so that
        # entries merged meanwhile keep theirs.
        latest = (d / "source" / "main.ptx").read_text()
        out = dict(files)
        if report.facts.get("macros_added"):
            out["source/main.ptx"] = add_macros(latest, report.facts["macros_added"])
        return out
    pr = submit.open_pr(cfg, repo, f"entry/{eid}", finish, title=". ".join(x for x in (str(se.get("number") or ""), str(se.get("title"))) if x),
                        body=body, message=f"Transcribe {eid}: {se.get('title')}")
    return Outcome(True, f"opened {pr}", pr=pr, report=report, files=files)


def summary_md(job: Job, se: dict, report: EntryReport, made: dict, links: ScanLinks, pages: range,
               notes: str) -> str:
    cov = report.facts.get("coverage") or {}
    page_links = ", ".join(links.md(p, str(p)) for p in pages)
    def bullets(items):
        return "\n".join(f"- {i}" for i in items) if items else "- none"
    title = ". ".join(x for x in (str(se.get("number") or ""), str(se.get("title"))) if x)
    overall = f"{cov['overall']:.0%}" if cov.get("overall") is not None else "n/a"
    return f"""Transcription of **{title}** (`{se['id']}`) of *{job.title}*, printed pages {se.get('pages')}, for catalog job {job.job_id}.

{links.header()}

**PDF pages:** {page_links}. Each printed page starts at a `<!-- page N (PDF M) -->` comment in `source/entries/{se['id']}.ptx`, so you can compare the two side by side.

**Checks.** Validation of the whole book: {report.facts.get('validation', 'n/a')}. Scan prose words found in the transcription: {overall}. Page comments: {report.facts.get('page_comments')}. Unreadable spots: {report.facts.get('unreadable')}. References to other entries left as comments: {report.facts.get('xref_todo')}. Macros added: {len(report.facts.get('macros_added') or [])}.

Warnings, to look at first:
{bullets(report.warnings)}

<details><summary>The agent's notes</summary>

{notes.strip() or '(none)'}

</details>

Merging this replaces the placeholder. Made by {made['worker']} with {made['skill']}, {made['agent']} ({made['model']}), {made['agent_runs']} agent run(s), {made['minutes']} min.
"""
