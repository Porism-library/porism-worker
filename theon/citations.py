"""Citations from one volume of the library to other works, and links for those it holds.

A book prints where it takes things from: "Math. Annalen, 69 (1910), p. 451".  The
transcription keeps those words, with the title of the work in <pubtitle>.  This pass reads
them in every book of the library, with no agent and no tokens:

- each citation of a journal by its volume, or of a book by its title, goes into the
  catalog's index (citations.csv), whether or not the library has the work;
- where the library has it, and the page or article cited is transcribed, the printed words
  become a link to it: <url href="https://.../koebe-1910.html#..." visual="">p. 451</url>.
  The words do not change.  visual="" keeps PreTeXt from printing the address in a footnote.

A volume added to the library later is matched against the same citations at the next run, so
nothing has to be transcribed again.  It links only what is not in doubt; see `resolve`.
"""
from __future__ import annotations

import csv
import html
import io
import re
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass, field
from functools import lru_cache
from importlib import resources

from theon.checks import roman_to_int
from theon.markup import ID_ATTR, TOKEN
from theon.xrefs import PLACEHOLDER, Book, may_link

# ---------------------------------------------------------------- the printed words

# Elements that end a run of words: nothing is read across their edges.
BLOCKS = {"p", "fn", "li", "title", "cell", "md", "mrow", "me", "men", "blockquote", "section", "biblio", "figure", "caption",
          "chapter", "article", "note", "line", "author", "idx", "description"}
EMPTY = {"nbsp": " ", "ndash": "–", "mdash": "—", "ellipsis": "…", "times": "×"}
ENTITY = re.compile(r"&(#x?[0-9a-fA-F]+|amp|lt|gt|quot|apos);")
WALL = "\x00"
PAGE_MARK = re.compile(r"<!--\s*page \[?([0-9ivxlc]+)\]?\s*\(PDF")


# Capitalized words that stand before a title and are nobody's name.
NOT_NAMES = {"see", "vgl", "cfr", "the", "this", "for", "his", "also", "voir", "vide", "compare", "siehe", "prof", "professor", "chap",
             "chapter", "vol", "band", "and", "und", "die", "der", "das", "les", "paris", "leipzig", "berlin", "london", "cambridge",
             "bibliography", "references", "among", "consult", "cited", "article", "theorem", "from", "ibid", "second", "third", "first"}


@dataclass
class Words:
    """An entry's words in lower case without accents, each character with its place in the
    source; WALL stands where a block, a formula or a footnote begins or ends."""
    text: str
    at: list[int]
    titles: list[tuple[int, int]]          # the <pubtitle>s, as spans of `text`
    pages: list[tuple[int, str]]           # (place in the source, printed page) where pages begin
    placed: list[tuple[int, int]] = field(default_factory=list)      # text already in a link
    marked: list[tuple[int, int]] = field(default_factory=list)      # the <pubtitle> elements, in the source

    def author_before(self, source: str, a: int) -> str:
        """The name printed last before `a`: "E. Borel: ", "Borel<fn>", "Hardy's"."""
        for m in reversed(list(re.finditer(r"[^\W\d_][\w-]{2,}", self.text[max(0, a - 60):a]))):
            at = self.at[max(0, a - 60) + m.start()]
            if source[at].isupper() and m.group() not in NOT_NAMES and (a <= 60 or m.start()):
                return m.group()
        return ""


@lru_cache(maxsize=None)
def _plain(ch: str) -> str:
    if ch.isspace():
        return " "
    if ch in "–—−‐‑":
        return "–"
    got = "".join(c for c in unicodedata.normalize("NFKD", ch) if not unicodedata.combining(c)).lower()
    return {"œ": "oe", "æ": "ae", "ß": "ss", "ø": "o"}.get(got, got)


def words(source: str) -> Words:
    out: list[str] = []
    at: list[int] = []
    titles, pages, placed, marked, opened, linked = [], [], [], [], [], []

    def put(s: str, where: int) -> None:
        for c in s:
            if c != " " or (out and out[-1] not in (" ", WALL)):
                out.append(c)
                at.append(where)

    def run(a: int, b: int) -> None:
        while a < b:
            m = ENTITY.search(source, a, b)
            for i in range(a, m.start() if m else b):
                put(_plain(source[i]), i)
            if not m:
                return
            put("".join(_plain(c) for c in html.unescape(m.group())), m.start())
            a = m.end()

    pos = 0
    for m in TOKEN.finditer(source):
        run(pos, m.start())
        pos = m.end()
        tag = m.group(2)
        if not tag:
            page = PAGE_MARK.match(m.group())
            if page and "footnote" not in m.group():
                pages.append((m.start(), page.group(1)))
            continue
        if tag in EMPTY:
            put(EMPTY[tag], m.start())
        elif tag in BLOCKS:
            put(WALL, m.start())
        elif tag == "pubtitle":
            if not m.group(1):
                opened.append((len(out), m.start()))
            elif opened:
                a, start = opened.pop()
                titles.append((a, len(out)))
                marked.append((start, m.end()))
        elif tag in ("url", "xref") and not m.group(4):
            if not m.group(1):
                linked.append(len(out))
            elif linked:
                placed.append((linked.pop(), len(out)))
    run(pos, len(source))
    return Words("".join(out), at, titles, pages, placed, marked)


# ---------------------------------------------------------------- what is cited

ROMAN = r"[ivxlc]+"
NUMBER = rf"(?:\d{{1,3}}|{ROMAN})"
VOL = r"(?:bde?|band(?:e|es)?|vols?|volumes?|tomes?|tom|tomo|t|v)"
YEAR = r"1[5-9]\d\d"
PAGEWORD = r"(?:s|ss|pp?|pagg?|pg|seiten?|pages?)"
DASH = r"[–-]"
SERIES = rf"(?:\((?P<series>\d|{ROMAN})\)|(?:\(?(?:ser(?:ies|ie|\.)?|\d(?:nd|rd|th|e|me)? ser\w*\.?|new series|neue folge)[ .,]*(?P<series2>\d|{ROMAN})?\)?))"
ISSUE = r"(?:heft|no\.?|nr\.?|fasc\.?|part|pt\.?) ?\d+"
PAGES = rf"(?P<page>\d{{1,4}}|(?<=\. ){ROMAN})(?: ?{DASH} ?(?P<last>\d+))?"
# After the journal's name: series, volume, then year, issue and page in the orders books use.
AFTER = re.compile(
    r"[\s,.;:'’]*"
    rf"(?:{SERIES}[\s,.]*)?\(?"
    rf"(?:(?P<volword>{VOL})\b\.?\s*)?(?P<volume>{NUMBER})\b(?!\s*(?:{DASH}|th|st)\s*\d)\.?\)?"
    rf"(?P<rest>(?:[\s,.;:]*(?:\(\s*{YEAR}(?:\s*{DASH}\s*\d+)?\s*\)|\b{YEAR}(?:\s*{DASH}\s*\d+)?\b|\(?{ISSUE}\)?))*)"
    rf"(?:(?P<gap>[\s,.;:]*)(?:(?P<pageword>{PAGEWORD})\b\.?\s*)?{PAGES}\b)?"
    rf"(?P<after>[\s,.]*\(?{YEAR}\)?)?")
# "Band 38 dieser Annalen, pag. 588": the volume before the name.
BEFORE = re.compile(rf"\b{VOL}\b\.?\s*(?P<volume>{NUMBER})\.? (?:der |des |de |of the |of )?$")
PAGE_ONLY_AFTER = re.compile(rf"[\s,.;:]*(?:\(?(?P<year>{YEAR})\)?[\s,.;:]*)?(?P<pageword>{PAGEWORD})\b\.?\s*{PAGES}\b")
MORE = re.compile(
    rf"\s*(?:,|;|und|and|et|u\.)\s*(?:{VOL}\b\.?\s*)?(?P<volume>\d{{1,3}})\s*"
    rf"(?:\((?P<year>{YEAR})\)[\s,]*|[\s,]+)(?P<pageword>{PAGEWORD})\b\.?\s*{PAGES}\b")
THIS_JOURNAL = r"(?:diese(?:r|n|s|m)? (?:annalen|journals?|zeitschrift|acta)|ce journal|this journal|these annals)"
PARTS = re.compile(rf"[\s,.;:()]*(?:{VOL}\b\.?\s*(?P<volume>{NUMBER})\b[\s,.;:()]*)?(?:\(?(?P<year>{YEAR})\)?[\s,.;:()]*)?"
                   rf"(?:(?P<label>§§?|art(?:icle)?s?\.?|nos?\.|chap(?:ter|\.)|ch\.)\s*(?P<number>\d+|{ROMAN})\b|(?P<pageword>{PAGEWORD})\b\.?\s*{PAGES}\b)?")


@dataclass
class Citation:
    """One citation: where it is printed, and what it names."""
    book: str
    entry: str
    page: str                   # printed page the citation stands on
    line: int
    kind: str                   # journal | book
    work: str                   # the journal's name, or the book's title as printed
    volume: str = ""
    series: str = ""
    year: int | None = None
    pages: str = ""             # the first page cited
    label: str = ""             # "§ 21", "art. 44"
    author: str = ""            # for a book: the name printed last before its title
    printed: str = ""
    context: str = ""           # the words before it, for the author's name
    span: tuple[int, int] = (0, 0)          # of the source that may become the link
    to: str = ""                # filled by `resolve`: the record's id
    entry_to: str = ""
    href: str = ""
    why: str = ""               # why there is no link


def _journals() -> list[tuple[re.Pattern, dict]]:
    from theon.catalog import load_yaml
    rows = load_yaml(resources.files("theon").joinpath("journals.yml").read_text())
    return [(re.compile(r"(?<![\w])(?:" + "|".join(j["as"]) + r")(?![a-z])"), dict(j)) for j in rows]


def number(s: str) -> str:
    return s if s.isdigit() else str(roman_to_int(s))


def journal_slug(name: str) -> str:
    return " ".join(re.findall(r"[a-z0-9]+", "".join(_plain(c) for c in name)))


class Finder:
    def __init__(self):
        self.journals = _journals()
        self.names = {journal_slug(j["name"]): j for _, j in self.journals}

    def find(self, book: str, entry: str, source: str, own_journal: str = "") -> list[Citation]:
        w = words(source)
        hits: list[tuple[int, int, dict]] = []
        pairs = self.journals + ([(re.compile(THIS_JOURNAL), {"name": own_journal})] if own_journal else [])
        for pattern, j in pairs:
            hits += [(*m.span(), j) for m in pattern.finditer(w.text)]
        hits.sort(key=lambda h: (h[0], -h[1]))
        out: list[Citation] = []
        end = -1
        starts = [p for p, _ in w.pages]

        def add(kind: str, work: str, a: int, b: int, **kw) -> Citation:
            while b > a + 1 and w.text[b - 1] in " ,;:":
                b -= 1
            src = (w.at[a], w.at[b - 1] + 1)
            for x, y in w.marked:                   # a title's element goes into the link whole
                if x < src[1] and src[0] < y:
                    src = (min(x, src[0]), max(y, src[1]))
            i = bisect_right(starts, src[0])
            c = Citation(book, entry, w.pages[i - 1][1] if i else "", source.count("\n", 0, src[0]) + 1, kind, work,
                         printed=" ".join(re.sub(r"<!--.*?-->|<[^>]*>", "", source[src[0]:src[1]], flags=re.S).split()),
                         context=w.text[max(0, a - 160):a], span=src, **kw)
            if any(x < b and a < y for x, y in w.placed):
                c.why = "already a link"
            out.append(c)
            return c

        for a, b, j in hits:
            if a < end:
                continue
            end = b
            before = BEFORE.search(w.text[max(0, a - 40):a])
            if before:
                m = PAGE_ONLY_AFTER.match(w.text, b)
                stop = m.end() if m else b
                add("journal", j["name"], a - (len(before.group()) if before else 0), stop, volume=number(before["volume"]),
                    pages=m["page"] if m else "", year=int(m["year"]) if m and m["year"] else None)
                end = stop
                continue
            m = AFTER.match(w.text, b)
            if not m or WALL in m.group():
                continue
            if not m["volword"] and not m["volume"].isdigit() and not re.match(r"[\s,.(]*[ivxlc]{1,7}[.,) ]", w.text[b:b + 14]):
                continue
            years = re.findall(YEAR, m["rest"]) or re.findall(YEAR, m["after"] or "")
            page, stop = m["page"], m.end()
            # A bare number is a page only after a comma or a year ("2, 1870, 636–642"), and is not a year.
            if page and not m["pageword"] and not (years and m["rest"] or "," in m["gap"] or ":" in m["gap"]):
                page, stop = None, m.end("rest")
            if page and not m["pageword"] and re.fullmatch(YEAR, page):
                years, page = years or [page], None
            if not page and not m["pageword"] and not years:
                stop = m.end("volume")
            add("journal", j["name"], a, stop, volume=number(m["volume"]), series=(lambda s: number(s) if s else "")(m["series"] or m["series2"]),
                year=int(years[0]) if years else None, pages=page or "")
            end = stop
            while (n := MORE.match(w.text, end)) and WALL not in n.group():
                add("journal", j["name"], n.start("volume"), n.end(), volume=n["volume"],
                    year=int(n["year"]) if n["year"] else None, pages=n["page"])
                end = n.end()

        taken = [(a, b) for a, b, _ in hits]
        for a, b in w.titles:
            if b <= a or any(x < b and a < y for x, y in taken):
                continue
            m = PARTS.match(w.text, b)
            named = m and (m["page"] or m["number"] or m["volume"] or m["year"])
            c = add("book", "", a, m.end() if named else b, volume=number(m["volume"]) if m and m["volume"] else "",
                    year=int(m["year"]) if m and m["year"] else None, pages=(m["page"] or "") if m else "",
                    label=f"{'§' if m['label'].startswith('§') else 'art' if m['label'].startswith(('art', 'no')) else 'ch'} {m['number']}"
                    if m and m["number"] else "")
            c.author = w.author_before(source, a)
            c.work = " ".join(re.sub(r"<!--.*?-->|<[^>]*>", " ", source[w.at[a]:w.at[b - 1] + 1], flags=re.S).split()).strip(" ,.;")
        return sorted(out, key=lambda c: c.span)


# ---------------------------------------------------------------- the library

SITE = "https://porism-library.org"
DIVISIONS = {"part", "chapter", "appendix", "article", "section", "subsection", "subsubsection", "preface", "references",
             "acknowledgement", "foreword", "introduction", "solutions", "exercises"}
CHUNKS = {"part", "chapter", "appendix", "section", "subsection", "subsubsection", "preface", "references"}
BLOCK_TARGETS = {"p", "section", "subsection", "subsubsection", "paragraphs", "theorem", "proposition", "lemma", "corollary", "definition",
                 "axiom", "principle", "remark", "example", "exercise", "figure", "table", "proof", "blockquote"}
SMALL = {"the", "a", "an", "la", "le", "les", "die", "der", "das", "l"}


def title_key(title: str) -> str:
    """A title to compare: no accents, articles at the start or marks."""
    got = journal_slug(title).split()
    while len(got) > 1 and got[0] in SMALL:
        got.pop(0)
    return " ".join(got)


def roman_volume(text: str) -> str:
    m = re.search(r"\b(?:Volume|Vol\.|Band|Tome)\s+([IVXLC]+|\d+)\b", text or "")
    return number(m.group(1).lower()) if m else ""


@dataclass
class Place:
    """Where a citation leads: a page of the site, and the element there ("" for its top)."""
    entry: str
    file: str
    xml_id: str = ""
    new_at: int = -1            # where the element's start tag needs that id written, if it has none

    def href(self, book: str) -> str:
        if self.file == "index":
            return f"{SITE}/{book}/"
        return f"{SITE}/{book}/{self.file}.html" + (f"#{self.xml_id}" if self.xml_id else "")


class Volume:
    """A record of the catalog, with its transcription when there is one."""

    def __init__(self, record: dict, texts: dict[str, str] | None = None, main: str = "", chunk: int = 1):
        self.id = record["id"]
        self.record = record
        self.year = int((record.get("published") or {}).get("year") or 0)
        self.texts = texts or {}
        self.entries = [e for e in record.get("contents") or []]
        self.ready = {e["id"] for e in self.entries if e.get("status") == "listed" and PLACEHOLDER not in self.texts.get(e["id"], PLACEHOLDER)}
        self.chunk = chunk
        # A part is a level of its own, so a chapter inside one is a level deeper.
        self.depth = {}
        for m in re.finditer(r'href="[^"]*?([a-z0-9-]+)\.ptx"', main):
            before = re.sub(r"<!--.*?-->", "", main[:m.start()], flags=re.S)
            self.depth[m.group(1)] = 1 + len(re.findall(r"<part\b", before)) - before.count("</part>")
        self._book: Book | None = None
        p = record.get("periodical") or {}
        self.journal = journal_slug(p.get("title", ""))
        self.volume = str(p.get("volume", "")) or roman_volume(record.get("title", "")) or roman_volume(record.get("subtitle", ""))
        self.series = str(p.get("series", ""))
        cited = record.get("cited_as") or {}
        bare = re.sub(r",?\s*(?:Volume|Vol\.|Band|Tome)\s+\w+$", "", record.get("title", ""))
        self.titles = {title_key(bare)} | {title_key(t) for t in cited.get("titles") or []}
        self.own_titles = {title_key(t) for t in cited.get("titles") or []}
        self.holds = set(cited.get("holds") or [])
        self.until = cited.get("until") or 9999

    @property
    def book(self) -> Book:
        if self._book is None:
            self._book = Book({e: self.texts[e] for e in self.texts if e in self.ready})
        return self._book

    # ---- places

    def place(self, entry: str, at: int, tag: str, xml_id: str = "") -> Place:
        """The page of the site that holds the element whose start tag is at `at`."""
        text = self.texts[entry]
        depth, file = self.depth.get(entry, 1), self.root(entry)
        for m in open_with_places(text, at + 1):
            if m[0] in CHUNKS and m[2] != 0:
                depth += 1
                if depth > self.chunk or not m[1]:
                    break
                file = m[1]
        if tag in CHUNKS and depth < self.chunk and xml_id:
            return Place(entry, xml_id)
        return Place(entry, file, xml_id)

    def root(self, entry: str) -> str:
        got = ID_ATTR.search(re.sub(r"<!--.*?-->", "", self.texts[entry], flags=re.S))
        return got.group(1) if got else entry

    def at_page(self, entry: str, page: str) -> Place | None:
        """The paragraph (or theorem, figure, section) where a printed page begins."""
        text = self.texts[entry]
        for m in PAGE_FIND.finditer(text):
            if m.group(1) != page or "footnote" in m.group():
                continue
            opened = open_with_places(text, m.start())
            if any(t == "fn" for t, _, _ in opened):
                continue
            blocks = [x for x in opened if x[0] in BLOCK_TARGETS and x[0] in ("p", "figure", "table")]
            if blocks:
                tag, xml_id, at = blocks[0]
            else:
                n = next((t for t in TOKEN.finditer(text, m.end()) if t.group(2) in BLOCK_TARGETS and not t.group(1)), None)
                if not n:
                    return None
                got = ID_ATTR.search(n.group(3))
                tag, xml_id, at = n.group(2), got.group(1) if got else None, n.start()
            made = xml_id or f"{entry}-page-{page}"
            if not xml_id and f'"{made}"' in text:
                return None
            place = self.place(entry, at, tag, made)
            place.new_at = -1 if xml_id else at + 1 + len(tag)
            return place
        return None

    def holding(self, page: str) -> list[dict]:
        """The entries whose printed pages include this one."""
        out = []
        for e in self.entries:
            r = re.fullmatch(r"\[?(\d+)\]?(?:-\[?(\d+)\]?)?", str(e.get("pages") or ""))
            if r and page.isdigit() and int(r.group(1)) <= int(page) <= int(r.group(2) or r.group(1)):
                out.append({**e, "first": int(r.group(1))})
        return out


PAGE_FIND = re.compile(PAGE_MARK.pattern + r"[^>]*-->")


def open_with_places(text: str, until: int) -> list[tuple[str, str | None, int]]:
    """The elements open at `until`, outermost first, as (tag, xml:id, place of the start tag)."""
    stack: list[tuple[str, str | None, int]] = []
    root = True
    for m in TOKEN.finditer(text, 0, until):
        tag = m.group(2)
        if not tag or m.group(4):
            continue
        if m.group(1):
            if stack:
                stack.pop()
        else:
            got = ID_ATTR.search(m.group(3))
            stack.append((tag, got.group(1) if got else None, 0 if root else m.start()))
            root = False
    return stack


# ---------------------------------------------------------------- what a citation leads to

def surnames(authors) -> list[str]:
    out = []
    for a in authors or []:
        w = journal_slug(str(a)).split()
        if w:
            out.append(w[-1])
    return out


def named(authors, context: str) -> bool:
    got = set(journal_slug(context).split())
    return any(n in got or n + "s" in got for n in surnames(authors))


class Unlinked(Exception):
    pass


NOT_HELD = "not in the catalog"
WAITING = "in the catalog, not transcribed yet"


class Library:
    def __init__(self, volumes: list[Volume]):
        self.volumes = {v.id: v for v in volumes}
        self.by_journal: dict[tuple[str, str], list[Volume]] = {}
        self.by_title: dict[str, list[Volume]] = {}
        for v in volumes:
            if v.journal:
                self.by_journal.setdefault((v.journal, v.volume), []).append(v)
            else:
                for t in v.titles:
                    self.by_title.setdefault(t, []).append(v)
        self.restarts = {journal_slug(j["name"]) for _, j in _journals() if j.get("series")}

    def resolve(self, c: Citation) -> Place | None:
        """Fills in where the citation leads, or why it leads nowhere."""
        try:
            place = self._journal(c) if c.kind == "journal" else self._book(c)
        except Unlinked as e:
            c.why = c.why or str(e)
            return None
        c.entry_to = place.entry
        return place

    def _journal(self, c: Citation) -> Place:
        slug = journal_slug(c.work)
        citing = self.volumes[c.book].year or 9999
        found = []
        for v in self.by_journal.get((slug, c.volume), []):
            if v.year > citing or (c.year and abs(c.year - v.year) > 1):
                continue                    # the same number in another series of the journal
            if c.series and v.series and c.series != v.series:
                continue
            if slug in self.restarts and not c.year and not (c.series and v.series):
                raise Unlinked("the journal has several series, and the citation does not say which")
            found.append(v)
        if not found:
            raise Unlinked(NOT_HELD)
        c.to = found[0].id
        if c.pages:
            holding = [(v, e) for v in found for e in v.holding(c.pages)]
            if not holding:
                raise Unlinked("no entry of the volume has that page" if any(v.ready for v in found) else WAITING)
            if len(holding) > 1:
                by = [h for h in holding if named(h[1].get("authors"), c.context)] or [h for h in holding if str(h[1]["first"]) == c.pages]
                if len(by) != 1:
                    raise Unlinked("two entries share that page")
                holding = by
            v, e = holding[0]
        else:
            every = [(v, e) for v in found for e in v.entries]
            said = journal_slug(c.context)
            by = [h for h in every if len(title_key(h[1]["title"]).split()) > 2 and title_key(h[1]["title"])[:60] in said]
            by = by or [h for h in every if named(h[1].get("authors"), c.context)]
            if len(by) != 1:
                raise Unlinked("no page, and the article is not clear from the author's name" if any(v.ready for v in found) else WAITING)
            v, e = by[0]
        c.to = v.id
        if e["id"] not in v.ready:
            raise Unlinked(WAITING)
        if not c.pages or str(e.get("first")) == c.pages:
            return Place(e["id"], v.root(e["id"]))
        place = v.at_page(e["id"], c.pages)
        if not place:
            raise Unlinked("the page is not marked in the transcription")
        return place

    def _book(self, c: Citation) -> Place:
        citing = self.volumes[c.book].year or 9999
        key = title_key(c.work)
        found = [v for v in self.by_title.get(key, []) if v.id != c.book]
        found = [v for v in found if named(v.record.get("authors"), c.context) or key in v.own_titles or len(key.split()) > 3]
        if not found:
            raise Unlinked(NOT_HELD)
        if any(v.volume for v in found):
            found = [v for v in found if v.volume == c.volume]
            if not found:
                raise Unlinked("which volume is not said" if not c.volume else NOT_HELD)
        if len(found) > 1:
            raise Unlinked("several records have that title")
        v = found[0]
        c.to = v.id
        if not v.ready:
            raise Unlinked(WAITING)
        same = c.year == v.year
        held = lambda what: same or (what in v.holds and v.year <= citing <= v.until and not (c.year and c.year != v.year))
        if c.pages and held("pages"):
            for e in v.holding(c.pages):
                if e["id"] in v.ready:
                    place = v.at_page(e["id"], c.pages)
                    if place:
                        return place
        if c.label and held("labels"):
            kind, n = c.label.split()
            hits = [t for table in v.book.labels.values() for k in ("sec", "art") if kind in ("§", "art") for t in table.get((k, number(n)), [])]
            hits = list({(t.entry, t.at): t for t in hits}.values())
            if len(hits) == 1 and hits[0].xml_id:
                return v.place(hits[0].entry, hits[0].at, hits[0].tag, hits[0].xml_id)
        return Place("", "index")


# ---------------------------------------------------------------- the pass over the library

@dataclass
class Outcome:
    citations: list[Citation]
    texts: dict[str, dict[str, str]]                   # book: entry: source, as changed
    waiting_for_site: int = 0


def run(library: Library, finder: Finder | None = None, live=None) -> Outcome:
    """Finds every citation of every transcribed volume and links those it can.
    `live(url)`: the HTML now published there, or None.  A link is only made to an address that
    is already there; the ids it needs are written at once, so the next run finds them."""
    finder = finder or Finder()
    out = Outcome([], {v.id: dict(v.texts) for v in library.volumes.values() if v.texts})
    edits: dict[tuple[str, str], list[tuple[int, int, str]]] = {}
    given: set[str] = set()
    for v in library.volumes.values():
        for entry, text in v.texts.items():
            if PLACEHOLDER in text:
                continue
            for c in finder.find(v.id, entry, text, (v.record.get("periodical") or {}).get("title", "")):
                out.citations.append(c)
                place = library.resolve(c)
                if not place or c.why:
                    continue
                href = place.href(c.to)
                if place.new_at >= 0:
                    key = f"{c.to}/{place.xml_id}"
                    if key not in given:
                        given.add(key)
                        edits.setdefault((c.to, place.entry), []).append((place.new_at, place.new_at, f' xml:id="{place.xml_id}"'))
                a, b = c.span
                if not balanced(text[a:b]) or not may_link(text, a):
                    c.why = "a link may not stand there"
                    continue
                if live:
                    page = live(href.split("#")[0])
                    if page is None or (place.xml_id and "#" in href and f'id="{place.xml_id}"' not in page):
                        c.why = "its place is not on the site yet"
                        out.waiting_for_site += 1
                        continue
                c.href = href
                edits.setdefault((v.id, entry), []).append((a, b, f'<url href="{href}" visual="">{text[a:b]}</url>'))
    for (book, entry), es in edits.items():
        text = library.volumes[book].texts[entry]
        for a, b, new in sorted(es, key=lambda e: (e[0], e[1]), reverse=True):
            text = text[:a] + new + text[b:]
        out.texts[book][entry] = text
    return out


def balanced(piece: str) -> bool:
    """Whether a stretch of source may be wrapped in an element: its own tags close inside it."""
    stack = []
    for m in TOKEN.finditer(piece):
        if not m.group(2) or m.group(4):
            continue
        if m.group(1):
            if not stack or stack.pop() != m.group(2):
                return False
        elif m.group(2) in ("fn", "p", "url", "xref"):
            return False
        else:
            stack.append(m.group(2))
    return not stack


COLUMNS = ["book", "entry", "page", "kind", "author", "work", "series", "volume", "year", "cited", "printed", "to", "to_entry", "note"]


def index_csv(citations: list[Citation]) -> str:
    """The catalog's citations.csv."""
    f = io.StringIO()
    w = csv.writer(f, lineterminator="\n")
    w.writerow(COLUMNS)
    for c in sorted(citations, key=lambda c: (c.book, c.entry, c.span)):
        w.writerow([c.book, c.entry, c.page, c.kind, c.author, c.work, c.series, c.volume, c.year or "", f"p. {c.pages}" if c.pages else c.label,
                    c.printed, c.to, c.entry_to, "linked" if c.href or c.why == "already a link" else c.why])
    return f.getvalue()


def read_library(books, catalog) -> Library:
    """The catalog's records with the checkouts found in the folder `books`, one per record id."""
    from pathlib import Path

    from theon.catalog import load_yaml
    volumes = []
    for f in sorted((Path(catalog) / "books").glob("*.yml")):
        record = load_yaml(f.read_text())
        root = Path(books) / record["id"]
        texts, main, chunk = {}, "", 1
        if (root / "source" / "entries").is_dir():
            texts = {p.stem: p.read_text() for p in sorted((root / "source" / "entries").glob("*.ptx"))}
            main = (root / "source" / "main.ptx").read_text() if (root / "source" / "main.ptx").exists() else ""
            pub = root / "publication" / "publication.ptx"
            m = re.search(r'<chunking level="(\d)"', re.sub(r"<!--.*?-->", "", pub.read_text(), flags=re.S)) if pub.exists() else None
            chunk = int(m.group(1)) if m else 1
        volumes.append(Volume(record, texts, main, chunk))
    return Library(volumes)


def fetcher():
    """live(url) for `run`: each page of the site is asked for once."""
    import urllib.request
    seen: dict[str, str | None] = {}

    def live(url: str) -> str | None:
        if url not in seen:
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "theon"}), timeout=60) as r:
                    seen[url] = r.read().decode("utf-8", "replace")
            except OSError:
                seen[url] = None
        return seen[url]
    return live


def report_md(citations: list[Citation], ids: list[str]) -> str:
    """What was done in one book, for its pull request."""
    made = [c for c in citations if c.href]
    if not made and not ids:
        return ""
    cell = lambda t: t.replace("|", "\\|")
    lines = []
    if made:
        lines += [f"{len(made)} citation(s) of works that Porism has now link to them. The printed words are unchanged.", "",
                  "<details><summary>The citations</summary>", "", "| Entry | Page | Printed | Links to |", "| --- | --- | --- | --- |"]
        lines += [f"| {c.entry} | {c.page} | {cell(c.printed)} | {c.href} |" for c in made[:300]]
        lines += ["", "</details>", ""]
    if ids:
        lines += [f"{len(ids)} place(s) that other books cite got an `xml:id`, so that a link can reach them: "
                  + ", ".join(f"`{i}`" for i in ids[:40]) + ("…" if len(ids) > 40 else ""), ""]
    return "\n".join(lines)


def link_library(books, catalog, *, write: bool = False, live=None, reports=None) -> Outcome:
    """The pass over the checkouts in `books`.  `reports`: a folder for one Markdown report per book."""
    from pathlib import Path
    library = read_library(books, catalog)
    out = run(library, live=live)
    for v in library.volumes.values():
        changed = {e: t for e, t in out.texts.get(v.id, {}).items() if t != v.texts[e]}
        if write:
            for entry, text in changed.items():
                (Path(books) / v.id / "source" / "entries" / f"{entry}.ptx").write_text(text)
        if reports and changed:
            ids = [i for e, t in changed.items() for i in sorted(set(ID_ATTR.findall(t)) - set(ID_ATTR.findall(v.texts[e])))]
            (Path(reports) / f"{v.id}.citations.md").write_text(report_md([c for c in out.citations if c.book == v.id], ids))
    return out
