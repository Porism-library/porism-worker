"""The agent's command for redrawing one figure: `./fig ...` (see theon/jobs/figures.py).

    ./fig grid                       the crop with a coordinate grid: transcription/figures/F/grid.png
    ./fig sample [STEP] [--rows]     the dark runs met by every STEP-th column (or row), top to bottom
    ./fig zoom LEFT BOTTOM WIDTH HEIGHT NAME   part of the crop, enlarged: zoom/NAME.png
    ./fig build                      build diagram.xml with PreFigure and compare it with the crop

All positions are in the figure's own units: one unit is one pixel of the crop at 300 dpi,
x from the crop's left edge, y from its bottom edge (upward, as PreFigure counts).  A
diagram with dimensions="(W,H)", margins="(0,0,0,0)" and coordinates bbox="(0,0,W,H)"
(W and H as `./fig grid` prints them) lays over the crop exactly, so `build` can compare
the two pixel by pixel.

Settings come from a JSON file (first argument): {"dir": folder of the figure's files,
"crop": the crop's PDF, "label": the diagram's label, "prefig": the prefig program}.
Standard library, PyMuPDF, NumPy and Pillow, as the skill's Python has them.  The redraw is
drawn with rsvg-convert (librsvg: what PreFigure itself uses for PDFs), or resvg-py if that is
installed; MuPDF, the last resort, leaves out dashes and arrowheads, and `build` says so.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

UNIT_DPI = 300          # one unit = one crop pixel at this resolution
SHOW = 2                # pictures for the agent are drawn at SHOW pixels per unit
MAX_SIDE = 1600         # the largest picture side the agent is given
INK = 140               # grey level below which a pixel of the redraw is ink
SCAN_INK = 210          # ... and of the scan.  Old construction lines are often pale grey (160-210):
                        # at 140 they vanished from `sample` and the overlay (Emch 1912, Annals 14)
NEAR = 3                # units: ink within this distance counts as matched


def load(settings: str) -> dict:
    s = json.loads(Path(settings).read_text())
    s["dir"] = Path(s["dir"])
    return s


def render_crop(crop: str, scale: float):
    """The crop's first page as a greyscale NumPy array, `scale` pixels per unit."""
    import numpy as np
    import pymupdf
    page = pymupdf.open(crop)[0]
    z = UNIT_DPI / 72 * scale
    pix = page.get_pixmap(matrix=pymupdf.Matrix(z, z), colorspace=pymupdf.csGRAY, alpha=False)
    return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()


def size_units(crop: str) -> tuple[int, int]:
    import pymupdf
    r = pymupdf.open(crop)[0].rect
    return round(r.width * UNIT_DPI / 72), round(r.height * UNIT_DPI / 72)


def svg_renderer() -> str:
    """Which program draws the redraw: "rsvg-convert", "resvg" or "mupdf" (no dashes, no arrowheads)."""
    import shutil
    if shutil.which("rsvg-convert"):
        return "rsvg-convert"
    try:
        import resvg_py  # noqa: F401
        return "resvg"
    except ImportError:
        return "mupdf"


def render_svg(svg: str, width: int, height: int):
    """An SVG drawn to exactly width x height pixels, greyscale, on white.

    MuPDF's SVG support ignores stroke-dasharray and markers, so with it every dashed line
    came out solid and every arrowhead was missing; the drawer and reviewer took that for
    the diagram's fault (Emch 1912 Figs. 2, 3 and 5, Annals 14).  So librsvg or resvg first."""
    import io
    import numpy as np
    from PIL import Image
    how = svg_renderer()
    if how == "mupdf":
        import pymupdf
        page = pymupdf.open(svg)[0]
        m = pymupdf.Matrix(width / page.rect.width, height / page.rect.height)
        pix = page.get_pixmap(matrix=m, colorspace=pymupdf.csGRAY, alpha=False)
        a = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width)
    else:
        if how == "rsvg-convert":
            png = subprocess.run(["rsvg-convert", "-w", str(width), "-h", str(height), svg],
                                 capture_output=True, check=True).stdout
        else:
            import resvg_py
            png = bytes(resvg_py.svg_to_bytes(svg_path=str(svg), width=width, height=height))
        img = Image.open(io.BytesIO(png)).convert("RGBA")
        white = Image.new("RGBA", img.size, (255, 255, 255, 255))
        a = np.asarray(Image.alpha_composite(white, img).convert("L"))
    out = np.full((height, width), 255, dtype=np.uint8)
    h, w = min(height, a.shape[0]), min(width, a.shape[1])
    out[:h, :w] = a[:h, :w]
    return out


def dilate(mask, r: int):
    """`mask` grown by r pixels (a square, which is close enough at these sizes)."""
    import numpy as np
    out = mask.copy()
    h, w = mask.shape
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if dx == 0 and dy == 0:
                continue
            shifted = np.zeros_like(mask)
            ys, yd = (slice(dy, h), slice(0, h - dy)) if dy >= 0 else (slice(0, h + dy), slice(-dy, h))
            xs, xd = (slice(dx, w), slice(0, w - dx)) if dx >= 0 else (slice(0, w + dx), slice(-dx, w))
            shifted[ys, xs] = mask[yd, xd]
            out |= shifted
    return out


def match(scan_ink, redraw_ink, r: int) -> dict:
    """How much of each drawing's ink lies within r pixels of the other's."""
    scan_n, redraw_n = int(scan_ink.sum()), int(redraw_ink.sum())
    covered = int((scan_ink & dilate(redraw_ink, r)).sum())
    supported = int((redraw_ink & dilate(scan_ink, r)).sum())
    return {"scan_ink_matched": round(covered / scan_n, 3) if scan_n else None,
            "redraw_ink_matched": round(supported / redraw_n, 3) if redraw_n else None}


def frame_lines(ink, share: float = 0.97):
    """Rows and columns at the crop's edge that are ink almost all along: the edge of the
    page or of the cut, not the drawing.  Returns a mask of them, to leave out of the match."""
    import numpy as np
    out = np.zeros_like(ink)
    h, w = ink.shape
    band = max(2, min(h, w) // 25)
    for y in list(range(band)) + list(range(h - band, h)):
        if ink[y].mean() >= share:
            out[y] = True
    for x in list(range(band)) + list(range(w - band, w)):
        if ink[:, x].mean() >= share:
            out[:, x] = True
    return out


def fit(img, max_side: int = MAX_SIDE):
    from PIL import Image
    if max(img.size) > max_side:
        k = max_side / max(img.size)
        img = img.resize((round(img.width * k), round(img.height * k)), Image.LANCZOS)
    return img


def cmd_grid(s: dict, args: list[str]) -> None:
    from PIL import Image, ImageDraw
    W, H = size_units(s["crop"])
    a = render_crop(s["crop"], SHOW)
    img = Image.fromarray(a).convert("RGB")
    d = ImageDraw.Draw(img)
    step = 25 if max(W, H) <= 800 else 50
    for u in range(0, W + 1, step):
        x = u * SHOW
        major = u % (step * 2) == 0
        d.line([(x, 0), (x, img.height)], fill=(80, 140, 255) if major else (190, 215, 255), width=1)
        if major:
            d.text((x + 2, img.height - 12), str(u), fill=(0, 70, 220))
    for u in range(0, H + 1, step):
        y = img.height - u * SHOW
        major = u % (step * 2) == 0
        d.line([(0, y), (img.width, y)], fill=(80, 140, 255) if major else (190, 215, 255), width=1)
        if major:
            d.text((2, y - 12), str(u), fill=(0, 70, 220))
    out = s["dir"] / "grid.png"
    fit(img).save(out)
    print(f"{out}: the crop, {W} x {H} units, grid every {step} units (numbered every {2 * step}),"
          f" y counted up from the bottom.\nUse dimensions=\"({W},{H})\" margins=\"(0,0,0,0)\" and"
          f" bbox=\"(0,0,{W},{H})\".")


def runs(line, min_gap: int = 2) -> list[tuple[float, int]]:
    """The dark runs along one line of pixels: (centre, length), merging gaps under min_gap."""
    out, start, last = [], None, None
    for i, v in enumerate(line):
        if v:
            if start is None:
                start = i
            elif i - last > min_gap:
                out.append(((start + last) / 2, last - start + 1))
                start = i
            last = i
    if start is not None:
        out.append(((start + last) / 2, last - start + 1))
    return out


def cmd_sample(s: dict, args: list[str]) -> None:
    rows = "--rows" in args
    nums = [a for a in args if not a.startswith("--")]
    step = int(nums[0]) if nums else 20
    W, H = size_units(s["crop"])
    ink = render_crop(s["crop"], SHOW) < SCAN_INK
    ink &= ~frame_lines(ink)
    if rows:
        print(f"Rows every {step} units (y up from the bottom); along each, the dark runs from left"
              " to right as x (length in units when longer than 3):")
        for yu in range(step, H, step):
            r = runs(ink[ink.shape[0] - 1 - yu * SHOW])
            print(f"y={yu}: " + " ".join(f"{c / SHOW:.1f}" + (f"({n / SHOW:.0f})" if n / SHOW > 3 else "") for c, n in r))
    else:
        print(f"Columns every {step} units; down each, the dark runs from top to bottom as y (up from"
              " the bottom; length in units when longer than 3):")
        for xu in range(step, W, step):
            r = runs(ink[:, xu * SHOW])
            print(f"x={xu}: " + " ".join(f"{(ink.shape[0] - 1 - c) / SHOW:.1f}" + (f"({n / SHOW:.0f})" if n / SHOW > 3 else "")
                                          for c, n in r))


def cmd_zoom(s: dict, args: list[str]) -> None:
    from PIL import Image
    if len(args) != 5 or not re.fullmatch(r"[\w-]+", args[4]):
        sys.exit("usage: ./fig zoom LEFT BOTTOM WIDTH HEIGHT NAME  (units; NAME letters, digits, - or _)")
    left, bottom, w, h = (float(a) for a in args[:4])
    W, H = size_units(s["crop"])
    scale = min(8.0, MAX_SIDE / max(w, h, 1))
    a = render_crop(s["crop"], scale)
    x0, x1 = max(0, round(left * scale)), min(a.shape[1], round((left + w) * scale))
    y0, y1 = max(0, round((H - bottom - h) * scale)), min(a.shape[0], round((H - bottom) * scale))
    if x1 <= x0 or y1 <= y0:
        sys.exit(f"that box is outside the crop ({W} x {H} units)")
    (s["dir"] / "zoom").mkdir(exist_ok=True)
    out = s["dir"] / "zoom" / f"{args[4]}.png"
    Image.fromarray(a[y0:y1, x0:x1]).save(out)
    print(f"{out}: x {left:g}-{left + w:g}, y {bottom:g}-{bottom + h:g}, {scale:g} pixels per unit")


def wrapped(diagram: str, label: str) -> str:
    """diagram.xml (a <diagram> element) inside the <prefigure> element PreTeXt reads."""
    body = re.sub(r"^\s*<\?xml[^>]*\?>\s*", "", diagram)
    return f'<prefigure xmlns="https://prefigure.org" label="{label}">\n{body.strip()}\n</prefigure>\n'


def build(s: dict) -> dict:
    """Build diagram.xml; returns {"ok", "errors", "svg", ...}.  Writes build/ in the figure's folder."""
    import xml.etree.ElementTree as ET
    d = s["dir"]
    src = d / "diagram.xml"
    if not src.exists():
        return {"ok": False, "errors": [f"{src} does not exist yet"]}
    text = src.read_text()
    try:
        root = ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>\s*", "", text))
    except ET.ParseError as e:
        return {"ok": False, "errors": [f"diagram.xml is not well-formed XML: {e}"]}
    errors = []
    if root.tag != "diagram":
        errors.append(f"the root element of diagram.xml is <{root.tag}>; it must be <diagram>")
    W, H = size_units(s["crop"])
    dims = re.findall(r"[-\d.]+", root.get("dimensions", ""))
    if len(dims) != 2 or abs(float(dims[0]) - W) > 1 or abs(float(dims[1]) - H) > 1:
        errors.append(f'dimensions="{root.get("dimensions")}": it must be "({W},{H})", the crop\'s size in units')
    margins = [float(m) for m in re.findall(r"[-\d.]+", root.get("margins", "0"))]
    if any(m != 0 for m in margins):
        errors.append(f'margins="{root.get("margins")}": they must be "(0,0,0,0)", so the diagram lays over the crop')
    if root.find("annotations") is None:
        errors.append("the diagram has no <annotations>: describe it part by part for screen readers")
    if errors:
        return {"ok": False, "errors": errors}
    b = d / "build"
    b.mkdir(exist_ok=True)
    (b / "figure.xml").write_text(wrapped(text, s["label"]))
    done = subprocess.run([s.get("prefig", "prefig"), "build", "-i", "figure.xml"], cwd=b,
                          capture_output=True, text=True)
    svg = b / "output" / "figure.svg"
    said = (done.stdout + done.stderr).strip()
    bad = [l for l in said.splitlines() if re.search(r"error|exception|traceback|cannot|unable", l, re.I)]
    if done.returncode != 0 or not svg.exists() or bad:
        return {"ok": False, "errors": ["PreFigure did not build the diagram:\n" + said[-2500:]]}
    return {"ok": True, "errors": [], "svg": str(svg), "size": (W, H)}


def compare(s: dict, svg: str) -> dict:
    """redraw.png (the diagram at the crop's size), compare.png (crop | redraw | overlay) and
    the share of each drawing's ink near the other's."""
    import numpy as np
    from PIL import Image, ImageDraw
    d = s["dir"]
    scan = render_crop(s["crop"], SHOW)
    h, w = scan.shape
    redraw = render_svg(svg, w, h)
    scan_ink, redraw_ink = scan < SCAN_INK, redraw < INK
    frame = frame_lines(scan_ink)
    scan_ink &= ~frame
    Image.fromarray(redraw).save(d / "redraw.png")
    over = np.full((h, w, 3), 255, dtype=np.uint8)
    over[scan_ink] = (225, 40, 40)                       # the scan alone: red
    over[redraw_ink] = (40, 90, 230)                     # the redraw alone: blue
    over[scan_ink & redraw_ink] = (20, 20, 20)           # both: black
    gap = 16
    panel = Image.new("RGB", (3 * w + 2 * gap, h + 22), "white")
    for i, img in enumerate((Image.fromarray(scan).convert("RGB"), Image.fromarray(redraw).convert("RGB"),
                             Image.fromarray(over))):
        panel.paste(img, (i * (w + gap), 22))
    dr = ImageDraw.Draw(panel)
    for i, t in enumerate(("scan", "redraw", "overlay: red scan only, blue redraw only, black both")):
        dr.text((i * (w + gap) + 2, 4), t, fill=(0, 0, 0))
    fit(panel, 2400).save(d / "compare.png")
    m = match(scan_ink, redraw_ink, NEAR * SHOW)
    m["near_units"] = NEAR
    m["renderer"] = svg_renderer()
    return m


def cmd_build(s: dict, args: list[str]) -> None:
    res = build(s)
    if not res["ok"]:
        print("\n".join(res["errors"]))
        sys.exit(1)
    m = compare(s, res["svg"])
    (s["dir"] / "match.json").write_text(json.dumps(m) + "\n")
    print(f"built. {s['dir'] / 'redraw.png'} is the diagram at the crop's size; {s['dir'] / 'compare.png'} "
          f"sets crop, redraw and overlay side by side.\n"
          f"Ink of the scan within {NEAR} units of the redraw: {m['scan_ink_matched']:.0%}; ink of the redraw "
          f"within {NEAR} units of the scan: {m['redraw_ink_matched']:.0%}.  Labels are set in another type, "
          "so they never match fully; lines and curves should.  Red in the overlay is something of the scan "
          "the redraw lacks or misplaces; blue, something the redraw adds or misplaces.")
    if m["renderer"] == "mupdf":
        print("WARNING: no rsvg-convert or resvg-py here, so redraw.png and compare.png show dashed and "
              "dotted lines as solid and leave out arrowheads.  That is the picture's fault, not the "
              "diagram's: judge dashes and arrows from diagram.xml, and do not rebuild them by hand.")


def main(argv: list[str]) -> None:
    if len(argv) < 2:
        sys.exit(__doc__)
    s = load(argv[0])
    cmds = {"grid": cmd_grid, "sample": cmd_sample, "zoom": cmd_zoom, "build": cmd_build}
    if argv[1] not in cmds:
        sys.exit(__doc__)
    cmds[argv[1]](s, argv[2:])


if __name__ == "__main__":
    main(sys.argv[1:])
