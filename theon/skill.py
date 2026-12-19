"""The pdf-to-pretext skill, at the commit this worker pins."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

from theon.config import SKILL_COMMIT, SKILL_REPO, Config


def ensure(cfg: Config, update_pretext: bool = True) -> Path:
    """Check out the pinned skill (once) and run its setup.  Returns the skill directory."""
    if not cfg.skill_override and not (cfg.skill / "SKILL.md").exists():
        d = cfg.skill_dir
        d.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", "init", "-q", str(d)], check=True)
        subprocess.run(["git", "-C", str(d), "fetch", "-q", "--depth", "50", SKILL_REPO, "ocr-for-scans"], check=True)
        subprocess.run(["git", "-C", str(d), "checkout", "-q", SKILL_COMMIT], check=True)
    if update_pretext:
        subprocess.run(["bash", str(cfg.skill / "scripts/setup.sh")], check=False)
    return cfg.skill


def commit(cfg: Config) -> str:
    res = subprocess.run(["git", "-C", str(cfg.skill), "rev-parse", "--short", "HEAD"],
                         capture_output=True, text=True)
    return res.stdout.strip() or "unknown"


def python(cfg: Config) -> str:
    """The Python the skill's scripts run with (PRETEXT_PYTHON, as pretext-location.sh finds it)."""
    res = subprocess.run(["bash", "-c", f'. "{cfg.skill}/scripts/pretext-location.sh"; echo "$PRETEXT_PYTHON"'],
                         capture_output=True, text=True, check=True)
    return res.stdout.strip().splitlines()[-1]


def script(cfg: Config, name: str) -> str:
    return str(cfg.skill / "scripts" / name)


def new_transcription(cfg: Config, pdf: Path, project: Path, model: str, lang: str) -> None:
    env = dict(os.environ)
    subprocess.run(["bash", script(cfg, "new-transcription.sh"), str(pdf), str(project), model, "--lang", lang],
                   check=True, env=env)
