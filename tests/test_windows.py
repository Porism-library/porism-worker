import types

import pytest

from theon import cli


def test_work_refuses_native_windows(monkeypatch):
    monkeypatch.setattr(cli.platform, "system", lambda: "Windows")
    args = types.SimpleNamespace(once=True, loop=False)
    with pytest.raises(SystemExit) as e:
        cli.work(None, args)
    assert "WSL2" in str(e.value)


def test_native_windows_only_on_windows(monkeypatch):
    for name, want in (("Windows", True), ("Linux", False), ("Darwin", False)):
        monkeypatch.setattr(cli.platform, "system", lambda n=name: n)
        assert cli.native_windows() is want


def test_windows_copy_seen_from_wsl(monkeypatch):
    monkeypatch.setattr(cli.platform, "system", lambda: "Linux")
    assert cli.windows_copy("/mnt/c/npm/prefix/claude")
    assert not cli.windows_copy("/home/me/.local/bin/claude")
    assert not cli.windows_copy("/mnt/data/bin/claude")
    assert not cli.windows_copy(None)


def test_setup_fails_without_the_skills_python(monkeypatch, tmp_path, capsys):
    from theon import skill
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    monkeypatch.setattr(skill, "ensure", lambda cfg, update_pretext: None)
    monkeypatch.setattr(skill, "ensure_redraw", lambda cfg: None)
    for ready, status in ((False, 1), (True, 0)):
        monkeypatch.setattr(skill, "python_ready", lambda cfg: ready)
        assert cli.setup(cli.Config(), None) == status
    assert "setup FAILED" in capsys.readouterr().out
