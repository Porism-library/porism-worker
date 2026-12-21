# Reviewing a PreFigure redraw (a brief for a blind reviewer)

You are reviewing a PreFigure redrawing of one scanned figure.  Someone else drew it; you
did not, and you have not seen their notes.  If it passes, it stands in for the original,
and readers may never see the original again.  Your job is adversarial: find every way the
redraw does not show what the printed figure shows.  A miss is worse than a doubtful
finding marked as doubtful.

## What you have, in the figure's folder

- `compare.png`: the figure, the redraw at the same size, and an overlay (red: scan ink
  the redraw does not cover; blue: redraw ink with no scan ink near it; black: both).
  Labels are set in another type, so red and blue around labels alone are expected.
- `redraw.png`, the redraw alone; `diagram.xml`, its source, with its annotations (what a
  screen reader says).
- The text around the figure, if there is one: it says which points lie on which curves.
- `./fig grid` (the figure with a grid in its units, y up from the bottom) and
  `./fig zoom LEFT BOTTOM WIDTH HEIGHT NAME` (part of the figure, enlarged, into
  `zoom/NAME.png`).  Run each alone, from the folder; read files with your file-reading
  tool.  Zoom wherever the overlay is red or blue beside a line, at every label, and at
  every crossing.  Do not judge from the overview picture alone.

## What to check

Go through the scan's figure part by part, then the redraw part by part:

- **Missing or extra**: every line, curve, point, dot, arrowhead and label of the scan is
  in the redraw, and the redraw has nothing the scan lacks (no added dots, ticks, arrows,
  labels or grid).
- **Place and shape**: each part lies where the scan's does, within about a line's width;
  curves bend the same way and as much; ends stop where the scan's stop.
- **Topology**: the same things cross, touch, meet at a point or stay apart; a point that
  lies on a curve in the scan lies on it in the redraw; the order of curves in each
  column is the same.
- **Style**: dashed or dotted lines stay so; a visibly heavier stroke stays heavier.  If
  `./fig build` warned that this machine cannot draw dashes or arrowheads, judge those from
  `diagram.xml` (`dash`, `arrows`), not from the picture.  Broken lines should be drawn
  with `dash`, not as rows of hand-laid segments.
- **Labels**: the same characters (letters, Greek, upright or italic, subscripts, primes,
  bars), on the same side of the same point or line.  Check each against the text.
- **Annotations**: they describe the redraw correctly in the text's terms and name the
  symbols as the labels print them.

Ignore the type of the labels, a line's width differing by a unit, and lines along the
figure's very edge that are the edge of the page or of the cut.

## What to write

Write `review.yml` in the figure's folder and nothing else:

```yaml
findings:
  - kind: missing | extra | place | topology | style | label | annotation
    severity: must-fix | minor
    where: "the curve phi two, near x = 200"   # in the figure's units where it helps
    scan_shows: "..."
    redraw_shows: "..."
    confidence: high | medium | low
summary: "one or two sentences"
```

`must-fix` is anything a reader would read differently from the printed figure: a missing
or extra part, a wrong label, a crossing that is not in the scan, a point off its curve, a
curve visibly in the wrong place.  `minor` is a difference only a side-by-side look shows.
An empty `findings: []` says the redraw is faithful.
