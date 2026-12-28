"""The agent's one command for the scan: `./scan ...` in its working copy.

Run with the skill's Python (it needs PyMuPDF), from a small shell script the worker writes,
so that every call is the same short command with no shell variables, `cd`, heredocs or
inline Python, all of which the agent's permissions refuse.

    ./scan pagetext FROM [TO] [library]       the OCR text of PDF pages FROM..TO, each headed;
                                              with `library`, the text the scan came with
    ./scan zoom PAGE LEFT TOP WIDTH HEIGHT NAME [--dpi N]
                                              a region (pixels of the 150-dpi page image) as
                                              ZOOMDIR/NAME.png, at most 1300 px on its longer side
    ./scan sheet FROM [TO] NAME              up to 20 pages, small, on one contact sheet
                                              ZOOMDIR/NAME.png (for finding figures and headings)
    ./scan lines PAGE | ./scan fonts PAGE     pdftool's lines and fonts
    ./scan crop PAGE X Y WIDTH HEIGHT K       a figure (points) as ASSETS-figure-K.pdf and .svg
    ./scan validate                           validation of the whole book (entry jobs)

Settings come from scan.json beside the script's working directory: pdf, text, zoom_dir,
optional assets stem, validate command and full_dir (full-size photographs of some pages,
NNN.jpg, which zoom then cuts from instead of the PDF).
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


def full_zoom(pymupdf, pdf: str, photo: str, page: int, box: tuple[float, float, float, float], out: str,
              read_at: int = READ_AT, max_side: int = MAX_SIDE) -> tuple[int, int] | None:
    """Cut box (left, top, width, height in page-image pixels) from a page's photograph, at up
    to three times its own size.  None when the photograph is not of the same shape as the PDF
    page, so that the box would land elsewhere."""
    rect = pymupdf.open(pdf)[page - 1].rect
    img = pymupdf.open(photo)[0]
    if abs((img.rect.width / img.rect.height) / (rect.width / rect.height) - 1) > 0.02:
        return None
    points = 72 / read_at
    sx, sy = points * img.rect.width / rect.width, points * img.rect.height / rect.height
    left, top, width, height = box
    clip = pymupdf.Rect(left * sx, top * sy, (left + width) * sx, (top + height) * sy) & img.rect
    native = pymupdf.Pixmap(photo).width / img.rect.width
    k = min(3 * native, max_side / max(clip.width, clip.height, 1e-6))
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    pix = img.get_pixmap(matrix=pymupdf.Matrix(k, k), clip=clip)
    pix.save(out)
    return pix.width, pix.height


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


CLOSEUP_SCALE = 2.0      # close-ups show the page at twice the 150-dpi page image
CLOSEUP_OVERLAP = 40     # page-image pixels shared by neighbouring close-ups, so no line is cut


def closeup_bands(ink: tuple[float, float, float, float], scale: float = CLOSEUP_SCALE,
                  max_side: int = MAX_SIDE, overlap: float = CLOSEUP_OVERLAP) -> list[tuple[float, float, float, float]]:
    """Cut the printed area of a page (left, top, right, bottom in page-image pixels) into
    bands from top to bottom, each of which fits in max_side at `scale` (or at the largest
    scale the width allows), neighbours sharing `overlap` pixels."""
    left, top, right, bottom = ink
    width, height = max(right - left, 1.0), max(bottom - top, 1.0)
    scale = min(scale, max_side / width)
    reach = max_side / scale                     # the height one band can show
    if height <= reach:
        return [(left, top, right, bottom)]
    n = 2
    while (height + (n - 1) * overlap) / n > reach:
        n += 1
    band = (height + (n - 1) * overlap) / n
    return [(left, top + i * (band - overlap), right, top + i * (band - overlap) + band) for i in range(n)]


def ink_box(pymupdf, page, read_at: int = READ_AT, margin: int = 12) -> tuple[float, float, float, float]:
    """The printed area of a page in page-image pixels: the bounds of what is not paper,
    found on a small grey rendering, with a margin."""
    small = 30
    pix = page.get_pixmap(dpi=small, colorspace=pymupdf.csGRAY)
    w, h, data = pix.width, pix.height, pix.samples
    rows = [y for y in range(h) if min(data[y * pix.stride:y * pix.stride + w]) < 128]
    cols = [x for x in range(w) if min(data[x:h * pix.stride:pix.stride]) < 128]
    k = read_at / small
    full = (0.0, 0.0, page.rect.width * read_at / 72, page.rect.height * read_at / 72)
    if not rows or not cols:
        return full
    return (max(full[0], cols[0] * k - margin), max(full[1], rows[0] * k - margin),
            min(full[2], (cols[-1] + 1) * k + margin), min(full[3], (rows[-1] + 1) * k + margin))


def closeups(pymupdf, pdf: str, first: int, last: int, outdir: str) -> list[str]:
    """Each page FROM..TO at double size, cut into bands that fit an image: NNN-1.png (top),
    NNN-2.png, ...  Returns the files written."""
    src = pymupdf.open(pdf)
    os.makedirs(outdir, exist_ok=True)
    written = []
    for n in range(max(first, 1), min(last, src.page_count) + 1):
        page = src[n - 1]
        bands = closeup_bands(ink_box(pymupdf, page))
        for i, (left, top, right, bottom) in enumerate(bands, 1):
            dpi = zoom_dpi(right - left, bottom - top, int(READ_AT * CLOSEUP_SCALE))
            k = 72.0 / READ_AT
            clip = pymupdf.Rect(left * k, top * k, right * k, bottom * k) & page.rect
            out = os.path.join(outdir, f"{n:03d}-{i}.png")
            page.get_pixmap(clip=clip, dpi=dpi, colorspace=pymupdf.csGRAY).save(out)
            written.append(out)
    return written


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
        source = cfg["text"]
        if rest[-1:] == ["library"]:
            rest = rest[:-1]
            source = os.path.join(os.path.dirname(source), "library.txt")
        if not 1 <= len(rest) <= 2 or not all(r.isdigit() for r in rest):
            usage("pagetext takes one or two PDF page numbers, then `library` for the scan's own text")
        if source != cfg["text"] and not os.path.exists(source):
            sys.exit("this scan came with no text of its own; use pagetext without `library`")
        texts = page_texts(source)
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
        photo = os.path.join(cfg.get("full_dir") or "", f"{page:03d}.jpg")
        if cfg.get("full_dir") and os.path.exists(photo):
            size = full_zoom(pdftool.pymupdf, cfg["pdf"], photo, page, (left, top, width, height), out)
            if size:
                print(f"{out}: {size[0]} by {size[1]} px, from the full-size photograph")
                return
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
    if cmd == "closeups":      # the worker's, before the agent starts: FROM TO OUTDIR
        if len(rest) != 3 or not all(r.isdigit() for r in rest[:2]):
            usage("closeups takes FROM TO OUTDIR")
        files = closeups(pdftool.pymupdf, cfg["pdf"], int(rest[0]), int(rest[1]), rest[2])
        print(len(files))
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
        with open(f"{stem}.json", "w") as f:       # where it was cut, for a scan whose crops stay here
            json.dump({"pdf_page": int(rest[0]), "box": [float(v) for v in rest[1:5]]}, f)
        print(f"{stem}.pdf and {stem}.svg")
        return
    usage(f"unknown command {cmd!r}")


if __name__ == "__main__":
    main(sys.argv[1:])
