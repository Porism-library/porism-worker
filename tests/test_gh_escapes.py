"""Newer versions of gh refuse to hand over text with control characters in it, such as the
garbled titles in backlog.csv, unless told to; older ones stop at the option that tells them."""
import json
import subprocess

import pytest

from theon import gh

OPTION = "--allow-escape-sequences"
GARBLED = "Vorlesungen u\u00cc\u0088ber geshichte der mathematik"


@pytest.fixture(autouse=True)
def ask_again():
    gh._allow_escapes.cache_clear()
    yield
    gh._allow_escapes.cache_clear()


def fake_gh(monkeypatch, knows_option, out):
    calls = []

    def run(cmd, **kw):
        if cmd[2] == "--help":
            return subprocess.CompletedProcess(cmd, 0, f"FLAGS\n  {OPTION}  Allow" if knows_option else "FLAGS", "")
        calls.append(cmd)
        if OPTION in cmd and not knows_option:
            return subprocess.CompletedProcess(cmd, 1, "", f"unknown flag: {OPTION}")
        if OPTION not in cmd and knows_option:
            return subprocess.CompletedProcess(cmd, 1, "", f"the response contains terminal escape sequences; pass {OPTION}")
        return subprocess.CompletedProcess(cmd, 0, out, "")
    monkeypatch.setattr(gh.subprocess, "run", run)
    return calls


@pytest.mark.parametrize("knows_option", [True, False])
def test_garbled_text_is_read_by_old_and_new_gh(monkeypatch, knows_option):
    fake_gh(monkeypatch, knows_option, GARBLED)
    assert gh.raw("repos/o/r/contents/backlog.csv") == GARBLED


@pytest.mark.parametrize("knows_option", [True, False])
def test_a_comment_is_posted_once(monkeypatch, knows_option):
    """The refusal comes after the comment is posted, so it must not be met and tried again."""
    calls = fake_gh(monkeypatch, knows_option, json.dumps({"body": GARBLED}, ensure_ascii=False))
    assert gh.comment("o/r", 1, GARBLED) == {"body": GARBLED}
    assert len(calls) == 1
