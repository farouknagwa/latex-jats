# Closed: inventory now counts minipage (and tabular) image panels

**Status.** Closed 2026-12-07. `inventory.py` counts walker-style image panels, so the figures check fails if those panels are lost.

## What the tool does now

- Inside a `figure`, two or more `minipage`/`parbox` boxes that each contain `\includegraphics` add that many to `subfigures`. `\iffalse` is skipped.
- A `tabular`/`tabularx`/`array` image grid inside a figure (images plus short panel letters) also adds its image cells to `subfigures`. Those grids are subtracted from `tabulars` so CHK-04 cell bags stay honest.
- `fidelity.py` still requires `len(subs) >= inv["subfigures"]`.

## Residual

A single image minipage is not a panel grid (same as the walker). Nested figures from sub-figure packages were already counted.

## Sample papers

- **1409.0473v7, Figure 3**: inventory reports 4 minipage panels; XML is a `<fig-group>` with 4 sub-figures.
- **1406.2661v1, Figures 1 and 2**: inventory counts the tabular grids as sub-figures (see `image-grid-in-tabular-becomes-table-inside-figure.md`).

## Found

2026-11-09; closed 2026-12-07.
