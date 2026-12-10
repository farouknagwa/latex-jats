# Some counter commands for equations, footnotes, figures and sections are not followed

**Closed 2026-12-07** for preamble `\setcounter{equation}`, `\counterwithout{equation}`, counter-only macros (`\skipeq`), and `\footnote[n]` (except `[0]`, which stays the 1404 MSC skip). Custom `\thefigure` / `\thetable` formats and section numbers remain open.

**Summary.** Equations, figures, tables and footnotes follow most of the source's counter commands, so their numbers match the PDF. A few commands and places are still not covered. A paper that uses one of them can get numbers in the XML that differ from the PDF, or numbers decided by the model instead of computed by code.

## What happens

- **Equations.** `normalize` follows `\setcounter`/`\addtocounter`/`\stepcounter`/`\refstepcounter{equation}` in the body, `\numberwithin`/`\counterwithin{equation}{...}` and a few `\renewcommand{\theequation}` formats. However:
  - `\setcounter{equation}{n}` (or `\addtocounter`) written in the **preamble** is not applied; only `\numberwithin` and `\theequation` are read from the preamble.
  - `\counterwithout{equation}{section}` is not recognised, so numbering stays per section.
  - `\renewcommand{\theequation}{...}` formats other than the few known shapes are ignored silently.
- **Footnotes.** `\setcounter{footnote}` and `\addtocounter{footnote}` are followed, but `\stepcounter{footnote}` and `\refstepcounter{footnote}` are not.
- **Figures and tables.** When the source has `\renewcommand{\thefigure}` / `\thetable` or similar custom numbering, the numbers are decided by the model, not computed by code from the format.
- **Sections.** Section numbers come from the structure model, which is shown the counter lines (see `heading-number-settings-shown-to-structure-model-are-incomplete.md`); they are not computed by code.
- **Through a macro.** A counter command used only inside the author's macro (for example `\newcommand{\skipeq}{\addtocounter{equation}{1}}` then `\skipeq`) is not followed for equations, because counter tracking runs on the text before macro uses are expanded.

## When it happens

Any paper with one of the commands above: a preamble `\setcounter{equation}{..}`, `\counterwithout`, `\stepcounter{footnote}`, a custom `\thefigure`/`\thetable` format, or a counter command hidden in a macro.

## Example

```latex
\setcounter{equation}{9}            % preamble: first equation should be (10)
\newcommand{\skipeq}{\addtocounter{equation}{1}}
\begin{document}
\begin{equation} a=b \end{equation} % PDF: (10)   tool: (1)
\skipeq
\begin{equation} c=d \end{equation} % PDF: (12)   tool: (2)
\stepcounter{footnote}
Text\footnote{Note.}                % PDF: 2      tool: 1
\end{document}
```

## Effect on the output

Equation or footnote labels, and every `\ref` to them, differ from the PDF from the first such command on. For custom figure/table/section formats the numbers depend on the model and are not guaranteed by code.

## Sample papers affected

None of the 6 sample papers uses any of these commands.

## Found

2026-11-23

## Possible direction

Extend the existing source-order counter tracking to the missing commands and places (preamble, `\counterwithout`, footnote step commands, commands inside macro uses), and parse simple custom `\the<counter>` formats in code before falling back to the model.
