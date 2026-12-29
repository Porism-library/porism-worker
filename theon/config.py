"""Where things live, and the few settings a volunteer can change.

Everything is read from the environment so that one command line needs no config file:

  THEON_CATALOG      the catalog repository (default porism-library/porism-catalog)
  THEON_STATE        local state: scan cache, job folders, logs (default ~/.local/state/theon)
  THEON_SKILL        a scan-to-pretext checkout to use instead of the pinned one
  THEON_PRETEXT      a PreTeXt checkout to use instead of the version the books build with
  THEON_REDRAW_SKILL a prefigure-redraw checkout to use instead of the pinned one (figures jobs)
  THEON_AGENT        the agent that does the work: claude (Claude Code, the default) or codex
  THEON_BILLING      api to run Claude Code on an API key instead of a plan, like --api (default: plan)
  THEON_BUDGET       with it, the most to spend, like --budget: 20/day, 100/week, 300/month, or 50 in all
  THEON_ANTHROPIC_API_KEY  the key, for the worker alone (default: ANTHROPIC_API_KEY)
  THEON_TRANSCRIBER  the model that transcribes entries, like --transcriber, e.g. sonnet; the other steps
                     keep the main model (default: the main model transcribes too)
  THEON_CODEX_MODEL  the model of every Codex run, reviews included (default: Codex's own default)
  THEON_CODEX_EFFORT the reasoning effort of every Codex run: low, medium, high, ... (default: the
                     model's own default)
  THEON_CLOSEUPS     1 to give entry jobs every page at double size before the agent starts,
                     so that it reads mathematics without zooming (a trial: compare a run
                     with `theon score` and `theon cost` before making it the default)
  THEON_WINDOW_PAGES a number of pages, e.g. 8, to transcribe a long entry in parts of about that
                     many pages, each by a fresh session (theon/windows.py); 0, the default, to
                     do every entry in one session (a trial, like THEON_CLOSEUPS)
  THEON_FINISH       0 to stop after opening an entry's pull request, instead of reviewing,
                     fixing and merging it (the default, 1)
  THEON_REVIEWERS    the reviewers that finish an entry (default claude,codex; codex is
                     skipped where it is not installed)
  THEON_JOB_EMAILS   1 to keep GitHub's emails about the catalog job issues you claim
                     (by default the worker sets each to "ignored" after commenting on it;
                     your own pull requests still notify you)
"""
from __future__ import annotations

import datetime as dt
import os
from dataclasses import dataclass, field
from pathlib import Path

from theon import __version__

# The skill the worker runs, pinned so that every volunteer converts with the same rules.
# Moving the pin is a pull request on this repository.
def public_domain_cutoff(today: dt.date | None = None) -> int:
    """Works published before this year are in the US public domain by age: 95 years of
    copyright ending December 31, so before 1931 in 2026, before 1932 in 2027.  Same rule
    as the catalog's publicDomainCutoff(); PORISM_YEAR overrides the current year."""
    year = int(os.environ.get("PORISM_YEAR") or 0) or (today or dt.datetime.now(dt.timezone.utc).date()).year
    return year - 95


SKILL_REPO = "https://github.com/porism-library/scan-to-pretext"
# The branch skill jobs open their pull requests against.
SKILL_BRANCH = "main"
# A full commit, so that it can be fetched by itself.
SKILL_COMMIT = "3133f3cc00f23bba9781e259c94eca3c3674f877"
# PreTeXt itself; which commit is the catalog's to say (pretext-version.json), for the books and
# the worker alike.
PRETEXT_REPO = "https://github.com/PreTeXtBook/pretext"
# The figure-redraw skill (figures jobs only), pinned to a full commit so that it can be
# fetched by itself.  THEON_REDRAW_SKILL points at a checkout instead.
REDRAW_REPO = "https://github.com/porism-library/prefigure-redraw"
REDRAW_COMMIT = "b620f82208930862a24a89df6767c0be062db251"

# Tesseract's language names for the catalog's language codes.
TESSERACT_LANG = {"en": "eng", "de": "deu", "fr": "fra", "la": "lat", "it": "ita",
                  "es": "spa", "ru": "rus", "nl": "nld", "sv": "swe", "pt": "por"}

USER_AGENT = f"porism-worker/{__version__} (+https://github.com/porism-library/porism-worker)"


@dataclass
class Config:
    catalog: str = field(default_factory=lambda: os.environ.get("THEON_CATALOG", "porism-library/porism-catalog"))
    state: Path = field(default_factory=lambda: Path(os.environ.get(
        "THEON_STATE", Path(os.environ.get("XDG_STATE_HOME", Path.home() / ".local/state")) / "theon")))
    skill_override: str | None = field(default_factory=lambda: os.environ.get("THEON_SKILL"))
    pretext_override: str | None = field(default_factory=lambda: os.environ.get("THEON_PRETEXT"))
    redraw_override: str | None = field(default_factory=lambda: os.environ.get("THEON_REDRAW_SKILL"))
    agent: str = field(default_factory=lambda: os.environ.get("THEON_AGENT", "claude"))
    transcriber: str | None = field(default_factory=lambda: os.environ.get("THEON_TRANSCRIBER") or None)
    closeups: bool = field(default_factory=lambda: os.environ.get("THEON_CLOSEUPS", "0") == "1")
    window_pages: int = field(default_factory=lambda: int(os.environ.get("THEON_WINDOW_PAGES") or 0))
    finish: bool = field(default_factory=lambda: os.environ.get("THEON_FINISH", "1") != "0")
    reviewers: tuple[str, ...] = field(default_factory=lambda: tuple(
        r.strip() for r in os.environ.get("THEON_REVIEWERS", "claude,codex").split(",") if r.strip()))
    # The volunteer's usage limit (budget curve, margin), set by `theon work`; None for commands
    # run by hand, which are not paced.
    pace: tuple[list[tuple[float, float]], float] | None = None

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
        return self.state / "skill" / SKILL_COMMIT[:12]

    @property
    def skill(self) -> Path:
        """The skill's own directory (the one holding SKILL.md)."""
        return self.skill_dir / "skill" / "scan-to-pretext"

    @property
    def redraw_skill(self) -> Path:
        """The prefigure-redraw skill's directory (the one holding SKILL.md)."""
        if self.redraw_override:
            return Path(self.redraw_override).expanduser().resolve()
        return self.state / "prefigure-redraw" / REDRAW_COMMIT[:12]

    def ensure(self) -> None:
        for d in (self.scans, self.work, self.logs):
            d.mkdir(parents=True, exist_ok=True)
