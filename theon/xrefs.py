"""Links for the references that were left as comments.

An entry is transcribed before the entries it refers to may exist, so a reference into another
entry is written as printed, with a comment that says what it means:

    by § 5·32<!-- XREF: ch5, § 5·32 -->

Once the target is transcribed this pass makes the link, with no agent and no tokens:

    by <xref ref="ch5-section-weierstrass" text="custom">§ 5·32</xref>

It links only when nothing is left to judgment: the comment names one entry of the book, that
entry has exactly one element whose `<!-- Original: ... -->` label is the one named (or the
comment gives the target's xml:id), and the printed words just before the comment carry the
same number.  The printed words are never changed; they become the link's text.  Everything
else stays as it is, with the reason (see `Left`), for a later run or a person.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from theon.markup import ID_ATTR, Unbalanced, open_elements

PLACEHOLDER = "Not yet transcribed"
COMMENT = re.compile(r"<!--\s*XREF:\s*(.*?)\s*-->", re.S)
# The label comment and the element it stands before, other comments between them allowed (a
# lookahead, so that each of two label comments in a row is read).
ORIGINAL = re.compile(r"<!--\s*Original:\s*((?:(?!-->).)*?)\s*-->(?=(?:\s*<!--(?:(?!-->).)*-->)*\s*"
                      r"<([A-Za-z][\w-]*)((?:[^<>\"']|\"[^\"]*\")*)>)", re.S)
# A printed number: 12, 5·32, A·12, 364a, 1'.
NUM = r"(?:[A-Z]·)?\d+(?:·\d+)*(?:[a-z](?![a-z]))?'*"
SEP = r"\s*(?:,\s*(?:and|et|und|or)?|and|et|und|or|to|[-–—])\s*"
NUMS = rf"{NUM}(?:{SEP}{NUM})*"
OUTSIDE = re.compile(r"not in this (?:book|volume)|outside this book|in a later volume|\bVol(?:ume|\.)\s*(?:I|II|III|\d)\b", re.I)

DIVISIONS = {"section", "subsection", "subsubsection", "paragraphs", "chapter", "appendix"}
STATEMENTS = {"theorem", "proposition", "lemma", "corollary", "definition", "axiom", "principle"}
DISPLAYS = {"md", "mrow"}


@dataclass(frozen=True)
class Kind:
    """One kind of numbered thing: how a comment names it, and how the page prints it."""
    named: str          # the comment's word for it, before its numbers
    printed: str        # the page's word for it, before its number
    slug: str = ""      # for an xml:id made here, where the target has none ("" = make none)


ROMAN_BOOK = r"(?:[IVX]+\.\s*)?"
KINDS: dict[str, Kind] = {
    "sec": Kind(r"§§?", r"§§?"),
    "art": Kind(r"\b(?:[Aa]rt(?:icle)?s?|[Aa]rtt|Nos?)\.?", r"\b(?:[Aa]rt(?:icle)?s?|[Aa]rtt|Nos?)\.?"),
    "prop": Kind(r"\bProp(?:osition)?s?\.?", rf"(?:\bProp(?:osition)?s?\.?\s*{ROMAN_BOOK}|\b[IVX]+\.)"),
    "thm": Kind(r"\bTheorems?", r"\bTheorems?"),
    "fig": Kind(r"\bFigs?\.?", r"\b[Ff]igs?\."),
    "fn": Kind(r"\b(?:foot)?notes?", r"\b(?:foot)?notes?"),
    "eq": Kind(r"\b(?:[Rr]elation|[Ff]ormula|[Ee]quation)(?:s|e)?", r"\b(?:[Rr]elation|[Ff]ormula|[Ee]quation)(?:s|e)?", "eq"),
    "ex": Kind(r"\b(?:Exs?\.|[Ee]xamples?|[Ee]xercises?)", r"\b(?:Exs?\.|[Ee]xamples?|[Ee]xercises?)"),
    "star": Kind(r"[*∗]", r"[*∗]"),
}
# Words before a bare number that make it something else's number.
OTHERS_NUMBER = re.compile(r"(?:\b(?:pp?|pages?|vols?|ll?|lines?|exs?|examples?|exercises?|figs?|theorems?|cor|corollary|notes?|"
                           r"footnotes?|props?|propositions?|chap|chapter|ch|arts?|artt|nos?|equations?|tome|bd|ed)\.?|§)\s*$", re.I)
# White space and dashes the transcription writes as markup.
GAP = r"(?:\s|<nbsp/>|&#160;|&#xa0;)*"


@dataclass(frozen=True)
class Target:
    entry: str
    xml_id: str | None
    at: int                 # where its start tag begins in the entry's source
    tag: str


@dataclass
class Link:
    entry: str
    line: int
    printed: str
    ref: str
    comment: str


@dataclass
class Left:
    entry: str
    line: int
    comment: str
    reason: str


@dataclass
class Result:
    texts: dict[str, str]
    links: list[Link] = field(default_factory=list)
    left: list[Left] = field(default_factory=list)
    ids_added: list[str] = field(default_factory=list)

    def changed(self, before: dict[str, str]) -> list[str]:
        return sorted(e for e, t in self.texts.items() if t != before[e])


class Unresolved(Exception):
    pass


NO_ENTRY = "names no entry of the book, or more than one"
PAGE_ONLY = "a page number, with nothing to say which element of the page is meant"


# ---------------------------------------------------------------- what the book holds

def original_labels(label: str, tag: str) -> list[tuple[str, str]]:
    """The (kind, number) names an `Original` comment gives the element after it."""
    label = " ".join(label.split())
    if re.search(r"stated in the summary|\bquoted\b", label):
        return []                 # a statement repeated from where it really stands
    def first(pattern: str) -> list[str]:
        m = re.match(rf"(?:{pattern})\s*\(?({NUMS})\)?(?=$|[\s.,;:(])", label)
        return re.findall(NUM, m.group(1)) if m else []
    out: list[tuple[str, str]] = []
    if tag in DIVISIONS:
        out += [("sec", n) for n in first("§")[:1]] + [("art", n) for n in first(r"[Aa]rt(?:icle)?\.?")[:1]]
        m = re.match(rf"({NUM})\.(?=$|\s)", label)
        if m:
            out += [("sec", m.group(1)), ("art", m.group(1))]
    if tag in STATEMENTS:
        out += [("prop", n) for n in first("Propositions?")] + [("thm", n) for n in first("Theorem")[:1]]
    if tag in DISPLAYS or tag == "p":
        out += [("eq", n) for n in first("formula")[:1]]
    if tag in DISPLAYS:
        m = re.match(rf"\(?({NUM})\)(?=$|[\s.,;:])", label)
        if m:
            out.append(("eq", m.group(1)))
    if tag == "figure":
        out += [("fig", n) for n in first(r"Fig\.?")[:1]]
    if tag == "fn":
        out += [("fn", n) for n in first("footnote")[:1]]
    if tag in ("exercise", "example"):
        out += [("ex", n) for n in first(r"(?:Ex\.|Exercise|Example)")[:1]]
    m = re.match(rf"[*∗]({NUM})(?=$|[\s.,;:(])", label)
    if m and tag not in DISPLAYS:
        out.append(("star", m.group(1)))
    return out


def roman(n: int) -> str:
    from theon.checks import int_to_roman
    return int_to_roman(n)


class Book:
    def __init__(self, texts: dict[str, str], numbers: dict[str, str] | None = None):
        self.texts = texts
        self.numbers = {e: str(n) for e, n in (numbers or {}).items() if n}
        self.waiting = {e for e, t in texts.items() if PLACEHOLDER in t}
        self.root: dict[str, str] = {}
        self.ids: dict[str, str] = {}                      # xml:id -> entry
        self.labels: dict[str, dict[tuple[str, str], list[Target]]] = {}
        for eid, text in texts.items():
            bare = re.sub(r"<!--.*?-->", lambda m: " " * len(m.group(0)), text, flags=re.S)
            found = ID_ATTR.findall(bare)
            self.root[eid] = found[0] if found else eid
            self.ids.update({i: eid for i in found})
            table: dict[tuple[str, str], list[Target]] = {}
            for m in ORIGINAL.finditer(text):
                got = ID_ATTR.search(m.group(3))
                t = Target(eid, got.group(1) if got else None, m.start(2) - 1, m.group(2))
                if t.tag == "md" and not got:
                    # The label is often on the display's one line that carries the number.
                    rows = re.findall(r'<mrow\b[^<>]*\bxml:id="([^"]*)"', text[t.at:text.find("</md>", t.at)])
                    if rows:
                        t = Target(eid, rows[0] if len(rows) == 1 else None, t.at, t.tag)
                for key in original_labels(m.group(1), m.group(2)):
                    table.setdefault(key, []).append(t)
            self.labels[eid] = table

    def chapter_number(self, eid: str) -> int | None:
        """The entry's number as printed ("VII", "7"), or the one in its id."""
        from theon.checks import roman_to_int
        n = self.numbers.get(eid, "").strip(". ")
        if n.isdigit():
            return int(n)
        if re.fullmatch(r"[IVXLC]+", n, re.I):
            return roman_to_int(n)
        m = re.fullmatch(r"[a-z]+-?(\d+)", eid)
        return int(m.group(1)) if m and not n else None


# ---------------------------------------------------------------- what a comment names

def entry_named(part: str, book: Book) -> str | None:
    """The one entry a comment names, or None."""
    ids = book.texts
    sure = [m for m in re.findall(r"\bentry\s+\"?([a-z0-9-]+)", part) if m in ids]
    if not sure:
        tokens = re.findall(r"(?<![\w-])[a-z][a-z0-9-]*(?![\w-])", part)
        # An id that is also a plain word ("index", "introduction") counts only in first place.
        sure = [t for i, t in enumerate(tokens) if t in ids
                and (re.search(r"[\d-]", t) or part.startswith(t))]
    if not sure:
        first = re.match(r"[A-Za-z]+", part)
        if first and first.group(0).lower() == "bibliography" and "bibliography" in ids:
            sure = ["bibliography"]
    return sure[0] if len(set(sure)) == 1 else None


def labels_named(part: str) -> list[tuple[str, list[str]]]:
    """The numbered things a comment names, by kind, in order: [("sec", ["5·4", "2·53"])]."""
    out: list[tuple[str, list[str]]] = []
    for kind, k in KINDS.items():
        for m in re.finditer(rf"{k.named}\s*\(?({NUM}\)?(?:{SEP}(?:{k.named})?\s*\(?{NUM}\)?)*)", part):
            nums = re.findall(NUM, m.group(1))
            if kind == "star":                  # *50·64·65 is Principia's short form of *50·64 and *50·65
                nums = [x for n in nums for x in star_numbers(n)]
            out.append((kind, list(dict.fromkeys(nums))))
    return out


def star_numbers(n: str) -> list[str]:
    head, *rest = n.split("·")
    return [f"{head}·{r}" for r in rest] if rest else [head]


def number_in_id(xml_id: str) -> tuple[str, str] | None:
    """The kind and number an xml:id spells out: ch9-sec-85, ch8-art-15, star-9-prop-9-13."""
    m = re.search(r"-prop-(\d+)-(\d+)$", xml_id)
    if m:
        return "star", f"{m.group(1)}·{m.group(2)}"
    m = re.search(r"-(sec|section|art|prop|theorem|thm|fig|figure|fn|eq)-(\d+)$", xml_id)
    if not m:
        return None
    return {"section": "sec", "theorem": "thm", "figure": "fig"}.get(m.group(1), m.group(1)), m.group(2)


def slug(name: str) -> str:
    import unicodedata
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-")


def targets_named(part: str, book: Book) -> list[tuple[str, dict[str, Target]]]:
    """What one part of a comment points to: [(kind, {number: target})], for the printed
    words to be matched against.  Raises Unresolved, with the reason, when it is not settled."""
    if re.search(r"\b(?:probably|possibly|perhaps|not identified|unclear)\b", part, re.I):
        raise Unresolved("the comment itself is not sure of the target")
    if OUTSIDE.search(part):
        raise Unresolved("outside this book")
    explicit = [t for t in re.findall(r"(?<![\w-])[a-z][a-z0-9-]*[a-z0-9](?![\w-])", part)
                if t in book.ids and t not in book.texts]
    entry = entry_named(part, book) or (book.ids[explicit[0]] if len({book.ids[t] for t in explicit}) == 1 else None)
    if entry is None:
        raise Unresolved(PAGE_ONLY if re.search(r"\bpages? \[?\w", part) else NO_ENTRY)
    if entry in book.waiting:
        raise Unresolved("its target is not transcribed yet")
    whole = Target(entry, book.root[entry], 0, "")
    plain = re.sub(r"\((?:PDF|ch\d)[^)]*\)|\bPDF \d+", " ", part)
    if entry == "bibliography":
        m = re.search(rf"([^\W\d][\w .-]*?)\s*\[({NUMS})\]", re.sub(r"^\s*[Bb]ibliography,?\s*", "", plain))
        got = {n: f"{entry}-{slug(m.group(1))}-{n}" for n in re.findall(NUM, m.group(2))} if m else {}
        if list(got) == ["1"] and got["1"] not in book.ids:        # an author's only work, not a list
            got = {"1": got["1"].removesuffix("-1")}
        if got and all(i in book.ids for i in got.values()):
            return [("bib", {n: Target(entry, i, 0, "") for n, i in got.items()})]
        raise Unresolved("no such item in the bibliography")
    if re.search(r"§§?\s*[IVX]+\b", plain):
        raise Unresolved("names a division by a Roman numeral")
    out: list[tuple[str, dict[str, Target]]] = []
    trouble: list[str] = []
    for kind, numbers in labels_named(plain):
        got: dict[str, Target] = {}
        for n in numbers:
            tail = "-" + re.sub(r"[·']", "-", n).strip("-")
            by_id = [i for i in explicit if i.endswith(tail)]
            here = book.labels[entry].get((kind, n), [])
            if len(by_id) == 1:
                got[n] = Target(entry, by_id[0], 0, "")
            elif len(here) == 1:
                got[n] = here[0]
            elif not here and kind == "star" and entry.endswith(tail):
                got[n] = whole                                       # *56 in star-56: the entry itself
            else:
                trouble.append(f"{entry} has {'no' if not here else len(here)} element(s) labelled "
                               f"{KIND_WORD.get(kind, kind)} {n}")
                break
        else:
            out.append((kind, got))
    divisions = [t for k, g in out if k in ("sec", "art") for t in g.values()]
    if len(divisions) == 1:
        # "§ 210, Ex. 4": the exercise or equation must stand in that division, not merely be the
        # only one of that number the entry labels.
        out = [(k, g) for k, g in out if k in ("sec", "art") or all(inside(t, divisions[0], book) for t in g.values())]
    if not out and not trouble:
        spelled = [(number_in_id(i), i) for i in explicit]
        out = [(k[0], {k[1]: Target(entry, i, 0, "")}) for k, i in spelled if k]
        if not out and len(explicit) == 1:
            out = [("page-only", {"": Target(entry, explicit[0], 0, "")})]
    if not out and trouble:
        raise Unresolved(trouble[0])
    page = re.search(r"\bpage (\[?[0-9ivxlc]+\]?)(?![-–\w])", part)
    if page and len(out) == 1 and len(out[0][1]) == 1:
        # The page may print only the page number of the one thing the comment names.
        out.append(("page", {page.group(1): next(iter(out[0][1].values()))}))
    out = [(k, g) for k, g in out if k != "page-only"]
    if not out:
        if re.search(r"\bpages? \[?\w", part):
            raise Unresolved(PAGE_ONLY)
        out = [("entry", {entry: whole})]
    return out


def inside(t: Target, division: Target, book: Book) -> bool:
    return bool(t.at) and t.entry == division.entry and division.xml_id in [
        i for _, i in open_elements(book.texts[t.entry], t.at)]


KIND_WORD = {"sec": "§", "art": "article", "prop": "Proposition", "thm": "Theorem", "fig": "Fig.",
             "fn": "footnote", "eq": "equation", "ex": "exercise or example", "star": "*"}


# ---------------------------------------------------------------- the printed words

INLINE = r"<(?:nbsp|ndash|mdash|degree)/>"
REACH = 45          # how far before the comment, in characters, the printed number may stand


def printed_tail(text: str, at: int) -> int:
    """Where the plain printed words that end at `at` begin: after the last tag or comment that
    is not a space or a dash."""
    i = at
    while i > 0 and at - i < 400:
        j = text.rfind(">", 0, i)
        if j < 0:
            return 0
        k = text.rfind("<", 0, j)
        if not re.fullmatch(INLINE, text[k:j + 1]):
            return j + 1
        i = k
    return i


def find_printed(kind: str, number: str, tail: str, book: Book) -> tuple[int, int] | None:
    """The last place in `tail` that prints this label, as a span, or None."""
    n = re.escape(number)
    after = r"(?![\d'])(?!·\d)(?!\.\d)"
    if kind == "entry":
        want = book.chapter_number(number)
        if want is None:
            return None
        num = rf"(?:{roman(want)}|{want})(?![\w·])"
        found = list(re.finditer(rf"\b(?:Chapter|Chap\.|Ch\.|Chapitre|Kapitel|Kap\.|Capitel|Sectio|Sect\.){GAP}{num}", tail, re.I))
        found = found or list(re.finditer(rf"(?<![\w.]){roman(want).upper()}$", tail))
    elif kind == "page":
        found = list(re.finditer(rf"\b(?:pp?\.|pages?|Pages?|P\.){GAP}{n}(?![\w])", tail))
    elif kind == "bib":
        found = list(re.finditer(rf"(?<![\d·]){n}{after}", tail))
    else:
        found = list(re.finditer(rf"(?:{KINDS[kind].printed}){GAP}\(?{n}{after}\)?", tail))
        if not found:
            found = [m for m in re.finditer(rf"(?<![\w·^{{])(?<!\d\.)\(?{n}{after}\)?(?![A-Za-z])", tail)
                     if not OTHERS_NUMBER.search(tail[:m.start()])]
    if not found or len(tail) - found[-1].end() > REACH:
        return None
    a, b = found[-1].span()
    piece = tail[a:b]
    if piece.count("(") > piece.count(")"):          # keep brackets whole, inside or outside
        a += piece.startswith("(")
    elif piece.count(")") > piece.count("(") and tail[:a].count("(") > tail[:a].count(")"):
        b -= 1                                       # "(by 76)": the bracket closes the remark, not the number
    return a, b


def star_series(numbers: list[str], tail: str) -> dict[str, tuple[int, int]] | None:
    """*50·64·65 as Principia prints several propositions of one number: a span for each."""
    for m in reversed(list(re.finditer(r"[*∗](\d+)((?:·\d+){2,})", tail))):
        parts = [(f"{m.group(1)}·{s.group(1)}", s.span()) for s in re.finditer(r"·(\d+)", m.group(2))]
        if {p for p, _ in parts} == set(numbers) and len(tail) - m.end() <= REACH:
            off = m.start(2)
            return {p: (m.start() if i == 0 else off + a, off + b) for i, (p, (a, b)) in enumerate(parts)}
    return None


def math_number(kind: str, source: str) -> str | None:
    """The number a formula prints, where the book writes such labels as mathematics:
    `{}^{60}` for a footnote's mark, `{\\ast}115{\\cdot}502` for a proposition."""
    if kind == "fn":
        m = re.fullmatch(r"(?:\{\})?\^\{?(\d+[a-z]?)\}?", source.strip())
        return m.group(1) if m else None
    if kind == "star":
        s = source.replace("\\ast", "*").replace("\\cdot", "·")
        s = re.sub(r"[{}\s]", "", s)
        return s[1:] if re.fullmatch(rf"\*{NUM}", s) else None
    return None


def spans(text: str, at: int, named: list[tuple[str, dict[str, Target]]], book: Book) -> list[tuple[int, int, Target]]:
    """The printed words before the comment at `at`, with what each links to."""
    m = re.search(r"<m>([^<]*)</m>[.,;:\s]*$", text[max(0, at - 200):at])
    if m:
        for kind, got in named:
            n = math_number(kind, m.group(1))
            if n in got and len(got) == 1:
                off = max(0, at - 200)
                return [(off + m.start(), off + m.start() + len(f"<m>{m.group(1)}</m>"), got[n])]
    start = printed_tail(text, at)
    tail = text[start:at]
    out: list[tuple[int, int, Target]] = []
    for kind, got in named:
        if kind == "page" and out:
            continue
        if kind == "star" and len(got) > 1:
            series = star_series(list(got), tail)
            if series:
                out += [(start + a, start + b, got[n]) for n, (a, b) in series.items()]
                continue
        found = {n: find_printed(kind, n, tail, book) for n in got}
        if any(f is None for f in found.values()):
            continue
        new = [(start + f[0], start + f[1], got[n]) for n, f in found.items() if f]
        if all(b <= c or d <= a for a, b, _ in new for c, d, _ in out):
            out += new
    out.sort(key=lambda s: s[:2])
    if any(b > c for (_, b, _), (c, _, _) in zip(out, out[1:])):
        return []
    return out


# Where a link may not stand: PreTeXt allows none, or (in a title) prints it without the link.
NO_LINK_IN = {"title", "xref", "url", "m", "md", "mrow", "me", "men", "c", "h", "idx", "notation", "image", "description",
              "shorttitle", "plaintitle"}


def may_link(text: str, at: int) -> bool:
    try:
        return not NO_LINK_IN & {t for t, _ in open_elements(text, at)}
    except Unbalanced:
        return False


# ---------------------------------------------------------------- the pass

def link(texts: dict[str, str], *, numbers: dict[str, str] | None = None, only: set[str] | None = None,
         within: bool = False) -> Result:
    """Turn what can be settled of the XREF comments in `texts` (entry id: source) into links.
    `numbers`: each entry's printed number, from the survey.  `only`: leave the comments of
    other entries alone.  `within`: only link to targets in the same entry."""
    book = Book(texts, numbers)
    out = Result(dict(texts))
    edits: dict[str, list[tuple[int, int, str]]] = {}
    made: dict[tuple[str, int], str] = {}               # ids given to targets that had none

    def new_id(t: Target) -> str | None:
        """An xml:id for a display or formula that has none, from its label; None when it has no
        such label or the id is taken."""
        number = next((n for (k, n), ts in book.labels[t.entry].items() if k == "eq" and t in ts), None)
        if number is None:
            return None
        made_id = f"{t.entry}-eq-{slug(number.replace(chr(39), '-prime'))}"
        return None if made_id in book.ids else made_id

    def ref(t: Target) -> str:
        key = (t.entry, t.at)
        if not t.xml_id and key not in made:
            made[key] = new_id(t) or ""
            book.ids[made[key]] = t.entry
            out.ids_added.append(made[key])
            at = t.at + 1 + len(t.tag)
            edits.setdefault(t.entry, []).append((at, at, f' xml:id="{made[key]}"'))
        return t.xml_id or made[key]

    def linkable(t: Target) -> bool:
        return bool(t.xml_id or (t.entry, t.at) in made or new_id(t))

    for eid, text in texts.items():
        if only is not None and eid not in only:
            continue
        for m in COMMENT.finditer(text):
            line = text.count("\n", 0, m.start()) + 1
            rest: list[tuple[str, str]] = []                # what stays a comment, and why
            taken: list[tuple[int, int, Target]] = []
            for part in re.split(r"\s*;\s*", " ".join(m.group(1).split())):
                try:
                    named = targets_named(part, book)
                    if within and any(t.entry != eid for _, g in named for t in g.values()):
                        raise Unresolved("its target is in another entry")
                    got = spans(text, m.start(), named, book)
                    if not got and text[:m.start()].rstrip().endswith("</title>"):
                        raise Unresolved("the printed number is a title, where PreTeXt makes no links")
                    if not got:
                        raise Unresolved("the printed words before the comment do not carry the number")
                    if any(a < d and c < b for a, b, _ in got for c, d, _ in taken):
                        raise Unresolved("two targets for the same printed words")
                    if not all(may_link(text, a) for a, _, _ in got):
                        raise Unresolved("a link may not stand here (a title, a formula or another link)")
                    if not all(linkable(t) for _, _, t in got):
                        raise Unresolved("its target has no xml:id")
                    taken += got
                    for a, b, t in got:
                        out.links.append(Link(eid, line, " ".join(text[a:b].split()), ref(t), part))
                except Unresolved as e:
                    rest.append((part, str(e)))
            if taken:       # a remark beside a reference that is now a link ("see notes") has done its work
                rest = [(p, why) for p, why in rest if why != NO_ENTRY]
            if rest:
                why = next((w for _, w in rest if w != NO_ENTRY), NO_ENTRY)
                out.left.append(Left(eid, line, "; ".join(p for p, _ in rest), why))
            if not taken:
                continue
            for a, b, t in taken:
                edits.setdefault(eid, []).append((a, b, f'<xref ref="{ref(t)}" text="custom">{text[a:b]}</xref>'))
            edits.setdefault(eid, []).append((m.start(), m.end(), f"<!-- XREF: {'; '.join(p for p, _ in rest)} -->" if rest else ""))
    for eid, es in edits.items():
        text = texts[eid]
        for a, b, new in sorted(es, key=lambda e: (e[0], e[1]), reverse=True):
            text = text[:a] + new + text[b:]
        out.texts[eid] = text
    return out


def reasons(left: list[Left]) -> Counter:
    """How many references are left for each reason, numbers and entry names taken out."""
    def general(r: str) -> str:
        m = re.match(r"\S+ has (no|\d+) element\(s\) labelled", r)
        if m:
            return ("no element of the target entry has that label" if m.group(1) == "no"
                    else "several elements of the target entry have that label")
        return r
    return Counter(general(x.reason) for x in left)


def report_md(res: Result, limit: int = 400) -> str:
    """What the pass did, for a pull request."""
    lines = [f"{len(res.links)} reference(s) that were printed words with a comment are now links. "
             "The words on the page are unchanged; each became the text of its link.", "",
             "Each link was made by a script, only where the comment names one entry, exactly one element of that entry "
             "carries the label it names, and the printed words carry the same number.", "",
             "<details><summary>The links</summary>", "", "| Entry | Line | Printed | Links to |", "| --- | --- | --- | --- |"]
    cell = lambda s: s.replace("|", "\\|")
    lines += [f"| {l.entry} | {l.line} | `{cell(l.printed)}` | `{l.ref}` |" for l in res.links[:limit]]
    if len(res.links) > limit:
        lines.append(f"| | | and {len(res.links) - limit} more | |")
    lines += ["", "</details>", ""]
    if res.ids_added:
        lines += [f"{len(res.ids_added)} target(s) had no `xml:id` and got one: "
                  + ", ".join(f"`{i}`" for i in res.ids_added[:20]) + ("…" if len(res.ids_added) > 20 else ""), ""]
    if res.left:
        lines += [f"{len(res.left)} reference(s) stay as comments:", ""]
        lines += [f"- {n}: {why}" for why, n in reasons(res.left).most_common()]
        lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------- a checkout of a book

def read_book(root) -> tuple[dict[str, str], dict[str, str]]:
    """The entries of a book checkout, and the printed number of each from its survey."""
    from pathlib import Path

    from theon.catalog import load_yaml
    root = Path(root)
    texts = {p.stem: p.read_text() for p in sorted((root / "source" / "entries").glob("*.ptx"))}
    survey = load_yaml((root / "survey.yml").read_text()) if (root / "survey.yml").exists() else {}
    numbers = {str(e.get("id")): str(e.get("number") or "") for e in (survey or {}).get("contents") or []
               if isinstance(e, dict)}
    return texts, numbers


def link_checkout(root, *, write: bool = False) -> Result:
    from pathlib import Path
    texts, numbers = read_book(root)
    res = link(texts, numbers=numbers)
    if write:
        for eid in res.changed(texts):
            (Path(root) / "source" / "entries" / f"{eid}.ptx").write_text(res.texts[eid])
    return res
