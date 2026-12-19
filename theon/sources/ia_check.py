"""Is an Internet Archive item a free scan the catalog can use?  Read from its metadata
only, before anything is downloaded."""
from __future__ import annotations

import json
import urllib.parse

from theon.sources.ia import _open, pick_pdf

# Controlled-lending collections: the scan is lent, not given, so it is not a free scan.
LENDING = {"inlibrary", "printdisabled", "lendinglibrary", "internetarchivebooks", "browserlending"}
MAX_PDF_BYTES = 400 * 1024 * 1024


def metadata(ident: str) -> dict:
    with _open(f"https://archive.org/metadata/{urllib.parse.quote(ident)}") as r:
        return json.load(r)


def first(v):
    return v[0] if isinstance(v, list) and v else v


def check(meta: dict, ident: str) -> tuple[str | None, dict]:
    """(reason to reject, or None; a short summary of the item for the agent and the PR)."""
    md = meta.get("metadata") or {}
    collections = md.get("collection") or []
    collections = [collections] if isinstance(collections, str) else list(collections)
    pdf = pick_pdf(meta.get("files") or [], ident)
    summary = {
        "ia_id": ident,
        "title": first(md.get("title")),
        "creator": first(md.get("creator")),
        "date": first(md.get("date")),
        "publisher": first(md.get("publisher")),
        "language": first(md.get("language")),
        "contributor": first(md.get("contributor")),
        "sponsor": first(md.get("sponsor")),
        "collections": collections,
        "rights": first(md.get("rights")) or first(md.get("possible-copyright-status")),
        "oclc": first(md.get("oclc-id")),
        "pdf": pdf["name"] if pdf else None,
        "pdf_bytes": int(pdf.get("size") or 0) if pdf else None,
    }
    if not meta.get("files"):
        return "the item has no files (dark or removed)", summary
    if md.get("mediatype") not in (None, "texts"):
        return f"not a text (mediatype {md.get('mediatype')})", summary
    if str(md.get("access-restricted-item")).lower() == "true" or LENDING & set(collections):
        return "a lending-library item, not a free scan", summary
    if pdf is None:
        return "no PDF to download", summary
    if summary["pdf_bytes"] and summary["pdf_bytes"] > MAX_PDF_BYTES:
        return f"the PDF is {summary['pdf_bytes'] // 2**20} MB, over the worker's limit", summary
    return None, summary
