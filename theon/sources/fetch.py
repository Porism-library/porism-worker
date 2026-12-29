"""Getting a job's scan: from the local cache, from an automatic source, or from a file
a person downloaded and added with `theon add-scan`.

The worker never searches the web.  It fetches only from sources whose fetch mode in the
catalog's sources.yml is `auto`, only by the identifier recorded on the catalog entry, one
download at a time, with a User-Agent that names the project and never the volunteer.
"""
from __future__ import annotations

import hashlib
import http.client
import json
import shutil
import subprocess
import urllib.error
from pathlib import Path

from theon import disk
from theon.catalog import Scan
from theon.config import Config


class ScanUnavailable(RuntimeError):
    pass


class DownloadCut(ScanUnavailable):
    """What arrived is not the whole file: another try can bring it."""


def temporary(e: Exception) -> bool:
    """Whether a failed request says nothing about the scan itself: the server's own error, too
    many requests, or a connection that failed or was cut."""
    if isinstance(e, urllib.error.HTTPError):
        return e.code >= 500 or e.code in (408, 425, 429)
    return isinstance(e, (DownloadCut, OSError, http.client.HTTPException, json.JSONDecodeError))


def sha256_of(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def cache_dir(cfg: Config, scan: Scan) -> Path:
    return cfg.scans / scan.provider / scan.provider_id


def cached(cfg: Config, scan: Scan) -> Path | None:
    meta = cache_dir(cfg, scan) / "scan.json"
    if not meta.exists():
        return None
    info = json.loads(meta.read_text())
    pdf = cache_dir(cfg, scan) / info["file"]
    return pdf if pdf.exists() else None


def record(cfg: Config, scan: Scan, pdf: Path, origin: dict) -> Path:
    d = cache_dir(cfg, scan)
    d.mkdir(parents=True, exist_ok=True)
    info = {"file": pdf.name, "sha256": sha256_of(pdf), "bytes": pdf.stat().st_size, **origin}
    (d / "scan.json").write_text(json.dumps(info, indent=2) + "\n")
    return pdf


def scan_info(cfg: Config, scan: Scan) -> dict:
    return json.loads((cache_dir(cfg, scan) / "scan.json").read_text())


def add_manual(cfg: Config, scan: Scan, file: Path, certify: str | None) -> Path:
    d = cache_dir(cfg, scan)
    d.mkdir(parents=True, exist_ok=True)
    if scan.provider == "hathitrust":
        return add_hathitrust(cfg, scan, file, certify)
    dest = d / f"{scan.provider_id}.pdf"
    shutil.copyfile(file, dest)
    return record(cfg, scan, dest, {"origin": "added by hand", "from": file.name,
                                    "certified": certify})


def add_hathitrust(cfg: Config, scan: Scan, file: Path, certify: str | None) -> Path:
    """HathiTrust stamps every download with who made it and when, so the file's own sha256
    says nothing: keep a copy without the cover page and the stamps, and the sha256 of the
    page images, which are the same in everyone's download (theon/tools/hathi.py)."""
    from theon import skill
    from theon.tools import HATHI
    skill.ensure(cfg, update_pretext=False)
    dest = cache_dir(cfg, scan) / "scan.pdf"       # an identifier can hold a slash
    done = subprocess.run([skill.python(cfg), str(HATHI), str(file), scan.provider_id, str(dest)],
                          capture_output=True, text=True)
    if done.returncode != 0:
        raise ScanUnavailable(f"{file.name}: {(done.stderr.strip().splitlines() or ['could not be read'])[-1]}")
    info = json.loads(done.stdout.strip().splitlines()[-1])
    return record(cfg, scan, dest, {"origin": "added by hand", "from": file.name, "certified": certify,
                                    "sha256": info["sha256"], "sha256_of": "page images",
                                    "images_stay_here": info["google"], "inserted": info["inserted"]})


def images_stay_here(cfg: Config, scan: Scan) -> bool:
    """Whether pictures cut from this scan must not be published: Google asks that the page
    images it made for HathiTrust not be re-hosted.  Text transcribed from them is not covered."""
    return cached(cfg, scan) is not None and bool(scan_info(cfg, scan).get("images_stay_here"))


def get(cfg: Config, scan: Scan) -> Path:
    """The scan's PDF in the local cache, fetching it first if the source allows."""
    pdf = cached(cfg, scan)
    if pdf is None:
        if scan.fetch != "auto":
            raise ScanUnavailable(
                f"{scan.provider} is a manual source: download {scan.url} in a browser"
                + (" (the whole book as PDF, which can need a member library's login)"
                   if scan.provider == "hathitrust" else "")
                + f", then run `theon add-scan {scan.provider}:{scan.provider_id} FILE.pdf --certify "
                  "\"who supplies it and why it is free to use\"`")
        if scan.provider == "internet-archive":
            from theon.sources import ia
            pdf = ia.fetch(cfg, scan)
        else:
            raise ScanUnavailable(f"no automatic fetcher for {scan.provider} yet")
    if scan.sha256:
        got = scan_info(cfg, scan)["sha256"]
        if got != scan.sha256:
            raise ScanUnavailable(f"{pdf} has sha256 {got}, but the catalog records {scan.sha256}")
    disk.used(pdf.parent)
    return pdf
