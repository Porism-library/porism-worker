"""Usage pacing: the worker spends only the share of the volunteer's plan they allow.

The rule is Tau Ceti's (reimplemented here, not copied): for each usage window of the
plan (the rolling five-hour window and the weekly one), a job may start only while the
share already used is below a budget curve for the share of the window that has passed.
`--pace 0:10,50:40,100:60` means: 10% may be used at once, 40% by half-way, 60% by the
end.  `--max 50` is the flat curve 0:50,100:50.  A window whose use cannot be read counts
as full, never as free.

Where the readings come from, for Claude Code (both documented outputs):
  - every agent run's stream-json carries `rate_limit_event` messages (utilization 0-1,
    resets_at, rate_limit_type); the worker keeps the latest of each window;
  - `claude -p /usage` reports the plan's meters (`usage_report.rate_limits.limits`),
    which the worker asks for when it has no fresh reading.
For Codex, `codex app-server`'s `account/rateLimits/read` (theon/codex.py), asked whenever
there is no fresh reading, since `codex exec` reports none while it runs.
"""
from __future__ import annotations

import json
import math
import os
import subprocess
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

WINDOW_SECONDS = {"five_hour": 5 * 3600, "seven_day": 7 * 86400}
KIND_TO_WINDOW = {"session": "five_hour", "five_hour": "five_hour",
                  "weekly_all": "seven_day", "seven_day": "seven_day"}

def window_seconds(window: str) -> int:
    """The length of a window: a known one, or `30_day` and the like (codex.windows_from_rate_limits)."""
    return WINDOW_SECONDS.get(window) or int(window.split("_")[0]) * 86400


FRESH_SECONDS = 15 * 60          # a reading older than this is refreshed before deciding


def parse_curve(spec: str) -> list[tuple[float, float]]:
    pts: dict[float, float] = {}
    for tok in (t.strip() for t in spec.split(",")):
        if not tok:
            continue
        t_s, _, b_s = tok.partition(":")
        t, b = float(t_s), float(b_s)
        if not (math.isfinite(t) and math.isfinite(b)) or not 0 <= t <= 100 or not 0 <= b <= 100:
            raise ValueError(f"pace point {tok!r}: want time:budget, both 0-100")
        pts[t] = b
    if not pts:
        raise ValueError(f"no pace points in {spec!r}")
    pts.setdefault(0.0, pts[min(pts)])
    pts.setdefault(100.0, pts[max(pts)])
    return sorted(pts.items())


def flat(cap: float) -> list[tuple[float, float]]:
    return [(0.0, cap), (100.0, cap)]


def budget(curve: list[tuple[float, float]], elapsed: float) -> float:
    e = max(0.0, min(100.0, elapsed))
    for (t0, b0), (t1, b1) in zip(curve, curve[1:]):
        if e <= t1:
            return b1 if t1 == t0 else b0 + (e - t0) / (t1 - t0) * (b1 - b0)
    return curve[-1][1]


@dataclass
class Reading:
    window: str
    used: float              # percent, 0-100
    resets_at: float          # unix seconds
    observed_at: float


@dataclass
class Verdict:
    ok: bool
    reason: str
    wait_s: float = 0.0
    final: bool = False       # waiting will not help (a total budget is spent: theon/billing.py)


class Pacer:
    def __init__(self, state: Path, curve: list[tuple[float, float]], margin: float = 5.0,
                 claude: str = "claude", agent: str = "claude"):
        # Each agent's plan has its own windows under the same names, so its own file.
        self.file = state / ("usage.json" if agent == "claude" else f"usage-{agent}.json")
        self.curve = curve
        self.margin = margin
        self.claude = claude if claude != "claude" else os.environ.get("THEON_CLAUDE", "claude")
        self.agent = agent

    # --- readings -------------------------------------------------------------------
    def load(self) -> dict[str, Reading]:
        if not self.file.exists():
            return {}
        raw = json.loads(self.file.read_text())
        return {k: Reading(**v) for k, v in raw.items()}

    def save(self, readings: dict[str, Reading]) -> None:
        self.file.parent.mkdir(parents=True, exist_ok=True)
        self.file.write_text(json.dumps({k: vars(v) for k, v in readings.items()}, indent=2))

    def record(self, new: list[Reading]) -> None:
        readings = self.load()
        for r in new:
            old = readings.get(r.window)
            if old is None or r.observed_at >= old.observed_at:
                readings[r.window] = r
        self.save(readings)

    def probe(self) -> list[Reading]:
        """Ask the agent for the plan's meters.  Returns [] if it cannot say."""
        if self.agent == "codex":
            from theon import codex
            got = codex.read_rate_limits()
            now = time.time()
            out = [Reading(w, used, reset, now) for w, used, reset in codex.windows_from_rate_limits(got or {})]
            if out:         # every window the plan has, so one it no longer has is dropped
                self.save({r.window: r for r in out})
            return out
        from theon import billing
        try:
            # Without an API key, which would hide the plan: Claude Code then reports no windows.
            res = subprocess.run([self.claude, "-p", "/usage", "--output-format", "stream-json", "--verbose"],
                                 env=billing.environment(dict(os.environ)), capture_output=True, text=True, timeout=120)
        except (OSError, subprocess.TimeoutExpired):
            return []
        out: list[Reading] = []
        for line in res.stdout.splitlines():
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            out += readings_from_event(ev, time.time())
        if out:
            self.record(out)
        return out

    # --- the decision -----------------------------------------------------------------
    def check(self, now: float | None = None, kind: str | None = None) -> Verdict:
        """May a job start?  `kind` matters only to a budget in dollars (theon/billing.py)."""
        now = now or time.time()
        readings = self.load()
        if not readings or any(now - r.observed_at > FRESH_SECONDS and now < r.resets_at
                               for r in readings.values()):
            got = self.probe()
            # Codex reports usage only when asked, so an old reading says nothing about the
            # jobs run since; Claude Code's runs keep its readings current by themselves.
            readings = self.load() if got or self.agent != "codex" else {}
        if not readings:
            who = ("Codex logged in with a ChatGPT plan (`codex login`)" if self.agent == "codex"
                   else "Claude Code logged in to a Pro or Max plan")
            return Verdict(False, f"usage cannot be read (counts as full); is {who}?", 30 * 60)
        waits: list[float] = []
        notes: list[str] = []
        blocked = False
        for w, r in sorted(readings.items(), key=lambda kv: window_seconds(kv[0])):
            length = window_seconds(w)
            if now >= r.resets_at:
                notes.append(f"{w}: reset since last reading")
                continue
            elapsed = 100.0 * (1 - (r.resets_at - now) / length)
            allowed = budget(self.curve, elapsed)
            if r.used + self.margin <= allowed:
                notes.append(f"{w}: {r.used:.0f}% used, {allowed:.0f}% allowed now")
                continue
            blocked = True
            notes.append(f"{w}: {r.used:.0f}% used, {allowed:.0f}% allowed now")
            waits.append(self._free_in(r, length, now))
        if blocked:
            return Verdict(False, "; ".join(notes), max(60.0, min(waits)))
        return Verdict(True, "; ".join(notes) or "no windows reported")

    def _free_in(self, r: Reading, length: float, now: float) -> float:
        """Seconds until the curve allows this window again (or it resets)."""
        start = r.resets_at - length
        for step in range(1, 201):
            t = now + step * length / 200
            if t >= r.resets_at:
                break
            if r.used + self.margin <= budget(self.curve, 100.0 * (t - start) / length):
                return t - now
        return r.resets_at - now + 60


def readings_from_event(ev: dict, observed: float) -> list[Reading]:
    """Readings from one stream-json message, of either documented shape."""
    out: list[Reading] = []
    info = ev.get("rate_limit_info") if ev.get("type") == "rate_limit_event" else None
    if isinstance(info, dict):
        # The CLI writes camelCase (resetsAt, rateLimitType, unifiedWindows); the SDK's
        # documented model is snake_case.  Read both.  unifiedWindows, when present, gives
        # every window at once.
        windows = info.get("unifiedWindows") or info.get("unified_windows")
        if isinstance(windows, dict):
            for name, wi in windows.items():
                w = KIND_TO_WINDOW.get(name)
                util = (wi or {}).get("utilization")
                reset = (wi or {}).get("resetsAt", (wi or {}).get("resets_at"))
                if w and util is not None and reset:
                    out.append(Reading(w, 100.0 * float(util), float(reset), observed))
        else:
            w = KIND_TO_WINDOW.get(str(info.get("rateLimitType", info.get("rate_limit_type"))))
            util = info.get("utilization")
            reset = info.get("resetsAt", info.get("resets_at"))
            if w and util is not None and reset:
                out.append(Reading(w, 100.0 * float(util), float(reset), observed))
    report = ev.get("usage_report")
    if report is None and isinstance(ev.get("message"), dict):
        report = ev["message"].get("usage_report")
    limits = (((report or {}).get("rate_limits") or {}).get("limits")) or []
    for row in limits:
        w = KIND_TO_WINDOW.get(str(row.get("kind")))
        if not w or row.get("percent") is None or not row.get("resets_at"):
            continue
        reset = datetime.fromisoformat(str(row["resets_at"]).replace("Z", "+00:00")).timestamp()
        out.append(Reading(w, float(row["percent"]), reset, observed))
    return out
