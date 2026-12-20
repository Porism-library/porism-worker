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


def changes(before: str, after: str) -> list[dict]:
    """Every place where the entry differs, apart from white space: its PDF page (None before
    the first page comment), the lines taken out and the lines put in."""
    a, b = before.splitlines(), after.splitlines()
    pa, pb = _pages(a), _pages(b)
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes():
        if tag == "equal" or _squash(a[i1:i2]) == _squash(b[j1:j2]):
            continue
        pages = {p for p in pb[j1:j2] + pa[i1:i2] if p is not None}
        if not pages:
            at = pb[j1] if j1 < len(pb) else (pb[-1] if pb else None)
            pages = {at} if at is not None else set()
        out.append({"pdf_pages": sorted(pages), "removed": [s.strip() for s in a[i1:i2]],
                    "added": [s.strip() for s in b[j1:j2]]})
    return out


def unexplained(before: str, after: str, decisions: list[dict]) -> list[dict]:
    """The changed places that no `fixed` decision accounts for.  A change is accounted for
    when a `fixed` decision names its page, or the page before or after it."""
    fixed = {d.get("pdf_page") for d in decisions
             if d.get("verdict") == "fixed" and isinstance(d.get("pdf_page"), int)}
    out = []
    for c in changes(before, after):
        near = {p + k for p in c["pdf_pages"] for k in range(-REACH, REACH + 1)}
        if not (near & fixed):
            out.append(c)
    return out


def unmade(before: str, after: str, decisions: list[dict]) -> list[dict]:
    """`fixed` decisions on pages where nothing changed: the agent says it corrected the
    entry there and did not."""
    touched = {p + k for c in changes(before, after) for p in c["pdf_pages"]
               for k in range(-REACH, REACH + 1)}
    return [d for d in decisions if d.get("verdict") == "fixed"
            and isinstance(d.get("pdf_page"), int) and d["pdf_page"] not in touched]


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
            lines.append(f"- {page(d['pdf_page'])}, {d.get('where', '')}: {d.get('note', '')}")
        lines.append("")
    return "\n".join(lines)
