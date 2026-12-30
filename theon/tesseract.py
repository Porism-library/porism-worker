"""Tesseract checks: which languages are installed, and what Tesseract says when it fails."""
from __future__ import annotations

import platform
import shutil
import struct
import subprocess
import tempfile
import zlib
from functools import lru_cache
from pathlib import Path

from theon.config import TESSERACT_LANG


# Data for German in Fraktur, the better first: script/Fraktur more often reads "nicht" as "niht".
# Homebrew's tesseract-lang has both; on Debian, tesseract-ocr-frk and tesseract-ocr-script-frak.
FRAKTUR = ("frk", "script/Fraktur")


def lang_for(language: str | None) -> str:
    """The Tesseract language for a catalog language code (eng when unknown)."""
    return TESSERACT_LANG.get(language or "en", "eng")


@lru_cache(maxsize=1)
def installed() -> frozenset[str]:
    """Languages Tesseract can read here (empty when Tesseract is missing)."""
    if not shutil.which("tesseract"):
        return frozenset()
    r = subprocess.run(["tesseract", "--list-langs"], capture_output=True, text=True)
    lines = (r.stdout + "\n" + r.stderr).splitlines()
    return frozenset(l.strip() for l in lines if l.strip() and " " not in l.strip() and not l.startswith("List"))


def has(lang: str) -> bool:
    return all(part in installed() for part in lang.split("+"))


def install_hint(*langs: str) -> str:
    if platform.system() == "Darwin":
        return "add language data with `brew install tesseract-lang` (all languages)"
    if platform.system() == "Linux":
        return ("add language data with your package manager, e.g. `sudo apt install "
                + " ".join(f"tesseract-ocr-{l}" for l in langs) + "`")
    return "install Tesseract's language data for " + ", ".join(langs)


def missing_message(lang: str) -> str:
    return f"Tesseract has no `{lang}` language data; {install_hint(lang)}"


def _png(width: int = 32, height: int = 32) -> bytes:
    """A small white grayscale PNG, made without any imaging library."""
    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    raw = b"".join(b"\x00" + b"\xff" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def probe(lang: str) -> str:
    """Run Tesseract on a blank page in `lang`; return what it printed when that fails, else ''."""
    if not shutil.which("tesseract"):
        return "tesseract is not on PATH"
    with tempfile.TemporaryDirectory() as d:
        img = Path(d) / "probe.png"
        img.write_bytes(_png())
        r = subprocess.run(["tesseract", str(img), "stdout", "-l", lang], capture_output=True, text=True)
    return "" if r.returncode == 0 else (r.stderr or r.stdout).strip()
