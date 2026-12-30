"""Checks on a survey before anything goes to the catalog.

Errors stop the job: the survey goes back to the agent once, then is released.  Warnings
go into the pull request for the reviewer to look at first.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

ID = re.compile(r"^[a-z0-9]+(-[a-z0-9]+)*$")
KINDS = {"chapter", "article", "part", "appendix", "front-matter"}
# A printed page is arabic or roman; one the page does not print but its place implies is
# bracketed, as bibliographers do: [v], [v]-[viii].
PAGE = r"\[?[0-9ivxlcdm]+\]?"
RANGE = re.compile(rf"^\s*({PAGE})\s*[-–]\s*({PAGE})\s*$", re.I)
SINGLE = re.compile(rf"^\s*({PAGE})\s*$", re.I)
ROMAN = {"i": 1, "v": 5, "x": 10, "l": 50, "c": 100, "d": 500, "m": 1000}


@dataclass
class Report:
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    facts: dict = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return not self.errors


def roman_to_int(s: str) -> int:
    total, prev = 0, 0
    for ch in reversed(s.lower()):
        v = ROMAN[ch]
        total = total - v if v < prev else total + v
        prev = max(prev, v)
    return total


def int_to_roman(n: int) -> str:
    out = ""
    for v, s in ((1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"),
                 (50, "l"), (40, "xl"), (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")):
        while n >= v:
            out, n = out + s, n - v
    return out


def parse_range(s) -> tuple[str, str] | None:
    m = RANGE.match(str(s))
    if m:
        return m.group(1), m.group(2)
    m = SINGLE.match(str(s))
    if m:
        return m.group(1), m.group(1)
    return None


def page_range(s) -> str | None:
    """A printed page range as the catalog's schema takes it ("1-55", "[v]-[viii]", "xv"),
    or None for anything that is not one ("unnumbered")."""
    pr = parse_range(s)
    if pr is None:
        return None
    return pr[0] if pr[0] == pr[1] else f"{pr[0]}-{pr[1]}"


def printed_number(page_map: list[dict], pdf_page: int) -> str | None:
    """The number the map gives a PDF page; None for a page without one, and for a segment
    whose first number can't be read (`check_survey` reports those)."""
    for seg in page_map:
        if seg["pdf_first"] <= pdf_page <= seg["pdf_last"]:
            off = pdf_page - seg["pdf_first"]
            if seg.get("style") == "none":
                return None
            try:
                first = str(seg["printed_first"]).strip("[]")
                if seg.get("style", "arabic") == "roman":
                    n = int_to_roman(roman_to_int(first) + off)
                else:
                    n = str(int(first) + off)
            except (KeyError, ValueError):
                return None
            return f"[{n}]" if seg.get("inferred") else n
    return None


def _norm(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", s.lower()).strip()


def title_on_page(title: str, page_text: str) -> float:
    """How well the title matches the best stretch of the page's first lines (0 to 1)."""
    t = _norm(title)
    if not t:
        return 1.0
    head = _norm(" ".join(page_text.splitlines()[:25]))
    if t in head:
        return 1.0
    n = len(t)
    best = 0.0
    for i in range(0, max(1, len(head) - n + 1), 3):
        best = max(best, SequenceMatcher(None, t, head[i:i + n]).ratio())
    return best


def number_on_page(num: str, page_text: str) -> bool:
    lines = [l for l in page_text.splitlines() if l.strip()]
    edge = " ".join(lines[:3] + lines[-3:]).lower()
    return re.search(rf"(?<![0-9a-z]){re.escape(num.lower())}(?![0-9a-z])", edge) is not None


def check_survey(s: dict, pdf_pages: int, page_texts: list[str] | None = None,
                 existing_ids: set[str] | None = None, library_texts: list[str] | None = None) -> Report:
    r = Report()
    if not isinstance(s, dict):
        r.errors.append("survey.yml is not a mapping")
        return r
    if s.get("pdf_pages") != pdf_pages:
        r.errors.append(f"pdf_pages is {s.get('pdf_pages')}, the scan has {pdf_pages}")

    page_map = s.get("page_map") or []
    covered: dict[int, int] = {}
    for i, seg in enumerate(page_map):
        try:
            a, b = int(seg["pdf_first"]), int(seg["pdf_last"])
            style = seg.get("style", "arabic")
            first = "" if style == "none" else str(seg["printed_first"]).strip("[]")
        except (KeyError, TypeError, ValueError):
            r.errors.append(f"page_map[{i}] needs pdf_first, pdf_last, printed_first")
            continue
        if style not in ("arabic", "roman", "none"):
            r.errors.append(f"page_map[{i}]: style {style!r} is not arabic, roman or none (pages without a number)")
        if style == "arabic" and not first.isdigit():
            r.errors.append(f"page_map[{i}]: printed_first {first!r} is not arabic")
        if style == "roman" and not re.fullmatch(r"[ivxlcdm]+", first, re.I):
            r.errors.append(f"page_map[{i}]: printed_first {first!r} is not roman")
        if not (1 <= a <= b <= pdf_pages):
            r.errors.append(f"page_map[{i}]: {a}-{b} is outside 1-{pdf_pages}")
        for p in range(a, b + 1):
            if p in covered:
                r.errors.append(f"page_map: PDF page {p} is in two segments")
                break
            covered[p] = i
    if not page_map:
        r.errors.append("page_map is empty")

    contents = s.get("contents") or []
    if not contents:
        r.errors.append("contents is empty")
    seen: set[str] = set()
    spans: list[tuple[int, int, str, str]] = []
    for i, e in enumerate(contents):
        eid = str(e.get("id", ""))
        where = f"contents[{i}] ({eid or 'no id'})"
        if not ID.match(eid):
            r.errors.append(f"{where}: id must be lowercase words and digits joined by hyphens")
        if eid in seen:
            r.errors.append(f"{where}: id used twice")
        seen.add(eid)
        if e.get("kind") not in KINDS:
            r.errors.append(f"{where}: kind {e.get('kind')!r}")
        if not str(e.get("title", "")).strip():
            r.errors.append(f"{where}: no title")
        if e.get("kind") == "article" and not e.get("authors"):
            r.warnings.append(f"{where}: an article with no authors")
        pr = parse_range(e.get("pdf_pages", ""))
        if not pr or not pr[0].isdigit() or not pr[1].isdigit():
            r.errors.append(f"{where}: pdf_pages {e.get('pdf_pages')!r} is not a range of PDF pages")
            continue
        a, b = int(pr[0]), int(pr[1])
        if not (1 <= a <= b <= pdf_pages):
            r.errors.append(f"{where}: pdf_pages {a}-{b} is outside 1-{pdf_pages}")
            continue
        spans.append((a, b, eid, e.get("kind")))
        printed = parse_range(e.get("pages", ""))
        if printed is None:
            r.warnings.append(f"{where}: no printed page range")
        elif page_map:
            got_a, got_b = printed_number(page_map, a), printed_number(page_map, b)
            if got_a is not None and got_a.lower() != printed[0].lower():
                r.errors.append(f"{where}: starts on PDF page {a}, which the page map numbers {got_a}, "
                                f"but pages says {printed[0]}")
            if got_b is not None and got_b.lower() != printed[1].lower():
                r.errors.append(f"{where}: ends on PDF page {b}, which the page map numbers {got_b}, "
                                f"but pages says {printed[1]}")
        if page_texts and a <= len(page_texts):
            score = title_on_page(str(e.get("title", "")), page_texts[a - 1])
            if score < 0.7:
                r.warnings.append(f"{where}: its title is not found near the top of PDF page {a} "
                                  f"in the OCR text (match {score:.2f}); check the start page")

    # Entries other than parts follow one another; a shared boundary page is allowed.
    flat = sorted((sp for sp in spans if sp[3] != "part"), key=lambda sp: sp[0])
    for prev, cur in zip(flat, flat[1:]):
        if cur[0] < prev[1]:
            r.errors.append(f"{cur[2]} (PDF {cur[0]}-{cur[1]}) overlaps {prev[2]} (PDF {prev[0]}-{prev[1]})")
        elif cur[0] > prev[1] + 1:
            r.warnings.append(f"PDF pages {prev[1] + 1}-{cur[0] - 1} between {prev[2]} and {cur[2]} "
                              f"belong to no entry")
    # PreTeXt: a part holds chapters and nothing else, and once a book has parts every chapter
    # is in one.  A part gets no file and no job, so its own opening pages need a chapter entry.
    if any(isinstance(e, dict) and e.get("kind") == "part" for e in contents):
        part = None
        filled = True
        for e in contents:
            if e.get("kind") == "part":
                if not filled:
                    r.errors.append(f"part {part} has no chapter before the next part: PreTeXt parts do not nest")
                part, filled = e.get("id"), False
            elif e.get("kind") in ("chapter", "article"):
                if part is None:
                    r.errors.append(f"{e.get('id')}: a chapter before the first part; in a book with parts "
                                    f"every chapter is in one")
                    part = ""
                filled = True
        if not filled:
            r.errors.append(f"part {part} has no chapter after it")

    if spans and [sp[2] for sp in spans] != [sp[2] for sp in sorted(spans, key=lambda sp: (sp[0], sp[3] != 'part'))]:
        r.warnings.append("contents are not in page order")

    if existing_ids:
        missing = sorted(existing_ids - seen)
        if missing:
            r.warnings.append(f"entries already in the catalog but not in the survey: {', '.join(missing)}")

    # Spot check the page map against the numbers printed on the pages, in our OCR and in
    # the library's own text layer when there is one: a number found in either counts.
    layers = [l for l in (page_texts, library_texts) if l]
    if layers and page_map:
        last_page = min(pdf_pages, max(len(l) for l in layers))

        def found(num: str, p: int) -> bool:
            return any(p <= len(l) and number_on_page(num, l[p - 1]) for l in layers)

        def score(shift: int) -> tuple[int, int, list[int]]:
            tried = hit = 0
            misses: list[int] = []
            for p in range(1, last_page + 1):
                num = printed_number(page_map, p)
                if num is None or num.startswith("["):
                    continue                     # unprinted, or inferred: nothing to find
                q = p + shift
                if not 1 <= q <= last_page:
                    continue
                tried += 1
                if found(num, q):
                    hit += 1
                else:
                    misses.append(p)
            return tried, hit, misses

        tried, hit, misses = score(0)
        r.facts["page_numbers_found"] = f"{hit} of {tried}"
        # Page numbers are often missing on chapter openings and OCR misreads some, so
        # only a low rate means the map is wrong.
        if tried and hit / tried < 0.6:
            rate = hit / tried
            best = max(((sh, *score(sh)[:2]) for sh in range(-10, 11) if sh),
                       key=lambda t: t[2] / max(t[1], 1))
            shifted = bool(best[1]) and best[2] / best[1] > max(0.6, 1.5 * rate)
            listing = (f"Pages where the number was not found: {', '.join(map(str, misses[:25]))}"
                       f"{' ...' if len(misses) > 25 else ''}")
            if shifted:
                r.errors.append(f"the page map's numbers were found on only {hit} of {tried} pages, but "
                                f"shifted by {best[0]:+d} PDF page(s) on {best[2]} of {best[1]}: the map is "
                                f"probably off by {best[0]:+d}. {listing}")
            elif rate < 0.15:
                r.errors.append(f"the page map's numbers were found on only {hit} of {tried} pages, and no "
                                f"nearby shift does better; the map is probably wrong. {listing}")
            else:
                # Numbers in a typeface the OCR reads badly (old-style figures, "- 22 -"): too few
                # are read to confirm the map, but no other map fits better either.
                r.warnings.append(f"the page map's numbers were read on only {hit} of {tried} pages, and "
                                  f"no shifted map fits better; check a few against the page images")
                r.facts["page_numbers_not_found"] = misses[:40]
        elif misses:
            r.facts["page_numbers_not_found"] = misses[:40]

    conv = s.get("conventions")
    if conv is not None and not isinstance(conv, list):
        r.errors.append("conventions must be a list of glyph rules")
        conv = []
    no_crops: list[str] = []
    for i, c in enumerate(conv or []):
        if not (isinstance(c, dict) and str(c.get("glyphs", "")).strip() and str(c.get("rule", "")).strip()):
            r.errors.append(f"conventions[{i}] needs glyphs and rule")
            continue
        pages = c.get("reference_pdf_pages") or []
        if not isinstance(pages, list) or not all(isinstance(p, int) and 1 <= p <= pdf_pages for p in pages):
            r.errors.append(f"conventions[{i}] ({c.get('glyphs')}): reference_pdf_pages must be PDF pages")
        crops = c.get("crops") or []
        if not isinstance(crops, list) or not all(valid_crop(k, pdf_pages) for k in crops):
            r.errors.append(f"conventions[{i}] ({c.get('glyphs')}): each crop needs pdf_page and "
                            f"box [left, top, width, height] in pixels of the 150-dpi page image")
        elif not crops and c.get("settled") is not False:
            no_crops.append(str(c.get("glyphs")))
    if no_crops:
        r.warnings.append("glyph rules with no crops, so the glyph sheet cannot show them: " + "; ".join(no_crops))
    if not conv:
        r.warnings.append("no glyph census (conventions): entries may read look-alike glyphs differently")
    r.facts["conventions"] = len(conv or [])
    r.facts["conventions_unsettled"] = sum(1 for c in conv or [] if isinstance(c, dict) and c.get("settled") is False)

    # How the web edition is cut into pages: PreTeXt's chunking level, 1 = one page per
    # chapter (or article), 2 = one page per section. Chosen per book so pages are a
    # sensible length; the survey proposes it and the survey's reviewer confirms it.
    hc = s.get("html_chunking")
    suggested = suggest_chunking(contents)
    if hc is None:
        r.warnings.append(f"no html_chunking: the book will start with level {suggested} "
                          f"(median entry length); the reviewer should confirm it")
        r.facts["html_chunking"] = suggested
    elif not (isinstance(hc, dict) and hc.get("level") in (1, 2) and str(hc.get("reason", "")).strip()):
        r.errors.append("html_chunking needs level (1 = page per chapter, 2 = page per section) and a reason")
    else:
        r.facts["html_chunking"] = hc["level"]
        # With one page per chapter, a linked list of the chapter's sections can go under its
        # heading: in chapters with titled sections (titled, the default), in every chapter
        # (all), or nowhere (no).  Level 2 needs none: PreTeXt's chapter page is then a list.
        sl = hc.get("section_list")
        if sl is not None and sl not in SECTION_LISTS:
            r.errors.append(f"html_chunking section_list must be one of {', '.join(SECTION_LISTS)}, not {sl!r}")
        elif hc["level"] == 1:
            r.facts["section_list"] = sl or "titled"
        if hc["level"] != suggested:
            r.warnings.append(f"html_chunking level {hc['level']} differs from what the entry lengths suggest "
                              f"({suggested}); check the reason: {hc['reason']}")

    for f in s.get("figures") or []:
        if not (isinstance(f, dict) and isinstance(f.get("pdf_page"), int) and 1 <= f["pdf_page"] <= pdf_pages):
            r.errors.append(f"figure {f!r} needs a pdf_page within the scan")
    r.facts["entries"] = len(contents)
    r.facts["figures"] = len(s.get("figures") or [])
    r.facts["uncertain"] = len(s.get("uncertain") or [])
    return r


PROSE_WORD = re.compile(r"[^\W\d_]{4,}[.,;:]?")


def suggest_chunking(contents: list) -> int:
    """PreTeXt chunking level for the web edition from the entries' lengths: one page per
    chapter when the median chapter (or article) is short enough to read as one page, one
    page per section when chapters are long."""
    lengths = []
    for e in contents or []:
        if not isinstance(e, dict) or e.get("kind") not in ("chapter", "article", "appendix"):
            continue
        rng = parse_range(e.get("pdf_pages"))
        if rng and rng[0].isdigit() and rng[1].isdigit():
            lengths.append(int(rng[1]) - int(rng[0]) + 1)
    if not lengths:
        return 2
    lengths.sort()
    return 1 if lengths[len(lengths) // 2] <= CHAPTER_PAGE_MAX else 2


SECTION_LISTS = ("titled", "all", "no")
CHAPTER_PAGE_MAX = 20   # scan pages a chapter may have and still read well as one web page


def ocr_quality(tsv_text: str) -> dict:
    """How well the scan reads, judged on prose only.

    Mathematics and tables always read badly (a table of integrals has a median word
    confidence near 58 on a perfectly good scan), so the gate looks only at words of four
    or more letters, on pages with at least 20 of them.  A volume with fewer than 5 such
    pages cannot be judged this way and is passed, with a note."""
    import csv
    import io
    import statistics
    by_page: dict[int, list[float]] = {}
    for row in csv.DictReader(io.StringIO(tsv_text), delimiter="\t"):
        word = row.get("text") or ""
        if PROSE_WORD.fullmatch(word):
            try:
                by_page.setdefault(int(row["page"]), []).append(float(row["conf"]))
            except (KeyError, ValueError):
                continue
    pages = {p: statistics.mean(v) for p, v in by_page.items() if len(v) >= 20}
    if len(pages) < 5:
        return {"prose_pages": len(pages), "median_prose_confidence": None, "weak_pages": [],
                "note": "too little prose to judge the scan by OCR confidence"}
    return {"prose_pages": len(pages),
            "median_prose_confidence": round(statistics.median(pages.values()), 1),
            "weak_pages": sorted(p for p, c in pages.items() if c < 75)}


def valid_crop(c, pdf_pages: int) -> bool:
    """A place in the scan for the glyph sheet: a PDF page and a box as `./scan zoom` takes it."""
    if not isinstance(c, dict):
        return False
    page, box = c.get("pdf_page"), c.get("box")
    return (isinstance(page, int) and not isinstance(page, bool) and 1 <= page <= pdf_pages
            and isinstance(box, list) and len(box) == 4
            and all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in box)
            and box[0] >= 0 and box[1] >= 0 and box[2] > 0 and box[3] > 0)
