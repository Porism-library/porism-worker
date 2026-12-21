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
