"""Reading PreTeXt source as text: which elements are open at a place.

The worker edits entries as text, so that comments, white space and the transcriber's layout
survive; an XML parser would lose them.  These helpers answer the one question that needs
the markup's structure, and one that XML validation does not ask: whether a formula's
printed label will typeset."""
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


COMMENT = re.compile(r"<!--.*?-->", re.S)
TAG = re.compile(r"\\tag\*?\s*\{")
MATH = re.compile(r"\$[^$]*\$|\\\(.*?\\\)", re.S)
# Commands a label may use as text; any other command there is taken for a symbol.
IN_TEXT = {"text", "textit", "textbf", "textrm", "textsf", "textsc", "textup", "textnormal", "emph",
           "S", "P", "quad", "qquad", "ref", "eqref"}


def tags_needing_math(text: str) -> list[tuple[int, str]]:
    r"""The hand labels, as (line, label), with a symbol, `^` or `_` outside math mode.  `\tag`
    sets its label as text, so `\tag{\dagger}` passes validation and then stops the PDF."""
    # Comments become as many line ends as they had, so that the line numbers stay right.
    text = COMMENT.sub(lambda m: "\n" * m.group().count("\n"), text)
    found = []
    for m in TAG.finditer(text):
        depth, i = 1, m.end()
        while depth and i < len(text):
            if text[i] == "\\":
                i += 1
            elif text[i] in "{}":
                depth += 1 if text[i] == "{" else -1
            i += 1
        label = text[m.end():i - 1]
        bare = MATH.sub("", label)
        if re.search(r"(?<!\\)[\^_]", bare) or set(re.findall(r"\\([A-Za-z]+)", bare)) - IN_TEXT:
            found.append((text.count("\n", 0, m.start()) + 1, label))
    return found
