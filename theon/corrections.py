"""Slips of the original that an edition corrects, each with a note that gives what was printed.

A transcription first says what the page prints, misprints included, so that it can be checked
against the scan.  The fixing agent then decides which misprints are certain enough to correct.
It does not change the text itself: it marks the place with `<!-- CORRECTED 1 -->` and gives a
decision `misprint` with the source as it stands (`printed`), the source as it should be
(`corrected`), and the parts of the note.  A corrected formula also needs a second agent, which
sees the page and the place but not the proposed correction, to arrive at the same one.  Only
then does the worker replace the text and turn the mark into a footnote.  Its xml:id holds
`-corrected-`, by which the book's XSL (the catalog's template) shows it as [corrected], outside
the numbering of the author's own footnotes.  Whatever is not agreed stays as printed.
"""
from __future__ import annotations

import html
import re

from theon import readings
from theon.freechecks import PAGE_COMMENT

MARK = re.compile(r"[ \t]*<!--\s*CORRECTED\s+(\d+)\s*-->")
NOTE_ID = re.compile(r'xml:id="[^"]*-corrected-(\d+)"')
COMMENT = re.compile(r"<!--.*?-->", re.S)
TAG = re.compile(r"<[^>]+>")
XREF = re.compile(r'(<xref\b[^>]*?)\s+ref="([^"]*)"')
MATHS = re.compile(r"<(m|md|mrow|me|men)\b[^>]*>.*?</\1>", re.S)
ERRATA = re.compile(r"errat|corrigend|berichtig", re.I)
# Spacing and sizing: two corrections that differ only in these are the same.
LAYOUT = re.compile(r"\\(?:[,;:! ]|quad\b|qquad\b|left\b|right\b|(?:[bB]igg?[lr]?)\b)|\s+")


AS_PRINTED = "as-printed"       # a slip that stays, with nothing for a person to decide


def misprints(decisions: list[dict]) -> list[dict]:
    return [d for d in decisions if d.get("verdict") == "misprint"]


def without_marks(text: str) -> str:
    return MARK.sub("", text)


def errata_entries(survey: dict | None) -> list[dict]:
    """The entries of a book that hold the author's list of errata, by id or title."""
    return [{"entry": str(e.get("id")), "pdf_pages": str(e.get("pdf_pages") or "")}
            for e in (survey or {}).get("contents") or []
            if isinstance(e, dict) and ERRATA.search(f"{e.get('id')} {e.get('title') or ''}")]


def normal(source: str) -> str:
    """A piece of source without comments, spacing, sizing or needless braces."""
    text = html.unescape(COMMENT.sub("", source))
    text = re.sub(r"\\([lg])t(?![A-Za-z])", lambda m: "<" if m.group(1) == "l" else ">", text)
    text = LAYOUT.sub(" ", text)
    text = re.sub(r"(\\[A-Za-z]+)\s+(?=[A-Za-z])", "\\1\0", text)       # \nu h is not \nuh
    text = re.sub(r"\s+", "", text)
    while True:
        bare = re.sub(r"(?<=[_^])\{([A-Za-z0-9]|\\[A-Za-z]+)\}(?![A-Za-z])", r"\1", text)
        bare = re.sub(r"(\\(?:dot|ddot|bar|hat|tilde|vec|mathrm|mathbf))\{([A-Za-z0-9])\}", "\\1\0\\2", bare)
        if bare == text:
            return text
        text = bare


def is_formula(d: dict, text: str) -> bool:
    """Whether the correction touches a formula or a number, which a second agent must confirm."""
    printed, corrected = str(d.get("printed")), str(d.get("corrected"))
    if re.sub(r"\D", "", printed) != re.sub(r"\D", "", corrected):
        return True
    after = text.replace(printed, corrected)
    return [m.group(0) for m in MATHS.finditer(text)] != [m.group(0) for m in MATHS.finditer(after)]


def unusable(d: dict, text: str) -> str | None:
    """Why the worker cannot make this correction, or None."""
    printed, corrected, k = d.get("printed"), d.get("corrected"), d.get("correction")
    if not (isinstance(printed, str) and isinstance(corrected, str) and printed.strip() and corrected.strip()):
        return "the decision does not give the text before and after"
    if not str(d.get("prints") or "").strip() or not str(d.get("means") or "").strip():
        return "the decision does not say what the note should give"
    if [int(m.group(1)) for m in MARK.finditer(text)].count(k) != 1:
        return "the place of the note is not marked"
    words = [" ".join(MATHS.sub("", x).split()) for x in (printed, corrected)]     # "each other" is not "eachother"
    if normal(printed) == normal(corrected) and ("\\" in printed or words[0] == words[1]):
        return "the correction changes nothing"
    if text.count(printed) != 1:
        return f"the printed text stands {text.count(printed)} times in the entry"
    # A reference corrected from Satz 4 to Satz 3 leads elsewhere too: that is not a change of markup.
    if COMMENT.search(printed) or TAG.findall(XREF.sub(r"\1", printed)) != TAG.findall(XREF.sub(r"\1", corrected)):
        return "the correction changes markup, not only what is printed"
    for _, ref in XREF.findall(corrected):
        if ref not in [r for _, r in XREF.findall(printed)] and f'xml:id="{ref}"' not in text:
            return f"it refers to {ref}, which is not in the entry"
    for ref in readings.REF.findall(f"{d['prints']} {d['means']} {d.get('reason') or ''}"):
        if f'xml:id="{ref}"' not in text:
            return f"its note refers to {ref}, which is not in the entry"
    return None


# What is printed is missing something: "no closing parenthesis" already says what is meant.
ABSENT = re.compile(r"(?:no|nothing|neither)\b", re.I)


def note(d: dict) -> str:
    """The note at a correction, with mathematics between dollar signs: what was printed, and what
    it stands for, so that a reader need not look for the change in the formula."""
    prints, means = (" ".join(str(d.get(k) or "").split()) for k in ("prints", "means"))
    clear = ABSENT.match(prints) or not means
    if d.get("source") == "errata":
        first = f"The original prints {prints}. The author's own list of errata corrects it{'' if clear else f' to {means}'}"
    else:
        kind = "misprint" if "$" in prints else "typo"
        first = f"The original prints {prints}, an apparent {kind}{'' if clear else f' for {means}'}"
    stop = "" if first.endswith(".") else "."
    return " ".join(f"{first}{stop} {d.get('reason') or ''}".split())


def leave(d: dict, text: str, why: str, *, verdict: str = "question", noted: bool = True) -> str:
    """Give a correction up: the text stays as printed, and the decision becomes one for a person.
    With `noted`, a reader is told of the doubt where it could change the meaning."""
    k = d.pop("correction", None)
    here = re.compile(rf"[ \t]*<!--\s*CORRECTED\s+{k}\s*-->")
    d["verdict"] = verdict
    d["note"] = f"{str(d.get('note') or '').strip()} Left as printed: {why}.".strip()
    d.pop("cause", None)
    if not (noted and verdict == "question" and d.get("severity") == "meaning" and here.search(text)
            and str(d.get("prints") or "").strip() and str(d.get("means") or "").strip()):
        return here.sub("", text)
    n = max([int(m.group(1)) for m in readings.MARK.finditer(text)], default=0) + 1
    d["reading"] = n
    d["reader_note"] = " ".join(f"The original prints {d['prints']}, perhaps a misprint for {d['means']}. "
                                f"{d.get('reason') or ''}".split())
    return here.sub(lambda _: f"<!-- READING {n} -->", text, count=1)


def places(decisions: list[dict], text: str) -> list[dict]:
    """What the second agent is given: each formula to be corrected, as printed, and no more."""
    return [{"place": d["correction"], "pdf_page": d.get("pdf_page"), "where": str(d.get("where") or ""),
             "printed": d["printed"]}
            for d in misprints(decisions) if d.get("source") != "errata" and is_formula(d, text)]


def blind(text: str) -> str:
    """The entry for the second agent: without the comments, which may say what is wrong where.
    Page marks, printed labels and the targets of references stay."""
    def keep(m: re.Match) -> str:
        if PAGE_COMMENT.match(m.group(0)) or re.match(r"<!--\s*XREF:", m.group(0)):
            return m.group(0)
        label = re.match(r"<!--\s*(Original:\s*\([^()]*\))", m.group(0))
        return f"<!-- {label.group(1)} -->" if label else ""
    return COMMENT.sub(keep, text)


def disagreement(d: dict, checks: list[dict]) -> str | None:
    """Why the second agent does not confirm a correction, or None when it does."""
    mine = [c for c in checks if c.get("place") == d.get("correction")]
    if len(mine) != 1:
        return "a second reviewer did not look at it"
    c = mine[0]
    why = " ".join(str(c.get("why") or "").split()).rstrip(".")
    if c.get("page_prints_it") is not True:
        return f"a second reviewer does not read the page so ({why})"
    if c.get("misprint") is not True:
        return f"a second reviewer sees no misprint ({why})"
    if c.get("certain") is not True:
        return f"a second reviewer is not certain of the correction ({why})"
    # Where the words of a reference are given, two reviewers who agree on them agree on the target.
    def said(source: str) -> str:
        return normal(re.sub(r"(<xref\b[^>]*[^/])>", lambda m: XREF.sub(r"\1", m.group(0)), source))
    if said(str(c.get("corrected") or "")) != said(d["corrected"]):
        return f"a second reviewer would correct it differently ({why})"
    return None


def made(text: str, eid: str, decisions: list[dict], skip: set[int] = frozenset()) -> str:
    """The entry with its corrections made and a note at each; the marks in `skip` stay."""
    n = max([int(x) for x in NOTE_ID.findall(text)], default=0)
    todo = {d["correction"]: d for d in misprints(decisions) if d["correction"] not in skip}
    for d in todo.values():
        text = text.replace(d["printed"], d["corrected"], 1)

    def put(m: re.Match) -> str:
        nonlocal n
        k = int(m.group(1))
        if k not in todo:
            return m.group(0)
        before = m.string[:m.start()]
        if before.rfind("<tabular") > before.rfind("</tabular>"):
            # PreTeXt has no footnotes in a table: a table note is set below it, and takes no xml:id.
            own = re.sub(r"^<fn[^>]*>|</fn>$", "", readings.note_ptx("x", note(todo[k]), entry=text))
            return f"<tn>Corrected (Porism note, not in the original). {own}</tn>"
        n += 1
        return readings.note_ptx(f"{eid}-corrected-{n}", note(todo[k]), entry=text)

    return MARK.sub(put, text)


def settle(text: str, eid: str, decisions: list[dict], valid, second=None, *, verdict: str = "question",
           log=print) -> str:
    """Make the corrections that hold and leave the rest as printed; `decisions` is brought up to
    date.  `valid(text)` tries a version of the entry; `second(places)` returns the second agent's
    checks (None: somebody else checks the corrections before they are merged)."""
    def drop(d: dict, why: str, noted: bool = True, reviewer: bool = False) -> None:
        nonlocal text
        log(f"not corrected, {d.get('where') or d.get('pdf_page')}: {why}")
        # The second reviewer has no doubt to settle here, and nor has a person: the worker only
        # cannot make or mark the change.  Where the sense is not touched it is recorded, not asked.
        ours = not reviewer and verdict == "question" and d.get("severity") != "meaning"
        text = leave(d, text, why, verdict=AS_PRINTED if ours else verdict, noted=noted)

    for d in misprints(decisions):
        why = unusable(d, text)
        if why:
            drop(d, why)
    # Two corrections of overlapping text: the second no longer finds what it would replace.
    trial = text
    for d in misprints(decisions):
        if trial.count(d["printed"]) != 1:
            drop(d, "it overlaps another correction")
        else:
            trial = trial.replace(d["printed"], d["corrected"])
    if second is not None:
        asked = places(decisions, text)
        checks = second(asked) if asked else []
        for d in [d for d in misprints(decisions) if d["correction"] in {p["place"] for p in asked}]:
            why = disagreement(d, checks)
            if why:
                drop(d, why, reviewer=True)
            else:
                d["confirmed"] = "a second reviewer, not shown this correction, arrived at it too"
    if misprints(decisions) and not valid(readings.without_marks(made(text, eid, decisions))):
        ks = {d["correction"] for d in misprints(decisions)}
        for d in misprints(decisions):
            alone = made(text, eid, decisions, skip=ks - {d["correction"]})
            if not valid(readings.without_marks(without_marks(alone))):
                # Never a correction without its note.
                drop(d, "PreTeXt allows no note there", noted=False)
    return without_marks(made(text, eid, decisions))
