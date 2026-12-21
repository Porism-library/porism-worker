"""GitHub through the volunteer's own `gh` login.

The worker never sees or stores a token: every call goes through the `gh` command, which
the volunteer has logged in once.  The agent's environment never has it either.
"""
from __future__ import annotations

import json
import os
import subprocess
from functools import lru_cache


class GitHubError(RuntimeError):
    pass


def api(path: str, method: str = "GET", body: dict | None = None) -> object:
    cmd = ["gh", "api", "-X", method, path, "-H", "Accept: application/vnd.github+json"]
    if body is not None:
        cmd += ["--input", "-"]
    res = subprocess.run(cmd, input=json.dumps(body) if body is not None else None,
                         capture_output=True, text=True)
    if res.returncode != 0:
        raise GitHubError(f"gh api {method} {path}: {res.stderr.strip() or res.stdout.strip()}")
    return json.loads(res.stdout) if res.stdout.strip() else None


def raw(path: str) -> str:
    """A file's raw content through the contents API (works past the 1 MB JSON limit)."""
    res = subprocess.run(["gh", "api", path, "-H", "Accept: application/vnd.github.raw"],
                         capture_output=True, text=True)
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
