"""Internet Archive: the item's metadata, then its PDF, checked against the archive's md5."""
from __future__ import annotations

import hashlib
import http.client
import json
import time
import urllib.parse
import urllib.request
from pathlib import Path

from theon.catalog import Scan
from theon.config import USER_AGENT, Config
from theon.sources.fetch import DownloadCut, ScanUnavailable, cache_dir, record

ALLOWED = ("archive.org",)


def _host_ok(url: str) -> bool:
    host = urllib.parse.urlparse(url).hostname or ""
    return any(host == a or host.endswith("." + a) for a in ALLOWED)


def _open(url: str):
    if not _host_ok(url):
        raise ScanUnavailable(f"refusing a host outside the allowlist: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    resp = urllib.request.urlopen(req, timeout=120)
    if not _host_ok(resp.geturl()):
        raise ScanUnavailable(f"redirected outside the allowlist: {resp.geturl()}")
    return resp


def pick_pdf(files: list[dict], identifier: str) -> dict | None:
    """The item's own PDF: the one named after the item, else the original PDF, else any
    'Text PDF'.  Derivative PDFs the archive made itself come last."""
    pdfs = [f for f in files if f.get("name", "").lower().endswith(".pdf")]
    if not pdfs:
        return None
    def rank(f):
        return (f["name"] != f"{identifier}.pdf", f.get("source") != "original",
                f.get("format") != "Text PDF", f["name"])
    return sorted(pdfs, key=rank)[0]


def fetch(cfg: Config, scan: Scan) -> Path:
    ident = scan.provider_id
    with _open(f"https://archive.org/metadata/{urllib.parse.quote(ident)}") as r:
        meta = json.load(r)
    if not meta.get("files"):
        raise ScanUnavailable(f"Internet Archive has no files for {ident}")
    if (meta.get("metadata") or {}).get("access-restricted-item") in ("true", True):
        raise ScanUnavailable(f"{ident} is access-restricted (lending library); not a usable scan")
    f = pick_pdf(meta["files"], ident)
    if f is None:
        raise ScanUnavailable(f"{ident} has no PDF")
    d = cache_dir(cfg, scan)
    d.mkdir(parents=True, exist_ok=True)
    dest = d / Path(f["name"]).name
    part = dest.with_suffix(".part")
    url = f"https://archive.org/download/{urllib.parse.quote(ident)}/{urllib.parse.quote(f['name'])}"
    md5 = hashlib.md5()
    with _open(url) as r, open(part, "wb") as out:
        for chunk in iter(lambda: r.read(1 << 20), b""):
            md5.update(chunk)
            out.write(chunk)
    if f.get("md5") and md5.hexdigest() != f["md5"]:
        part.unlink()
        raise DownloadCut(f"download of {url} does not match the archive's md5")
    part.rename(dest)
    return record(cfg, scan, dest, {"origin": "internet-archive", "url": url, "md5": f.get("md5"),
                                    "format": f.get("format")})


def page_photo(ident: str, pdf_page: int, dest: Path, tries: int = 3) -> bool:
    """The archive's full-size photograph of one page (about 400 dpi, where the PDF's picture is
    often 150 to 200), as the viewer serves it.  Only right when the viewer and the PDF number
    their pages alike (ScanLinks.deep).  False when it cannot be had: never fails a job."""
    url = f"https://archive.org/download/{urllib.parse.quote(ident)}/page/n{pdf_page - 1}.jpg?scale=1"
    for n in range(tries):
        time.sleep(3 * n)       # the archive cuts transfers off now and then
        try:
            with _open(url) as r:
                data = r.read()
        except (OSError, http.client.HTTPException, ScanUnavailable):
            continue
        if data[:2] == b"\xff\xd8" and data.rstrip(b"\0")[-2:] == b"\xff\xd9":    # whole, not cut off
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(data)
            return True
    return False
