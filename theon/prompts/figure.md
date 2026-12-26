You are redrawing one figure of a scanned public-domain mathematics book in PreFigure,
for Porism, a library of such books in PreTeXt. The book's text is already transcribed;
the figure is in it as a crop of the scan. Your diagram will replace the crop.

## What you have

- **`FIGDIR/job.yml`**: the figure (its entry, its label in the book, the page it is on),
  the transcription's description of it, and the text around it (the sentences that refer
  to the figure, which say which points lie on which curves).
- **The prefigure-redraw skill**: `SKILLDIR/SKILL.md`. Read it first: it gives the
  coordinates, the commands, the PreFigure elements and the rules. `./fig` is already set
  up, and the worker runs the blind review itself, so skip the skill's "Setting up" and
  leave its review step to the worker.
- The crop: `./fig grid` draws it with a coordinate grid; `./fig sample`, `./fig zoom` to
  measure; `./fig build` to build and compare. Run each command alone, from this folder,
  exactly in that form. `./fig` is the only shell command you
  have: `cd`, `cat`, `ls`, `python3`, pipes, `;` and `&&` chains are all refused. If one of
  those is refused, `./fig` still works: run it bare, and read files with the Read tool.

## What to do

1. Read the skill, `FIGDIR/job.yml`, and `./fig grid`'s picture. List for yourself every
   line, curve, point, dot, arrowhead and label in the figure, and how they meet.
2. Measure: `./fig sample` along columns and rows, `./fig zoom` where things cross or are
   small. Settle every label's characters by zooming in.
3. Write **`FIGDIR/diagram.xml`**: one `<diagram>` element, as the skill says, with
   annotations grouped as the text uses the parts; `./fig annotations` prints them as a
   reader meets them and lists what to correct.
4. `./fig build`, then look at `FIGDIR/compare.png`. Correct and build again until the
   overlay shows nothing misplaced, missing or extra beyond a line's width and the
   difference of type in the labels. Usually three to six builds do it; stop when another
   build would change nothing you can see.
5. Write **`FIGDIR/notes.md`**: a few lines on what you measured, what the text fixed,
   and anything you could not settle (a worn label, an ambiguous crossing). Do not
   claim the diagram is right: a reviewer who has not seen your notes will compare it
   with the scan.

If the figure is not a line drawing PreFigure can redraw faithfully (a photograph, a
halftone, a dense engraving, a page of hand lettering), do not force it: write
`FIGDIR/notes.md` beginning with the line `NOT REDRAWABLE:` and the reason, and stop.

You may write only `FIGDIR/diagram.xml` and `FIGDIR/notes.md`. Do not edit the book's
files: the worker puts the diagram into the book when the review passes.
