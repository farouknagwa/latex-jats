# A heading command whose first mandatory argument is not the title is read wrongly

**Closed 2026-12-07.** `HeadingCommand.title_arg_n` (default 1) names which mandatory argument is the title. The digest verifier accepts `other-arg` when that argument lands in the produced title; the finder skips the earlier mandatory groups. `\topic{label}{title}` is `title_arg_n` 2. Live authorheads `\topic[nets]{…}` is unchanged (optional first argument, title is still the first mandatory).

**Summary.** The digest describes an author heading command with a few flags: whether it takes a title argument, an optional short title, or a fixed title. It cannot say *which* mandatory argument is the title. A command such as `\topic{label}{title}`, whose first braced argument is a label key and whose second is the title, is therefore read as if its first argument were the title.

## What happens

- `03_latex_digest` lists each author heading command in `heading_commands`, with fields such as `title_arg`, `short_arg`, `fixed_title`, `title_after_call`, `prefix` and `suffix`.
- The shared heading finder (`src/headings.py`) reads a call by those flags: an optional `[..]` when `short_arg` is set, then the first braced argument as the title.
- There is no field for "the title is argument 2 of 2" or "argument 1 is a label key". So for a command with a non-title mandatory argument before the title, the finder takes argument 1 as the title, and the real title is left in the text after the call.
- The other consumers of the finder (structure, normalize, the fidelity checks) then work with that wrong title.

## When it happens

When a paper defines a heading command with more than one mandatory argument and the title is not the first one, for example:
`\newcommand{\topic}[2]{\section{#2}\label{sec:#1}}`, or a command that takes a short label, an icon name or a colour before the title.

## Example

```latex
\newcommand{\topic}[2]{\section{#2}\label{sec:#1}}
\begin{document}
\topic{gan}{Adversarial nets}
\end{document}
```

The finder reads the title as `gan`. `Adversarial nets` stays in the text after the call. The label key `gan` is also left in the word stream of the order check (CHK-02), which counts it as a source word missing from the XML.

## Effect on the output

- The heading's title in the structure decisions is the label key, not the printed title, so the XML title can be wrong.
- The order check (CHK-02) and the `words` check see the label key as text the XML lost, so a correct paper can be quarantined.
- The PDF heading check would likely report the printed title as missing.

## Sample papers affected

None. None of the 6 sample papers, the test paper `1406.2661v1_authorheads` or the 27-paper corpus checked on 7 Dec 2026 (the corpus has not been rechecked for the 28 simulation papers built since; they are generated from the six samples) defines a heading command whose first mandatory argument is not the title.

## Found

2026-11-29

## Possible direction

Let the digest name the title's argument position (and which other arguments are labels or layout), and let the digest verifier check by a probe expansion that the named argument is the one that lands in the sectioning command's title braces. The finder and the order check would then use that position.
