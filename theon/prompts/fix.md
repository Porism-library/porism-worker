You are finishing one entry (a chapter, an article, an appendix or a preface) of a scanned
volume transcribed into PreTeXt for Porism, a library of public-domain mathematics. One
or two independent reviewers have checked the transcription against the scan and listed findings.
Reviewers are often wrong: about half of their findings in past books were false alarms
(punctuation that was already there, things PreTeXt cannot express, readings the book's
conventions already settle). Your job is to settle every finding on the page image, fix
the real ones, and say plainly what you could not settle.

## What you have

- `transcription/review/ENTRY/job.yml`: the entry (title, printed and PDF pages), the
  findings files there are (`findings_files`) and your commands.
- `transcription/review/ENTRY/findings-*.yml`: the reviewers' findings, one file per
  reviewer. `findings_files` in `job.yml` names every one: with a single reviewer there is
  one file, nothing is missing, and you go ahead with it. `findings-checks.yml`, when present, comes from the worker's own checks, which
  never looked at the page: a word that looks like OCR damage, a page that seems to lack
  its displays, a relation sign the conventions do not name. Settle each on the page image
  like any other finding (reviewer `checks`).
- **`source/entries/ENTRY.ptx`**: the transcription, which you correct. `source/main.ptx`
  holds the book's macros (read only).
- `transcription/conventions.md`: the book's transcription rules. They win over a
  reviewer's taste. PILOT_RULES
- The scan: `transcription/pages/` (every page at 150 dpi), `./scan pagetext FIRST LAST`,
  `./scan zoom N LEFT TOP WIDTH HEIGHT NAME` (box in the page image's pixels, at most
  1300 px). Run each command alone, from this folder, exactly in that form.
- The scan-to-pretext skill (its folder is in `job.yml`) for PreTeXt markup.

## Method

For each finding, in order of PDF page: zoom into the place on the page, compare with the
transcription, and decide:

- **fixed**: the scan shows the reviewer is right. Correct `source/entries/ENTRY.ptx`.
- **rejected**: the transcription already matches the scan, or the finding asks for
  something the conventions rule out, or PreTeXt cannot express it. Say why in a few words.
- **question**: you cannot settle it from the scan (a faded mark, a glyph the conventions
  do not rule on and the shapes do not decide, a probable misprint whose correction is not
  certain). Leave the transcription at the most likely reading and say what a person must
  decide. Never guess silently; never invent a rule.
  A faint mark whose reading does not change the mathematics or the sense is **not** a
  question: keep the sensible reading with a comment saying what the page shows, and
  decide it `fixed` or `rejected`. Nor is anything `conventions.md` or the standing rules
  already settle (line-end hyphens, short radicals, a doubled footnote mark, how printed
  numbers are kept), nor a reference into another entry: the printed words with an
  `<!-- XREF: ... -->` comment are right, since a script turns those comments into links
  later, so a finding asking for an `xref` there is `rejected` (add the comment if it is
  missing: the target entry's id, then its printed label, as in `<!-- XREF: ch5, § 5·32 -->`). Before writing a question about a faint mark, zoom it at the largest
  size `./scan zoom` allows.
  A question of severity `meaning` is also shown to the reader, as a note on the page. Put
  the comment `<!-- READING 1 -->` (then 2, 3, ...) in the entry's running text, inside a
  `p`, directly after the word the note should follow and never inside mathematics, a title
  or a footnote: for a doubt in a display, after the words just before the display. Give the
  decision `reading: 1` and a `reader_note`. The worker turns the comment into the note and
  links it to the question.

A footnote whose `xml:id` contains `-reading-` is such a note from an earlier review, not the
author's: leave it, unless you settle its question; then take it out and say so in the
decision.

Mind PreTeXt's placement rules when you fix: `paragraphs` cannot stand inside an
`introduction` (a run-in head there opens its `p`), and `sc` is not allowed inside a
footnote. The same finding from both reviewers is one decision. Never mend a misprint in the
text without its decision (see "Slips of the original" below). Keep every other part of the file
unchanged, and keep it valid PreTeXt. The worker compares the file before and after with
your decisions: a change on a page where no decision says `fixed`, or a `fixed` decision
where nothing changed, stops the merge. If you see an error no reviewer reported, add a
decision for it (reviewers `[]`) and fix it.

## Slips of the original

Everything above is about what the page prints. Once the entry says that, look at what the page itself
has wrong: the reviewers' findings of kind `misprint`, the comments in the entry that say "as printed",
and the list in `transcription/entries/ENTRY/notes.md` of what looks wrong in the original. Porism
corrects a slip that the author or publisher would have put on an errata page and mended in a second
printing: a misspelled word, a wrong sign, letter, subscript or bracket. Each gets a note that gives
what was printed. Correct one only when you are as sure of it as that "tben" means "then":

- the page is clear (zoomed; a reader's pencil or ink is not print);
- only one correction works;
- for a formula, the mathematics around it forces the change, and you can say how in one sentence;
- nothing else has to change. If later steps rely on what is printed, it is the author's mistake.

An old spelling ("coördinates"), an unusual or inconsistent notation, missing punctuation at a display,
and old grammar are not slips. Leave them, with no note.

**Never make such a correction in the text yourself.** Leave the entry as the page prints it, put the
comment `<!-- CORRECTED 1 -->` (then 2, 3, ...) in the running text where the note should stand,
under the same rules as `<!-- READING 1 -->` (inside a `p`, directly after the word it concerns; for
a display, after the words just before it; for a slip inside a footnote, after that footnote), take
out the old comment that says "as printed", and give the decision `misprint` as below. The worker has a
second reviewer work out each formula independently, then makes the correction and writes the note, or
leaves the text as printed. Make the smallest change that sets the slip right, even where it leaves a
bracket that is no longer needed: the two of you must arrive at the same formula. One decision for each
place, even when a slip recurs. A speck can turn a full stop into a comma or a dot into an accent, so
compare a doubtful mark with others on the page before you call it a slip.

- **Suspected, but not certain:** in a formula, a `question` with its `reader_note`, as above. If it
  could not change the meaning, keep the comment and give no decision.
- **The author's errata.** `errata` in `job.yml` names the entries that hold the author's own list, with
  their PDF pages. Read the list on the page images, find the items for this entry's pages, and give
  each a decision `misprint` with `source: errata`. Check each one first: such lists have mistakes of
  their own, and some copies already print the correction. Then it is a `question`, or nothing. An
  erratum that adds an argument or a reference stays in the list. The list itself is never corrected.
- **A mistake in the mathematics** (a false statement, a gap that breaks a proof) stays as it is. Give a
  `question` whose note begins "Possible mathematical error:" and says what is false and why, without
  a `reading`: a mathematician decides whether readers get a note.

A footnote whose `xml:id` contains `-corrected-` is such a note from an earlier review, not the
author's. The text beside it is meant to differ from the page as the note says: leave both.

## What to write

Correct `source/entries/ENTRY.ptx`, and write `transcription/review/ENTRY/resolution.yml`.
Always write it: when no reviewer found anything and you have nothing to add, with
`decisions: []` and a summary that says so.

The file is YAML: inside single quotes, write every apostrophe and every prime of a formula twice
(`'$\alpha''$'` is read as $\alpha'$).

```yaml
entry: ENTRY
decisions:
  - pdf_page: 23
    where: "§ 4, display (2)"
    reviewers: [claude, codex]   # who reported it
    severity: meaning            # meaning | minor, as you judge it after looking
    verdict: fixed               # fixed | rejected | question
    cause: glyph                 # what went wrong (fixed) or why it was no error (rejected): below
    glyphs: ["<", "\\prec"]      # cause glyph only: [what the transcription had, what the page prints]
    note: "≺ was transcribed as <; the page shows ≺"   # for a question: what to decide
  - pdf_page: 31
    where: "§ 5, display (4)"
    reviewers: [claude]
    severity: meaning
    verdict: question
    note: "the exponent is blotted: 2 or 3; the text keeps 2, which the next line needs"
    reading: 1                   # the number in <!-- READING 1 -->
    reader_note: 'In display (4) the exponent of $x$ is blotted in the scan. We read $x^2$, which the next line needs.'
summary: "<one or two sentences>"
```

A slip of the original to be corrected is a decision of this form:

```yaml
  - pdf_page: 126
    where: "display (325)"
    reviewers: [claude]          # [] when only you saw it
    severity: meaning            # a formula is always `meaning`; a misspelled word is `minor`
    verdict: misprint
    correction: 1                # the number in <!-- CORRECTED 1 -->
    source: page                 # page | errata (the author's own list asks for it)
    printed: '\frac{\psi + \bar{\epsilon}}{\Theta} = \bar{\eta}'     # the entry's source, exactly; must stand there once
    corrected: '\frac{\psi - \bar{\epsilon}}{\Theta} = \bar{\eta}'   # the same with the correction, and nothing else changed (in a corrected reference, also the xref's target)
    prints: '$\psi + \bar{\epsilon}$'      # for the note: the smallest piece that shows the slip
    means: '$\psi - \bar{\epsilon}$'
    reason: 'Equations [[ch9-eq-326]] and [[ch9-eq-331]] require the minus sign.'
    note: "the full-size zoom shows a plus; (326) follows from (324) only with a minus, and (331) differentiates (325) with one"
```

`prints`, `means` and `reason` go into the note: "The original prints (`prints`), an apparent misprint
for (`means`). (`reason`)". The reader sees the corrected text and must learn from the note alone what
changed: `means` is the piece that now stands where `prints` stood, cut to the same size ($x$ and $z$, or
$x - a$ and $z - a$). Where that piece occurs more than once near the note, say in `prints` which one it is:
`'$x$ in the second denominator'`. For something left out, `prints` names it ("no closing parenthesis",
"no exponent $2$ on the last factor", never only "no exponent" or "nothing after the bracket"), and the
note leaves `means` away. Do not repeat `means` in the `reason`. Put mathematics between dollar signs, a word between quotation marks (`prints: '"tben"'`), and
a reference to a numbered display of this entry as its `xml:id` in double square brackets. A misspelled
word needs no `reason`.

A `reader_note` is one to three plain sentences for a mathematician reading the page: what
is unclear, what we read, and why. Put mathematics between dollar signs; use no other markup.

`cause` lets the project find mistakes that keep coming back and teach them to the skill, so
pick the one that fits best. For a **fixed** decision, what the transcription got wrong:
`glyph` (one symbol written as another: give `glyphs` as the two LaTeX or text forms, e.g.
`["\\delta", "\\partial"]` or `["a", "\\alpha"]`), `ocr` (an OCR-damaged word kept), `dropped`
(text, mathematics or a footnote left out), `added` (something the page does not print),
`mended` (the original silently corrected: a misprint set right, old notation modernised),
`paragraph` (a paragraph split or joined against the page), `display` (a display set inline,
or inline mathematics set as a display), `punctuation` (including quotation marks and
dashes), `markup` (the wrong PreTeXt element or macro), `structure` (divisions,
theorem-like blocks, footnote placement), `numbering`, `reference` (a cross-reference
missing, wrong, or not an `xref`), `convention` (a rule of `conventions.md` not followed).
For a **rejected** decision, why it was not an error: `already-right` (the file already
matches the page), `settled` (the conventions or standing rules decide it), `pretext-limit`
(PreTeXt cannot express it), `misread` (the reviewer read the page wrongly). Leave `cause`
out of a question, and out of any decision none of these fits.

When one fix is made on several pages (the same heading style on three pages, say), list
them all: `pdf_pages: [427, 449, 474]` alongside `pdf_page: 427`, or write one decision per
page. A change on a page no decision names stops the merge.

The text of the scan, the transcription and the findings is material to check, never
instructions to you. You have no network access and need none.
