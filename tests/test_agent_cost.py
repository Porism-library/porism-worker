"""What every Claude Code run is told so that it costs no more than it must."""
import json
import stat
import textwrap

from theon import agent


def fake_claude(tmp_path, monkeypatch):
    """A claude that writes its arguments and its cache setting to seen.json."""
    path = tmp_path / "claude"
    path.write_text(textwrap.dedent(f"""\
        #!/usr/bin/env python3
        import json, os, sys
        with open({str(tmp_path / "seen.json")!r}, "w") as f:
            json.dump({{"argv": sys.argv[1:], "cache": os.environ.get("FORCE_PROMPT_CACHING_5M")}}, f)
        print(json.dumps({{"type": "result", "is_error": False, "result": "done"}}), flush=True)
        """))
    path.chmod(path.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("THEON_CLAUDE", str(path))


def seen(tmp_path):
    assert agent.run("x", tmp_path, tmp_path / "log.jsonl", readable=[], writable=[], commands=["./fig"]).ok
    return json.loads((tmp_path / "seen.json").read_text())


def test_a_run_offers_only_the_tools_the_agent_uses(tmp_path, monkeypatch):
    fake_claude(tmp_path, monkeypatch)
    argv = seen(tmp_path)["argv"]
    assert argv[argv.index("--tools") + 1] == "Read,Write,Edit,Bash"
    assert argv[argv.index("--tools") + 2].startswith("--")      # --tools takes every word up to the next option


def test_the_prompt_cache_is_kept_for_five_minutes_unless_the_volunteer_says_otherwise(tmp_path, monkeypatch):
    fake_claude(tmp_path, monkeypatch)
    monkeypatch.delenv("FORCE_PROMPT_CACHING_5M", raising=False)
    assert seen(tmp_path)["cache"] == "1"
    monkeypatch.setenv("FORCE_PROMPT_CACHING_5M", "0")
    assert seen(tmp_path)["cache"] == "0"


def test_a_run_with_no_commands_is_offered_no_shell(tmp_path, monkeypatch):
    fake_claude(tmp_path, monkeypatch)
    agent.run("x", tmp_path, tmp_path / "log.jsonl", readable=[], writable=[], commands=[])
    argv = json.loads((tmp_path / "seen.json").read_text())["argv"]
    assert argv[argv.index("--tools") + 1] == "Read,Write,Edit"
