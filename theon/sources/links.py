"""Links into a scan's online viewer, for pull requests a person reviews against the scan.

Internet Archive's viewer numbers its pages from 0 (`/page/n0` is the first image), in
the same order as the item's PDF, provided both have the same number of pages.  When
the counts differ, or the metadata can't be read, only the item and PDF page numbers are
given, never a link that could land on the wrong page.

HathiTrust's viewer numbers its page images from 1 (`seq=1`), and the worker's copy of its
PDF has the cover page taken off (theon/tools/hathi.py), so PDF page N is `seq=N`, less the pages before it that were put in from another copy.
Those pages are not at HathiTrust and get no link.
"""
from __future__ import annotations

import urllib.parse

SITE = {"internet-archive": "Internet Archive", "hathitrust": "HathiTrust"}


def viewer_page_count(ident: str) -> int | None:
    """How many pages Internet Archive's viewer shows for the item (its BookReader page list).
    `imagecount` in the metadata can be larger: it also counts images left out of the viewer
    and the PDF, such as calibration cards."""
    import json
    from theon.sources.ia import _open
    from theon.sources.ia_check import metadata
    meta = metadata(ident)
    server, path = meta.get("server"), meta.get("dir")
    if not server or not path:
        return None
    q = urllib.parse.urlencode({"id": ident, "itemPath": path, "server": server, "format": "json",
                                "subPrefix": ident})
    with _open(f"https://{server}/BookReader/BookReaderJSIA.php?{q}") as r:
        data = json.load(r)
    spreads = ((data.get("data") or {}).get("brOptions") or {}).get("data") or []
    return sum(len(s) for s in spreads) or None


class ScanLinks:
    def __init__(self, provider: str, ident: str, pdf_pages: int | None, imagecount: int | None = None,
                 inserted: tuple[int, ...] = ()):
        self.provider, self.ident, self.inserted = provider, ident, inserted
        self.deep = (provider == "hathitrust"
                     or provider == "internet-archive" and pdf_pages is not None and imagecount == pdf_pages)

    @classmethod
    def for_scan(cls, provider: str, ident: str, pdf_pages: int | None,
                 inserted: tuple[int, ...] = ()) -> "ScanLinks":
        count = None
        if provider == "internet-archive":
            try:
                count = viewer_page_count(ident)
            except Exception:  # noqa: BLE001  (links are a convenience; never fail a job over them)
                count = None
        return cls(provider, ident, pdf_pages, count, inserted)

    @property
    def item(self) -> str | None:
        if self.provider == "internet-archive":
            return f"https://archive.org/details/{urllib.parse.quote(self.ident)}"
        if self.provider == "hathitrust":
            return f"https://babel.hathitrust.org/cgi/pt?id={urllib.parse.quote(self.ident, safe=':/$')}"
        return None

    def page(self, pdf_page: int | None) -> str | None:
        if not self.deep or not isinstance(pdf_page, int) or pdf_page < 1:
            return None
        if self.provider == "hathitrust":
            if pdf_page in self.inserted:
                return None
            return f"{self.item}&seq={pdf_page - sum(p < pdf_page for p in self.inserted)}"
        return f"{self.item}/page/n{pdf_page - 1}"

    def md(self, pdf_page: int | None, text: str | None = None) -> str:
        """Markdown for a PDF page: a link when it is safe, else plain text."""
        text = text or f"p. {pdf_page}"
        url = self.page(pdf_page)
        return f"[{text}]({url})" if url else text

    def md_range(self, pdf_range: str) -> str:
        """'15-21' with its first page linked."""
        first = str(pdf_range).split("-")[0]
        url = self.page(int(first)) if first.isdigit() else None
        return f"[{pdf_range}]({url})" if url else str(pdf_range)

    def header(self, title_page=None, contents_pages=None, pdf_url: str | None = None) -> str:
        parts = []
        if self.item:
            parts.append(f"[{self.ident} on {SITE[self.provider]}]({self.item})")
        if pdf_url:
            parts.append(f"[PDF]({pdf_url})")
        if isinstance(title_page, int):
            parts.append(self.md(title_page, f"title page (PDF p. {title_page})"))
        cps = [p for p in contents_pages or [] if isinstance(p, int)]
        if cps:
            parts.append(f"contents (PDF p{'p' if len(cps) > 1 else ''}. "
                         + ", ".join(self.md(p, str(p)) for p in cps) + ")")
        line = "**Scan:** " + " · ".join(parts) if parts else ""
        if parts and not self.deep:
            line += ("  \n_The archive's viewer and the PDF number their pages differently here, so pages "
                     "are given as PDF page numbers without links._")
        return line
