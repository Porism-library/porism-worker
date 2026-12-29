"""What the worker leaves on this machine, and `theon clean`, which deletes the old part of it.

Every agent run leaves its whole transcript in logs/, page images included, which comes to about
13 MB a run; every job leaves its folder in work/.  Neither is needed once the job is handed in.
Several workers may share the state folder, so nothing is deleted that

  - was changed in the last `days` days (at least one: a run can be silent for a while), or
  - belongs to a book that a worker on this machine is working on now.

Never touched, however old: spend.jsonl (the budget of an API key), the usage readings, the
reviews, the shared clones in repos/, and scans added by hand, which cannot be downloaded again.
A log's costs are kept, as a line of runs.csv, before the log goes.
"""
from __future__ import annotations

import csv
import errno
import json
import os
import shutil
import stat
import time
from collections import Counter
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path

from theon import costs
from theon.config import Config

DAYS = 7                                # `theon clean` keeps what is newer
LOGS_WARN = 5 * 10**9
FREE_WARN = 10 * 10**9
CHECK_EVERY_S = 24 * 3600
LOG_ENDINGS = (".jsonl", ".last.txt", "-traceback.txt")       # what the worker writes in logs/
RUNS_FIELDS = ("log", "written", "bytes", "model", "turns", "cost_usd", "input", "cache_write", "cache_read",
               "output", "peak_context", "zooms", "sheets", "pagetext", "images_read", "other_tools")


def size(n: float) -> str:
    return f"{n / 1e9:.1f} GB" if n >= 1e9 else f"{n / 1e6:.0f} MB" if n >= 1e6 else f"{n / 1e3:.0f} KB"


def _walk(path: Path):
    """lstat of `path` and of everything under it; links are not followed."""
    try:
        st = path.lstat()
    except OSError:
        return
    yield st
    if stat.S_ISDIR(st.st_mode):
        try:
            inside = list(path.iterdir())
        except OSError:
            return
        for p in inside:
            yield from _walk(p)


def last_change(path: Path) -> float:
    return max((st.st_mtime for st in _walk(path)), default=time.time())


def freed(paths: list[Path]) -> int:
    """The bytes that deleting `paths` gives back.  A book's page images are hard-linked into each
    of its job folders, so a file counts only when its last name goes."""
    names: Counter = Counter()
    files = {}
    for path in paths:
        for st in _walk(path):
            if stat.S_ISREG(st.st_mode):
                names[st.st_dev, st.st_ino] += 1
                files[st.st_dev, st.st_ino] = st
    return sum(st.st_size for key, st in files.items() if names[key] >= st.st_nlink)


def _alive(pid: int) -> bool:
    from theon.loop import _alive as alive
    return alive(pid)


def busy(cfg: Config) -> set[str]:
    """The books (or, for scout and skill jobs, the kinds of job) being worked on here now."""
    out = set()
    for f in cfg.work.glob("*.lock"):
        try:
            pid = int(f.read_text().strip())
            if pid != os.getpid() and _alive(pid):        # our own: a folder `clean` is deleting
                out.add(f.name.removesuffix(".lock").split("--")[0])
        except (OSError, ValueError):
            continue
    return out


@dataclass
class Plan:
    logs: list[Path] = field(default_factory=list)
    jobs: list[Path] = field(default_factory=list)
    scans: list[Path] = field(default_factory=list)       # laid-out pages and downloaded PDFs
    by_hand: int = 0                                      # old scans kept: no source to fetch them from

    @property
    def all(self) -> list[Path]:
        return self.logs + self.jobs + self.scans


def _idle(path: Path, before: float, held: set[str]) -> bool:
    return not path.is_symlink() and not any(b in path.name for b in held) and last_change(path) < before


def plan(cfg: Config, days: int = DAYS, *, scans: bool = False, now: float | None = None) -> Plan:
    before = (now or time.time()) - max(1, days) * 86400
    held, out = busy(cfg), Plan()
    if cfg.logs.is_dir():
        out.logs = sorted(p for p in cfg.logs.iterdir() if p.name.endswith(LOG_ENDINGS) and p.is_file()
                          and _idle(p, before, set()))
    if cfg.work.is_dir():
        out.jobs = sorted(p for p in cfg.work.iterdir() if p.is_dir() and p.name != "books" and _idle(p, before, held))
    if not scans:
        return out
    if (cfg.work / "books").is_dir():
        out.scans = sorted(p for p in (cfg.work / "books").iterdir() if p.is_dir() and _idle(p, before, held))
    if cfg.scans.is_dir() and not held:       # a scan's folder does not say which book it is of
        for meta in sorted(cfg.scans.rglob("scan.json")):
            if not _idle(meta.parent, before, set()):
                continue
            try:
                downloaded = json.loads(meta.read_text()).get("origin") != "added by hand"
            except (OSError, ValueError):
                downloaded = False
            if downloaded:
                out.scans.append(meta.parent)
            else:
                out.by_hand += 1
    return out


def used(path: Path) -> None:
    """Mark a book's scan as in use today: jobs only read it, so its files do not show it."""
    try:
        os.utime(path)
    except OSError:
        pass


@contextmanager
def _held(cfg: Config, name: str):
    """Hold the job's own lock while its folder goes, so that no worker starts on it meanwhile.
    Gives whether we have it."""
    from types import SimpleNamespace
    from theon.loop import JobLock
    lock = JobLock(cfg, SimpleNamespace(slug=name))       # type: ignore[arg-type]
    got = lock.acquire()
    try:
        yield got
    finally:
        if got:
            lock.release()


def _row(log: Path) -> dict:
    st = log.stat()
    return {**costs.summarize(log), "bytes": st.st_size,
            "written": datetime.fromtimestamp(st.st_mtime).astimezone().isoformat(timespec="seconds")}


def _write(cfg: Config, rows: list[dict]) -> None:
    with open(cfg.state / "runs.csv", "a", newline="") as f:
        w = csv.DictWriter(f, RUNS_FIELDS, extrasaction="ignore")
        if f.tell() == 0:
            w.writeheader()
        w.writerows(rows)


def kept_costs(cfg: Config) -> list[dict]:
    """The runs whose logs `theon clean` deleted, as costs.summarize gave them."""
    try:
        with open(cfg.state / "runs.csv", newline="") as f:
            rows = list(csv.DictReader(f))
    except OSError:
        return []
    out = []
    for r in rows:
        try:
            out.append({k: v if k in ("log", "written") else (v or None) if k == "model" else
                        (float(v) if v else None) if k == "cost_usd" else (int(v) if v else None) if k == "turns" else int(v or 0)
                        for k, v in r.items() if k})
        except (ValueError, TypeError):       # a line cut short, on a disk that was full
            continue
    return [r for r in out if set(RUNS_FIELDS) <= set(r)]


def _delete_folder(cfg: Config, d: Path) -> None:
    """Move the folder out of the workers' sight in one step, then delete it: a worker finds it
    whole or not at all."""
    bin = cfg.state / "deleting"
    bin.mkdir(exist_ok=True)
    gone = bin / f"{os.getpid()}-{time.time_ns()}"
    d.rename(gone)
    shutil.rmtree(gone)


def clean(cfg: Config, what: Plan, days: int = DAYS, *, say=print) -> list[str]:
    """Delete what the plan names, looking at each once more just before.  Returns what could not
    be deleted, and why."""
    before = time.time() - max(1, days) * 86400
    failed: list[str] = []
    rows: list[dict] = []
    for i, log in enumerate(what.logs, 1):
        try:
            if last_change(log) >= before:
                continue
            if log.suffix == ".jsonl":
                rows.append(_row(log))
                try:
                    _write(cfg, rows)
                    rows = []
                except OSError as e:
                    if e.errno != errno.ENOSPC:
                        raise
                    # A full disk is what this command is for: the log makes room for its line.
            log.unlink(missing_ok=True)
        except (OSError, ValueError, TypeError, AttributeError) as e:
            failed.append(f"{log}: {e}")
        if i % 500 == 0:
            say(f"  {i} of {len(what.logs)} logs")
    if rows:
        try:
            _write(cfg, rows)
        except OSError as e:
            failed.append(f"the costs of {len(rows)} deleted log(s) could not be written to runs.csv: {e}")
    shutil.rmtree(cfg.state / "deleting", ignore_errors=True)       # from a `clean` that was stopped
    for d in what.jobs:
        with _held(cfg, d.name) as ours:
            if ours and _idle(d, before, busy(cfg)):
                try:
                    _delete_folder(cfg, d)
                except OSError as e:
                    failed.append(f"{d}: {e}")
    for d in what.scans:
        if _idle(d, before, busy(cfg)):
            try:
                _delete_folder(cfg, d)
            except OSError as e:
                failed.append(f"{d}: {e}")
    shutil.rmtree(cfg.state / "deleting", ignore_errors=True)
    return failed


def logs_size(cfg: Config) -> int:
    try:
        with os.scandir(cfg.logs) as entries:
            return sum(e.stat(follow_symlinks=False).st_size for e in entries if e.is_file(follow_symlinks=False))
    except OSError:
        return 0


def free(cfg: Config) -> int:
    return shutil.disk_usage(cfg.state if cfg.state.exists() else Path.home()).free


def note(cfg: Config) -> str | None:
    """What to tell the volunteer about the disk, or None while there is nothing to say."""
    logs, left = logs_size(cfg), free(cfg)
    said = [f"the worker's logs take {size(logs)}"] if logs >= LOGS_WARN else []
    said += [f"this disk has only {size(left)} free"] if left < FREE_WARN else []
    if not said:
        return None
    return (f"{' and '.join(said)}. `theon clean` shows what old logs and job folders can go, "
            "and deletes them if you say yes; it is safe while a worker runs.")


class DiskCheck:
    """For the loop, which can run for weeks: looks when it starts and then once a day."""

    def __init__(self, cfg: Config):
        self.cfg, self.next = cfg, 0.0

    def __call__(self, now: float) -> str | None:
        if now < self.next:
            return None
        self.next = now + CHECK_EVERY_S
        try:
            return note(self.cfg)
        except OSError:
            return None
