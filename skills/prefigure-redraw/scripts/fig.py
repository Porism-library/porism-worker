"""`./fig`: measure a scanned or raster figure, and build a PreFigure redraw laid over it.

    python3 fig.py init SOURCE [DIR] [--page N] [--dpi D] [--scale K] [--label L] [--ink G]
                                     set up DIR (default SOURCE's name + "-redraw") for one
                                     figure, with a ./fig command in it
    ./fig check                      which of the tools the skill needs are here
    ./fig grid                       the figure with a coordinate grid: grid.png
    ./fig sample [STEP] [--rows]     the dark runs met by every STEP-th column (or row), top to bottom
    ./fig zoom LEFT BOTTOM WIDTH HEIGHT NAME   part of the figure, enlarged: zoom/NAME.png
    ./fig build                      build diagram.xml with PreFigure and compare it with the figure

SOURCE is the figure: a PDF (one page, cropped to the figure, as a scan's crop is) or an
image (PNG, JPEG, TIFF, GIF, WebP).  All positions are in the figure's own units: for a PDF,
one unit is one pixel at D dpi (300 by default); for an image, one unit is K pixels of the
image (1 by default).  x counts from the figure's left edge, y from its bottom edge,
upward, as PreFigure counts.  A diagram with dimensions="(W,H)", margins="(0,0,0,0)" and
coordinates bbox="(0,0,W,H)" (W and H as `./fig grid` prints them) lays over the figure
exactly, so `build` can compare the two pixel by pixel.

Settings are in DIR/.fig.json, which `init` writes and every other command reads (its path
is the first argument after fig.py): {"dir", "source", "page", "dpi", "scale", "label",
"prefig", "scan_ink"}; a relative "dir" or "source" is read from the file's own folder.

Needs Python 3.10+, NumPy and Pillow; PyMuPDF for a PDF source; PreFigure (`pip install
prefig`, then `prefig init`, which needs Node.js, for the labels) to build.  The redraw is
drawn with rsvg-convert (librsvg, what PreFigure itself uses for PDFs), or resvg-py; MuPDF,
the last resort, leaves out dashes and arrowheads, and `build` says so.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
from pathlib import Path

UNIT_DPI = 300          # a PDF source: one unit = one pixel at this resolution, unless "dpi" says otherwise
SHOW = 2                # pictures are drawn at SHOW pixels per unit
MAX_SIDE = 1600         # the largest picture side `grid` and `zoom` make
INK = 140               # grey level below which a pixel of the redraw is ink
SCAN_INK = 210          # ... and of the scan, unless "scan_ink" says otherwise.  Old construction lines
                        # are often printed pale grey (160-210): at 140 they vanished from `sample` and
                        # the overlay, and the drawer took them for extras (Emch 1912, Annals of Math. 14)
NEAR = 3                # units: ink within this distance counts as matched
IMAGE_SUFFIXES = {".png", ".jpg", ".jpeg", ".tif", ".tiff", ".gif", ".webp", ".bmp"}


# ---------------------------------------------------------------- settings and the source

def load(settings: str) -> dict:
    p = Path(settings).resolve()
    s = json.loads(p.read_text())
    if "source" not in s and "crop" in s:        # older settings files call it "crop"
        s["source"] = s["crop"]
    s["dir"] = (p.parent / s.get("dir", ".")).resolve()
    s["source"] = str((p.parent / s["source"]).resolve())
    s.setdefault("page", 1)
    s.setdefault("scale", 1)
    s.setdefault("dpi", UNIT_DPI)
    s.setdefault("label", re.sub(r"[^\w-]+", "-", Path(s["source"]).stem).strip("-") or "figure")
    s.setdefault("prefig", "prefig")
    s.setdefault("scan_ink", SCAN_INK)
    return s


def is_pdf(s: dict) -> bool:
    return Path(s["source"]).suffix.lower() == ".pdf"


def _white(img):
    """A Pillow image as greyscale on white (transparent pixels count as paper)."""
    from PIL import Image
    if img.mode in ("RGBA", "LA", "P"):
        img = img.convert("RGBA")
        img = Image.alpha_composite(Image.new("RGBA", img.size, (255, 255, 255, 255)), img)
    return img.convert("L")


def render_source(s: dict, scale: float):
    """The figure as a greyscale NumPy array, `scale` pixels per unit."""
    import numpy as np
    if is_pdf(s):
        import pymupdf
        page = pymupdf.open(s["source"])[s["page"] - 1]
        z = s["dpi"] / 72 * scale
        pix = page.get_pixmap(matrix=pymupdf.Matrix(z, z), colorspace=pymupdf.csGRAY, alpha=False)
        return np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width).copy()
    from PIL import Image
    img = _white(Image.open(s["source"]))
    W, H = size_units(s)
    w, h = round(W * scale), round(H * scale)
    if (w, h) != img.size:
        img = img.resize((w, h), Image.LANCZOS if w < img.width else Image.BICUBIC)
    return np.asarray(img).copy()


def size_units(s: dict) -> tuple[int, int]:
    if is_pdf(s):
        import pymupdf
        r = pymupdf.open(s["source"])[s["page"] - 1].rect
        return round(r.width * s["dpi"] / 72), round(r.height * s["dpi"] / 72)
    from PIL import Image
    with Image.open(s["source"]) as img:
        return round(img.width / s["scale"]), round(img.height / s["scale"])


def scan_ink(s: dict, a):
    """The figure's ink, less lines along its very edge (the page's or the cut's edge)."""
    ink = a < s["scan_ink"]
    return ink & ~frame_lines(ink)


# ---------------------------------------------------------------- drawing the redraw

def svg_renderer() -> str:
    """Which program draws the redraw: "rsvg-convert", "resvg" or "mupdf" (no dashes, no arrowheads)."""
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
        a = np.asarray(_white(Image.open(io.BytesIO(png))))
    out = np.full((height, width), 255, dtype=np.uint8)
    h, w = min(height, a.shape[0]), min(width, a.shape[1])
    out[:h, :w] = a[:h, :w]
    return out


# ---------------------------------------------------------------- measuring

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
    """Rows and columns at the figure's edge that are ink almost all along: the edge of the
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


def fit(img, max_side: int = MAX_SIDE):
    from PIL import Image
    if max(img.size) > max_side:
        k = max_side / max(img.size)
        img = img.resize((round(img.width * k), round(img.height * k)), Image.LANCZOS)
    return img


# ---------------------------------------------------------------- commands

def cmd_init(argv: list[str]) -> None:
    import argparse
    ap = argparse.ArgumentParser(prog="fig.py init", description="Set up a folder for redrawing one figure.")
    ap.add_argument("source", help="the figure: a PDF cropped to it, or an image")
    ap.add_argument("dir", nargs="?", help="the folder to work in (default: SOURCE's name + -redraw)")
    ap.add_argument("--page", type=int, default=1, help="a PDF's page (default 1)")
    ap.add_argument("--dpi", type=float, default=UNIT_DPI, help="a PDF: one unit is a pixel at this dpi (default 300)")
    ap.add_argument("--scale", type=float, default=1, help="an image: one unit is this many pixels (default 1)")
    ap.add_argument("--label", help="the diagram's label (default: from SOURCE's name)")
    ap.add_argument("--ink", type=int, default=SCAN_INK,
                    help=f"grey level (0-255) below which the figure's pixels are ink (default {SCAN_INK})")
    ap.add_argument("--prefig", default=shutil.which("prefig") or "prefig", help="the prefig program")
    a = ap.parse_args(argv)
    src = Path(a.source).resolve()
    if not src.is_file():
        sys.exit(f"{a.source}: no such file")
    if src.suffix.lower() != ".pdf" and src.suffix.lower() not in IMAGE_SUFFIXES:
        sys.exit(f"{a.source}: give a PDF or an image ({', '.join(sorted(IMAGE_SUFFIXES))})")
    d = Path(a.dir or src.with_name(src.stem + "-redraw")).resolve()
    d.mkdir(parents=True, exist_ok=True)
    settings = {"dir": ".", "source": str(src), "page": a.page, "dpi": a.dpi, "scale": a.scale,
                "prefig": a.prefig, "scan_ink": a.ink}
    if a.label:
        settings["label"] = a.label
    (d / ".fig.json").write_text(json.dumps(settings, indent=2) + "\n")
    script = d / "fig"
    script.write_text("#!/bin/sh\n# Measure this figure and build its PreFigure redraw: see fig.py.\n"
                      f'exec "{sys.executable}" "{Path(__file__).resolve()}" "$(dirname "$0")/.fig.json" "$@"\n')
    script.chmod(0o755)
    W, H = size_units(load(str(d / ".fig.json")))
    print(f"{d}: ready.  The figure is {W} x {H} units.  From that folder run ./fig grid first;"
          f" write the diagram in {d / 'diagram.xml'} and build it with ./fig build.")


def cmd_check(s: dict, args: list[str]) -> None:
    import importlib.util
    good = True

    def say(ok: bool, what: str, fix: str = "", needed: bool = True) -> None:
        nonlocal good
        good &= ok or not needed
        print(("ok      " if ok else "MISSING " if needed else "warning ") + what + ("" if ok else f": {fix}"))

    for mod, pkg in (("numpy", "numpy"), ("PIL", "pillow")):
        say(importlib.util.find_spec(mod) is not None, mod, f"pip install {pkg}")
    say(importlib.util.find_spec("pymupdf") is not None, "pymupdf (PDF sources)", "pip install pymupdf",
        needed=is_pdf(s))
    prefig = shutil.which(s["prefig"]) or (s["prefig"] if Path(s["prefig"]).is_file() else None)
    say(bool(prefig), "prefig", "pip install prefig")
    say(bool(shutil.which("node")), "node (PreFigure sets labels with MathJax)",
        "install Node.js (macOS: brew install node), then run prefig init")
    how = svg_renderer()
    say(how != "mupdf", f"redraw renderer: {how}",
        "install librsvg (macOS: brew install librsvg; Debian/Ubuntu: apt install librsvg2-bin), "
        "or pip install resvg-py; without it dashes look solid and arrowheads vanish", needed=False)
    sys.exit(0 if good else 1)


def cmd_grid(s: dict, args: list[str]) -> None:
    from PIL import Image, ImageDraw
    W, H = size_units(s)
    a = render_source(s, SHOW)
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
    print(f"{out}: the figure, {W} x {H} units, grid every {step} units (numbered every {2 * step}),"
          f" y counted up from the bottom.\nUse dimensions=\"({W},{H})\" margins=\"(0,0,0,0)\" and"
          f" bbox=\"(0,0,{W},{H})\".")


def cmd_sample(s: dict, args: list[str]) -> None:
    rows = "--rows" in args
    nums = [a for a in args if not a.startswith("--")]
    step = int(nums[0]) if nums else 20
    W, H = size_units(s)
    ink = scan_ink(s, render_source(s, SHOW))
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
    W, H = size_units(s)
    scale = min(8.0, MAX_SIDE / max(w, h, 1))
    a = render_source(s, scale)
    x0, x1 = max(0, round(left * scale)), min(a.shape[1], round((left + w) * scale))
    y0, y1 = max(0, round((H - bottom - h) * scale)), min(a.shape[0], round((H - bottom) * scale))
    if x1 <= x0 or y1 <= y0:
        sys.exit(f"that box is outside the figure ({W} x {H} units)")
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
    W, H = size_units(s)
    dims = re.findall(r"[-\d.]+", root.get("dimensions", ""))
    if len(dims) != 2 or abs(float(dims[0]) - W) > 1 or abs(float(dims[1]) - H) > 1:
        errors.append(f'dimensions="{root.get("dimensions")}": it must be "({W},{H})", the figure\'s size in units')
    margins = [float(m) for m in re.findall(r"[-\d.]+", root.get("margins", "0"))]
    if any(m != 0 for m in margins):
        errors.append(f'margins="{root.get("margins")}": they must be "(0,0,0,0)", so the diagram lays over the figure')
    if root.find("annotations") is None:
        errors.append("the diagram has no <annotations>: describe it part by part for screen readers")
    if errors:
        return {"ok": False, "errors": errors}
    b = d / "build"
    b.mkdir(exist_ok=True)
    (b / "figure.xml").write_text(wrapped(text, s["label"]))
    try:
        done = subprocess.run([s["prefig"], "build", "-i", "figure.xml"], cwd=b, capture_output=True, text=True)
    except FileNotFoundError:
        return {"ok": False, "errors": [f"no PreFigure here ({s['prefig']}): pip install prefig, then prefig init"]}
    svg = b / "output" / "figure.svg"
    said = (done.stdout + done.stderr).strip()
    bad = [l for l in said.splitlines() if re.search(r"error|exception|traceback|cannot|unable", l, re.I)]
    if done.returncode != 0 or not svg.exists() or bad:
        hint = ("\n(If it is about MathJax or labels: run `prefig init`, which needs Node.js.)"
                if re.search(r"mathjax|mj_sre|node", said, re.I) else "")
        return {"ok": False, "errors": ["PreFigure did not build the diagram:\n" + said[-2500:] + hint]}
    return {"ok": True, "errors": [], "svg": str(svg), "size": (W, H)}


def compare(s: dict, svg: str) -> dict:
    """redraw.png (the diagram at the figure's size), compare.png (figure | redraw | overlay) and
    the share of each drawing's ink near the other's."""
    import numpy as np
    from PIL import Image, ImageDraw
    d = s["dir"]
    scan = render_source(s, SHOW)
    h, w = scan.shape
    redraw = render_svg(svg, w, h)
    ink, redraw_ink = scan_ink(s, scan), redraw < INK
    Image.fromarray(redraw).save(d / "redraw.png")
    over = np.full((h, w, 3), 255, dtype=np.uint8)
    over[ink] = (225, 40, 40)                            # the scan alone: red
    over[redraw_ink] = (40, 90, 230)                     # the redraw alone: blue
    over[ink & redraw_ink] = (20, 20, 20)                # both: black
    gap = 16
    panel = Image.new("RGB", (3 * w + 2 * gap, h + 22), "white")
    for i, img in enumerate((Image.fromarray(scan).convert("RGB"), Image.fromarray(redraw).convert("RGB"),
                             Image.fromarray(over))):
        panel.paste(img, (i * (w + gap), 22))
    dr = ImageDraw.Draw(panel)
    for i, t in enumerate(("scan", "redraw", "overlay: red scan only, blue redraw only, black both")):
        dr.text((i * (w + gap) + 2, 4), t, fill=(0, 0, 0))
    fit(panel, 2400).save(d / "compare.png")
    m = match(ink, redraw_ink, NEAR * SHOW)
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
    print(f"built. {s['dir'] / 'redraw.png'} is the diagram at the figure's size; {s['dir'] / 'compare.png'} "
          f"sets figure, redraw and overlay side by side.\n"
          f"Ink of the scan within {NEAR} units of the redraw: {m['scan_ink_matched']:.0%}; ink of the redraw "
          f"within {NEAR} units of the scan: {m['redraw_ink_matched']:.0%}.  Labels are set in another type, "
          "so they never match fully; lines and curves should.  Red in the overlay is something of the scan "
          "the redraw lacks or misplaces; blue, something the redraw adds or misplaces.\n"
          f"The diagram as PreTeXt reads it: {s['dir'] / 'build' / 'figure.xml'}; as SVG: {res['svg']}.")
    if m["renderer"] == "mupdf":
        print("WARNING: no rsvg-convert or resvg-py here, so redraw.png and compare.png show dashed and "
              "dotted lines as solid and leave out arrowheads.  That is the picture's fault, not the "
              "diagram's: judge dashes and arrows from diagram.xml, and do not rebuild them by hand.")


def main(argv: list[str]) -> None:
    if argv and argv[0] == "init":
        return cmd_init(argv[1:])
    if len(argv) < 2:
        sys.exit(__doc__)
    cmds = {"check": cmd_check, "grid": cmd_grid, "sample": cmd_sample, "zoom": cmd_zoom, "build": cmd_build}
    if argv[1] not in cmds:
        sys.exit(__doc__)
    cmds[argv[1]](load(argv[0]), argv[2:])


if __name__ == "__main__":
    main(sys.argv[1:])
