
## You are doing part PART of PARTS of this entry

The entry is long, so it is transcribed in parts, each by a fresh session, and the worker
joins them. `job.yml` has a `window` for yours. What follows wins over anything above that
says otherwise.

- **Your pages are PDF FIRST-LAST.** START
- **Where you stop.** END
- **Write `transcription/entries/ENTRY/parts/part-PART.ptx`, and nothing in
  `source/entries/ENTRY.ptx`.** The worker makes that file by setting the parts one after
  another, character for character. So your part is not a whole XML document: it carries on
  exactly where the part before it ended. `window.open_elements` lists the elements that are
  open there, outermost first. Do not open them again; close each one where the original
  ends it (a section, before you open the next section).
- **Do not repeat or change what is already written.** `window.text_before` is the end of the
  part before yours. Begin with the very next words of the scan. If you find a mistake in an
  earlier part, say so in your notes, with its PDF page.
- **Page comments.** One for each page that begins in your part, as always. The page you start
  on has its comment already when it is in `window.pages_begun`.
- **Identifiers.** `window.ids_used` lists every `xml:id` so far, with the original's label
  beside it. Never use one of them again; refer to them freely with `xref`.
- **References to a later part of this entry** cannot be links yet. Write the printed words and
  right after them `<!-- XREF: ENTRY, § 12 -->` (the entry's id, then the target's printed label);
  the worker makes the link once all parts are there.
- **Figures** are numbered on through the entry: your first is number NEXTFIGURE.
- **Notes and manifest.** Write `transcription/entries/ENTRY/notes-PART.md` and
  `transcription/entries/ENTRY/manifest-PART.md`, for your pages only. Read the `notes-*.md` of
  the earlier parts first: a choice made there (how a sign is written, how a kind of block is
  marked up, which glyph a doubtful letter is) holds for yours too.
- `./scan validate` joins the parts so far, closes what is still open, and validates the book.
