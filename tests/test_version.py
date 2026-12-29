import datetime as dt
import subprocess

import pytest

from theon import gh, version

OLD, NEW = "2026.12.22.2346+g05a162e", "2026.12.23.1608+g122daef"


def test_version_is_the_commits_time_in_utc_and_its_id():
    chicago = dt.timezone(dt.timedelta(hours=-6))
    assert version.format_version(dt.datetime(2026, 12, 23, 10, 8, tzinfo=chicago), "122daefabc") == NEW
    # just after midnight UTC sorts before the rest of that day and after the day before
    early = version.format_version(dt.datetime(2026, 12, 23, 0, 5, tzinfo=dt.timezone.utc), "a" * 40)
    assert early == "2026.12.23.5+gaaaaaaa"
    assert version.release(OLD) < version.release(early) < version.release(NEW)


def test_from_git(tmp_path):
    assert version.from_git(tmp_path) is None
    def git(*a):
        subprocess.run(["git", "-C", str(tmp_path), "-c", "user.name=t", "-c", "user.email=t@example.com",
                        "-c", "commit.gpgsign=false", *a], check=True, capture_output=True,
                       env={"PATH": __import__("os").environ["PATH"], "GIT_COMMITTER_DATE": "2026-12-23T10:08:23-06:00"})
    git("init")
    assert version.from_git(tmp_path) is None       # no commit yet
    (tmp_path / "a").write_text("1")
    git("add", "a")
    git("commit", "-m", "one")
    clean = version.from_git(tmp_path)
    assert clean.startswith("2026.12.23.1608+g") and not clean.endswith("dirty")
    (tmp_path / "a").write_text("2")
    assert version.from_git(tmp_path) == clean + ".dirty"


def test_note_only_for_a_newer_version():
    assert version.update_note(NEW, NEW) is None
    assert version.update_note(NEW, OLD) is None    # a branch ahead of main
    note = version.update_note(OLD, "2026.12.23.1608")
    assert "uv tool install git+https://github.com/porism-library/porism-worker@v2026.12.23.1608`" in note
    assert version.update_note(version.UNKNOWN, NEW)


def test_latest_is_the_newest_release_and_its_own_install_is_current(monkeypatch):
    monkeypatch.setattr(gh, "api", lambda path: {"tag_name": version.tag(NEW)} if path.endswith("/releases/latest") else None)
    assert version.latest() == "2026.12.23.1608"
    assert version.update_note(NEW, version.latest()) is None


def test_loop_check_is_hourly_and_says_a_version_once(monkeypatch):
    calls = []
    monkeypatch.setattr(version, "latest", lambda: calls.append(1) or NEW)
    check = version.UpdateCheck(OLD)
    assert NEW in check(100.0)
    assert check(200.0) is None and len(calls) == 1
    assert check(100.0 + version.CHECK_EVERY_S) is None and len(calls) == 2


def test_loop_check_survives_no_answer(monkeypatch):
    def fail():
        raise gh.GitHubError("offline")
    monkeypatch.setattr(version, "latest", fail)
    assert version.UpdateCheck(OLD)(100.0) is None


def test_when_a_version_was_made():
    from theon.version import made
    assert made("2026.12.23.5+g122daef").isoformat() == "2026-12-23T00:05:00+00:00"
    assert made("0+unknown") is None
