"""Checks that cost no tokens, run on an entry before any reviewer is paid to read it.

Each returns findings in the reviewers' own form (see prompts/review.md), so that the fixing
agent settles them on the page image with the reviewers' findings, and so that they appear
as warnings on the entry's pull request:

  - OCR damage: a word the book never uses, one letter away (c/e, b/h, u/n) from a word it
    uses often ("cquation", "tbat", "iu").  The vocabulary is the scan's own text, so the
    check needs no dictionary and works in any language.
  - displays: pages where the scan sets formulas on lines of their own and the
    transcription has no display, or far fewer over the whole entry.  Pages of tables,
    figures or index entries are left out: their lines are short and set apart as well.
  - symbols: relation commands the entry uses that the book's conventions do not name.
  - macros: a macro the entry defines differently from one already in the book.

A sign or a word that an earlier review of the same book looked up and found right is not
asked about again (`settled`).

Only the displays and macros are reported (`all_findings`).  The suspect words and the
unnamed relation signs were nearly always right on the page: of about 290 such findings, 2
led to a fix, and a reviewer had reported both.  Their functions stay, unreported.
"""
from __future__ import annotations

import csv
import io
import re
from collections import Counter

PAGE_COMMENT = re.compile(r"<!--\s*page\s+(\[?[0-9ivxlcdm]+\]?)\s*\(PDF\s+(\d+)\)[^>]*?-->", re.I)
WORD = re.compile(r"[^\W\d_]+")
# Letters Tesseract confuses when the type is worn: an e whose bar has not printed reads as c,
# an h with a closed bowl as b, an n as u.  Each pair is tried in both directions.
CONFUSIONS = (("c", "e"), ("b", "h"), ("u", "n"))
# What the reviewers' rules call look-alike relation signs, as LaTeX commands.
RELATIONS = {
    "prec", "succ", "preceq", "succeq", "preccurlyeq", "succcurlyeq", "precsim", "succsim",
    "asymp", "sim", "simeq", "approx", "cong",
    "leq", "geq", "le", "ge", "leqslant", "geqslant", "leqq", "geqq", "ll", "gg", "lesssim", "gtrsim",
}
# The same sign under two names: naming either in the conventions covers both.
SAME = ({"le", "leq"}, {"ge", "geq"})
# How a transcriber's comment says that an odd spelling is the page's own.
KEPT = re.compile(r"misprint|\b(?:as|so) printed\b", re.I)


def finding(pdf_page, where: str, kind: str, severity: str, transcribed: str, scan_shows: str,
            confidence: str = "medium") -> dict:
    return {"pdf_page": pdf_page, "where": where, "kind": kind, "severity": severity,
            "transcribed": transcribed, "scan_shows": scan_shows, "confidence": confidence}


def strip_tags(xml_text: str) -> str:
    """The entry's words, without comments, tags or mathematics."""
    text = re.sub(r"<!--.*?-->", " ", xml_text, flags=re.S)
    text = re.sub(r"<(m|md|mrow|me|men)\b[^>]*>.*?</\1>", " ", text, flags=re.S)
    return re.sub(r"<[^>]+>", " ", text)


def settled(reviews: list[dict]) -> tuple[set[str], set[str]]:
    """(signs, words) that these checks reported in the book's other entries and the fixing
    agent, looking at the page, found right: LaTeX commands and lower-case words.

    Only the decision's `where` counts, which names what was asked about; its `note` may name
    the wrong reading too.  A word kept because the page misprints it settles nothing: the
    same letters in another entry may be a misreading."""
    signs: set[str] = set()
    words: set[str] = set()
    for review in reviews:
        for d in review.get("decisions") or []:
            if not isinstance(d, dict) or d.get("verdict") != "rejected" or "checks" not in (d.get("reviewers") or []):
                continue
            where = str(d.get("where") or "")
            signs |= _commands(where) & RELATIONS
            if not KEPT.search(f"{where} {d.get('note') or ''}"):
                words |= {w.lower() for q in re.findall(r"""["“'‘]([^"”'’]+)["”'’]""", where) for w in WORD.findall(q)}
    return signs, words


def by_page(entry_xml: str) -> list[tuple[int | None, str]]:
    """The entry cut at its `<!-- page N (PDF M) -->` comments: (PDF page, source from there on).
    What comes before the first comment has page None."""
    out: list[tuple[int | None, str]] = []
    last, page = 0, None
    for m in PAGE_COMMENT.finditer(entry_xml):
        out.append((page, entry_xml[last:m.start()]))
        last, page = m.end(), int(m.group(2))
    out.append((page, entry_xml[last:]))
    return [(p, chunk) for p, chunk in out if chunk.strip()]


# ---------------------------------------------------------------- OCR damage

def vocabulary(book_text: str) -> Counter:
    return Counter(w.lower() for w in WORD.findall(book_text))


def _variants(word: str):
    for a, b in CONFUSIONS:
        for x, y in ((a, b), (b, a)):
            for i, ch in enumerate(word):
                if ch == x:
                    yield word[:i] + y + word[i + 1:]


def damaged_word(word: str, vocab: Counter) -> str | None:
    """The word this one is probably a damaged reading of, or None.

    A word is suspect when the book's own text hardly knows it and knows, many times, a word
    one confusable letter away.  Short words need far more evidence: "be" and "he" are both
    words, and both are common, so neither is ever reported."""
    w = word.lower()
    if len(w) < 2 or vocab[w] > 2:
        return None
    need = 15 if len(w) <= 3 else 5 if len(w) < 8 else 3
    best, count = None, 0
    for v in _variants(w):
        # The damaged form may itself be in the scan's text a few times (it is where the
        # transcription got it); the right form must be far commoner.
        ratio = 3 if len(w) >= 8 else 10
        if vocab[v] >= need and vocab[v] >= ratio * max(vocab[w], 1) and vocab[v] > count:
            best, count = v, vocab[v]
    if best is None and len(w) >= 6:
        # Two damaged letters in a long word ("considcrations" is one; "cquatious" would be two).
        for v in _variants(w):
            for v2 in _variants(v):
                if v2 != w and vocab[v2] >= 3 and vocab[v2] > count:
                    best, count = v2, vocab[v2]
    return best


def ocr_damage(entry_xml: str, book_text: str, known: set[str] = frozenset()) -> list[dict]:
    """One finding for each suspect word, naming every page it stands on.  `known`: words an
    earlier review of the book found right."""
    vocab = vocabulary(book_text)
    # An odd spelling the transcriber has already confirmed on the page and kept, with a comment
    # that quotes it (`<!-- As printed: "tban" -->`), is not reported.
    kept = {w.lower() for c in re.findall(r"<!--(.*?)-->", entry_xml, flags=re.S) if KEPT.search(c)
            for q in re.findall(r'["“]([^"”]+)["”]', c) for w in WORD.findall(q)}
    # Not the book's words: the transcriber's descriptions of figures, and quotations in a
    # language of which the book's vocabulary knows little.  Their page comments stay.
    text = re.sub(r"<(description|shortdescription|foreign)\b[^>]*>.*?</\1>",
                  lambda m: " ".join(c.group(0) for c in PAGE_COMMENT.finditer(m.group(0))) or " ", entry_xml, flags=re.S)
    found: dict[str, tuple[str, list[int | None]]] = {}
    for page, chunk in by_page(text):
        for word in WORD.findall(strip_tags(chunk)):
            if word[:1].isupper() and len(word) <= 3:
                continue                                   # initials, roman numerals
            if word.lower() in kept or word.lower() in known:
                continue
            right = damaged_word(word, vocab)
            if right:
                pages = found.setdefault(word, (right, []))[1]
                if page not in pages:
                    pages.append(page)
    out = []
    for word, (right, pages) in found.items():
        also = f" (also on PDF {', '.join(map(str, pages[1:]))})" if len(pages) > 1 else ""
        out.append(finding(pages[0], f'the word "{word}"{also}', "text", "minor", word,
                           f'probably "{right}", which the book prints {vocab[right]} times; '
                           f'"{word}" looks like OCR damage (check the page)'))
    return out


# ---------------------------------------------------------------- displays

def display_lines(tsv_text: str, pages: range) -> dict[int, int]:
    """For each PDF page, how many formulas the scan seems to set on lines of their own.

    A display is one or more neighbouring lines that are indented on both sides of the page's
    text block and read badly by the OCR (mathematics reads badly; a centred heading reads
    well).  This undercounts and overcounts; it is used only to notice a transcription with
    no displays where the page clearly has some."""
    lines: dict[tuple[int, str, str], list[tuple[int, int, float, str]]] = {}
    for row in csv.DictReader(io.StringIO(tsv_text), delimiter="\t"):
        try:
            p = int(row["page"])
            left, width, conf = int(row["left"]), int(row["width"]), float(row["conf"])
            top = int(row["top"])
        except (KeyError, ValueError, TypeError):
            continue
        if p in pages and (row.get("text") or "").strip():
            lines.setdefault((p, row.get("block", ""), row.get("line", "")), []).append(
                (left, left + width, conf, (row.get("text") or "") + f"\t{top}"))
    per_page: dict[int, list[tuple[int, int, int, float, int, bool]]] = {}
    for (p, _, _), ws in lines.items():
        top = min(int(w[3].rsplit("\t", 1)[1]) for w in ws)
        texts = [w[3].rsplit("\t", 1)[0] for w in ws]
        mathy = any(re.search(r"[=<>+\d]", t) for t in texts)
        per_page.setdefault(p, []).append((min(w[0] for w in ws), max(w[1] for w in ws), top,
                                           sum(w[2] for w in ws) / len(ws), len(ws), mathy))
    out: dict[int, int] = {}
    for p in pages:
        ls = sorted(per_page.get(p, []), key=lambda l: l[2])
        full = [l for l in ls if l[4] >= 7]
        if len(full) < 4:
            out[p] = 0
            continue
        lefts, rights = sorted(l[0] for l in full), sorted(l[1] for l in full)
        L, R = lefts[len(lefts) // 4], rights[(3 * len(rights)) // 4]
        inset = 0.10 * (R - L)
        count, prev_top = 0, None
        for left, right, top, conf, n, mathy in ls:
            # Not the running head or the page number: the first and last lines of the page.
            if (left, right, top) in ((ls[0][0], ls[0][1], ls[0][2]), (ls[-1][0], ls[-1][1], ls[-1][2])):
                continue
            if left >= L + inset and right <= R - inset and mathy and conf < 85:
                if prev_top is None or top - prev_top > 90:        # a new display, not its next line
                    count += 1
                prev_top = top
        out[p] = count
    return out


def set_apart(chunk: str) -> bool:
    """Whether a page's transcription holds a table, a figure or a long list (an index).  Their
    headings, rows, axis labels and captions are short lines too, which the scan's layout
    does not tell from formulas."""
    return bool(re.search(r"<(row|image|figure)\b", chunk)) or len(re.findall(r"<li\b", chunk)) >= 20


def display_gaps(entry_xml: str, tsv_text: str, pages: range) -> list[dict]:
    expect = display_lines(tsv_text, pages)
    have: Counter = Counter()
    for page, chunk in by_page(entry_xml):
        if page is not None:
            have[page] += len(re.findall(r"<md\b", chunk))
            if set_apart(chunk):
                expect[page] = 0
    out: list[dict] = []
    total_expect, total_have = sum(expect.values()), sum(have.values())
    # The first and last pages are often shared with a neighbouring entry, whose displays
    # the scan's count would include: only the inner pages are judged one by one.
    for p in list(pages)[1:-1]:
        if expect.get(p, 0) >= 3 and have[p] == 0:
            out.append(finding(p, "the whole page", "structure", "meaning", "no display (<md>) on this page",
                               f"about {expect[p]} formulas set on lines of their own; a formula the "
                               f"original displays must be a display, not inline", "medium"))
    if not out and total_expect >= 8 and total_have < 0.4 * total_expect:
        out.append(finding(pages.start, "the whole entry", "structure", "meaning",
                           f"{total_have} displays in the entry",
                           f"about {total_expect} formulas set on lines of their own across PDF "
                           f"{pages.start}-{pages.stop - 1}; check each page's displays", "low"))
    return out


# ---------------------------------------------------------------- symbols and macros

def _commands(text: str) -> set[str]:
    return set(re.findall(r"\\([A-Za-z]+)", text))


def _math(entry_xml: str) -> str:
    return " ".join(m.group(2) for m in re.finditer(r"<(m|md|mrow|me|men)\b[^>]*>(.*?)</\1>", entry_xml, flags=re.S))


def unruled_symbols(entry_xml: str, conventions_md: str | None, known: set[str] = frozenset()) -> list[dict]:
    """Relation commands (and book macros used as relations are not known here) that the
    entry uses and the conventions do not name.  Nothing to say while the book has no
    conventions, or conventions that rule on no relation sign at all.  `known`: signs an
    earlier review of the book looked up and found right."""
    if not conventions_md:
        return []
    named = _commands(conventions_md)
    if not named & RELATIONS:
        return []
    named |= known
    for group in SAME:
        if named & group:
            named |= group
    used = _commands(_math(re.sub(r"<!--.*?-->", " ", entry_xml, flags=re.S))) & RELATIONS
    out = []
    for cmd in sorted(used - named):
        page = next((p for p, chunk in by_page(entry_xml) if re.search(rf"\\{cmd}(?![A-Za-z])", chunk)), None)
        out.append(finding(page, f"every \\{cmd} in the entry", "convention", "minor", f"\\{cmd}",
                           f"the book's conventions name no \\{cmd}: either the glyph is one the "
                           f"conventions write another way, or it is a new sign that needs a rule", "medium"))
    return out


MACRO = re.compile(r"\\(?:re)?newcommand\s*\{?\\([A-Za-z]+)\}?(.*)$|\\DeclareMathOperator\*?\s*\{?\\([A-Za-z]+)\}?(.*)$")


def macro_clashes(lines: list[str]) -> list[str]:
    """Names defined more than once with different bodies, among a book's macro lines."""
    bodies: dict[str, set[str]] = {}
    for line in lines:
        m = MACRO.match(line.strip())
        if m:
            name, body = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
            bodies.setdefault(name, set()).add(re.sub(r"\s+", "", body))
    return sorted(name for name, b in bodies.items() if len(b) > 1)


def all_findings(entry_xml: str, *, book_text: str | None, tsv_text: str | None, pages: range,
                 conventions_md: str | None, reviews: list[dict] | None = None) -> list[dict]:
    """`reviews`: the reviews of the book's other entries (transcription/review/*.yml).

    Neither `ocr_damage` nor `unruled_symbols` is run (see the module's docstring), so
    `book_text`, `conventions_md` and `reviews` are no longer read; callers may still pass them."""
    out: list[dict] = []
    if tsv_text:
        out += display_gaps(entry_xml, tsv_text, pages)
    return out
