import stat
import textwrap

import pytest

from theon import agent, catalog, codex, loop, models
from theon.catalog import Job, Scan
from theon.config import Config


@pytest.mark.parametrize("name", [
    "claude-opus-5-5", "claude-opus-5-6", "claude-opus-6", "claude-opus-5-5[1m]", "claude-opus-5-5-20260922",
    "us.anthropic.claude-opus-5-5-v1:0", "claude-fable-5", "claude-fable-5-2", "gpt-6.1-sol", "gpt-6.3-astra", "gpt-6-astra"])
def test_strong_models_may_write(name):
    assert models.problem(name) is None


@pytest.mark.parametrize("name", [
    "claude-sonnet-5-6", "claude-haiku-5-5", "claude-opus-5", "claude-opus-4-8", "claude-opus-4-20250514",
    "claude-3-5-sonnet-20241022", "gpt-6-sol", "gpt-6.1-terra", "gpt-6-luna", "gpt-5.5", "codex-default", "", None])
def test_light_old_and_unknown_models_may_not(name):
    assert "look-alike" in models.problem(name)


def test_the_refusal_says_what_to_type():
    assert "--model opus" in models.problem("claude-sonnet-5-6")
    assert "--model gpt-6.1-sol" in models.problem("", "codex")


def fake_claude(tmp_path, monkeypatch, *said):
    """A stand-in `claude` that starts on the first model and answers from each in turn."""
    path = tmp_path / "claude"
    path.write_text("#!/usr/bin/env python3\n" + textwrap.dedent(f"""\
        import json, time
        said = {list(said)!r}
        print(json.dumps({{"type": "system", "subtype": "init", "model": said[0]}}), flush=True)
        for m in said:
            print(json.dumps({{"type": "assistant", "message": {{"model": m, "content": []}}}}), flush=True)
        print(json.dumps({{"type": "result", "is_error": False, "result": "done"}}), flush=True)
        """))
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("THEON_CLAUDE", str(path))


def run(tmp_path, floor):
    return agent.run("x", tmp_path, tmp_path / "log.jsonl", readable=[], writable=[], commands=[], floor=floor)


def test_running_reads_the_model_the_agent_starts_on(tmp_path, monkeypatch):
    fake_claude(tmp_path, monkeypatch, "claude-sonnet-5-6")
    assert models.running("claude", None, tmp_path) == "claude-sonnet-5-6"
    monkeypatch.setenv("THEON_CLAUDE", str(tmp_path / "none"))
    assert models.running("claude", None, tmp_path) is None
    monkeypatch.delenv("THEON_CODEX_MODEL", raising=False)
    assert models.running("codex", None, tmp_path) == ""


def test_a_run_stops_on_a_light_model_also_half_way(tmp_path, monkeypatch):
    fake_claude(tmp_path, monkeypatch, "claude-opus-5-6", "<synthetic>")
    assert run(tmp_path, True).ok
    fake_claude(tmp_path, monkeypatch, "claude-opus-5-6", "claude-sonnet-5-6")
    with pytest.raises(models.TooLight):
        run(tmp_path, True)
    assert run(tmp_path, False).ok          # a dry run, or a job any model may do


def test_codex_does_not_start_without_a_strong_model(tmp_path, monkeypatch):
    monkeypatch.delenv("THEON_CODEX_MODEL", raising=False)
    for m in (None, "gpt-6-luna"):
        with pytest.raises(models.TooLight):
            codex.run("x", tmp_path, tmp_path / "log.jsonl", readable=[], writable=[], commands=[], model=m,
                      codex="/nonexistent", floor=True)


def test_earlier_runs_and_the_name_on_the_pull_request():
    runs = [{"model": "claude-opus-5-5"}, {"model": "claude-opus-5-5"}, {"model": None}]
    assert models.used(runs) == "claude-opus-5-5" and models.too_light(runs) is None
    assert models.too_light(runs + [{"model": "claude-haiku-5-5"}]) == "claude-haiku-5-5"
    assert models.used([]) == "model not recorded"


def job(kind):
    return Job(job_id=f"b/{kind}", kind=kind, issue=1, book_id="b", title="B", language="en",
               rights_basis="us-public-domain-by-age",
               scan=Scan(provider="internet-archive", provider_id="x", fetch="auto", sha256=None))


def start(monkeypatch, tmp_path, model, jobs, **kw):
    done = []
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    monkeypatch.setattr(models, "running", lambda *a: model)
    monkeypatch.setattr(loop, "UpdateCheck", lambda v: lambda now: None)
    monkeypatch.setattr(loop, "renew_held", lambda *a, **k: None)
    monkeypatch.setattr(catalog, "list_jobs", lambda repo: jobs)
    monkeypatch.setattr(loop, "pick", lambda cfg, jobs, only, **k: next((j for j in jobs if j.kind in only), None))
    monkeypatch.setattr(loop, "do_job", lambda cfg, j, **k: done.append(j.kind) or "done")
    return loop.run_loop(Config(), pacer=None, once=True, **kw), done


def test_the_loop_claims_nothing_on_a_light_model(tmp_path, monkeypatch, capsys):
    jobs = [job("entry"), job("scout")]
    assert start(monkeypatch, tmp_path, "claude-sonnet-5-6", jobs) == (1, [])
    said = capsys.readouterr().out
    assert "--model opus" in said and "--kinds figures,scout" in said
    assert start(monkeypatch, tmp_path, "claude-sonnet-5-6", jobs, job_id="b/entry") == (1, [])
    # Jobs any model may do, a dry run to compare models, and a strong model go ahead.
    assert start(monkeypatch, tmp_path, "claude-sonnet-5-6", jobs, kinds=("scout",)) == (0, ["scout"])
    assert start(monkeypatch, tmp_path, "claude-sonnet-5-6", jobs, job_id="b/scout") == (0, ["scout"])
    assert start(monkeypatch, tmp_path, "claude-sonnet-5-6", jobs, dry_run=True) == (0, ["entry"])
    assert start(monkeypatch, tmp_path, "claude-opus-5-6", jobs) == (0, ["entry"])


def test_sonnet_may_transcribe_when_it_is_chosen_for_that(tmp_path, monkeypatch):
    for name in ("claude-sonnet-5-6", "claude-sonnet-6", "claude-opus-5-6"):
        assert models.problem(name, transcribing=True) is None
    for name in ("claude-sonnet-5-5", "claude-haiku-5-5", None):
        assert "--transcriber" in models.problem(name, transcribing=True)
    fake_claude(tmp_path, monkeypatch, "claude-sonnet-5-6")
    assert run(tmp_path, "transcribing").ok
    fake_claude(tmp_path, monkeypatch, "claude-sonnet-5-6", "claude-haiku-5-5")
    with pytest.raises(models.TooLight):
        run(tmp_path, "transcribing")
    runs = [{"model": "claude-sonnet-5-6"}]
    assert models.too_light(runs) and models.too_light(runs, transcribing=True) is None


def test_the_loop_checks_the_transcriber_beside_the_main_model(tmp_path, monkeypatch, capsys):
    def go(**answers):
        done = []
        start(monkeypatch, tmp_path, "", [])
        monkeypatch.setattr(models, "running", lambda agent, model, cwd: answers[model or "main"])
        monkeypatch.setattr(catalog, "list_jobs", lambda repo: [job("entry")])
        monkeypatch.setattr(loop, "do_job", lambda cfg, j, **k: done.append((k["model"], cfg.transcriber)) or "done")
        cfg = Config()
        cfg.transcriber = "sonnet"
        return loop.run_loop(cfg, pacer=None, once=True, model="opus"), done
    assert go(opus="claude-opus-5-6", sonnet="claude-sonnet-5-6") == (0, [("opus", "sonnet")])
    assert go(opus="claude-opus-5-6", sonnet="claude-sonnet-5-5") == (1, [])
    assert "claude-sonnet-5-5" in capsys.readouterr().out
    assert go(opus="claude-sonnet-5-6", sonnet="claude-sonnet-5-6") == (1, [])     # it may not review


def test_a_pull_request_says_when_a_lighter_model_transcribed():
    made = "Merging this replaces the placeholder. Made by porism-worker 1 with scan-to-pretext abc, Claude Code 2.1 ({}), 1 agent run(s), 5 min.\n"
    assert models.light_transcriber(made.format("claude-sonnet-5-6")) == "claude-sonnet-5-6"
    assert models.light_transcriber(made.format("claude-opus-5-6, claude-sonnet-5-6")) == "claude-sonnet-5-6"
    assert models.light_transcriber(made.format("claude-opus-5-6")) is None
    # A name in the agent's notes does not count; neither does an old pull request without one.
    assert models.light_transcriber("notes: claude-sonnet-5-6\n" + made.format("claude-opus-5-6")) is None
    assert models.light_transcriber(made.format("model not recorded")) is None
    assert models.light_transcriber(None) is None


def test_the_reviewer_of_a_lighter_model_is_told_to_look_more_closely():
    from theon.jobs import review
    usual, closer = review.prompt_text("ch5"), review.prompt_text("ch5", "claude-sonnet-5-6")
    assert "closer look" not in usual and "transcribed by claude-sonnet-5-6" in closer
    assert "MODEL" not in closer and "ENTRY" not in closer
    assert closer.index("## Method") < closer.index("closer look") < closer.index("## What to write")
