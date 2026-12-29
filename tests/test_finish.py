from theon.jobs import finish
from theon.jobs.finish import comment_md, pilot_state, prompt_text
from theon.sources.links import ScanLinks


def pr(state, merged=None):
    return {"state": state, "merged_at": merged, "head": {"ref": "entry/x"}}


def test_pilot_state():
    assert pilot_state([]) == "pilot"
    assert pilot_state([pr("open")]) == "waiting"
    assert pilot_state([pr("closed")]) == "pilot"            # closed unmerged: try again
    assert pilot_state([pr("closed", "2026-12-20"), pr("open")]) == "open"


def test_prompt_pilot_rules():
    assert "conventions.md` as a short rule" in prompt_text("ch1", True)
    assert "is a question" in prompt_text("ch1", False)
    assert "ENTRY" not in prompt_text("ch1", False) and "PILOT_RULES" not in prompt_text("ch1", True)


def test_comment_lists_fixes_and_questions():
    links = ScanLinks("internet-archive", "x", 10)
    md = comment_md("ch1", [{"agent": "claude", "findings": 3}],
                    [{"verdict": "fixed", "pdf_page": 2, "where": "§1", "note": "< to ≺"},
                     {"verdict": "rejected", "pdf_page": 3},
                     {"verdict": "question", "pdf_page": 4, "where": "(2)", "note": "faded slash"}],
                    True, links, "Good.")
    assert "1 fixed, 1 rejected" in md and "faded slash" in md and "validates" in md


def test_merge_main_resolves_macro_conflict(tmp_path, monkeypatch):
    import subprocess
    from theon import gh
    from theon.jobs.finish import merge_main
    monkeypatch.setattr(gh, "git_credential_args", lambda: [])
    d = tmp_path / "r"
    def git(*a):
        return subprocess.run(["git", "-C", str(d), "-c", "user.name=t", "-c", "user.email=t@t", *a],
                              capture_output=True, text=True, check=True).stdout
    d.mkdir(); git("init", "-q", "-b", "main")
    (d / "source").mkdir()
    main = '<pretext>\\n  <docinfo>\\n    <macros>\\n      \\\\newcommand{\\\\A}{a}\\n    </macros>\\n  </docinfo>\\n</pretext>\\n'
    (d / "source" / "main.ptx").write_text(main.encode().decode("unicode_escape"))
    git("add", "."); git("commit", "-qm", "base")
    git("checkout", "-qb", "entry/x")
    txt = (d / "source" / "main.ptx").read_text().replace("{a}\n", "{a}\n      \\newcommand{\\X}{x}\n")
    (d / "source" / "main.ptx").write_text(txt); git("commit", "-qam", "x")
    git("checkout", "-q", "main")
    txt = (d / "source" / "main.ptx").read_text().replace("{a}\n", "{a}\n      \\newcommand{\\Y}{y}\n")
    (d / "source" / "main.ptx").write_text(txt); git("commit", "-qam", "y")
    git("update-ref", "refs/remotes/origin/main", "main")
    git("checkout", "-q", "entry/x")
    monkeypatch.setattr("theon.submit._identity", lambda d: ["-c", "user.name=t", "-c", "user.email=t@t"])
    assert merge_main(d, "main")
    out = (d / "source" / "main.ptx").read_text()
    assert "\\X" in out and "\\Y" in out and "<<<<" not in out


def test_clone_lock_is_exclusive(tmp_path):
    import threading, time
    from theon.submit import clone_lock
    d = tmp_path / "repo"
    order = []
    def hold(tag):
        with clone_lock(d):
            order.append(tag + "-in"); time.sleep(0.2); order.append(tag + "-out")
    t = threading.Thread(target=hold, args=("a",)); t.start(); time.sleep(0.05)
    hold("b"); t.join()
    assert order == ["a-in", "a-out", "b-in", "b-out"]


def test_missing_steps_for_old_surveys():
    from theon.jobs.finish import missing_steps
    t = missing_steps(["conventions", "html_chunking"])
    assert "Glyph census" in t and "Web pages" in t and "html_chunking: {level" in t and "{glyphs:" in t
    assert "Glyph census" not in missing_steps(["html_chunking"])


def test_pilot_is_a_chapter():
    from theon.jobs.finish import pilot_entries, pilot_state
    rec = {"contents": [{"id": "preface", "kind": "front-matter"}, {"id": "ch1", "kind": "chapter"},
                        {"id": "appendix", "kind": "appendix"}]}
    assert pilot_entries(rec) == ["ch1"]
    appendix_merged = [{"state": "closed", "merged_at": "x", "head": {"ref": "entry/appendix"}}]
    assert pilot_state(appendix_merged, ["ch1"]) == "pilot"
    assert pilot_state(appendix_merged) == "open"
    assert pilot_entries({"contents": [{"id": "a", "kind": "appendix"}]}) == ["a"]


def test_bad_yaml_survey_is_a_failed_check(tmp_path):
    from theon.jobs.survey import load_survey
    f = tmp_path / "survey.yml"
    f.write_text('notation:\n  - "write \\omega, never varpi"\n')
    data, bad = load_survey(f)      # repaired in place: LaTeX in double quotes
    assert bad is None and data["notation"] == ["write \\omega, never varpi"]
    assert "'" not in f.read_text() and "\\\\omega" in f.read_text()
    f.write_text('notation: [\n  "a\n')
    data, bad = load_survey(f)
    assert data is None and "not valid YAML" in bad.errors[0]
    f.write_text("notation:\n  - 'write \\omega'\n")
    data, bad = load_survey(f)
    assert bad is None and data["notation"] == ["write \\omega"]


def test_quote_latex():
    from theon.jobs.survey import quote_latex
    from theon.record import yaml
    src = ('a: "\\theta and \\leqq, \\, \\{x\\} \\\\ \\" \\n \\u00e9 \\xi"  # "\\alpha"\n'
           "b: 'keep \\alpha'\n"
           'c: plain \\beta\n')
    out, n = quote_latex(src)
    assert n == 6
    d = yaml().load(out)
    assert d["a"] == '\\theta and \\leqq, \\, \\{x\\} \\ " \n \u00e9 \\xi'
    assert d["b"] == "keep \\alpha" and d["c"] == "plain \\beta"
    assert quote_latex("x: 'it''s \\a'\n") == ("x: 'it''s \\a'\n", 0)


def test_survey_waits_for_the_catalogs_checks(monkeypatch):
    from theon.jobs import finish
    monkeypatch.setattr(finish.time, "sleep", lambda s: None)
    def run(name, conclusion):
        return {"name": name, "status": "completed" if conclusion else "in_progress", "conclusion": conclusion}
    def answers(*batches):
        it = iter(batches)
        monkeypatch.setattr(finish.gh, "api", lambda path, *a: {"check_runs": next(it)})
    answers([], [run("validate", None)], [run("validate", "success")])
    assert finish.failing_checks("o/r", "abc") is None
    answers([run("validate", "success"), run("validate", "failure")])
    assert "failed: validate" in finish.failing_checks("o/r", "abc")
    answers([])
    assert "not finished" in finish.failing_checks("o/r", "abc", wait=0)


def test_survey_merge_is_tried_again(monkeypatch):
    from theon.jobs import finish
    monkeypatch.setattr(finish.time, "sleep", lambda s: None)
    monkeypatch.setattr(finish, "failing_checks", lambda repo, sha: None)
    heads, tried = iter(["old", "new"]), []

    def api(path, method="GET", body=None):
        if method == "GET":
            return {"state": "open", "merged": False, "head": {"sha": next(heads)}}
        tried.append(body["sha"])
        if body["sha"] == "old":
            raise finish.gh.GitHubError("Head branch was modified")
    monkeypatch.setattr(finish.gh, "api", api)
    assert finish.merge_when_green("o/r", 1) is None
    assert tried == ["old", "new"]          # each try merges the head it just read

    def refuses(path, method="GET", body=None):
        if method == "GET":
            return {"state": "open", "merged": False, "head": {"sha": "x"}}
        raise finish.gh.GitHubError("not mergeable")
    monkeypatch.setattr(finish.gh, "api", refuses)
    assert finish.merge_when_green("o/r", 1) == "not mergeable"
    monkeypatch.setattr(finish, "failing_checks", lambda repo, sha: "its checks failed: validate")
    assert finish.merge_when_green("o/r", 1) == "its checks failed: validate"


def test_entry_merge_is_tried_again(monkeypatch):
    from theon.jobs import finish
    monkeypatch.setattr(finish.time, "sleep", lambda s: None)
    puts, state = [], {"state": "open", "merged": False}

    def github(*refusals):
        left = list(refusals)
        puts.clear()

        def api(path, method="GET", body=None):
            if method == "GET":
                return state
            puts.append(body["sha"])
            if left:
                raise finish.gh.GitHubError(left.pop(0))
            return {"merged": True}
        monkeypatch.setattr(finish.gh, "api", api)

    github("Base branch was modified", "Pull Request is not mergeable")
    assert finish.merge_commit("o/r", 1, "abc") is None
    assert puts == ["abc"] * 3              # always the commit that was validated
    github(*["not mergeable"] * 9)
    assert finish.merge_commit("o/r", 1, "abc") == "not mergeable"
    assert len(puts) == 5
    github("timeout")
    state["state"], state["merged"] = "closed", True
    assert finish.merge_commit("o/r", 1, "abc") is None
    github("not mergeable")
    state["merged"] = False
    assert finish.merge_commit("o/r", 1, "abc") == "it was closed"
    assert len(puts) == 1


def test_fix_prompt_allows_one_reviewer():
    text = prompt_text("ch2", False)
    assert "One\nor two independent reviewers" in text
    assert "findings_files" in text and "decisions: []" in text


def test_entry_merge_waits_for_the_books_checks(monkeypatch):
    from theon.jobs import finish
    merged = []
    monkeypatch.setattr(finish, "merge_commit", lambda repo, pr, sha: merged.append(sha))
    monkeypatch.setattr(finish, "failing_checks", lambda repo, sha, wait: "its checks failed: check")
    assert finish.checks_then_merge("o/r", 1, "abc") == "its checks failed: check"

    def unreadable(repo, sha, wait):
        raise finish.gh.GitHubError("502")
    monkeypatch.setattr(finish, "failing_checks", unreadable)
    assert "could not be read" in finish.checks_then_merge("o/r", 1, "abc")
    assert merged == []
    monkeypatch.setattr(finish, "failing_checks", lambda repo, sha, wait: None)
    assert finish.checks_then_merge("o/r", 1, "abc") is None
    assert merged == ["abc"]


def test_a_pilots_proposed_rules_reach_the_fixing_agent_and_are_not_lost():
    notes = "# Notes\n\n## Conventions to add\n\n- Articles: `section`, id\n  `chN-art-K`.\n- Epigraphs: `blockquote`.\n\n## More\n\nx\n"
    rules = finish.proposed_rules(notes)
    assert rules.startswith("- Articles") and rules.endswith("`blockquote`.")
    assert finish.proposed_rules("## Conventions to add\n\n- None.\n") == "" == finish.proposed_rules("# Notes")
    assert rules in finish.prompt_text("ch1", True, rules)
    assert rules not in finish.prompt_text("ch2", False, rules)
    md = comment_md("ch1", [], [], True, ScanLinks("internet-archive", "x", 10), "", not_added=rules)
    assert "not added" in md and rules in md
