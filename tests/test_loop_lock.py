from theon import loop
from theon.config import Config
from theon.catalog import Job


def test_one_worker_per_job_on_a_machine(tmp_path, monkeypatch):
    monkeypatch.setenv("THEON_STATE", str(tmp_path))
    cfg = Config()
    job = Job(job_id="b/ch1", kind="entry", issue=1, book_id="b", title="t", language="en", rights_basis="x", scan=None)
    a, b = loop.JobLock(cfg, job), loop.JobLock(cfg, job)
    assert a.acquire() and loop.locked_here(cfg, job)
    assert not b.acquire()
    a.release()
    assert not loop.locked_here(cfg, job) and b.acquire()
    b.release()
    (cfg.work / "b--ch1.lock").write_text("999999")   # a dead worker's lock
    assert loop.JobLock(cfg, job).acquire()
