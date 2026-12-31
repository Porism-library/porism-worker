"""The scout job: check a batch of backlog items and propose catalog records for the
ones that qualify.  A person approves by merging the pull request; nothing is added
to the catalog otherwise.

Per item, before any download: the Internet Archive item must be a text with a PDF, and
not a lending-library item.  Then the worker downloads the scan, cuts out its first
pages, and one agent run reads the title page and its back for the whole batch.  The
worker then applies the rules itself: published before the US public-domain cutoff
(currently year - 95), and no later reprint,
edition, translation or copyright date anywhere the agent looked.
"""
from __future__ import annotations

import csv
import dataclasses
import datetime as dt
import io
import json
import re
import subprocess
import time
import unicodedata
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from theon import __version__, agent, gh, skill
from theon.catalog import Job, Scan, load_yaml, read_file
from theon.config import Config, public_domain_cutoff
from theon.record import dumps, load_written, yaml
from theon.sources import fetch, ia_check
from theon.sources.links import ScanLinks

EXCERPT_PAGES = 16
DATE_PLACE = {"publication": "date printed", "copyright": "copyright notice",
              "printing": "printing date", "edition": "edition date", "preface": "preface date"}
BINDING = {"publication", "printing", "reprint", "edition", "copyright", "translation", "preface"}
KINDS = BINDING | {"stamp", "handwriting", "other"}
SMALL_WORDS = {"a", "an", "the", "of", "on", "in", "and", "to", "for", "with", "der", "die", "das", "und",
               "des", "le", "la", "les", "de", "du", "et", "sur", "une", "un", "zur", "uber", "ueber", "l", "d"}


@dataclass
class Decision:
    ia_id: str
    propose: bool
    reason: str
    record: dict | None = None
    record_id: str | None = None
    warnings: list[str] = field(default_factory=list)
    title_page: int | None = None
    later: bool = False      # not settled: its row stays as it is, for a later scout


@dataclass
class Outcome:
    ok: bool
    message: str
    pr: str | None = None
    decisions: list[Decision] = field(default_factory=list)


def _now() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def ascii_words(s: str) -> list[str]:
    s = unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode().lower()
    return re.findall(r"[a-z0-9]+", s)


def record_id(authors: list[str], title: str, year: int, taken: set[str], volume: int | None = None) -> str:
    """hardy-orders-infinity-1910, whitehead-russell-principia-mathematica-v3-1927, smith-et-al-...: the
    catalog's book ids (recordId in its scripts/accept-request.mjs).  Two authors are both named, in the
    title page's order; of three or more, only the first."""
    names = [w[-1] for w in map(ascii_words, authors) if w] or ["anon"]
    if len(names) > 2:
        names = [names[0], "et", "al"]
    if volume is not None:
        title = VOLUME.sub(" ", title)
    words = [w for w in ascii_words(title) if w not in SMALL_WORDS][:3] or ["untitled"]
    base = "-".join([*names, *words, *([f"v{volume}"] if volume is not None else []), str(year)])
    rid, n = base, 2
    while rid in taken:
        rid, n = f"{base}-{n}", n + 1
    return rid


def periodical_of(item: dict) -> dict | None:
    """A journal volume's periodical (title, series, volume, issue), as the catalog requires."""
    p = item.get("periodical") or {}
    if not isinstance(p, dict):
        return None
    out = {k: str(p[k]).strip() for k in ("title", "series", "volume", "issue") if p.get(k) not in (None, "")}
    return out if out.get("title") and out.get("volume") else None


ORDINALS = dict(enumerate(("First", "Second", "Third", "Fourth", "Fifth", "Sixth", "Seventh", "Eighth", "Ninth", "Tenth"), 1))


def journal_title(periodical: dict, year: int) -> str:
    """"Annals of Mathematics, Second Series, Volume 14": a journal volume's title, in English for every
    journal.  The catalog refuses any other (journalTitle in its scripts/lib.mjs)."""
    parts = [periodical["title"]]
    if series := periodical.get("series"):
        parts.append(f"{ORDINALS[int(series)]} Series" if series.isdecimal() and int(series) in ORDINALS else f"Series {series}")
    volume = periodical["volume"]
    parts.append(volume if volume == str(year) else f"Volume {volume}")     # a volume named by its year has no number
    if issue := periodical.get("issue"):
        parts.append(f"{'Number' if re.fullmatch(r'[A-Za-z0-9_]+', issue) else 'Numbers'} " + re.sub(
            r"(\d+)-(\d+)", lambda m: f"{m[1]} {'and' if int(m[2]) - int(m[1]) == 1 else 'to'} {m[2]}", issue))
    return ", ".join(parts)


def journal_id(periodical: dict, year: int, taken: set[str]) -> str:
    """mathematische-annalen-1910-v69, annalen-der-physik-1905-v17-5: the catalog's journal-volume ids."""
    words = ascii_words(periodical["title"]) or ["journal"]
    vol = "-".join(ascii_words(periodical["volume"])) or "x"
    issue = "-".join(ascii_words(periodical.get("issue", "")))
    base = "-".join([*words, str(year), f"v{vol}", *([issue] if issue else [])])
    rid, n = base, 2
    while rid in taken:
        rid, n = f"{base}-{n}", n + 1
    return rid


VOLUME = re.compile(r"\b(?:vol(?:ume)?|band|bd|tom[eo]?|teil|theil|part(?:ie)?)\b\.?\s*(\d+|[ivxlc]+)\b", re.I)
ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100}


def volume_of(rec: dict) -> int | None:
    """The volume a book's title or subtitle names ("Volume III"), or None."""
    m = VOLUME.search(f"{rec.get('title') or ''} . {rec.get('subtitle') or ''}")
    if not m:
        return None
    if m[1].isdigit():
        return int(m[1])
    values = [ROMAN[c] for c in m[1].lower()]
    return sum(-v if v < max(values[i:]) else v for i, v in enumerate(values))


def printing_of(rec: dict) -> tuple:
    """What two scans of one volume have in common: the title without its volume, the year, and the volume."""
    year = (rec.get("published") or {}).get("year")
    if rec.get("type") == "journal-volume":
        p = rec.get("periodical") or {}
        return ("journal", *(tuple(ascii_words(str(p.get(k) or ""))) for k in ("title", "series", "volume", "issue")), year)
    title = [w for w in ascii_words(VOLUME.sub(" ", str(rec.get("title") or ""))) if w not in SMALL_WORDS]
    return ("book", tuple(title), volume_of(rec), year)


def compare(rec: dict, others: list[dict]) -> tuple[str | None, list[str]]:
    """(the record of the same volume that already has a scan, or None; notes on records that
    could be the same book).  A library catalog number is shared by all the volumes of a set, so
    by itself it only earns a note."""
    notes = []
    mine, oclc = printing_of(rec), str((rec.get("identifiers") or {}).get("oclc") or "")
    for o in others:
        theirs = printing_of(o)
        if mine == theirs and o.get("scans"):
            return str(o["id"]), []
        same_book = mine[0] == theirs[0] == "book" and (mine[1], mine[3]) == (theirs[1], theirs[3])
        if mine == theirs:
            notes.append(f"the catalog already has `{o['id']}`, which looks like the same volume and has no scan yet")
        elif same_book and None in (mine[2], theirs[2]):
            notes.append(f"it may be the same volume as `{o['id']}`: same title and year, but only one of the two names a volume")
        elif oclc and mine[0] == "book" and oclc == str((o.get("identifiers") or {}).get("oclc") or "") and mine[2] in (None, theirs[2]):
            notes.append(f"it has the same library number (OCLC {oclc}) as `{o['id']}`: check that it is not the same volume")
    return None, notes


def judge(item: dict, summary: dict, known_scans: set[str], taken_ids: set[str], msc: set[str],
          sha256: str, pages: int, made_by: str, records: list[dict] | None = None) -> Decision:
    """The worker's own rules, applied to what the agent read."""
    ident = summary["ia_id"]
    if ident in known_scans:
        return Decision(ident, False, "the catalog already has this scan")
    if item.get("decision") != "propose":
        return Decision(ident, False, str(item.get("reason") or "rejected by the scout, no reason given"))
    problems: list[str] = []
    last_year = public_domain_cutoff() - 1
    pub = item.get("published") or {}
    year = pub.get("year")
    if not isinstance(year, int):
        problems.append("no publication year read from the title page or imprint")
    elif year > last_year:
        problems.append(f"published {year}")
    for d in item.get("dates_seen") or []:
        y, of = d.get("year"), d.get("of")
        if of not in KINDS:
            problems.append(f"a date of unknown kind {of!r} on PDF p. {d.get('pdf_page')}")
        elif isinstance(y, int) and y > last_year and of in BINDING:
            problems.append(f"{of} date {y} on PDF p. {d.get('pdf_page')}")
    typ = item.get("type", "book")
    title = str(item.get("title") or "").strip()
    authors = [str(a) for a in item.get("authors") or []]
    if typ not in ("book", "journal-volume"):
        problems.append(f"type {typ!r}")
    if not title:
        problems.append("no title")
    if typ == "book" and not authors:
        problems.append("a book with no author read from the title page")
    periodical = periodical_of(item) if typ == "journal-volume" else None
    if typ == "journal-volume" and not periodical:
        problems.append("a journal volume with no periodical title and volume read from the title page")
    if not isinstance(item.get("title_page"), int):
        problems.append("the title page was not identified")
    lang = str(item.get("language") or "")
    if not re.fullmatch(r"[a-z]{2,3}", lang):
        problems.append(f"language {lang!r} is not an ISO 639-1 code")
    if problems:
        return Decision(ident, False, "the scout proposed it, but " + "; ".join(problems))

    if periodical:
        title = journal_title(periodical, year)

    warnings: list[str] = []
    ia_year = re.match(r"\d{4}", str(summary.get("date") or ""))
    if ia_year and int(ia_year.group()) != year:
        warnings.append(f"Internet Archive dates it {ia_year.group()}; the scan says {year}")
    subjects = [s for s in (item.get("subjects") or []) if str(s) in msc][:3]
    draft = {"type": typ, "title": title, "subtitle": item.get("subtitle"), "periodical": periodical,
             "published": {"year": year}, "identifiers": {"oclc": summary.get("oclc")}}
    same, notes = compare(draft, records or [])
    if same:
        return Decision(ident, False, f"the catalog already has this volume, from another scan, as {same}")
    warnings += notes
    rid = (journal_id(periodical, year, taken_ids) if periodical else
           record_id(authors, title, year, taken_ids, volume_of(draft)))
    taken_ids.add(rid)

    rec: dict = {"id": rid, "type": typ, "title": title}
    if item.get("subtitle"):
        rec["subtitle"] = str(item["subtitle"])
    if item.get("edition"):
        rec["edition"] = str(item["edition"])
    if authors:
        rec["authors"] = authors
    if periodical:
        rec["periodical"] = periodical
    elif item.get("series"):
        rec["series"] = str(item["series"])
    rec["published"] = {k: (pub[k] if k == "year" else str(pub[k])) for k in ("year", "place", "publisher") if pub.get(k)}
    rec["language"] = lang
    if subjects:
        rec["subjects"] = [str(s) for s in subjects]
    rec["identifiers"] = {"oclc": str(summary["oclc"])} if summary.get("oclc") else {}
    imprint = f", its back on PDF p. {item['imprint_page']}" if item.get("imprint_page") else ""
    # Say where the year was read: the title page's own date, or else (an undated title page)
    # a copyright notice, imprint or preface date, as the agent reported it.
    where = DATE_PLACE.get("publication")
    for d in sorted(item.get("dates_seen") or [], key=lambda d: d.get("of") != "publication"):
        if d.get("year") == year and d.get("of") in DATE_PLACE:
            where = f"{DATE_PLACE[d['of']]} on PDF p. {d.get('pdf_page')}"
            break
    rec["rights"] = {
        "basis": "us-public-domain-by-age",
        "evidence": (f"Dated {year} in the scan ({where}; title page on PDF p. {item['title_page']}{imprint}); no later "
                     f"printing, edition, translation or copyright date seen. Proposed by a scout "
                     f"({made_by}); to be confirmed by a person."),
    }
    rec["scans"] = [{"provider": "internet-archive", "provider_id": ident, "sha256": sha256, "pages": pages,
                     **({"note": f"{summary['contributor']} copy."} if summary.get("contributor") else {})}]
    rec["survey"] = {"done": False}
    rec["status"] = "scan-ready"
    rec["contents"] = []
    rec["editions"] = []
    reason = str(item.get("reason") or f"dated {year}")
    if item.get("note"):
        warnings.append(str(item["note"]))
    tp = item.get("title_page")
    return Decision(ident, True, reason, rec, rid, warnings, tp if isinstance(tp, int) else None)


EXCERPT_SCRIPT = r"""
import sys
try:
    import pymupdf
except ImportError:
    import fitz as pymupdf
src, out, n = sys.argv[1], sys.argv[2], int(sys.argv[3])
doc = pymupdf.open(src)
texts = []
width = max(2, len(str(min(n, doc.page_count))))
for i in range(min(n, doc.page_count)):
    page = doc[i]
    page.get_pixmap(dpi=150).save(f"{out}/pages/page-{i + 1:0{width}d}.png")
    texts.append(page.get_text())
open(f"{out}/text.txt", "w").write("\f".join(texts))
print(doc.page_count)
"""


def excerpt(cfg: Config, pdf: Path, out: Path) -> int:
    (out / "pages").mkdir(parents=True, exist_ok=True)
    res = subprocess.run([skill.python(cfg), "-c", EXCERPT_SCRIPT, str(pdf), str(out), str(EXCERPT_PAGES)],
                         capture_output=True, text=True, check=True)
    return int(res.stdout.strip().splitlines()[-1])


TRY_AGAIN_S = (10, 30)


def patiently(ask, log=print):
    """What `ask` returns, asking again after a short wait when it fails for a passing reason."""
    for wait in TRY_AGAIN_S:
        try:
            return ask()
        except Exception as e:  # noqa: BLE001 - the last try raises
            if not fetch.temporary(e):
                raise
            log(f"{e}; trying again in {wait} s")
            time.sleep(wait)
    return ask()


def read_backlog(text: str) -> tuple[list[str], list[dict]]:
    reader = csv.DictReader(io.StringIO(text))
    return list(reader.fieldnames or []), list(reader)


def write_backlog(columns: list[str], rows: list[dict]) -> str:
    out = io.StringIO()
    w = csv.DictWriter(out, fieldnames=columns, lineterminator="\n")
    w.writeheader()
    w.writerows(rows)
    return out.getvalue()


def run(cfg: Config, job: Job, *, model: str | None = None, dry_run: bool = False,
        max_usd: float | None = None, log=print, pacer=None) -> Outcome:
    skill.ensure(cfg, update_pretext=False)      # its Python draws the excerpts
    repo = cfg.catalog
    columns, backlog = read_backlog(read_file(repo, "backlog.csv"))
    by_id = {r["ia_id"]: r for r in backlog}
    msc = {str(k) for k in (load_yaml(read_file(repo, "msc.yml")) or {})}
    listing = gh.api(f"repos/{repo}/contents/books")
    assert isinstance(listing, list)
    taken_ids = {f["name"][:-4] for f in listing if f["name"].endswith(".yml")}
    known_scans: set[str] = set()
    records: list[dict] = []
    for f in listing:
        if f["name"].endswith(".yml"):
            rec = load_yaml(read_file(repo, f"books/{f['name']}")) or {}
            records.append(rec)
            known_scans |= {str(s["provider_id"]) for s in rec.get("scans") or [] if s.get("provider") == "internet-archive"}

    work = cfg.work / job.slug
    items_dir = work / "items"
    items_dir.mkdir(parents=True, exist_ok=True)
    decisions: dict[str, Decision] = {}
    summaries: dict[str, dict] = {}
    scans: dict[str, tuple[str, int]] = {}
    for ident in job.items:
        if ident not in by_id:
            decisions[ident] = Decision(ident, False, "not in backlog.csv")
            continue
        if ident in known_scans:
            decisions[ident] = Decision(ident, False, "the catalog already has this scan")
            continue
        try:
            reason, summary = ia_check.check(patiently(lambda: ia_check.metadata(ident), log), ident)
        except Exception as e:
            decisions[ident] = Decision(ident, False, f"could not read Internet Archive's metadata: {e}", later=fetch.temporary(e))
            log(f"{ident}: {decisions[ident].reason}")
            continue
        summaries[ident] = summary
        if reason:
            decisions[ident] = Decision(ident, False, reason)
            log(f"{ident}: {reason}")
            continue
        scan = Scan("internet-archive", ident, "auto")
        try:
            pdf = patiently(lambda: fetch.get(cfg, scan), log)
        except Exception as e:
            decisions[ident] = Decision(ident, False, f"the scan could not be downloaded: {e}", later=fetch.temporary(e))
            log(f"{ident}: {decisions[ident].reason}")
            continue
        info = fetch.scan_info(cfg, scan)
        pages = excerpt(cfg, pdf, items_dir / ident)
        scans[ident] = (info["sha256"], pages)
        (items_dir / ident / "item.yml").write_text(dumps({"internet_archive": summary, "backlog": by_id[ident],
                                                           "pdf_pages": pages, "excerpt_pages": min(pages, EXCERPT_PAGES)}))
        log(f"{ident}: {pages} pages, excerpt ready")

    pending = [i for i in job.items if i in scans]
    made_by = f"porism-worker {__version__}"
    if pending:
        (work / "msc.txt").write_text(read_file(repo, "msc.yml"))
        out = work / "scout.yml"
        prompt = resources.files("theon").joinpath("prompts/scout.md").read_text().replace("{cutoff}", str(public_domain_cutoff()))
        prompt += "\n\nThe items to read, in order: " + ", ".join(pending) + "."
        logfile = cfg.logs / f"{_now().replace(':', '')}-{job.slug}-scout.jsonl"
        log(f"agent: reading {len(pending)} title pages, log {logfile}")
        res = agent.run(prompt, work, logfile, readable=[], writable=["scout.yml"], commands=[],
                        model=model, max_usd=max_usd, backend=cfg.agent)
        if pacer is not None:
            from theon.pacer import readings_from_event
            pacer.record([r for e in res.rate_limit_events or [] for r in readings_from_event(e, e["observed_at"])])
        log(f"agent: ok={res.ok} turns={res.turns} {res.seconds}s " + (f"cost=${res.cost_usd}" if res.cost_usd is not None else f"tokens={res.usage}"))
        (work / "agent-run.json").write_text(json.dumps({**dataclasses.asdict(res), "log": str(res.log)}, indent=2))
        made_by += f", {res.agent or 'Claude Code'}" + (f" ({res.model})" if res.model else "")
        read = {}
        if out.exists():
            read = {str(i.get("ia_id")): i for i in (load_written(out) or {}).get("items") or []}
        for ident in pending:
            item = read.get(ident)
            if item is None:
                decisions[ident] = Decision(ident, False, "the scout wrote nothing about it")
                continue
            sha, pages = scans[ident]
            decisions[ident] = judge(item, summaries[ident], known_scans, taken_ids, msc, sha, pages, made_by, records)
            if decisions[ident].record:
                records.append(decisions[ident].record)

    ordered = [decisions[i] for i in job.items]
    proposals = [d for d in ordered if d.propose]
    later = [d for d in ordered if d.later]
    if len(later) == len(ordered):
        return Outcome(False, f"none of the {len(ordered)} scans could be downloaded just now ({later[0].reason}); nothing is decided",
                       decisions=ordered)
    for d in ordered:
        row = by_id.get(d.ia_id)
        if row is None or d.later:
            continue
        row["status"] = "proposed" if d.propose else ("duplicate" if "already has" in d.reason else "rejected")
        row["record"] = d.record_id or ""
        row["note"] = d.reason[:300]
    files = {"backlog.csv": write_backlog(columns, backlog)}
    for d in proposals:
        files[f"books/{d.record_id}.yml"] = dumps(order_record(d.record))
    body = summary_md(job, ordered, summaries, made_by)
    result = work / "result"
    for rel, text in {**files, "PR.md": body}.items():
        (result / rel).parent.mkdir(parents=True, exist_ok=True)
        (result / rel).write_text(text)
    message = f"{len(proposals)} proposed, {len(ordered) - len(proposals) - len(later)} turned back" + (f", {len(later)} left for later" if later else "")
    if dry_run:
        return Outcome(True, f"dry run: {message}; result in {result}", decisions=ordered)
    from theon import submit
    pr = submit.open_pr(cfg, repo, f"scout/{job.items[0]}", files,
                        title=f"Scout: {len(proposals)} proposed books, from {job.items[0]}",
                        body=body, message=f"Scout {len(ordered)} backlog items from {job.items[0]}")
    return Outcome(True, f"{message}; opened {pr}", pr=pr, decisions=ordered)


def order_record(rec: dict):
    """Flow style for the short mappings, as the catalog writes them."""
    from ruamel.yaml.comments import CommentedMap, CommentedSeq
    from ruamel.yaml.scalarstring import DoubleQuotedScalarString as Q
    m = CommentedMap()
    for k, v in rec.items():
        if k in ("published", "identifiers", "survey"):
            v = CommentedMap(v)
            v.fa.set_flow_style()
        elif k in ("authors", "subjects", "contents", "editions"):
            v = CommentedSeq([Q(x) if k == "subjects" else x for x in v])
            v.fa.set_flow_style()
        elif k == "title":
            v = Q(v)
        m[k] = v
    return m


def summary_md(job: Job, decisions: list[Decision], summaries: dict[str, dict], made_by: str) -> str:
    prop = [d for d in decisions if d.propose]
    later = [d for d in decisions if d.later]
    rej = [d for d in decisions if not d.propose and not d.later]
    lines = [f"Scout job #{job.issue} (`{job.job_id}`) checked {len(decisions)} backlog items: "
             f"**{len(prop)} proposed**, {len(rej)} turned back" + (f", {len(later)} left for later" if later else "") + ".", ""]
    if prop:
        lines += ["Merging adds these records with status `scan-ready`, which queues a survey of each. "
                  "**Merging is also their rights sign-off**, and nobody is asked again before they are listed. "
                  "The rights are the scout's reading, so check each title page and date against its scan, "
                  "and remove any record you do not want before merging.", "",
                  "Each scan links to its title page in the archive's viewer.", "",
                  "| record | title | published | scan | why |", "| --- | --- | --- | --- | --- |"]
        for d in prop:
            r = d.record or {}
            pub = r.get("published", {})
            pages = ((r.get("scans") or [{}])[0]).get("pages")
            links = ScanLinks.for_scan("internet-archive", d.ia_id, pages)
            scan = f"[{d.ia_id}]({links.item})"
            if d.title_page:
                scan += ", " + links.md(d.title_page, f"title page (PDF p. {d.title_page})")
            name = str(r.get("title")) + (f": {r['subtitle']}" if r.get("subtitle") else "")
            lines.append(f"| `{d.record_id}` | {name} ({', '.join(r.get('authors') or [])}) | "
                         f"{pub.get('place', '')} {pub.get('year')} | {scan} | {d.reason} |")
        notes = [f"- `{d.record_id}`: {w}" for d in prop for w in d.warnings]
        if notes:
            lines += ["", "Notes for the reviewer:", *notes]
    if rej:
        lines += ["", "Turned back (marked in `backlog.csv`):", ""]
        lines += [f"- [{d.ia_id}](https://archive.org/details/{d.ia_id}): {d.reason}" for d in rej]
    if later:
        lines += ["", "Left for a later scout, since the Internet Archive did not answer properly (still `new` in `backlog.csv`):", ""]
        lines += [f"- [{d.ia_id}](https://archive.org/details/{d.ia_id}): {d.reason}" for d in later]
    lines += ["", f"Made by {made_by}."]
    return "\n".join(lines) + "\n"
