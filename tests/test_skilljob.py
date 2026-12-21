import subprocess
from pathlib import Path

from theon import agent, catalog, gh, submit
from theon.agent import AgentResult
from theon.claims import claim_rule
from theon.config import Config
from theon.jobs import skilljob

LESSON = """<!-- porism-lesson: transcribe:glyph:\\delta>\\partial -->
<!-- porism-lesson-seen: aaaa bbbb -->
**Skill lesson.** The transcriber wrote `\\delta` where the page prints `\\partial`.

- [dickson ch1, PDF p. 12](https://github.com/porism-library/dickson-1901/blob/main/transcription/review/ch1.yml#L3): x
- [dickson ch2, PDF p. 30](https://github.com/porism-library/dickson-1901/blob/main/transcription/review/ch2.yml#L9): y
- [elsewhere](https://github.com/someone-else/book/blob/main/x.yml#L1): z
"""

JOB_BODY = """<!-- porism-job: skill/lesson-41 -->
<!-- porism-lesson-issue: 41 -->
<!-- porism-priority: 3000 -->
**skill job**: turn the skill lesson in #41 into a change to the skill.
"""


def git_repo(d: Path, files: dict[str, str], branch: str = "main") -> Path:
    d.mkdir(parents=True)
    for rel, text in files.items():
        (d / rel).parent.mkdir(parents=True, exist_ok=True)
        (d / rel).write_text(text)
    run = lambda *a: subprocess.run(["git", "-C", str(d), *a], check=True, capture_output=True)
    run("init", "-q", "-b", branch)
    run("add", ".")
    run("-c", "user.name=t", "-c", "user.email=t@t", "commit", "-q", "-m", "init")
    run("update-ref", f"refs/remotes/origin/{branch}", "HEAD")
    return d


def job(**kw):
    return catalog.Job(job_id="skill/lesson-41", kind="skill", issue=50, book_id="", title="[skill] x",
                       language="", rights_basis=None, scan=None, lesson=41, **kw)


def test_skill_jobs_are_for_reviewers_only():
    assert claim_rule("skill", ["znorwood2"])("stranger") is False
    assert claim_rule("skill", ["znorwood2"])("ZNORWOOD2") is True
    assert claim_rule("entry", ["znorwood2"]) is None
    assert job(reviewers=["znorwood2"]).rule("stranger") is False


def test_the_job_issue_names_its_lesson():
    assert catalog.LESSON_ISSUE_MARKER.search(JOB_BODY).group(1) == "41"


def test_examples_name_the_organization_books_only():
    assert skilljob.example_repos(LESSON, "porism-library") == ["porism-library/dickson-1901"]
    text = skilljob.lesson_text({"title": "[skill lesson] t", "body": LESSON})
    assert "porism-lesson" not in text and text.startswith("# [skill lesson] t")


def test_only_the_skills_text_may_change():
    worker, p2p = skilljob.skills("porism-library")[1], skilljob.skills("porism-library")[0]
    assert skilljob.editable(worker, "theon/prompts/entry.md")
    assert skilljob.editable(worker, "theon/skills/figure-redraw/SKILL.md")
    assert skilljob.editable(worker, "theon/freechecks.py")
    assert not skilljob.editable(worker, "theon/jobs/entry.py")
    assert not skilljob.editable(worker, "pyproject.toml")
    assert skilljob.editable(p2p, "skill/pdf-to-pretext/references/pitfalls.md")
    assert not skilljob.editable(p2p, "skill/pdf-to-pretext/scripts/build.sh")
    assert p2p.base == "ocr-for-scans"


def setup(tmp_path, monkeypatch, edit):
    monkeypatch.setenv("THEON_STATE", str(tmp_path / "state"))
    cfg = Config()
    repos = {
        "porism-library/dickson-1901": git_repo(tmp_path / "r" / "book", {
            "source/entries/ch1.ptx": "<chapter/>\n", "transcription/review/ch1.yml": "entry: ch1\n",
            "assets/big.pdf": "x"}),
        "porism-library/pdf-to-pretext": git_repo(tmp_path / "r" / "p2p", {
            "skill/pdf-to-pretext/references/pitfalls.md": "# Pitfalls\n",
            "skill/pdf-to-pretext/scripts/build.sh": "echo\n"}, branch="ocr-for-scans"),
        "porism-library/porism-worker": git_repo(tmp_path / "r" / "worker", {
            "theon/prompts/entry.md": "Transcribe.\n", "theon/jobs/entry.py": "x = 1\n"}),
    }

    def checkout(cfg, repo, base=None):
        if repo not in repos:
            raise gh.GitHubError("404")
        d = repos[repo]
        return d, base or subprocess.run(["git", "-C", str(d), "branch", "--show-current"],
                                         capture_output=True, text=True).stdout.strip()

    opened, comments, deleted = [], [], []
    monkeypatch.setattr(submit, "checkout", checkout)
    monkeypatch.setattr(submit, "open_pr", lambda cfg, repo, branch, files, title, body, message, base=None:
                        opened.append(dict(repo=repo, branch=branch, files=files, title=title, body=body, base=base))
                        or f"https://github.com/{repo}/pull/{len(opened)}")

    def api(path, method="GET", body=None):
        if path.endswith("/issues/41") and method == "GET":
            return {"title": "[skill lesson] t", "body": LESSON, "state": "open", "labels": [{"name": "accepted"}]}
        if method == "DELETE":
            deleted.append(path)
        return {}
    monkeypatch.setattr(gh, "api", api)
    monkeypatch.setattr(gh, "api_all", lambda path: [{"event": "labeled", "label": {"name": "accepted"},
                                                      "actor": {"login": "me"}}])
    monkeypatch.setattr(gh, "login", lambda: "me")
    monkeypatch.setattr(gh, "comment", lambda repo, n, body: comments.append((n, body)))
    seen = {}

    def fake_run(prompt, workdir, log, **kw):
        seen.update(kw, files=sorted(p.relative_to(workdir).as_posix() for p in workdir.rglob("*") if p.is_file()))
        edit(workdir)
        return AgentResult(ok=True, text="", cost_usd=1.25, usage={}, turns=3, seconds=1.0, log=log,
                           session_id=None, agent="Claude Code 2")
    monkeypatch.setattr(agent, "run", fake_run)
    return cfg, opened, comments, deleted, seen


def test_a_skill_job_opens_a_pull_request_per_changed_skill(tmp_path, monkeypatch):
    def edit(w):
        (w / "pdf-to-pretext/skill/pdf-to-pretext/references/pitfalls.md").write_text("# Pitfalls\n\n- ∂ is not δ.\n")
        (w / "porism-worker/theon/jobs/entry.py").write_text("x = 2\n")          # not allowed: ignored
        (w / "proposal.md").write_text("# Tell ∂ from δ\n\nThe pattern.\n")
    cfg, opened, comments, _, seen = setup(tmp_path, monkeypatch, edit)
    out = skilljob.run(cfg, job(), log=lambda *a: None)
    assert out.ok and out.pr == "https://github.com/porism-library/pdf-to-pretext/pull/1"
    assert len(opened) == 1
    pr = opened[0]
    assert pr["base"] == "ocr-for-scans" and pr["branch"] == "skill/lesson-41"
    assert pr["files"] == {"skill/pdf-to-pretext/references/pitfalls.md": "# Pitfalls\n\n- ∂ is not δ.\n"}
    assert pr["title"] == "Skill: Tell ∂ from δ"
    assert "Closes porism-library/porism-catalog#41" in pr["body"] and "SKILL_COMMIT" in pr["body"]
    assert "no bot merges" in pr["body"]
    # The agent saw the lesson, the example's book (no assets) and the skills; it may run nothing.
    assert "lesson.md" in seen["files"] and "books/dickson-1901/source/entries/ch1.ptx" in seen["files"]
    assert not any(f.startswith("books/dickson-1901/assets") for f in seen["files"])
    assert seen["commands"] == [] and "proposal.md" in seen["writable"]
    assert "porism-worker/theon/prompts/*.md" in seen["writable"]
    assert not comments


def test_no_change_is_said_on_the_lesson_and_the_job_leaves_the_queue(tmp_path, monkeypatch):
    def edit(w):
        (w / "proposal.md").write_text("# No change\n\nEach example is a one-off.\n")
    cfg, opened, comments, deleted, _ = setup(tmp_path, monkeypatch, edit)
    out = skilljob.run(cfg, job(), log=lambda *a: None)
    assert not out.ok and not opened
    assert comments and "one-off" in comments[0][1]
    assert deleted == ["repos/porism-library/porism-catalog/issues/41/labels/accepted"]
