# Heading-number settings shown to the structure model are incomplete

**Summary.** The structure model decides the printed number of every heading, so it is shown the source lines that change how headings are numbered. The filter that picks those lines is narrow, so some settings that change the printed numbers never reach the model.

## What happens

- `structure.py` builds a payload part called "PREAMBLE LINES THAT AFFECT HEADING NUMBERS".
- It goes through the preamble of `main_flat.tex` one line at a time. A line is kept only if two things are both true:
  - it holds one of `\renewcommand`, `\setcounter`, `\numberwithin`, `\counterwithin` or `\titleformat`;
  - it contains one of the words `section`, `chapter`, `paragraph`, `part` or `appendix`.
- Inside the body, only `\setcounter{..}{..}` within the first 300 characters after a heading is shown, next to that heading.
- Everything else that changes heading numbers is not shown. The model has to guess the printed number from the heading list alone.

## When it happens

These inputs change heading numbers but are not shown to the model:

- `\setcounter{secnumdepth}{N}`: decides which levels get a number at all. "secnumdepth" does not contain any of the filter words. `\addtocounter{secnumdepth}` is missed as well.
- `\def\thesection{...}`, `\gdef\thesection`, `\let\thesection...`: the line filter only knows `\renewcommand`.
- `\renewcommand\@seccntformat[1]{...}`: changes how the number is printed next to the title (for example "§1." or "1 –"). The name does not contain "section".
- `\addtocounter{section}{..}` and `\stepcounter{section}`: they change the next number, but they are not in the command list.
- A setting spread over several lines: only the line with the command name is kept. A definition like `\renewcommand{\thesubsection}%` with its body on the next line arrives cut off.
- A setting anywhere in the body other than right after a heading. Examples are `\setcounter{section}{0}` before an appendix that is not straight after a heading, or `\renewcommand\thesection{\Alph{section}}` placed after `\appendix`.
- Settings inside a local `.sty` or `.cls` file: only the preamble of `main_flat.tex` is read, not the style or class files.
- Package options that change numbering, for example `\usepackage[...]{titlesec}` or `\usepackage[title]{appendix}`.

## Example

```latex
\setcounter{secnumdepth}{1}                % only \section is numbered: not shown
\makeatletter
\def\thesubsection{\arabic{subsection}}    % \def: not shown
\renewcommand\@seccntformat[1]{\S\csname the#1\endcsname.\quad}  % not shown
\makeatother
\renewcommand{\thesection}%                % shown, but cut to this one line
  {\Roman{section}}
```

With these lines the PDF prints "§I." with unnumbered subsections. The model sees only `\renewcommand{\thesection}%`.

## Effect on the output

- The `printed_label` / `label` the model returns may not match the PDF. Examples: numbers given to levels that the PDF leaves unnumbered, the wrong number style, or a missing "§" form.
- Section `\ref`s inherit the wrong numbers.
- The structure checks only test that the labels are consistent with each other, not that they match the PDF. A wrong but consistent numbering is accepted at this stage.

## Sample papers affected

None of the 6 sample papers is affected.

- The filter keeps lines only in 2610.35187v1: `\titleformat*{\section}{\large\bfseries}` and `\titleformat*{\subsection}{\it}`. These change only the font, and they are shown correctly.
- No paper's `main_flat.tex` has `secnumdepth`, a `\def`/`\let` of a `\the...` heading counter, `\@seccntformat`, or a body counter change on a heading counter.
- 1801.00862v3 uses `quantumarticle.cls`, which sets `secnumdepth` to 3 and redefines `\thesection` etc. The structure stage does not see this, but the values are the LaTeX defaults, so the numbers come out right. The paper's numbers 1 … 8 and 3.1, 6.1 … 6.11 match.
- 2106.09685v2 has `\def\secref`, `\def\sectionautorefname` and similar. These are reference wording, not numbering, and the filter correctly ignores them.

## Found

2026-11-23

## Possible direction

The settings could be collected by what they act on (any heading counter, `secnumdepth`, `\the<counter>`, `\@seccntformat`), whatever command sets them. Each setting would then be shown whole, together with its position in the document, and local style/class files would be included.
