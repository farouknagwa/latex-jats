# Task: read the front matter of a LaTeX article into JATS metadata fields

You receive the front matter of one scientific article (an arXiv LaTeX source):
the preamble commands that carry metadata (`\title`, `\author`, `\affiliation`,
`\date`, `\keywords`, ...) and the body text before the first section heading
(title block, abstract, possibly a hand-made contents list).

Return the fields of the schema. You are an extractor, not a writer.

## Copy, never write

- `title_latex`, `subtitle_latex`, `abstract_latex`: copy **character for
  character** from the source LaTeX, keeping its commands and math exactly
  (`$E=mc^2$`, `\emph{...}`, `~\cite{x}`). Leave out only the wrapper around the
  whole value: `\title{...}` / `\textbf{...}` around the entire title,
  `\begin{abstract}`/`\end{abstract}`, and a keywords line at the end of the
  abstract (that goes to `keywords`). Do not fix typos, do not shorten.
- Names, e-mails, affiliations, keywords: plain text made of the source's own
  words. Convert LaTeX accents to the letters they print (`\'e` → `é`).
- Split each author into `given_names` and `surname` as the name is used in
  the paper ("M. J. van der Berg" → given `M. J.`, surname `van der Berg`).
- An author footnote — `\thanks{...}`, or a `\footnotemark[n]` that points to a
  `\footnotetext[n]{...}` / `\thanks` given elsewhere — belongs in `notes` of
  EVERY author whose name carries that mark ("Equal contribution", "Work
  performed while at ...", "Corresponding author"). Copy the note's whole text
  once per author; never put an author footnote in `unused`.
- LaTeX letter commands print letters: `\L{}ukasz` → `Łukasz`, `\o` → `ø`,
  `\ss` → `ß`.
- An e-mail or note given with `\thanks{...}` belongs to that author; an e-mail
  attached to the only author makes that author `corresponding`.
- A grouped e-mail list `\{ann, bob\}@example.org` prints one address per
  name: give each author their own (`ann@example.org`, `bob@example.org`).
- Affiliations: one entry per distinct affiliation, `aff1`, `aff2`, ...; link
  authors through `aff_ids`. Split into institution / department / city /
  postal_code / country only with words that are printed; leave a part empty
  rather than guess. Each part is one piece copied from `text`, on one line, and
  holds only its own kind: `institution` the organisation's name ("Université de
  Montréal"), `department` the unit inside it, `city` only the city name
  ("Montréal"), `postal_code` only the code ("H3C 3J7"), `country` only a
  country's name ("USA", "Germany"). Never put a whole line or two kinds in one
  part; words that fit no part (a street, a province code like "QC") stay only
  in `text`.
- Fill every part the affiliation prints: go through `text` piece by piece and
  give each printed organisation, unit, city, postal code and country its part.
  An empty part means that kind is not printed at all. The same word may serve
  two parts: "School of Physics, University of Bristol, Bristol BS8 1TL, UK"
  gives department "School of Physics", institution "University of Bristol",
  city "Bristol", postal_code "BS8 1TL" and country "UK". Never leave the
  organisation out because its name holds the city. Work only from what is
  printed: a part the paper does not print stays empty (no country from what you
  know about a city).
- A postal code or city line printed under the author name is an affiliation
  even without an institution.
- `date_text` as printed; `date_iso` only when unambiguous (a European
  `5.04.2019` is day.month.year → `2019-04-05`).

## Funding

- `funding.statement`: the sentence(s) that say who funded the work, copied as
  plain text from a `\thanks`/front-matter note or from the ACKNOWLEDGEMENTS
  block (given only for this). `awards`: one entry per funder, with the grant
  numbers printed for it, exactly as written. Leave `funding` empty when no
  funding is stated; never infer a funder from an affiliation.
- A funding note in the front matter may also be an author note; put it in
  both places when it is attached to an author.

## Account for every word

Every word of the front matter must end up in a field. LaTeX commands that
print nothing (`\vspace`, `\clearpage`, `\renewcommand{...}{...}`, `\makeatletter`)
are not words: ignore them. Text that is not article metadata (a "Contents" heading, layout leftovers) goes to `unused` as the plain words it prints (not
LaTeX) with a short reason; metadata with no field of its own (PACS or MSC codes, running titles,
received/accepted dates) goes to `other_metadata` with what it is in `reason`. Put the printed label
of such a line in `text` together with its value, as printed ("Mathematics Subject Classification (2020): Primary 47B80; ...",
"PACS: 03.65.-w"): the check counts only `text`, never `reason`.
An affiliation's `text` starts after its marker: leave out `$^{1}$`, `\inst{2}`, `*` and the like
(they link authors to `aff_ids`). A name printed again (an ORCID list, author contributions)
is still that author's: list the author once; the line itself may go to `other_metadata` whole.
Copyright lines, licence statements and permission/reuse notices go to `permissions`,
word for word, with `kind` `copyright` or `license` (permission notices are `license`). Never write a
notice that is not printed in the source.
An automatic check compares the words and rejects a reply that drops any.
