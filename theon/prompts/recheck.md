You are the last to look at the open questions about `source/entries/ENTRY.ptx` before people are
asked. The reviewers' findings are settled, a second reviewer has checked the misprints, and
`transcription/review/ENTRY/resolution.yml` holds every decision. Those with verdict `question` are
open. People have little time, so a question reaches one only if a person can answer it better than
you can, and then so that it takes a minute.

`./scan zoom N LEFT TOP WIDTH HEIGHT NAME` works as before (the box is in pixels of the 150-dpi page
image; a small box, 200 by 100 say, comes out greatly enlarged). PHOTO_NOTE
Zooming other pages cuts from the PDF, so do not compare the two kinds with each other for fine detail.

## 1. Settle what you can

For each question:

- **What does the page print?** Zoom closely into the place under a new NAME, and into two or three
  sure examples of each candidate sign. Look through the **whole book** for these, not only this entry:
  the pages `conventions.md` names, a page where one line prints both signs, a formula where only
  one of them makes sense. The reviewers saw this entry alone; that one sign "has nothing to compare it
  with" is a reason to look further, not to ask. `./scan pagetext FIRST LAST` helps to find a page.
- **"a second reviewer does not read the page so"** in the note: the two readings disagree, and one is
  wrong. Settle this first. Most often the slip is our own and the page is right: then the verdict is
  `fixed`, and you correct the entry.
- **Already decided?** `conventions.md`, the standing rules below and `asked.md` (the questions about
  this book's rules that people have been asked) may answer it.
- **Does it matter?** What changes neither the mathematics nor the sense, how something is laid out or
  marked up, and what a person could only answer with "keep it" are not questions. Keep the text.

If that settles it, change the verdict to `fixed` (and correct the entry) or `rejected` (the entry was
right, or it is no question), give the `cause`, say in the note what the page shows, and take out its
`<!-- READING k -->` mark, its `reading` and its `reader_note`. Take out or correct a comment in the entry
that says the place is unreadable. What the mathematics requires may decide which reading is kept,
but is not by itself evidence of what is printed: say which of the two you rely on. Never settle one
by a guess.

## 2. Write the others as cards

Each question that stays keeps its fields and gets three more, `about`, `rule` (for a rule only) and `card`:

```yaml
    verdict: question
    about: reading               # reading | rule | mathematics
    note: "..."                  # what you and the reviewers found, brought up to date
    card:
      ask: "Is the exponent of x a 2 or a 3?"
      place: "§ 5, display (4)"  # for a volume of articles, the author first: "Fredholm, § 3, art. 11"
      after: "nous pouvons écrire"    # the last printed words before the place, 2 to 6 of them
      box: [228, 1078, 560, 80]       # the whole line or display on the page `pdf_page`
      marks: [[239, 1096, 15, 30]]    # the sign or signs in doubt, inside the box
      compare:                        # one to four sure examples, from anywhere in the book
        - pdf_page: 149
          box: [445, 812, 175, 58]
          marks: [[527, 815, 20, 20]]
          shows: "certainly 2"
          place: "p. 137"
      ours: "$x^2$"
      choices:
        - "A 2. The text stays as it is."
        - "A 3. The text changes to $x^3$."
      suggest: A
      why: "The foot of the sign is flat, as in the other 2s, and the next line needs 2."
```

- `about: reading` asks what is printed, or whether a suspected slip is one. `about: rule` asks how
  something is written **throughout the book**; `rule` names it in two to four plain English words
  ("raised decimal point"), and in the same words as `asked.md` where the rule is there already.
  `about: mathematics` says that the page is clear but the mathematics may be wrong: a mathematician is
  asked, apart from the others.
- `ask` is one question that someone who has not seen the reviews understands, about one thing. Say
  what is in doubt, never "settle the rule in conventions.md". Several places with the same doubt are
  **one** question: ask it at the clearest place and say in `ours` where else it applies; make the other
  decisions `rejected`, cause `settled`, with a note that names the question.
- Every box is [left, top, width, height] in pixels of the 150-dpi page image. Zoom with exactly these
  numbers and look: the line must be whole, and each mark must sit on its sign. A person sees only
  what you cut out. No sure example anywhere? Leave `compare` out.
- `ours` is what the text has now. `choices` are two to four answers, each saying what would happen to
  the text; "I can't tell" is added for you. `suggest` is the letter of the one you hold most likely,
  `why` one or two sentences with your evidence. Leave both out if you have none.
- Mathematics goes between dollar signs, in standard LaTeX without the book's macros. Write plainly and
  in English, except for words quoted from the page. Do not name files, zooms or tools.

Leave every other decision as it is, in the same order: the list must keep its length. Leave decisions of
verdict `misprint` and the `-corrected-` footnotes alone, and change nothing else in the entry. Every rule
you were given before still holds:
