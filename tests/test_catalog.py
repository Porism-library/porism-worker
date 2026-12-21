from theon import catalog, gh


def issue(n, job_id, kind, priority=None, extra=""):
    body = f"<!-- porism-job: {job_id} -->\n" + (f"<!-- porism-priority: {priority} -->\n" if priority is not None else "") + extra
    return {"number": n, "title": job_id, "body": body, "labels": [{"name": "job"}, {"name": f"job:{kind}"}]}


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
              issue(2, "b/ch2/figures-5", "figures", 2000, "<!-- porism-reports: 5 9 -->")]
    record = {"title": "T", "language": "en", "rights": {"basis": "us-public-domain-by-age"},
              "scans": [{"provider": "internet-archive", "provider_id": "x"}]}
    monkeypatch.setattr(gh, "api_all", lambda path: issues)
    monkeypatch.setattr(catalog, "read_file", lambda repo, path, ref=None: "x: 1")
    monkeypatch.setattr(catalog, "load_yaml", lambda text: record)
    jobs = {j.job_id: j for j in catalog.list_jobs("o/r", with_claims=False)}
    assert jobs["b/figures"].entry_id is None and jobs["b/figures"].reports == []
    assert jobs["b/ch2/figures-5"].entry_id == "ch2" and jobs["b/ch2/figures-5"].reports == [5, 9]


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
