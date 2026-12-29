"""Paying for Claude Code with an Anthropic API key instead of a plan: `--api --budget 20/day`.

A plan has usage windows that Claude Code reports; a key has none, only a bill.  So with a key
the worker paces by dollars: it writes down what every agent run cost (Claude Code's own figure,
at list price) in `spend.jsonl` in the state folder, starts a job only while the budget has room
for a costly one of its kind and size, and gives each run no more than what is left (`--max-budget-usd`).

A key is used only when the volunteer says `--api` (or THEON_BILLING=api) and names a budget.
Without that, the worker takes ANTHROPIC_API_KEY out of the agent's environment, because
`claude -p` would otherwise bill it even where a plan is logged in.

What cannot be read counts as spent, as in the plan's pacer: a run is written down with its
limit before it starts, and keeps that figure if its worker dies before saying what it cost.
That also holds room for the runs of other workers on this machine, which share the file.
"""
from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import TYPE_CHECKING

from theon.pacer import Verdict

if TYPE_CHECKING:
    from theon.catalog import Job

DAY = 86400
PERIODS = {"day": DAY, "week": 7 * DAY, "month": 30 * DAY}

# What Claude Code would sign in with before, or instead of, the key (its documented order).
KEY = "ANTHROPIC_API_KEY"
OTHER_LOGINS = ("ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_USE_BEDROCK", "CLAUDE_CODE_USE_VERTEX", "CLAUDE_CODE_USE_FOUNDRY")
HIDDEN = (KEY, "ANTHROPIC_AUTH_TOKEN", "CLAUDE_CODE_OAUTH_TOKEN")     # logins no sandboxed command may see
OUR_KEY = "THEON_ANTHROPIC_API_KEY"      # a key for the worker alone, which Claude Code itself never sees

# The room a job needs before it starts, in dollars.  A job cut off half-way is money lost, since
# the next worker begins it again, so these are near the most such jobs have cost, not the average.
# Entries and their reviews go by their pages: 14 Annals articles of 2 to 20 pages cost $0.95 to
# $5.62 to transcribe (at most 1 + 0.38 a page), and up to 0.8 + 0.23 a page more to review and
# correct.  Of 51 surveys 50 cost under $8, before their review.
ENTRY_USD = (2.0, 0.65)            # an entry with its review and corrections: to start, and per printed page
REVIEW_USD = (1.5, 0.30)
JOB_USD = {"survey": 11.0, "fix": 5.0, "skill": 5.0, "scout": 3.0}
FIGURE_USD = 6.0                   # one figure (median 1.28, but a hard one takes several rounds)
UNKNOWN_USD = 15.0                 # a job whose size the catalog does not say
RUN_USD = 25.0                     # no agent run may cost more, unless its job is a bigger one or --max-usd says so

# Claude Code's words when the account, not the job, is the trouble: every later run would fail too.
REFUSED = re.compile(r"credit balance (?:is )?too low|invalid api key|invalid x-api-key|disabled api key authentication|"
                     r"organization has been disabled|api usage limits|spend limit", re.I)


class Stopped(RuntimeError):
    """An agent run was not started, or was refused, because of the budget or the key."""


def parse_budget(spec: str) -> list[tuple[float, str | None]]:
    """[(20.0, "day"), (300.0, "month")] from "20/day,300/month"; [(50.0, None)], a total for
    this run of the worker, from "50"."""
    out: list[tuple[float, str | None]] = []
    for tok in (t.strip() for t in spec.split(",")):
        m = re.fullmatch(r"\$?(\d+(?:\.\d+)?)(?:/(day|week|month))?", tok)
        if not m or float(m[1]) <= 0:
            raise ValueError(f"budget {tok!r}: want dollars, e.g. 50 (this run in all), 20/day, 100/week or 300/month")
        out.append((float(m[1]), m[2]))
    return out


def api_key() -> str | None:
    return os.environ.get(OUR_KEY) or os.environ.get(KEY) or None


def _number(page: str) -> int | None:
    """27, or 18 for "xviii"; the brackets of an unprinted number are ignored."""
    page = page.strip().strip("[]").lower()
    if page.isdigit():
        return int(page)
    if not page or set(page) - set("ivxlcdm"):
        return None
    values = [dict(i=1, v=5, x=10, l=50, c=100, d=500, m=1000)[c] for c in page]
    return sum(-v if v < max(values[i:]) else v for i, v in enumerate(values))


def pages(job: "Job") -> int | None:
    """How many pages the job's entry has in print, from the book's record; None if it does not say."""
    for e in job.record.get("contents") or []:
        if isinstance(e, dict) and str(e.get("id")) == str(job.entry_id):
            first, _, last = str(e.get("pages") or "").partition("-")
            a, b = _number(first), _number(last or first)
            return b - a + 1 if a is not None and b is not None and b >= a else None
    return None


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


class Budget:
    """The volunteer's key and what it may still spend.  Stands in for pacer.Pacer in the loop."""

    def __init__(self, state: Path, limits: list[tuple[float, str | None]], key: str, job_usd: float | None = None):
        self.file = state / "spend.jsonl"
        self.limits = limits
        self.key = key
        self.job_usd = job_usd
        self.run_usd = RUN_USD
        self.session = uuid.uuid4().hex[:12]         # this run of the worker
        self.refused: str | None = None              # what the API said when it turned the key down

    # --- the record -------------------------------------------------------------------
    def _write(self, row: dict) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        with open(self.file, "a") as f:              # one short write, so two workers' lines do not mix
            f.write(json.dumps(row) + "\n")

    def runs(self) -> list[dict]:
        """Every agent run: {id, at, session, pid, usd}, `usd` its cost, or its limit while that is not known."""
        rows: dict[str, dict] = {}
        try:
            lines = self.file.read_text().splitlines()
        except FileNotFoundError:
            return []
        for line in lines:
            try:
                row = json.loads(line)
            except json.JSONDecodeError:
                continue
            if "cost" in row:
                if row["id"] in rows:
                    rows[row["id"]]["usd"] = row["cost"]
                    rows[row["id"]]["done"] = True
            else:
                rows[row["id"]] = dict(row, done=False)
        return list(rows.values())

    def _in(self, period: str | None, now: float, runs: list[dict]) -> list[dict]:
        if period is None:
            return [r for r in runs if r["session"] == self.session]
        return [r for r in runs if now - r["at"] < PERIODS[period]]

    def spent(self, period: str | None, now: float | None = None) -> float:
        now = now or time.time()
        return sum(r["usd"] for r in self._in(period, now, self.runs()))

    def left(self, now: float | None = None) -> float:
        now = now or time.time()
        return min(usd - self.spent(period, now) for usd, period in self.limits)

    def start(self, max_usd: float | None) -> tuple[str, float]:
        """Hold room for one agent run: its id and its limit in dollars."""
        cap = min(max_usd or self.run_usd, self.left())
        if cap < 0.01:
            # This may end up in a public comment, so it gives no figures.
            raise Stopped("the volunteer's spending limit was reached before the job was done")
        cap = int(cap * 100) / 100
        rid = uuid.uuid4().hex[:12]
        self._write({"id": rid, "at": time.time(), "session": self.session, "pid": os.getpid(), "usd": cap})
        return rid, cap

    def finish(self, rid: str, cost: float | None) -> None:
        """What the run cost.  None (it did not say) leaves its limit standing."""
        if cost is not None:
            self._write({"id": rid, "cost": round(float(cost), 6)})

    # --- the decision -----------------------------------------------------------------
    def need(self, job: "Job | None") -> float:
        """The dollars that must be left before this job starts."""
        if self.job_usd or job is None:
            return self.job_usd or UNKNOWN_USD
        if job.kind == "figures" and not job.entry_id:
            return FIGURE_USD                   # the job stops between two figures (jobs/figures.py)
        if job.kind in ("entry", "review"):
            n = pages(job)
            start, each = ENTRY_USD if job.kind == "entry" else REVIEW_USD
            return round(start + each * n, 2) if n else UNKNOWN_USD
        return JOB_USD.get(job.kind, UNKNOWN_USD)

    def never(self, job: "Job") -> str | None:
        """Why this job cannot start however long the worker waits, or None."""
        least = min(usd for usd, _ in self.limits)
        need = self.need(job)
        return f"it may cost ${need:g}, more than the budget of ${least:g} allows" if need > least else None

    def describe(self, now: float | None = None) -> str:
        return "; ".join(f"${self.spent(p, now):.2f} of ${usd:g} spent "
                         + (f"in the last {'24 hours' if p == 'day' else '7 days' if p == 'week' else '30 days'}" if p
                            else "in this run") for usd, p in self.limits)

    def reach(self) -> str:
        """What the whole budget is enough for, for a person to read."""
        least = min(usd for usd, _ in self.limits)
        if self.job_usd:
            return f"a job starts when ${self.job_usd:g} is left"
        most = int((least - ENTRY_USD[0]) / ENTRY_USD[1] + 1e-9)
        return (f"entries of up to {most} pages fit this budget; longer ones are left to others" if most > 0
                else "no entry fits this budget")

    def check(self, now: float | None = None, job: "Job | None" = None) -> Verdict:
        now = now or time.time()
        need, runs = self.need(job), self.runs()
        waits: list[float] = []
        for usd, period in self.limits:
            inside = sorted(self._in(period, now, runs), key=lambda r: r["at"])
            over = sum(r["usd"] for r in inside) + need - usd
            if over <= 1e-9:
                continue
            if period is None or need > usd:
                return Verdict(False, f"{self.describe(now)}; this job may need ${need:g}", final=True)
            # Room comes back as runs pass out of the window, the oldest first.  A run still going
            # on holds its limit, but will likely cost less: look again soon.
            wait = 0.0
            for r in inside:
                if not r["done"] and _alive(r["pid"]):
                    wait = 600.0
                    break
                over -= r["usd"]
                wait = r["at"] + PERIODS[period] - now + 1
                if over <= 1e-9:
                    break
            waits.append(wait)
        if waits:
            return Verdict(False, f"{self.describe(now)}; this job may need ${need:g}", wait_s=max(60.0, *waits))
        return Verdict(True, f"{self.describe(now)}; this job may need ${need:g}")

    def begin(self, job: "Job") -> None:
        """A job starts: a long chapter's single run may cost more than RUN_USD."""
        self.run_usd = max(RUN_USD, self.need(job))

    def record(self, readings: list) -> None:
        """A plan's usage readings, which a key does not have."""

    # --- the key ------------------------------------------------------------------------
    def key_problem(self) -> str | None:
        """Ask the API whether it takes the key (a list of models: no tokens); None if it does,
        or if nobody answered, which says nothing about the key."""
        base = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/")
        req = urllib.request.Request(base + "/v1/models?limit=1",
                                     headers={"x-api-key": self.key, "anthropic-version": "2023-06-01"})
        try:
            with urllib.request.urlopen(req, timeout=20):
                return None
        except urllib.error.HTTPError as e:
            return f"the Claude API turned the key down (HTTP {e.code})" if e.code in (401, 403) else None
        except OSError:
            return None


# The budget of this process, set once by theon/cli.py; None: Claude Code runs on the volunteer's plan.
active: Budget | None = None


def environment(env: dict[str, str]) -> dict[str, str]:
    """The agent's environment with exactly the login chosen: the key, or the plan's own."""
    env = {k: v for k, v in env.items() if k not in (KEY, OUR_KEY)}
    if active is None:
        env.pop("ANTHROPIC_AUTH_TOKEN", None)
        return env
    for k in OTHER_LOGINS:
        env.pop(k, None)
    env[KEY] = active.key
    # What keeps the key from the commands the agent runs is the sandbox's own setting (HIDDEN, in
    # agent.settings).  Not CLAUDE_CODE_SUBPROCESS_ENV_SCRUB: with it, Claude Code 2.1.358 let a
    # sandboxed command write to the home folder (Linux, tests/smoke/agent_sandbox.py).
    env.pop("CLAUDE_CODE_SUBPROCESS_ENV_SCRUB", None)
    return env
