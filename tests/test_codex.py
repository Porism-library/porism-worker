import json
import os
import stat
import textwrap
import time

from theon import agent, codex
from theon.pacer import Pacer, Reading, flat


def test_outside_writes_allows_the_job_files_and_by_products():
    before = {"source/entries/ch2.ptx": (1, 1), "source/main.ptx": (5, 1), "README.md": (3, 1)}
    after = {"source/entries/ch2.ptx": (9, 2), "source/main.ptx": (5, 1), "README.md": (3, 1),
             "transcription/entries/ch2/zoom/a.png": (1, 2), "assets/ch2-figure-1.svg": (1, 2),
             "output/print/main.pdf": (1, 2), "scripts/__pycache__/x.pyc": (1, 2)}
    writable = ["source/entries/ch2.ptx", "source/main.ptx", "assets/ch2-*", "transcription/entries/ch2/**"]
    assert codex.outside_writes(before, after, writable) == []


def test_outside_writes_catches_other_files_and_deletions():
    before = {"source/entries/ch2.ptx": (1, 1), "source/entries/ch3.ptx": (1, 1), "survey.yml": (1, 1),
              ".scan.json": (1, 1)}
    after = {"source/entries/ch2.ptx": (2, 2), "survey.yml": (7, 2), ".scan.json": (1, 1),
             "assets/ch3-figure-1.pdf": (1, 2)}
    got = codex.outside_writes(before, after, ["source/entries/ch2.ptx", "assets/ch2-*"])
    assert got == ["assets/ch3-figure-1.pdf", "source/entries/ch3.ptx", "survey.yml"]


def test_windows_from_rate_limits_by_length_not_name():
    result = {"rateLimits": {"primary": {"usedPercent": 99, "windowDurationMins": 300, "resetsAt": 1}},
              "rateLimitsByLimitId": {"codex": {
                  "primary": {"usedPercent": 12, "windowDurationMins": 10080, "resetsAt": 1900000000},
                  "secondary": {"usedPercent": 40, "windowDurationMins": 300, "resetsAt": 1800000000}}}}
    got = {w: (u, r) for w, u, r in codex.windows_from_rate_limits(result)}
    assert got == {"seven_day": (12.0, 1900000000.0), "five_hour": (40.0, 1800000000.0)}
    assert codex.windows_from_rate_limits({}) == []


def fake_codex(tmp_path, body: str):
    """A stand-in `codex` that answers --version, exec and app-server from a script."""
    path = tmp_path / "codex"
    path.write_text("#!/usr/bin/env python3\n" + textwrap.dedent(body))
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    return str(path)


EXEC = '''
import json, sys, os
if sys.argv[1] == "--version":
    print("codex-cli 0.179.0"); sys.exit(0)
args = sys.argv[2:]
cd = args[args.index("--cd") + 1]
last = args[args.index("--output-last-message") + 1]
assert "GH_TOKEN" not in os.environ
assert 'web_search="disabled"' in args and "--ignore-user-config" in args
assert args[-1].startswith("You are running in Codex.")
def emit(e): print(json.dumps(e), flush=True)
emit({"type": "thread.started", "thread_id": "t-1"})
emit({"type": "turn.started"})
emit({"type": "item.completed", "item": {"id": "i0", "type": "command_execution", "command": "./scan zoom",
      "aggregated_output": "", "exit_code": 0, "status": "completed"}})
open(os.path.join(cd, "out.txt"), "w").write("done")
if os.environ.get("STRAY"):
    open(os.path.join(cd, "other.txt"), "w").write("oops")
emit({"type": "item.completed", "item": {"id": "i1", "type": "agent_message", "text": "All done."}})
emit({"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 40, "output_tokens": 7,
      "reasoning_output_tokens": 3}})
open(last, "w").write("All done.")
'''


def test_run_parses_the_event_stream(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("GH_TOKEN", "secret")
    res = agent.run("Transcribe.", work, tmp_path / "log.jsonl", backend="codex", readable=[],
                    writable=["out.txt"], commands=[], codex=fake_codex(tmp_path, EXEC))
    assert res.ok and res.text == "All done." and res.turns == 1 and res.session_id == "t-1"
    assert res.usage["input_tokens"] == 100 and res.cost_usd is None
    assert res.agent == "Codex 0.179.0"
    assert agent.label({"agent": res.agent}) == "Codex 0.179.0"
    assert agent.label({"claude_version": "2.1.332"}) == "Claude Code 2.1.332"


def test_run_fails_on_a_file_outside_the_job(tmp_path, monkeypatch):
    work = tmp_path / "work"
    work.mkdir()
    monkeypatch.setenv("STRAY", "1")
    res = agent.run("Transcribe.", work, tmp_path / "log.jsonl", backend="codex", readable=[],
                    writable=["out.txt"], commands=[], codex=fake_codex(tmp_path, EXEC))
    assert not res.ok and "other.txt" in res.text


APP_SERVER = '''
import json, sys
assert sys.argv[1] == "app-server"
for line in sys.stdin:
    msg = json.loads(line)
    if msg.get("id") == 1:
        print(json.dumps({"id": 1, "result": {"userAgent": "x"}}), flush=True)
    elif msg.get("id") == 2:
        print(json.dumps({"id": 2, "result": {"rateLimits": {
            "primary": {"usedPercent": 21, "windowDurationMins": 300, "resetsAt": 4102444800},
            "secondary": {"usedPercent": 9, "windowDurationMins": 10080, "resetsAt": 4102444800}}}}), flush=True)
'''


def test_pacer_reads_codex_usage(tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_CODEX", fake_codex(tmp_path, APP_SERVER))
    p = Pacer(tmp_path, flat(50), agent="codex")
    got = {r.window: r.used for r in p.probe()}
    assert got == {"five_hour": 21.0, "seven_day": 9.0}
    assert p.check().ok


def test_find_prefers_theon_codex(monkeypatch):
    monkeypatch.setenv("THEON_CODEX", "/opt/x/codex")
    assert codex.find() == "/opt/x/codex"


def test_preamble_lets_codex_read_files():
    assert "cat" in codex.PREAMBLE and "view_image" in codex.PREAMBLE
    assert "--no-subagents" in codex.command("p", __import__("pathlib").Path("/w"), __import__("pathlib").Path("/l"), None, "codex")


def test_scan_project_without_text_is_made_again(tmp_path, monkeypatch):
    from theon.jobs import survey
    made = []
    project = tmp_path / "scan"
    (project / "transcription").mkdir(parents=True)
    (project / "transcription" / "original.pdf").write_bytes(b"%PDF")      # interrupted: no original.txt
    monkeypatch.setattr(survey.skill, "new_transcription", lambda *a, **k: made.append(a))
    monkeypatch.setattr(survey.tesseract, "lang_for", lambda lang: "eng")

    class Job:
        language = "en"
        slug = "x"
    survey.prepare(None, Job(), tmp_path / "a.pdf", "m", project=project)
    assert made and not project.exists()        # removed, then made again (here by the stub)


def _german_scan(tmp_path, monkeypatch, conf):
    """prepare() for a German scan that Tesseract reads with the given confidence per language."""
    from theon.jobs import survey
    made = []

    def layout(cfg, pdf, project, model, lang):
        made.append(lang)
        t = project / "transcription"
        t.mkdir(parents=True)
        rows = ["page\tconf\ttext"] + [f"{p}\t{conf[lang]}\tWachſen" for p in range(1, 7) for _ in range(25)]
        (t / "original-ocr.tsv").write_text("\n".join(rows))
        (t / "original.txt").write_text(f"Wachſen {lang}")
    monkeypatch.setattr(survey.skill, "new_transcription", layout)
    monkeypatch.setattr(survey.tesseract, "has", lambda lang: True)

    class Job:
        language = "de"
        slug = "x"
    project = tmp_path / "scan"
    for _ in range(2):                          # the second time finds the layout made
        survey.prepare(None, Job(), tmp_path / "a.pdf", "m", project=project)
    assert not (tmp_path / "scan-as-german").exists()
    return made, (project / "transcription" / "original.txt").read_text()


def test_a_german_scan_that_reads_badly_is_read_as_fraktur(tmp_path, monkeypatch):
    made, text = _german_scan(tmp_path, monkeypatch, {"deu": 75, "frk": 90})
    assert made == ["deu", "frk"] and text == "Wachsen frk"


def test_a_scan_that_reads_no_better_as_fraktur_stays_german(tmp_path, monkeypatch):
    made, text = _german_scan(tmp_path, monkeypatch, {"deu": 75, "frk": 60})
    assert made == ["deu", "frk"] and text == "Wachſen deu"


def test_a_german_scan_that_reads_well_is_read_once(tmp_path, monkeypatch):
    made, _ = _german_scan(tmp_path, monkeypatch, {"deu": 93})
    assert made == ["deu"]


def test_link_scan_replaces_stale_links(tmp_path):
    from theon.jobs.entry import _link_scan
    scan = tmp_path / "scan" / "transcription"
    (scan / "pages").mkdir(parents=True)
    (scan / "original.txt").write_text("new")
    (scan / "pages" / "page-1.png").write_bytes(b"new")
    work = tmp_path / "work"
    (work / "transcription" / "pages").mkdir(parents=True)
    (work / "transcription" / "pages" / "page-1.png").write_bytes(b"")        # from an earlier, cut-short layout
    _link_scan(tmp_path / "scan", work)
    assert (work / "transcription" / "pages" / "page-1.png").read_bytes() == b"new"
    assert (work / "transcription" / "original.txt").read_text() == "new"


def _cmd(model=None):
    from pathlib import Path
    return codex.command("p", Path("/w"), Path("/l"), model, "codex")


def test_model_and_effort_hold_for_a_run_that_names_neither(monkeypatch):
    monkeypatch.setenv("THEON_CODEX_MODEL", "gpt-6.1-sol")
    monkeypatch.setenv("THEON_CODEX_EFFORT", "medium")
    cmd = _cmd()                  # as the Codex reviewer beside Claude Code is run
    assert cmd[cmd.index("-m") + 1] == "gpt-6.1-sol"
    assert 'model_reasoning_effort="medium"' in cmd and "features.fast_mode=false" in cmd


def test_without_a_choice_codex_defaults_stand(monkeypatch):
    monkeypatch.delenv("THEON_CODEX_MODEL", raising=False)
    monkeypatch.delenv("THEON_CODEX_EFFORT", raising=False)
    cmd = _cmd()
    assert "-m" not in cmd and not any("effort" in c or "fast_mode" in c for c in cmd[:-1])


REROUTED = '''
import json, sys, time
if sys.argv[1] == "--version":
    print("codex-cli 0.179.0"); sys.exit(0)
print(json.dumps({"type": "item.completed", "item": {"id": "item_0", "type": "error",
      "message": "model rerouted: gpt-6.1-sol -> gpt-6.3-astra (HighRiskCyberActivity)"}}), flush=True)
time.sleep(60)
'''


def test_run_stops_when_another_model_answers(tmp_path):
    import time

    import pytest
    start = time.monotonic()
    with pytest.raises(codex.Rerouted, match="gpt-6.3-astra"):
        codex.run("p", tmp_path, tmp_path / "log.jsonl", readable=[], writable=[], commands=[],
                  model="gpt-6.1-sol", codex=fake_codex(tmp_path, REROUTED))
    assert time.monotonic() - start < 30


MODELS = '''
import json, sys
assert sys.argv[1:] == ["debug", "models"]
print(json.dumps({"models": [{"slug": "gpt-6.1-sol", "supported_reasoning_levels": [
    {"effort": "low"}, {"effort": "medium"}]}]}))
'''


def _main(monkeypatch, tmp_path, argv, **env):
    """What the command would run with: (args.model, Codex's choice)."""
    import pytest
    from theon import cli
    monkeypatch.setenv("THEON_CODEX", fake_codex(tmp_path, MODELS))
    for k in ("THEON_AGENT", "THEON_CODEX_MODEL", "THEON_CODEX_EFFORT"):
        monkeypatch.setenv(k, env.get(k, ""))       # restored after the test, whatever main sets
    if not env.get("THEON_AGENT"):
        monkeypatch.setenv("THEON_AGENT", "claude")
    seen = []
    monkeypatch.setattr(cli, "work", lambda cfg, args: seen.append((args.model, codex.choice())) or 0)
    with pytest.raises(SystemExit) as e:
        cli.main(["work", "--once", *argv])
    return seen[0] if seen else e.value.code


def test_flags_and_variables_set_every_codex_run(tmp_path, monkeypatch):
    both = ("gpt-6.1-sol", "medium")
    assert _main(monkeypatch, tmp_path, ["--agent", "codex", "--model", both[0], "--effort", both[1]]) == (both[0], both)
    env = {"THEON_CODEX_MODEL": both[0], "THEON_CODEX_EFFORT": both[1]}
    assert _main(monkeypatch, tmp_path, ["--agent", "codex"], **env) == (both[0], both)
    # Claude Code's model stays its own; the Codex reviewer beside it keeps the choice.
    assert _main(monkeypatch, tmp_path, ["--model", "opus"], **env) == ("opus", both)


def test_unknown_model_or_effort_is_refused_before_a_job(tmp_path, monkeypatch):
    assert "no reasoning effort 'huge'" in _main(
        monkeypatch, tmp_path, ["--agent", "codex", "--model", "gpt-6.1-sol", "--effort", "huge"])
    assert "does not list" in _main(monkeypatch, tmp_path, ["--agent", "codex", "--model", "gpt-9"])
    assert "THEON_CODEX_EFFORT" in _main(monkeypatch, tmp_path, ["--effort", "medium"])


def test_weekly_window_alone_pauses_codex(tmp_path, monkeypatch):
    server = APP_SERVER.replace('"usedPercent": 21, "windowDurationMins": 300', '"usedPercent": 60, "windowDurationMins": 10080')
    server = server.replace('"secondary": {"usedPercent": 9, "windowDurationMins": 10080, "resetsAt": 4102444800}',
                            '"secondary": None')
    monkeypatch.setenv("THEON_CODEX", fake_codex(tmp_path, server))
    # Claude's readings of the same windows neither stop Codex nor let it through.
    now = time.time()
    Pacer(tmp_path, flat(50)).record([Reading("five_hour", 1, now + 3600, now), Reading("seven_day", 1, now + 3600, now)])
    v = Pacer(tmp_path, flat(50), agent="codex").check()
    assert not v.ok and "seven_day: 60% used" in v.reason and "five_hour" not in v.reason


def test_other_window_lengths_and_missing_resets_count():
    got = codex.windows_from_rate_limits({"rateLimits": {
        "primary": {"usedPercent": 70, "windowDurationMins": 43200, "resetsAt": 1900000000},
        "secondary": {"usedPercent": 0, "windowDurationMins": 10080, "resetsAt": None}}})
    assert [w for w, _, _ in got] == ["30_day", "seven_day"] and got[1][2] > time.time()


def test_old_codex_reading_counts_as_full_when_a_new_one_fails(tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_CODEX", "/nonexistent/codex")
    p = Pacer(tmp_path, flat(50), agent="codex")
    now = time.time()
    p.record([Reading("seven_day", 10, now + 86400, now - 3600)])
    assert not p.check().ok


def test_second_reviewer_is_held_to_the_limit(tmp_path):
    from theon.config import Config
    from theon.jobs.finish import no_room
    now = time.time()
    Pacer(tmp_path, flat(50), agent="codex").record([Reading("seven_day", 60, now + 86400, now)])
    cfg = Config(state=tmp_path, agent="claude", pace=(flat(50), 5.0))
    assert "60% used" in no_room(cfg, "codex")
    assert no_room(cfg, "claude") is None                 # the loop has checked it
    cfg.pace = (flat(80), 5.0)
    assert no_room(cfg, "codex") is None
    cfg.pace = None                                       # `theon finish` by hand
    assert no_room(cfg, "codex") is None
