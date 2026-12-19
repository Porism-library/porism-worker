import json
import os
import stat
import textwrap

from theon import agent, codex
from theon.pacer import Pacer, flat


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
