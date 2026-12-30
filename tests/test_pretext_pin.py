"""The worker checks with the PreTeXt the books build with (the catalog's pretext-version.json)."""
import json
import os

import pytest

from theon import catalog, gh, skill
from theon.config import PRETEXT_REPO, Config

PIN = {"pretext": "2.59.0", "core": "a" * 40, "prefig": "0.8.0"}


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setattr(skill, "_asked", {})
    monkeypatch.setenv("PRETEXT_HOME", "/somewhere/else")      # put back after the test
    monkeypatch.delenv("THEON_PRETEXT", raising=False)
    got = []

    def check_out(repo, commit, dest):
        got.append((repo, commit))
        (dest / "pretext").mkdir(parents=True)
        (dest / "pretext" / "pretext").write_text("")
    monkeypatch.setattr(skill, "_check_out", check_out)
    c = Config(state=tmp_path)
    c.got = got
    return c


def says(monkeypatch, pin):
    def read(repo, path, ref=None):
        assert path == "pretext-version.json"
        if isinstance(pin, Exception):
            raise pin
        return pin if isinstance(pin, str) else json.dumps(pin)
    monkeypatch.setattr(catalog, "read_file", read)


def settle(cfg):
    (cfg.state / "pretext" / "settled").write_text(skill._versions(skill.books_pretext(cfg)))


def test_the_books_version_is_fetched_once_and_used(cfg, monkeypatch):
    says(monkeypatch, PIN)
    assert skill.ensure_pretext(cfg)                 # its Python packages are still to come
    assert cfg.got == [(PRETEXT_REPO, "a" * 40)]
    assert os.environ["PRETEXT_HOME"] == str(cfg.state / "pretext" / ("a" * 12))
    settle(cfg)
    assert not skill.ensure_pretext(cfg)
    assert len(cfg.got) == 1


def test_an_upgrade_in_the_catalog_reaches_the_next_job(cfg, monkeypatch):
    says(monkeypatch, PIN)
    skill.ensure_pretext(cfg)
    settle(cfg)
    says(monkeypatch, {**PIN, "pretext": "2.60.0", "core": "b" * 40})
    assert not skill.ensure_pretext(cfg)             # within the same job it does not ask again
    skill._asked.clear()
    assert skill.ensure_pretext(cfg)
    assert os.environ["PRETEXT_HOME"].endswith("b" * 12)


def test_when_github_does_not_answer_the_last_version_stands(cfg, monkeypatch):
    says(monkeypatch, PIN)
    skill.ensure_pretext(cfg)
    skill._asked.clear()
    says(monkeypatch, gh.GitHubError("no"))
    assert skill.books_pretext(cfg) == PIN


@pytest.mark.parametrize("said", [gh.GitHubError("404"), "not json", "[]", {**PIN, "core": "main; rm -rf ~"}])
def test_without_a_usable_version_the_skill_keeps_its_own(cfg, monkeypatch, said):
    says(monkeypatch, said)
    assert not skill.ensure_pretext(cfg)
    assert cfg.got == [] and os.environ["PRETEXT_HOME"] == "/somewhere/else"


def test_a_checkout_of_your_own_wins(cfg, monkeypatch, tmp_path):
    says(monkeypatch, AssertionError("not asked"))
    cfg.pretext_override = str(tmp_path)
    assert not skill.ensure_pretext(cfg)
    assert os.environ["PRETEXT_HOME"] == str(tmp_path.resolve())


def test_a_machine_just_started_asks_too(cfg, monkeypatch):
    """The clock counts from the start of the machine, so it can be near zero."""
    monkeypatch.setattr(skill.time, "monotonic", lambda: 5.0)
    says(monkeypatch, PIN)
    skill.books_pretext(cfg)
    skill._asked.clear()
    says(monkeypatch, {**PIN, "pretext": "2.60.0"})
    assert skill.books_pretext(cfg)["pretext"] == "2.60.0"
