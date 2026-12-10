# Closed: tabular image grids become fig-groups

**Status.** Closed 2026-12-07. A figure whose `tabular` is only images and short panel letters is split into a `<fig-group>`. Real data tables inside figures stay tables.

## What the tool does now

- After pandoc, `jats_walk._figure` looks at tables inside the figure. If every cell is an image, a short panel letter (`(a)`, `a)`), a spacer such as `\dots`, or empty, each image cell becomes `<fig fig-type="subfigure">` with a `<graphic>` and the paired letter as `<label>`.
- Leftover tokens in that figure (including `\label{fig:...}`) are walked while the fig-group is open, so the figure label is registered.
- Pandoc's default Image caption `"image"` is not treated as panel text.
- Inventory subtracts these grids from `tabulars` so CHK-04 does not expect table cells for them.

## Residual

A mixed table (images plus data cells that are not panel letters) stays a `<table-wrap>` inside the `<fig>`. That is still the right markup for a real table in a figure.

## Sample papers

- **1406.2661v1, Figure 1**: 4 images and a `\dots` column → `<fig-group>` with 4 sub-figures `(a)`–`(d)`. Printed Table 1 / Table 2 keep `tab1` / `tab2` (no spare inner table ids).
- **1406.2661v1, Figure 2**: 2×2 image grid → `<fig-group>` with 4 sub-figures.

## Found

2026-11-09; closed 2026-12-07.
