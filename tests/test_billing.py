"""Claude Code on an API key: which login the agent gets, and pacing by dollars."""
import json
import os
import stat
import textwrap
import time

import pytest

from theon import agent, billing, catalog, cli, loop, models
from theon.billing import Budget, parse_budget
from theon.config import Config

KEY = "sk-ant-test"


@pytest.fixture(autouse=True)
def clean(monkeypatch):
    monkeypatch.setattr(billing, "active", None)
    for k in (billing.KEY, billing.OUR_KEY, "THEON_BILLING", "THEON_BUDGET", *billing.OTHER_LOGINS):
        monkeypatch.delenv(k, raising=False)


def budget(tmp_path, spec, **kw):
    return Budget(tmp_path, parse_budget(spec), KEY, **kw)


def spend(b, usd, ago=0.0, pid=None, done=True):
    rid = f"r{ago}{usd}"
    b._write({"id": rid, "at": time.time() - ago, "session": b.session, "pid": pid or os.getpid(), "usd": usd})
    if done:
        b.finish(rid, usd)


def test_budget_specs():
    assert parse_budget("20/day, $300/month") == [(20.0, "day"), (300.0, "month")]
    assert parse_budget("50") == [(50.0, None)]
    for bad in ("", "0/day", "20/hour", "x"):
        with pytest.raises(ValueError):
            parse_budget(bad)


def test_the_plan_never_bills_a_key_that_happens_to_be_set(monkeypatch):
    monkeypatch.setenv(billing.KEY, KEY)
    monkeypatch.setenv(billing.OUR_KEY, KEY)
    assert KEY not in agent.clean_env().values()


def test_with_api_the_agent_gets_the_key_and_no_other_login(tmp_path, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_AUTH_TOKEN", "t")
    monkeypatch.setattr(billing, "active", budget(tmp_path, "5"))
    env = agent.clean_env()
    assert env[billing.KEY] == KEY and "ANTHROPIC_AUTH_TOKEN" not in env


def test_a_job_starts_only_with_room_for_its_kind(tmp_path):
    b = budget(tmp_path, "20/day")
    assert b.check(kind="entry").ok
    spend(b, 6.0, ago=3600)
    v = b.check(kind="entry")
    assert not v.ok and not v.final and abs(v.wait_s - 23 * 3600) < 10
    assert b.check(kind="scout").ok
    assert budget(tmp_path, "20/day", job_usd=10).check(kind="entry").ok


def test_the_oldest_runs_leave_the_window_first(tmp_path):
    b = budget(tmp_path, "20/day")
    spend(b, 4.0, ago=20 * 3600)
    spend(b, 4.0, ago=3600)
    assert abs(b.check(kind="entry").wait_s - 4 * 3600) < 10


def test_every_limit_holds(tmp_path):
    b = budget(tmp_path, "20/day,30/week")
    spend(b, 18.0, ago=2 * 86400)
    v = b.check(kind="entry")
    assert not v.ok and abs(v.wait_s - 5 * 86400) < 10


def test_a_total_is_for_this_run_and_ends_it(tmp_path):
    old = budget(tmp_path, "20")
    spend(old, 19.0)
    assert old.check(kind="entry").final
    assert budget(tmp_path, "20").check(kind="entry").ok


def test_a_run_that_never_said_its_cost_counts_in_full(tmp_path):
    b = budget(tmp_path, "20/day")
    rid, cap = b.start(8.0)
    assert cap == 8.0 and b.left() == 12.0            # held while it runs, for other workers too
    assert b.check(kind="entry").wait_s == 600
    b.finish(rid, None)
    assert b.left() == 12.0
    b.finish(rid, 1.5)
    assert b.left() == 18.5


def fake_claude(tmp_path, monkeypatch, body):
    path = tmp_path / "claude"
    path.write_text("#!/usr/bin/env python3\nimport json, os, signal, sys, time\n"
                    "say = lambda **e: print(json.dumps(e), flush=True)\n" + textwrap.dedent(body))
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("THEON_CLAUDE", str(path))


def run(tmp_path, **kw):
    return agent.run("x", tmp_path, tmp_path / "log.jsonl", readable=[], writable=[], commands=[], **kw)


def test_a_run_may_spend_what_is_left_and_is_written_down(tmp_path, monkeypatch):
    fake_claude(tmp_path, monkeypatch, """
        say(type="assistant", message={"model": "claude-opus-5-6"}, argv=sys.argv, leak=os.environ["ANTHROPIC_API_KEY"])
        say(type="result", is_error=False, result="done", total_cost_usd=1.25)
        """)
    b = budget(tmp_path, "3")
    monkeypatch.setattr(billing, "active", b)
    assert run(tmp_path).ok and b.left() == 1.75
    log = (tmp_path / "log.jsonl").read_text()
    argv = json.loads(log.splitlines()[0])["argv"]
    assert argv[argv.index("--max-budget-usd") + 1] == "3.0" and KEY not in log
    run(tmp_path, max_usd=0.5)
    argv = json.loads((tmp_path / "log.jsonl").read_text().splitlines()[0])["argv"]
    assert argv[argv.index("--max-budget-usd") + 1] == "0.5"
    run(tmp_path)
    with pytest.raises(billing.Stopped):
        run(tmp_path)


def test_a_run_cut_off_is_charged_and_one_that_never_began_is_not(tmp_path, monkeypatch):
    b = budget(tmp_path, "10")
    monkeypatch.setattr(billing, "active", b)
    fake_claude(tmp_path, monkeypatch, "sys.exit(1)")
    assert not run(tmp_path).ok and b.left() == 10
    fake_claude(tmp_path, monkeypatch, 'say(type="assistant", message={"model": "claude-opus-5-6"}); sys.exit(1)')
    assert not run(tmp_path, max_usd=4).ok and b.left() == 6


def test_a_stopped_run_still_says_what_it_cost(tmp_path, monkeypatch):
    fake_claude(tmp_path, monkeypatch, """
        def bye(*a):
            say(type="result", is_error=True, result="", total_cost_usd=0.4)
            sys.exit(0)
        signal.signal(signal.SIGINT, bye)
        say(type="assistant", message={"model": "claude-haiku-5-5"})
        time.sleep(30)
        """)
    b = budget(tmp_path, "10")
    monkeypatch.setattr(billing, "active", b)
    with pytest.raises(models.TooLight):
        run(tmp_path, floor=True)
    assert b.left() == 9.6


def test_a_refused_key_stops_the_loop(tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    fake_claude(tmp_path, monkeypatch, 'say(type="result", is_error=True, result="Credit balance is too low", total_cost_usd=0)')
    b = budget(tmp_path, "50")
    monkeypatch.setattr(billing, "active", b)
    job = catalog.Job("b/ch1", "entry", 1, "b", "t", "en", None, None)
    took = []
    monkeypatch.setattr(models, "running", lambda *a: None)
    monkeypatch.setattr(catalog, "list_jobs", lambda repo: [job])
    monkeypatch.setattr(loop, "UpdateCheck", lambda v: lambda now: None)
    monkeypatch.setattr(loop, "renew_held", lambda *a: None)
    monkeypatch.setattr(loop, "pick", lambda *a, **kw: job)
    monkeypatch.setattr(loop, "do_job", lambda *a, **kw: took.append(run(tmp_path)) or "error")
    assert loop.run_loop(Config(), pacer=b) == 1 and len(took) == 1


def test_a_spent_total_stops_the_loop(tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    b = budget(tmp_path, "20")
    spend(b, 10.0)
    job = catalog.Job("b/ch1", "entry", 1, "b", "t", "en", None, None)
    monkeypatch.setattr(models, "running", lambda *a: None)
    monkeypatch.setattr(catalog, "list_jobs", lambda repo: [job])
    monkeypatch.setattr(loop, "UpdateCheck", lambda v: lambda now: None)
    monkeypatch.setattr(loop, "renew_held", lambda *a: None)
    monkeypatch.setattr(loop, "pick", lambda *a, **kw: job)
    monkeypatch.setattr(loop, "do_job", lambda *a, **kw: pytest.fail("a job started"))
    assert loop.run_loop(Config(), pacer=b) == 0


def test_the_command_line(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    monkeypatch.setattr(cli, "choose_model", lambda cfg, args: None)

    def theon(*argv):
        with pytest.raises(SystemExit) as e:
            cli.main(list(argv))
        return e.value.code
    assert "needs a key" in theon("usage", "--api")
    monkeypatch.setenv(billing.OUR_KEY, KEY)
    assert "say how much" in theon("usage", "--api")
    assert "go with --api" in theon("usage", "--budget", "5")
    assert "Claude Code so far" in theon("usage", "--api", "--agent", "codex", "--budget", "5")
    assert theon("usage", "--api", "--budget", "8/day") == 0
    out = capsys.readouterr().out
    assert "may start: survey, review, fix, skill, scout" in out and "entry" not in out

    seen = {}
    monkeypatch.setattr(loop, "run_loop", lambda cfg, **kw: seen.update(kw) or 0)
    monkeypatch.setattr(Budget, "key_problem", lambda self: None)
    monkeypatch.setenv("THEON_BILLING", "api")
    monkeypatch.setenv("THEON_BUDGET", "8/day")
    assert theon("work", "--loop") == 0
    assert "entry" not in seen["kinds"] and "review" in seen["kinds"] and isinstance(seen["pacer"], Budget)
    monkeypatch.setattr(Budget, "key_problem", lambda self: "turned down")
    assert "turned down" in theon("work", "--loop")
