# An inline formula that is only a superscript or subscript mark loses its raised position

**Summary.** Authors often write a lone mark such as `$^\star$`, `$^\dagger$` or `$^\circ$` after a word. In the JATS output this becomes an inline formula whose MathML shows the mark at baseline height, not raised.

## What happens

- Every `$...$` becomes an `<inline-formula>` with `<tex-math>` and MathML (`formulas.py`).
- A formula made only of a script with no base gives pandoc an `<msup>`/`<msub>` with an empty base, and PMC warns about empty bases. To avoid that warning, `formulas.py` (`fix_empty_bases`) unwraps a lone script marker with nothing before or after it to just the script.
- The `<tex-math>` keeps the original `$^\star$`, but the MathML is now a plain `<mo>⋆</mo>`. A reader that renders the MathML shows the mark on the baseline.
- There is no path that turns such a mark into text-level `<sup>`/`<sub>`, which is what JATS normally uses for a footnote-like mark after a word.

## When it happens

An inline formula whose whole content is `^x`, `_x`, `^{...}` or `_{...}`. It usually comes right after a word or a number, as a marker, unit or note sign. Common forms are `$^\star$`, `$^*$`, `$^\dagger$`, `$^\circ$`, `$^{a}$` and `$_{2}$`.

## Example

```latex
RNNsearch-50$^\star$ was trained much longer ...
Model & All & No UNK$^\circ$ \\
```

Current output, simplified:

```xml
RNNsearch-50<inline-formula>...<tex-math>...$^\star$...</tex-math>
  <mml:math display="inline"><mml:mo>⋆</mml:mo></mml:math></inline-formula> was trained ...
```

## Effect on the output

- In the MathML and in any preview built from it, the mark sits at text height ("RNNsearch-50⋆"), while the PDF prints it raised.
- The output holds a formula element where the content is really a text mark, which makes the XML heavier and less natural for PMC.
- No words or symbols are lost, and `<tex-math>` still holds the exact source.

## Sample papers affected

- **1409.0473v7**: 4 cases. `$^\star$` 3 times (in a table and in the text, after "RNNsearch-50") and `$^\circ$` once (table header "No UNK"). The XML has `<mml:mo>⋆</mml:mo>` and `<mml:mo>∘</mml:mo>` with no `<msup>`.
- The other 5 papers have no inline formula made only of a script.

The deferred list (2026-11-02) also counted this pattern in papers no longer in the sample (1910, 1810, 1710, 1512), so it is common in arXiv sources.

## Found

2026-11-02 (deferred list), re-checked 2026-11-23

## Possible direction

A formula that is only a script mark could be written as text-level `<sup>`/`<sub>` holding the converted mark, instead of an `<inline-formula>`. Which marks count as "text marks" and which as real mathematics has to be decided on generic rules.
