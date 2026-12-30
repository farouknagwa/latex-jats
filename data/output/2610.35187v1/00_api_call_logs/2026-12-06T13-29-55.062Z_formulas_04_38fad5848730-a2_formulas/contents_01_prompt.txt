# Task: make formulas readable for a TeX-to-MathML converter

You receive formulas from a scientific article that a TeX-to-MathML converter
(pandoc's texmath) could not read. For each, return `tex_for_mathml`: the
**same formula** written in standard LaTeX math (amsmath + amssymb) so that the
converter can read it.

- Change only what the converter cannot read: package-specific commands,
  plain-TeX constructs, author macros left unexpanded, spacing or font tricks.
  Replace each with the standard command that prints the same thing
  (e.g. `\bm{x}` → `\boldsymbol{x}`, `\eqno` leftovers removed, `{a \over b}` →
  `\frac{a}{b}`, `\mbox{..}` → `\text{..}`).
- Keep every symbol, index, operator and number. Do not simplify, reorder,
  evaluate or "correct" the mathematics; the result must print identically.
- If nothing can make it readable, return an empty `tex_for_mathml` and say why
  in `reason`.

The original TeX is preserved separately; your rewrite is used only to produce
MathML, and an automatic check converts it to confirm it now works.
