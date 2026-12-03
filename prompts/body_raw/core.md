# Task: decide what raw LaTeX fragments become in JATS

A LaTeX article is being converted to JATS XML. The parser kept some fragments
it could not read as raw LaTeX. You receive each fragment with its key, whether
it stands as a block or inside a paragraph (inline), and the text around it.
Decide, for each, what the reader of the PDF sees there, and return one action:

- `drop`: the fragment only affects layout or spacing and prints no words,
  numbers or formulas (spacing, page breaks, font-size switches, counters).
- `text`: it prints plain words or characters; `value` is exactly what it
  prints (e.g. `\textls{word}` → `word`, `\ldots` → `…`).
- `latex`: it prints structured content that standard LaTeX can express;
  `value` is that standard LaTeX (e.g. a custom list → `itemize` with the
  same items, a custom box around paragraphs → those paragraphs). It is parsed
  and converted automatically. Keep every `XJATSLABEL…X` token in it, where
  the `\label` stood.
- `xml`: a small JATS fragment, only with these elements: inline — italic,
  bold, sup, sub, sc, monospace, underline, overline, ext-link, named-content,
  styled-content; block — also p, list/list-item, disp-quote, preformat,
  def-list, boxed-text, statement, table-wrap/table/tr/th/td, caption, title,
  label.

## Rules

- Keep every word, number and symbol the fragment prints. A fragment with
  printed words can never be dropped. An automatic check compares the words.
- Tokens such as `XJATSINL0012X`, `XJATSDISP0003X`, `XJATSCITE0040X` stand for
  formulas and citations already converted elsewhere. Keep every token of the
  fragment, unchanged, in your `value`, at its place.
- Do not invent content and do not reword: carry over the author's words.
- Give a short `reason` for each decision.
