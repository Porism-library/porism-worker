"""Job claims, worked out from a job issue's comments.

A faithful port of the catalog's scripts/claims.mjs, so that the worker reaches the same
answer the catalog's bot does without waiting for it.  The bot's status comment is still
what decides: a worker starts only after the bot names it as the holder (see catalog.py).

Commands, one per comment:
  /claim              take the job (first valid claim wins)
  /renew              extend your lease
  /release [note]     give the job back, with an optional progress note
  /submit <PR link>   hand in the work; the job moves to in-review
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

LEASE_HOURS = 48
RENEW_EVERY_HOURS = 6
STATUS_MARKER = "<!-- porism-claim-status -->"
# In a command's own comment, once the bot turned it down for a limit (jobs held at once, days renewed).
LIMIT_MARKER = "<!-- porism-claim-limit -->"
_STATE = re.compile(r"<!-- porism-state (\{.*?\}) -->", re.S)
_COMMAND = re.compile(r"^\s*/(claim|renew|release|submit)\b(.*)$", re.I | re.M)
_PR = re.compile(r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+")


def parse_time(s: str) -> datetime:
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def iso(t: datetime) -> str:
    return t.astimezone(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def parse_command(body: str) -> tuple[str, str] | None:
    m = _COMMAND.search(body or "")
    return (m.group(1).lower(), m.group(2).strip()) if m else None


@dataclass(frozen=True)
class ClaimState:
    status: str = "open"          # open | claimed | submitted
    by: str | None = None
    since: str | None = None
    expires: str | None = None
    pr: str | None = None
    note: str | None = None


NOT_A_REVIEWER = "refused: review, skill and fix jobs are for the reviewers listed in reviewers.yml"


# Job kinds only the catalog's reviewers may claim (claims.mjs RESTRICTED).
RESTRICTED = ("review", "skill", "fix")


def claim_rule(kind: str, reviewers: list[str] | None):
    """Who may claim a job, as in the catalog's claims.mjs: review, skill and fix jobs are for the
    accounts in the catalog's reviewers.yml; anything else is open to all (None).  reviewers
    None: the catalog has no such list, so nothing is restricted."""
    if kind not in RESTRICTED or reviewers is None:
        return None
    allowed = {str(u).lower() for u in reviewers}
    return lambda user: str(user).lower() in allowed


def replay(comments: list[dict], now: datetime | None = None,
           lease_hours: float = LEASE_HOURS, can_claim=None) -> tuple[ClaimState, list[dict]]:
    """comments: [{user, body, created_at}] in any order, bots already left out.
    can_claim: None, or a function of a login (claim_rule): other claims are refused."""
    now = now or datetime.now(timezone.utc)
    lease = timedelta(hours=lease_hours)
    state = ClaimState()
    log: list[dict] = []

    def expired(t: datetime) -> bool:
        return state.status == "claimed" and t >= parse_time(state.expires)

    # A command counts from its comment's last edit (as in the catalog's claims.mjs): an old
    # comment edited into "/claim" must not win over a claim made honestly in between.
    def when(c: dict) -> str:
        u = c.get("updated_at")
        return u if u and u != c["created_at"] else c["created_at"]

    for c in sorted(({**c, "created_at": when(c)} for c in comments), key=lambda c: parse_time(c["created_at"])):
        cmd = parse_command(c["body"])
        if not cmd:
            continue
        verb, arg = cmd
        t = parse_time(c["created_at"])
        user = c["user"]
        if expired(t):
            log.append({"at": state.expires, "user": state.by, "result": "lease lapsed"})
            state = ClaimState(note=state.note)
        mine = state.by == user
        if verb == "claim":
            if can_claim and not can_claim(user):
                log.append({"at": c["created_at"], "user": user, "result": NOT_A_REVIEWER})
            elif state.status == "open":
                state = ClaimState("claimed", user, c["created_at"], iso(t + lease), None, state.note)
                log.append({"at": c["created_at"], "user": user, "result": "claimed"})
            else:
                log.append({"at": c["created_at"], "user": user, "result": f"refused: {state.status} by {state.by}"})
        elif verb == "renew":
            if state.status == "claimed" and mine:
                state = replace(state, expires=iso(t + lease))
                log.append({"at": c["created_at"], "user": user, "result": "renewed"})
            else:
                log.append({"at": c["created_at"], "user": user, "result": "refused: not the holder"})
        elif verb == "release":
            if state.status == "claimed" and mine:
                state = ClaimState(note=arg or None)
                log.append({"at": c["created_at"], "user": user, "result": "released"})
            else:
                log.append({"at": c["created_at"], "user": user, "result": "refused: not the holder"})
        elif verb == "submit":
            m = _PR.search(arg)
            if state.status == "claimed" and mine and m:
                state = replace(state, status="submitted", expires=None, pr=m.group(0))
                log.append({"at": c["created_at"], "user": user, "result": "submitted"})
            else:
                log.append({"at": c["created_at"], "user": user,
                            "result": "refused: not the holder" if m else "refused: no pull request link"})
    if expired(now):
        log.append({"at": state.expires, "user": state.by, "result": "lease lapsed"})
        state = ClaimState(note=state.note)
    return state, log


SAME_FAILURE = 3


def keeps_failing(comments: list[dict], since: datetime | None) -> str | None:
    """What stopped the job each of the last SAME_FAILURE times or more, when that was the same check of
    the finished work every time; else None.  Only failures after `since`, when this version
    of the worker was made, count: a newer one may have put the check right."""
    notes = []
    for c in sorted(comments, key=lambda c: parse_time(c["created_at"])):
        cmd = parse_command(c["body"])
        if cmd and cmd[0] == "release" and "failed its checks:" in c["body"] and (not since or parse_time(c["created_at"]) >= since):
            notes.append(c["body"].split("failed its checks:", 1)[1].strip())
        elif cmd and cmd[0] in ("release", "submit"):
            notes = []                     # stopped for another reason, or handed in
    alike = [re.sub(r"\d+", "#", n) for n in notes[-SAME_FAILURE:]]
    if len(alike) < SAME_FAILURE or len(set(alike)) > 1:
        return None
    return " ".join(notes[-1].split()).removeprefix("- ")[:200]


def bot_state(comments: list[dict]) -> tuple[ClaimState, str] | None:
    """The claim state the catalog's bot last published, and when, or None if it has not yet."""
    for c in comments:
        if c["is_bot"] and STATUS_MARKER in c["body"]:
            m = _STATE.search(c["body"])
            if m:
                d = json.loads(m.group(1))
                return ClaimState(**{k: d.get(k) for k in ClaimState.__dataclass_fields__}), c["updated_at"]
    return None
