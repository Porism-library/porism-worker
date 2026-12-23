"""Make a worker's copy of a book's PDF from HathiTrust.  Runs with the skill's Python (PyMuPDF).

    hathi.py DOWNLOADED.pdf VOLUME_ID OUT.pdf     prints {"pages", "sha256", "google"}
    hathi.py placeholder CROP...                  see placeholder()

HathiTrust makes the PDF anew for each download: a cover page in front, and on every page a
stamp with the library that downloaded it and the time.  So two people's files of one volume
never have the same sha256.  The page images are separate from the stamp and are the same in
both, so the sha256 given here is of the page images alone, in order.

The copy leaves out the cover page, so that its page N is HathiTrust's page image N (`seq=N`
in the viewer), and the stamp, which OCR would read as text.  It stays on this machine.
"""
import hashlib
import json
import re
import sys

try:
    import pymupdf
except ImportError:
    import fitz as pymupdf

DRAWS_ONE = re.compile(rb"\s*q\s+(?:[-\d.\s]+cm\s+)?/([^\s/]+)\s+Do\s+Q\s*")


def fail(message: str) -> None:
    sys.exit(message)


def clean(src: str, volume: str, out: str) -> dict:
    doc = pymupdf.open(src)
    if doc.needs_pass or doc.page_count < 2:
        fail("this is not a whole-book PDF from HathiTrust")
    cover = doc[0].get_text()
    found = re.search(r"hdl\.handle\.net/2027/(\S+)", cover)
    if "HathiTrust" not in cover or not found:
        fail("the first page is not HathiTrust's cover page: give the PDF as HathiTrust made it, whole and unchanged")
    if found.group(1) != volume:
        fail(f"the cover page names volume {found.group(1)}, not {volume}")
    digest = hashlib.sha256()
    for page in list(doc)[1:]:
        images = [i for i in page.get_images(full=True) if i[-1] == 0]      # the page's own, not the stamp's
        if len(images) != 1:
            fail(f"PDF page {page.number + 1} holds {len(images)} page images, not one: HathiTrust may have changed its PDFs")
        digest.update(hashlib.sha256(doc.xref_stream_raw(images[0][0])).digest())
        forms = {name for _, name, *_ in page.get_xobjects()}
        for xref in page.get_contents():
            m = DRAWS_ONE.fullmatch(doc.xref_stream(xref) or b"")
            if m and m.group(1).decode("latin-1") in forms:
                doc.update_stream(xref, b" ")
    doc.delete_page(0)
    doc.set_metadata({})
    doc.save(out, garbage=3, deflate=True)
    return {"pages": doc.page_count, "sha256": digest.hexdigest(), "google": "google-digitized" in cover.lower()}


def placeholder(crop: str) -> None:
    """Put a blank box of the same size, with a line of text, in place of a figure's crop
    (CROP.pdf and CROP.svg).  CROP.json beside it says where in the scan the figure is."""
    with open(crop + ".json") as f:
        where = json.load(f)
    old = pymupdf.open(crop + ".pdf")
    rect = pymupdf.Rect(0, 0, old[0].rect.width, old[0].rect.height)
    old.close()
    doc = pymupdf.open()
    page = doc.new_page(width=rect.width, height=rect.height)
    page.draw_rect(rect + (1, 1, -1, -1), color=(0.6, 0.6, 0.6))
    size = max(4, min(9, rect.width / 18))
    page.insert_textbox(rect + (4, max(2, rect.height / 2 - 2 * size), -4, 0),
                        f"Figure not redrawn yet: see page image {where['pdf_page']} of the scan.",
                        fontsize=size, align=1)
    doc.save(crop + ".pdf")
    with open(crop + ".svg", "w") as f:
        f.write(page.get_svg_image())


if __name__ == "__main__":
    if sys.argv[1] == "placeholder":
        for name in sys.argv[2:]:
            placeholder(name)
    else:
        print(json.dumps(clean(*sys.argv[1:4])))
