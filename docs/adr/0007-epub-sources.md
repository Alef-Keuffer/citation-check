# An EPUB is read in place, matched by its eISBN, and its passages carry no location

`cite.py` reads an EPUB in `docs/books` as a source the way it reads a web page: pandoc turns it into Markdown, each line is a "page", and the Markdown headings are the outline that `ch.` and `sec.` locators resolve against. No PDF is written. The case was *The Lean Startup* (`ries2011` in feup.gp.practical-project), whose only copy is an EPUB.

## Considered options

- **Matching an EPUB that prints another edition's ISBN.** The Lean Startup EPUB prints only its eISBN, 978-0-307-88791-7; the entry cites the print ISBN, 978-0-307-88789-4.
  - *The `file` field.* Already there for lecture decks, and needs no new field. Rejected: a file name is local, so renaming the untracked file breaks the entry, and it proves nothing about the edition.
  - *Match another edition by title.* Rejected: it can pick the wrong edition.
  - *An `eisbn` field (chosen).* The entry keeps its print `isbn` and adds `eisbn`; a PDF or EPUB matches when it prints either. The match still rests on a number the source prints, so it confirms the edition as ADR-0005 wants, and it survives a rename. pandoc ignores the field.
- **The location of a passage from an EPUB without a page-list.**
  - *Keep the printed page, unverified.* Rejected: a location the script can't check is no better than none.
  - *A `ch.`/`sec.` locator in the footnote.* Rejected: the citation's locator already says that.
  - *No location, as web sources (chosen).* The passage pins the spot; the citation's `ch.` or `sec.` locator, which resolves against the EPUB's headings, says where it is.
- **Checking printed pages through an EPUB 3 page-list.** Deferred: none of the three EPUBs at hand has one, so there is nothing to build it against. Revisit when an EPUB with a page-list is cited.

## Consequences

- An EPUB's ISBN is read from its first 200 lines, where the three EPUBs at hand print it (lines 21–94).
- The `ries2011` entry needs `eisbn = {978-0-307-88791-7}`, and its two passages drop `(p. 117)` and `(p. 76)`.
- A `p.` locator can't be checked against an EPUB.
- `cite.py list` fails a citation of an EPUB or web source whose footnote gives a passage a page, `(p. 117)` or `(PDF p. 4)`, so an unchecked page can't pass.
- `cite.py` reads books from `docs/books`, as it did before this change; ADR-0003 and GLOSSARY.md name the planned directory `docs/sources/`. The two meet when acquire is built.
