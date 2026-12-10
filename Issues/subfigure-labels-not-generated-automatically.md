# Closed: package sub-figure panels get counter letters

**Status.** Closed 2026-12-10. Nested `subfigure` / `subtable` environments (pandoc `Figure` nodes) get `(a)`, `(b)`, … from a per-figure sub-float counter when the source has no hand-typed marker. Simple `\thesubfigure` / `\thesubtable` formats are honoured. Minipage and tabular grids still use only paired source markers; they are never invented.

## What the tool does now

- `src/float_counters.py` reads the last simple `\renewcommand{\thesubfigure}` / `\thesubtable` (`alph`, `Alph`, `arabic`, `roman`, `Roman`). Anything else is `unknown`.
- The walker assigns a letter only to a nested package panel (Figure, or a Div classed `subfigure`/`subtable`) when `_panel_label_div` did not already pair a typed marker. Internal ids stay `fig3-a`.
- CHK-04 expects those same letters when the float unit uses the package env/command and has no hand-typed minipage/tabular markers.

## Residual

- `\subfloat`, `\subcaptionbox`, and the old `\subfigure[...]` command stay pandoc RawBlocks, so they are still body_raw nodes, not walker panels.
- Formats such as `\thefigure.\alph{subfigure}` are unknown: no letter is invented.
- `\ref` to a sub-float still uses the internal id; a printed “Figure 1a” form was not added here.

## Sample papers

None of the sample papers uses an auto-numbered sub-figure package. 1409.0473v7 Fig. 3 remains hand-typed `(a)`…`(d)` in minipages.

## Found

2026-11-09 (deferred list), re-checked 2026-11-23; closed 2026-12-10.
