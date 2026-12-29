"""The scan-to-pretext skill, at the commit this worker pins."""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

from theon.config import REDRAW_COMMIT, REDRAW_REPO, SKILL_COMMIT, SKILL_REPO, Config


def _check_out(repo: str, commit: str, dest: Path) -> None:
    """The one commit (its full name) of `repo` at `dest`, whole or not at all."""
    tmp = dest.with_name(dest.name + ".partial")
    if tmp.exists():
        shutil.rmtree(tmp)
    tmp.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["git", "init", "-q", str(tmp)], check=True)
    # GitHub asks for a login when an address does not exist: fail then, instead of waiting for one.
    subprocess.run(["git", "-C", str(tmp), "fetch", "-q", "--depth", "1", repo, commit], check=True,
                   env={**os.environ, "GIT_TERMINAL_PROMPT": "0"})
    subprocess.run(["git", "-C", str(tmp), "checkout", "-q", "FETCH_HEAD"], check=True)
    tmp.rename(dest)


def ensure(cfg: Config, update_pretext: bool = True) -> Path:
    """Check out the pinned skill (once) and run its setup.  Returns the skill directory."""
    if not cfg.skill_override and not (cfg.skill / "SKILL.md").exists():
        _check_out(SKILL_REPO, SKILL_COMMIT, cfg.skill_dir)
    if update_pretext:
        drop_broken_venv()
        subprocess.run(["bash", str(cfg.skill / "scripts/setup.sh")], check=False)
    return cfg.skill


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
