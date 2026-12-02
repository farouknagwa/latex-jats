# Theorem numbers do not follow the source's counter commands

**Summary.** The tool prints the numbers the PDF prints for equations, figures, tables and footnotes, following the source's counter commands. For theorem-like statements (Theorem, Lemma, Definition, ..., and Algorithm) it does not: it simply counts them one by one. A paper that changes a theorem counter by hand gets numbers in the XML that differ from the PDF.

## What happens

- The `macros` stage builds the theorem table from the preamble: for each environment, its printed name, the counter it uses (its own, or a shared one such as `\newtheorem{lemma}[theorem]{Lemma}`), an optional `[section]` reset, and whether it is numbered. Counter aliases (`\newaliascnt`) appear in the table as the shared counter.
- The walker (`src/jats_walk.py`) numbers each statement by adding 1 to its counter. It resets the counter at a top-level section, and adds the section number as a prefix, only when the environment was declared with `[section]` or `[chapter]` in `\newtheorem`.
- Nothing reads `\setcounter`, `\addtocounter`, `\stepcounter` or `\refstepcounter` on a theorem counter. In `normalize`/`body` these commands are treated as layout and dropped (or would be left to the model), so they never move the count.
- `\numberwithin{theorem}{section}`, `\counterwithin`, `\counterwithout`, a reset at subsection level, and `\renewcommand{\thetheorem}{...}` are not followed either.

## When it happens

- `\setcounter{theorem}{4}` or `\addtocounter{lemma}{2}` anywhere in the preamble or body (for example, to continue numbering from another paper or to skip numbers).
- `\stepcounter` / `\refstepcounter` on a theorem counter.
- `\numberwithin{theorem}{section}` (or `subsection`), `\counterwithin`, `\counterwithout` instead of `\newtheorem{...}[section]`.
- `\renewcommand{\thetheorem}{\thesection.\arabic{theorem}}` or another custom format.
- The same applies to a counter shared by several environments, and to an alias counter.

## Example

```latex
\newtheorem{theorem}{Theorem}
\newtheorem{lemma}[theorem]{Lemma}
\numberwithin{theorem}{section}
\begin{document}
\section{Setup}
\setcounter{theorem}{4}
\begin{lemma} ... \end{lemma}     % PDF: Lemma 1.5   tool: Lemma 1
\begin{theorem} ... \end{theorem} % PDF: Theorem 1.6 tool: Theorem 2
\end{document}
```

## Effect on the output

- `<statement><label>` numbers differ from the PDF from the first counter command on, and every `\ref` to those statements shows the wrong number.
- The rule that output numbers equal the PDF's numbers holds for equations, figures, tables and footnotes, but not for theorem-like statements in these cases.

## Sample papers affected

None of the 6 sample papers. None uses `\setcounter`, `\addtocounter`, `\stepcounter`, `\numberwithin` or `\counterwithin` on a theorem counter. 2610.35037v1 shares one alias counter (`dummy`) across all its statements, and its labels (Definition 1 ... Theorem 13) match the PDF.

## Found

2026-11-23

## Possible direction

Follow theorem counter commands in source order the way equation numbering already does: track them in `normalize`, carry them past pandoc as tokens, and let the walker apply them to the shared counter, with section/subsection resets and prefixes taken from the heading where they apply.
