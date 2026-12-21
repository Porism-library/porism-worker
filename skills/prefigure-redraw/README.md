# prefigure-redraw

An agent skill that redraws a scanned or raster line drawing as a
[PreFigure](https://prefigure.org) diagram. The diagram lays exactly over the original and
carries annotations for screen readers. It was written for [Porism](https://porism-library.github.io/porism-catalog/),
which redraws the figures of public-domain mathematics books, but it works for any figure:
a crop of a scanned page, a diagram from an old paper, a PNG of a construction.

The skill has two parts:

- `SKILL.md`: what the agent reads. It covers the coordinates, how to measure a one-colour
  drawing, the PreFigure elements to use, annotations, a blind review with correction rounds,
  and what not to do.
- `scripts/fig.py`: the `./fig` tool the agent works with. `grid` draws the figure with a
  coordinate grid. `sample` lists the dark runs down each column or row, which tells the
  curves of a one-colour drawing apart. `zoom` enlarges a detail. `build` builds the diagram
  with PreFigure and writes an overlay of the redraw on the original (red: original only,
  blue: redraw only), with a match score.

`references/review.md` is the brief for a second agent that reviews a redraw blind.

## Install

**The skill.** Copy or symlink this folder into your agent's skills folder:

```sh
git clone https://github.com/porism-library/porism-worker
mkdir -p ~/.claude/skills
ln -s "$PWD/porism-worker/skills/prefigure-redraw" ~/.claude/skills/prefigure-redraw
```

That makes it available in Claude Code in every project. Use `.claude/skills/` inside one
project to keep it local to that project. For Codex, put it in `~/.codex/skills/` (or point
the agent at `SKILL.md` in your prompt).

**What `./fig` needs:**

| | macOS (Homebrew) | Debian / Ubuntu |
|---|---|---|
| Python 3.10+ with NumPy, Pillow, PyMuPDF and PreFigure | `pip install numpy pillow pymupdf prefig` | same |
| Node.js, for PreFigure's labels (then run `prefig init` once) | `brew install node` | `apt install nodejs npm` |
| librsvg, to draw the redraw with its dashes and arrowheads | `brew install librsvg` | `apt install librsvg2-bin` |

PyMuPDF is needed only for PDF figures. Without librsvg (or `pip install resvg-py`) the tool
falls back to MuPDF, which draws dashed lines solid and drops arrowheads. Agents then waste
rounds "fixing" lines that are right, so install it. `./fig check` lists what is missing.
The tool was tested with PreFigure 0.8.0.

## Use

Crop the figure first, as a PDF page or an image. The redraw covers the whole source. Then
ask your agent, for example:

> Redraw `figs/fig3.png` in PreFigure. The text around it says P, Q and R lie on the circle
> and PQ is a diameter.

The agent sets up a folder for the figure. You can also do this yourself:

```sh
python3 ~/.claude/skills/prefigure-redraw/scripts/fig.py init figs/fig3.png figs/fig3-redraw
cd figs/fig3-redraw && ./fig check
```

The agent measures with `./fig grid`, `sample` and `zoom`, writes `diagram.xml`, and builds
with `./fig build` until the overlay is clean. Options for `init`:

- `--page N`: the page of a PDF (default 1).
- `--dpi D`: for a PDF, one unit is a pixel at D dpi (default 300).
- `--scale K`: for an image, one unit is K pixels (default 1). Use it for a large photo.
- `--ink G`: the grey level (0 to 255) below which the figure's pixels count as ink (default
  210). The default keeps the pale grey construction lines of old engravings. Lower it for a
  dark or blotchy page.
- `--label L`: the diagram's label (default: from the file name).

What you get in the figure's folder:

- `diagram.xml`: the `<diagram>`.
- `build/figure.xml`: the same diagram in the `<prefigure>` element that PreTeXt reads. Put
  it inside an `<image>`.
- `build/output/figure.svg`: the drawing.
- `compare.png`: original, redraw and overlay side by side.
- `notes.md`: what the agent measured and could not settle.
- `review.yml`, if a reviewer ran.

For a PDF or tactile output, run `prefig build -f pdf figure.xml` in `build/`.

## Lessons from Porism's runs

The skill already encodes these. They are listed here for anyone adapting it.

- **Render the redraw with librsvg.** MuPDF ignores SVG dashes and markers. Reviewers then
  flagged every dashed line as solid, and drawers rebuilt dashes as rows of short segments.
- **Count pale grey as ink.** Engraved construction lines are often grey 160 to 210. With a
  threshold of 140 they vanished from `sample` and showed up as "extra" in the overlay.
- **Run `./fig` bare.** In a sandbox that allows only `Bash(./fig *)`, one refused
  `cd … && cat …` chain led an agent to conclude that it had no shell at all. It then reviewed
  from the overview picture without zooming.
- **Review blind, up to two correction rounds.** A reviewer that has not seen the drawer's
  notes finds real errors. A dense figure went from 4 must-fix findings to 2 in one round. Each
  fresh reviewer also finds something new, so after two rounds a hand fix is cheaper.
- **Start from a given diagram.** For a near miss, fix `diagram.xml` by hand, then build and
  review it. Do not redraw from scratch. In Porism's costs, a dense first drawing ran about
  $4 to $5, a correction round about $2.50, and a review of a hand fix about $1.30.

## Licence

Apache-2.0, as the rest of this repository.
