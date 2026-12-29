"""Running one agent phase, locked down: Claude Code here, Codex in theon/codex.py.

`run(..., backend="claude" | "codex")` picks the agent; the volunteer chooses it with
`theon work --agent` or THEON_AGENT.  For Claude Code:

What the agent can do is decided here, not by the volunteer's own Claude Code settings:
  - it works in the job's folder, and may read the skill's folder;
  - it may write only the files the job names;
  - the only commands it may run are the ones the job names (./scan, theon/tools, and for
    entries the skill's validate.sh), inside Claude Code's Bash sandbox, which may not
    fall back to running unsandboxed;
  - its only tools are Read, Write, Edit and Bash: no web tools and no MCP servers; the scan is
    already on disk;
  - it runs on the volunteer's Claude plan, or on an API key only when they chose that
    (theon/billing.py), and the commands it runs never see the key;
  - the GitHub login stays outside: GitHub tokens are removed from its environment, and
    the worker, not the agent, does every push and comment.
This is the v1 lockdown.  Running the agent phase inside a container (as Tau Ceti's
--bubble does) is the next step; see README.
"""
from __future__ import annotations

import json
import os
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from pathlib import Path

from theon import billing, models

SECRET_ENV = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN",
              "GIT_ASKPASS", "SSH_AUTH_SOCK")


@dataclass
class AgentResult:
    ok: bool
    text: str
    cost_usd: float | None
    usage: dict
    turns: int | None
    seconds: float
    log: Path
    session_id: str | None
    model: str | None = None
    claude_version: str | None = None
    rate_limit_events: list | None = None
    agent: str | None = None          # "Claude Code 2.1.332", "Codex 0.179.0": the program that ran


AGENTS = ("claude", "codex")

# The only tools Claude Code offers the agent.  Without this list every request also carries
# the descriptions of its other tools (Workflow, Skill, ScheduleWakeup, ...), most of the
# fixed part of a request, and in 2,000 logged runs no agent called one of them.
CLAUDE_TOOLS = ("Read", "Write", "Edit", "Bash")


def run(prompt: str, workdir: Path, log: Path, *, backend: str = "claude", **kw) -> AgentResult:
    if backend == "codex":
        from theon import codex
        return codex.run(prompt, workdir, log, **kw)
    if backend != "claude":
        raise ValueError(f"unknown agent {backend!r}: say claude or codex")
    return run_claude(prompt, workdir, log, **kw)


def tokens(runs: list[dict]) -> int | None:
    """Input and output tokens of the runs that report no cost (Codex's), or None."""
    total = sum(int((r.get("usage") or {}).get("input_tokens") or 0) + int((r.get("usage") or {}).get("output_tokens") or 0)
                for r in runs if r.get("cost_usd") is None)
    return total or None


def label(run: dict) -> str:
    """The agent of a recorded run, for provenance (runs recorded before `agent` existed were
    all Claude Code)."""
    return run.get("agent") or f"Claude Code {run.get('claude_version') or ''}".strip()


def settings(workdir: Path, readable: list[Path], writable: list[str], commands: list[str]) -> dict:
    allow = ["Read(./**)"]
    allow += [f"Read(/{Path(p).resolve()}/**)" for p in readable]     # "//" = absolute path
    allow += [f"Edit(./{w})" for w in writable]          # Edit rules cover Write too
    # The same files by absolute path ("//" starts an absolute path in a rule): agents often
    # write to the full path, and the relative rule alone does not match that.
    allow += [f"Edit(/{workdir.resolve()}/{w})" for w in writable]
    allow += [f"Bash({c} *)" for c in commands]
    return {
        "permissions": {
            "defaultMode": "dontAsk",
            "allow": allow,
            "deny": ["WebFetch", "WebSearch", "Read(~/.ssh/**)", "Read(~/.config/gh/**)",
                     "Read(~/.aws/**)", "Read(~/.gnupg/**)", "Read(~/.netrc)"],
            "denyInsteadOfPrompting": True,
            "disableBypassPermissionsMode": "disable",
        },
        "sandbox": {
            "enabled": True,
            "failIfUnavailable": True,
            "allowUnsandboxedCommands": False,
            "autoAllowBashIfSandboxed": False,
            "network": {"allowedDomains": [], "strictAllowlist": True},
            "credentials": {"envVars": [{"name": k, "mode": "deny"} for k in billing.HIDDEN]},
        },
        "disableAllHooks": True,
        "enableAllProjectMcpServers": False,
    }


def clean_env() -> dict[str, str]:
    """No GitHub credentials, and no trace of an enclosing Claude Code session (when theon
    itself is run from one), so the agent starts as a fresh session of its own.

    And the prompt cache kept for 5 minutes: on a Claude plan Claude Code keeps it for an hour,
    and writing it costs 2 times the input price instead of 1.25.  An agent here hardly ever
    waits 5 minutes between two requests (never in 379 figure runs)."""
    env = {k: v for k, v in os.environ.items()
           if k not in SECRET_ENV and k not in ("CLAUDECODE", "CLAUDE_CODE_ENTRYPOINT", "CLAUDE_CODE_SESSION_ID")}
    env.setdefault("FORCE_PROMPT_CACHING_5M", "1")
    return billing.environment(env)


def claude_command(prompt: str, claude: str | None = None) -> list[str]:
    """Claude Code without the volunteer's own settings, which could also name a model."""
    return [claude or os.environ.get("THEON_CLAUDE", "claude"), "-p", prompt,
            "--output-format", "stream-json", "--verbose",
            "--permission-mode", "dontAsk",
            "--setting-sources", "project,local",
            "--strict-mcp-config", "--mcp-config", json.dumps({"mcpServers": {}})]


def stop(proc: subprocess.Popen, out) -> dict:
    """Stop Claude Code and return its last word, which says what the run cost: it gives one
    after an interrupt, and none after a plain kill."""
    final: dict = {}
    proc.send_signal(signal.SIGINT)
    late = threading.Timer(20, proc.kill)
    late.start()
    try:
        assert proc.stdout
        for line in proc.stdout:
            out.write(line.replace(billing.active.key, "[API key]") if billing.active else line)
            try:
                ev = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(ev, dict) and ev.get("type") == "result":
                final = ev
        proc.wait()
    finally:
        late.cancel()
    return final


def run_claude(prompt: str, workdir: Path, log: Path, *, readable: list[Path], writable: list[str],
        commands: list[str], model: str | None = None, max_usd: float | None = None,
        claude: str | None = None, floor: bool | str = False) -> AgentResult:
    """`floor`: stop with models.TooLight as soon as a model that may not write mathematics
    answers, whether it is the volunteer's default or one Claude Code fell back to.
    "transcribing": the lighter models that --transcriber allows may answer too."""
    env = clean_env()
    cmd = claude_command(prompt, claude) + [
        "--settings", json.dumps(settings(workdir, readable, writable, commands)),
        "--tools", ",".join(t for t in CLAUDE_TOOLS if commands or t != "Bash"),   # no shell where every command is refused
        "--disallowedTools", "WebFetch", "WebSearch", "Task", "Agent"]
    for p in readable:
        cmd += ["--add-dir", str(p)]
    if model:
        cmd += ["--model", model]
    budget, rid = billing.active, None
    if budget:
        rid, max_usd = budget.start(max_usd)
    if max_usd:
        cmd += ["--max-budget-usd", str(max_usd)]
    log.parent.mkdir(parents=True, exist_ok=True)
    start = time.monotonic()
    final: dict = {}
    init: dict = {}
    rate_events: list[dict] = []
    answered = False                  # whether the model answered at all, so that the run cost something
    with open(log, "w") as out:
        # Its own session, so a Ctrl-C at the terminal reaches the worker, which decides
        # (first Ctrl-C: let the step finish; second: stop now), and not the agent directly.
        proc = subprocess.Popen(cmd, cwd=workdir, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1, start_new_session=True)
        assert proc.stdout
        try:
            for line in proc.stdout:
                out.write(line.replace(budget.key, "[API key]") if budget else line)
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if ev.get("type") == "result":
                    final = ev
                elif ev.get("type") == "system" and ev.get("subtype") == "init":
                    init = ev
                elif ev.get("type") == "rate_limit_event":
                    rate_events.append({**ev, "observed_at": time.time()})
                if ev.get("type") == "assistant" and (ev.get("message") or {}).get("model") != "<synthetic>":
                    answered = True
                if floor:
                    message = ev.get("message") if ev.get("type") == "assistant" else None
                    now = (message or {}).get("model") if message else init.get("model") if ev is init else None
                    # "<synthetic>": a message Claude Code wrote itself, such as an error.
                    if now and not now.startswith("<") and (
                            why := models.problem(now, transcribing=floor == "transcribing")):
                        raise models.TooLight(f"stopped: {why}")
            proc.wait()
        except (KeyboardInterrupt, models.TooLight):
            final = stop(proc, out) or final
            raise
        finally:
            if budget and rid:
                cost = final.get("total_cost_usd")
                budget.finish(rid, cost if cost is not None else None if answered else 0.0)
    if budget and final.get("is_error") and billing.REFUSED.search(str(final.get("result", ""))):
        budget.refused = str(final["result"])[:300].replace(budget.key, "[API key]")
    return AgentResult(
        ok=proc.returncode == 0 and not final.get("is_error", True),
        text=str(final.get("result", "")),
        cost_usd=final.get("total_cost_usd"),
        usage=final.get("usage") or {},
        turns=final.get("num_turns"),
        seconds=round(time.monotonic() - start, 1),
        log=log,
        session_id=final.get("session_id"),
        model=init.get("model"),
        claude_version=init.get("claude_code_version"),
        rate_limit_events=rate_events,
        agent=f"Claude Code {init.get('claude_code_version') or ''}".strip(),
    )
