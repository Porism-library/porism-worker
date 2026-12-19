"""The agent's one command for the scan: `./scan ...` in its working copy.

Run with the skill's Python (it needs PyMuPDF), from a small shell script the worker writes,
so that every call is the same short command with no shell variables, `cd`, heredocs or
inline Python, all of which the agent's permissions refuse.

    ./scan pagetext FROM [TO]                 the OCR text of PDF pages FROM..TO, each headed
    ./scan zoom PAGE LEFT TOP WIDTH HEIGHT NAME [--dpi N]
                                              a region (pixels of the 150-dpi page image) as
                                              ZOOMDIR/NAME.png, at most 1300 px on its longer side
    ./scan sheet FROM [TO] NAME              up to 20 pages, small, on one contact sheet
                                              ZOOMDIR/NAME.png (for finding figures and headings)
    ./scan lines PAGE | ./scan fonts PAGE     pdftool's lines and fonts
    ./scan crop PAGE X Y WIDTH HEIGHT K       a figure (points) as ASSETS-figure-K.pdf and .svg
    ./scan validate                           validation of the whole book (entry jobs)

Settings come from scan.json beside the script's working directory: pdf, text, zoom_dir,
optional assets stem and validate command.
"""
import json
import os
import subprocess
import sys

MAX_SIDE = 1300     # the API scales a larger image down anyway: the extra pixels cost context and buy nothing
READ_AT = 150


def zoom_dpi(width: float, height: float, dpi: int, max_side: int = MAX_SIDE, read_at: int = READ_AT) -> int:
    """The dpi at which a box of the read_at-dpi page image comes out no longer than max_side."""
    longest = max(width, height, 1.0)
    return max(36, min(dpi, int(max_side * read_at / longest)))


SHEET_COLS, SHEET_ROWS = 5, 4


def contact_sheet(pymupdf, pdf: str, first: int, last: int, out: str, width_px: int = MAX_SIDE) -> int:
    """Pages first..last (at most 20) side by side, each labelled with its PDF page number."""
    src = pymupdf.open(pdf)
    last = min(last, src.page_count, first + SHEET_COLS * SHEET_ROWS - 1)
    w0, h0 = src[first - 1].rect.width, src[first - 1].rect.height
    gap, label = 6.0, 14.0
    cell_w, cell_h = w0, h0 + label
    sheet = pymupdf.open()
    count = last - first + 1
    rows = -(-count // SHEET_COLS)
    page = sheet.new_page(width=SHEET_COLS * (cell_w + gap) + gap, height=rows * (cell_h + gap) + gap)
    for k, pno in enumerate(range(first, last + 1)):
        x = gap + (k % SHEET_COLS) * (cell_w + gap)
        y = gap + (k // SHEET_COLS) * (cell_h + gap)
        page.insert_text((x, y + label - 3), f"PDF {pno}", fontsize=label * 2.2 * w0 / 612)
        r = pymupdf.Rect(x, y + label, x + cell_w, y + cell_h)
        page.show_pdf_page(r, src, pno - 1)
        page.draw_rect(r, color=(0.6, 0.6, 0.6), width=0.5)
    zoom = width_px / page.rect.width
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).save(out)
    return last


def page_texts(path: str) -> list[str]:
    if not os.path.exists(path):
        sys.exit(f"{path} is missing: the scan's text was not extracted.  Read the page images "
                 "instead, and say so in your notes.")
    with open(path, encoding="utf-8", errors="replace") as f:
        return f.read().split("\f")


def usage(message: str = "") -> None:
    sys.exit((message + "\n\n" if message else "") + __doc__.split("\n\n")[1])


def main(argv: list[str]) -> None:
    settings_path, args = argv[0], argv[1:]
    cfg = json.load(open(settings_path))
    sys.path.insert(0, cfg["skill_scripts"])
    if not args:
        usage()
    cmd, rest = args[0], args[1:]
    if cmd == "pagetext":
        if not 1 <= len(rest) <= 2 or not all(r.isdigit() for r in rest):
            usage("pagetext takes one or two PDF page numbers")
        texts = page_texts(cfg["text"])
        first, last = int(rest[0]), int(rest[-1])
        for p in range(first, last + 1):
            if 1 <= p <= len(texts):
                print(f"===== PDF page {p} =====")
                print(texts[p - 1].rstrip())
        return
    if cmd == "validate":
        if not cfg.get("validate"):
            usage("no validate command in this job")
        sys.exit(subprocess.run(cfg["validate"], shell=True).returncode)
    import pdftool  # noqa: E402  (the skill's, found through skill_scripts)
    if cmd == "zoom":
        dpi = 300
        if "--dpi" in rest:
            i = rest.index("--dpi")
            dpi = int(rest[i + 1])
            rest = rest[:i] + rest[i + 2:]
        if len(rest) != 6:
            usage("zoom takes PAGE LEFT TOP WIDTH HEIGHT NAME")
        page = int(rest[0])
        left, top, width, height = (float(v) for v in rest[1:5])
        name = os.path.basename(rest[5])
        name = name if name.endswith(".png") else name + ".png"
        out = os.path.join(cfg["zoom_dir"], name)
        used = zoom_dpi(width, height, dpi)
        pdftool.zoom(cfg["pdf"], page, left, top, width, height, out, used, READ_AT)
        px = (round(width * used / READ_AT), round(height * used / READ_AT))
        note = "" if used == dpi else f" (lowered from {dpi} dpi to keep it under {MAX_SIDE} px: zoom into a smaller box for more detail)"
        print(f"{out}: {px[0]} by {px[1]} px at {used} dpi{note}")
        return
    if cmd == "sheet":
        if len(rest) not in (2, 3) or not all(r.isdigit() for r in rest[:-1]):
            usage("sheet takes FROM [TO] NAME")
        first, last = int(rest[0]), int(rest[-2])
        name = os.path.basename(rest[-1])
        name = name if name.endswith(".png") else name + ".png"
        out = os.path.join(cfg["zoom_dir"], name)
        shown = contact_sheet(pdftool.pymupdf, cfg["pdf"], first, last, out)
        more = f"; the sheet holds 20 pages, so start the next at {shown + 1}" if shown < last else ""
        print(f"{out}: PDF pages {first}-{shown}{more}")
        return
    if cmd in ("lines", "fonts"):
        if len(rest) != 1:
            usage(f"{cmd} takes PAGE")
        getattr(pdftool, cmd)(cfg["pdf"], int(rest[0]))
        return
    if cmd == "crop":
        if not cfg.get("assets"):
            usage("figures are not cropped in this job")
        if len(rest) != 6:
            usage("crop takes PAGE X Y WIDTH HEIGHT K")
        stem = f"{cfg['assets']}-figure-{rest[5]}"
        os.makedirs(os.path.dirname(stem) or ".", exist_ok=True)
        pdftool.crop(pdftool.document(cfg["pdf"]), int(rest[0]), *(float(v) for v in rest[1:5]), stem)
        print(f"{stem}.pdf and {stem}.svg")
        return
    usage(f"unknown command {cmd!r}")


if __name__ == "__main__":
    main(sys.argv[1:])
