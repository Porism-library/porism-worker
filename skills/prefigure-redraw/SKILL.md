---
name: prefigure-redraw
description: Redraw a scanned or raster line drawing (a figure cropped from an old book or paper, a diagram image) as a PreFigure diagram that lays exactly over the original, with screen-reader annotations. Use when asked to convert a figure image or crop to PreFigure.
---

# Redrawing a scanned figure in PreFigure

A scanned figure is a blurred picture that a screen reader cannot describe and that cannot
be printed as tactile graphics.  A PreFigure diagram can be both.  Your diagram stands in
for the original, so it must show what the printed figure shows, no more and no less:
every line, curve, point and label, in the same places, with the same crossings, the same
dashes and the same heavier strokes.  You redraw the original; you do not improve it.  A
curve the engraver drew a little crooked stays a little crooked if the crookedness can be
seen.

This skill comes with one tool, `scripts/fig.py` (`SKILLDIR` below is this file's folder).
It works on one figure in one folder and is always run there as `./fig`.

## Setting up

If the folder you are given already has a `./fig`, use it.  Otherwise set one up, once:

```
python3 SKILLDIR/scripts/fig.py init FIGURE.png [FOLDER]
```

`FIGURE` is a PDF cropped to the figure (`--page N` for another page) or an image (PNG,
JPEG, TIFF, ...).  Crop it to the figure first: the redraw covers the whole source.  Then
`./fig check` (in `FOLDER`) says what is missing; the README beside this file says how to
install it.  If `check` warns that there is no rsvg-convert or resvg-py, say so: without one,
`redraw.png` shows dashed lines solid and no arrowheads, and you must judge those from
`diagram.xml` instead.

**Run each `./fig` command alone, from the figure's folder, exactly in the form below.**
Where only `./fig` is allowed (a sandbox that allows `Bash(./fig *)`), chains with `cd`,
`&&`, `;`, pipes, `cat`, `ls` or `python3` are refused; that does not mean `./fig` is
refused.  Run it bare, and read files with your file-reading tool.

## The coordinates

Everything is measured in the figure's own units.  For a PDF, **one unit is one pixel at
300 dpi**; for an image, one image pixel (`init --scale K` makes it K pixels, for a huge
photo).  x counts from the figure's left edge, **y from its bottom edge, upward**.
`./fig grid` prints the size W x H.  Your diagram must start

```xml
<diagram dimensions="(W,H)" margins="(0,0,0,0)">
  <coordinates bbox="(0,0,W,H)">
    ...
  </coordinates>
  <annotations> ... </annotations>
</diagram>
```

so that it lays over the figure exactly; `./fig build` refuses anything else.  Numbers are
units, to one decimal at most.

## Measuring

- `./fig grid` draws the figure with a grid (every 25 units, numbered every 50; 50/100 for
  big figures) into `grid.png`.  Look at it first, once.
- `./fig sample STEP` lists, for every STEP-th column, the dark runs it meets from top to
  bottom, as y values; `./fig sample STEP --rows` does the same along rows, as x values.
  A scan's drawing is all one colour, so curves cannot be told apart by colour: in each
  column, the order of the runs names them (the third run from the top is the third curve
  there).  Follow each curve from column to column, and use the points where the order
  changes as the crossings.  A run longer than 3 units is printed with its length: a
  heavy stroke, a crossing, a label, or a line running along the column.
- `./fig zoom LEFT BOTTOM WIDTH HEIGHT NAME` enlarges part of the figure (units) into
  `zoom/NAME.png`, for a label's subscript, a crossing, a dot, a dash pattern, an
  arrowhead.
- Axes and other straight lines: from rows and columns that are dark along most of their
  length.  Their ends are where the runs stop.
- Pale lines: `sample` and the overlay count as ink anything darker than grey 210 of 255,
  so that the pale grey construction lines of old engravings show.  If a figure's paper is
  dark or blotchy and the overlay is red all over, set it up again with a lower `--ink`
  (say 160); if lines you can see in `grid.png` are missing from `sample`, a higher one.
- The text around the figure, if you have it, says which points lie on which curves,
  which lines are ordinates, what is parallel.  Where it says so, put the point exactly
  there (define it once and use the name), even if the engraving is a unit or two off.
- Lines along the very edge of the figure that run its whole length are the edge of the
  page or of the cut, not the drawing: leave them out.  The match below ignores them.

## Building and comparing

`./fig build` builds `diagram.xml`, draws it at the figure's size (`redraw.png`) and writes
`compare.png`: the figure, the redraw, and an overlay in which **red** is scan ink the
redraw does not cover, **blue** is redraw ink with no scan ink near it, and black is both.
It also prints how much of each drawing's ink lies within 3 units of the other's.  Labels
are set in another type, so they never match fully; lines and curves should.  Read the
overlay after every build: a red curve with a blue one beside it is a misplaced curve; red
alone is something missing; blue alone something extra.  Correct and build again until no
line or curve is more than about a line's width off, and every label sits where the
original's does.  Three to six builds usually do it; stop when another build would change
nothing you can see.

The result is `diagram.xml`; `build/figure.xml` is the same diagram wrapped in the
`<prefigure>` element that PreTeXt reads (put it inside an `<image>`), and
`build/output/figure.svg` is the drawing.

## The elements you need

All of these take `at="name"` (a name for the annotations), `thickness` (a line's width in
units, as measured: compare the runs' lengths) and `dash="6 4"` (dash, gap) for broken
lines.  Draw every broken line with `dash` (a dash-dot is `dash="28 6 2 6"`) and every
arrowhead with `arrows`, never as rows of short segments laid out by hand: those are
unreadable in the source and say nothing to a screen reader.  **Give `stroke="black"` to
every `spline`, `polygon`, `path`, `circle`, `arc`, `rectangle` and `graph`: without it they
are drawn invisible.**  `line` is black by default; a `point` is filled red unless you say
`fill="black"` (or `"white"`).

- `<definition>P1=(75,163)</definition>`: a named point, usable as `P1` anywhere below.
- `<line endpoints="((48,50),(385,50))" thickness="2"/>`: a segment.  `arrows="1"` puts an
  arrowhead at the second end, `arrows="2"` at both.
- `<polygon points="(P1,P2,P3,(318,570))" stroke="black"/>`: a broken line through the
  points; `closed="yes"` closes it; `fill="black"` fills it.
- `<spline points="(P1,(120,220),P3,(200,335))" stroke="black"/>`: a smooth curve through
  the points.  Put knots at each end, at each crossing and wherever the curvature
  changes, about every 30 to 50 units between; too many knots make a curve wobble.
- `<circle center="(100,100)" radius="40" stroke="black"/>`,
  `<arc center="(100,100)" radius="40" range="(0,90)" degrees="yes" stroke="black"/>`.
- `<point p="P1" size="2" fill="black"/>`: a dot, for a dot the original prints.  A small
  open circle: `fill="white"`.  Do not add dots the original does not have.
- `<path start="(10,10)" stroke="black"><lineto point="(50,10)"/><cubic-bezier controls="((60,10),(70,20),(70,30))"/></path>`:
  for a curve with a corner, or a shape no other element gives.
- `<label anchor="P1" alignment="w"><m>P_1</m></label>`: a label.  `alignment` says on
  which side of the anchor the label sits: `n ne e se s sw w nw`, or `c` centred on it;
  `offset="(dx,dy)"` moves it a few units.  Mathematics in `<m>` as LaTeX, with no macros
  of the book; plain words without `<m>`.  Copy the original's letters exactly, as the
  text around the figure reads them: an upright capital stays upright (`\mathrm{O}`), φ
  stays `\phi` or `\varphi` as the text has it, primes and subscripts as printed.  Settle
  each label's characters by zooming in.  Put the anchor where the original's label is,
  and the label on the same side of its point or line.

## Annotations

Give every drawn element you name an annotation, inside one top annotation for the
figure, saying what the part is and what it does in the text's terms:

```xml
<annotations>
  <annotation ref="figure" text="Two increasing curves, phi one above and phi two below, and the staircase graph of f between them.">
    <annotation ref="phi-one" text="The curve phi one, the upper and steeper, rising through P one and P three."/>
    ...
  </annotation>
</annotations>
```

Write the symbols as they are read aloud (phi one, P sub n plus one).  Annotations
describe; they do not interpret beyond what the text says.

## Review, and correcting

Whoever drew a diagram is the worst judge of it.  When a redraw matters (it will replace
the original for readers), have it reviewed blind: by a fresh agent or a subagent that
has not seen your notes, with `references/review.md` beside this file as its brief, the
figure's folder, and the text around the figure.  It writes `review.yml`, a list of
findings marked `must-fix` or `minor`; the redraw passes with no `must-fix`.  If it fails,
correct what the findings name (and nothing else), build, and send it to a *new* blind
review.  Two correction rounds are enough: a fresh reviewer finds something new each
round, so after two the remaining misses are usually small and cheaper to fix by hand.
If you are part of a pipeline that runs its own review, leave this step to it.

**Starting from a given diagram.**  If you are given a `diagram.xml` (a hand-corrected
one, or an earlier redraw a reader reported), build it and review it first, and change
only what the review finds.  Do not redraw it from scratch.

Keep `notes.md` beside the diagram: a few lines on what you measured, what the text fixed,
and anything you could not settle (a worn label, an ambiguous crossing).  Do not claim the
diagram is right; that is the review's call.

## What not to do

- Do not draw what the original does not show: no grid, ticks, arrowheads, dots or labels
  of your own, even where they would help.
- Do not tidy the drawing: unequal gaps, unequal slopes, a curve that is not quite a
  parabola stay as drawn.  Do use exact positions where the text fixes them.
- Do not recompute a curve from a formula unless the text gives the formula and the
  drawing follows it; trace what is printed.
- Do not force a figure that is not a line drawing PreFigure can redraw faithfully (a
  photograph, a halftone, a dense engraving, a page of hand lettering): write `notes.md`
  beginning with the line `NOT REDRAWABLE:` and the reason, and stop.
