# Closed: script-only inline marks are JATS `<sup>`/`<sub>`

**Status.** Closed 2026-12-10. An inline formula whose whole TeX is `^`/`_` of one token (or one brace group of one token) is emitted as `<sup>`/`<sub>` with the converted mark. Complex scripts and a real base stay `<inline-formula>`.

## What the tool does now

- `src/script_marks.py` matches the TeX shape only (no list of “which marks count”).
- The walker writes `<sup id="inlN">` / `<sub id="inlN">` instead of `<inline-formula>`. There is no `<tex-math>` for those marks.
- Command tokens (`\star`, `\circ`) take the glyph from the formula-stage MathML. A one-character token (`*`, `a`, `2`) is used as-is.
- Fidelity `formulas` treats the same id on `sup`/`sub` as placed (no tex-math to compare). `formula_mathml` already skipped absent formula elements.

## Residual

- `$^{a+b}$`, `$x^\star$`, and a lone `$\circ$` (no script) stay formulas.
- A command token with no MathML stays a formula rather than an empty mark.

## Sample papers

- **1409.0473v7**: 4 cases (`$^\star$` × 3, `$^\circ$` × 1) become `<sup>`.

## Found

2026-11-02 (deferred list), re-checked 2026-11-23; closed 2026-12-10.
