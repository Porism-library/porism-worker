"""Finishing an entry's pull request without a person: review, fix, merge.

Two fresh reviewers (Claude and, where it is installed, Codex) check the entry against the
scan; a third agent settles each finding on the page image, fixes the real ones and lists
what it could not settle as questions; the worker validates the book, pushes the fixes to the
pull request, posts what was decided, opens an issue for the questions, and merges.

The first entry of a book is its pilot: the book's other entries wait until it is merged
(see `pilot_state`), and its finishing agent may add book-wide rules to conventions.md, so
that the entries transcribed after it in parallel all follow the same rules.
"""
from __future__ import annotations

import dataclasses
import datetime as dt
import json
import re
import shutil
import time
import subprocess
from importlib import resources
from pathlib import Path

from theon import agent, corrections, gh, models, readings, skill, tools
from theon.catalog import Job, load_yaml
from theon.config import Config
from theon.record import dumps

PILOT_RULES = ("This is the book's first entry (its pilot): the entries after it are transcribed "
               "in parallel and follow conventions.md alone. Where a finding shows a book-wide "
               "choice the conventions do not yet make (how to write a recurring sign, how to mark "
               "up printed unnumbered blocks), decide it from the scan and the standing rules, "
               "apply it here, and add it to `transcription/conventions.md` as a short rule with "
               "a reference page; mark that decision `new rule` in its note.")
NOT_PILOT_RULES = ("Do not change `transcription/conventions.md`: a finding that needs a new "
                   "book-wide rule is a question.")


VALIDATE_AGAIN = """The book no longer validates after your corrections to `source/entries/ENTRY.ptx`.
The validator says:

```
ERRORS
```

Correct the markup in `source/entries/ENTRY.ptx` so that it validates, keeping every
decision you made and the text as the scan has it. The usual cause is an element where
PreTeXt's schema does not allow it: `paragraphs` cannot stand inside an `introduction`
(make a run-in head the opening words of a `p` instead), and `sc` is not allowed in a
footnote (write the word plainly, with a comment). Change nothing else, and do not change
`resolution.yml` except to correct a note."""


PROPOSED = """

## Rules the transcriber proposes for the whole book

From the entry's notes. Settle each one, whether or not a finding touches it: add it to
`transcription/conventions.md` as a short rule with a reference page if it is sound and the
conventions do not say it yet, corrected where the entry or the scan shows it should be;
otherwise say in your `summary` why not. They need no entry in `decisions`.

"""


def proposed_rules(notes: str) -> str:
    """The "Conventions to add" section of an entry's notes, or ""."""
    m = re.search(r"^#+ *conventions to add\b[^\n]*\n(.*?)(?=^#+ |\Z)", notes, re.I | re.S | re.M)
    text = m.group(1).strip() if m else ""
    return "" if re.fullmatch(r"[-*\s]*(none|nothing|no new)\b[^\n]*", text, re.I) else text


def prompt_text(entry_id: str, pilot: bool, proposed: str = "") -> str:
    text = resources.files("theon").joinpath("prompts/fix.md").read_text()
    text = text.replace("PILOT_RULES", PILOT_RULES if pilot else NOT_PILOT_RULES).replace("ENTRY", entry_id)
    return text + (PROPOSED + proposed + "\n" if pilot and proposed else "")


def entry_prs(repo: str) -> list[dict]:
    """The repository's entry pull requests (branch entry/<id>), open and closed."""
    return [p for p in gh.api_all(f"repos/{repo}/pulls?state=all")
            if str((p.get("head") or {}).get("ref", "")).startswith("entry/")]


def pilot_entries(record: dict) -> list[str]:
    """The entries that can be a book's pilot, in book order: its chapters or articles, which
    have the prose, statements and formulas whose review settles the conventions (never a
    preface, an index or a table appendix).  A book of no chapters: every entry."""
    contents = [e for e in record.get("contents") or [] if isinstance(e, dict) and e.get("id")]
    main = [str(e["id"]) for e in contents if e.get("kind") in ("chapter", "article")]
    return main or [str(e["id"]) for e in contents]


def pilot_state(prs: list[dict], eligible: list[str] | None = None) -> str:
    """'open' once a pilot-worthy entry has been merged (the conventions are settled), 'pilot'
    while none has been merged and none is in review (the next one is the pilot), 'waiting'
    while the pilot is in review.  `eligible`: the entries that count (pilot_entries)."""
    if eligible is not None:
        prs = [p for p in prs if str(p["head"]["ref"]).removeprefix("entry/") in eligible]
    if any(p.get("merged_at") for p in prs):
        return "open"
    if any(p.get("state") == "open" for p in prs):
        return "waiting"
    return "pilot"


def merge_main(clone: Path, base: str) -> bool:
    """Merge main into the checked-out entry branch.  Entries merged meanwhile have added
    their own macros to source/main.ptx, so that file conflicts whenever two entries both
    added macros: take main's main.ptx and add this branch's macros to it again."""
    from theon import submit
    from theon.jobs.entry import add_macros, macro_lines
    ours = submit._git(clone, "show", "HEAD:source/main.ptx", check=False).stdout
    if submit._git(clone, *submit._identity(clone), "merge", "-q", "--no-edit", f"origin/{base}",
                   check=False).returncode == 0:
        return True
    conflicted = submit._git(clone, "diff", "--name-only", "--diff-filter=U", check=False).stdout.split()
    if conflicted != ["source/main.ptx"] or not ours:
        submit._git(clone, "merge", "--abort", check=False)
        return False
    theirs = submit._git(clone, "show", f"origin/{base}:source/main.ptx").stdout
    (clone / "source" / "main.ptx").write_text(add_macros(theirs, macro_lines(ours)))
    submit._git(clone, "add", "source/main.ptx")
    submit._git(clone, *submit._identity(clone), "commit", "-q", "--no-edit")
    return True


MEANING = "**Could change the meaning.**"


def questions_md(decisions: list[dict], links) -> str:
    rows = []
    for d in decisions:
        page = d.get("pdf_page")
        where = links.md(page, f"PDF {page}") if isinstance(page, int) else "?"
        # The catalog's sync counts these in its list of open questions (scripts/questions.mjs).
        doubt = f"{MEANING} " if d.get("verdict") == "question" and d.get("severity") == "meaning" else ""
        rows.append(f"- {where}, {d.get('where', '')}: {doubt}{' '.join(str(d.get('note', '')).split())}")
    return "\n".join(rows)


def comment_md(eid: str, reviews: list[dict], decisions: list[dict], valid: bool, links, summary: str,
               edits: str = "", settled_by: str = "", not_added: str = "") -> str:
    count = {v: sum(1 for d in decisions if d.get("verdict") == v) for v in ("fixed", "rejected", "question")}
    by = ", ".join(f"{r['agent']} ({r['model'] + ', ' if r.get('model') else ''}{r.get('findings')} findings)"
                   for r in reviews)
    lines = [f"**AI review of `{eid}`.** Reviewers: {by}. Each finding was then checked on the page image"
             f"{f' by {settled_by}' if settled_by else ''}:",
             f"{count['fixed']} fixed, {count['rejected']} rejected as false alarms, "
             f"{count['question']} left as questions.", ""]
    slips = corrections.misprints(decisions)
    if summary:
        lines += [summary.strip(), ""]
    fixed = [d for d in decisions if d.get("verdict") == "fixed"]
    if fixed:
        lines += ["Fixed:", questions_md(fixed, links), ""]
    if slips:
        lines += ["Slips of the original, corrected with a note that gives what was printed (a corrected formula or "
                  "number only where a second reviewer arrived at it independently or the author's errata ask for it):",
                  *(f"{row} Corrected from {d['prints']} to {d['means']}."
                    for row, d in zip(questions_md(slips, links).split("\n"), slips)), ""]
    qs = [d for d in decisions if d.get("verdict") == "question"]
    if qs:
        lines += ["**Questions for a person** (the transcription keeps the most likely reading):",
                  questions_md(qs, links), ""]
    if not_added:
        lines += ["**Rules the transcriber proposed for the whole book, not added to `conventions.md`:**", not_added, ""]
    if edits:
        lines += [edits.rstrip(), "", "**Not merged: left for a person to look at.**", ""]
    lines.append("The book validates." if valid else "**The book does not validate after the fixes: not merged.**")
    lines += ["", "---", "_Generated by porism-worker_"]
    return "\n".join(lines)


def ask(repo: str, title: str, about: str, questions: list[dict], links) -> str | None:
    """Open the issue that holds a review's questions, and return its address.  A review run
    again after it was cut short finds the issue it opened before, and writes it anew."""
    body = (f"From the AI review of {about}. The transcription keeps the most likely reading; "
            f"a person decides:\n\n{questions_md(questions, links)}\n\n---\n_Generated by porism-worker_")
    for i in gh.api_all(f"repos/{repo}/issues?state=open&labels=question"):
        if i.get("title") == title and f"AI review of {about}." in (i.get("body") or ""):
            gh.api(f"repos/{repo}/issues/{i['number']}", "PATCH", {"body": body})
            return i.get("html_url")
    made = gh.api(f"repos/{repo}/issues", "POST", {"title": title, "labels": ["question"], "body": body})
    return made.get("html_url") if isinstance(made, dict) else None


def photographs(scan, links, decisions: list[dict], folder: Path, log=print) -> list[int]:
    """Fetch the full-size photographs of the pages these decisions are about; the pages got."""
    from theon.sources import ia
    pages = sorted({d["pdf_page"] for d in decisions if isinstance(d.get("pdf_page"), int)})
    if not pages or scan.provider != "internet-archive" or not links.deep:
        return []
    got = [p for p in pages if ia.page_photo(scan.provider_id, p, folder / f"{p:03d}.jpg")]
    if len(got) < len(pages):
        log(f"no full-size photograph of PDF page(s) {', '.join(str(p) for p in pages if p not in got)}")
    return got


def second_look(cfg: Config, work: Path, eid: str, text: str, asked: list[dict], *, scan, links, logfile: Path,
                model=None, max_usd=None, log=print) -> list[dict]:
    """The checks of a second agent on suspected misprints.  It works in a folder of its own, which
    holds the entry as printed and the scan, and nothing that says what the correction would be."""
    from theon.jobs.entry import _link_scan
    desk = work.parent / "second"
    if desk.exists():
        shutil.rmtree(desk)
    shutil.copytree(work / "source", desk / "source")
    _link_scan(work, desk)
    if (work / "transcription" / "conventions.md").exists():
        shutil.copy2(work / "transcription" / "conventions.md", desk / "transcription" / "conventions.md")
    (desk / "source" / "entries" / f"{eid}.ptx").write_text(corrections.blind(text))
    out = desk / "transcription" / "second"
    out.mkdir(parents=True)
    (out / "places.yml").write_text(dumps({"places": asked}))
    photos = photographs(scan, links, asked, out / "fullsize", log)
    note = (f"On PDF pages {', '.join(map(str, photos))} it cuts from the archive's full-size photograph, "
            "about 400 dpi, which is sharper than the page images." if photos else "")
    cmd = tools.install_scan(desk, skill.python(cfg), cfg.skill, pdf="transcription/original.pdf",
                             text="transcription/original.txt", zoom_dir="transcription/second/zoom",
                             full_dir="transcription/second/fullsize")
    prompt = resources.files("theon").joinpath("prompts/second-look.md").read_text()
    log(f"a second reviewer looks at {len(asked)} suspected misprint(s) in formulas")
    res = agent.run(prompt.replace("PHOTO_NOTE", note).replace("ENTRY", eid), desk,
                    logfile.with_name(logfile.stem + "-second.jsonl"), readable=[cfg.skill],
                    writable=["transcription/second/**"], commands=[cmd], model=model, max_usd=max_usd,
                    backend=cfg.agent, floor=True)
    try:
        got = load_yaml((out / "checks.yml").read_text()) if res.ok else None
    except Exception:  # noqa: BLE001  (not there, or not YAML: nothing is confirmed)
        got = None
    return [c for c in (got.get("checks") if isinstance(got, dict) else None) or [] if isinstance(c, dict)]


def supersede(repo: str, clone: Path, base: str, eid: str, pr: int, info: dict, log=print) -> tuple[int, str]:
    """Push the reviewed branch to this worker's own fork and open a pull request for it that
    takes the place of #pr.  Returns the new pull request's number and the fork's URL."""
    from theon import submit
    me = gh.login()
    fork = gh.api(f"repos/{repo}/forks", "POST", {"default_branch_only": True})
    assert isinstance(fork, dict)
    remote = fork["clone_url"]
    submit._git(clone, "push", "-q", "--force", remote, f"HEAD:refs/heads/entry/{eid}")
    body = (f"The AI review of #{pr}, with its corrections. This pull request holds every commit of #{pr} "
            f"and takes its place: the catalog's bot merges this one and closes #{pr}.\n\n"
            "---\n_Generated by porism-worker_")
    existing = gh.api(f"repos/{repo}/pulls?state=open&head={me}:entry/{eid}")
    if isinstance(existing, list) and existing:
        new = existing[0]
    else:
        new = gh.api(f"repos/{repo}/pulls", "POST", {"title": f"{info.get('title')} (reviewed)", "head": f"{me}:entry/{eid}",
                                                     "base": base, "body": body, "maintainer_can_modify": True})
    assert isinstance(new, dict)
    gh.comment(repo, pr, f"Reviewed. The corrections could not be pushed to this branch, so the reviewed entry is in "
                         f"#{new['number']}, which holds these commits and takes this pull request's place."
                         "\n\n---\n_Generated by porism-worker_")
    log(f"could not push to {info['head']['repo']['full_name']}: the reviewed entry is {repo}#{new['number']}")
    return int(new["number"]), remote


def no_room(cfg: Config, who: str) -> str | None:
    """Why a reviewer other than the worker's own agent may not start, or None.  The loop
    checked the worker's own plan before the job; the other agent's plan is checked here."""
    if cfg.pace is None or who == cfg.agent:
        return None
    from theon.pacer import Pacer
    curve, margin = cfg.pace
    verdict = Pacer(cfg.state, curve, margin=margin, agent=who).check()
    return None if verdict.ok else verdict.reason


def run(cfg: Config, book_id: str, eid: str, pr: int, *, reviewers=("claude", "codex"), merge: bool = True,
        model: str | None = None, max_usd: float | None = None, log=print) -> dict:
    from theon import codex, submit
    from theon.jobs import review as review_job
    from theon.jobs import survey as survey_job
    from theon.jobs.entry import _link_scan, book_repo, pdf_range, run_validation
    from theon.sources.links import ScanLinks
    from theon.sources import fetch

    job: Job = review_job.job_for(cfg, book_id, eid)
    repo = book_repo(cfg, job)
    info = gh.api(f"repos/{repo}/pulls/{pr}")
    assert isinstance(info, dict)
    if info.get("state") != "open":
        return {"ok": False, "message": f"{repo}#{pr} is not open"}
    head = info["head"]
    eligible = pilot_entries(job.record)
    pilot = eid in eligible and pilot_state(entry_prs(repo), eligible) != "open"

    # 1. The reviews, of the pull request as it stands, against the conventions on main.
    light = models.light_transcriber(info.get("body"))
    reviews = []
    for who in reviewers:
        if who == "codex" and codex.find() is None:
            log("codex is not installed here: one reviewer only")
            continue
        full = no_room(cfg, who)
        if full:
            log(f"no {who} review: its plan is at your limit ({full})")
            continue
        r = review_job.run(dataclasses.replace(cfg, agent=who), job, f"origin/pr/{pr}", tag=f"finish-pr{pr}",
                           conventions_ref="origin/main", model=model if who == cfg.agent else None,
                           light=light, max_usd=max_usd, log=log)
        if r.get("findings_file"):
            reviews.append(r)
    if not reviews:
        return {"ok": False, "message": "no reviewer produced findings"}

    # 2. The pull request's branch with main merged in (conventions and settings made since).
    clone, base = submit.private_clone(cfg, repo, cfg.work / f"finish--{book_id}--{eid}--pr{pr}" / "clone")
    submit._git(clone, "reset", "-q", "--hard")
    submit._git(clone, "merge", "--abort", check=False)
    submit._git(clone, "fetch", "-q", "origin", f"pull/{pr}/head")
    submit._git(clone, "checkout", "-q", "-B", head["ref"], "FETCH_HEAD")
    if not merge_main(clone, base):
        log(f"main does not merge cleanly into {head['ref']}: finishing the branch as it is")
    sha = submit._git(clone, "rev-parse", "HEAD").stdout.strip()

    name = f"finish--{book_id}--{eid}--pr{pr}--{sha[:8]}"
    work = cfg.work / name / "book"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    archive = subprocess.run(["git", "-C", str(clone), "archive", sha], capture_output=True, check=True)
    subprocess.run(["tar", "-x", "-C", str(work)], input=archive.stdout, check=True)
    pdf = fetch.get(cfg, job.scan)
    skill.ensure(cfg, update_pretext=False)
    scan_project = cfg.work / "books" / book_id / "scan"
    survey_job.prepare(cfg, job, pdf, model or f"{cfg.agent}-default", project=scan_project)
    _link_scan(scan_project, work)
    survey = load_yaml((work / "survey.yml").read_text()) if (work / "survey.yml").exists() else {}
    se = next((e for e in (survey or {}).get("contents") or [] if str(e.get("id")) == eid), {})
    first, last = pdf_range(se["pdf_pages"])
    rdir = work / "transcription" / "review" / eid
    rdir.mkdir(parents=True, exist_ok=True)
    for r in reviews:
        shutil.copy2(r["findings_file"], rdir / f"findings-{r['agent']}.yml")
    # Findings that cost nothing (OCR damage, missing displays, signs the conventions do not
    # name) join the reviewers', for the fixing agent to settle on the page image.
    from theon import freechecks
    from theon.jobs.entry import _read, other_reviews
    from theon.record import yaml as _yaml
    free = freechecks.all_findings((work / "source" / "entries" / f"{eid}.ptx").read_text(),
                                   book_text=_read(work / "transcription" / "original.txt"),
                                   tsv_text=_read(work / "transcription" / "original-ocr.tsv"),
                                   pages=range(first, last + 1),
                                   conventions_md=_read(work / "transcription" / "conventions.md"),
                                   reviews=other_reviews(work, eid))
    if free:
        with open(rdir / "findings-checks.yml", "w") as fh:
            _yaml().dump({"entry": eid, "findings": free,
                          "summary": "Found by the worker's own checks, without reading the page."}, fh)
        reviews.append({"agent": "checks", "findings": len(free)})
        log(f"the worker's own checks add {len(free)} finding(s)")
    scan_cmd = tools.install_scan(work, skill.python(cfg), cfg.skill, pdf="transcription/original.pdf",
                                  text="transcription/original.txt", zoom_dir=f"transcription/review/{eid}/zoom",
                                  full_dir=f"transcription/review/{eid}/fullsize")
    (rdir / "job.yml").write_text(json.dumps({
        "book_id": book_id, "book_title": job.title, "language": job.language,
        "entry": {"id": eid, "title": str(se.get("title")), "printed_pages": str(se.get("pages") or ""),
                  "pdf_pages": f"{first}-{last}", "file": f"source/entries/{eid}.ptx"},
        "pilot": pilot, "skill": str(cfg.skill), "errata": corrections.errata_entries(survey),
        "findings_files": [f"transcription/review/{eid}/findings-{r['agent']}.yml" for r in reviews],
        "commands": {"pagetext": "./scan pagetext FIRST [LAST]", "zoom": "./scan zoom N LEFT TOP WIDTH HEIGHT NAME"},
    }, indent=2, ensure_ascii=False) + "\n")

    # 3. The fixing agent.
    writable = [f"source/entries/{eid}.ptx", f"transcription/review/{eid}/**"]
    proposed = proposed_rules(_read(work / "transcription" / "entries" / eid / "notes.md") or "") if pilot else ""
    rules_before = _read(work / "transcription" / "conventions.md")
    if pilot:
        writable.append("transcription/conventions.md")
    stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
    logfile = cfg.logs / f"{stamp}-{name}.jsonl"
    log(f"fixing {eid} from {len(reviews)} review(s){' (pilot)' if pilot else ''}; log {logfile}")
    res = agent.run(prompt_text(eid, pilot, proposed), work, logfile, readable=[cfg.skill], writable=writable,
                    commands=[scan_cmd], model=model, max_usd=max_usd, backend=cfg.agent, floor=True)
    resolution_file = rdir / "resolution.yml"
    resolution = load_yaml(resolution_file.read_text()) if resolution_file.exists() else None
    if not (res.ok and isinstance(resolution, dict)):
        return {"ok": False, "message": "the fixing agent wrote no resolution.yml", "log": str(logfile)}
    decisions = [d for d in resolution.get("decisions") or [] if isinstance(d, dict)]

    # What it could not settle on the PDF is looked at once more on the archive's own
    # photographs of those pages, which are sharper, before a person is asked.
    links = ScanLinks.for_scan(job.scan.provider, job.scan.provider_id, (survey or {}).get("pdf_pages"),
                               job.scan.inserted)
    asked = len(readings.questions(decisions))
    photos = photographs(job.scan, links, readings.questions(decisions), rdir / "fullsize", log)
    if photos:
        log(f"looking again at {asked} question(s) on full-size photographs of {len(photos)} page(s)")
        kept = (work / "source" / "entries" / f"{eid}.ptx").read_text(), resolution_file.read_text()
        again = resources.files("theon").joinpath("prompts/recheck.md").read_text()
        again = again.replace("PDF PAGES", "PDF pages " + ", ".join(map(str, photos))).replace("ENTRY", eid)
        res3 = agent.run(again + prompt_text(eid, pilot, proposed), work, logfile.with_name(logfile.stem + "-recheck.jsonl"),
                         readable=[cfg.skill], writable=writable, commands=[scan_cmd], model=model,
                         max_usd=max_usd, backend=cfg.agent, floor=True)
        try:
            second = load_yaml(resolution_file.read_text()) if resolution_file.exists() else None
        except Exception:  # noqa: BLE001  (a file that no longer parses: the first answer stands)
            second = None
        found = [d for d in (second.get("decisions") if isinstance(second, dict) else None) or []
                 if isinstance(d, dict)]
        if res3.ok and len(found) >= len(decisions):
            resolution, decisions = second, found
            log(f"{asked - len(readings.questions(decisions))} of {asked} question(s) settled on the photographs")
        else:
            log("the second look did not finish: the questions stand as they were")
            (work / "source" / "entries" / f"{eid}.ptx").write_text(kept[0])
            resolution_file.write_text(kept[1])
    valid, vout = run_validation(cfg, work)
    if not valid:
        # Usually a PreTeXt placement rule the fix broke (an element where the schema does not
        # allow it): give the agent the errors once.
        log("the book does not validate after the fixes: asking the agent to correct the markup")
        res2 = agent.run(VALIDATE_AGAIN.replace("ENTRY", eid).replace("ERRORS", vout[-4000:]), work,
                         logfile.with_name(logfile.stem + "-validate.jsonl"), readable=[cfg.skill],
                         writable=writable, commands=[scan_cmd], model=model, max_usd=max_usd, backend=cfg.agent,
                         floor=True)
        if res2.ok:
            valid, vout = run_validation(cfg, work)

    # 4. Push the fixes (and the record of the review) to the pull request.
    # What the agent changed is held against what it says it fixed: an edit that no finding
    # accounts for is not merged unseen.
    from theon import fixcheck
    entry_rel = f"source/entries/{eid}.ptx"
    before, marked = _read(clone / entry_rel), _read(work / entry_rel)
    after = readings.without_marks(corrections.without_marks(marked))
    stray = fixcheck.unexplained(before, after, decisions)
    unmade = fixcheck.unmade(before, after, decisions)
    if stray or unmade:
        log(f"the fixing agent changed {len(stray)} place(s) no finding names, and left "
            f"{len(unmade)} 'fixed' decision(s) without a change")
    def fits(text: str) -> bool:
        (work / entry_rel).write_text(text)
        return run_validation(cfg, work)[0]
    # Slips of the original: corrected, each with a note, where a second agent that has not seen
    # the correction arrives at the same one (theon/corrections.py).
    if corrections.misprints(decisions):
        def second(asked: list[dict]) -> list[dict]:
            return second_look(cfg, work, eid, marked, asked, scan=job.scan, links=links, logfile=logfile,
                               model=model, max_usd=max_usd, log=log)
        if valid:
            marked = corrections.settle(marked, eid, decisions, fits, second, log=log)
        else:
            for d in corrections.misprints(decisions):
                marked = corrections.leave(d, marked, "the book did not validate", noted=False)
        log(f"{len(corrections.misprints(decisions))} slip(s) of the original corrected, with a note")
        after = readings.without_marks(marked)
        resolution["decisions"] = decisions
        resolution_file.write_text(dumps(resolution))
    # The questions go into one issue; where the answer could change the meaning, the page
    # says so in a note that links to it (theon/readings.py).
    questions = readings.questions(decisions)
    issue_url = None
    if questions:
        misplaced = readings.misplaced(marked, eid, decisions, fits) if valid else set()
        issue_url = ask(repo, f"Questions from the AI review of {eid}", f"#{pr}", questions, links)
        log(f"questions: {len(questions)}, in {issue_url or '?'}")
        if valid and issue_url:
            after, noted = readings.with_notes(marked, eid, decisions, issue_url, skip=misplaced)
            log(f"{len(noted)} of them noted in the text for the reader")
        if misplaced:
            log(f"PreTeXt allows no note at mark(s) {', '.join(map(str, sorted(misplaced)))}: only in the issue")
    (work / entry_rel).write_text(after)
    changed = [entry_rel] + (["transcription/conventions.md"] if pilot else [])
    for rel in changed:
        if (work / rel).exists():
            shutil.copy2(work / rel, clone / rel)
            submit._git(clone, "add", "--force", rel)
    record = clone / "transcription" / "review" / f"{eid}.yml"
    record.parent.mkdir(parents=True, exist_ok=True)
    record.write_text(resolution_file.read_text())
    submit._git(clone, "add", "--force", str(record.relative_to(clone)))
    if submit._git(clone, "diff", "--cached", "--quiet", check=False).returncode != 0:
        submit._git(clone, *submit._identity(clone), "commit", "-q", "-m", f"AI review of {eid}: fixes")
    remote = f"https://github.com/{head['repo']['full_name']}"
    reviewed_pr = pr
    try:
        submit._git(clone, "push", "-q", remote, f"HEAD:refs/heads/{head['ref']}")
    except subprocess.CalledProcessError:
        # Someone else's pull request, from a fork this worker cannot push to: hand in the
        # reviewed entry as a pull request of its own, on the same branch name, that holds
        # the transcriber's commits and the corrections.  The catalog's bot merges it in
        # place of the first one.
        pr, remote = supersede(repo, clone, base, eid, pr, info, log)
    new_sha = submit._git(clone, "rev-parse", "HEAD").stdout.strip()

    if proposed and _read(work / "transcription" / "conventions.md") == rules_before:
        log("none of the rules the transcriber proposed for the whole book was added to conventions.md")
    else:
        proposed = ""
    gh.comment(repo, pr, comment_md(eid, reviews, decisions, valid, links, str(resolution.get("summary") or ""), not_added=proposed,
                                    edits=fixcheck.report_md(stray, unmade, links), settled_by=models.used([vars(res)])))

    merged = False
    if not valid:
        log("the book does not validate after the fixes: not merged\n" + vout[-2000:])
    elif stray or unmade:
        log("not merged: the fixing agent's edits and its decisions do not match (see the pull request)")
    elif merge:
        perms = (gh.api(f"repos/{repo}") or {}).get("permissions", {})  # type: ignore[union-attr]
        if perms.get("push"):
            # Entries finished side by side: one merged since this branch took main in, and
            # its macros now conflict with ours.  Take main in again just before merging.
            submit._git(clone, "fetch", "-q", "origin", base)
            if submit._git(clone, "merge-base", "--is-ancestor", f"origin/{base}", "HEAD",
                           check=False).returncode != 0:
                if merge_main(clone, base) and run_validation(cfg, clone)[0]:
                    submit._git(clone, "push", "-q", remote, f"HEAD:refs/heads/{head['ref']}")
                    new_sha = submit._git(clone, "rev-parse", "HEAD").stdout.strip()
                else:
                    log("main moved on and no longer merges cleanly into this entry: not merged")
                    perms = {}
        if perms.get("push"):
            # The book's own check also builds the web edition, which catches markup the schema
            # lets pass; an entry merged without it can stop the whole site from publishing.
            log("waiting for the pull request's checks")
            why = checks_then_merge(repo, pr, new_sha)
            merged = why is None
            log(f"merged {repo}#{pr}" if merged else f"could not merge {repo}#{pr}: {why}")
            if why:
                gh.comment(repo, pr, f"The entry is reviewed but was not merged: {why[:500]}\n\n"
                                     "---\n_Generated by porism-worker_")
        else:
            log(f"no permission to merge {repo}#{pr}: left for the book's maintainers")
    return {"ok": valid, "merged": merged, "pilot": pilot, "decisions": len(decisions),
            "pr_url": f"https://github.com/{repo}/pull/{pr}", "reviewed_pr": reviewed_pr,
            "unexplained_edits": len(stray), "unmade_fixes": len(unmade),
            "questions": len(questions), "pr": pr, "log": str(logfile)}


def missing_steps(missing: list[str]) -> str:
    """The survey prompt's steps for parts an older survey lacks (the glyph census, the web
    pages), for the agent that finishes it to add."""
    text = resources.files("theon").joinpath("prompts/survey.md").read_text()
    steps = []
    if "conventions" in missing:
        steps.append(text[text.index("6. **Glyph census.**"):text.index("7. **Web pages.**")])
    if "html_chunking" in missing:
        steps.append(text[text.index("7. **Web pages.**"):text.index("8. Record")])
    form = "\n".join(l for l in text.splitlines()
                     if l.startswith(("conventions:", "html_chunking:")) or l.startswith(("  - {glyphs", "     reference_pdf", "     crops")))
    return ("\n\n## Also: parts this survey was written without\n\n"
            "This survey was made before the survey job asked for the following. Add them to "
            "`transcription/survey.yml` (keep everything else), as the survey job would:\n\n"
            + "".join(steps) + "\nIn this form:\n\n```yaml\n" + form + "\n```\n"
            "Record them in `survey-resolution.yml` as decisions with verdict `fixed`.\n")


def failing_checks(repo: str, sha: str, *, wait: float = 300, every: float = 10) -> str | None:
    """Wait for the checks on a commit; why it must not be merged, or None when they passed."""
    end = time.monotonic() + wait
    while True:
        got = gh.api(f"repos/{repo}/commits/{sha}/check-runs?per_page=100")
        runs = got.get("check_runs") or [] if isinstance(got, dict) else []
        bad = sorted({r["name"] for r in runs if r.get("status") == "completed"
                      and r.get("conclusion") not in ("success", "neutral", "skipped")})
        if bad:
            return f"its checks failed: {', '.join(bad)}"
        if runs and all(r.get("status") == "completed" for r in runs):
            return None
        if time.monotonic() >= end:
            return "its checks have not finished"
        time.sleep(every)


def merge_commit(repo: str, pr: int, sha: str, *, tries: int = 5, pause: float = 15) -> str | None:
    """Merge an entry's pull request at exactly this commit; why it was not merged, or None.

    GitHub refuses for a moment when another entry of the book was merged just before ("Base
    branch was modified") or when it has not yet worked out whether a fresh push merges ("not
    mergeable"), so a refusal is tried again.  The commit stays the one that was reviewed and
    validated: if someone pushes meanwhile, it is not merged."""
    why = "not tried"
    for n in range(tries):
        if n:
            time.sleep(pause)
        try:
            gh.api(f"repos/{repo}/pulls/{pr}/merge", "PUT", {"merge_method": "merge", "sha": sha})
            return None
        except gh.GitHubError as e:
            why = str(e)
        try:
            info = gh.api(f"repos/{repo}/pulls/{pr}")
        except gh.GitHubError:
            continue
        if isinstance(info, dict) and info.get("merged"):
            return None             # the refusal was only the answer getting lost
        if isinstance(info, dict) and info.get("state") != "open":
            return "it was closed"
    return why


def checks_then_merge(repo: str, pr: int, sha: str, *, wait: float = 2700) -> str | None:
    """Merge an entry's commit once its checks pass; why it was not merged, or None.

    The checks take about two minutes.  When GitHub's package mirror is slow, installing TeX
    Live alone can take 40, and nothing tries the merge again later."""
    try:
        why = failing_checks(repo, sha, wait=wait)
    except gh.GitHubError as e:
        why = f"its checks could not be read: {e}"
    return why or merge_commit(repo, pr, sha)


def merge_when_green(repo: str, pr: int, *, tries: int = 4, pause: float = 15) -> str | None:
    """Merge a catalog pull request once its checks pass; why it was not merged, or None.

    A record that fails the catalog's validation stops every sync and deploy once merged, so
    only the commit whose checks passed is merged.  Right after a push GitHub can still answer
    with the old head or refuse a merge it has not worked out yet, so a refusal is tried again
    from a fresh read of the pull request."""
    why = "not tried"
    for n in range(tries):
        if n:
            time.sleep(pause)
        try:
            info = gh.api(f"repos/{repo}/pulls/{pr}")
            assert isinstance(info, dict)
            if info.get("merged"):
                return None
            if info.get("state") != "open":
                return "it was closed"
            sha = info["head"]["sha"]
            failing = failing_checks(repo, sha)
            if failing:
                return failing
            gh.api(f"repos/{repo}/pulls/{pr}/merge", "PUT", {"merge_method": "merge", "sha": sha})
            return None
        except gh.GitHubError as e:
            why = str(e)
    return why


def run_survey(cfg: Config, job: Job, pr: int, *, merge: bool = True, model: str | None = None,
               max_usd: float | None = None, log=print) -> dict:
    """Finish a survey's pull request on the catalog: a fresh reviewer checks it against the
    scan; if it reports anything that would cut a job wrongly, an agent settles each finding
    on the page image and corrects the survey, which the survey job then checks and pushes
    again; the pull request is then merged, which queues the book's entry jobs."""
    from theon.jobs import review as review_job
    from theon.jobs import survey as survey_job
    from theon.sources import fetch
    from theon.sources.links import ScanLinks

    repo = cfg.catalog
    info = gh.api(f"repos/{repo}/pulls/{pr}")
    assert isinstance(info, dict)
    if info.get("state") != "open":
        return {"ok": False, "message": f"{repo}#{pr} is not open"}
    r = review_job.run_survey(cfg, job.book_id, info["head"]["ref"], tag=f"finish-pr{pr}", model=model,
                              max_usd=max_usd, log=log)
    if not r.get("findings_file"):
        return {"ok": False, "message": "the survey reviewer wrote no findings"}
    findings = (load_yaml(Path(r["findings_file"]).read_text()) or {}).get("findings") or []
    serious = [f for f in findings if isinstance(f, dict) and f.get("severity") == "meaning"]
    from theon.catalog import read_file
    under_review = load_yaml(read_file(repo, f"surveys/{job.book_id}.yml", info["head"]["ref"])) or {}
    missing = [k for k in ("conventions", "html_chunking") if k not in under_review]
    decisions: list[dict] = []
    summary = settled_by = ""
    if serious or missing:
        assert job.scan
        pdf = fetch.get(cfg, job.scan)
        project = survey_job.prepare(cfg, job, pdf, model or f"{cfg.agent}-default")
        # The survey as the pull request has it (this machine may not have made it), and a
        # record of the run that made it, so the survey job checks and resubmits it as it is.
        from theon.record import dumps
        meta = ("book_id", "surveyed", "made_with", "scan", "ocr", "checks")
        (project / "transcription" / "survey.yml").write_text(
            dumps({"book_id": job.book_id, **{k: v for k, v in under_review.items() if k not in meta}}))
        runs_file = cfg.work / job.slug / "agent-runs.json"
        if not runs_file.exists() or not json.loads(runs_file.read_text() or "[]"):
            made = under_review.get("made_with") or {}
            runs_file.write_text(json.dumps([{"agent": made.get("agent"), "model": made.get("model"),
                                              "cost_usd": made.get("cost_usd"),
                                              "seconds": (made.get("minutes") or 0) * 60,
                                              "note": "the survey in the pull request"}]))
        rdir = project / "transcription" / "review"
        rdir.mkdir(parents=True, exist_ok=True)
        shutil.copy2(r["findings_file"], rdir / "survey-findings.yml")
        scan_cmd = tools.install_scan(project, skill.python(cfg), cfg.skill, pdf="transcription/original.pdf",
                                      text="transcription/original.txt", zoom_dir="transcription/zoom")
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H%M%SZ")
        logfile = cfg.logs / f"{stamp}-finish-survey--{job.book_id}.jsonl"
        log(f"fixing the survey of {job.book_id} from {len(serious)} serious finding(s); log {logfile}")
        prompt = resources.files("theon").joinpath("prompts/fix-survey.md").read_text()
        if missing:
            log(f"the survey predates {', '.join(missing)}: the fixing agent adds them")
            prompt += missing_steps(missing)
        res = agent.run(prompt, project, logfile, readable=[cfg.skill],
                        writable=["transcription/survey.yml", "transcription/zoom/**", "transcription/review/**"],
                        commands=[scan_cmd], model=model, max_usd=max_usd, backend=cfg.agent, floor=True)
        rfile = rdir / "survey-resolution.yml"
        resolution = load_yaml(rfile.read_text()) if rfile.exists() else None
        if not (res.ok and isinstance(resolution, dict)):
            return {"ok": False, "message": "the fixing agent wrote no survey-resolution.yml"}
        decisions = [d for d in resolution.get("decisions") or [] if isinstance(d, dict)]
        summary = str(resolution.get("summary") or "")
        settled_by = models.used([vars(res)])
        # The survey job checks the corrected survey and pushes it to the same pull request.
        out = survey_job.run(cfg, job, model=model, dry_run=False, max_usd=max_usd, log=log)
        if not out.ok:
            gh.comment(repo, pr, f"The corrected survey fails its checks; not merged.\n\n{out.message[:1500]}"
                                 "\n\n---\n_Generated by porism-worker_")
            return {"ok": False, "message": out.message}
    links = ScanLinks.for_scan(job.scan.provider, job.scan.provider_id, None,
                               job.scan.inserted) if job.scan else None
    body = comment_md("the survey", [r], decisions, True, links, summary, settled_by=settled_by) if decisions else (
        f"**AI review of the survey** ({r['agent']}, {models.used([r])}): {len(findings)} finding(s), none that would cut a job "
        f"wrongly.\n\n---\n_Generated by porism-worker_")
    gh.comment(repo, pr, body.replace("The book validates.", "The survey passes its checks."))
    if readings.questions(decisions):
        url = ask(repo, f"Questions from the AI review of the survey of {job.title or job.book_id}", f"#{pr}",
                  readings.questions(decisions), links)
        log(f"the survey's questions: {url or '?'}")
    merged = False
    if merge:
        why = merge_when_green(repo, pr)
        merged = why is None
        log(f"merged {repo}#{pr}" if merged else f"not merged: {repo}#{pr}: {why}")
        if why:
            gh.comment(repo, pr, f"The survey is reviewed but was not merged: {why[:500]}\n\n"
                                 "A maintainer can merge it once that is settled.\n\n---\n_Generated by porism-worker_")
    return {"ok": True, "merged": merged, "findings": len(findings), "serious": len(serious),
            "questions": sum(1 for d in decisions if d.get("verdict") == "question")}
