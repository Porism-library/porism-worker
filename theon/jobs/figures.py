"""The figures job: redraw a book's scanned figures in PreFigure, review each redraw against
the scan, and put the ones that pass into the book in place of the crops.

A transcribed entry holds each figure as a crop of the scan: `assets/<entry>-figure-K.pdf`
(and `.svg`), used by `<image source="<entry>-figure-K">` inside a `<figure>`.  For each
crop not yet redrawn, the job

  1. has an agent draw it as a PreFigure diagram in the crop's own coordinates (one unit is
     a crop pixel at 300 dpi), with the prefigure-redraw skill (github.com/porism-library/prefigure-redraw,
     pinned in theon/config.py) and its `./fig` command (scripts/fig.py there), which builds the diagram and lays it
     over the crop;
  2. has a fresh agent, which has not seen the drawer's notes, review the redraw against
     the crop and list its differences (`review.yml`); a redraw passes with no `must-fix`
     finding.  A failed review goes back to the drawer, then to a fresh review, up to two rounds;
  3. puts each redraw that passed into its entry: the `<image>` keeps its width and its
     description, loses its `source`, and gains the `<prefigure>` diagram.  The crop stays
     in assets/ beside it, so a reader or a later job can still compare.

The book's `figures.yml` records every figure and where it stands (redrawn, or still the
crop, with how many jobs have tried); the catalog reads it to decide whether the book still
needs a figures job.  A big set comes in batches: the job's issue says how many figures to take
(`Job.limit`), and once they are merged the catalog opens a new job for the next ones.  Figures never hold back an entry or a listing, and the scan itself is
not needed: the crops are in the book.

Only this job loads the prefigure-redraw skill, so entry and review jobs pay nothing for it.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import html
import json
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from theon import __version__, agent, billing, models, skill, tools
from theon.catalog import Job, load_yaml
from theon.record import load_written
from theon.config import Config
from theon.jobs.entry import Outcome, _git, book_repo, run_validation
from theon.sources import fetch

BRANCH = "figures/redraw"
# Rounds of review findings sent back to the drawer before a job gives up on a figure.  One
# was too few for dense figures: Emch 1912 Fig. 3 (Annals 14) went from 4 must-fix findings
# to 2 in its one round, and a round (about $1 to draw, $1.50 to review) costs far less than
# a new job's first drawing (about $3.80).
CORRECTIONS = 2
STATE_FILE = "figures.yml"
MAX_JOBS_PER_FIGURE = 2      # after this many figures jobs without a redraw that passed, the crop stays
NOT_REDRAWABLE = "NOT REDRAWABLE:"

IMAGE = re.compile(r"<image\b(?P<attrs>[^>]*?)(?:/>|>(?P<body>.*?)</image>)", re.S)
ATTR = re.compile(r'([\w:-]+)="([^"]*)"')
PAGE_COMMENT = re.compile(r"<!--\s*page\s+(\S+)\s*\(PDF\s+(\d+)\)\s*-->")
ORIGINAL_COMMENT = re.compile(r"<!--\s*Original:\s*(.*?)\s*-->")
FIGURE_OPEN = re.compile(r'<figure\b[^>]*\bxml:id="([^"]+)"')


@dataclass
class Figure:
    source: str                  # the crop's name in assets/, e.g. ch1-figure-1
    entry: str
    figure_id: str | None        # the <figure>'s xml:id
    original: str | None         # the transcription's "Original: Fig. 1" comment
    printed_page: str | None
    pdf_page: int | None
    width: str | None
    description: str
    before: str                  # the text just before the figure, tags removed
    after: str                   # and just after
    span: tuple[int, int] = field(repr=False, default=(0, 0))
    diagram: str | None = field(repr=False, default=None)   # a redrawn figure's <diagram>, as it stands
    draft: str | None = field(repr=False, default=None)     # a crop's starting <diagram> (--start-from)


def _plain(xml: str) -> str:
    text = re.sub(r"<!--.*?-->", " ", xml, flags=re.S)
    text = re.sub(r"<m>(.*?)</m>", r"$\1$", text, flags=re.S)
    text = re.sub(r'<xref\b[^>]*\bref="([^"]+)"[^>]*/>', r"[see \1]", text)
    text = re.sub(r"<[^>]+>", " ", text)
    return re.sub(r"\s+", " ", html.unescape(text)).strip()


REDRAWN_FROM = re.compile(r"<!-- Redrawn in PreFigure from the scan's crop, assets/([\w.-]+)\.pdf")
PREFIGURE = re.compile(r"<prefigure\b[^>]*>(?P<diagram>.*?)</prefigure>", re.S)


def find_figures(book: Path, *, entry: str | None = None, redrawn: bool = False) -> list[Figure]:
    """The crops still standing in the book's entries: images whose source is a crop in
    assets/ and which hold no PreFigure diagram yet, in the order of the book's entries.
    With `redrawn`, also the figures already redrawn whose crop is still in assets/ (their
    `diagram` set); with `entry`, only that entry's."""
    out = []
    for path in sorted((book / "source" / "entries").glob("*.ptx")):
        eid, text = path.stem, path.read_text()
        if entry and eid != entry:
            continue
        for m in IMAGE.finditer(text):
            attrs = dict(ATTR.findall(m.group("attrs")))
            src, body = attrs.get("source"), m.group("body") or ""
            diagram = None
            if "<prefigure" in body:
                was, pf = REDRAWN_FROM.search(body), PREFIGURE.search(body)
                if not (redrawn and was and pf):
                    continue
                src, diagram = was.group(1), dedent_xml(pf.group("diagram"))
            if not src or not (book / "assets" / f"{src}.pdf").exists():
                continue
            head = text[:m.start()]
            fig_open = list(FIGURE_OPEN.finditer(head))
            figure_id = fig_open[-1].group(1) if fig_open and "</figure>" not in head[fig_open[-1].end():] else None
            start = fig_open[-1].start() if figure_id else m.start()
            originals = list(ORIGINAL_COMMENT.finditer(head[max(0, start - 600):start]))
            pages = list(PAGE_COMMENT.finditer(head))
            desc = re.search(r"<description>(.*?)</description>", body, re.S)
            end_fig = text.find("</figure>", m.end())
            after_at = end_fig + len("</figure>") if figure_id and end_fig >= 0 else m.end()
            out.append(Figure(
                source=src, entry=eid, figure_id=figure_id,
                original=originals[-1].group(1) if originals else None,
                printed_page=pages[-1].group(1) if pages else None,
                pdf_page=int(pages[-1].group(2)) if pages else None,
                width=attrs.get("width"),
                description=_plain(desc.group(1)) if desc else "",
                before=_plain(text[max(0, start - 4000):start])[-1500:],
                after=_plain(text[after_at:after_at + 2500])[:800],
                span=(m.start(), m.end()), diagram=diagram))
    return out


def dedent_xml(text: str) -> str:
    lines = [l for l in text.strip("\n").splitlines()]
    pad = min((len(l) - len(l.lstrip()) for l in lines if l.strip()), default=0)
    return "\n".join(l[pad:] for l in lines).strip() + "\n"


def label_for(source: str) -> str:
    return f"{source}-diagram"


# Characters PreTeXt's extra validation refuses in text.  It lets them through in its own <m>, but
# a PreFigure label's <m> is in PreFigure's namespace, so there it refuses them too; Principia
# Mathematica writes R\u2018x for "the R of x".  MathJax sets every such label, and draws \unicode{x2018}
# exactly as it draws the character.
REFUSED_IN_LABELS = re.compile("[\u00b0\u00d7\u2013\u2014\u2018\u2019\u201c\u201d]")


def diagram_body(diagram_xml: str) -> str:
    body = re.sub(r"^\s*<\?xml[^>]*\?>\s*", "", diagram_xml).strip()
    return re.sub(r"<m>.*?</m>", lambda m: REFUSED_IN_LABELS.sub(
        lambda c: "\\unicode{x%04X}" % ord(c.group()), m.group()), body, flags=re.S)


def splice(entry_text: str, fig: Figure, diagram_xml: str) -> str:
    """The entry with the figure's crop replaced by its PreFigure diagram.  The <image> keeps
    its other attributes and its description; the crop stays in assets/."""
    m = IMAGE.search(entry_text, fig.span[0])
    found = None
    if m and m.start() == fig.span[0]:
        found = dict(ATTR.findall(m.group("attrs"))).get("source")
        if not found and (was := REDRAWN_FROM.search(m.group("body") or "")):
            found = was.group(1)
    if found != fig.source:
        raise ValueError(f"{fig.source}: the image is no longer where it was found")
    line_start = entry_text.rfind("\n", 0, m.start()) + 1
    indent = re.match(r"[ \t]*", entry_text[line_start:]).group(0)
    inner = indent + "    "
    attrs = re.sub(r'\s*\bsource="[^"]*"', "", m.group("attrs")).rstrip()
    body = m.group("body") or ""
    body = re.sub(r"\s*<!-- Redrawn in PreFigure from the scan's crop[^>]*-->", "", body)
    body = re.sub(r"\s*<prefigure\b.*?</prefigure>", "", body, flags=re.S).rstrip()
    diagram = "\n".join(inner + "    " + l if l.strip() else "" for l in diagram_body(diagram_xml).splitlines())
    new = (f"<image{attrs}>"
           f"\n{inner}<!-- Redrawn in PreFigure from the scan's crop, assets/{fig.source}.pdf, which stays beside it. -->"
           + (body if body.strip() else "")
           + f'\n{inner}<prefigure xmlns="https://prefigure.org" label="{label_for(fig.source)}">'
           f"\n{diagram}\n{inner}</prefigure>\n{indent}</image>")
    return entry_text[:m.start()] + new + entry_text[m.end():]


# ---------------------------------------------------------------- the record

def load_state(text: str | None) -> dict:
    data = load_yaml(text) if text else None
    figs = (data or {}).get("figures") or {}
    return {str(k): dict(v or {}) for k, v in figs.items()}


def settled(entry: dict) -> bool:
    return entry.get("status") == "redrawn" or bool(entry.get("not_redrawable")) \
        or int(entry.get("jobs") or 0) >= MAX_JOBS_PER_FIGURE


def dump_state(state: dict) -> str:
    from theon.record import dumps
    done = sum(1 for e in state.values() if settled(e))
    header = ("# The figures of this book: redrawn in PreFigure, or still the scan's crop.\n"
              "# Written by porism-worker's figures job; the catalog reads it.  A figure is settled\n"
              f"# when it is redrawn, or after {MAX_JOBS_PER_FIGURE} jobs without a redraw that passed its review.\n")
    return header + dumps({"count": len(state), "settled": done, "figures": state})


def pending(figs: list[Figure], state: dict) -> list[Figure]:
    return [f for f in figs if not settled(state.get(f.source, {}))]


def batch(figs: list[Figure], state: dict, limit: int | None) -> list[Figure]:
    """The next `limit` of these figures (all without a limit), in the book's order.  Those no job
    has tried come first, so that a few hard ones do not take up every batch."""
    if not limit:
        return figs
    first = sorted(range(len(figs)), key=lambda i: (int(state.get(figs[i].source, {}).get("jobs") or 0), i))[:limit]
    return [figs[i] for i in sorted(first)]


# ---------------------------------------------------------------- reviews

def read_review(path: Path) -> dict:
    """{"ok": readable, "findings": [...], "must_fix": n}; a review that cannot be read fails."""
    if not path.exists():
        return {"ok": False, "findings": [], "must_fix": None, "why": "the reviewer wrote no review.yml"}
    try:
        data = load_written(path) or {}
        findings = [dict(f) for f in (data.get("findings") or [])]
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "findings": [], "must_fix": None, "why": f"review.yml cannot be read: {e}"}
    must = [f for f in findings if str(f.get("severity", "must-fix")).strip() != "minor"]
    return {"ok": True, "findings": findings, "must_fix": len(must), "summary": str(data.get("summary") or "")}


def caught_findings(rev: dict, round_no: int) -> list[dict]:
    """A review round's must-fix findings, short, for figures.yml's `review.caught`."""
    out = []
    for f in rev.get("findings") or []:
        if str(f.get("severity", "must-fix")).strip() == "minor":
            continue
        what = " ".join(f"{k.replace('_', ' ')}: {str(f[k]).strip()}" for k in ("scan_shows", "redraw_shows") if f.get(k))
        out.append({"round": round_no, "kind": str(f.get("kind") or "").strip().split()[0] if f.get("kind") else "",
                    "where": str(f.get("where") or "")[:200], "what": what[:400]})
    return out


def findings_md(findings: list[dict]) -> str:
    return "\n".join(f"- [{f.get('severity', 'must-fix')}, {f.get('kind', '?')}] {f.get('where', '')}: "
                     f"the scan shows {f.get('scan_shows', '?')}; the redraw shows {f.get('redraw_shows', '?')}"
                     for f in findings)


# ---------------------------------------------------------------- tools

def prefig_program(py: str) -> str:
    """The prefig program beside the skill's Python, with MathJax installed for its labels
    (`prefig init` needs npm and the network, so it runs here, outside the agent's sandbox)."""
    prefig = Path(py).parent / "prefig"
    if not prefig.exists():
        found = shutil.which("prefig")
        if not found:
            raise RuntimeError("PreFigure (prefig) is not installed beside the skill's Python; run `theon setup`")
        prefig = Path(found)
    where = subprocess.run([py, "-c", "import prefig, pathlib; print(pathlib.Path(prefig.__file__).parent)"],
                           capture_output=True, text=True)
    root = Path(where.stdout.strip()) if where.returncode == 0 else None
    if root and not (root / "core" / "mj_sre" / "node_modules").exists():
        if not shutil.which("npm"):
            raise RuntimeError("PreFigure needs Node.js (npm) to set its labels; on macOS: `brew install node`")
        subprocess.run([str(prefig), "init"], capture_output=True, text=True)
        if not (root / "core" / "mj_sre" / "node_modules").exists():
            raise RuntimeError("`prefig init` did not install MathJax for PreFigure's labels")
    return str(prefig)


def install_fig(work: Path, py: str, settings: dict, skill_dir: Path) -> str:
    """Write ./fig, the skill's scripts/fig.py with this figure's settings, into work."""
    (work / ".fig.json").write_text(json.dumps(settings, indent=2) + "\n")
    script = work / "fig"
    script.write_text("#!/bin/sh\n# The agent's command for one figure; see prefigure-redraw's scripts/fig.py.\n"
                      f'exec "{py}" "{skill_dir / "scripts" / "fig.py"}" .fig.json "$@"\n')
    script.chmod(0o755)
    return "./fig"


def fig(work: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["./fig", *args], cwd=work, capture_output=True, text=True)


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def prompt(name: str, figdir: str, figid: str, skill_dir: Path | None = None) -> str:
    return (resources.files("theon").joinpath(f"prompts/{name}").read_text()
            .replace("FIGDIR", figdir).replace("FIGID", figid).replace("SKILLDIR", str(skill_dir or "")))


# ---------------------------------------------------------------- one figure

def redraw_one(cfg: Config, work: Path, f: Figure, *, py: str, prefig: str, model=None, max_usd=None,
               log=print, pacer=None, reports: str = "") -> dict:
    """Draw, build, review; while the review finds a must-fix, back to the drawer and review
    again, up to CORRECTIONS times.  Returns the
    figure's result: {"passed", "changed", "diagram", "runs", "review", "match", "note", ...}.

    A figure already redrawn (f.diagram set, for a reader's report) starts from its diagram:
    it is built and reviewed with the report beside it, and drawn again only if the review
    finds a must-fix."""
    rel = f"transcription/figures/{f.source}"
    d = work / rel
    if d.exists():
        shutil.rmtree(d)        # the worker's own folder from an earlier run here
    d.mkdir(parents=True)
    aside = work.parent / "aside" / f.source
    aside.mkdir(parents=True, exist_ok=True)
    install_fig(work, py, {"dir": rel, "crop": f"assets/{f.source}.pdf", "label": label_for(f.source),
                           "prefig": prefig}, cfg.redraw_skill)
    (d / "job.yml").write_text(json.dumps({
        "figure": f.source, "entry": f.entry, "figure_xml_id": f.figure_id, "original_label": f.original,
        "printed_page": f.printed_page, "pdf_page": f.pdf_page, "crop": f"assets/{f.source}.pdf",
        "description_in_the_transcription": f.description,
        "text_before_the_figure": f.before, "text_after_the_figure": f.after,
        **({"readers_reports": reports} if reports else {}),
        "commands": {"grid": "./fig grid", "sample": "./fig sample [STEP] [--rows]",
                     "zoom": "./fig zoom LEFT BOTTOM WIDTH HEIGHT NAME", "build": "./fig build"},
    }, indent=2, ensure_ascii=False) + "\n")
    runs: list[dict] = []
    caught: list[dict] = []     # every must-fix finding of every review round (figures.yml review.caught)

    def record(res, role):
        if pacer is not None:
            from theon.pacer import readings_from_event
            pacer.record([r for e in res.rate_limit_events or [] for r in readings_from_event(e, e["observed_at"])])
        runs.append({**dataclasses.asdict(res), "log": str(res.log), "role": role, "finished": _now()})
        log(f"  {role}: ok={res.ok} turns={res.turns} {res.seconds}s "
            + (f"cost=${res.cost_usd}" if res.cost_usd is not None else f"tokens={res.usage}"))

    def draw(attempt: int, extra: str = "") -> tuple[bool, str]:
        logfile = cfg.logs / f"{_now().replace(':', '')}-{f.source}-figure-{attempt}.jsonl"
        res = agent.run(prompt("figure.md", rel, f.source, cfg.redraw_skill) + extra, work, logfile,
                        readable=[cfg.redraw_skill], writable=[f"{rel}/diagram.xml", f"{rel}/notes.md"],
                        commands=["./fig"], model=model, max_usd=max_usd, backend=cfg.agent)
        record(res, f"draw {attempt}")
        notes = (d / "notes.md").read_text() if (d / "notes.md").exists() else ""
        if notes.lstrip().startswith(NOT_REDRAWABLE):
            return False, notes.strip()
        built = fig(work, "build")
        if built.returncode != 0:
            return False, "the diagram does not build:\n" + (built.stdout + built.stderr).strip()[-2000:]
        return True, built.stdout.strip()

    def review(n: int) -> dict:
        # The reviewer works blind: the drawer's notes are out of its folder while it reads.
        if (d / "notes.md").exists():
            shutil.move(str(d / "notes.md"), str(aside / "notes.md"))
        if (d / "review.yml").exists():
            shutil.move(str(d / "review.yml"), str(aside / f"review-{n - 1}.yml"))
        logfile = cfg.logs / f"{_now().replace(':', '')}-{f.source}-figure-review-{n}.jsonl"
        res = agent.run(prompt("review-figure.md", rel, f.source), work, logfile,
                        readable=[], writable=[f"{rel}/review.yml"], commands=["./fig"],
                        model=model, max_usd=max_usd, backend=cfg.agent)
        record(res, f"review {n}")
        if (aside / "notes.md").exists():
            shutil.move(str(aside / "notes.md"), str(d / "notes.md"))
        rev = read_review(d / "review.yml")
        caught.extend(caught_findings(rev, n))
        return rev

    report_note = ("\n\n## Readers reported a problem\n\n" + reports +
                   "\n\nCheck what they say against the crop; it is a lead, not a ruling.") if reports else ""
    start = f.diagram or f.draft
    if start:
        (d / "diagram.xml").write_text(start)
        built = fig(work, "build")
        ok, said = built.returncode == 0, (built.stdout + built.stderr).strip()
        if not ok:
            log(f"  the diagram in the book does not build here: {said[-300:]}")
    if not start or not ok:
        ok, said = draw(1, report_note)
        if not ok and not said.startswith(NOT_REDRAWABLE) and (d / "diagram.xml").exists():
            ok, said = draw(2, f"\n\n## Your diagram does not build yet\n\n{said}\n\nCorrect `{rel}/diagram.xml`.")
        if not ok:
            return {"passed": False, "changed": False, "runs": runs, "note": said[:1500],
                    "not_redrawable": said.startswith(NOT_REDRAWABLE)}
    rev = review(1)
    for n in range(1, CORRECTIONS + 1):
        if not (rev["ok"] and rev["must_fix"]):
            break
        log(f"  review {n}: {rev['must_fix']} must-fix finding(s); back to the drawer")
        ok, said = draw(2 + n, "\n\n## A reviewer compared the diagram in diagram.xml with the scan\n\n"
                               "It found these differences. Check each on the crop with `./fig zoom`; correct "
                               "the ones the crop confirms, keep the rest of the diagram, then build again.\n\n"
                               + findings_md(rev["findings"]) + report_note)
        if not ok:
            return {"passed": False, "changed": False, "runs": runs, "review": rev, "note": said[:1500],
                    "caught": caught}
        rev = review(n + 1)
    match = json.loads((d / "match.json").read_text()) if (d / "match.json").exists() else {}
    passed = bool(rev["ok"] and rev["must_fix"] == 0)
    note = rev.get("summary") or rev.get("why") or ""
    diagram = (d / "diagram.xml").read_text()
    changed = passed and (not f.diagram or diagram.strip() != f.diagram.strip())
    return {"passed": passed, "changed": changed, "runs": runs, "review": rev, "match": match, "note": note,
            "diagram": diagram if passed else None, "caught": caught}


# ---------------------------------------------------------------- the job

def room_for_another(job: Job) -> bool:
    """Whether a budget in dollars (theon/billing.py) should last for one more figure."""
    budget = billing.active
    return not budget or bool(job.reports) or budget.left() >= (budget.job_usd or billing.FIGURE_USD)


def run(cfg: Config, job: Job, *, model: str | None = None, dry_run: bool = False,
        max_usd: float | None = None, log=print, pacer=None, only: list[str] | None = None,
        start_from: str | None = None) -> Outcome:
    """`start_from`: a diagram.xml to start the one figure in `only` from (a hand correction of
    an earlier try): it goes straight to review, and to the drawer only on a must-fix."""
    from theon import submit
    if job.kind != "figures":
        return Outcome(False, f"{job.job_id} is not a figures job")
    repo = book_repo(cfg, job)
    clone, base = submit.checkout(cfg, repo)
    rev = f"origin/{base}"
    jobroot = cfg.work / job.slug
    work = jobroot / "book"
    kept_here = False
    if work.exists():
        shutil.move(str(work), str(jobroot / f"earlier-{_now().replace(':', '')}"))
    work.mkdir(parents=True)
    archive = subprocess.run(["git", "-C", str(clone), "archive", rev], capture_output=True, check=True)
    subprocess.run(["tar", "-x", "-C", str(work)], input=archive.stdout, check=True)
    stand_ins = sorted((work / "assets").glob("*-figure-*.json"))
    if stand_ins:
        # The scan's pictures may not be published, so the book holds blank stand-ins and where
        # each figure is: cut the figures again from this machine's copy of the scan.
        kept_here = True
        pdf = fetch.get(cfg, job.scan)
        skill.ensure(cfg, update_pretext=False)
        tools.cut_again(work, skill.python(cfg), cfg.skill, pdf, stand_ins)
    state_text = (work / STATE_FILE).read_text() if (work / STATE_FILE).exists() else None
    state = load_state(state_text)
    for f in find_figures(work, redrawn=True):
        entry = state.setdefault(f.source, {})
        entry.setdefault("entry", f.entry)
        if f.original:
            entry.setdefault("original", f.original)
        entry.setdefault("status", "redrawn" if f.diagram else "crop")
    reports = ""
    if job.entry_id:
        # A readers' report job: every figure of the entry, the redrawn ones included, with
        # the reports beside it; the limit on tries does not apply.
        figs = find_figures(work, entry=job.entry_id, redrawn=True)
        reports = report_texts(repo, job.reports)
        todo = [f for f in figs if not only or f.source in only]
    else:
        figs = find_figures(work)
        left = [f for f in pending(figs, state) if not only or f.source in only]
        todo = batch(left, state, job.limit)
    log(f"figures of {job.book_id}{' ' + job.entry_id if job.entry_id else ''}: {len(state)} in the book, "
        f"{len(todo)} to {'look at' if job.entry_id else 'redraw'} now"
        + (f", {len(left) - len(todo)} left for later jobs" if not job.entry_id and len(left) > len(todo) else ""))
    if start_from:
        if len(todo) != 1:
            return Outcome(False, "--start-from needs exactly one figure to look at (name it with --only)")
        if todo[0].diagram:
            return Outcome(False, f"{todo[0].source} is already redrawn; --start-from is for a crop")
        todo[0].draft = Path(start_from).read_text()
    if not todo:
        return Outcome(False, f"{job.book_id}{' ' + job.entry_id if job.entry_id else ''} has no figure left to redraw")

    skill.ensure(cfg, update_pretext=False)
    skill.ensure_redraw(cfg)
    py = skill.python(cfg)
    prefig = prefig_program(py)
    results: dict[str, dict] = {}
    for f in list(todo):
        if results and not room_for_another(job):
            # Hand in what is done; the catalog opens a new job for the rest.
            log(f"the budget may not cover another figure: {len(todo) - len(results)} left for a later job")
            todo = todo[:len(results)]
            break
        log(f"figure {f.source} ({f.original or 'no label'}, {f.entry}, PDF {f.pdf_page})")
        results[f.source] = redraw_one(cfg, work, f, py=py, prefig=prefig, model=model, max_usd=max_usd,
                                       log=log, pacer=pacer, reports=reports)
        r = results[f.source]
        log(f"  {'passed' if r['passed'] else 'not redrawn'}: {r.get('note', '')[:200]}")

    # Into the book, one figure at a time, so that one that breaks validation stays a crop.
    changed: set[str] = set()
    for f in reversed(todo):             # from the end, so earlier spans stay valid
        r = results[f.source]
        if not r.get("changed"):
            continue
        path = work / "source" / "entries" / f"{f.entry}.ptx"
        before = path.read_text()
        path.write_text(splice(before, f, r["diagram"]))
        ok, out = run_validation(cfg, work)
        if ok:
            changed.add(f.entry)
        else:
            path.write_text(before)
            r["passed"] = r["changed"] = False
            r["note"] = "the book does not validate with this diagram: " + out[-800:]
            log(f"  {f.source}: {r['note'][:200]}")

    redrawn = []
    for f in todo:
        r, entry = results[f.source], state[f.source]
        entry["jobs"] = int(entry.get("jobs") or 0) + 1
        spent = [x.get("cost_usd") for x in r["runs"] if x.get("cost_usd") is not None]
        last = r["runs"][-1] if r["runs"] else {}
        entry["last_try"] = {"date": _now()[:10], "worker": f"porism-worker {__version__}",
                             "agent": agent.label(last), "model": last.get("model"),
                             "agent_runs": len(r["runs"]), "cost_usd": round(sum(spent), 2) if spent else None}
        earlier = list((entry.get("review") or {}).get("caught") or [])
        if r.get("review", {}).get("ok"):
            entry["review"] = {"findings": len(r["review"]["findings"]), "must_fix": r["review"]["must_fix"]}
        if r.get("caught"):
            # What the reviewers sent back to the drawer, this job's after earlier jobs': the
            # catalog's Skill lessons read these across books to find what the figure-redraw
            # skill should teach.
            entry.setdefault("review", {})["caught"] = earlier + [{"job": entry["jobs"], **c} for c in r["caught"]]
        elif earlier:
            entry.setdefault("review", {})["caught"] = earlier
        if r.get("match"):
            entry["match"] = {k: v for k, v in r["match"].items() if k != "near_units"}
        if r.get("changed"):
            entry["status"] = "redrawn"
            redrawn.append(f.source)
        if r.get("not_redrawable"):
            entry["not_redrawable"] = True
        if r.get("note"):
            entry["note"] = r["note"][:500]

    files: dict[str, str | bytes] = {STATE_FILE: dump_state(state)}
    for eid in sorted(changed):
        files[f"source/entries/{eid}.ptx"] = (work / "source" / "entries" / f"{eid}.ptx").read_text()
    for f in todo:
        d = work / "transcription" / "figures" / f.source
        for name in ("compare.png", "review.yml", "notes.md", "diagram.xml"):
            if name == "compare.png" and kept_here:
                continue
            if (d / name).exists() and not (name == "diagram.xml" and f.source in redrawn):
                files[f"transcription/figures/{f.source}/{name}"] = (d / name).read_bytes()
    body = summary_md(job, todo, results, state)
    if kept_here:
        body += ("\nThe scan's page images may not be republished, so the crops and `compare.png` are not "
                 "in this pull request; `assets/` holds blank stand-ins.\n")
    if job.reports:
        verb = "Fixes" if redrawn else "Closes"
        body += "\n" + "\n".join(f"{verb} #{n}" for n in job.reports) + "\n"
        if not redrawn:
            body += ("\nThe review found no difference from the printed figure that a reader would read "
                     "differently, so no figure was changed; see each `review.yml`.\n")
    (jobroot / "PR.md").write_text(body)
    if dry_run:
        return Outcome(True, f"dry run: {len(redrawn)} of {len(todo)} figure(s) redrawn and passed; working copy "
                             f"{work}, PR text {jobroot / 'PR.md'}", files=files)
    title = (f"Redraw {len(redrawn)} figure{'s' if len(redrawn) != 1 else ''} in PreFigure" if redrawn
             else f"Record a figures attempt ({len(todo)} figure(s), none redrawn)")
    branch = f"figures/{job.entry_id}" if job.entry_id else BRANCH
    pr = submit.open_pr(cfg, repo, branch, files, title=title, body=body,
                        message=title + (f": {', '.join(redrawn)}" if redrawn else ""))
    return Outcome(True, f"opened {pr}: {len(redrawn)} of {len(todo)} redrawn", pr=pr, files=files)


def report_texts(repo: str, numbers: list[int]) -> str:
    """The readers' reports, as markdown for the agents: title and body of each issue."""
    from theon import gh
    out = []
    for n in numbers:
        try:
            issue = gh.api(f"repos/{repo}/issues/{n}")
            assert isinstance(issue, dict)
            out.append(f"### Report #{n}: {issue.get('title', '')}\n\n{(issue.get('body') or '').strip()[:3000]}")
        except Exception as e:  # noqa: BLE001
            out.append(f"### Report #{n}\n\n(could not be read: {e})")
    return "\n\n".join(out)


def summary_md(job: Job, todo: list[Figure], results: dict, state: dict) -> str:
    rows = []
    for f in todo:
        r = results[f.source]
        rev = r.get("review") or {}
        m = r.get("match") or {}
        rows.append(f"| `{f.source}` | {f.original or ''} | {f.entry} | "
                    f"{'redrawn' if r.get('changed') else ('redraw kept' if f.diagram and r['passed'] else 'crop kept')} | "
                    f"{(str(len(rev.get('findings') or [])) + ' (' + str(rev.get('must_fix')) + ' must-fix)') if rev.get('ok') else '–'} | "
                    f"{(format(m['scan_ink_matched'], '.0%') + ' / ' + format(m['redraw_ink_matched'], '.0%')) if m.get('scan_ink_matched') is not None else '–'} | "
                    f"{(r.get('note') or '').replace('|', '/').replace(chr(10), ' ')[:160]} |")
    done = sum(1 for e in state.values() if settled(e))
    runs = [x for f in todo for x in results[f.source].get("runs") or []]
    agents = ", ".join(dict.fromkeys(agent.label(x) for x in runs)) or "no agent"
    return f"""PreFigure redraws of the figures of *{job.title}*, for catalog job {job.job_id}.

Each figure was drawn by an agent over the scan's crop, in the crop's own coordinates, then compared with the crop by a second agent that had not seen the drawer's notes. A redraw goes into the book only with no must-fix finding and a clean validation of the whole book; the crop stays in `assets/` either way.

| Figure | Original | Entry | Result | Review findings | Ink matched (scan / redraw) | Note |
|---|---|---|---|---|---|---|
{chr(10).join(rows)}

`transcription/figures/<figure>/compare.png` shows each crop, its redraw and the two overlaid (red: scan only, blue: redraw only); `review.yml` is the reviewer's list. `figures.yml` records every figure of the book: {done} of {len(state)} settled after this.

Made by porism-worker {__version__}, {agents} ({models.used(runs)}).
"""
