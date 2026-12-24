"""Transcribing a long entry in parts.

Every turn of an agent's session reads the whole session again, so a chapter's cost grows
faster than its length.  With THEON_WINDOW_PAGES=8 an entry much longer than that is cut into
windows of about 8 pages.  Each is transcribed by a fresh session that is given the last
paragraphs of the part before it, the elements still open there and the ids already used.

A part is plain text that carries on where the one before it ended, inside whatever elements
are open there; the entry is the parts set one after another.  Nothing is moved or rewritten
in the joining, so what can go wrong is at the joins: markup that does not fit, an id used
twice, a page skipped, a passage transcribed twice or by neither side.  `check_part` looks for
each of these, with no agent and no tokens.

    python -m theon.windows ENTRY       (in the working copy) joins the parts there are; the
                                        agent's `./scan validate` runs it before validating
"""
from __future__ import annotations

import re
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from theon.freechecks import PAGE_COMMENT, strip_tags
from theon.markup import ID_ATTR, Unbalanced, open_elements

# What may still be open where a part ends.  Everything smaller (a paragraph, a theorem, a
# list) is finished by the session that began it, even past its last page.
MAY_STAY_OPEN = {"chapter", "article", "appendix", "preface", "frontmatter", "backmatter", "section", "subsection",
                 "subsubsection", "paragraphs", "introduction", "conclusion", "exercises", "exercisegroup", "references",
                 "solutions", "glossary", "worksheet"}
TEXT_BEFORE = 2500      # characters of the part before that the next session is shown


def plan(first: int, last: int, size: int) -> list[tuple[int, int]]:
    """PDF pages first..last in windows of about `size` pages, as even as they come; one window
    when the entry is under one and a half times that."""
    pages = last - first + 1
    if size < 2 or pages < 1.5 * size:
        return [(first, last)]
    n = max(2, round(pages / size))
    cuts = [first + round(i * pages / n) for i in range(n + 1)]
    return [(a, b - 1) for a, b in zip(cuts, cuts[1:])]


def part_path(work: Path, eid: str, k: int) -> Path:
    return work / "transcription" / "entries" / eid / "parts" / f"part-{k}.ptx"


def read_parts(work: Path, eid: str) -> list[str]:
    """The parts there are, in order, up to the first that is missing."""
    out: list[str] = []
    while part_path(work, eid, len(out) + 1).exists():
        out.append(part_path(work, eid, len(out) + 1).read_text())
    return out


def join(parts: list[str]) -> str:
    """The parts set one after another, with what is still open at the end closed."""
    text = "\n".join(p.strip("\n") for p in parts) + "\n"
    return text + "".join(f"</{tag}>\n" for tag, _ in reversed(open_elements(text)))


def without_comments(text: str) -> str:
    return re.sub(r"<!--.*?-->", "", text, flags=re.S)


def ids(text: str) -> list[str]:
    return ID_ATTR.findall(without_comments(text))


def labelled_ids(text: str) -> list[str]:
    """Every xml:id with the original's label for it, as the next session is given them."""
    from theon.xrefs import ORIGINAL
    labels: dict[str, str] = {}
    for m in ORIGINAL.finditer(text):
        got = ID_ATTR.search(m.group(3))
        if got:
            labels[got.group(1)] = " ".join(m.group(1).split())[:60]
    return [f"{i} ({labels[i]})" if i in labels else i for i in ids(text)]


def pages_begun(text: str) -> list[int]:
    return [int(m.group(2)) for m in PAGE_COMMENT.finditer(text)]


def text_before(text: str, size: int = TEXT_BEFORE) -> str:
    """The end of what is written so far, from the start of a line."""
    if len(text) <= size:
        return text
    cut = text.find("\n", len(text) - size)
    return text[cut + 1:] if 0 <= cut < len(text) - 1 else text[-size:]


def state(parts: list[str], windows: list[tuple[int, int]], k: int) -> dict:
    """What session k (from 1) is told about the parts before its own."""
    before = "\n".join(p.strip("\n") for p in parts[:k - 1])
    a, b = windows[k - 1]
    return {"part": k, "of": len(windows), "pdf_pages": f"{a}-{b}",
            "open_elements": [f"{tag} {i}" if i else tag for tag, i in open_elements(before)],
            "pages_begun": pages_begun(before), "ids_used": labelled_ids(before),
            "text_before": text_before(before)}


def prompt_text(eid: str, windows: list[tuple[int, int]], k: int, next_figure: int) -> str:
    a, b = windows[k - 1]
    start = ("Your part begins the file: the XML declaration, any opening comments, the entry's root element as "
             f"`source/entries/{eid}.ptx` has it, its title and its text." if k == 1 else
             f"The part before yours ran to about the end of PDF {a - 1}, and may have finished a paragraph or a proof on "
             "your first page, or stopped a little before it: `window.text_before` says where.")
    end = ("Yours is the last part: go to the end of the entry, and close every element that is open, the root "
           "element last." if k == len(windows) else
           f"Finish whatever paragraph, statement, proof, list, exercise or display is under way at the foot of PDF {b}, "
           "reading on as far as that takes, and stop before the next one. Leave the root element open, and the "
           "division you stop in too, unless it ends there.")
    text = resources.files("theon").joinpath("prompts/entry-window.md").read_text()
    for word, value in (("PARTS", len(windows)), ("PART", k), ("FIRST-LAST", f"{a}-{b}"), ("START", start), ("END", end),
                        ("NEXTFIGURE", next_figure), ("ENTRY", eid)):
        text = re.sub(rf"\b{word}\b", lambda _: str(value), text)
    return text


# ---------------------------------------------------------------- the checks

@dataclass
class PartReport:
    errors: list[str] = field(default_factory=list)      # the parts cannot be joined like this
    doubts: list[str] = field(default_factory=list)      # worth one more look, then a reviewer's

    @property
    def clean(self) -> bool:
        return not self.errors and not self.doubts


def prose(text: str) -> list[str]:
    """The words of four letters or more, in order, without the mathematics."""
    return [w.lower() for w in re.findall(r"[^\W\d_]{4,}", text)]


REPEAT = 8          # words in a row found on both sides of a join: transcribed twice
MISSING = 10        # prose words in a row of the scan found on neither side: left out


def repeated(before: str, part: str) -> str | None:
    """A run of words at the start of a part that the part before it already has at its end."""
    end, start = prose(strip_tags(before))[-250:], prose(strip_tags(part))[:80]
    have = {tuple(end[i:i + REPEAT]) for i in range(len(end) - REPEAT + 1)}
    for i in range(len(start) - REPEAT + 1):
        if tuple(start[i:i + REPEAT]) in have:
            return " ".join(start[i:i + REPEAT])
    return None


def left_out(page_text: str, transcribed: str) -> str | None:
    """The longest passage of a page of the scan's text that the transcription does not have, if
    it is long enough to be more than the OCR's own mistakes.  Pairs of neighbouring words are
    looked up, so that a footnote's different place in the two texts does not matter."""
    ocr, ours = prose(page_text), prose(strip_tags(transcribed))
    pairs, words = set(zip(ours, ours[1:])), set(ours)
    best: list[str] = []
    run: list[str] = []
    found = 0
    for a, b in zip(ocr, ocr[1:]):
        if (a, b) in pairs:
            found += 1
            if found >= 2:                    # two known pairs in a row end the passage
                run, found = [], 0
            continue
        found = 0
        run.append(a)
        if len(run) > len(best):
            best = list(run)
    # A page of misread mathematics is no passage: its "words" repeat, or are in no vocabulary.
    known = sum(1 for w in best if w in words)
    enough = len(best) >= MISSING and len(set(best)) >= 0.7 * len(best) and known >= 0.3 * len(best)
    return " ".join(best) if enough else None


def check_part(parts: list[str], windows: list[tuple[int, int]], page_texts: list[str] | None = None,
               *, eid: str = "") -> PartReport:
    """The last of `parts`, against the ones before it and the scan."""
    rep = PartReport()
    k = len(parts)
    last = k == len(windows)
    before = "\n".join(p.strip("\n") for p in parts[:-1])
    part = parts[-1]
    a, b = windows[k - 1]
    if not strip_tags(part).strip():
        rep.errors.append(f"part {k} has no text")
        return rep
    whole = (before + "\n" if before else "") + part
    try:
        still = [tag for tag, _ in open_elements(whole)]
    except Unbalanced as e:
        # The agent sees its own file: count the line there.
        m = re.match(r"line (\d+): (.*)", str(e))
        line = int(m.group(1)) - (before.count("\n") + 1 if before else 0) if m else 0
        rep.errors.append(f"the markup does not fit the part before it: line {line}: {m.group(2) if m else e}")
        return rep
    if last and still:
        rep.errors.append(f"the last part leaves <{'>, <'.join(still)}> open")
    small = [t for t in still if t not in MAY_STAY_OPEN]
    if not last and small:
        rep.errors.append(f"part {k} stops inside <{small[0]}>; finish it, reading on past PDF {b} if need be")
    if not last and not still:
        rep.errors.append(f"part {k} closes the root element, and {len(windows) - k} part(s) are still to come")
    try:
        ET.fromstring(join(parts).encode())
    except ET.ParseError as e:
        rep.errors.append(f"the parts joined are not well-formed XML: {e}")
    seen: set[str] = set(ids(before))
    twice = []
    for i in ids(part):
        if i in seen:
            twice.append(i)
        seen.add(i)
    if twice:
        rep.errors.append(f"xml:id used twice in the entry: {', '.join(twice[:10])}")
    begun, mine = pages_begun(before), pages_begun(part)
    if [p for p in mine if p in begun]:
        rep.errors.append("page comment(s) the part before already has: PDF " + ", ".join(str(p) for p in mine if p in begun))
    if mine != sorted(set(mine)):
        rep.errors.append(f"the page comments are out of order: PDF {', '.join(map(str, mine))}")
    missing = [p for p in range(a, b + 1) if p not in begun and p not in mine and not (k == 1 and p == a)]
    if missing:
        rep.doubts.append(f"no page comment for PDF {', '.join(map(str, missing))}: transcribe what is missing, or add "
                          "the comment")
    if before:
        again = repeated(before, part)
        if again:
            rep.doubts.append(f"the part begins with words the part before it already ends with: \"{again}\"")
        for p in (a - 1, a):
            text = page_texts[p - 1] if page_texts and 0 < p <= len(page_texts) else ""
            gone = left_out(text, whole)
            if gone:
                rep.doubts.append(f"PDF {p} has a passage that neither part has: \"{gone[:300]}\"; if it belongs to this "
                                  "entry, transcribe it")
    return rep


def join_in(work: Path, eid: str) -> None:
    parts = read_parts(work, eid)
    if parts:
        (work / "source" / "entries" / f"{eid}.ptx").write_text(join(parts))


if __name__ == "__main__":
    try:
        join_in(Path.cwd(), sys.argv[1])
    except Unbalanced as err:
        sys.exit(f"The parts do not join: in the joined entry, {err}")
