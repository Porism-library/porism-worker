"""The glyph sheet: one picture of a book's look-alike glyphs, cut from the scan.

The survey's glyph census says how the book's typeface tells a from α, ≺ from <, and so on,
and every entry is then transcribed by that rule.  A wrong rule is applied faithfully all
through the book, and no reviewer that follows the rule can see it.  This picture puts each
rule beside the places in the scan it was read from, so that a person can judge every rule
at a glance before the book is listed.

Run with the skill's Python (it needs PyMuPDF):

    python glyphsheet.py SCAN.pdf RULES.json OUT.png

RULES.json: {"title": "...", "rules": [{"glyphs": "a / α", "rule": "...", "latex": "a, \\alpha",
"settled": true, "crops": [{"pdf_page": 56, "box": [left, top, width, height], "shows": "a"}]}]}
with boxes in pixels of the 150-dpi page image, as `./scan zoom` takes them.
Prints the number of crops drawn.
"""
import html
import json
import sys

READ_AT = 150        # the page images the boxes are measured on
WIDTH = 900.0        # the sheet, in points
MARGIN = 28.0
TILE_H = 96.0        # every crop is drawn this tall, so glyphs can be compared across tiles
TILE_MAX_W = 380.0
GAP = 18.0
PAD = 6              # pixels added round a box: agents cut close
CROP_DPI = 600
OUT_DPI = 144
STYLE = "font-family:sans-serif;font-size:11px;line-height:1.3"


def valid_crop(c, pages: int) -> bool:
    box = c.get("box") if isinstance(c, dict) else None
    return (isinstance(c.get("pdf_page") if isinstance(c, dict) else None, int)
            and 1 <= c["pdf_page"] <= pages and isinstance(box, list) and len(box) == 4
            and all(isinstance(v, (int, float)) for v in box) and box[2] > 0 and box[3] > 0)


def _text(pymupdf, page, rect, markup: str) -> float:
    """Write markup into rect; return the height used."""
    if hasattr(page, "insert_htmlbox"):
        spare, _ = page.insert_htmlbox(rect, f'<div style="{STYLE}">{markup}</div>')
        return rect.height - max(spare, 0)
    import re
    plain = html.unescape(re.sub(r"<[^>]+>", "", markup)).encode("latin-1", "replace").decode("latin-1")
    spare = page.insert_textbox(rect, plain, fontsize=10)
    return rect.height - max(spare, 0)


def build(pymupdf, scan: str, spec: dict, out: str) -> int:
    src = pymupdf.open(scan)
    rules = [r for r in spec.get("rules") or [] if isinstance(r, dict)]
    # Tall enough for anything; cut to what was used at the end.
    height = MARGIN * 2 + 60 + sum(90 + (TILE_H + 34) * max(1, len(r.get("crops") or [])) for r in rules)
    sheet = pymupdf.open()
    page = sheet.new_page(width=WIDTH, height=height)
    inner = WIDTH - 2 * MARGIN
    y = MARGIN
    y += _text(pymupdf, page, pymupdf.Rect(MARGIN, y, MARGIN + inner, y + 60),
               f"<b style='font-size:15px'>{html.escape(str(spec.get('title') or 'Glyph sheet'))}</b><br>"
               "How this edition reads the book's look-alike glyphs. Each rule is followed by the "
               "places in the scan it was read from, with the reading under each.") + 10
    drawn = 0
    for r in rules:
        unsettled = r.get("settled") is False
        head = (f"<b>{html.escape(str(r.get('glyphs', '')))}</b>"
                + (f" &#160; written <code>{html.escape(str(r['latex']))}</code>" if r.get("latex") else "")
                + (" &#160; <b style='color:#b00020'>NOT SETTLED: a person decides</b>" if unsettled else "")
                + f"<br>{html.escape(str(r.get('rule', '')))}")
        page.draw_line(pymupdf.Point(MARGIN, y), pymupdf.Point(MARGIN + inner, y), color=(0.75, 0.75, 0.75), width=0.5)
        y += 8
        y += _text(pymupdf, page, pymupdf.Rect(MARGIN, y, MARGIN + inner, y + 80), head) + 8
        crops = [c for c in r.get("crops") or [] if valid_crop(c, src.page_count)]
        if not crops:
            y += _text(pymupdf, page, pymupdf.Rect(MARGIN, y, MARGIN + inner, y + 30),
                       "<i>No place in the scan was recorded for this rule.</i>") + 10
            continue
        x = MARGIN
        for c in crops:
            left, top, w, h = (float(v) for v in c["box"])
            k = 72.0 / READ_AT
            spage = src[c["pdf_page"] - 1]
            clip = pymupdf.Rect((left - PAD) * k, (top - PAD) * k, (left + w + PAD) * k,
                                (top + h + PAD) * k) & spage.rect
            if clip.is_empty:
                continue
            tw = min(TILE_MAX_W, TILE_H * clip.width / clip.height)
            th = tw * clip.height / clip.width
            if x + tw > MARGIN + inner and x > MARGIN:
                x, y = MARGIN, y + TILE_H + 34
            pix = spage.get_pixmap(clip=clip, dpi=CROP_DPI, colorspace=pymupdf.csGRAY)
            tile = pymupdf.Rect(x, y, x + tw, y + th)
            page.insert_image(tile, pixmap=pix)
            page.draw_rect(tile, color=(0.6, 0.6, 0.6), width=0.4)
            label = (f"<b>{html.escape(str(c.get('shows', '')))}</b> " if c.get("shows") else "") + f"PDF {c['pdf_page']}"
            _text(pymupdf, page, pymupdf.Rect(x, y + th + 3, x + max(tw, 110), y + th + 32), label)
            x += max(tw, 110) + GAP
            drawn += 1
        y += TILE_H + 40
    used = pymupdf.Rect(0, 0, WIDTH, min(height, y + MARGIN))
    page.get_pixmap(clip=used, dpi=OUT_DPI).save(out)
    return drawn


def main(argv: list[str]) -> None:
    if len(argv) != 3:
        sys.exit(__doc__)
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf
    with open(argv[1], encoding="utf-8") as fh:
        spec = json.load(fh)
    print(build(pymupdf, argv[0], spec, argv[2]))


if __name__ == "__main__":
    main(sys.argv[1:])
