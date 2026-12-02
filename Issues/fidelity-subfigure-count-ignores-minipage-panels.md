# The fidelity figure check does not count minipage panels as sub-figures

**Summary.** The inventory counts sub-figures only when a sub-figure package is used. Panels built from minipages are counted as zero, so the figure check cannot notice if such panels are lost or merged.

## What happens

- `inventory.py` counts `subfigures` in the source as the number of `subfigure` environments, `\subfloat` and `\subcaptionbox`, and nothing else.
- `fidelity.py` ("figures" check) passes when the XML has at least that many `<fig>`s inside `<fig-group>`s, together with the figure, image and caption counts.
- The walker, though, also builds a `<fig-group>` from two or more minipages that hold images (`src/jats_walk.py`, `_figure`). For those figures the source count is 0, so any number of sub-figures in the XML passes, including 0.
- The image count (`graphics`) is still compared, so lost images are caught. A panel that keeps its image but loses its sub-figure structure or its label is not caught.

## When it happens

A figure made of `minipage` (or similar box) panels with images, instead of a sub-figure package. This is very common in arXiv sources.

## Example

```latex
\begin{figure}
  \begin{minipage}{.48\linewidth}\includegraphics{left}\end{minipage}
  \begin{minipage}{.48\linewidth}\includegraphics{right}\end{minipage}
  \caption{Two panels.}
\end{figure}
% inventory: subfigures = 0, so the check accepts the XML with or without the two sub-figures
```

## Effect on the output

The output itself is not changed. The gap is in verification: a regression that turns minipage panels back into one flat figure, or drops their labels, would still be reported as ACCEPTED.

## Sample papers affected

- **1409.0473v7, Figure 3**: four minipage panels with "(a)" … "(d)". The XML is right today: a `<fig-group>` with 4 sub-figures labelled (a)–(d). But the inventory counts 0 sub-figures, so the check would pass even if they were lost.
- 1406.2661v1 and 2610.35187v1 have minipages, but not as image panels of one figure. The other papers have none.

## Found

2026-11-09 (deferred list), re-checked 2026-11-23

## Possible direction

The source count could follow the same rule the walker uses to make panels (two or more image-holding boxes in one figure). The panel labels could also be compared, not only the number of panels.
