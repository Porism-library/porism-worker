"""What the fixing agent changed, held against what it says it changed.

The fixing agent is the last to touch an entry before it is merged, and nobody reads its
edits.  Its rule is to correct only what a finding names; this compares the entry before and
after, and reports every changed place that no `fixed` decision accounts for.  It costs no
tokens and reads no page: a place it reports is one for a person to look at, not an error.
"""
from __future__ import annotations

import difflib
import re

from theon.freechecks import PAGE_COMMENT

# How far a decision's page may be from the page comment above the changed lines: a paragraph
# that runs over a page break stands under the comment of the page it began on.
REACH = 1


def _pages(lines: list[str]) -> list[int | None]:
    """The PDF page each line stands on, from the `<!-- page N (PDF M) -->` comments."""
    out: list[int | None] = []
    page = None
    for line in lines:
        for m in PAGE_COMMENT.finditer(line):
            page = int(m.group(2))
        out.append(page)
    return out


def _squash(lines: list[str]) -> str:
    return re.sub(r"\s+", "", "".join(lines))


COMMENT = re.compile(r"<!--.*?-->", re.S)


def _printed(lines: list[str]) -> str:
    """The lines without their XML comments, which no reader sees.  A comment that begins or
    ends outside these lines is left in, so a change to it still counts."""
    return _squash([COMMENT.sub("", "\n".join(lines))])


def _respace(lines: list[str]) -> str:
    return " ".join(" ".join(lines).split())


def changes(before: str, after: str, *, spaces: bool = False) -> list[dict]:
    """Every place where the entry differs, apart from white space: its PDF page (None before
    the first page comment), the lines taken out and the lines put in.  With `spaces`, also
    where a space was added or removed (but not where lines were only broken elsewhere)."""
    same = _respace if spaces else _squash
    a, b = before.splitlines(), after.splitlines()
    pa, pb = _pages(a), _pages(b)
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal" or same(a[i1:i2]) == same(b[j1:j2]):
            continue
        pages = {p for p in pb[j1:j2] + pa[i1:i2] if p is not None}
        if not pages:
            at = pb[j1] if j1 < len(pb) else (pb[-1] if pb else None)
            pages = {at} if at is not None else set()
        out.append({"pdf_pages": sorted(pages), "removed": [s.strip() for s in a[i1:i2]],
                    "added": [s.strip() for s in b[j1:j2]]})
    return out




def decision_pages(d: dict) -> set[int]:
    """The PDF pages a decision names: `pdf_page`, the list `pdf_pages` (one fix made on
    several pages), and every "PDF N" its `where` or `note` mentions."""
    pages: set[int] = set()
    if isinstance(d.get("pdf_page"), int):
        pages.add(d["pdf_page"])
    for p in d.get("pdf_pages") or []:
        if isinstance(p, int):
            pages.add(p)
    for field in ("where", "note"):
        text = d.get(field)
        if isinstance(text, str):
            for m in re.finditer(r"\bPDF\s*(?:pp?\.\s*)?((?:\d+(?:\s*(?:,|and|&)\s*)?)+)", text, re.I):
                pages.update(int(x) for x in re.findall(r"\d+", m.group(1)))
    return pages


def _put_back(change: dict, decisions: list[dict]) -> bool:
    """Whether the agent only put back what the page prints, where the entry had quietly set a
    slip right, and gave a `misprint` for it: making the correction must give the old text."""
    text = "\n".join(change["added"])
    for d in decisions:
        if d.get("verdict") == "misprint" and d.get("printed") and d.get("corrected"):
            text = text.replace(str(d["printed"]), str(d["corrected"]), 1)
    return _printed([text]) == _printed(change["removed"])


def unexplained(before: str, after: str, decisions: list[dict],
                verdicts: tuple[str, ...] = ("fixed",)) -> list[dict]:
    """The changed places that no `fixed` decision accounts for.  A change is accounted for
    when a `fixed` decision names its page, or the page before or after it.  An edit to XML
    comments alone is not one: the agent notes there why it rejected a finding.  Misprints
    count too (`verdicts`) once the worker has corrected them (theon/corrections.py); before that,
    only where the entry had the correction already and the agent put the slip back."""
    fixed = {p for d in decisions if d.get("verdict") in verdicts for p in decision_pages(d)}
    out = []
    for c in changes(before, after):
        if _printed(c["removed"]) == _printed(c["added"]):
            continue
        near = {p + k for p in c["pdf_pages"] for k in range(-REACH, REACH + 1)}
        if not (near & fixed) and not _put_back(c, decisions):
            out.append(c)
    return out


def unmade(before: str, after: str, decisions: list[dict]) -> list[dict]:
    """`fixed` decisions on pages where nothing changed: the agent says it corrected the
    entry there and did not.  A fix may be one space, so changes of spacing count here."""
    touched = {p + k for c in changes(before, after, spaces=True) for p in c["pdf_pages"]
               for k in range(-REACH, REACH + 1)}
    return [d for d in decisions if d.get("verdict") == "fixed"
            and decision_pages(d) and not (decision_pages(d) & touched)]


def report_md(places: list[dict], missing: list[dict], links=None, limit: int = 12) -> str:
    """The two lists as Markdown for the pull request; empty when both are empty."""
    def page(p):
        return links.md(p, f"PDF {p}") if links is not None else f"PDF {p}"

    lines: list[str] = []
    if places:
        lines += ["**Changed without a finding** (the fixing agent edited these places, and no "
                  "`fixed` decision names their page; a person should look before this is merged):"]
        for c in places[:limit]:
            where = ", ".join(page(p) for p in c["pdf_pages"]) or "before the first page"
            was = " ".join(c["removed"])[:160] or "(nothing)"
            now = " ".join(c["added"])[:160] or "(removed)"
            lines.append(f"- {where}: `{was}` became `{now}`")
        if len(places) > limit:
            lines.append(f"- and {len(places) - limit} more")
        lines.append("")
    if missing:
        lines += ["**Said to be fixed, but the entry is unchanged there:**"]
        for d in missing[:limit]:
            at = d.get("pdf_page") or min(decision_pages(d))
            lines.append(f"- {page(at)}, {d.get('where', '')}: {d.get('note', '')}")
        lines.append("")
    return "\n".join(lines)
