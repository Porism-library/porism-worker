"""Download one public-domain scan from the Internet Archive and lay it out as a survey job
does (Tesseract OCR, page images), cut one zoom, and validate the empty transcription with
jing: everything a job does here besides the agent and GitHub."""
from __future__ import annotations

import shutil
import subprocess
import sys
import time

from theon import skill, tools
from theon.config import Config
from theon.sources.ia import _open

ITEM = "cu31924001523426"       # Hardy, Orders of Infinity (1910)

cfg = Config()
cfg.ensure()
pdf = cfg.scans / f"{ITEM}.pdf"
if not pdf.exists():
    with _open(f"https://archive.org/download/{ITEM}/{ITEM}.pdf") as r, open(pdf, "wb") as out:
        shutil.copyfileobj(r, out)
project = cfg.work / "smoke-layout"
shutil.rmtree(project, ignore_errors=True)
start = time.monotonic()
skill.new_transcription(cfg, pdf, project, "smoke-test", "eng")
pages = len(list((project / "transcription" / "pages").glob("page-*.png")))
print(f"{pages} pages laid out in {time.monotonic() - start:.0f} s")
tools.install_scan(project, skill.python(cfg), cfg.skill, pdf="transcription/original.pdf",
                   text="transcription/original.txt", zoom_dir="transcription/zooms")
zoom = subprocess.run(["./scan", "zoom", "20", "100", "100", "400", "200", "test"], cwd=project)
valid = subprocess.run(["bash", skill.script(cfg, "validate.sh"), str(project)])
sys.exit(0 if pages > 50 and zoom.returncode == 0 and valid.returncode == 0 else 1)
