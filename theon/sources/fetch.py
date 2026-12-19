"""Getting a job's scan: from the local cache, from an automatic source, or from a file
a person downloaded and added with `theon add-scan`.

The worker never searches the web.  It fetches only from sources whose fetch mode in the
catalog's sources.yml is `auto`, only by the identifier recorded on the catalog entry, one
download at a time, with a User-Agent that names the project and never the volunteer.
"""
from __future__ import annotations

import hashlib
import json
import shutil
from pathlib import Path

from theon.catalog import Scan
from theon.config import Config


class ScanUnavailable(RuntimeError):
    pass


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
    dest = d / f"{scan.provider_id}.pdf"
    shutil.copyfile(file, dest)
    return record(cfg, scan, dest, {"origin": "added by hand", "from": file.name,
                                    "certified": certify})


def get(cfg: Config, scan: Scan) -> Path:
    """The scan's PDF in the local cache, fetching it first if the source allows."""
    pdf = cached(cfg, scan)
    if pdf is None:
        if scan.fetch != "auto":
            raise ScanUnavailable(
                f"{scan.provider} is a manual source: download {scan.url} in a browser, then run "
                f"`theon add-scan {scan.provider}:{scan.provider_id} FILE.pdf`")
        if scan.provider == "internet-archive":
            from theon.sources import ia
            pdf = ia.fetch(cfg, scan)
        else:
            raise ScanUnavailable(f"no automatic fetcher for {scan.provider} yet")
    if scan.sha256:
        got = scan_info(cfg, scan)["sha256"]
        if got != scan.sha256:
            raise ScanUnavailable(f"{pdf} has sha256 {got}, but the catalog records {scan.sha256}")
    return pdf
