"""Pictures for the questions a review leaves to a person: the place on the page, and sure
examples of each sign to compare it with, all cut from the scan.

Run with the skill's Python (it needs PyMuPDF):

    python questionsheet.py SCAN.pdf SPEC.json

SPEC.json: {"photos": "folder of full-size photographs NNN.jpg, or null",
"pictures": [{"out": "q1.jpg", "cards": [CARD]}]}.  A CARD: {"pdf_page", "box", "marks",
"compare": [{"pdf_page", "box", "marks", "shows", "place"}], "side": [lines under the small page]},
and for a sheet read without its issue also "head", "ours", "choices": [[letter, text]], "suggests".
Boxes are [left, top, width, height] in pixels of the 150-dpi page image, as `./scan zoom` takes
them.  Prints the names of the pictures drawn, one a line.
"""
import html
import json
import os
import sys

K = 72.0 / 150          # page-image pixels to points
WIDTH = 920.0
MARGIN = 20.0
SIDE = 158.0            # the column with the small page
GAP = 22.0
LARGEST = 4.5           # how much a cut is enlarged at most
LINE_H, LINE_MAX, COMPARE_H = 88.0, 300.0, 64.0
RED = (0.78, 0.12, 0.12)
GREY = (0.72, 0.72, 0.72)
OUT_DPI = 144


class Scan:
    def __init__(self, pymupdf, path, photos):
        self.m, self.doc, self.photos, self.open = pymupdf, pymupdf.open(path), photos, {}

    def page(self, n):
        """The page to cut from, and how its points relate to the PDF page's: the full-size
        photograph where there is one of the same shape, else the PDF page itself."""
        if n not in self.open:
            page = self.doc[n - 1]
            got = (page, 1.0, 1.0)
            photo = os.path.join(self.photos or "", f"{n:03d}.jpg")
            if self.photos and os.path.exists(photo):
                img = self.m.open(photo)[0]
                if abs((img.rect.width / img.rect.height) / (page.rect.width / page.rect.height) - 1) <= 0.02:
                    got = (img, img.rect.width / page.rect.width, img.rect.height / page.rect.height)
            self.open[n] = got
        return self.open[n]

    def clip(self, n, box, pad=0.0):
        """A box as a rectangle of the PDF page, in points."""
        left, top, w, h = box
        r = self.m.Rect((left - pad) * K, (top - pad) * K, (left + w + pad) * K, (top + h + pad) * K)
        return r & self.doc[n - 1].rect

    def cut(self, n, clip, width):
        """The rectangle's picture, sharp enough to be shown `width` points wide."""
        page, sx, sy = self.page(n)
        there = self.m.Rect(clip.x0 * sx, clip.y0 * sy, clip.x1 * sx, clip.y1 * sy)
        z = width / there.width * OUT_DPI / 72
        return page.get_pixmap(matrix=self.m.Matrix(z, z), clip=there, colorspace=self.m.csGRAY, alpha=False)


def write(m, page, x, y, w, markup, size=11):
    """Write markup from (x, y) down, w wide; return the height used."""
    rect = m.Rect(x, y, x + w, y + 2000)
    body = f'<div style="font-family:sans-serif;font-size:{size}px;line-height:1.35">{markup}</div>'
    if hasattr(page, "insert_htmlbox"):
        spare, _ = page.insert_htmlbox(rect, body)
        return rect.height - max(spare, 0)
    import re
    plain = html.unescape(re.sub(r"<[^>]+>", "", markup.replace("<br>", "\n")))
    spare = page.insert_textbox(rect, plain.encode("latin-1", "replace").decode("latin-1"), fontsize=size - 1)
    return rect.height - max(spare, 0)


def size(clip, max_w, max_h):
    k = min(LARGEST, max_w / clip.width, max_h / clip.height)
    return clip.width * k, clip.height * k


def place(m, page, scan, n, box, marks, x, y, max_w, max_h):
    """Put a cut on the sheet with its marks in red; return its width and height."""
    clip = scan.clip(n, box, 4)
    w, h = size(clip, max_w, max_h)
    where = m.Rect(x, y, x + w, y + h)
    page.insert_image(where, pixmap=scan.cut(n, clip, w))
    page.draw_rect(where, color=GREY, width=0.5)
    k = w / clip.width
    for b in marks:
        r = scan.clip(n, b, 1.5) & clip
        if not r.is_empty:
            page.draw_rect(m.Rect(x + (r.x0 - clip.x0) * k, y + (r.y0 - clip.y0) * k,
                                  x + (r.x1 - clip.x0) * k, y + (r.y1 - clip.y0) * k), color=RED, width=1.3)
    return w, h


def usable(scan, n, box):
    return isinstance(n, int) and 1 <= n <= scan.doc.page_count and not scan.clip(n, box).is_empty


def card(m, page, scan, c, y):
    """Draw one question from y down; return where it ends."""
    esc = html.escape
    if c.get("head"):
        y += write(m, page, MARGIN, y, WIDTH - 2 * MARGIN, f"<b>{esc(c['head'])}</b>", 15) + 8
    n = c["pdf_page"]
    whole = scan.doc[n - 1].rect
    tw, th = SIDE, SIDE * whole.height / whole.width
    page.insert_image(m.Rect(MARGIN, y, MARGIN + tw, y + th), pixmap=scan.cut(n, whole, tw))
    page.draw_rect(m.Rect(MARGIN, y, MARGIN + tw, y + th), color=GREY, width=0.5)
    k = tw / whole.width
    r = scan.clip(n, c["box"], 6)
    page.draw_rect(m.Rect(MARGIN + r.x0 * k, y + r.y0 * k, MARGIN + r.x1 * k, y + r.y1 * k), color=RED, width=1.4)
    left = y + th + 5
    left += write(m, page, MARGIN, left, SIDE, "<br>".join(
        f"<b>{esc(s)}</b>" if i == 0 else esc(s) for i, s in enumerate(c.get("side") or [])), 10.5)
    x0, main = MARGIN + SIDE + GAP, WIDTH - 2 * MARGIN - SIDE - GAP

    def label(text, y):
        return y + write(m, page, x0, y, main, f"<b style='color:#555'>{esc(text)}</b>", 11) + 3
    right = label("The page prints", y)
    right += place(m, page, scan, n, c["box"], c.get("marks") or [], x0, right, main,
                   max(LINE_H, min(LINE_MAX, (c["box"][3] + 8) * K * 2)))[1] + 12
    shown = [e for e in c.get("compare") or [] if usable(scan, e["pdf_page"], e["box"])]
    if shown:
        right = label("Compare, from the same book", right)
        x, tall = x0, 0.0
        for e in shown:
            w, _ = size(scan.clip(e["pdf_page"], e["box"], 4), main, COMPARE_H)
            col = max(w, 130.0)
            if x > x0 and x + col > x0 + main:
                x, right, tall = x0, right + tall + 10, 0.0
            _, h = place(m, page, scan, e["pdf_page"], e["box"], e.get("marks") or [], x, right, main, COMPARE_H)
            h += 3 + write(m, page, x, right + h + 3, col,
                           f"<b>{esc(e.get('shows') or '')}</b>" + (f", {esc(e['place'])}" if e.get("place") else ""), 10.5)
            x, tall = x + col + 14, max(tall, h)
        right += tall + 12
    if c.get("ours"):
        right = label("Our text has", right)
        right += write(m, page, x0, right, main, esc(c["ours"]), 12) + 10
    if c.get("choices"):
        right = label("Your answer", right)
        right += write(m, page, x0, right, main, "<br>".join(
            f"<b style='color:#1f5f6b'>{esc(a)}</b> &#160; {esc(t)}" for a, t in c["choices"]), 12) + 10
    if c.get("suggests"):
        right += write(m, page, x0, right, main, f"<b>The AI suggests</b> {esc(c['suggests'])}", 12) + 6
    return max(left, right)


def draw(pymupdf, scan, cards, out, title=None):
    cards = [c for c in cards if usable(scan, c["pdf_page"], c["box"])]
    if not cards:
        return False
    height = 14000.0
    ends = []
    doc = pymupdf.open()
    # A question that would run over the end of a page this long starts a new one.
    page, y = doc.new_page(width=WIDTH, height=height), MARGIN
    if title:
        y += write(pymupdf, page, MARGIN, y, WIDTH - 2 * MARGIN, f"<b>{html.escape(title)}</b>", 18) + 12
    for i, c in enumerate(cards):
        if i and y > height - 3000:
            ends.append((page, y))
            page, y = doc.new_page(width=WIDTH, height=height), MARGIN
        elif i:
            page.draw_line(pymupdf.Point(MARGIN, y), pymupdf.Point(WIDTH - MARGIN, y), color=GREY, width=0.8)
            y += 16
        y = card(pymupdf, page, scan, c, y) + 14
    ends.append((page, y))
    stem, ext = os.path.splitext(out)
    for i, (page, y) in enumerate(ends):
        name = out if i == 0 else f"{stem}-{i + 1}{ext}"
        page.get_pixmap(clip=pymupdf.Rect(0, 0, WIDTH, y), dpi=OUT_DPI, alpha=False).save(name)
        print(name)
    return True


def main(argv):
    if len(argv) != 2:
        sys.exit(__doc__)
    try:
        import pymupdf
    except ImportError:
        import fitz as pymupdf
    with open(argv[1], encoding="utf-8") as fh:
        spec = json.load(fh)
    scan = Scan(pymupdf, argv[0], spec.get("photos"))
    for p in spec["pictures"]:
        draw(pymupdf, scan, p["cards"], p["out"], p.get("title"))


if __name__ == "__main__":
    main(sys.argv[1:])
