"""The worker's version: when its commit was made, and which commit it is.

2026.12.23.1608+g122daef is the commit 122daef, made on December 23, 2026 at 16:08 UTC (the
last number is the time without leading zeros: 5 is 00:05).  Nobody raises it by hand: every
merge to main is a new commit, so it has a later version.  Volunteers install a release: the
tag v2026.12.23.1608 that a maintainer puts on that commit with the Release workflow.  `hatch_build.py` works it out from
git when the worker is built, and an installed worker reads it from its package metadata; a
worker run from a checkout asks git each time, and says `.dirty` when files were changed.

Standard library only, and nothing from theon at the top: the build loads this file alone.
"""
from __future__ import annotations

import datetime as dt
import subprocess
from pathlib import Path

REPO = "porism-library/porism-worker"
UNKNOWN = "0+unknown"           # built from a copy without its git history
CHECK_EVERY_S = 3600


def format_version(when: dt.datetime, sha: str, dirty: bool = False) -> str:
    t = when.astimezone(dt.timezone.utc)
    return f"{t.year}.{t.month}.{t.day}.{t.hour * 100 + t.minute}+g{sha[:7]}{'.dirty' if dirty else ''}"


def release(version: str) -> tuple[int, ...]:
    """The part that is compared: (2026, 12, 23, 1608)."""
    return tuple(int(n) for n in version.partition("+")[0].split("."))


def from_git(root: Path) -> str | None:
    """The version of the checkout at `root`, or None if it is not one."""
    if not (root / ".git").exists():        # a file, not a folder, in a git worktree
        return None

    def git(*args: str) -> str:
        return subprocess.run(["git", "-C", str(root), *args], capture_output=True, text=True,
                              check=True, timeout=30).stdout.strip()
    try:
        seconds, sha = git("log", "-1", "--format=%ct %H").split()
        dirty = bool(git("status", "--porcelain", "--untracked-files=no"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return None
    return format_version(dt.datetime.fromtimestamp(int(seconds), dt.timezone.utc), sha, dirty)


def current() -> str:
    root = Path(__file__).resolve().parent.parent
    if (root / "hatch_build.py").exists():  # a checkout, not an installed package
        found = from_git(root)
        if found:
            return found
    from importlib import metadata
    try:
        return metadata.version("porism-worker")
    except metadata.PackageNotFoundError:
        return UNKNOWN


def made(version: str) -> dt.datetime | None:
    """When the worker's commit was made, or None if its version does not say."""
    try:
        y, m, d, hm = release(version)
        return dt.datetime(y, m, d, hm // 100, hm % 100, tzinfo=dt.timezone.utc)
    except ValueError:
        return None


def tag(version: str) -> str:
    return "v" + version.partition("+")[0]


def install_command(version: str) -> str:
    return f"uv tool install git+https://github.com/{REPO}@{tag(version)}"


def latest() -> str:
    """The version of the newest release.  Raises gh.GitHubError if GitHub does not answer, or
    there is none yet."""
    from theon import gh
    r = gh.api(f"repos/{REPO}/releases/latest")
    assert isinstance(r, dict)
    return str(r["tag_name"]).removeprefix("v")


def update_note(mine: str, newest: str) -> str | None:
    """What to tell the volunteer, or None when there is nothing newer."""
    if release(newest) <= release(mine):
        return None
    return (f"a newer version of the worker is out: {newest} (this is {mine}). "
            f"Stop the worker, then run `{install_command(newest)}` and `theon setup`.")


class UpdateCheck:
    """For the loop: looks at most once an hour, says each new version once, and never
    gets in the way of the work when GitHub does not answer."""

    def __init__(self, mine: str):
        self.mine = mine
        self.said: str | None = None
        self.next = 0.0

    def __call__(self, now: float) -> str | None:
        if now < self.next:
            return None
        self.next = now + CHECK_EVERY_S
        try:
            newest = latest()
        except Exception:  # noqa: BLE001 - only a notice is at stake
            return None
        if newest == self.said:
            return None
        note = update_note(self.mine, newest)
        if note:
            self.said = newest
        return note
