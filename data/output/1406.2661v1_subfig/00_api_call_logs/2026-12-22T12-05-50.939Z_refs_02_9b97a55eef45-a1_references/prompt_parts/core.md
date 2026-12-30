# Task: tag bibliography entries for JATS `<mixed-citation>`

You receive bibliography entries of one scientific article as plain text, each
with its key. For every entry, cut its text into consecutive segments and give
each segment a field. You label the text; you never change it.

## The one hard rule

Joining the `text` of an entry's segments in order must give back the entry's
text **exactly** — every character, space, comma, bracket and full stop, in
order. Do not trim, fix, translate, reorder, or add anything. Punctuation and
spaces between fields are their own segments with field `none` (or stay at the
edge of a `none` segment). An automatic check rejects the reply otherwise.

## Fields

- Names: one person's parts are separate segments: `surname`, `given-names`
  (initials included), `suffix`, `prefix`; give every part of the k-th person
  `person` = k (1, 2, ...) and the person's `role` (author, editor, translator,
  inventor). The punctuation between a person's parts is `none` with person 0.
  Example — text `Smith, J. R., Lee, K.`:
  `Smith` surname/1, `, ` none/0, `J. R.` given-names/1, `, ` none/0,
  `Lee` surname/2, `, ` none/0, `K.` given-names/2.
  Never put a whole "Surname, I. I." into one segment. Text between two
  persons (", ", " and ") is `none` with person 0. `collab` for a group
  author; `etal` for "et al.".
- Titles: `article-title` (paper or chapter title in a journal/collection),
  `chapter-title`, `source` (journal, book, collection, or proceedings title),
  `trans-title` / `trans-source` for a translation of the preceding title given
  in brackets — the brackets themselves are `none`.
- Publication: `year`, `month`, `day`, `volume`, `issue` (the number only, e.g.
  "2" of "No. 2"; "No. " is `none`), `fpage`, `lpage` (or `page-range` when the
  pages cannot be split), `edition`, `series`, `publisher-name`,
  `publisher-loc`, `institution`, `conf-name`, `conf-date`, `conf-loc`, `patent`,
  `elocation-id`.
- Identifiers: `pub-id-doi`, `pub-id-arxiv` (the id only, e.g. "1602.07512v2";
  "arXiv:" is `none`), `pub-id-isbn`, `pub-id-pmid`, `ext-link` / `uri` for a URL.
- `comment`: remarks such as "[in Russian]" or "Translated from Polish",
  section/page pointers like "§ 41" or "Ch. 14" that are not page ranges.
  A lone letter such as "a" or "b" that tells apart two entries with no date
  (natbib's `\natexlab{a}`, e.g. "pp. 12, a.") is `comment`, never `year`.
- `xref`: a `[[ref:KEY]]` marker — another entry this one points to. It is
  always its own segment, exactly `[[ref:KEY]]`.
- `none`: punctuation, spaces, and connecting words ("In", "pp.", "Vol.").

Give each field only its own words: a city that follows a series or
collection name ("Collected Papers, Lyon") is `publisher-loc`, not part
of the `series`; a publisher's name is not part of the `source`.

## Per entry also

- `publication_type`: journal, book, chapter (a part in an edited collection),
  confproc, thesis, preprint (arXiv etc.), report, patent, webpage, data,
  software, standard, other (e.g. an entry that only points to another entry).
- `language`: ISO 639-1 code when the entry states the work's language
  ("[in Russian]" → `ru`); else empty.

Return every entry given, once, with its key exactly as given.
