"""Commands the worker gives its agents."""
import json
import shlex
import subprocess
from pathlib import Path

SCANTOOL = Path(__file__).with_name("scantool.py")
GLYPHSHEET = Path(__file__).with_name("glyphsheet.py")
QUESTIONSHEET = Path(__file__).with_name("questionsheet.py")
HATHI = Path(__file__).with_name("hathi.py")


def install_scan(workdir: Path, python: str, skill: Path, *, pdf: str, text: str, zoom_dir: str,
                 assets: str | None = None, validate: str | None = None,
                 full_dir: str | None = None) -> str:
    """Write ./scan (and its settings) into workdir; return the allow-rule prefix "./scan".

    Paths in the settings are relative to workdir, where the agent runs.  The script and
    its settings are not part of any pull request: submit only adds the files it names.
    """
    settings = {"skill_scripts": str(Path(skill) / "scripts"), "pdf": pdf, "text": text,
                "zoom_dir": zoom_dir, "assets": assets, "validate": validate, "full_dir": full_dir}
    (workdir / ".scan.json").write_text(json.dumps(settings, indent=2) + "\n")
    (workdir / Path(zoom_dir)).mkdir(parents=True, exist_ok=True)
    if assets:
        (workdir / Path(assets).parent).mkdir(parents=True, exist_ok=True)
    script = workdir / "scan"
    script.write_text("#!/bin/sh\n# The agent's command for the scan; see theon/tools/scantool.py.\n"
                      f"exec {shlex.quote(python)} {shlex.quote(str(SCANTOOL))} .scan.json \"$@\"\n")
    script.chmod(0o755)
    return "./scan"


def stand_ins(python: str, assets: Path, prefix: str, out: Path) -> dict[str, bytes]:
    """What a pull request holds in place of an entry's figure crops when the scan's pictures
    may not be published: a blank box of each crop's size, and where in the scan it was cut."""
    import shutil
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    crops = sorted(p.stem for p in assets.glob(f"{prefix}*.pdf"))
    if not crops:
        return {}
    for name in crops:
        for ext in (".pdf", ".json"):
            shutil.copyfile(assets / (name + ext), out / (name + ext))
    subprocess.run([python, str(HATHI), "placeholder", *(str(out / n) for n in crops)], check=True)
    return {f"assets/{p.name}": p.read_bytes() for p in sorted(out.iterdir())}


def cut_again(work: Path, python: str, skill: Path, pdf: Path, places: list[Path]) -> None:
    """Put the real crops back over the stand-ins, in a working copy that is not published."""
    for place in places:
        where = json.loads(place.read_text())
        stem, _, k = place.stem.rpartition("-figure-")
        settings = place.parent / ".cut.json"
        settings.write_text(json.dumps({"skill_scripts": str(Path(skill) / "scripts"), "pdf": str(pdf),
                                        "zoom_dir": str(place.parent), "assets": str(place.parent / stem)}))
        subprocess.run([python, str(SCANTOOL), str(settings), "crop", str(where["pdf_page"]),
                        *(str(v) for v in where["box"]), k], check=True, capture_output=True, cwd=work)
        settings.unlink()


def glyph_sheet(python: str, scan_pdf: Path, title: str, conventions, out: Path) -> int:
    """Draw the book's glyph sheet (see glyphsheet.py) from the survey's census; return the
    number of crops drawn, 0 (and no file) when the census records none or drawing fails."""
    rules = [dict(c) for c in conventions or [] if isinstance(c, dict)]
    if not any(c.get("crops") for c in rules):
        return 0
    spec = out.with_suffix(".json")
    spec.write_text(json.dumps({"title": title, "rules": rules}, ensure_ascii=False, default=list) + "\n")
    done = subprocess.run([python, str(GLYPHSHEET), str(scan_pdf), str(spec), str(out)],
                          capture_output=True, text=True)
    if done.returncode != 0 or not out.exists():
        return 0
    try:
        return int(done.stdout.strip().splitlines()[-1])
    except (ValueError, IndexError):
        return 0


def question_pictures(python: str, scan_pdf: Path, pictures: list[dict], spec: Path, photos: Path | None = None) -> list[str]:
    """Draw questions' pictures from the scan (see questionsheet.py); the files written.  Never
    fails a job: a question without its picture still has its words."""
    if not pictures:
        return []
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text(json.dumps({"photos": str(photos) if photos else None, "pictures": pictures},
                               ensure_ascii=False, default=list) + "\n")
    done = subprocess.run([python, str(QUESTIONSHEET), str(scan_pdf), str(spec)], capture_output=True, text=True)
    return [f for f in done.stdout.splitlines() if Path(f).exists()]


def closeups(workdir: Path, python: str, first: int, last: int, outdir: str) -> int:
    """Render PDF pages first..last at double size into workdir/outdir, each cut into bands
    that fit one image (NNN-1.png is the top of page NNN).  Needs install_scan first.
    Returns how many images were written; 0 when rendering failed."""
    done = subprocess.run([python, str(SCANTOOL), ".scan.json", "closeups", str(first), str(last), outdir],
                          cwd=workdir, capture_output=True, text=True)
    try:
        return int(done.stdout.strip().splitlines()[-1]) if done.returncode == 0 else 0
    except (ValueError, IndexError):
        return 0
