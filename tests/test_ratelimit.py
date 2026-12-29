import json
import subprocess
import time

import pytest

from theon import catalog, gh, loop
from theon.config import Config

LIMIT = "gh: API rate limit exceeded for user ID 1. (HTTP 403)"


@pytest.fixture(autouse=True)
def no_model_question(monkeypatch):
    """The loop asks the agent which model it runs: not in a test."""
    from theon import models
    monkeypatch.setattr(models, "running", lambda *a: None)


def fake_gh(monkeypatch, answers, remaining=0, reset_in=600):
    """`gh` gives these answers in turn (a string is an error); returns the calls and the sleeps."""
    calls, slept, left = [], [], list(answers)

    def run(cmd, **kw):
        if cmd[2] == "--help":
            return subprocess.CompletedProcess(cmd, 0, "", "")
        if cmd[2] == "rate_limit":
            core = {"remaining": remaining, "reset": time.time() + reset_in}
            return subprocess.CompletedProcess(cmd, 0, json.dumps({"resources": {"core": core}}), "")
        calls.append(cmd)
        a = left.pop(0)
        return subprocess.CompletedProcess(cmd, 1, "", a) if isinstance(a, str) else \
            subprocess.CompletedProcess(cmd, 0, json.dumps(a), "")
    monkeypatch.setattr(gh.subprocess, "run", run)
    monkeypatch.setattr(gh.time, "sleep", slept.append)
    return calls, slept


def test_a_call_waits_for_the_reset_and_is_sent_again(monkeypatch):
    calls, slept = fake_gh(monkeypatch, [LIMIT, {"id": 7}])
    assert gh.comment("o/r", 1, "/submit") == {"id": 7}
    assert len(calls) == 2 and 595 < slept[0] < 610


def test_calls_in_quick_succession_wait_a_minute(monkeypatch):
    _, slept = fake_gh(monkeypatch, ["You have exceeded a secondary rate limit", {}], remaining=4000)
    gh.api("user")
    assert slept == [60]


def test_other_errors_do_not_wait(monkeypatch):
    _, slept = fake_gh(monkeypatch, ["gh: Not Found (HTTP 404)"])
    with pytest.raises(gh.GitHubError):
        gh.api("repos/o/r")
    assert slept == []


def test_a_limit_is_not_read_as_a_missing_file(monkeypatch):
    fake_gh(monkeypatch, [LIMIT])
    with gh.no_waiting(), pytest.raises(gh.RateLimited):
        catalog.load_reviewers("o/r")


@pytest.mark.parametrize("error, wait", [(gh.RateLimited(1234), 1234), (gh.GitHubError("502"), loop.IDLE_SLEEP_S[0])])
def test_the_loop_waits_between_jobs_and_goes_on(tmp_path, monkeypatch, error, wait):
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    looked, slept = [], []

    def list_jobs(repo):
        looked.append(1)
        if len(looked) == 1:
            raise error
        return []
    monkeypatch.setattr(catalog, "list_jobs", list_jobs)
    monkeypatch.setattr(loop, "UpdateCheck", lambda v: lambda now: None)
    monkeypatch.setattr(loop.gh, "login", lambda: "me")
    monkeypatch.setattr(loop.Stopper, "sleep", lambda self, s, every=None: slept.append(s))
    monkeypatch.setattr(loop.Stopper, "requested", property(lambda self: len(looked) == 2))
    assert loop.run_loop(Config(), pacer=None) == 0
    assert slept[0] == wait and len(looked) == 2


def test_an_idle_worker_survives_the_limit(monkeypatch):
    def limited(cfg):
        raise gh.RateLimited(60)
    monkeypatch.setattr(loop, "renew_held", limited)
    loop.renew_idle(Config())
