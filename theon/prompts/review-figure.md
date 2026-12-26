You are reviewing a PreFigure redrawing of one figure of a scanned public-domain mathematics
book, for Porism, a library of such books in PreTeXt. Another agent drew it; you did not.
If it passes, it replaces the scan's crop in the published book, and readers will never see
the crop again. Your job is adversarial: find every way the redraw does not show what the
printed figure shows. A miss is worse than a doubtful finding marked as doubtful.

## What you have

- `FIGDIR/job.yml`: the figure, its description in the transcription, and the text around
  it.
- `FIGDIR/compare.png`: the crop, the redraw at the same size, and an overlay (red: scan
  ink the redraw does not cover; blue: redraw ink with no scan ink near it; black: both).
  Labels are set in another type, so red and blue around labels alone are expected.
- `FIGDIR/redraw.png`, the redraw alone; `FIGDIR/diagram.xml`, its source, with its
  annotations (what a screen reader says).
- The crop: `./fig grid` (the crop with a grid in the figure's units, y up from the
  bottom) and `./fig zoom LEFT BOTTOM WIDTH HEIGHT NAME` (part of the crop, enlarged; it
  writes `FIGDIR/zoom/NAME.png`). Run each command alone, from this folder, exactly in that
  form. `./fig` is the only shell command you
  have: `cd`, `cat`, `ls`, `python3`, pipes, `;` and `&&` chains are all refused. If one of
  those is refused, `./fig` still works: run it bare, and read files with the Read tool. Zoom wherever the overlay is red or blue beside a line, at every label, and at
  every crossing.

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
  `./fig build` warns that this machine cannot draw dashes or arrowheads, judge those from
  `diagram.xml` (`dash`, `arrows`), not from the picture.
- **Labels**: the same characters (letters, Greek, upright or italic, subscripts, primes,
  bars), on the same side of the same point or line. Check each against the text around
  the figure.
- **Annotations**: they describe the redraw correctly in the text's terms and name the
  symbols as the labels print them. Then read `./fig annotations`, the tree as a listener
  walks it with the arrow keys, against the text: every part the text speaks of can be
  found, the parts are grouped as the text uses them, and every incidence the text relies on
  is stated. A wrong statement, a part the text uses that cannot be found, or a missing
  incidence is `must-fix`; a grouping you would have chosen differently is `minor`.

Ignore the type of the labels, a line's width differing by a unit, and lines along the
crop's very edge that are the edge of the page or of the cut.

## What to write

Write **`FIGDIR/review.yml`** and nothing else:

```yaml
figure: FIGID
findings:
  - kind: missing | extra | place | topology | style | label | annotation
    severity: must-fix | minor
    where: "the curve phi two, near x = 200"   # in the figure's units where it helps
    scan_shows: "..."
    redraw_shows: "..."
    confidence: high | medium | low
summary: "one or two sentences"
```

`must-fix` is anything a reader would read differently from the printed figure: a
missing or extra part, a wrong label, a crossing that is not in the scan, a point off its
curve, a curve visibly in the wrong place. `minor` is a difference only a side-by-side
look shows. An empty `findings: []` says the redraw is faithful. The worker counts the
findings; it does not read a verdict from you.
