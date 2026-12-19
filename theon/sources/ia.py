"""Internet Archive: the item's metadata, then its PDF, checked against the archive's md5."""
from __future__ import annotations

import hashlib
import json
import urllib.parse
import urllib.request
from pathlib import Path

from theon.catalog import Scan
from theon.config import USER_AGENT, Config
from theon.sources.fetch import ScanUnavailable, cache_dir, record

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
        raise ScanUnavailable(f"download of {url} does not match the archive's md5")
    part.rename(dest)
    return record(cfg, scan, dest, {"origin": "internet-archive", "url": url, "md5": f.get("md5"),
                                    "format": f.get("format")})
