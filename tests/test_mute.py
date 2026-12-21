"""The worker sets the job issues it comments on to "ignored", so GitHub stops emailing about them."""
import subprocess

from theon import gh


def test_mute_ignores_the_issue(monkeypatch):
    calls = []
    monkeypatch.delenv("THEON_JOB_EMAILS", raising=False)
    monkeypatch.setattr(gh, "api", lambda path, *a, **k: {"node_id": "I_abc"})
    monkeypatch.setattr(subprocess, "run", lambda cmd, **k: calls.append(cmd) or subprocess.CompletedProcess(cmd, 0, "", ""))
    gh.mute("o/r", 7)
    assert calls and "id=I_abc" in calls[0] and any("IGNORED" in c for c in calls[0])


def test_mute_is_best_effort(monkeypatch):
    monkeypatch.delenv("THEON_JOB_EMAILS", raising=False)
    def boom(*a, **k):
        raise gh.GitHubError("no network")
    monkeypatch.setattr(gh, "api", boom)
    gh.mute("o/r", 7)   # does not raise


def test_mute_can_be_turned_off(monkeypatch):
    monkeypatch.setenv("THEON_JOB_EMAILS", "1")
    monkeypatch.setattr(gh, "api", lambda *a, **k: (_ for _ in ()).throw(AssertionError("called")))
    gh.mute("o/r", 7)
