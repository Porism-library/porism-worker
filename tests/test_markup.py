import subprocess
from types import SimpleNamespace

from theon.jobs import entry
from theon.markup import tags_needing_math


def test_labels_with_symbols_outside_math_mode_are_found():
    text = "\n".join([r"<me>a \tag{\dagger}</me>", r"<!-- \tag{\dagger}", r"-->", r"<me>b \tag{7^*}</me>",
                      r"<me>c \tag*{(\ast)'}</me>", r"<me>d \tag{$a$ \text{oder} b_1}</me>"])
    assert tags_needing_math(text) == [(1, r"\dagger"), (4, "7^*"), (5, r"(\ast)'"), (6, r"$a$ \text{oder} b_1")]


def test_labels_that_typeset_are_left_alone():
    for label in ("15a", "10'", "*", "!19", r"$\dagger\dagger'$", "$7^*$", r"\(\ast\)", r"\textit{Volumsformel}",
                  r"\text{A $\alpha$}", r"\S 3"):
        assert tags_needing_math(rf"<me>a \tag{{{label}}}</me>") == [], label


def test_validation_fails_on_such_a_label_and_says_where(tmp_path, monkeypatch):
    monkeypatch.setattr(entry.subprocess, "run",
                        lambda *a, **k: subprocess.CompletedProcess(a, 0, "validation: clean", ""))
    source = tmp_path / "source" / "entries"
    source.mkdir(parents=True)
    page = source / "menger-1928.ptx"
    cfg = SimpleNamespace(skill=tmp_path)
    page.write_text("<article>\n<me>a \\tag{\\dagger}</me></article>")
    ok, out = entry.run_validation(cfg, tmp_path)
    assert not ok and "source/entries/menger-1928.ptx:2: \\tag{\\dagger}" in out
    page.write_text("<article>\n<me>a \\tag{$\\dagger$}</me></article>")
    assert entry.run_validation(cfg, tmp_path) == (True, "validation: clean")
