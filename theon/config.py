"""Where things live, and the few settings a volunteer can change.

Everything is read from the environment so that one command line needs no config file:

  THEON_CATALOG      the catalog repository (default porism-library/porism-catalog)
  THEON_STATE        local state: scan cache, job folders, logs (default ~/.local/state/theon)
  THEON_SKILL        a pdf-to-pretext checkout to use instead of the pinned one
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

# The skill the worker runs, pinned so that every volunteer converts with the same rules.
# Moving the pin is a pull request on this repository.
SKILL_REPO = "https://github.com/porism-library/pdf-to-pretext"
SKILL_COMMIT = "c704db4"

# Tesseract's language names for the catalog's language codes.
TESSERACT_LANG = {"en": "eng", "de": "deu", "fr": "fra", "la": "lat", "it": "ita",
                  "es": "spa", "ru": "rus", "nl": "nld", "sv": "swe", "pt": "por"}

USER_AGENT = "porism-worker/0.1 (+https://github.com/porism-library/porism-worker)"


@dataclass
class Config:
    catalog: str = field(default_factory=lambda: os.environ.get("THEON_CATALOG", "porism-library/porism-catalog"))
    state: Path = field(default_factory=lambda: Path(os.environ.get(
        "THEON_STATE", Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "theon")))
    skill_override: str | None = field(default_factory=lambda: os.environ.get("THEON_SKILL"))

    @property
    def scans(self) -> Path:
        return self.state / "scans"

    @property
    def work(self) -> Path:
        return self.state / "work"

    @property
    def logs(self) -> Path:
        return self.state / "logs"

    @property
    def skill_dir(self) -> Path:
        if self.skill_override:
            return Path(self.skill_override).expanduser().resolve()
        return self.state / "skill" / SKILL_COMMIT

    @property
    def skill(self) -> Path:
        """The skill's own directory (the one holding SKILL.md)."""
        return self.skill_dir / "skill" / "pdf-to-pretext"

    def ensure(self) -> None:
        for d in (self.scans, self.work, self.logs):
            d.mkdir(parents=True, exist_ok=True)
