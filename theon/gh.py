"""GitHub through the volunteer's own `gh` login.

The worker never sees or stores a token: every call goes through the `gh` command, which
the volunteer has logged in once.  The agent's environment never has it either.
"""
from __future__ import annotations

import json
import os
import subprocess
import threading
import time
from contextlib import contextmanager
from functools import lru_cache


class GitHubError(RuntimeError):
    pass


class RateLimited(RuntimeError):
    """GitHub's limit on calls is used up; `wait_s` until it can be asked again.  Not a
    GitHubError, so that code which reads one as "there is no such file" does not take this for an answer."""

    def __init__(self, wait_s: float):
        super().__init__(f"GitHub's limit on calls is used up; it can be asked again in {wait_s / 60:.0f} minutes")
        self.wait_s = wait_s


LIMIT_TRIES = 10          # then give up: this is not a limit that waiting clears
_local = threading.local()


def _limited(message: str) -> bool:
    return "rate limit" in message.lower()


@lru_cache(maxsize=1)
def _allow_escapes() -> tuple[str, ...]:
    """The option that makes `gh api` hand over text with control characters in it, for a gh that
    has it.  Newer versions refuse such text to protect a terminal, but here it is read by the
    worker: one garbled title in backlog.csv is enough.  Older versions stop at an option they
    do not know, so ask first.  Waiting for the refusal would not do: it comes after the
    request has been carried out, and sending a comment again would post it twice."""
    res = subprocess.run(["gh", "api", "--help"], capture_output=True, text=True)
    return ("--allow-escape-sequences",) if "--allow-escape-sequences" in res.stdout + res.stderr else ()


def _limit_wait() -> float:
    """Seconds until the hourly limit resets.  Asking costs no call.  When calls are left, the
    refusal was GitHub's limit on calls in quick succession, which clears in a minute or so."""
    res = subprocess.run(["gh", "api", "rate_limit"], capture_output=True, text=True)
    try:
        core = json.loads(res.stdout)["resources"]["core"]
        if core["remaining"] == 0:
            return min(3600.0, max(0.0, core["reset"] - time.time())) + 5
    except (ValueError, KeyError, TypeError):
        pass
    return 60.0


@contextmanager
def no_waiting():
    """Inside, a used-up limit raises RateLimited at once: for the loop between jobs, which
    waits in its own way so that it can still be stopped.  Elsewhere a call waits for the reset, so
    that a job that is done is still handed in."""
    before = getattr(_local, "raise_now", False)
    _local.raise_now = True
    try:
        yield
    finally:
        _local.raise_now = before


def _gh(cmd: list[str], **kwargs) -> subprocess.CompletedProcess:
    """Run a `gh api` command, waiting out GitHub's limit on calls.  A refused call did
    nothing, so it is safe to send again whatever its method."""
    cmd = [*cmd, *_allow_escapes()]
    for _ in range(LIMIT_TRIES):
        res = subprocess.run(cmd, capture_output=True, text=True, **kwargs)
        if res.returncode == 0 or not _limited(res.stderr + res.stdout):
            return res
        wait = _limit_wait()
        if getattr(_local, "raise_now", False):
            raise RateLimited(wait)
        print(f"{time.strftime('%H:%M:%S')}  GitHub's limit on calls is used up; waiting {wait / 60:.0f} minutes", flush=True)
        time.sleep(wait)
    return res


def api(path: str, method: str = "GET", body: dict | None = None) -> object:
    cmd = ["gh", "api", "-X", method, path, "-H", "Accept: application/vnd.github+json"]
    if body is not None:
        cmd += ["--input", "-"]
    res = _gh(cmd, input=json.dumps(body) if body is not None else None)
    if res.returncode != 0:
        raise GitHubError(f"gh api {method} {path}: {res.stderr.strip() or res.stdout.strip()}")
    return json.loads(res.stdout) if res.stdout.strip() else None


def raw(path: str) -> str:
    """A file's raw content through the contents API (works past the 1 MB JSON limit)."""
    res = _gh(["gh", "api", path, "-H", "Accept: application/vnd.github.raw"])
    if res.returncode != 0:
        raise GitHubError(f"gh api {path}: {res.stderr.strip()}")
    return res.stdout


def api_all(path: str) -> list:
    """Pages with per_page=100&page=N until a short page comes back."""
    out: list = []
    sep = "&" if "?" in path else "?"
    page = 1
    while True:
        batch = api(f"{path}{sep}per_page=100&page={page}")
        assert isinstance(batch, list)
        out.extend(batch)
        if len(batch) < 100:
            return out
        page += 1


@lru_cache(maxsize=1)
def login() -> str:
    me = api("user")
    assert isinstance(me, dict)
    return me["login"]


def issue_comments(repo: str, number: int) -> list[dict]:
    raw = api_all(f"repos/{repo}/issues/{number}/comments")
    return [{"id": c["id"], "user": c["user"]["login"], "is_bot": c["user"]["type"] == "Bot",
             "body": c["body"] or "", "created_at": c["created_at"], "updated_at": c["updated_at"]}
            for c in raw]


def comment(repo: str, number: int, body: str) -> dict:
    res = api(f"repos/{repo}/issues/{number}/comments", "POST", {"body": body})
    assert isinstance(res, dict)
    return res


def mute(repo: str, number: int) -> None:
    """Stop GitHub emailing this login about a job issue it has commented on.

    Commenting /claim, /renew, /release or /submit makes the volunteer a participant in the
    job issue, so every later bot reply and the close would be emailed to them.  Job issues are
    bookkeeping the worker reads itself, so it sets the issue to "ignored" for its own login.
    The pull requests a volunteer opens stay subscribed: a failed check or a reviewer's comment
    there is worth an email.  THEON_JOB_EMAILS=1 keeps job issue emails.  Best effort: a
    failure here never stops a job.
    """
    if os.environ.get("THEON_JOB_EMAILS") == "1":
        return
    try:
        issue = api(f"repos/{repo}/issues/{number}")
        assert isinstance(issue, dict)
        res = subprocess.run(
            ["gh", "api", "graphql", "-f", f"id={issue['node_id']}", "-f",
             "query=mutation($id: ID!) { updateSubscription(input: {subscribableId: $id, state: IGNORED})"
             " { subscribable { viewerSubscription } } }"],
            capture_output=True, text=True)
        if res.returncode != 0:
            raise GitHubError(res.stderr.strip())
    except Exception:  # noqa: BLE001 - only emails are at stake
        pass


def git_credential_args() -> list[str]:
    """git -c options that make git use the gh login for github.com."""
    return ["-c", "credential.https://github.com.helper=",
            "-c", "credential.https://github.com.helper=!gh auth git-credential"]
