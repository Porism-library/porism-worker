"""Opening a pull request with the volunteer's own GitHub login, then /submit.

The branch goes to the repository itself when the volunteer may push there, and to the
volunteer's fork otherwise, as in Tau Ceti.  Re-running a job updates the same branch
and the same pull request.
"""
from __future__ import annotations

import fcntl
import subprocess
from contextlib import contextmanager
from pathlib import Path

from theon import gh
from theon.config import Config


def _git(repo_dir: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *gh.git_credential_args(), "-C", str(repo_dir), *args],
                          capture_output=True, text=True, check=check)


@contextmanager
def clone_lock(d: Path):
    """One worker at a time changes the shared clone of a repository (several workers, or a
    worker and a finish, may run on one machine)."""
    d.parent.mkdir(parents=True, exist_ok=True)
    with open(d.parent / f"{d.name}.lock", "w") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(f, fcntl.LOCK_UN)


def checkout(cfg: Config, repo: str, base: str | None = None) -> tuple[Path, str]:
    """A clone of `repo` in the state folder, fetched up to date.  Returns (dir, default branch).
    The clone is shared by every job on this machine: change its working tree only inside
    `clone_lock`, or make a private clone from it (`private_clone`)."""
    if base is None:
        info = gh.api(f"repos/{repo}")
        assert isinstance(info, dict)
        base = info["default_branch"]
    d = cfg.state / "repos" / repo.replace("/", "--")
    with clone_lock(d):
        if not (d / ".git").exists():
            subprocess.run(["git", *gh.git_credential_args(), "clone", "-q", f"https://github.com/{repo}", str(d)],
                           check=True)
        _git(d, "fetch", "-q", "origin", base)
        _git(d, "fetch", "-q", "origin", "+refs/pull/*/head:refs/remotes/origin/pr/*", check=False)
    return d, base


def private_clone(cfg: Config, repo: str, dest: Path) -> tuple[Path, str]:
    """A clone of `repo` of this job's own, borrowing the shared clone's objects, so that
    jobs running side by side never switch branches under each other."""
    shared, base = checkout(cfg, repo)
    if not (dest / ".git").exists():
        dest.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["git", *gh.git_credential_args(), "clone", "-q", "--reference", str(shared),
                        f"https://github.com/{repo}", str(dest)], check=True)
    _git(dest, "fetch", "-q", "origin", base)
    return dest, base


def _identity(d: Path) -> list[str]:
    name = _git(d, "config", "user.name", check=False).stdout.strip()
    email = _git(d, "config", "user.email", check=False).stdout.strip()
    if name and email:
        return []
    me = gh.api("user")
    assert isinstance(me, dict)
    return ["-c", f"user.name={me.get('name') or me['login']}",
            "-c", f"user.email={me['id']}+{me['login']}@users.noreply.github.com"]


def open_pr(cfg: Config, repo: str, branch: str, files, title: str, body: str, message: str,
            base: str | None = None) -> str:
    """`files`: {path: text or bytes}, or a function given the clone (at the base branch's
    head) that returns them, for changes that must be made against the latest base.
    `base`: the branch to open the pull request against (default: the repository's default)."""
    d, base = checkout(cfg, repo, base)
    with clone_lock(d):
        return _open_pr(cfg, repo, d, base, branch, files, title, body, message)


def _open_pr(cfg: Config, repo: str, d: Path, base: str, branch: str, files, title: str, body: str,
             message: str) -> str:
    _git(d, "reset", "-q", "--hard")           # this clone is the worker's own: drop any half-made commit
    _git(d, "checkout", "-q", "-B", branch, f"origin/{base}")
    if callable(files):
        files = files(d)
    for rel, content in files.items():
        p = d / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            p.write_bytes(content)
        else:
            p.write_text(content)
        _git(d, "add", "--force", rel)       # named on purpose, even where a .gitignore pattern matches
    _git(d, *_identity(d), "commit", "-q", "-m", message)

    me = gh.login()
    perms = (gh.api(f"repos/{repo}") or {}).get("permissions", {})  # type: ignore[union-attr]
    if perms.get("push"):
        remote, head = f"https://github.com/{repo}", branch
    else:
        fork = gh.api(f"repos/{repo}/forks", "POST", {"default_branch_only": True})
        assert isinstance(fork, dict)
        remote, head = fork["clone_url"], f"{me}:{branch}"
    _git(d, "push", "-q", "--force", remote, f"HEAD:refs/heads/{branch}")

    owner = repo.split("/")[0] if ":" not in head else me
    existing = gh.api(f"repos/{repo}/pulls?state=open&head={owner}:{branch}")
    if isinstance(existing, list) and existing:
        pr = existing[0]
        gh.api(f"repos/{repo}/pulls/{pr['number']}", "PATCH", {"title": title, "body": body})
        return pr["html_url"]
    pr = gh.api(f"repos/{repo}/pulls", "POST",
                {"title": title, "head": head, "base": base, "body": body, "maintainer_can_modify": True})
    assert isinstance(pr, dict)
    return pr["html_url"]
