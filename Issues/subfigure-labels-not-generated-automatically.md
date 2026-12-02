# Sub-figure labels that LaTeX numbers automatically are not generated

**Summary.** With `subcaption`, `subfig` or `subfigure`, LaTeX prints "(a)", "(b)", ... under each panel by itself, with no letter in the source. The JATS sub-figures get no `<label>` in that case.

## What happens

- In `src/jats_walk.py` (`_figure` and `_panel`), a figure with two or more panels becomes a `<fig-group>` with one `<fig fig-type="subfigure">` per panel.
- A sub-figure gets a `<label>` only when the source has the panel letter written as text, in its own small text block next to the panels ("(a)" in a minipage). The function `_panel_label_div` pairs these.
- When the letters are produced by the sub-figure package's counter (`\subcaption`, `\subfloat[...]`, `subfigure` environment), there is no such text. The sub-figure's `<label>` stays empty, even though the PDF prints "(a)", "(b)".
- The sub-figure ids (`fig3-a`, `fig3-b`) are only internal ids, not printed labels.

## When it happens

Any figure using an auto-numbered sub-figure mechanism:

- `\begin{subfigure}...\caption{...}\end{subfigure}` (subcaption)
- `\subfloat[...]{...}` (subfig)
- `\subcaptionbox{...}{...}`
- the older `\subfigure[...]{...}` package

It also covers the package options that change the letter style (for example `\captionsetup[sub]{labelformat=simple}` or `\renewcommand\thesubfigure{\Roman{subfigure}}`). These are not followed either.

## Example

```latex
\begin{figure}
  \begin{subfigure}{.45\linewidth}\includegraphics{a}\caption{Train}\label{fig:a}\end{subfigure}
  \begin{subfigure}{.45\linewidth}\includegraphics{b}\caption{Test}\end{subfigure}
  \caption{Loss curves.}
\end{figure}
% PDF: "(a) Train   (b) Test   Figure 1: Loss curves."
% JATS: <fig fig-type="subfigure"> with caption "Train" and no <label>(a)</label>
```

## Effect on the output

- The panel letters printed in the PDF are missing in the XML.
- References such as "Figure~\ref{fig:a}" (printed "Figure 1a") may not get the panel letter. This has not been checked separately.
- The words check does not notice, because the letters are not words in the source.

## Sample papers affected

None of the 6 sample papers uses an auto-numbered sub-figure package. 1409.0473v7 Fig. 3 has hand-typed "(a)" … "(d)" in minipages, and these are paired correctly (`<label>(a)</label>` … `(d)`). The deferred list recorded the gap on papers no longer in the sample (1312: 7 panels, 2203: 2 panels).

## Found

2026-11-09 (deferred list), re-checked 2026-11-23

## Possible direction

When a panel comes from a sub-figure package, its label could be generated from the sub-figure counter, the same way float numbers are computed from source counters. Any format the source sets for that counter would be honoured.
