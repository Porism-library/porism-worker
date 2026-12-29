"""Running one agent phase with Codex (OpenAI's coding agent), locked down as far as Codex allows.

What differs from Claude Code (theon/agent.py), and how the worker makes up for it:
  - Codex's sandbox works by folder, not by file or command: the agent may write anywhere in
    the job's folder (and the system's temporary directory), may read files elsewhere, and
    may run any command, with no network.  Claude Code's per-file and per-command rules
    have no counterpart.  So after the run the worker compares the job's folder with a
    snapshot taken before it, and fails the run if any file outside the job's list changed
    (see `outside_writes`).  The checks every job already makes on its output still apply.
  - No volunteer settings: `--ignore-user-config` drops their config.toml (MCP servers,
    hooks, profiles; the login is kept), `--ignore-rules` their command rules; web search,
    subagents, hooks and memories are switched off by `-c` overrides; commands are never
    escalated for approval (`approval_policy = "never"`).
  - GitHub credentials are removed from its environment, as for Claude Code.
  - No cost in dollars and no budget flag: Codex reports tokens, which the worker records.
  - Usage windows are not in `codex exec --json`; the pacer reads them from
    `codex app-server` (`account/rateLimits/read`), see `read_rate_limits`.
  - The model and reasoning effort are the volunteer's (`choice`, below), and hold for every
    Codex run whatever job asked for it.  If OpenAI answers with another model, the run stops.
Event and setting names follow Codex's source (openai/codex, `codex-rs/exec/src/exec_events.rs`,
`codex-rs/core/config.schema.json`, `codex-rs/app-server-protocol`), as of release 0.179.
"""
from __future__ import annotations

import fnmatch
import json
import os
import subprocess
import time
from pathlib import Path

from theon import __version__, billing, models
from theon.agent import SECRET_ENV, AgentResult

# Prepended to every job prompt.  The prompts were written for Claude Code; these lines say
# what Codex does differently, and what the trials on Hardy's Orders of Infinity showed it needs.
PREAMBLE = """\
You are running in Codex. These instructions were written for Claude Code, which has its own
tools for reading files; you have only the shell. So, besides the `./scan` commands they name,
read files with plain read-only commands: `cat`, `sed -n`, `head`, `ls`, `rg`, `wc`. Where they
say "all your commands are ./scan", read it as: the only commands that change anything are
`./scan` and your edits to the files the job names. Open page images and zooms (PNG files) with
`view_image`; reading an image's bytes with a command shows you nothing. Commands run in a
sandbox with no network, which you do not need. The worker checks afterwards which files
changed, and a change to any file the job does not name fails the job. Work through to the end
of the task without stopping to ask; anything you cannot settle goes into the notes for the
reviewer.

"""

# Files a run may leave behind besides the ones the job names: builds, caches, git's own.
BY_PRODUCTS = [".git/**", "output/**", "generated-assets/**", "**/__pycache__/**", "**/.DS_Store",
               "transcription/*-validation.txt", "transcription/assembled*"]

OVERRIDES = [
    'approval_policy="never"',
    'sandbox_workspace_write.network_access=false',
    'web_search="disabled"',
    'features.multi_agent=false',
    'features.multi_agent_v2=false',
    'features.hooks=false',
    'features.memories=false',
]


class Rerouted(RuntimeError):
    """OpenAI's server answered with a model other than the one the volunteer chose."""


def choice(model: str | None = None) -> tuple[str | None, str | None]:
    """The (model, reasoning effort) of every Codex run: the caller's model, else
    THEON_CODEX_MODEL; and THEON_CODEX_EFFORT.  None is Codex's own default, which moves with
    Codex releases and can be its most expensive model.  Read here, where Codex is started,
    so that no job kind, reviewer or retry can run with anything else."""
    return model or os.environ.get("THEON_CODEX_MODEL") or None, os.environ.get("THEON_CODEX_EFFORT") or None


def describe(model: str | None = None) -> str:
    m, e = choice(model)
    return f"{m or 'its default model'}, {e or 'default'} effort"


def catalogue(codex: str) -> dict[str, list[str]]:
    """The models this Codex knows and the efforts each takes ({} if it cannot say).  No tokens."""
    try:
        out = subprocess.run([codex, "debug", "models"], capture_output=True, text=True, timeout=60).stdout
        return {m["slug"]: [e["effort"] for e in m.get("supported_reasoning_levels") or []]
                for m in json.loads(out)["models"]}
    except (OSError, subprocess.TimeoutExpired, ValueError, KeyError, TypeError):
        return {}


def choice_problem(codex: str, model: str | None = None) -> str | None:
    """Why the chosen model and effort cannot run, or None.  Codex itself passes a misspelt
    one on, so without this every job would be claimed and then fail."""
    m, e = choice(model)
    known = catalogue(codex) if m else {}
    if not known:
        return None
    if m not in known:
        return f"Codex does not list a model {m!r}; it lists {', '.join(known)}"
    if e and known[m] and e not in known[m]:
        return f"{m} has no reasoning effort {e!r}; it takes {', '.join(known[m])}"
    return None


def command(prompt: str, workdir: Path, last_message: Path, model: str | None, codex: str) -> list[str]:
    model, effort = choice(model)
    cmd = [codex, "exec", "--json", "--cd", str(workdir), "--sandbox", "workspace-write",
           "--skip-git-repo-check", "--ignore-user-config", "--ignore-rules",
           "--no-subagents", "--output-last-message", str(last_message)]
    for o in OVERRIDES:
        cmd += ["-c", o]
    if model:
        # Fast mode, which some models start in, spends usage faster for the same answer.
        cmd += ["-m", model, "-c", "features.fast_mode=false"]
    if effort:
        cmd += ["-c", f"model_reasoning_effort={json.dumps(effort)}"]
    return cmd + [PREAMBLE + prompt]


def snapshot(root: Path) -> dict[str, tuple[int, int]]:
    """Every file under root (relative path -> size, modification time in ns)."""
    out: dict[str, tuple[int, int]] = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d != ".git"]
        for name in filenames:
            p = Path(dirpath) / name
            try:
                st = p.stat()
            except OSError:
                continue
            out[p.relative_to(root).as_posix()] = (st.st_size, st.st_mtime_ns)
    return out


def _matches(path: str, patterns: list[str]) -> bool:
    for pat in patterns:
        pat = pat[2:] if pat.startswith("./") else pat
        if fnmatch.fnmatchcase(path, pat) or (pat.endswith("/**") and path.startswith(pat[:-3] + "/")):
            return True
        if pat.startswith("**/") and fnmatch.fnmatchcase(path.rsplit("/", 1)[-1], pat[3:]):
            return True
    return False


def outside_writes(before: dict, after: dict, writable: list[str]) -> list[str]:
    """Files created, changed or deleted by the run that the job did not allow."""
    touched = {p for p in after if before.get(p) != after[p]} | {p for p in before if p not in after}
    return sorted(p for p in touched if not _matches(p, writable + BY_PRODUCTS))


# Where Codex's command line is when it is not on PATH: the Codex and ChatGPT apps carry one.
BUNDLED = ("/Applications/Codex.app/Contents/Resources/codex-cli/bin/codex",
           "/Applications/ChatGPT.app/Contents/Resources/codex-cli/bin/codex")


def find() -> str | None:
    """The codex program: THEON_CODEX, else `codex` on PATH, else one bundled with an app."""
    import shutil
    named = os.environ.get("THEON_CODEX")
    if named:
        return named
    on_path = shutil.which("codex")
    if on_path:
        return on_path
    home = os.path.expanduser("~")
    for p in BUNDLED + tuple(home + b for b in BUNDLED):
        if os.access(p, os.X_OK):
            return p
    return None


def version(codex: str = "codex") -> str | None:
    try:
        out = subprocess.run([codex, "--version"], capture_output=True, text=True, timeout=30).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return None
    return out.split()[-1] if out else None


def run(prompt: str, workdir: Path, log: Path, *, readable: list[Path], writable: list[str],
        commands: list[str], model: str | None = None, max_usd: float | None = None,
        codex: str | None = None, floor: bool = False) -> AgentResult:
    """`readable` and `commands` are what the job allows; Codex cannot hold the agent to them
    (it reads broadly and runs any command in its sandbox), so they shape only the prompt,
    which names them.  `max_usd` has no Codex counterpart and is ignored.
    `floor`: refuse a model that may not write mathematics (theon/models.py)."""
    codex = codex or find() or "codex"
    model, effort = choice(model)
    if floor and (why := models.problem(model, "codex")):
        raise models.TooLight(f"not started: {why}")
    env = {k: v for k, v in os.environ.items()
           if k not in SECRET_ENV and k not in (billing.KEY, billing.OUR_KEY) and not k.startswith("CODEX_THREAD") and k not in ("CODEX_SANDBOX", "CODEX_CI")}
    log.parent.mkdir(parents=True, exist_ok=True)
    last = log.with_suffix(".last.txt")
    before = snapshot(workdir)
    start = time.monotonic()
    usage = {"input_tokens": 0, "cached_input_tokens": 0, "output_tokens": 0, "reasoning_output_tokens": 0}
    steps = 0
    thread_id = None
    errors: list[str] = []
    failed = False
    final_text = ""
    with open(log, "w") as out:
        proc = subprocess.Popen(command(prompt, workdir, last, model, codex), cwd=workdir, env=env,
                                stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                text=True, bufsize=1, start_new_session=True)
        assert proc.stdout
        try:
            for line in proc.stdout:
                out.write(line)
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    continue
                kind = ev.get("type")
                if kind == "thread.started":
                    thread_id = ev.get("thread_id")
                elif kind == "turn.completed":
                    for k, v in (ev.get("usage") or {}).items():
                        if isinstance(v, (int, float)):
                            usage[k] = usage.get(k, 0) + v
                elif kind == "turn.failed":
                    failed = True
                    errors.append(str((ev.get("error") or {}).get("message", "turn failed")))
                elif kind == "error":
                    errors.append(str(ev.get("message", "")))
                elif kind == "item.completed":
                    item = ev.get("item") or {}
                    if model and item.get("type") == "error" and str(item.get("message")).startswith("model rerouted:"):
                        raise Rerouted(f"stopped: {model} was chosen, but OpenAI answered with another model "
                                       f"({item['message']})")
                    if item.get("type") == "agent_message":
                        final_text = str(item.get("text", ""))
                    elif item.get("type") in ("command_execution", "file_change", "tool_call", "mcp_tool_call"):
                        steps += 1
            proc.wait()
        except (KeyboardInterrupt, Rerouted):
            proc.terminate()
            try:
                proc.wait(timeout=20)
            except subprocess.TimeoutExpired:
                proc.kill()
            raise
    if last.exists():
        final_text = last.read_text() or final_text
    strays = outside_writes(before, snapshot(workdir), writable)
    ok = proc.returncode == 0 and not failed
    if strays:
        ok = False
        final_text = ("The agent changed files the job does not allow: " + ", ".join(strays[:20])
                      + ("" if len(strays) <= 20 else f" and {len(strays) - 20} more") + "\n\n" + final_text)
    elif errors and not ok:
        final_text = "; ".join(e for e in errors if e) + "\n\n" + final_text
    ver = version(codex)
    return AgentResult(
        ok=ok, text=final_text, cost_usd=None, usage=usage, turns=steps,
        seconds=round(time.monotonic() - start, 1), log=log, session_id=thread_id,
        model=model or "codex-default",
        agent=(f"Codex {ver}" if ver else "Codex") + (f", {effort} effort" if effort else ""),
        rate_limit_events=[],
    )


# --- usage windows -------------------------------------------------------------------------

def read_rate_limits(codex: str | None = None, timeout: float = 60) -> dict | None:
    """The plan's usage, from `codex app-server`'s `account/rateLimits/read` (JSON-RPC, one
    message per line on stdin/stdout).  Returns the response's result, or None."""
    codex = codex or find() or "codex"
    msgs = [
        {"id": 1, "method": "initialize",
         "params": {"clientInfo": {"name": "theon", "title": "Porism worker", "version": __version__}}},
        {"method": "initialized"},
        {"id": 2, "method": "account/rateLimits/read"},
    ]
    try:
        proc = subprocess.Popen([codex, "app-server"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.DEVNULL, text=True, bufsize=1)
    except OSError:
        return None
    assert proc.stdin and proc.stdout
    deadline = time.monotonic() + timeout
    result = None
    try:
        proc.stdin.write(json.dumps(msgs[0]) + "\n")
        proc.stdin.flush()
        sent_rest = False
        for line in proc.stdout:
            if time.monotonic() > deadline:
                break
            try:
                msg = json.loads(line)
            except json.JSONDecodeError:
                continue
            if msg.get("id") == 1 and not sent_rest:
                proc.stdin.write(json.dumps(msgs[1]) + "\n" + json.dumps(msgs[2]) + "\n")
                proc.stdin.flush()
                sent_rest = True
            elif msg.get("id") == 2:
                result = msg.get("result")
                break
    except (OSError, ValueError):
        result = None
    finally:
        proc.kill()
        proc.wait()
    return result if isinstance(result, dict) else None


def windows_from_rate_limits(result: dict) -> list[tuple[str, float, float]]:
    """(window, percent used, resets at) for each window the plan has: five hours, a week, or
    another length (`30_day`).  Codex names its windows primary and secondary; which is which
    is read from their length.  A window with no reset time counts as just begun."""
    by_id = result.get("rateLimitsByLimitId") or {}
    snap = by_id.get("codex") or result.get("rateLimits") or {}
    out = []
    for key in ("primary", "secondary"):
        w = snap.get(key) or {}
        mins, used, reset = w.get("windowDurationMins"), w.get("usedPercent"), w.get("resetsAt")
        if used is None or not mins:
            continue
        reset = reset or time.time() + mins * 60
        if mins <= 6 * 60:
            name = "five_hour"
        elif 6 * 24 * 60 <= mins <= 8 * 24 * 60:
            name = "seven_day"
        else:
            name = f"{max(1, round(mins / 1440))}_day"
        out.append((name, float(used), float(reset)))
    return out
