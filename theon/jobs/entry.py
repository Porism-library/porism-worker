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
import shlex
import shutil
import subprocess
import sys
import unicodedata
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources
from pathlib import Path

from theon import __version__, agent, markup, models, skill, tesseract, tools, windows
from theon.catalog import Job, load_yaml, read_file
from theon.record import parse_written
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


@lru_cache(maxsize=None)
def book_org(catalog: str) -> str:
    """The organization of the book repositories; read once, since picking a job asks for every job."""
    org = (load_yaml(read_file(catalog, "site.yml")) or {}).get("book_org")
    if not org:
        raise RuntimeError("the catalog's site.yml names no book_org")
    return org


def book_repo(cfg: Config, job: Job) -> str:
    return f"{book_org(cfg.catalog)}/{job.book_id}"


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


def _plain(word: str) -> str:
    """The word without its accents, and with plain s for the long s."""
    return "".join(c for c in unicodedata.normalize("NFD", word) if not unicodedata.combining(c)).replace("ſ", "s")


def _s_as_f(word: str) -> str:
    """The word as OCR reads it when every s is taken for an f."""
    return word.replace("s", "f")


def entry_text(xml_text: str) -> str:
    """The words of the transcription: element text, without comments or tags."""
    root = ET.fromstring(xml_text.encode())
    return " ".join(root.itertext())


def _norm(word: str) -> str:
    return re.sub(r"[^\w]|[\d_]", "", word.lower())


def heading_at(words_on_page: list[str], title: str, *, with_label: bool = False) -> int | None:
    """Where a title begins among a page's OCR words (in reading order), or None.

    The title's words of four letters or more are looked for in a window a little longer
    than the title; the heading is where at least 60% of them (and its first such word) are.
    The last such place wins: a running head at the top of the page often repeats a title."""
    want = [w for w in (_norm(t) for t in title.split()) if len(w) >= 4]
    if not want:
        return None
    norm = [_norm(w) for w in words_on_page]
    span = len(title.split()) + 4
    need = max(1, -(-len(want) * 3 // 5))
    found, cluster_end = None, -1
    for i, w in enumerate(norm):
        if w not in want or i < cluster_end:      # later words of a heading already found
            continue
        if sum(1 for t in set(want) if t in norm[i:i + span]) >= need:
            # with_label: back up over a label just before the title ("APPENDIX II.", "CHAPTER III")
            j = i
            while with_label and j > 0 and i - j < 3 and not (len(norm[j - 1]) >= 4 and norm[j - 1] not in ("appendix", "chapter")):
                j -= 1
            found, cluster_end = j, i + span
    return found


def phrase_at(words_on_page: list[str], phrase: str, *, last: bool = False) -> tuple[int, int] | None:
    """Where a few words copied from the page stand among its OCR words (start, end), or None.
    At least 80% of them must be there, in order, since two readings of a page differ a little.
    The first such place, or with `last` the last."""
    want = [w for w in (_norm(t) for t in phrase.split()) if w]
    page = [(i, w) for i, w in enumerate(_norm(t) for t in words_on_page) if w]
    if len(want) < 2 or sum(map(len, want)) < 8:
        return None                    # "of the" could be anywhere
    places = range(len(page) - len(want) + 1)
    for k in reversed(places) if last else places:
        if sum(a == b for a, (_, b) in zip(want, page[k:k + len(want)])) >= 0.8 * len(want):
            return page[k][0], page[k + len(want) - 1][0] + 1
    return None


@dataclass
class LeftOut:
    """A stretch of a page that the agent says is not part of its entry."""
    pdf_page: int
    first: str
    last: str
    what: str

    def __str__(self) -> str:
        return f"PDF {self.pdf_page}, from \"{self.first}\" to \"{self.last}\": {self.what}"


def left_out(text: str | None) -> list[LeftOut]:
    """left-out.yml as the agent wrote it; anything unusable in it is passed over."""
    try:
        rows = parse_written(text or "")[0] or []
    except Exception:  # noqa: BLE001 - whatever the parser says, it counts for nothing
        return []
    out = []
    for r in rows if isinstance(rows, list) else []:
        if isinstance(r, dict) and str(r.get("pdf_page", "")).isdigit() and all(str(r.get(k) or "").strip() for k in ("first_words", "last_words", "what")):
            out.append(LeftOut(int(str(r["pdf_page"])), *(" ".join(str(r[k]).split())[:200] for k in ("first_words", "last_words", "what"))))
    return out


def coverage(tsv_text: str, pages: range, transcribed: str, *, own_title: str | None = None,
             next_title: str | None = None, elsewhere: list[LeftOut] = ()) -> dict:
    """How many of the scan's prose words on these pages appear in the transcription, page by
    page.  Accents are ignored: a text layer read in another language than the entry's (a
    French article in a German volume) has "serie" for "série".  A word the scan has with an f
    also counts when the transcription has it with an s: old print's long s is read as f
    ("problefmes", "eftoit").

    A first page shared with the previous entry (own_title given) is counted from this
    entry's heading on; a last page shared with the next entry (next_title given) up to the
    next entry's heading.  A shared page whose heading cannot be found is left out of the
    total, unless no other page is left.

    `elsewhere`: stretches of the first and last page that belong to no entry's text here (the
    contents above an errata list); they are not counted, and `left_out` lists those found."""
    have = {_plain(w) for w in words(transcribed)}
    have_as_f = {_s_as_f(w) for w in have}
    def is_there(w: str) -> bool:
        return w in have or ("f" in w and _s_as_f(w) in have_as_f)
    rows_by_page: dict[int, list[tuple[str, bool]]] = {}
    for row in csv.DictReader(io.StringIO(tsv_text), delimiter="\t"):
        try:
            p = int(row["page"])
            conf = float(row["conf"])
        except (KeyError, ValueError, TypeError):
            continue
        word = row.get("text") or ""
        if p in pages and word.strip():
            rows_by_page.setdefault(p, []).append((word, conf >= 80 and bool(PROSE_WORD.fullmatch(word))))
    result: dict[int, float] = {}
    cuts: dict[int, str] = {}
    unsure: set[int] = set()
    dropped: list[str] = []
    for p in pages:
        rows = rows_by_page.get(p, [])
        lo, hi = 0, len(rows)
        if p == pages.start and own_title:
            at = heading_at([w for w, _ in rows], own_title)
            if at is None:
                unsure.add(p)
            else:
                lo = at
                cuts[p] = "from this entry's heading"
        if p == pages.stop - 1 and next_title:
            at = heading_at([w for w, _ in rows], next_title, with_label=True)
            if at is None or at < lo:
                unsure.add(p)
            else:
                hi = at
                cuts[p] = (cuts[p] + " to the next entry's heading") if p in cuts else "up to the next entry's heading"
        keep = set(range(lo, hi))
        for e in elsewhere if p in (pages.start, pages.stop - 1) else ():
            a = phrase_at([w for w, _ in rows], e.first) if e.pdf_page == p else None
            b = phrase_at([w for w, _ in rows], e.last, last=True) if a else None
            if a and b and b[1] > a[0]:
                keep -= set(range(a[0], b[1]))
                cuts.setdefault(p, "without what belongs elsewhere")
                dropped.append(str(e))
        ws = [w.lower().strip(".,;:") for i, (w, prose) in enumerate(rows) if prose and i in keep]
        if len(ws) < 20:
            continue
        found = sum(1 for w in ws if is_there(_plain(w)))
        result[p] = round(found / len(ws), 3)
    # Edge pages count when they were cut at a heading, or when the entry has no inner pages;
    # an uncut edge page may hold a neighbour's or the front or back matter's words.
    edges = (pages.start, pages.stop - 1)
    counted = [c for p, c in result.items()
               if p not in unsure and (p not in edges or p in cuts or len(pages) <= 2)] or list(result.values())
    total = round(sum(counted) / len(counted), 3) if counted else None
    return {"by_page": result, "overall": total, "cut": cuts, "heading_not_found": sorted(unsure), "left_out": dropped}


# Entry ids PreTeXt will not take as an xml:id: "index" would clash with the HTML build's
# own index.html.  The catalog's skeleton (scripts/book-skeleton.mjs) uses the same map.
RESERVED_XML_IDS = {"index": "book-index"}


def root_xml_id(entry_id: str) -> str:
    """The xml:id of an entry's root element: its id, unless PreTeXt reserves that."""
    return RESERVED_XML_IDS.get(entry_id, entry_id)


def loose_list_text(root: ET.Element) -> list[str]:
    """The text of list items that stands beside a paragraph or a nested list.  The schema lets
    it pass, but PreTeXt drops the text and stops the book's web build."""
    out = []
    for li in root.iter("li"):
        if any(c.tag in ("p", "ul", "ol", "dl") for c in li):
            loose = " ".join(" ".join([li.text or "", *(c.tail or "" for c in li)]).split())
            if loose:
                out.append(loose)
    return out


def formulas(root: ET.Element) -> list[str]:
    return [" ".join("".join(e.itertext()).split()) for e in root.iter() if e.tag in ("m", "me", "men", "mrow")]


def unpaired_delimiters(root: ET.Element) -> list[str]:
    """The formulas in which \\left and \\right do not pair up.  LaTeX stops at one, so the
    book gets no PDF, and the web page shows an error in place of the formula."""
    return [tex for tex in formulas(root) if len(re.findall(r"\\left(?![a-zA-Z])", tex))
            != len(re.findall(r"\\right(?![a-zA-Z])", tex))]


# Commands that a letter after them can run into (\\cdot PQ typed as \\cdotPQ), and the real
# commands that begin with one of them.
RUN_INTO = re.compile(r"(?<!\\)\\(?:cdot|times|ldots|cdots|quad|alpha|beta|gamma|delta|epsilon|theta|lambda|sigma"
                      r"|omega|Gamma|Delta|Sigma|Omega|partial)[a-zA-Z]+")
REAL_COMMANDS = {"\\cdots", "\\cdotp"}


def run_together(root: ET.Element, macros: list[str]) -> list[str]:
    """Commands that do not exist because a letter after them was typed without a space.  LaTeX
    stops at one, and the web page shows its name in red."""
    defined = {name for line in macros for name in re.findall(r"\\[a-zA-Z]+", line)}
    found = {c for tex in formulas(root) for c in RUN_INTO.findall(tex)}
    return sorted(found - REAL_COMMANDS - defined)


def marks_in_text(root: ET.Element) -> list[str]:
    """The formulas with an alignment mark inside \\text, such as \\text{\\amp c.}: LaTeX stops at one."""
    return [tex for tex in formulas(root) if re.search(r"\\text\{[^{}]*\\amp(?![a-zA-Z])", tex)]


def _percents(value: str) -> list[float] | None:
    """The numbers of a list of percentages ("48% 54%"); None when it is anything else."""
    parts = value.split()
    if not parts or not all(re.fullmatch(r"\d+(\.\d+)?%", p) for p in parts):
        return None
    return [float(p[:-1]) for p in parts]


def wide_sidebysides(root: ET.Element) -> list[str]:
    """The <sidebyside>s whose panels and margins add up to more than the page, which the
    schema allows and PreTeXt's build stops at.  Widths and margins given on an <sbsgroup>
    hold for the <sidebyside>s in it."""
    group = {id(s): g for g in root.iter("sbsgroup") for s in g.iter("sidebyside")}
    out = []
    for e in root.iter("sidebyside"):
        def given(*names: str) -> tuple[str, str] | None:
            return next(((n, v) for at in (e, group.get(id(e))) if at is not None
                         for n in names if (v := at.get(n))), None)
        panels = sum(1 for c in e if isinstance(c.tag, str))
        got = given("widths", "width")
        widths = _percents(got[1]) if got else None
        if not got or not widths:
            continue
        if got[0] == "width":
            widths = widths[:1] * panels
        margins = _percents((given("margins") or ("", "auto"))[1]) or [0.0]     # auto: what is left over
        total = sum(widths) + (margins[0] + margins[-1] if panels > 1 else 0)
        if total > 100.001:
            out.append(f'{got[0]}="{got[1]}" ({total:g}% in all)')
    return out


# A picture inside an SVG, as MuPDF writes it: base64 in lines of 64 characters.
EMBEDDED = re.compile(rb'(data:image/[a-z+]+;base64,)([A-Za-z0-9+/=\s]+)')


def short_lines(svg: bytes) -> bytes:
    """An SVG with the pictures in it broken into lines of 32 characters, the pictures
    unchanged.  GitHub refuses a push in which something looks like an access token, and it
    has twice taken a line of a crop for one of Dropbox's, which are 64 characters or more."""
    def wrap(m: re.Match) -> bytes:
        data = b"".join(m.group(2).split())
        return m.group(1) + b"\n" + b"\n".join(data[i:i + 32] for i in range(0, len(data), 32)) + b"\n"
    return EMBEDDED.sub(wrap, svg)


def other_reviews(work: Path, entry_id: str) -> list[dict]:
    """The records of the AI reviews of the book's other entries."""
    out = []
    for p in sorted((work / "transcription" / "review").glob("*.yml")):
        if p.stem == entry_id:
            continue
        try:
            review = load_yaml(p.read_text())
        except Exception:  # noqa: BLE001  (a record written by hand that does not parse: do without it)
            continue
        if isinstance(review, dict):
            out.append(review)
    return out


def check_entry(entry_id: str, element: str, entry_xml: str, base_main: str, new_main: str,
                tsv_text: str | None, pages: range, *, own_title: str | None = None,
                next_title: str | None = None, elsewhere: list[LeftOut] = (), book_text: str | None = None,
                conventions_md: str | None = None, authors: list[str] | None = None,
                reviews: list[dict] | None = None) -> EntryReport:
    from theon import freechecks
    rep = EntryReport()
    try:
        root = ET.fromstring(entry_xml.encode())
    except ET.ParseError as e:
        rep.errors.append(f"source/entries/{entry_id}.ptx is not well-formed XML: {e}")
        return rep
    if root.tag != element:
        rep.errors.append(f"the root element is <{root.tag}>; it must stay <{element}>")
    if root.get(XML_ID) not in (root_xml_id(entry_id), entry_id):
        rep.errors.append(f'the root element\'s xml:id is "{root.get(XML_ID)}"; it must stay '
                          f'"{root_xml_id(entry_id)}"')
    elif root.get(XML_ID) in RESERVED_XML_IDS:
        rep.errors.append(f'the root element\'s xml:id "{root.get(XML_ID)}" is reserved by PreTeXt '
                          f'(it breaks the HTML build); use "{root_xml_id(entry_id)}"')
    if PLACEHOLDER in entry_xml:
        rep.errors.append("the placeholder paragraph is still there")
    marked = root.findall("author")
    if authors and not marked:
        rep.errors.append(f"the article has no <author>; the survey names {', '.join(authors)}. Mark the byline up as "
                          "<author>, one for each person, right after the title, and not as a paragraph")
    elif authors and len(marked) != len(authors):
        # A warning, not an error: the survey may be the one that is wrong.
        rep.warnings.append(f"{len(marked)} <author> in the article, but the survey names {len(authors)}: {', '.join(authors)}")
    bad = sorted({e.get(XML_ID) for e in root.iter() if e is not root and e.get(XML_ID)
                  and not e.get(XML_ID).startswith(entry_id + "-")})
    if bad:
        rep.errors.append(f"these xml:id values do not begin with \"{entry_id}-\": {', '.join(bad[:10])}")
    loose = loose_list_text(root)
    if loose:
        rep.errors.append(f"{len(loose)} list item(s) have text beside a paragraph or a nested list, which PreTeXt "
                          "drops, and the web build fails; put the text and the nested list together in one <p>, as "
                          f"<li><p>text <ul>...</ul></p></li>: {'; '.join(t[:40] for t in loose[:10])}")
    unpaired = unpaired_delimiters(root)
    if unpaired:
        rep.errors.append(f"{len(unpaired)} formula(s) have a \\left without its \\right, or the reverse, which stops "
                          "the book's PDF; if the page prints only one delimiter, keep it so with \\biggl( or "
                          f"\\biggr), which need no partner: {'; '.join(t[:80] for t in unpaired[:10])}")
    wide = wide_sidebysides(root)
    if wide:
        rep.errors.append(f"{len(wide)} <sidebyside>(s) are wider than the page, which stops the build: {'; '.join(wide[:10])}; "
                          "make the widths (and margins) add up to 100% or less, keeping their proportions")
    joined = run_together(root, macro_lines(new_main))
    if joined:
        rep.errors.append("these commands do not exist, because the letter after them needs a space before it "
                          f"(\\cdot PQ, not \\cdotPQ), and they stop the book's PDF: {', '.join(joined[:10])}")
    marks = marks_in_text(root)
    if marks:
        rep.errors.append(f"{len(marks)} formula(s) have the alignment mark \\amp inside \\text, which stops the book's "
                          f"PDF; a printed ampersand is \\&amp; there: {'; '.join(x[:80] for x in marks[:10])}")
    if without_macros(new_main) != without_macros(base_main):
        rep.errors.append("source/main.ptx was changed outside docinfo/macros")
    removed = [l for l in macro_lines(base_main) if l not in macro_lines(new_main)]
    if removed:
        rep.errors.append(f"macros already in source/main.ptx were changed or removed: {removed[:3]}")
    clashes = freechecks.macro_clashes(macro_lines(new_main))
    if clashes:
        rep.errors.append("these macros are defined twice in source/main.ptx with different bodies: "
                          + ", ".join("\\" + c for c in clashes)
                          + "; use the definition that is already there, or a new name")
    rep.facts["macros_added"] = list(dict.fromkeys(l for l in macro_lines(new_main) if l not in macro_lines(base_main)))
    rep.facts["page_comments"] = len(re.findall(r"<!--\s*page\s", entry_xml))
    rep.facts["unreadable"] = len(re.findall(r"UNREADABLE", entry_xml))
    rep.facts["xref_todo"] = len(re.findall(r"<!--\s*XREF:", entry_xml))
    if rep.facts["page_comments"] < max(1, len(pages) - 1):
        rep.warnings.append(f"only {rep.facts['page_comments']} page comments for {len(pages)} PDF pages")
    # Checks that cost nothing (theon.freechecks): warnings here, and findings for the fixing
    # agent when the entry's pull request is finished.
    free = freechecks.all_findings(entry_xml, book_text=book_text, tsv_text=tsv_text, pages=pages,
                                   conventions_md=conventions_md, reviews=reviews)
    rep.facts["free_checks"] = len(free)
    for f in free:
        where = f"PDF {f['pdf_page']}, " if f.get("pdf_page") else ""
        rep.warnings.append(f"{where}{f['where']}: {f['transcribed']} ({f['scan_shows']})")
    if tsv_text:
        cov = coverage(tsv_text, pages, entry_text(entry_xml), own_title=own_title, next_title=next_title, elsewhere=elsewhere)
        rep.facts["coverage"] = cov
        for e in cov["left_out"]:
            rep.warnings.append(f"left out as not part of this entry (check it against the scan): {e}")
        if cov["overall"] is not None and cov["overall"] < MIN_COVERAGE:
            rep.errors.append(f"only {cov['overall']:.0%} of the scan's prose words on these pages are in the "
                              f"transcription (want {MIN_COVERAGE:.0%}); low pages: "
                              + ", ".join(f"PDF {p} {c:.0%}" for p, c in cov["by_page"].items() if c < MIN_COVERAGE)
                              + ". If the missing words are printed on the entry's first or last page but belong to another part "
                                "of the book, do not add them: list them in left-out.yml (rule 1)")
        low = [p for p, c in cov["by_page"].items() if c < 0.8 and p not in cov["heading_not_found"]]
        if low:
            rep.warnings.append("pages where under 80% of the scan's prose words were found: "
                                + ", ".join(f"PDF {p}" for p in low))
    return rep


def _read(path: Path) -> str | None:
    return path.read_text(errors="replace") if path.exists() else None


def run_validation(cfg: Config, project: Path) -> tuple[bool, str]:
    res = subprocess.run(["bash", str(cfg.skill / "scripts" / "validate.sh"), str(project)],
                         capture_output=True, text=True)
    out = (res.stdout + res.stderr).strip()
    tags = [f"{path.relative_to(project)}:{line}: \\tag{{{label}}}: a \\tag's label is text, so this stops the "
            f"PDF; put its symbols in dollar signs, as in \\tag{{$\\dagger$}}"
            for path in sorted((project / "source").rglob("*.ptx"))
            for line, label in markup.tags_needing_math(path.read_text(errors="replace"))]
    return res.returncode == 0 and not tags, "\n".join([out, *tags]).strip()


# ---------------------------------------------------------------- the job

def _link_scan(scan_project: Path, work: Path) -> None:
    """Hard-link the scan's transcription files into the working copy (they are gitignored
    there); hard links, so the agent's sandbox sees ordinary files inside its folder."""
    src, dst = scan_project / "transcription", work / "transcription"
    dst.mkdir(parents=True, exist_ok=True)
    def link(a: Path, b: Path):
        if b.exists():
            if b.samefile(a):
                return
            b.unlink()      # left from a scan project that was made again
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


def _base_of(work: Path) -> str | None:
    f = work / ".theon-base"
    return f.read_text().strip() if f.exists() else None


def _extract(clone: Path, rev: str, dest: Path) -> None:
    archive = subprocess.run(["git", "-C", str(clone), "archive", rev], capture_output=True, check=True)
    subprocess.run(["tar", "-x", "-C", str(dest)], input=archive.stdout, check=True)


def _refresh(clone: Path, rev: str, work: Path, eid: str) -> None:
    """Replace the book's files in work with those at rev, keeping this entry's own work: its
    entry file, its transcription folder, its assets, and the macros it added to main.ptx."""
    fresh = work.parent / "book-fresh"
    if fresh.exists():
        shutil.rmtree(fresh)
    fresh.mkdir(parents=True)
    _extract(clone, rev, fresh)
    keep = [Path("source/entries") / f"{eid}.ptx", Path("transcription/entries") / eid]
    keep += [p.relative_to(work) for p in (work / "assets").glob(f"{eid}-*")] if (work / "assets").exists() else []
    for rel in keep:
        src = work / rel
        if not src.exists():
            continue
        dst = fresh / rel
        if dst.is_dir():
            shutil.rmtree(dst)
        dst.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dst))
    old_main = (work / "source" / "main.ptx").read_text()
    new_main = fresh / "source" / "main.ptx"
    new_main.write_text(add_macros(new_main.read_text(), macro_lines(old_main)))
    shutil.rmtree(work)
    fresh.rename(work)


def _set_aside(jobroot: Path, work: Path, eid: str, base_main: str, base_entry: str,
               runs_file: Path) -> Path:
    """Move an earlier run's entry files, figures and run records to jobroot/earlier-<time>/,
    and put the entry and main.ptx back as the book has them.  The job's own job.yml stays."""
    aside = jobroot / f"earlier-{_now().replace(':', '')}"
    aside.mkdir(parents=True, exist_ok=True)
    jobdir = work / "transcription" / "entries" / eid
    for p in sorted(jobdir.iterdir()) if jobdir.exists() else []:
        if p.name != "job.yml":
            shutil.move(str(p), str(aside / p.name))
    (jobdir / "zoom").mkdir(parents=True, exist_ok=True)
    for p in sorted((work / "assets").glob(f"{eid}-*")):
        shutil.move(str(p), str(aside / p.name))
    entry_path = work / "source" / "entries" / f"{eid}.ptx"
    if entry_path.exists():
        shutil.copy2(entry_path, aside / entry_path.name)
    entry_path.write_text(base_entry)
    (work / "source" / "main.ptx").write_text(base_main)
    if runs_file.exists():
        shutil.move(str(runs_file), str(aside / runs_file.name))
    return aside


def _git(d: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(d), *args], capture_output=True, text=True, check=True).stdout


READ_BY_ZOOM = """- The 150-dpi page images are in `transcription/pages/`. Look at each page once for its
  layout, then work from zooms: `./scan zoom N LEFT TOP WIDTH HEIGHT NAME`, with the box in
  the page image's pixels. Zoom into a paragraph or a display, not a whole page; a zoom is
  kept under 1300 px, so a big box gets no more detail than the page image. Keep track of
  what you have already settled instead of opening the same image again.
"""

READ_BY_CLOSEUP = """- Every page of your entry is ready at double size in
  `transcription/entries/ENTRY/closeups/`: `NNN-1.png` is the top of PDF page NNN,
  `NNN-2.png` the part below it (the parts overlap by a line or two). Read the mathematics
  from these; they show sub- and superscripts and look-alike glyphs at the size a zoom
  would. Open them a few pages at a time, **several images in one message**, since every
  separate request costs a turn over everything you have read so far. Do not open the
  150-dpi images in `transcription/pages/` as well.
- `./scan zoom N LEFT TOP WIDTH HEIGHT NAME` (box in pixels of the 150-dpi page image, at
  most 1300 px) is for the few places a close-up still leaves in doubt: a worn glyph, a
  small index, a look-alike pair the conventions tell you to compare. A box in a close-up
  is at half its coordinates on the page image, plus the part's offset, so take the
  position from `./scan lines N` or estimate it generously. Ask for several zooms in one
  message, then read them in one message.
"""

READ_WITH_GLYPHS = """- **The glyph reference.** `transcription/entries/ENTRY/glyphs.png` shows this book's
  look-alike glyphs (a and α, the relation signs) cut from the scan, each with its reading
  and the rule that tells them apart. Open it first, in the same message as your first
  close-ups. A close-up alone is not enough for these glyphs: on a first look one shape is
  easily taken for the other, and the mistake then repeats down the page. So on every page
  that prints a letter or sign from the reference, before you write any of them, zoom into
  one or two lines of that page that contain it (`--dpi 600`, a box a line or two tall;
  several zooms in one message) and hold the shapes beside the reference. Within one page
  the same shape is the same glyph; a different page is settled again, since a chapter
  may use a in one section and α in the next. Say in your notes which line settled each
  page.
"""


def prompt_text(entry_id: str, closeups: bool = False, glyphs: bool = False) -> str:
    text = resources.files("theon").joinpath("prompts/entry.md").read_text()
    reading = (READ_BY_CLOSEUP + (READ_WITH_GLYPHS if glyphs else "")) if closeups else READ_BY_ZOOM
    return text.replace("READING\n", reading).replace("ENTRY", entry_id)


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
    authors = [str(a) for a in se.get("authors") or []] if se.get("kind") == "article" else []
    log(f"entry {eid}: {se.get('title')} (printed {se.get('pages')}, PDF {first}-{last}), in {repo}")

    # The scan, laid out once per volume and shared by its entries.
    log(f"scan: {job.scan.provider} {job.scan.provider_id}")
    pdf = fetch.get(cfg, job.scan)
    skill.ensure(cfg, update_pretext=False)
    scan_project = cfg.work / "books" / job.book_id / "scan"
    survey_job.prepare(cfg, job, pdf, model or f"{cfg.agent}-default", project=scan_project)

    # The working copy: the book at the base revision, plus the scan's files beside it.
    work = cfg.work / job.slug / "book"
    base_sha = subprocess.run(["git", "-C", str(clone), "rev-parse", rev], capture_output=True, text=True,
                              check=True).stdout.strip()
    if not (work / "source" / "main.ptx").exists():
        work.mkdir(parents=True, exist_ok=True)
        _extract(clone, rev, work)
    elif _base_of(work) != base_sha:
        # An earlier attempt's copy of the book: bring everything but this entry's own work up
        # to the book's main as it is now (a fix on main since then would otherwise be missed).
        log(f"working copy from {(_base_of(work) or 'an unknown revision')[:7]}; refreshing to {base_sha[:7]}")
        _refresh(clone, rev, work, eid)
    (work / ".theon-base").write_text(base_sha + "\n")
    _link_scan(scan_project, work)
    jobdir = work / "transcription" / "entries" / eid
    py = skill.python(cfg)
    validate = f"bash {cfg.skill}/scripts/validate.sh"

    def install_scan(before_validating: str = "") -> str:
        return tools.install_scan(work, py, cfg.skill, pdf="transcription/original.pdf",
                                  text="transcription/original.txt",
                                  zoom_dir=f"transcription/entries/{eid}/zoom",
                                  assets=f"assets/{eid}", validate=f"{before_validating}{validate} .")
    scan_cmd = install_scan()
    closeups = glyphs = 0
    if cfg.closeups:
        closeups = tools.closeups(work, py, first, last, f"transcription/entries/{eid}/closeups")
        log(f"close-ups: {closeups} image(s) of PDF {first}-{last} at double size")
        # The book's look-alike glyphs beside their readings, from the survey's census, when
        # it recorded where each rule was read.
        glyphs = tools.glyph_sheet(py, work / "transcription" / "original.pdf", f"{job.title}: glyph reference",
                                   json.loads(json.dumps(survey.get("conventions") or [], default=list)),
                                   jobdir / "glyphs.png")
        log(f"glyph reference: {glyphs} place(s) from the scan" if glyphs else
            "glyph reference: none (the survey's census records no crops)")
    neighbour = lambda e: e and {"id": str(e["id"]), "title": str(e.get("title")), "pdf_pages": str(e.get("pdf_pages"))}
    job_file = {
        "job_id": job.job_id, "book_id": job.book_id, "book_title": job.title, "language": job.language,
        "entry": {"id": eid, "kind": str(se.get("kind")), "number": str(se.get("number") or ""),
                  "title": str(se.get("title")), "authors": authors, "printed_pages": str(se.get("pages") or ""),
                  "pdf_pages": f"{first}-{last}", "file": f"source/entries/{eid}.ptx", "root_element": element},
        "entry_before": neighbour(entries[idx - 1] if idx > 0 else None),
        "entry_after": neighbour(entries[idx + 1] if idx + 1 < len(entries) else None),
        "skill": str(cfg.skill),
        "commands": {
            "pagetext": "./scan pagetext FIRST [LAST] [library]   (OCR text of PDF pages, each headed; "
                        "library: the text the scan came with)",
            "zoom": f"./scan zoom N LEFT TOP WIDTH HEIGHT NAME [--dpi D]   "
                    f"(writes transcription/entries/{eid}/zoom/NAME.png, at most 1300 px)",
            "lines": "./scan lines N",
            "fonts": "./scan fonts N",
            "crop": f"./scan crop N X Y WIDTH HEIGHT K   (writes assets/{eid}-figure-K.pdf and .svg)",
            "validate": "./scan validate",
        },
    }

    def set_window(window: dict | None) -> None:
        """job.yml, with the pages and joins of one part of a long entry."""
        (jobdir / "job.yml").write_text(json.dumps({**job_file, **({"window": window} if window else {})},
                                                   indent=2, ensure_ascii=False) + "\n")
    set_window(None)

    entry_path = work / "source" / "entries" / f"{eid}.ptx"
    if root_xml_id(eid) != eid and f'xml:id="{eid}"' in base_entry:
        # A skeleton seeded before the catalog knew the id was reserved: rename its root.
        base_entry = base_entry.replace(f'xml:id="{eid}"', f'xml:id="{root_xml_id(eid)}"', 1)
        if f'xml:id="{eid}"' in entry_path.read_text():
            entry_path.write_text(entry_path.read_text().replace(
                f'xml:id="{eid}"', f'xml:id="{root_xml_id(eid)}"', 1))
    tsv = work / "transcription" / "original-ocr.tsv"
    tsv_text = tsv.read_text(errors="replace") if tsv.exists() else None
    pages = range(first, last + 1)
    # A page shared with a neighbour is scored only for this entry's part of it.
    before = entries[idx - 1] if idx > 0 else None
    after = entries[idx + 1] if idx + 1 < len(entries) else None
    shares_first = bool(before and before.get("pdf_pages") and pdf_range(before["pdf_pages"])[1] == first)
    shares_last = bool(after and after.get("pdf_pages") and pdf_range(after["pdf_pages"])[0] == last)
    own_title = str(se.get("title")) if shares_first else None
    next_title = str(after.get("title")) if shares_last and after else None

    reviews = other_reviews(work, eid)

    def check() -> EntryReport:
        rep = check_entry(eid, element, entry_path.read_text(), base_main,
                          (work / "source" / "main.ptx").read_text(), tsv_text, pages,
                          own_title=own_title, next_title=next_title,
                          elsewhere=left_out(_read(jobdir / "left-out.yml")),
                          book_text=_read(work / "transcription" / "original.txt"),
                          conventions_md=_read(work / "transcription" / "conventions.md"),
                          authors=authors, reviews=reviews)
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
    plan = windows.plan(first, last, cfg.window_pages)
    progress = jobdir / "parts" / "progress.json"
    if progress.exists() and json.loads(progress.read_text())["plan"] != [list(w) for w in plan]:
        progress.unlink()                 # another window size, or none: the parts do not fit
    light = None if dry_run else models.too_light(results, transcribing=bool(cfg.transcriber))
    if light:
        log(f"an earlier run here used {light}, which may not write entries: transcribing afresh")
    elif progress.exists():
        pass                              # a long entry cut short: run_windows carries on
    elif results and PLACEHOLDER not in entry_path.read_text():
        report = check()
        if report.ok:
            log("using the transcription from an earlier run, which passes the checks")
            attempts = ()
    if attempts and results and (light or not progress.exists()):
        # An earlier run's work that does not pass (or is a light model's): start again from the book as it was, so
        # the agent does not inherit its files and the pull request counts only this run's.
        aside = _set_aside(cfg.work / job.slug, work, eid, base_main, base_entry, runs_file)
        why = "a lighter model wrote it" if light else "it does not pass the checks" if report else "it was not finished"
        log(f"an earlier run's work is not used, since {why}; set aside in {aside}")
        results, report = [], None
    instructions = prompt_text(eid, bool(closeups), bool(glyphs))

    def session(told: str, tag: str, writable: list[str], commands: list[str]) -> agent.AgentResult:
        logfile = cfg.logs / f"{_now().replace(':', '')}-{job.slug}-entry-{tag}.jsonl"
        log(f"agent: {tag}, log {logfile}")
        res = agent.run(told, work, logfile, readable=[cfg.skill], writable=writable, commands=commands,
                        model=cfg.transcriber or model, max_usd=max_usd, backend=cfg.agent,
                        floor=not dry_run and ("transcribing" if cfg.transcriber else True))
        if pacer is not None:
            from theon.pacer import readings_from_event
            pacer.record([r for e in res.rate_limit_events or [] for r in readings_from_event(e, e["observed_at"])])
        results.append({**dataclasses.asdict(res), "log": str(res.log), "finished": _now()})
        runs_file.write_text(json.dumps(results, indent=2))
        log(f"agent: ok={res.ok} turns={res.turns} {res.seconds}s " + (f"cost=${res.cost_usd}" if res.cost_usd is not None else f"tokens={res.usage}"))
        return res

    joins: list[str] = []
    if attempts and len(plan) > 1:
        log(f"{last - first + 1} pages: in {len(plan)} parts of about {cfg.window_pages}")
        # Only ./scan: validating by hand would check the entry before its parts are joined.
        install_scan(f"{shlex.quote(sys.executable)} -m theon.windows {eid} && ")
        ocr = _read(work / "transcription" / "original.txt")
        joined, joins = run_windows(cfg, job, work, plan, lambda told, tag, writable: session(told, tag, writable, [scan_cmd]),
                                    instructions=instructions, set_window=set_window,
                                    page_texts=ocr.split("\f") if ocr else None, progress=progress, log=log)
        install_scan()
        if not joined:
            return Outcome(False, f"{eid} is not finished:\n" + "\n".join(f"- {e}" for e in joins))
        report = check()
        # What the checks of the whole entry still find goes to one session, as a second attempt.
        attempts = () if report.ok else (2,)
    for attempt in attempts:
        if attempt == 2:
            assert report is not None
            instructions = (prompt_text(eid, bool(closeups), bool(glyphs)) + "\n\n## Your first transcription failed these checks\n\n"
                            + "\n".join(f"- {e}" for e in report.errors)
                            + f"\n\nYour work so far is in source/entries/{eid}.ptx. Correct it; keep what is right.")
        res = session(instructions, str(attempt), [f"source/entries/{eid}.ptx", "source/main.ptx", f"assets/{eid}-*",
                                                   f"transcription/entries/{eid}/**"], [scan_cmd, validate])
        report = check()
        if report.ok or not res.ok:
            break
        if PLACEHOLDER in entry_path.read_text():
            # Nothing written: the agent gave up.  A retry with the same blocker would only
            # spend the volunteer's usage again; say what the agent said instead.
            results[-1]["gave_up"] = True
            runs_file.write_text(json.dumps(results, indent=2))
            return Outcome(False, f"{eid}: the agent wrote nothing and stopped; it said:\n"
                                  + (res.text or "(nothing)")[-2000:], report=report)
    assert report is not None
    if not report.ok:
        return Outcome(False, f"{eid} failed its checks:\n" + "\n".join(f"- {e}" for e in report.errors),
                       report=report)

    if len(plan) > 1 and joins:
        report.warnings += joins

    # What goes into the pull request: the entry, added macros, figures, working papers.
    files: dict[str, str | bytes] = {f"source/entries/{eid}.ptx": entry_path.read_text()}
    for p in sorted((work / "assets").glob(f"{eid}-figure-*")):
        if p.suffix.lower() in (".pdf", ".svg", ".png", ".jpg"):     # crops of the public-domain scan
            files[f"assets/{p.name}"] = p.read_bytes()
    if fetch.images_stay_here(cfg, job.scan):
        files.update(tools.stand_ins(skill.python(cfg), work / "assets", f"{eid}-figure-", cfg.work / job.slug / "stand-ins"))
    for name, data in files.items():
        if name.endswith(".svg") and isinstance(data, bytes):
            files[name] = short_lines(data)
    for name in ("manifest.md", "notes.md", "left-out.yml"):
        if (jobdir / name).exists():
            files[f"transcription/entries/{eid}/{name}"] = (jobdir / name).read_text()
    spent = [r.get("cost_usd") for r in results if r.get("cost_usd") is not None]
    last_run = results[-1] if results else {}
    made = {"worker": f"porism-worker {__version__}", "skill": f"scan-to-pretext {skill.commit(cfg)}",
            "agent": agent.label(last_run), "model": models.used(results),
            "agent_runs": len(results), "cost_usd": round(sum(spent), 2) if spent else None, "tokens": agent.tokens(results),
            "minutes": round(sum(r.get("seconds") or 0 for r in results) / 60, 1)}
    links = ScanLinks.for_scan(job.scan.provider, job.scan.provider_id, survey.get("pdf_pages"),
                               job.scan.inserted)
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


def run_windows(cfg: Config, job: Job, work: Path, plan: list[tuple[int, int]], session, *, instructions: str,
                set_window, page_texts: list[str] | None, progress: Path, log=print) -> tuple[bool, list[str]]:
    """Transcribe the entry part by part (theon/windows.py) and join the parts into its file.
    `session(instructions, tag, writable)` runs one agent; `set_window(state)` puts the part's
    window into job.yml.  `progress` keeps the finished parts, so that a job cut short carries
    on where it stopped.  Returns (joined, what a reviewer should look at first at the joins),
    or (False, the errors)."""
    eid = job.entry_id
    assert eid
    base = f"transcription/entries/{eid}"
    done = json.loads(progress.read_text()) if progress.exists() else {}
    parts: list[str] = done.get("parts", [])
    doubts: list[str] = done.get("doubts", [])
    if parts:
        log(f"parts 1-{len(parts)} of {len(plan)} are there from an earlier run")
    for k in range(len(parts) + 1, len(plan) + 1):
        for i, text in enumerate(parts, 1):
            windows.part_path(work, eid, i).write_text(text)
        mine = windows.part_path(work, eid, k)
        mine.parent.mkdir(parents=True, exist_ok=True)
        mine.unlink(missing_ok=True)
        set_window(windows.state(parts, plan, k))
        figures = [int(m.group(1)) for p in (work / "assets").glob(f"{eid}-figure-*")
                   if (m := re.search(r"-figure-(\d+)\.", p.name))]
        told = instructions + windows.prompt_text(eid, plan, k, max(figures, default=0) + 1)
        writable = [f"{base}/parts/part-{k}.ptx", f"{base}/notes-{k}.md", f"{base}/manifest-{k}.md", f"{base}/zoom/**",
                    f"source/entries/{eid}.ptx", "source/main.ptx", f"assets/{eid}-*"]
        rep = windows.PartReport()
        for attempt in (1, 2):
            again = "" if attempt == 1 else (
                "\n\n## Your part did not pass these checks\n\n" + "\n".join(f"- {e}" for e in rep.errors + rep.doubts)
                + f"\n\nIt is in {base}/parts/part-{k}.ptx. Correct it there; keep what is right.")
            log(f"part {k} of {len(plan)}: PDF {plan[k - 1][0]}-{plan[k - 1][1]}")
            res = session(told + again, f"part{k}-{attempt}", writable)
            if not mine.exists():
                return False, [f"part {k}: the agent wrote nothing and stopped; it said: {(res.text or '(nothing)')[-2000:]}"]
            if not res.ok:
                return False, [f"part {k}: the agent's run did not finish"]
            rep = windows.check_part([*parts, mine.read_text()], plan, page_texts)
            if rep.clean:
                break
            log(f"part {k}: " + "; ".join(rep.errors + rep.doubts))
        if rep.errors:
            return False, [f"part {k}: {e}" for e in rep.errors]
        doubts += [f"join before PDF {plan[k - 1][0]}: {d}" for d in rep.doubts]
        parts.append(mine.read_text())
        progress.write_text(json.dumps({"plan": plan, "parts": parts, "doubts": doubts}))
    text = windows.join(parts)
    # References to a later part were left as comments: their targets are all there now.
    from theon import xrefs
    linked = xrefs.link({eid: text}, within=True)
    if linked.links:
        log(f"{len(linked.links)} reference(s) between the parts are now links")
    (work / "source" / "entries" / f"{eid}.ptx").write_text(linked.texts[eid])
    for name in ("manifest", "notes"):
        got = [(k, work / base / f"{name}-{k}.md") for k in range(1, len(plan) + 1)]
        (work / base / f"{name}.md").write_text("\n\n".join(
            f"## Part {k}: PDF {plan[k - 1][0]}-{plan[k - 1][1]}\n\n{p.read_text().strip()}" for k, p in got if p.exists()) + "\n")
    set_window(None)
    progress.unlink(missing_ok=True)
    return True, doubts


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
