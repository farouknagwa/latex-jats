# Task: figure numbers and ambiguous equation mentions

A LaTeX article has been converted to JATS. You receive:

1. The LaTeX lines that set or restyle figure and section counters, in order.
2. The figures in document order, each with the labels of the sections that
   contain it and the start of its caption.
3. How the running text mentions figures ("Fig. 1.1", "Figure 5.2", ...).
4. Equation mentions such as "(1.3)" that could not be linked automatically,
   each with its context and the candidate formulas carrying that number.

## Figures

Give every figure the number the PDF prints under it (`number`, e.g. `1.1`,
`5.2`, `3`). Work it out the way LaTeX does: `\thefigure` as redefined, the
figure counter reset by `\setcounter{figure}{0}` where those lines appear, the
section counter values set by hand. Use the text's own mentions to confirm:
the text was written against the printed numbers. Every figure gets exactly
one number and no two figures share a number.

## Equation mentions

For each mention, return the id of the formula it refers to, or an empty
`target_id` when it is not a reference to a formula of this article — for
example "formula (67.7) in [3]" or "relations (9.2) and (9.3) from [12]" refer
to equations of the cited work. When two formulas of this article carry the
same number, choose the one the sentence is about (usually the one in the same
section, nearest before the mention). Give a short `reason`.
