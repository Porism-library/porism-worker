"""The survey job: once per volume.

Fetch the scan, OCR it with the skill, gate on scan quality, have the agent find the
volume's entries and page map, check what it wrote, and propose the result to the catalog
as a pull request that marks the survey done and lists each entry (which is what makes
the catalog queue one job per entry once it is merged).  The full survey (page map,
notation sheet, figures, doubts) goes beside it in surveys/<book>.yml, where the entry
jobs read it.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import json
import shutil
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from theon import __version__, agent, disk, models, skill, tesseract, tools
from theon.catalog import Job
from theon.checks import Report, check_survey, ocr_quality
from theon.config import Config
from theon.sources.links import ScanLinks
from theon.record import dumps, merge_contents, record_scan, yaml
from theon.sources import fetch

# Tentative, to be tuned on more books: the median OCR confidence of prose words (see
# checks.ocr_quality) below which a scan is turned back for a better copy.  Hardy reads at
# 94, the Peirce integral table (mostly formulas, a good scan) at 89.
MIN_PROSE_CONFIDENCE = 80


@dataclass
class Outcome:
    ok: bool
    message: str
    pr: str | None = None
    report: Report | None = None
    files: dict[str, str] = field(default_factory=dict)


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def prompt_text() -> str:
    return resources.files("theon").joinpath("prompts/survey.md").read_text()


def prepare(cfg: Config, job: Job, pdf: Path, model_label: str, project: Path | None = None) -> Path:
    project = project or cfg.work / job.slug / "project"
    # Two workers on this machine may lay out the same book's scan at once (two entries of
    # one book): the second waits for the first, then finds the layout made.
    import fcntl
    project.parent.mkdir(parents=True, exist_ok=True)
    with open(project.parent / f".{project.name}.lock", "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        project = _prepare(cfg, job, pdf, model_label, project)
        disk.used(project)
        return project


def _prepare(cfg: Config, job: Job, pdf: Path, model_label: str, project: Path) -> Path:
    # original.txt is the last file new-transcription.sh writes before the notes (after the
    # OCR and the page images), so a project without it was interrupted and is made again.
    if not (project / "transcription" / "original.txt").exists():
        if project.exists():
            shutil.rmtree(project)              # a half-made project from an interrupted run
        lang = tesseract.lang_for(job.language)
        skill.new_transcription(cfg, pdf, project, model_label, lang)
    if tesseract.lang_for(job.language) == "deu":
        _in_fraktur(cfg, pdf, model_label, project)
    return project


def _confidence(project: Path) -> float | None:
    tsv = project / "transcription" / "original-ocr.tsv"
    return ocr_quality(tsv.read_text(errors="replace")).get("median_prose_confidence") if tsv.exists() else None


def _in_fraktur(cfg: Config, pdf: Path, model_label: str, project: Path) -> None:
    """Read a German scan again with the data for Fraktur when the ordinary German data reads
    it badly, and keep the reading Tesseract is surer of.  Dedekind's Stetigkeit (1872) reads
    at 75 as German, below what a survey takes, and above 90 as Fraktur, from the same scan.

    The second reading gets plain s for the long s, as the transcription does.  A file in the
    project says that this was tried, so that later jobs do not try again on a scan that is simply bad."""
    tried = "fraktur-tried"
    before = _confidence(project)
    if before is None or before >= MIN_PROSE_CONFIDENCE or (project / "transcription" / tried).exists():
        return
    lang = next((l for l in tesseract.FRAKTUR if tesseract.has(l)), None)
    if lang is None:
        print("The scan reads badly as modern German type. If it is printed in Fraktur, "
              + tesseract.missing_message(tesseract.FRAKTUR[0]), flush=True)
        return
    print(f"The scan reads badly as modern German type (median confidence {before}); trying Fraktur ...", flush=True)
    german = project.with_name(project.name + "-as-german")
    shutil.rmtree(german, ignore_errors=True)
    project.rename(german)
    try:
        skill.new_transcription(cfg, pdf, project, model_label, lang)
        after = _confidence(project)
    except BaseException:
        shutil.rmtree(project, ignore_errors=True)
        german.rename(project)
        raise
    if after is not None and after > before:
        for name in ("original-ocr.tsv", "original.txt"):
            f = project / "transcription" / name
            f.write_text(f.read_text(errors="replace").replace("ſ", "s"))
        shutil.rmtree(german)
    else:
        shutil.rmtree(project)
        german.rename(project)
    (project / "transcription" / tried).write_text(f"median prose confidence: {before} as German, {after} as Fraktur\n")
    print(f"Median confidence as Fraktur: {after}", flush=True)


def page_texts(project: Path, name: str = "original.txt") -> list[str] | None:
    p = project / "transcription" / name
    return p.read_text(errors="replace").split("\f") if p.exists() else None


def pdf_page_count(project: Path) -> int:
    return len(list((project / "transcription" / "pages").glob("page-*.png")))


def run(cfg: Config, job: Job, *, model: str | None = None, dry_run: bool = False,
        max_usd: float | None = None, log=print, pacer=None) -> Outcome:
    if job.kind != "survey":
        return Outcome(False, f"{job.job_id} is a {job.kind} job, not a survey")
    if not job.rights_basis:
        return Outcome(False, f"{job.book_id} has no rights basis in the catalog; not taking it")
    if job.scan is None:
        return Outcome(False, f"{job.book_id} lists no scan")
    lang = tesseract.lang_for(job.language)
    if not tesseract.has(lang):
        return Outcome(False, tesseract.missing_message(lang))

    log(f"scan: {job.scan.provider} {job.scan.provider_id}")
    pdf = fetch.get(cfg, job.scan)
    scan = fetch.scan_info(cfg, job.scan)
    log(f"scan in cache: {pdf} ({scan['bytes'] // 1024} KB)")

    skill.ensure(cfg, update_pretext=False)
    project = prepare(cfg, job, pdf, model or f"{cfg.agent}-default")
    n = pdf_page_count(project)
    texts = page_texts(project)
    library = page_texts(project, "library.txt")
    log(f"project: {project} ({n} pages)")

    tsv = project / "transcription" / "original-ocr.tsv"
    quality = ocr_quality(tsv.read_text(errors="replace")) if tsv.exists() else {"note": "not a scan; no OCR"}
    med = quality.get("median_prose_confidence")
    log(f"OCR: median prose confidence {med} over {quality.get('prose_pages')} pages; "
        f"weak pages {quality.get('weak_pages')}{'; ' + quality['note'] if quality.get('note') else ''}")
    if med is not None and med < MIN_PROSE_CONFIDENCE:
        return Outcome(False, f"scan rejected: the median OCR confidence of its prose is {med}, below "
                              f"{MIN_PROSE_CONFIDENCE}; a better copy is needed (weakest pages: "
                              f"{quality.get('weak_pages')[:20]})")

    t = project / "transcription"
    (t / "catalog-record.yml").write_text(dumps(job.record))
    py = skill.python(cfg)
    scan_cmd = tools.install_scan(project, py, cfg.skill, pdf="transcription/original.pdf",
                              text="transcription/original.txt", zoom_dir="transcription/zoom")
    (t / "job.yml").write_text(dumps({"job_id": job.job_id, "book_id": job.book_id, "title": job.title,
                                      "language": job.language, "pdf_pages": n,
                                      "commands": {"pagetext": "./scan pagetext FIRST [LAST]",
                                                   "zoom": "./scan zoom N LEFT TOP WIDTH HEIGHT NAME",
                                                   "sheet": "./scan sheet FIRST LAST NAME"}}))
    out = t / "survey.yml"

    existing_ids = {str(e["id"]) for e in (job.record.get("contents") or [])}
    report: Report | None = None
    survey: dict | None = None
    instructions = prompt_text()
    runs_file = cfg.work / job.slug / "agent-runs.json"
    results: list[dict] = json.loads(runs_file.read_text()) if runs_file.exists() else []
    attempts: tuple[int, ...] = (1, 2)
    light = None if dry_run else models.too_light(results)
    if light:
        log(f"an earlier run here used {light}, which may not write a glyph census: surveying afresh")
    elif out.exists() and results:
        # A survey from an earlier run (a dry run, or one stopped before submitting): use it
        # if it still passes the checks, rather than spending the agent's time again.
        survey, bad = load_survey(out)
        report = bad or check_survey(survey, n, texts, existing_ids, library_texts=library)
        if bad:
            attempts = (2,)          # keep the file: the agent corrects it
        elif report.ok:
            log("using the survey from an earlier run, which passes the checks")
            attempts = ()
    if attempts == (1, 2) and results:
        # Earlier runs whose survey does not pass (or is a light model's): start again, counting only this run's.
        runs_file.rename(runs_file.with_name(f"agent-runs.earlier-{_now().replace(':', '')}.json"))
        if out.exists():
            out.rename(out.with_name(f"survey.earlier-{_now().replace(':', '')}.yml"))
        results, report, survey = [], None, None
    for attempt in attempts:
        if attempt == 2:
            assert report is not None
            instructions = (prompt_text() + "\n\n## Your first survey.yml failed these checks\n\n"
                            + "\n".join(f"- {e}" for e in report.errors)
                            + "\n\nOpen the page images again, correct transcription/survey.yml, and keep "
                              "everything else the same.")
        logfile = cfg.logs / f"{_now().replace(':', '')}-{job.slug}-survey-{attempt}.jsonl"
        log(f"agent: attempt {attempt}, log {logfile}")
        res = agent.run(instructions, project, logfile,
                        readable=[cfg.skill], writable=["transcription/survey.yml", "transcription/zoom/**"],
                        commands=[scan_cmd], model=model, max_usd=max_usd, backend=cfg.agent, floor=not dry_run)
        if pacer is not None:
            from theon.pacer import readings_from_event
            pacer.record([r for e in res.rate_limit_events or [] for r in readings_from_event(e, e["observed_at"])])
        results.append({**dataclasses.asdict(res), "log": str(res.log), "finished": _now()})
        runs_file.write_text(json.dumps(results, indent=2))
        log(f"agent: ok={res.ok} turns={res.turns} {res.seconds}s " + (f"cost=${res.cost_usd}" if res.cost_usd is not None else f"tokens={res.usage}"))
        if not out.exists():
            # The agent stopped without writing the survey: it gave up, or failed.  A retry
            # with the same blocker would only spend the volunteer's usage again.
            results[-1]["gave_up"] = res.ok
            runs_file.write_text(json.dumps(results, indent=2))
            report = Report(errors=["the agent wrote no transcription/survey.yml; it said: "
                                    + (res.text or "(nothing)")[-2000:]])
            break
        survey, bad = load_survey(out)
        report = bad or check_survey(survey, n, texts, existing_ids, library_texts=library)
        if report.ok:
            break
    assert report is not None
    if not report.ok or survey is None:
        return Outcome(False, "survey failed its checks:\n" + "\n".join(f"- {e}" for e in report.errors),
                       report=report)

    if survey.get("html_chunking") is None:
        survey["html_chunking"] = {"level": report.facts.get("html_chunking", 2),
                                   "reason": "worker default from the median chapter length"}
    # The catalog record, updated, and the survey with where it came from.
    record = yaml().load(dumps(job.record))
    notes = merge_contents(record, survey, job.issue)
    record_scan(record, job.scan.provider, job.scan.provider_id, scan["sha256"], n)
    last = results[-1]
    spent = [r.get("cost_usd") for r in results if r.get("cost_usd") is not None]
    provenance = {
        "book_id": job.book_id,
        "surveyed": _now(),
        "made_with": {"worker": f"porism-worker {__version__}", "skill": f"scan-to-pretext {skill.commit(cfg)}",
                      "agent": agent.label(last),
                      "model": models.used(results), "agent_runs": len(results),
                      "cost_usd": round(sum(spent), 2) if spent else None, "tokens": agent.tokens(results),
                      "minutes": round(sum(r.get("seconds") or 0 for r in results) / 60, 1)},
        "scan": {"provider": job.scan.provider, "provider_id": job.scan.provider_id, "file": scan["file"],
                 "sha256": scan["sha256"], "bytes": scan["bytes"], "url": scan.get("url")},
        "ocr": quality,
        "checks": {"facts": report.facts, "warnings": report.warnings},
    }
    full = {**provenance, **{k: v for k, v in survey.items() if k not in ("book_id",)}}
    files: dict[str, str | bytes] = {f"books/{job.book_id}.yml": dumps(record),
                                     f"surveys/{job.book_id}.yml": dumps(full)}
    # The glyph sheet: each census rule beside the places in the scan it was read from, for
    # the person who lists the book.
    sheet = t / "glyphs.png"
    sheet.unlink(missing_ok=True)
    drawn = 0 if fetch.images_stay_here(cfg, job.scan) else tools.glyph_sheet(py, t / "original.pdf", f"{job.title}: glyph sheet",
                              json.loads(json.dumps(survey.get("conventions") or [], default=list)), sheet)
    if drawn:
        files[glyph_sheet_path(job.book_id)] = sheet.read_bytes()
        log(f"glyph sheet: {drawn} place(s) from the scan")
    (cfg.work / job.slug / "result").mkdir(exist_ok=True)
    for rel, content in files.items():
        p = cfg.work / job.slug / "result" / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(content) if isinstance(content, bytes) else p.write_text(content)

    links = ScanLinks.for_scan(job.scan.provider, job.scan.provider_id, survey.get("pdf_pages") or n,
                               job.scan.inserted)
    summary = summary_md(job, survey, report, notes, provenance, links, glyph_sheet=bool(drawn))
    if dry_run:
        (cfg.work / job.slug / "result" / "PR.md").write_text(summary)
        return Outcome(True, f"dry run: result in {cfg.work / job.slug / 'result'}", report=report, files=files)

    from theon import submit
    pr = submit.open_pr(cfg, catalog_repo(cfg), f"survey/{job.book_id}", files,
                        title=f"Survey: {job.title}", body=summary,
                        message=f"Survey {job.book_id}")
    return Outcome(True, f"opened {pr}", pr=pr, report=report, files=files)


def chunking_line(hc) -> str:
    if not isinstance(hc, dict):
        return "not given"
    kind = {1: "one page per chapter", 2: "one page per section"}.get(hc.get("level"), f"level {hc.get('level')}")
    line = f"{kind} (PreTeXt chunking level {hc.get('level')}): {hc.get('reason', '')}. Change it here if pages would be too long or too short."
    if hc.get("level") == 1:
        sl = hc.get("section_list") or "titled"
        line += " " + {"titled": "Each chapter with titled sections opens with a linked list of them.",
                       "all": "Each chapter opens with a linked list of its sections.",
                       "no": "No list of sections under chapter headings."}.get(sl, f"section_list: {sl}")
    return line


_YAML_ESCAPES = set('0abtnvfreN_LP "/\\\t')


def quote_latex(text: str) -> tuple[str, int]:
    """Double the backslashes of LaTeX commands written inside double-quoted YAML strings.

    Agents write `"... \\leqq ..."` despite being told not to.  YAML then either refuses the
    file (`\\l` is no escape) or, worse, reads `\\theta` as a tab and `heta`.  A backslash
    in a double-quoted string is kept as a backslash when it is followed by two or more
    letters (a command name), or by a character that is no YAML escape (`\\,`, `\\{`).
    Returns the text and the number of backslashes doubled."""
    out: list[str] = []
    fixed = 0
    i, n = 0, len(text)
    state = "plain"
    while i < n:
        c = text[i]
        if state == "plain":
            if c == "#" and (i == 0 or text[i - 1] in " \t\n"):
                j = text.find("\n", i)
                j = n if j < 0 else j
                out.append(text[i:j])
                i = j
                continue
            if c == "'" and (i == 0 or text[i - 1] in " \t\n[{,:-"):
                state = "single"
            elif c == '"' and (i == 0 or text[i - 1] in " \t\n[{,:-"):
                state = "double"
            out.append(c)
        elif state == "single":
            if c == "'":
                if i + 1 < n and text[i + 1] == "'":
                    out.append("''")
                    i += 2
                    continue
                state = "plain"
            out.append(c)
        else:  # double
            if c == '"':
                state = "plain"
                out.append(c)
            elif c == "\\" and i + 1 < n:
                nxt = text[i + 1]
                command = nxt.isalpha() and i + 2 < n and text[i + 2].isalpha()
                hexcode = nxt in "xuU" and i + 2 < n and text[i + 2] in "0123456789abcdefABCDEF"
                if (command and not hexcode) or (nxt not in _YAML_ESCAPES and not hexcode
                                                 and nxt != "\n"):
                    out.append("\\\\")
                    fixed += 1
                    i += 1
                    continue
                out.append(text[i:i + 2])
                i += 2
                continue
            else:
                out.append(c)
        i += 1
    return "".join(out), fixed


def load_survey(out: Path) -> tuple[dict | None, Report | None]:
    """survey.yml, or a failed check naming the YAML error, for the agent to correct.
    LaTeX in double-quoted strings is repaired in place first (quote_latex)."""
    text = out.read_text()
    repaired, fixed = quote_latex(text)
    if fixed:
        try:
            yaml().load(repaired)
        except Exception:  # noqa: BLE001  leave the file for the agent to correct
            pass
        else:
            print(f"survey.yml: doubled {fixed} backslash(es) of LaTeX in double-quoted strings")
            out.write_text(repaired)
            text = repaired
    try:
        data = yaml().load(text)
    except Exception as e:  # noqa: BLE001  (ruamel's YAMLError and its scanner errors)
        return None, Report(errors=[f"survey.yml is not valid YAML: {str(e).strip()[:600]}. Write any "
                                    "string holding a backslash in single quotes, never double quotes"])
    if not isinstance(data, dict):
        return None, Report(errors=["survey.yml must be a YAML mapping"])
    return data, None


def catalog_repo(cfg: Config) -> str:
    return cfg.catalog


def glyph_sheet_path(book_id: str) -> str:
    return f"surveys/{book_id}-glyphs.png"


def summary_md(job: Job, survey: dict, report: Report, notes: list[str], prov: dict,
               links: ScanLinks | None = None, glyph_sheet: bool = False) -> str:
    links = links or ScanLinks(prov["scan"]["provider"], prov["scan"]["provider_id"], None)
    rows = "\n".join(f"| `{e['id']}` | {e.get('number', '')} | {e['title']} | {e.get('pages', '')} | "
                     f"{links.md_range(e['pdf_pages'])} |" for e in survey["contents"])
    scan_line = links.header(survey.get("title_page"), survey.get("contents_pages"), prov["scan"].get("url"))
    def bullets(items):
        return "\n".join(f"- {i}" for i in items) if items else "- none"
    unsure = [f"PDF page {u.get('pdf_page')}: {u.get('what')}" for u in survey.get("uncertain") or []]
    def conv_line(c):
        refs = ", ".join(links.md(p, str(p)) for p in c.get("reference_pdf_pages") or [] if isinstance(p, int))
        flag = " **not settled: please decide**" if c.get("settled") is False else ""
        return f"**{c.get('glyphs')}**: {c.get('rule')}" + (f" (PDF {refs})" if refs else "") + flag
    census = [conv_line(c) for c in survey.get("conventions") or [] if isinstance(c, dict)]
    problems = [f"PDF page {u.get('pdf_page')}: {u.get('problem')}" for u in survey.get("scan_problems") or []]
    m = prov["made_with"]
    sheet_line = (f"\nGlyph sheet: `{glyph_sheet_path(job.book_id)}` (under Files changed) shows each rule beside "
                  "the places in the scan it was read from. It is the picture to look at before the book "
                  "is listed.\n") if glyph_sheet else ""
    return f"""Survey of *{job.title}* for job #{job.issue} (`{job.job_id}`).

{scan_line}

{survey.get('summary', '').strip()}

Check each entry against the scan: the PDF pages link to its first page in the archive's viewer.

| id | number | title | printed pages | PDF pages |
| --- | --- | --- | --- | --- |
{rows}

Merging this marks the survey done, so the catalog queues one job for each `wanted` entry.
The page map, notation sheet and figure list are in `surveys/{job.book_id}.yml`.

**Checks.** Page numbers found on the pages where the map puts them: {report.facts.get('page_numbers_found', 'n/a')}. Median OCR confidence of the prose: {prov['ocr'].get('median_prose_confidence')}.

Warnings, to look at first:
{bullets(report.warnings)}

Web pages: {chunking_line(survey.get('html_chunking'))}

Glyph census (becomes the book's `transcription/conventions.md`; check each rule on the pages given):
{bullets(census)}
{sheet_line}
Where the agent was unsure:
{bullets(unsure)}

Scan problems:
{bullets(problems)}

Differences from what the record already said (the record's values were kept):
{bullets(notes)}

Made by {m['worker']} with {m['skill']}, {m['agent']} ({m['model']}), {m['agent_runs']} agent run(s), {m['minutes']} min. Scan: {prov['scan']['provider']} `{prov['scan']['provider_id']}`, sha256 `{prov['scan']['sha256'][:16]}…`.
"""
