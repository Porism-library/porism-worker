"""`theon clean` deletes what is old and nothing else."""
import errno
import json
import os
import subprocess
import time

import pytest

from theon import cli, costs, disk
from theon.config import Config

OLD = time.time() - 30 * 86400


@pytest.fixture
def cfg(tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path / "state"))
    c = Config()
    c.ensure()
    return c


def age(path, when=OLD):
    for p in [*path.rglob("*"), path] if path.is_dir() else [path]:
        os.utime(p, (when, when))


def log(cfg, name, when=OLD):
    p = cfg.logs / name
    p.write_text(json.dumps({"type": "system", "subtype": "init", "model": "claude-opus-5-5"}) + "\n"
                 + json.dumps({"type": "result", "num_turns": 7, "total_cost_usd": 1.25,
                               "usage": {"output_tokens": 3000}}) + "\n")
    age(p, when)
    return p


def folder(cfg, rel, when=OLD):
    d = cfg.state / rel
    (d / "book").mkdir(parents=True)
    (d / "book" / "page.png").write_bytes(b"x" * 1000)
    age(d, when)
    return d


def scan(cfg, name, origin):
    d = cfg.scans / "internet-archive" / name
    d.mkdir(parents=True)
    (d / "scan.pdf").write_bytes(b"x")
    (d / "scan.json").write_text(json.dumps({"file": "scan.pdf", "origin": origin}))
    age(d)
    return d


def live(cfg, slug):
    """A lock held by another process that is running."""
    p = subprocess.Popen(["sleep", "60"])
    (cfg.work / f"{slug}.lock").write_text(str(p.pid))
    return p


def test_old_logs_and_folders_go_and_the_rest_stays(cfg):
    old, new = log(cfg, "a-entry.jsonl"), log(cfg, "b-entry.jsonl", time.time())
    trace, other = cfg.logs / "a-traceback.txt", cfg.logs / "my-notes.md"
    for p in (trace, other):
        p.write_text("x")
        age(p)
    gone, kept = folder(cfg, "work/book--ch1"), folder(cfg, "work/book--ch2", time.time())
    layout, repo = folder(cfg, "work/books/book"), folder(cfg, "repos/org--book")
    spend = cfg.state / "spend.jsonl"
    spend.write_text("{}\n")
    age(spend)
    downloaded = scan(cfg, "x", "downloaded")
    assert disk.clean(cfg, disk.plan(cfg)) == []
    assert not any(p.exists() for p in (old, trace, gone))
    assert all(p.exists() for p in (new, other, kept, layout, repo, spend, downloaded))
    assert not (cfg.state / "deleting").exists() and not list(cfg.work.glob("*.lock"))


def test_one_new_file_deep_inside_keeps_the_folder(cfg):
    d = folder(cfg, "work/book--ch1")
    os.utime(d / "book" / "page.png")
    assert disk.plan(cfg).jobs == []


def test_a_book_being_worked_on_is_kept(cfg):
    mine, other = folder(cfg, "work/finish--book--ch1--pr3"), folder(cfg, "work/other--ch1")
    layout, downloaded = folder(cfg, "work/books/book"), scan(cfg, "x", "downloaded")
    p = live(cfg, "book--ch2")
    try:
        disk.clean(cfg, disk.plan(cfg, scans=True))
        assert mine.exists() and layout.exists() and downloaded.exists() and not other.exists()
    finally:
        p.kill()
        p.wait()
    disk.clean(cfg, disk.plan(cfg, scans=True))         # the lock is a dead worker's now
    assert not (mine.exists() or layout.exists() or downloaded.exists())


def test_what_is_used_after_the_plan_was_shown_is_kept(cfg):
    a, d = log(cfg, "a.jsonl"), folder(cfg, "work/book--ch1")
    what = disk.plan(cfg)
    os.utime(a)
    os.utime(d)
    disk.clean(cfg, what)
    assert a.exists() and d.exists()


def test_scans_added_by_hand_are_kept(cfg):
    hand, downloaded = scan(cfg, "h", "added by hand"), scan(cfg, "d", "downloaded")
    what = disk.plan(cfg, scans=True)
    assert what.by_hand == 1
    disk.clean(cfg, what)
    assert hand.exists() and not downloaded.exists()


def test_a_scan_in_use_counts_as_new(cfg):
    layout = folder(cfg, "work/books/book")
    disk.used(layout / "book")
    assert disk.plan(cfg, scans=True).scans == []


def test_costs_outlive_the_logs(cfg, capsys, monkeypatch):
    before = costs.summarize(log(cfg, "a-entry.jsonl"))
    disk.clean(cfg, disk.plan(cfg))
    [row] = disk.kept_costs(cfg)
    assert {k: row[k] for k in before} == before and row["model"] == "claude-opus-5-5"
    log(cfg, "b-entry.jsonl", time.time())
    with pytest.raises(SystemExit):
        cli.main(["cost"])
    assert "2 run(s): $2.50, 14 turns" in capsys.readouterr().out


def test_a_full_disk_does_not_stop_it(cfg, monkeypatch):
    logs, real, full = [log(cfg, "a.jsonl"), log(cfg, "b.jsonl")], disk._write, [True]

    def write(c, rows):
        if full.pop() if full else False:
            raise OSError(errno.ENOSPC, "No space left on device")
        real(c, rows)
    monkeypatch.setattr(disk, "_write", write)
    assert disk.clean(cfg, disk.plan(cfg)) == []
    assert not any(p.exists() for p in logs) and [r["log"] for r in disk.kept_costs(cfg)] == ["a.jsonl", "b.jsonl"]


def test_linked_pages_count_once_and_only_when_the_last_goes(cfg):
    layout, job = folder(cfg, "work/books/book"), folder(cfg, "work/book--ch1")
    os.link(layout / "book" / "page.png", job / "book" / "linked.png")
    assert disk.freed([job]) == 1000
    assert disk.freed([job, layout]) == 2000


def test_the_command_asks_first(cfg, capsys, monkeypatch):
    p = log(cfg, "a.jsonl")
    for argv, stays in ((["clean", "--dry-run"], True), (["clean"], True), (["clean", "--days", "0", "--yes"], True),
                        (["clean", "--yes"], False)):
        with pytest.raises(SystemExit):
            cli.main(argv)
        assert p.exists() == stays, argv


def test_the_volunteer_is_told_once_a_day(cfg, monkeypatch):
    log(cfg, "a.jsonl")
    monkeypatch.setattr(disk, "free", lambda c: 500 * 10**9)
    assert disk.note(cfg) is None
    monkeypatch.setattr(disk, "LOGS_WARN", 10)
    check = disk.DiskCheck(cfg)
    assert "theon clean" in check(100.0) and check(200.0) is None and check(100.0 + disk.CHECK_EVERY_S)
    monkeypatch.setattr(disk, "LOGS_WARN", 10**12)
    monkeypatch.setattr(disk, "free", lambda c: 10**9)
    assert "only 1.0 GB free" in disk.note(cfg)
