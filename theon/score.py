"""Scoring a transcription's mathematics against a key, with no agent and no tokens.

The key is a LaTeX edition of the same book made independently (Project Gutenberg has
several; Hardy's *Orders of Infinity* is ebook 38079).  Every formula of the key and of the
transcription is cut into LaTeX tokens, notation that differs only in spelling is brought to
one form, and the two streams are aligned entry by entry.  What is left are the places where
the two editions print different symbols: an `a` against an `\\alpha`, a `>` against a
`\\succ`.  Each is either an error in the transcription, a correction the key made to the
original, or a spelling the map does not know yet.

This is what makes a cheaper prompt, model or tool safe to try: run the entry, score it, and
read symbol differences per page beside dollars per page.

The key is a comparison only, never a source for a transcription: such editions correct
misprints and modernise notation, which Porism's fidelity rule forbids.
"""
from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from difflib import SequenceMatcher

TOKEN = re.compile(r"\\[A-Za-z]+|\\.|[A-Za-z]|\d|[^\s]")
# Spacing, sizing and layout: no difference in what is printed.
DROP = {
    "{", "}", "&", "~", "\\,", "\\;", "\\:", "\\!", "\\ ", "\\\\", "\\quad", "\\qquad", "\\displaystyle",
    "\\textstyle", "\\scriptstyle", "\\left", "\\right", "\\bigl", "\\bigr", "\\Bigl", "\\Bigr", "\\biggl",
    "\\biggr", "\\Biggl", "\\Biggr", "\\big", "\\Big", "\\bigg", "\\Bigg", "\\limits", "\\nolimits",
    "\\mathstrut", "\\strut", "\\phantom", "\\vphantom", "\\hphantom", "\\mathit", "\\mathrm", "\\text",
    "\\textit", "\\textrm", "\\mathrel", "\\mathbin", "\\mathop", "\\nonumber", "\\notag", "\\ds",
    "\\Strut", "\\tfrac ", "\\allowbreak", "\\break", "\\smash", "\\mkern", "\\kern", "\\hfill", "\\hfil",
    "\\Squeeze", "\\Loosen", "\\normalfont", "\\upshape", "\\ensuremath", "\\Eq",
}
# One spelling for each thing printed.  A book's own key adds to this (see `load_map`).
SAME = {
    "\\dfrac": "\\frac", "\\tfrac": "\\frac", "\\to": "\\rightarrow", "\\le": "\\leq", "\\ge": "\\geq",
    "\\ldots": "\\dots", "\\cdots": "\\dots", "\\dotsc": "\\dots", "\\dotsb": "\\dots", "\\dotsm": "\\dots",
    "\\lt": "<", "\\gt": ">", "\\amp": "&", "\\ne": "\\neq", "\\lbrace": "\\{", "\\rbrace": "\\}",
    "\\varepsilon": "\\epsilon", "\\colon": ":", "\\lvert": "|", "\\rvert": "|", "\\vert": "|",
    "\\prime": "'", "\\ast": "*", "\\centerdot": "\\cdot",
}
# The look-alikes that change the mathematics; a difference between two of these (or between
# one of these and a letter or sign) is counted as a symbol difference.
SYMBOL = re.compile(r"[A-Za-z]|[<>=+\-]|\\(?:[a-zA-Z]*(?:prec|succ|asymp|sim|leq|geq|ll|gg|approx|equiv|neq)[a-zA-Z]*"
                    r"|alpha|beta|gamma|delta|epsilon|zeta|eta|theta|iota|kappa|lambda|mu|nu|xi|pi|varpi|rho|sigma"
                    r"|tau|upsilon|phi|varphi|chi|psi|omega|Gamma|Delta|Theta|Lambda|Xi|Pi|Sigma|Phi|Psi|Omega"
                    r"|partial|infty|in)$")


def load_map(text: str | None) -> dict[str, str]:
    """A key's own spellings: lines `\\cgt = \\succ` (the key's macro, then what it prints).
    `\\macro =` with nothing after it drops the macro.  `#` starts a comment."""
    out: dict[str, str] = {}
    for line in (text or "").splitlines():
        line = line.split("#", 1)[0].strip()
        if "=" in line:
            a, b = (x.strip() for x in line.split("=", 1))
            out[a] = b
    return out


def tokens(math: str, extra: dict[str, str] | None = None) -> list[str]:
    out: list[str] = []
    same = {**SAME, **(extra or {})}
    for t in TOKEN.findall(math):
        seen = 0
        while t in same and seen < 5:           # a macro may print another mapped spelling
            t, seen = same[t], seen + 1
        if not t or t in DROP:
            continue
        out += TOKEN.findall(t) if len(t) > 1 and not t.startswith("\\") else [t]
    return [t for t in out if t not in DROP]


# ---------------------------------------------------------------- the transcription

PAGE_COMMENT = re.compile(r"<!--\s*page\s+\[?([0-9ivxlcdm]+)\]?\s*\(PDF\s+(\d+)\)[^>]*?-->", re.I)
PTX_MATH = re.compile(r"<(m|md|me|men)\b[^>]*>(.*?)</\1>", re.S)


def ptx_math(entry_xml: str) -> list[tuple[str, str]]:
    """(printed page, formula) for every formula of an entry, in order."""
    out: list[tuple[str, str]] = []
    page = ""
    pos = 0
    marks = [(m.start(), m.group(1)) for m in PAGE_COMMENT.finditer(entry_xml)]
    text = entry_xml
    for m in PTX_MATH.finditer(text):
        while pos < len(marks) and marks[pos][0] < m.start():
            page, pos = marks[pos][1], pos + 1
        body = re.sub(r"<!--.*?-->", " ", m.group(2), flags=re.S)
        body = re.sub(r"<[^>]+>", " ", body)
        out.append((page, html.unescape(body)))
    return out


# ---------------------------------------------------------------- a LaTeX key

FOLIO = re.compile(r"^%+\s*-+File:.*?Folio\s+(\S+?)-*\s*$", re.M)
TEX_DISPLAY = re.compile(
    r"\\\[(.*?)\\\]"
    r"|\\begin\{(equation|align|alignat|gather|multline|flalign|eqnarray)\*?\}(?:\{\d+\})?(.*?)\\end\{\2\*?\}"
    r"|(?<!\\)\$\$(.*?)(?<!\\)\$\$", re.S)
TEX_INLINE = re.compile(r"(?<!\\)\$(.+?)(?<!\\)\$", re.S)


def tex_math(tex: str) -> list[tuple[str, str]]:
    """(printed page, formula) for every formula of a LaTeX key, in order.  Pages come from
    Distributed Proofreaders' markers (`%% -----File: 016.png---Folio 8-------`)."""
    body = tex.split("\\begin{document}", 1)[-1]
    marks = [(m.start(), m.group(1)) for m in FOLIO.finditer(body)]
    # Comments go, but not the page markers (blanked to the same length, so offsets hold).
    def blank(m: re.Match) -> str:
        return m.group(0) if FOLIO.match(m.group(0)) else " " * len(m.group(0))
    body = re.sub(r"(?<!\\)%.*$", blank, body, flags=re.M)
    # A correction the key made is undone: \DPtypo{printed}{corrected} reads as printed.
    body = re.sub(r"\\DPtypo\{((?:[^{}]|\{[^{}]*\})*)\}\{((?:[^{}]|\{[^{}]*\})*)\}",
                  lambda m: m.group(1) + " " * (len(m.group(0)) - len(m.group(1))), body)
    found: list[tuple[int, str]] = []

    def inline(start: int, end: int) -> None:
        # Inline mathematics never crosses a blank line: pairing the dollars paragraph by
        # paragraph keeps one stray sign from throwing off the rest of the book.
        pos = start
        for para in re.split(r"(\n[ \t]*\n)", body[start:end]):
            for m in TEX_INLINE.finditer(para):
                found.append((pos + m.start(), m.group(1)))
            pos += len(para)

    last = 0
    for m in TEX_DISPLAY.finditer(body):
        inline(last, m.start())
        found.append((m.start(), next(g for g in (m.group(1), m.group(3), m.group(4)) if g is not None)))
        last = m.end()
    inline(last, len(body))
    out: list[tuple[str, str]] = []
    page, pos = "", 0
    for at, formula in found:
        while pos < len(marks) and marks[pos][0] < at:
            page, pos = marks[pos][1], pos + 1
        out.append((page, formula))
    return out


# ---------------------------------------------------------------- comparing

@dataclass
class Score:
    key_tokens: int = 0
    transcription_tokens: int = 0
    matched: int = 0
    symbol_differences: list[dict] = field(default_factory=list)   # {page, key, transcription, context}
    other_differences: int = 0

    @property
    def agreement(self) -> float:
        return self.matched / max(self.key_tokens, 1)


def _stream(formulas: list[tuple[str, str]], extra: dict[str, str] | None) -> tuple[list[str], list[str]]:
    toks: list[str] = []
    pages: list[str] = []
    for page, f in formulas:
        t = tokens(f, extra)
        toks += t
        pages += [page] * len(t)
    return toks, pages


def compare(key: list[tuple[str, str]], transcription: list[tuple[str, str]],
            key_map: dict[str, str] | None = None, book_map: dict[str, str] | None = None) -> Score:
    k, kpages = _stream(key, key_map)
    t, _ = _stream(transcription, book_map)
    s = Score(key_tokens=len(k), transcription_tokens=len(t))
    ops = SequenceMatcher(None, k, t, autojunk=False).get_opcodes()

    def settled(n: int) -> bool:
        # A replacement counts only between two stretches where the editions agree for at
        # least three tokens: elsewhere the two are merely written in a different order
        # (a subscript before or after its superscript), and a "difference" is an accident
        # of the alignment.
        before = n > 0 and ops[n - 1][0] == "equal" and ops[n - 1][2] - ops[n - 1][1] >= 3
        after = n + 1 < len(ops) and ops[n + 1][0] == "equal" and ops[n + 1][2] - ops[n + 1][1] >= 3
        return before and after

    for n, (op, i1, i2, j1, j2) in enumerate(ops):
        if op == "equal":
            s.matched += i2 - i1
        elif op == "replace" and i2 - i1 == j2 - j1 and i2 - i1 <= 3 and settled(n):
            for d in range(i2 - i1):
                a, b = k[i1 + d], t[j1 + d]
                if SYMBOL.match(a) and SYMBOL.match(b):
                    s.symbol_differences.append({
                        "page": kpages[i1 + d], "key": a, "transcription": b,
                        "context": " ".join(k[max(0, i1 + d - 6):i1 + d + 7])})
                else:
                    s.other_differences += 1
        else:
            s.other_differences += max(i2 - i1, j2 - j1)
    return s


def pages_of(printed: str) -> set[str]:
    """The printed pages an entry's range covers ("7-20", "[v]-[viii]", "45")."""
    a, _, b = str(printed).replace("[", "").replace("]", "").replace("–", "-").partition("-")
    a, b = a.strip(), (b or a).strip()
    if a.isdigit() and b.isdigit():
        return {str(n) for n in range(int(a), int(b) + 1)}
    return {a, b}


def score_entry(entry_xml: str, printed_pages: str, key: list[tuple[str, str]],
                key_map: dict[str, str] | None = None, book_map: dict[str, str] | None = None) -> Score:
    want = pages_of(printed_pages)
    return compare([(p, f) for p, f in key if p in want], ptx_math(entry_xml), key_map, book_map)


def report(scores: dict[str, Score], limit: int = 40) -> str:
    lines = ["| entry | key tokens | agreement | symbol differences | other |", "| --- | --- | --- | --- | --- |"]
    for eid, s in scores.items():
        lines.append(f"| {eid} | {s.key_tokens} | {s.agreement:.1%} | {len(s.symbol_differences)} | {s.other_differences} |")
    total = sum(len(s.symbol_differences) for s in scores.values())
    lines += ["", f"Symbol differences: {total}. Each is an error in the transcription, a correction the key "
              "made to the original, or a spelling the map does not know.", ""]
    shown = 0
    for eid, s in scores.items():
        for d in s.symbol_differences:
            if shown >= limit:
                break
            lines.append(f"- {eid}, p. {d['page']}: key `{d['key']}`, transcription `{d['transcription']}` "
                         f"(key: `{d['context']}`)")
            shown += 1
    if total > shown:
        lines.append(f"- … and {total - shown} more")
    return "\n".join(lines)


# ---------------------------------------------------------------- settled differences, and the key itself

def load_accepted(text: str | None) -> dict[tuple[str, str, str, str], int]:
    """Lines `entry | page | key | transcription | count | why`: differences already settled
    on the page image (the key is wrong, or the reviewer has ruled)."""
    out: dict[tuple[str, str, str, str], int] = {}
    for line in (text or "").splitlines():
        parts = [x.strip() for x in line.split("#", 1)[0].split("|")]
        if len(parts) >= 5 and parts[4].isdigit():
            out[(parts[0], parts[1], parts[2], parts[3])] = int(parts[4])
    return out


def drop_accepted(scores: dict[str, Score], accepted: dict[tuple[str, str, str, str], int]) -> int:
    """Take the settled differences out of the scores; returns how many were taken out."""
    left = dict(accepted)
    dropped = 0
    for eid, s in scores.items():
        keep = []
        for d in s.symbol_differences:
            k = (eid, d["page"], d["key"], d["transcription"])
            if left.get(k, 0) > 0:
                left[k] -= 1
                dropped += 1
            else:
                keep.append(d)
        s.symbol_differences = keep
    return dropped


def gutenberg_tex(number: str, cache) -> str:
    """The LaTeX source of a Project Gutenberg ebook (files/N/N-t.zip), kept in `cache`."""
    import io
    import urllib.request
    import zipfile
    from pathlib import Path
    cache = Path(cache)
    cache.mkdir(parents=True, exist_ok=True)
    f = cache / f"gutenberg-{number}.tex"
    if not f.exists():
        url = f"https://www.gutenberg.org/files/{number}/{number}-t.zip"
        with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "porism-worker"})) as r:
            z = zipfile.ZipFile(io.BytesIO(r.read()))
        name = next(n for n in z.namelist() if n.endswith(".tex"))
        f.write_bytes(z.read(name))
    return f.read_text(encoding="utf-8", errors="replace")


def score_book(book_dir, set_dir, cache, only: str | None = None, key_text: str | None = None) -> tuple[dict[str, Score], int]:
    """Score every entry of a book checkout against its scoring set (theon/evalsets/<book id>/:
    key.txt, key-map.txt, book-map.txt, accepted.txt).  Returns the scores and how many
    settled differences were left out."""
    from pathlib import Path
    from theon.catalog import load_yaml
    book_dir, set_dir = Path(book_dir), Path(set_dir)
    read = lambda name: (set_dir / name).read_text() if (set_dir / name).exists() else None
    if key_text is None:
        source = (read("key.txt") or "").strip()
        if source.startswith("gutenberg:"):
            key_text = gutenberg_tex(source.split(":", 1)[1], cache)
        else:
            key_text = (set_dir / source).read_text(encoding="utf-8", errors="replace")
    key = tex_math(key_text)
    survey = load_yaml((book_dir / "survey.yml").read_text()) or {}
    scores: dict[str, Score] = {}
    for e in survey.get("contents") or []:
        eid = str(e.get("id"))
        f = book_dir / "source" / "entries" / f"{eid}.ptx"
        if (only and eid != only) or not f.exists() or "Not yet transcribed" in f.read_text():
            continue
        scores[eid] = score_entry(f.read_text(), str(e.get("pages") or ""), key,
                                  load_map(read("key-map.txt")), load_map(read("book-map.txt")))
    return scores, drop_accepted(scores, load_accepted(read("accepted.txt")))
