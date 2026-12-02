# An image grid laid out with a tabular becomes a table inside the figure

**Summary.** Authors often arrange the panels of a figure in a `tabular`, with the images in one row and the panel letters ("(a)", "b)") in the row below. The tool keeps that tabular as a `<table-wrap>` inside the `<fig>`, instead of treating each image as a sub-figure with its letter.

## What happens

- `tabular` is read by pandoc as a table, whatever it holds.
- In `src/jats_walk.py`, the sub-figure logic (`_figure`) looks for nested figures or minipage-like blocks that hold images. A table is neither, so the figure is not split into panels.
- The figure is written as one `<fig>` containing a `<table-wrap>` (with its own internal id, e.g. `tab1`). The cells hold `<inline-graphic>` images, and the panel letters are separate text cells.
- The panel letters are not tied to their images. If the caption spells out the panels ("a) MNIST b) TFD ..."), that text stays in the caption as is.

## When it happens

A `figure` whose content is a `tabular` (or `tabularx`, `array`) with `\includegraphics` in the cells. It is most common with a row of images followed by a row of letters, or with each cell holding an image and its letter.

## Example

```latex
\begin{figure}
\begin{tabular}{cc}
  \includegraphics{mnist} & \includegraphics{tfd} \\
  a) & b) \\
\end{tabular}
\caption{Samples. a) MNIST b) TFD}
\end{figure}
```

Current output, simplified:

```xml
<fig id="fig2"><label>Figure 2</label><caption>...</caption>
  <table-wrap id="tab3"><table><tbody>
    <tr><td><inline-graphic xlink:href="mnist.png"/></td><td><inline-graphic xlink:href="tfd.png"/></td></tr>
    <tr><td>a)</td><td>b)</td></tr>
  </tbody></table></table-wrap>
</fig>
```

## Effect on the output

- A figure is marked up as a table inside a figure. That is valid JATS, but it does not say what the content is. Panels are not `<fig fig-type="subfigure">`, and letters are not `<label>`s.
- Images inside the table are `<inline-graphic>`, not `<graphic>`.
- The inner `<table-wrap>` uses up a table id (`tab1`, `tab3`), so internal table ids no longer follow the printed table numbers. The printed labels stay right: Table 1 = `tab2`, Table 2 = `tab4`.
- Nothing is lost: all images, letters and caption words are present, and the figure label and number are correct.

## Sample papers affected

- **1406.2661v1, Figure 1**: 4 images in a 5-column tabular (one column is `\dots`), letters "(a)" … "(d)" in the second row. Output is `<fig id="fig1">` with `<table-wrap id="tab1">`.
- **1406.2661v1, Figure 2**: 4 images in a 2×2 grid with "a)" … "d)" rows. Output is `<fig id="fig2">` with `<table-wrap id="tab3">`.
- The other 5 papers have no figure laid out with a tabular.

## Found

2026-11-09 (deferred list), re-checked 2026-11-23

## Possible direction

A table inside a figure whose cells hold only images and short panel markers could be read as a panel grid. Each image would become a sub-figure, paired with the marker in the same column. Real data tables inside figures would stay tables.
