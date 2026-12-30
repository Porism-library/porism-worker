"""Doubtful readings: what a review could not settle, shown to the reader where it stands.

A question whose answer could change the meaning is not left for a person alone: the text is
published meanwhile, so the page says that the reading is uncertain.  The fixing agent marks
the place with a comment, `<!-- READING 1 -->`, and gives the decision `reading: 1` and a
`reader_note`.  The worker opens the question's issue and turns each mark into a footnote that
links to it.  Its xml:id holds `-reading-`, by which the book's XSL (the catalog's template)
shows it as [?], outside the numbering of the author's own footnotes.
"""
from __future__ import annotations

import re
from xml.sax.saxutils import escape, quoteattr

MARK = re.compile(r"[ \t]*<!--\s*READING\s+(\d+)\s*-->")
MATHS = re.compile(r"\$([^$]+)\$")
# A quotation, with any mathematics in it whole.
QUOTED = re.compile(r'[“"]((?:\$[^$]+\$|[^”"$])*)[”"]')
REF = re.compile(r"\[\[([A-Za-z][\w.-]*)\]\]")          # [[ch9-eq-331]], a link inside the entry
DISPLAY = re.compile(r"<(md|mrow|me)\b([^>]*)>")
LABEL = re.compile(r"\\tag(\*?)\s*\{((?:[^{}]|\{[^{}]*\})*)\}")
NOTE_ID = re.compile(r'xml:id="[^"]*-reading-(\d+)"')


def questions(decisions: list[dict]) -> list[dict]:
    return [d for d in decisions if d.get("verdict") == "question"]


def without_marks(text: str) -> str:
    return MARK.sub("", text)


def ref_ptx(target: str, entry: str) -> str:
    """The cross-reference to an element of the entry.  PreTeXt builds its text from the target's
    number and stops the book where there is none, so a formula labelled by hand is named by its
    label, and one without a label, like a paragraph, in words."""
    at = re.search(rf'<(\w+)\b[^>]*\bxml:id="{re.escape(target)}"[^>]*>', entry)
    words = None
    if at and at.group(1) == "p":
        words = "this paragraph"
    elif at and (display := DISPLAY.match(at.group(0))):
        source = entry[at.end():entry.find(f"</{display.group(1)}>", at.end())]
        label = LABEL.search(source)
        opening = at.group(0) + (entry[entry.rfind("<md", 0, at.start()):at.start()].split(">")[0]
                                 if display.group(1) == "mrow" else "")
        if label:
            shown = "".join(f"<m>{p}</m>" if i % 2 else re.sub(r"\\text\w*\{([^{}]*)\}", r"\1", p)
                            for i, p in enumerate(MATHS.split(label.group(2))))
            words = shown if label.group(1) else f"({shown})"
        elif 'number="yes"' not in opening:
            words = "this formula"
    return f'<xref ref="{target}" text="custom">{words}</xref>' if words else f'<xref ref="{target}"/>'


def plain_ptx(text: str, entry: str = "") -> str:
    """Plain words as PreTeXt: [[id]] is a cross-reference into `entry`, and the schema wants a
    plain apostrophe."""
    return REF.sub(lambda m: ref_ptx(m.group(1), entry), escape(text.replace("\u2019", "'")))


def note_ptx(xml_id: str, note: str, url: str | None = None, *, entry: str = "") -> str:
    """The footnote.  `note` is plain text with mathematics between dollar signs, and its quotation
    marks become markup, also around words with mathematics in them; `entry` is the entry it
    stands in, where its references lead."""
    parts = MATHS.split(QUOTED.sub("\ue000\\1\ue001", " ".join(note.split())))
    body = "".join(f"<m>{escape(p)}</m>" if i % 2 else plain_ptx(p, entry) for i, p in enumerate(parts))
    body = body.replace("\ue000", "<q>").replace("\ue001", "</q>")
    link = (f' <url href={quoteattr(url)} visual="the question on GitHub">See the question on GitHub</url>'
            if url else "")
    return f'<fn xml:id="{xml_id}">{body}{link}</fn>'


def with_notes(text: str, eid: str, decisions: list[dict], url: str,
               skip: frozenset[int] | set[int] = frozenset()) -> tuple[str, list[int]]:
    """The entry with a note at each mark that a question of severity `meaning` explains; the
    other marks, and those in `skip`, are taken out.  A note links to the issue its question was
    asked in (`asked`), else to `url`.  Also the numbers of the notes made."""
    wanted = {d["reading"]: d for d in questions(decisions)
              if d.get("severity") == "meaning" and isinstance(d.get("reading"), int)
              and str(d.get("reader_note") or "").strip()}
    n = max([int(x) for x in NOTE_ID.findall(text)], default=0)
    made: list[int] = []

    def put(m: re.Match) -> str:
        nonlocal n
        k = int(m.group(1))
        if k not in wanted or k in skip or k in made:
            return ""
        made.append(k)
        n += 1
        return note_ptx(f"{eid}-reading-{n}", str(wanted[k]["reader_note"]), wanted[k].get("asked") or url, entry=text)

    return MARK.sub(put, text), made


def misplaced(text: str, eid: str, decisions: list[dict], valid) -> set[int]:
    """The marks whose note must be left out because the book does not validate with it there
    (`valid(text) -> bool` tries a version of the entry)."""
    trial, made = with_notes(text, eid, decisions, "https://github.com/")
    if not made or valid(trial):
        return set()
    bad: set[int] = set()
    for k in made:
        alone, _ = with_notes(text, eid, decisions, "https://github.com/", skip=set(made) - {k})
        if not valid(alone):
            bad.add(k)
    return bad
