"""The scan-to-pretext skill, at the commit this worker pins, and PreTeXt, at the version the
catalog pins for every book."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from theon import gh
from theon.config import PRETEXT_REPO, REDRAW_COMMIT, REDRAW_REPO, SKILL_COMMIT, SKILL_REPO, Config


def _check_out(repo: str, commit: str, dest: Path) -> None:
    """The one commit (its full name) of `repo` at `dest`, whole or not at all."""
    tmp = dest.with_name(f"{dest.name}.partial-{os.getpid()}")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(tmp)], check=True)
    # GitHub asks for a login when an address does not exist: fail then, instead of waiting for one.
    subprocess.run(["git", "-C", str(tmp), "fetch", "-q", "--depth", "1", repo, commit], check=True,
                   env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    subprocess.run(["git", "-C", str(tmp), "checkout", "-q", "FETCH_HEAD"], check=True)
    try:
        tmp.rename(dest)
    except OSError:            # another worker on this machine got it at the same moment
        shutil.rmtree(tmp, ignore_errors=True)
        if not dest.is_dir():
            raise


def ensure(cfg: Config, update_pretext: bool = True) -> Path:
    """Check out the pinned skill (once) and run its setup.  Returns the skill directory."""
    if not cfg.skill_override and not (cfg.skill / "SKILL.md").exists():
        _check_out(SKILL_REPO, SKILL_COMMIT, cfg.skill_dir)
    moved = ensure_pretext(cfg)
    if update_pretext or moved:
        drop_broken_venv()
        subprocess.run(["bash", str(cfg.skill / "scripts/setup.sh")], check=False)
        settle_pretext(cfg)
    return cfg.skill


ASK_AGAIN = 600               # seconds before the catalog is asked again: a job asks several times
_asked: dict[str, float] = {}


def books_pretext(cfg: Config) -> dict | None:
    """The versions the books build with, from the catalog's pretext-version.json; the ones read
    last when GitHub does not answer; None when no version was ever read."""
    from theon import catalog
    kept = cfg.state / "pretext-version.json"
    if _asked.get(cfg.catalog, float("-inf")) > time.monotonic() - ASK_AGAIN and kept.exists():
        return json.loads(kept.read_text())
    try:
        text = catalog.read_file(cfg.catalog, "pretext-version.json")
    except gh.GitHubError:
        text = kept.read_text() if kept.exists() else ""
    try:
        pin = json.loads(text)
        good = (re.fullmatch(r"[0-9a-f]{40}", pin["core"]) and re.fullmatch(r"[0-9.]+", pin["pretext"])
                and re.fullmatch(r"[0-9.]+", pin["prefig"]))
    except (ValueError, KeyError, TypeError):
        good = None
    if not good:
        return None
    kept.parent.mkdir(parents=True, exist_ok=True)
    tmp = kept.with_name(f"{kept.name}.{os.getpid()}")
    tmp.write_text(json.dumps(pin))
    tmp.replace(kept)
    _asked[cfg.catalog] = time.monotonic()
    return pin


def ensure_pretext(cfg: Config) -> bool:
    """Point the skill's scripts at the PreTeXt the books build with, fetching it once.  Returns
    whether its Python packages still have to be brought in step.

    The worker keeps this copy to itself: the skill's own clone, which its setup.sh moves to
    PreTeXt's newest commit, stays as it is for whoever uses the skill without the worker."""
    if cfg.pretext_override:
        os.environ["PRETEXT_HOME"] = str(Path(cfg.pretext_override).expanduser().resolve())
        return False
    pin = books_pretext(cfg)
    if not pin:
        print("theon: the catalog did not say which PreTeXt the books use; checking with the skill's own", flush=True)
        return False
    home = cfg.state / "pretext" / pin["core"][:12]
    if not (home / "pretext" / "pretext").exists():
        print(f"theon: getting PreTeXt {pin['pretext']}, the version the books build with", flush=True)
        _check_out(PRETEXT_REPO, pin["core"], home)
    os.environ["PRETEXT_HOME"] = str(home)      # every script and agent of this process inherits it
    settled = cfg.state / "pretext" / "settled"
    return not settled.exists() or settled.read_text() != _versions(pin)


def _versions(pin: dict) -> str:
    return f"{pin['core']} {pin['prefig']}"


def settle_pretext(cfg: Config) -> None:
    """After setup.sh: the PreFigure the books draw their figures with, and a note that the
    Python environment now fits this PreTeXt."""
    kept = cfg.state / "pretext-version.json"
    if cfg.pretext_override or not kept.exists() or not python_ready(cfg):
        return
    pin = json.loads(kept.read_text())
    py = python(cfg)
    want = f"prefig=={pin['prefig']}"
    has = subprocess.run([py, "-c", "from importlib.metadata import version; print(version('prefig'))"],
                         capture_output=True, text=True).stdout.strip()
    if has != pin["prefig"]:
        pip = [py, "-m", "pip"] if subprocess.run([py, "-m", "pip", "--version"], capture_output=True).returncode == 0 \
            else ["python3", "-m", "pip", "--python", py]
        if subprocess.run([*pip, "install", "--quiet", "--disable-pip-version-check", want]).returncode != 0:
            print(f"theon: could not install {want}; carrying on with PreFigure {has or '(none)'}", flush=True)
            return
    (cfg.state / "pretext").mkdir(parents=True, exist_ok=True)
    (cfg.state / "pretext" / "settled").write_text(_versions(pin))


def ensure_redraw(cfg: Config) -> Path:
    """Check out the pinned prefigure-redraw skill (once), for figures jobs.  Returns its directory."""
    d = cfg.redraw_skill
    if not cfg.redraw_override and not (d / "SKILL.md").exists():
        _check_out(REDRAW_REPO, REDRAW_COMMIT, d)
    if not (d / "SKILL.md").exists():
        raise FileNotFoundError(f"no prefigure-redraw skill at {d} (THEON_REDRAW_SKILL?)")
    return d


def commit(cfg: Config) -> str:
    res = subprocess.run(["git", "-C", str(cfg.skill), "rev-parse", "--short", "HEAD"],
                         capture_output=True, text=True)
    return res.stdout.strip() or "unknown"


def python(cfg: Config) -> str:
    """The Python the skill's scripts run with (PRETEXT_PYTHON, as pretext-location.sh finds it)."""
    res = subprocess.run(["bash", "-c", f'. "{cfg.skill}/scripts/pretext-location.sh"; echo "$PRETEXT_PYTHON"'],
                         capture_output=True, text=True, check=True)
    said = res.stdout.strip()
    if not said:      # the skill is not there, or not at this worker's pin yet: ensure() fetches it
        raise SkillError(f"no scan-to-pretext skill at {cfg.skill}; run `theon setup`")
    return said.splitlines()[-1]


def drop_broken_venv() -> None:
    """Remove the environment setup.sh leaves when Ubuntu has no python3-venv: it has no pip,
    and setup.sh would keep trying to fill it even after python3-venv is installed."""
    data = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share")
    own, former = data / "scan-to-pretext", data / "pdf-to-pretext"
    if not own.is_dir() and former.is_dir():
        own = former       # a machine set up before the skill was renamed (its pretext-location.sh does the same)
    venv = own / "venv"
    py = venv / "bin" / "python3"
    if py.exists() and subprocess.run([str(py), "-m", "pip", "--version"], capture_output=True).returncode != 0:
        shutil.rmtree(venv)


def python_ready(cfg: Config) -> bool:
    """Whether setup.sh built the Python environment: it goes on to its report, and so to
    status 1 for a missing xelatex, too often for its exit status to say."""
    try:
        return subprocess.run([python(cfg), "-c", "import pymupdf, lxml"], capture_output=True).returncode == 0
    except (OSError, subprocess.CalledProcessError, SkillError):
        return False


def script(cfg: Config, name: str) -> str:
    return str(cfg.skill / "scripts" / name)


class SkillError(RuntimeError):
    """A skill script failed; the message ends with the last lines it printed."""


def new_transcription(cfg: Config, pdf: Path, project: Path, model: str, lang: str) -> None:
    """Lay out the project (OCR included).  Output goes to the console as it comes; on failure
    the error carries its last lines and, if Tesseract is the trouble, what Tesseract says."""
    from collections import deque
    from theon import tesseract
    tail: deque[str] = deque(maxlen=25)
    proc = subprocess.Popen(["bash", script(cfg, "new-transcription.sh"), str(pdf), str(project), model,
                             "--lang", lang], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            env=dict(os.environ), errors="replace")
    assert proc.stdout is not None
    for line in proc.stdout:
        print(line, end="", flush=True)
        tail.append(line.rstrip())
    if proc.wait() == 0:
        return
    said = tesseract.probe(lang) if any("tesseract" in l.lower() for l in tail) else ""
    first = (f"Tesseract fails in `{lang}`: {said.splitlines()[-1] if said else ''}".rstrip(": ")
             if said else f"new-transcription.sh exited with status {proc.returncode}")
    detail = ("Tesseract says:\n" + said + "\n\n" if said else "") + "Last output:\n" + "\n".join(
        l for l in tail if l.strip())
    raise SkillError(first + "\n" + detail)
