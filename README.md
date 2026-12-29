# porism-worker

The volunteer worker for Porism, a library of public-domain mathematics converted to
[PreTeXt](https://pretextbook.org). It takes a job from the
[catalog](https://github.com/porism-library/porism-catalog), does it with
[scan-to-pretext](https://github.com/porism-library/scan-to-pretext) and the volunteer's own Claude Code or Codex login, and hands the result back as a pull request.
The command is `theon`.

The plan is in the worker plan doc. The Tau Ceti worker is an analogy for it, not a
template. Accuracy comes before speed: a result that fails its checks goes back, never
into the library.

## What it does

`theon work --loop` takes one job per round until you stop it; `--once` does one job.
Kinds of job so far: **entry** (one chapter, article, appendix or preface), **review** (of an
entry someone else handed in), **figures** (redraw a book's scanned figures in PreFigure),
**survey** (one per volume) and **scout** (a batch of Internet Archive items from the catalog's
backlog). A round:

1. Renews the lease on any job this worker holds (every 6 hours, also while a job runs).
2. Resumes a job it holds; otherwise takes the next open job it can do, preferring a book
   whose scan is already downloaded.
3. Asks the pacer whether your plan has room (see Usage limits); if not, sleeps until it
   does, renewing leases meanwhile.

### Survey, review, transcribe, review: no person in between

A person signs off each volume's rights once: by merging the scout pull request that proposes
it, or, for a volume no scout proposed, at its first listing. Everything else is AI work,
finished by the worker that did it:

- **Survey.** After opening the survey's pull request, the worker has a fresh agent review
  it against the scan (`theon review-survey`). If the review reports anything that would cut
  a job wrongly, an agent settles each finding on the page image and corrects the survey,
  the survey's checks run again, and the pull request is merged (`theon finish-survey`).
- **The pilot entry.** A book's first entry goes alone; its other entries wait (the loop
  skips them) until it is merged. It is the first chapter or article, or the one the catalog
  ranks highest when it moved a single article up. Its review may add book-wide rules to
  `transcription/conventions.md`, so the entries transcribed in parallel afterwards all
  follow the same rules.
- **Each entry.** After opening the entry's pull request, the worker has two fresh reviewers
  (Claude and, where it is installed, Codex; `THEON_REVIEWERS`) check it against the scan.
  An agent then settles every finding on the page image: fixed, rejected as a false alarm,
  or a question it cannot settle. The worker validates the book, pushes the fixes and a
  record of the decisions (`transcription/review/<entry>.yml`), comments what was decided,
  corrects apparent misprints of the original with a note at each that gives what was printed
  (a corrected formula also needs a second agent that arrives at the same correction without
  being shown it; otherwise the text stays as printed),
  looks once more at what is left on the Internet Archive's full-size photographs, opens an
  issue labelled `question` for what a person must still decide (the transcription keeps the
  most likely reading meanwhile, with a [?] note on the page where the doubt could change the
  meaning), and merges (`theon finish BOOK ENTRY PR`).
- Doing all of that on the spot, merge included, needs push access to the book repository,
  so only a maintainer's worker does it. `THEON_FINISH=0` stops after opening pull requests.
- Each `/claim`, `/renew`, `/release` and `/submit` the worker comments makes you a participant in
  the job issue, so the worker then sets that issue to "ignored" for your login: the bot's replies and
  the close stop arriving as emails. Your own pull requests and `question` issues still notify you.
  `THEON_JOB_EMAILS=1` keeps the job issue emails.
- **Review jobs.** For everyone else the review is a job of its own: once an entry's pull
  request is submitted, the catalog queues `<book>/<entry>/review`, which only the accounts
  in the catalog's `reviewers.yml` can claim (membership is by invitation). Other workers
  skip review jobs and say so once; the claim bot would refuse them anyway. The worker runs the same pass without merging, pushes the
  corrections and the record, and comments `/submit` on the review job; the catalog's bot
  then merges the pull request as the organization's GitHub App when its checks pass and
  the record is in it. A reviewer who cannot push to the transcriber's fork hands in a pull
  request of their own holding the transcriber's commits, which the bot merges instead. A
  review whose corrections do not validate, or whose edits do not match its decisions, is
  not handed in: the job is released with the reason, for a person. A maintainer's worker leaves
  the review jobs of its own entries alone while it finishes them on the spot, and takes one that
  is still open after 12 hours, since that finish must have failed or been stopped.

### Fix jobs: does the text say what the scan prints?

A reader's report of a transcription error, or a question of an AI review that a reviewer has
answered in a comment, becomes a **fix job** for its entry (`<book>/<entry>/fix-<n>`), which only the
catalog's reviewers may claim, since the text is already published. For each place an agent zooms
into the page and decides: `fixed` (the entry is corrected), `rejected` (it already has what the
page prints, the original's own mistakes included) or `person`. The job is only about which words,
letters, signs and numbers are printed. How something looks, figures, structure, and rules for the
whole book are `person`: the worker says so on the issue and labels it `needs-person`, and the
catalog lists it with the open questions. A change to the entry's divisions, blocks or `xml:id`s, or
one no decision accounts for, is never handed in.

The pull request (branch `fix/<entry>`) links each place to its page of the scan. Its review job
(`<book>/<entry>/fix-<n>/review`) has a fresh agent check each correction against the scan, not the
whole entry again. If they agree, the catalog's bot merges it and the issues close; if not, the
worker closes the pull request and leaves the issues for a person.

### Books scanned at HathiTrust

Some books have no scan on the Internet Archive, only at HathiTrust, where a person has to download
the PDF (a whole book can need a member library's login). Give your worker the file, unchanged:

    theon add-scan hathitrust:uc1.b4319248 FILE.pdf --certify "who supplies it and why it is free to use"

- The worker keeps a copy without HathiTrust's cover page and stamps, so PDF page N is `seq=N` in
  HathiTrust's viewer, and links go there. HathiTrust stamps each download with the library and the
  time, so the catalog pins the sha256 of the page images, not of the file: a second volunteer's
  own download counts as the same scan.
- `theon work --loop` offers a book's jobs only to workers that have its scan, so whoever added it
  does all of them, unless someone else adds their own download. Keep the scan: reviews, figures
  and later fixes need it too.
- If the scan lacks a page, scan it from another copy and put it in its place in the PDF, leaving
  HathiTrust's own pages as they are. The worker tells such pages by their having no stamp; the
  catalog record lists them (`inserted`, PDF page numbers), so that links still land on the right page.
- If the volume is marked Google-digitized, nothing cut from its page images is published. The book
  repository gets a blank stand-in for each figure (`assets/<entry>-figure-K.pdf` and `.svg`) and
  where it is in the scan (`.json`); the figures job cuts it again on your machine and publishes
  only the redraw.

### Figures: redrawn in PreFigure, reviewed, swapped in

An entry keeps each figure as a crop of the scan (`assets/<entry>-figure-K.pdf`). Once a
book's entries are all in, the catalog queues a **figures job** for it (`<book>/figures`) and
says where it comes in the queue; a reader's report about a figure queues one for
that entry (`<book>/<entry>/figures-<n>`). A big set comes in batches: the job's issue says how
many figures to take, those no job has tried yet first, and the catalog opens a new job for the
next ones once the batch is merged. For each crop the worker

1. has an agent redraw it as a PreFigure diagram in the crop's own coordinates (one unit = a
   crop pixel at 300 dpi, y up), with the **prefigure-redraw skill** ([porism-library/prefigure-redraw](https://github.com/porism-library/prefigure-redraw),
   pinned in `theon/config.py`; anyone can also install it on its own for any scanned figure;
   only figures jobs load it, so entry and review runs pay nothing for it) and the `./fig`
   command: `grid` (the crop with a grid), `sample` (the dark runs down each column, which
   name the curves of a one-colour drawing), `zoom`, and `build` (builds the diagram, lays it
   over the crop and writes `compare.png`: crop, redraw, overlay in red and blue);
2. has a fresh agent, which never sees the drawer's notes, compare redraw and crop part by part
   and list the differences (`review.yml`); a must-fix finding sends it back to the drawer and
   then to a fresh review, up to two rounds;
3. puts each redraw that passed into its entry (the `<image>` keeps its width and description;
   the crop stays in `assets/`), validates the whole book, and records every figure in the
   book's `figures.yml` (redrawn, or still the crop and how many jobs have tried; after two, or
   when the agent says it is no line drawing, the crop stays for good).

The pull request (branch `figures/redraw`, or `figures/<entry>` for a report) is handed in
with `/submit`, and the catalog's bot merges it when its checks pass and `figures.yml` records
a clean review. Figures never hold back an entry or a listing. `theon figures BOOK [--only
ch1-figure-1] [--dry-run]` runs one by hand, with no claim. Needs Node.js (PreFigure sets its
labels with MathJax) and librsvg (`rsvg-convert` draws each redraw for the agents; without it
dashed lines look solid and arrowheads vanish): `brew install node librsvg`.

### Skill jobs: what the reviews keep finding, taught to the skill

Each decision the fixing agent writes names its `cause` (a misread symbol with the pair in
`glyphs`, a dropped footnote, a false alarm the conventions already settle, ...), and the
figures job keeps every must-fix finding its reviewers sent back in `figures.yml`
(`review.caught`). The catalog's weekly Skill lessons run groups these across books; a
pattern seen in three entries or more becomes a `skill-lesson` issue. When a maintainer labels
one `accepted`, the queue gets a **skill job** (`skill/lesson-<n>`), which only the catalog's
reviewers may claim. The worker lays out the lesson, the books its examples come from, and the
skills (scan-to-pretext at its main branch, this worker's prompts and checks, the
prefigure-redraw skill); an agent, which may change only the skills' text and run no command,
studies the examples and makes the smallest change that would have prevented them
(`theon/prompts/skill.md`). The worker opens one pull request per repository changed (branch
`skill/lesson-<n>`, closing the lesson) and asks for the review of whoever accepted the
lesson. A person always merges it; nothing merges a skill change on its own. If the agent
finds no common pattern, it says why on the lesson and takes the `accepted` label off.
`theon work --kinds skill --once` takes one by hand.

A survey job:

1. Reads the open jobs from the catalog's job issues and the volume's record.
2. Comments `/claim` on the job's issue and waits for the catalog's bot to name this
   volunteer as the holder. If the bot gives the job to someone else, or does not answer
   in 5 minutes, the worker does not start.
   When this login already holds as many jobs as the catalog allows (3 at once), the loop waits an hour and tries again.
3. Fetches the scan, from Internet Archive only (or uses one you added by hand), by the identifier on the record, and
   checks it against the archive's md5 (and the record's sha256 if one is pinned). Scans
   are cached under `~/.local/state/theon/scans`, never committed.
4. Lays out a scan-to-pretext project, which OCRs the scan with Tesseract, and rejects the
   scan if the median OCR confidence of its prose is under 80 (tentative). Only words of
   four or more letters count, because formulas and tables read badly on any scan: the
   Peirce integral table, a good scan, has a median word confidence of 58 but prose at 89.
5. Runs Claude Code on the survey prompt (`theon/prompts/survey.md`): the agent finds the
   page map, the entries with printed and PDF page ranges, a notation sheet, figures,
   scan problems and doubts, and writes `transcription/survey.yml`.
6. Checks the survey: identifiers, kinds, ranges inside the scan, no overlaps, every
   entry's printed range agreeing with the page map, the page map's numbers actually
   printed on the pages (from the OCR), and each title near the top of its first page.
   A failing survey goes back to the agent once with the errors.
7. Opens a pull request on the catalog that marks the survey done, lists the entries
   (new ones as `wanted`, existing ones kept as people wrote them), pins the scan's
   sha256, and adds `surveys/<book>.yml` with the full survey and where it came from.
   Then comments `/submit <PR>`. On any failure it comments `/release` with the reason.

When the pull request is merged the catalog queues one job per entry.

An entry job (`theon/jobs/entry.py`) transcribes one entry into the volume's own repository
(`porism-library/<record id>`), which the catalog creates and seeds with a PreTeXt skeleton:

1. Claims the job, fetches the scan, and lays it out once per volume (OCR included).
2. Copies the book repository at its default branch into a working folder and puts the scan's
   page images and OCR beside it (ignored by git, never pushed).
3. Runs Claude Code on the entry prompt (`theon/prompts/entry.md`): the scan-to-pretext skill's
   method for one entry, writing only `source/entries/<id>.ptx`, macros in `source/main.ptx`,
   cropped figures `assets/<id>-*` and its manifest and notes. It may zoom, read fonts, crop and
   validate, nothing else.
4. Checks the result: well-formed, same root element and id, no placeholder left, every new
   `xml:id` prefixed with the entry's id, `main.ptx` changed only by added macros, at least 85% of
   the scan's prose words found in the transcription (tentative), and validation of the whole
   book clean (offline, so `jing` is needed: `brew install jing-trang`). One retry with the errors.
   Checks that cost no tokens (`theon/freechecks.py`) add warnings: a word that looks like OCR
   damage, judged by the book's own vocabulary ("cquation", "tbat", "iu"); inner pages where the
   scan sets formulas on their own lines and the transcription has no display (pages of tables,
   figures or index entries are not judged); relation signs the book's conventions do not name.
   A word or sign that the review of another entry looked up and found right is not reported
   again. A macro defined twice with different bodies is an error, and so is a `sidebyside`
   wider than the page.
   When the pull request is finished, the same findings go to the fixing agent beside the
   reviewers' (`findings-checks.yml`), so no reviewer is paid to find them.
   After the fixing agent, its edits are held against its decisions (`theon/fixcheck.py`): a
   change on a page where no decision says `fixed`, or a `fixed` decision where nothing
   changed, is listed on the pull request, and the pull request is left for a person instead
   of being merged.
5. Opens a pull request on the book repository with links to every page of the entry in the
   archive's viewer, and comments `/submit` on the catalog's job issue.

A scout job (`theon/jobs/scout.py`) proposes new volumes; it never adds them itself:

1. Claims the job like any other. Its items are 10 rows of the catalog's `backlog.csv`.
2. For each item, reads the archive.org metadata and turns it back if it is not a text,
   is lending-library or access-restricted, has no PDF, or is already in the catalog.
3. Downloads the PDF, renders the first 16 pages and their OCR text.
4. Runs Claude Code once over all the items (`theon/prompts/scout.md`). The agent reads
   the title page and its back, and records the publication year, place, publisher,
   edition, authors and every date it sees. It cannot run commands.
5. The worker, not the agent, applies the rights rule: a volume is proposed only if the
   scan itself shows it published before the US public-domain cutoff (the current
   year minus 95, so before 1931 in 2026, the catalog's rule) and shows no later printing,
   reprint, edition, translation or copyright date. Archive.org's date is never trusted;
   when it disagrees with the title page the record carries a warning.
6. Opens one pull request with a `scan-ready` record per proposed volume (rights basis
   `us-public-domain-by-age`, evidence citing the PDF pages, marked as needing a
   person's confirmation) and the backlog rows updated to proposed, rejected or
   duplicate with the reason. Merging the pull request is the approval
   and the volumes' rights sign-off.

## Install and run

Needs `git`, `gh` (logged in), Claude Code or Codex (logged in, or Claude Code with an [API key](#an-api-key-instead-of-a-plan)), Tesseract, and
[`uv`](https://docs.astral.sh/uv/). On macOS: `brew install gh tesseract tesseract-lang uv`
(`tesseract-lang` adds every language besides English; without it the worker skips volumes in
other languages, and `theon doctor` lists what is missing).

On Ubuntu or Debian: `sudo apt install git gh tesseract-ocr tesseract-ocr-all bubblewrap socat jing
nodejs npm librsvg2-bin python3-venv python3-dev libcairo2-dev pkg-config` (`bubblewrap` and `socat`
are for Claude Code's sandbox, the last four for `theon setup`). On
Ubuntu 24.04 and later (not in WSL2), AppArmor may stop bubblewrap until unprivileged user namespaces
are allowed.

**Windows:** the worker runs in WSL2, Microsoft's Linux inside Windows. Run `wsl --install` in
PowerShell as administrator, restart, open Ubuntu, and follow the Linux steps there; Claude Code,
`gh` and `uv` must be installed and logged in inside Ubuntu, even if Windows has them already. The
`Windows` workflow checks all of it except the logins on a real Windows machine: install, sandbox,
`theon setup`, a scan's OCR and validation. The worker does not run on native Windows, because Claude
Code's sandbox does not (Claude Code 2.1.355 answers "the Windows sandbox is not active on this
session"), and it never runs an agent without one. Codex has a
sandbox of its own on native Windows, but the worker's other parts still need Linux or macOS; in WSL2
Codex uses its Linux sandbox, which the `Windows` workflow checks as well.

```sh
uv tool install git+https://github.com/porism-library/porism-worker@TAG   # the newest release's tag
theon doctor                 # tools and logins
theon setup                  # gets the pinned scan-to-pretext, and PreTeXt at the books' version
theon jobs                   # what is open, and who holds what
theon work --once --dry-run  # a survey done locally: no claim, no PR, no comments
theon work --once            # claim one job, do it, submit it
theon work --loop            # keep going, within the usage you allow, until stopped
theon --version              # which version this is, down to the commit
theon work --loop --api --budget 20/day   # the same, billed to your Anthropic API key
theon usage                  # your plan's usage windows and whether a job would start
theon stop                   # stop a running worker after its current step
theon clean                  # delete old logs and job folders, after asking
```

The [newest release](https://github.com/porism-library/porism-worker/releases/latest) and the
[Contribute page](https://porism-library.org/contribute/#run) give the first line with its tag
filled in.

**Versions and updates.** The version is the date and UTC time of the commit the worker was built
from, and the commit itself: `2026.12.23.1608+g122daef` is commit `122daef` of December 23, 2026,
16:08 UTC. Every merge to `main` is therefore a new version, with no number to raise by hand
(`theon/version.py`). A merge reaches no volunteer until a maintainer releases it: **Actions → Release →
Run workflow** runs the tests, tags the newest commit on `main` (`v2026.12.23.1608`) and publishes a
GitHub Release. `theon doctor`, and `theon work` when it starts and once an hour, say when a newer
release is out and give the command to install it. To update, stop the worker, run that command, then
`theon setup`, in case the pinned skills moved. (`uv tool upgrade` does nothing for a worker installed
from a tag, which never changes.)

**PreTeXt.** The worker checks transcriptions with the same PreTeXt, and draws figures with the same
PreFigure, as the books are built with. The catalog names both in its `pretext-version.json`, which the
worker reads at each job, so an upgrade there reaches books and workers together, with no worker release.
The worker's copy is in its own state folder; it neither uses nor changes the PreTeXt that the
scan-to-pretext skill keeps for use without the worker. `THEON_PRETEXT` names a checkout to use instead.

Please give the version from `theon --version` when you report a problem.

Ctrl-C lets the current step finish and then stops; a second Ctrl-C stops at once and
gives the job back with `/release`. Work done so far stays in the job's folder.

If a job fails with an error, the worker gives it back with `/release` and the error, does not
take it again in this run, and goes on to the next job. Three errors in a row stop the loop, since
then the trouble is usually this machine.

## Which models may write mathematics

Entries, the survey's glyph census, and the review and fix jobs that correct an entry need a strong
model: Claude Opus 5.5 or later, Claude Fable 5 or later, GPT-6.1 Sol or later, or GPT-6 Astra or later. A
light model's entry can pass every check and still read look-alike symbols wrongly. Before claiming
anything, `theon work` asks the agent which model it would run (this costs no tokens) and stops if it is
below the floor, saying what to add. Some Claude plans start Claude Code on Sonnet: use
`theon work --loop --model opus`. With Codex, name the model (`--model gpt-6.1-sol`), since its default
changes between releases. A run also stops if another model answers part-way.

To spend less, let Sonnet do the transcribing and keep the strong model for everything else:
`theon work --loop --model opus --transcriber sonnet` (or `THEON_TRANSCRIBER=sonnet`; Sonnet 5.6 or later). The
pull request names Sonnet, and whoever reviews it is told to look more closely: every look-alike letter, and where
each bar, root and bracket ends. In trials on two chapters Sonnet read as well as Opus, and the whole job, review included,
cost 22% less ($7.98 against $10.20 at list prices). In a third chapter it mixed up a and α.

Scouting and figures jobs run on any model (`--kinds figures,scout`). `--dry-run` does too, so that models can be
compared with `theon score`; what a lighter model wrote in a dry run is never handed in. The floor is the list in
`theon/models.py`. Every pull request names the agent and the model that made it.

## Claude Code or Codex

The worker runs Claude Code unless told otherwise: `theon work --agent codex` (or
`THEON_AGENT=codex`) runs Codex instead, with the volunteer's ChatGPT plan. Install it with
`npm i -g @openai/codex` or `brew install codex`, log in with `codex login`, and check with
`theon doctor --agent codex`. Without a `codex` on PATH the worker uses the copy inside the
Codex or ChatGPT app on macOS, if there is one; `THEON_CODEX` names another. Choose a strong model with `--model`: in the trials on Hardy's
chapter II a light model misread look-alike relation signs (≻ as >, ≼ as ≺) that a strong
one read correctly. The volunteer's own Codex settings are ignored, so without a
choice Codex's own default model runs, which can be its most expensive one (in Codex 0.179 it
is GPT-6.3 Astra).

**Fixing the model and effort.** Set both to hold every Codex run to one model and one
reasoning effort, for every job kind, retry and review:

```sh
export THEON_CODEX_MODEL=gpt-6.1-sol THEON_CODEX_EFFORT=medium
theon doctor --agent codex      # shows the choice, and whether Codex knows it
```

`--model` and `--effort` do the same for one command with `--agent codex`. The variables also
cover the Codex reviewer that checks Claude Code's entries, which `--model` does not. The
worker never falls back to another model: an unknown model or effort is refused before a job
is claimed, Codex's fast mode is off, and a run stops if OpenAI's server answers with a
different model. This matters on plans that show no usage meter and charge credits only for
heavier models. Reviews by Claude Code are separate; `THEON_REVIEWERS=codex` leaves them out.

What differs with Codex:

- **Permissions.** Codex's sandbox limits writing to the job's folder and cuts off the
  network, but it cannot hold the agent to named files and commands as Claude Code's rules
  do, and it lets the agent read files elsewhere on the machine. So the worker snapshots the
  job's folder before each run and fails the run if any file outside the job's list changed;
  the job's own checks still apply. The container sandbox (see Safety) matters more here.
- **Usage.** Read from `codex app-server` (`account/rateLimits/read`). The pacer treats
  whichever windows the plan has (five hours, a week, or another length) like Claude's, with
  the same `--max` and `--pace`; `theon usage --agent codex` shows them. Credits spent by
  heavier models are not in this reading.
- **Cost.** Codex reports tokens, not dollars, and has no budget cap, so `--max-usd` does
  nothing; the job records and pull requests carry the tokens instead.
- **Prompts.** The same prompts, with a preamble for Codex: it has no file-reading tool, so
  it may read files with plain read-only commands (`cat`, `sed -n`, `rg`) besides `./scan`;
  it opens images with `view_image`; and it works to the end without stopping to ask.

## Disk space: `theon clean`

**The worker's logs grow fast.** Each agent run leaves its whole transcript, page images included, in
`~/.local/state/theon/logs/`: about 13 MB a run on average, and several runs to a job. On one machine
3,249 of them came to 42 GB. The worker never deletes them by itself. `theon doctor` shows their size,
and a running worker says so, when it starts and then once a day, if they pass 5 GB or the disk has less
than 10 GB free.

`theon clean` shows how many logs and job folders have not been used for 7 days and how much space they
take, and deletes them if you answer `y`.

- `--days 2` keeps only the last two days (1 is the least); `--dry-run` only shows; `--yes` does not ask.
- `--scans` also deletes the downloaded scans and their page images. They are downloaded and read again when a job
  needs them, which costs time but no tokens. Scans you added with `theon add-scan` are always kept.
- It is safe while workers run: whatever belongs to a book being worked on is kept.
- Each run's turns, tokens and cost are first written to `runs.csv` in the same folder, so `theon cost` still
  counts them. The record of what an API key has spent is not touched.
- The folder of a job that never finished goes too, once it has been idle that long. If you take that job again, it
  starts from the beginning.

## Usage limits

The worker never spends past the share of your Claude plan you allow. For each usage
window (the rolling five hours and the week), a job starts only while the share used is
below a budget for the time elapsed in the window, with 5% kept free for the job itself
(`--margin`). The default is a flat 50% (`--max 50`). `--pace 0:10,50:40,100:60` is a
curve instead: 10% at once, 40% by half-way, 60% by the end. A window whose use cannot
be read counts as full. Usage is read from Claude Code itself: the rate-limit events in
each agent run's output, and `claude -p /usage` when no fresh reading is at hand. The
rule follows Tau Ceti's worker; the code is written fresh.

Claude's and Codex's plans are counted separately. The limit holds for both: when the plan
of the second reviewer is full, that review is skipped and the other one goes ahead.

`--job 1` (an issue number or job id) or `--book <id>` picks a job; `--model` picks the
model. Work folders and logs are in `~/.local/state/theon/` (`work/`, `logs/`; `theon clean` deletes old ones). A dry
run's result, and its pull request text, are in `work/<job>/result/`; a later real run
reuses its survey if it still passes the checks, so the agent is not paid for twice.

## An API key instead of a plan

With a key from the [Claude Console](https://platform.claude.com) Claude Code bills every token, so the
worker uses one only when you say so and say how much it may spend:

```sh
export ANTHROPIC_API_KEY=...          # or THEON_ANTHROPIC_API_KEY, which your own Claude Code never sees
theon doctor --api --budget 20/day    # does the API take the key?
theon work --loop --api --budget 20/day
theon usage --api --budget 20/day     # what was spent, and how long an entry fits
```

- **Credits you may already have.** Claude Max, Ultra and Team plans [include monthly API
  credits](https://support.claude.com/en/articles/17154008-monthly-api-credits-for-max-ultra-and-team-plans), which must
  be claimed and expire each month. Anthropic says that they cover `claude -p`, which is what the worker runs, when it uses a
  key from the Console organization linked to the plan.
- **The budget** is `20/day`, `100/week` or `300/month` (the last 24 hours, 7 days or 30 days), several
  of these with commas, or `50` for this run of the worker in all, which stops the loop when it is
  spent. `THEON_BILLING=api` and `THEON_BUDGET=20/day` say the same for every command.
- **A job starts only if the budget should last to its end.** A job cut off half-way is wasted, since the
  next worker begins it again. So the worker keeps free about the most that such a job has cost: $2 and 65
  cents a printed page for an entry with its review and corrections ($15 for 20 pages), $11 for a survey, $5 for a
  fix, $3 for scouting (`theon/billing.py`). If what is left is too little for the next job in the queue, it
  takes a smaller one, or waits. Jobs bigger than the whole budget it never takes: `20/day` allows entries of up to
  27 pages. Figures are redrawn one by one, and the job hands in those that are done when the budget may not cover
  another. `--job-usd 10` keeps that amount free for every job instead.
- **A run cannot pass the budget.** Each agent run is given what is left as its limit, and never more
  than $25, or what a bigger entry may need, unless `--max-usd` says so. This is the backstop for a job that costs far
  more than any like it. Claude Code checks the limit between requests, so a run can go over by
  the last one. A job stopped this way is given back unfinished.
- **What counts.** Claude Code's own figure for each run, at list price, kept in
  `~/.local/state/theon/spend.jsonl`. A run whose cost is not known, because its worker was killed,
  counts as its whole limit. Workers on one machine share the record; other machines, and anything else
  that uses the key, are not in it. The bill is on the Console, where a
  [spend limit](https://platform.claude.com/docs/en/api/rate-limits#setting-your-own-spend-limit) on the
  key's workspace is the surest cap.
- If the API turns the key down or its credit runs out, the worker stops instead of failing job after job.

Without `--api` the worker runs on your plan and removes `ANTHROPIC_API_KEY` from the agent's
environment, because `claude -p` would otherwise bill the key even with a plan logged in. `--api` is for
Claude Code only; a Codex reviewer beside it still uses the ChatGPT plan.

## Safety

The agent runs unattended on a volunteer's machine and reads untrusted scan text, so the
worker sets its permissions itself, whatever the volunteer's own Claude Code settings say:

- Downloads happen in the worker, not the agent, from allowlisted hosts only.
- The agent may read the job folder and the skill, write only the job's output file and
  zoom images, and run only the skill's `pdftool.py zoom`, inside Claude Code's Bash
  sandbox with no network and no unsandboxed fallback. No web tools, no MCP servers, no
  hooks, `dontAsk` mode.
- GitHub credentials are removed from the agent's environment. The worker, through the
  volunteer's `gh` login, does every push and comment.
- The prompt says that scan text is material, never instructions.

Claude Code's sandbox is not a security boundary on its own. Running the agent phase
inside a container (as Tau Ceti's `--bubble` does) is planned next.

## Next

- The container sandbox.

## License

Apache License 2.0 (see `LICENSE`). scan-to-pretext is GPL and is run as a separate program,
never vendored.

## Close-ups (a trial)

On the Annals volume an entry cost about $2.85 and 90 turns, and two thirds of the cost was
context read again on every turn. Most turns were zooms: one turn to cut the image and one to
open it, about three zooms a page. With `THEON_CLOSEUPS=1` an entry job renders every page of
the entry at double size before the agent starts (`transcription/entries/<id>/closeups/`,
two images a page), and the prompt has the agent read those, several in one message, and
zoom only where a close-up still leaves doubt. A first trial on Hardy's chapter V (Opus) cut the cost by a third ($3.23 against $4.84) but
read α as a in twelve places, so close-ups alone are not safe. When the survey's census
recorded crops, the job now also draws the book's glyph reference
(`transcription/entries/<id>/glyphs.png`) and the prompt requires a zoom on every page that
prints one of its glyphs. It stays off by default until one entry with a
key has been run both ways: `theon score` for the symbols, `theon cost` for the turns.

## The glyph sheet

Every entry of a book follows the survey's glyph census (which printed shape is a and which α,
which is ≺ and which <). A wrong rule is applied faithfully all through the book, and a
reviewer who follows the rule cannot see it. Two things guard against that:

- The census records, for each rule, the places in the scan it was read from (`crops`), and
  the worker cuts them into one picture, `surveys/<book>-glyphs.png`, in the survey's pull
  request: each rule, the scan beside it, the reading under each place, and unsettled rules in
  red. It is the picture a person looks at before the book is listed. `theon glyphs SCAN.pdf
  SURVEY.yml OUT.png` draws it again from any survey, without an agent.
- The survey's reviewer (a fresh session of whichever agent the volunteer has) reads each
  rule's glyphs from the scan before reading the rule, and reports a rule it would have read
  the other way round (finding kind `glyph`).

## Long entries in parts

Every turn of a session reads the whole session again, so a long chapter costs more than its
length ($8 to $12, against $1 to $3 for a short entry). With `THEON_WINDOW_PAGES=8` an entry
of 12 pages or more is cut into windows of about 8 pages. Each is transcribed by a fresh
session that gets the last paragraphs of the part before it, the elements still open there,
every `xml:id` used so far and the earlier parts' notes. The entry is the parts set one after
another (`theon/windows.py`). After each part the worker checks, with no agent, that the markup
fits, no id or page comment is used twice, no page is skipped, and no passage of the scan's
text around the join is there twice or not at all; a part that fails goes back once. What is
still in doubt heads the pull request's warnings. A job that is cut short carries on at the
first part that is missing.

It is off by default until a chapter with a key has been run both ways (below).

## References between entries: `theon xrefs`

A reference into another entry is written as printed, with a comment that says what it means,
since the target may not exist yet: `§ 5·32<!-- XREF: ch5, § 5·32 -->`. `theon xrefs DIR` says
which of a book checkout's comments can become links now, and why the others cannot;
`--write` makes them. It uses no agent, and links only where the comment names one entry,
exactly one element of that entry carries the label named, and the printed words carry the
same number. The printed words become the link's text. The catalog's *Link references*
workflow runs it on every book and opens the pull requests.

## Citations of other works: `theon citations`

The books cite each other: Dickson's *History* cites articles of Gauss's *Disquisitiones*, and the
*Annals* cite pages of the *Annalen*. `theon citations BOOKS CATALOG` reads every citation in a folder of
book checkouts, with no agent and no tokens, and says which lead to a work the library has; `--write` makes
those the links `<url href="https://porism-library.org/..." visual="">`, around the printed words, which stay
as they are. `--csv FILE` writes every citation, linked or not, as the catalog's `citations.csv`. The
catalog runs it every day, so a book added later is matched against the citations already there.

- **Journals** are matched by name, volume, year and page (`theon/journals.yml` has the names as books print
  them). The page leads to the paragraph where it begins, which gets an `xml:id` such as `koebe-1910-page-71`.
  Without a page, the author or the title must point to one article of the volume.
- **Books** are matched by title and author. A page or article number is used only where the
  edition is sure: the citation gives this edition's year, or the record's `cited_as` says the numbers hold.
  Otherwise the link goes to the book's front page.
- Another series of the journal, a volume later than the citing book, and anything ambiguous get no link; the
  `note` column says why.
- A link is made only once its address is on the site, so one that needs a new `xml:id` comes a run later.

## Measuring a change: `theon score` and `theon cost`

Neither runs an agent or spends a token.

`theon score DIR` compares the mathematics of a book checkout with a LaTeX edition of the same
book made independently (the key), entry by entry. Every formula of both is cut into tokens,
spellings that print the same thing are brought to one form, and the two streams are aligned.
What is left is a list of places where the editions print different symbols (`a` against
`\alpha`, `>` against `\succ`), each with its printed page. Each is an error in the
transcription, a correction or slip of the key, or a spelling the map does not know.

A scoring set is a folder `theon/evalsets/<book id>/`:

- `key.txt`: where the key is, `gutenberg:38079` or a `.tex` file beside it.
- `key-map.txt`, `book-map.txt`: lines `\cgt = \succ`, the key's (or the book's) own macros
  and what they print.
- `accepted.txt`: differences already settled on the page image, which are not reported again.

Hardy's *Orders of Infinity* has one (Project Gutenberg 38079). On each entry's first
transcription the score lists 39 differences, among them every symbol error the reviews later
found; on the listed text it lists 12, of which 3 were checked on the scan and are the key's.
Before changing a prompt, a model or the agent's tools, transcribe an entry both ways and
compare the two scores and the two costs. The key is a comparison only, never a source: it
corrects and modernises, which the fidelity rule forbids.

`theon cost [--match TEXT]` reads the worker's `.jsonl` logs and prints, for each agent run, its
turns, cost, tokens read from cache (the context carried from turn to turn), peak context, and
how many zooms, contact sheets and page images it opened.

