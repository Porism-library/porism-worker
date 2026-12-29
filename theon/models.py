"""Which models may write a book's mathematics.

A light model's entry passes every check and still reads look-alike symbols wrongly (≻ as >,
α as a): in the trial on Hardy's chapter II one made six errors that change the meaning.  So the
jobs that write or settle the text of a book need a model on the list below.  Raising the floor,
or adding a new family of models, is a change to FLOOR.  Other jobs (scouting, figures, whose
redraws are compared with the scan by measurement and by a second agent) run on any model.

One lighter model may do the first of the two steps of an entry: a volunteer can let Sonnet
transcribe (`--transcriber sonnet`), because a model above the floor then reviews the entry and
settles every finding.  Its name on the pull request tells that reviewer to look more closely
(prompts/review-closely.md).  In trials on three chapters Sonnet read two as well as Opus, and in
the third mixed up a and α, some of which an ordinary review missed.

A dry run may use a lighter model, to compare it with `theon score`; its result is never
handed in.
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

# The least version of each family that may write mathematics.  A family that is not here is
# refused, whether it is known to be light (Haiku, Sonnet, Terra, Luna) or not tried yet.
FLOOR = {"opus": (5, 5), "fable": (5, 0), "mythos": (5, 0),      # Claude
         "sol": (6, 1), "astra": (6, 0)}                         # GPT
# The least version of each lighter family that may transcribe an entry for a stronger model to review.
TRANSCRIBERS = {"sonnet": (5, 6)}
# Entries, the survey's glyph census, and the jobs that correct an entry.
KINDS = ("survey", "entry", "review", "fix")
FIX = {"claude": "Add `--model opus` to the command.",
       "codex": "Add `--model gpt-6.1-sol` to the command, or set THEON_CODEX_MODEL."}


class TooLight(RuntimeError):
    """The agent is running, or would run, a model that may not write mathematics."""


def read(name: str) -> tuple[str, tuple[int, int]] | None:
    """("opus", (5, 5)) from claude-opus-5-5, us.anthropic.claude-opus-5-5-v1 or
    claude-opus-5-5[1m]; ("sol", (6, 1)) from gpt-6.1-sol; None if the name has another form."""
    if m := re.search(r"claude-([a-z]+)-(\d{1,2})(?!\d)(?:-(\d{1,2})(?!\d))?", name):
        return m[1], (int(m[2]), int(m[3] or 0))
    if m := re.search(r"gpt-(\d+)(?:\.(\d+))?-([a-z]+)", name):
        return m[3], (int(m[1]), int(m[2] or 0))
    return None


def problem(name: str | None, agent: str = "claude", *, transcribing: bool = False) -> str | None:
    """Why this model may not write mathematics, or None if it may.  `transcribing`: it was chosen
    with --transcriber, for the step that a stronger model reviews."""
    known = read(name) if name else None
    floor = {**FLOOR, **TRANSCRIBERS} if transcribing else FLOOR
    if known and known[1] >= floor.get(known[0], (999, 0)):
        return None
    if transcribing:
        return (f"this would transcribe with {name or 'an unknown model'}. `--transcriber` takes Claude Sonnet 5.6 or "
                "later, or a model that may write entries by itself.")
    what = f"this would run {name}" if name else "no model is chosen, and Codex's default changes between releases"
    return ("entries, glyph censuses and their corrections need Claude Opus 5.5 or later, Claude Fable 5 or later, "
            f"GPT-6.1 Sol or later, or GPT-6 Astra or later; {what}. Lighter models misread look-alike "
            f"symbols. {FIX.get(agent, '')}").strip()


def running(agent: str, model: str | None, cwd: Path) -> str | None:
    """The model the agent would run, asked without spending a token; None if it cannot say.
    Codex: the volunteer's choice, "" when there is none."""
    from theon import agent as agents
    if agent == "codex":
        from theon import codex
        return codex.choice(model)[0] or ""
    try:        # `/usage` is answered by the program itself, after it has said which model it is on
        out = subprocess.run(agents.claude_command("/usage") + (["--model", model] if model else []),
                             cwd=cwd, env=agents.clean_env(), capture_output=True, text=True, timeout=120).stdout
    except (OSError, subprocess.TimeoutExpired):
        return None
    for line in out.splitlines():
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(ev, dict) and ev.get("type") == "system" and ev.get("subtype") == "init":
            return ev.get("model")
    return None


def used(runs: list[dict]) -> str:
    """The models of a job's agent runs, for its pull request: "claude-opus-5-5"."""
    return ", ".join(dict.fromkeys(str(r["model"]) for r in runs if r.get("model"))) or "model not recorded"


def too_light(runs: list[dict], *, transcribing: bool = False) -> str | None:
    """The first model among a job's earlier runs that may not write mathematics, or None
    (runs that did not record one are from before the floor)."""
    return next((str(r["model"]) for r in runs if r.get("model") and problem(str(r["model"]), transcribing=transcribing)), None)


def light_transcriber(pr_body: str | None) -> str | None:
    """The model below the floor that an entry's pull request says transcribed it, or None.
    The worker's own line stands last, after the agent's notes."""
    made = re.findall(r"Made by porism-worker [^\n]*", pr_body or "")
    names = re.findall(r"\b(?:claude|gpt)-[\w.-]+", made[-1]) if made else []
    return next((n for n in names if read(n) and problem(n)), None)
