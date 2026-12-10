# Mixed-citation field labels are not checked beyond join equality

**Closed 2026-12-10.** `make_check` still requires segments to join to the entry text exactly. On top of that: when the entry text contains exactly one 4-digit year, a `year` segment must contain that year; a segment labelled `article-title` must not be only a year or volume. Surname / person-number rules are unchanged. This is not a bibliographic parser: two years in the text, or a year left in `none`, are not guessed. Stored `references.json` of the sample papers pass. Structured `.bib` `element-citation` also compares folded `article-title` and `source` when both sides are non-empty (arXiv ids stripped from the venue, no punctuation oracle).

**Summary.** Field names on mixed-citation segments could be wrong as long as the characters joined back to the entry. Year/volume swapped into `article-title` now fails the check. Titles and journals of structured references are compared as folded text, not only as a word bag.

## What happens

- Mixed-citation: the model only labels the pandoc plain text. Join equality keeps the characters; the new rules reject a `year` that is not the entry's only 4-digit year, and an `article-title` that is only digits.
- `element-citation`: CHK-05 already compared surnames, year, volume, issue, pages. It now also compares `article-title` and `source` when both the bibliography field and the XML element are non-empty.

## Effect on the output

Existing sample replies do not change (they already pass). A future reply that puts the year in `article-title` is rejected and retried.

## Sample papers affected

None of the stored mixed-citation replies fail. 2610.35187v1 structured refs: venue `arXiv preprint arXiv:…` matches XML `arXiv preprint` after the id is stripped.

## Found

2026-12-10
