import pytest

from theon import catalog, gh


def issue(n, job_id, kind, priority=None, extra=""):
    body = f"<!-- porism-job: {job_id} -->\n" + (f"<!-- porism-priority: {priority} -->\n" if priority is not None else "") + extra
    return {"number": n, "title": job_id, "body": body, "labels": [{"name": "job"}, {"name": f"job:{kind}"}]}


@pytest.fixture(autouse=True)
def books_folder(monkeypatch):
    monkeypatch.setattr(catalog, "_records", {})
    monkeypatch.setattr(gh, "api", lambda path: [])


def test_jobs_come_highest_priority_first_across_kinds(monkeypatch):
    issues = [
        issue(1, "scout/a", "scout", -1, "<!-- porism-scout: a b -->"),
        issue(2, "scout/c", "scout", 1, "<!-- porism-scout: c -->"),
        issue(3, "old/survey", "survey"),               # written before priorities: counts as 0
        issue(4, "cited/survey", "survey", 500),
    ]
    record = {"title": "T", "language": "en", "rights": {"basis": "us-public-domain-by-age"},
              "scans": [{"provider": "internet-archive", "provider_id": "x"}]}
    monkeypatch.setattr(gh, "api_all", lambda path: issues)
    monkeypatch.setattr(catalog, "read_file", lambda repo, path, ref=None:
                        "internet-archive: {fetch: auto, item_url: 'https://archive.org/details/{id}'}" if path == "sources.yml" else "x: 1")
    monkeypatch.setattr(catalog, "load_yaml", lambda text: {"internet-archive": {"fetch": "auto", "item_url": "u/{id}"}}
                        if "item_url" in text else record)
    jobs = catalog.list_jobs("o/r", with_claims=False)
    assert [j.job_id for j in jobs] == ["cited/survey", "scout/c", "old/survey", "scout/a"]
    assert jobs[0].priority == 500 and jobs[2].priority == 0


def test_figures_jobs_carry_their_entry_and_reports(monkeypatch):
    issues = [issue(1, "b/figures", "figures", 0),
              issue(2, "b/ch2/figures-5", "figures", 2000, "<!-- porism-reports: 5 9 -->"),
              issue(3, "c/figures", "figures", 0, "<!-- porism-figures-limit: 20 -->")]
    record = {"title": "T", "language": "en", "rights": {"basis": "us-public-domain-by-age"},
              "scans": [{"provider": "internet-archive", "provider_id": "x"}]}
    monkeypatch.setattr(gh, "api_all", lambda path: issues)
    monkeypatch.setattr(catalog, "read_file", lambda repo, path, ref=None: "x: 1")
    monkeypatch.setattr(catalog, "load_yaml", lambda text: record)
    jobs = {j.job_id: j for j in catalog.list_jobs("o/r", with_claims=False)}
    assert jobs["b/figures"].entry_id is None and jobs["b/figures"].reports == []
    assert jobs["b/ch2/figures-5"].entry_id == "ch2" and jobs["b/ch2/figures-5"].reports == [5, 9]
    assert jobs["b/figures"].limit is None and jobs["c/figures"].limit == 20


def test_skill_jobs_need_no_book_and_carry_their_lesson(monkeypatch):
    issues = [issue(9, "skill/lesson-41", "skill", 3000, "<!-- porism-lesson-issue: 41 -->"),
              issue(3, "b/survey", "survey", 0)]
    record = {"title": "T", "language": "en", "rights": {"basis": "us-public-domain-by-age"},
              "scans": [{"provider": "internet-archive", "provider_id": "x"}]}
    read = []
    monkeypatch.setattr(gh, "api_all", lambda path: issues)
    monkeypatch.setattr(catalog, "read_file", lambda repo, path, ref=None: read.append(path) or "x: 1")
    monkeypatch.setattr(catalog, "load_yaml", lambda text: record)
    monkeypatch.setattr(catalog, "load_reviewers", lambda repo: ["znorwood2"])
    jobs = catalog.list_jobs("o/r", with_claims=False)
    assert [j.job_id for j in jobs] == ["skill/lesson-41", "b/survey"]
    skill = jobs[0]
    assert skill.kind == "skill" and skill.lesson == 41 and skill.book_id == ""
    assert skill.rule("stranger") is False and skill.rule("znorwood2") is True
    assert "books/skill.yml" not in read


def test_a_job_with_no_comments_costs_no_call(monkeypatch):
    issues = [{**issue(1, "b/ch1", "entry"), "comments": 0}, {**issue(2, "b/ch2", "entry"), "comments": 1}]
    asked = []
    monkeypatch.setattr(gh, "api_all", lambda path: issues)
    monkeypatch.setattr(catalog, "read_file", lambda repo, path, ref=None: "title: T")
    monkeypatch.setattr(gh, "issue_comments", lambda repo, n: asked.append(n) or [
        {"user": "me", "is_bot": False, "body": "/claim", "created_at": "2999-01-01T00:00:00Z"}])
    jobs = {j.issue: j for j in catalog.list_jobs("o/r")}
    assert asked == [2]
    assert jobs[1].claim.status == "open" and (jobs[2].claim.status, jobs[2].claim.by) == ("claimed", "me")


def test_a_record_is_read_again_only_when_it_changed(monkeypatch):
    sha, read = {"a": "1", "b": "1"}, []
    monkeypatch.setattr(gh, "api", lambda path: [{"path": f"books/{k}.yml", "sha": v} for k, v in sha.items()])
    monkeypatch.setattr(catalog, "read_file", lambda repo, path, ref=None: read.append(path) or f"title: {sha[path[6]]}")
    assert catalog.read_records("o/r", {"a", "b"})["a"]["title"] == 1
    sha["b"] = "2"
    got = catalog.read_records("o/r", {"a", "b"})
    assert read == ["books/a.yml", "books/b.yml", "books/b.yml"]
    assert (got["a"]["title"], got["b"]["title"]) == (1, 2)


def test_a_claim_over_the_catalogs_limit_is_told_apart_from_a_lost_one(monkeypatch):
    late = "2999-01-01T00:00:00Z"
    status = {"id": 8, "user": "bot", "is_bot": True, "created_at": late, "updated_at": late,
              "body": '<!-- porism-claim-status --><!-- porism-state {"status":"open","by":null} -->'}
    mine = {"id": 7, "user": "me", "is_bot": False, "created_at": late, "updated_at": late,
            "body": "> /claim\n\n<!-- porism-claim-limit -->\n**Not counted.** This account already holds 3 jobs"}
    seen = iter([[], [mine, status]])
    monkeypatch.setattr(gh, "login", lambda: "me")
    monkeypatch.setattr(gh, "issue_comments", lambda repo, n: next(seen))
    monkeypatch.setattr(gh, "comment", lambda repo, n, body: {"id": 7, "created_at": late})
    monkeypatch.setattr(gh, "mute", lambda repo, n: None)
    monkeypatch.setattr(catalog.time, "sleep", lambda s: None)
    job = catalog.Job("b/ch1", "entry", 1, "b", "T", "en", None, None)
    with pytest.raises(catalog.ClaimLimit, match="already holds 3 jobs"):
        catalog.claim("o/r", job)
