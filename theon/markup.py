"""Reading PreTeXt source as text: which elements are open at a place.

The worker edits entries as text, so that comments, white space and the transcriber's layout
survive; an XML parser would lose them.  These helpers answer the one question that needs
the markup's structure."""
from __future__ import annotations

import re

TOKEN = re.compile(r"<!--.*?-->|<!\[CDATA\[.*?\]\]>|<\?.*?\?>|<(/?)([A-Za-z][\w:.-]*)((?:[^<>\"']|\"[^\"]*\"|'[^']*')*?)(/?)>", re.S)
ID_ATTR = re.compile(r'\bxml:id="([^"]*)"')


class Unbalanced(ValueError):
    """A closing tag with no open element to match it."""


def open_elements(text: str, until: int | None = None) -> list[tuple[str, str | None]]:
    """The elements open at `until` (default: the end), outermost first, as (tag, xml:id).
    Raises Unbalanced at a closing tag that does not match."""
    stack: list[tuple[str, str | None]] = []
    for m in TOKEN.finditer(text, 0, len(text) if until is None else until):
        tag = m.group(2)
        if not tag:
            continue                                  # a comment, CDATA or the XML declaration
        if m.group(1):
            if not stack or stack[-1][0] != tag:
                line = text.count("\n", 0, m.start()) + 1
                inside = f"inside <{stack[-1][0]}>" if stack else "with nothing open"
                raise Unbalanced(f"line {line}: </{tag}> {inside}")
            stack.pop()
        elif not m.group(4):
            got = ID_ATTR.search(m.group(3))
            stack.append((tag, got.group(1) if got else None))
    return stack
