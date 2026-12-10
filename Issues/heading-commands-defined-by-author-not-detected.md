# Heading commands defined by the author are not detected

**Summary.** Author-defined heading macros that `latex_digest` lists in `heading_commands` are now seen by `structure` (and by the shared heading finder). The test paper `1406.2661v1_authorheads` proves this: eight author commands were listed, the headings came out with the correct titles, roles and numbers, and the paper was ACCEPTED. The remaining gap is heading commands that come from a document class or package whose file is not in the archive, for example KOMA-Script's `\addsec`. Schema 4 lets the model list such a command with `origin: class-knowledge` and `package`; code checks that this class/package is loaded and that its file is absent. Code does not check the command's meaning (`produces`, `starred`, title flags): the PDF heading check is the evidence. There is no class-command list in the code.

## What happens

- `03_latex_digest` records the author's heading macros in `heading_commands` (name, the standard command they produce, title flags, and so on). The shared finder in `src/headings.py` treats the seven standard LaTeX heading commands (`\part`, `\chapter`, `\section`, `\subsection`, `\subsubsection`, `\paragraph`, `\subparagraph`) plus each verified `heading_commands` row as headings. `structure.py` passes the digest into that finder, so those author macros are sent to the structure model and get a decision about level, role and printed number.
- On `1406.2661v1_authorheads` the digest listed eight commands (`\mysection`, `\mysubsec`, `\topic`, `\chain`, `\heading`, `\finalsec`, `\ssec`, `\acksec`). `04_structure/structure.json` has the same ten headings as the original 1406 paper, with the acknowledgments role set correctly, and the paper was ACCEPTED on 1 Dec 2026.
- A heading command that is not in the standard list and is not listed in `heading_commands` is still missed. `structure` never sends it to the model, so it gets no decision about its level, role or printed number. Class-specific commands such as KOMA-Script's `\addsec`, `\addchap` and `\minisec`, or an extra level a local style file defines (for example `\subsubsubsection`) fall here unless the digest describes them. When the digest does list a class-knowledge row, code checks only that the named package is loaded and that its file is not in the archive; the row's meaning fields are not verified. The same miss holds for an author macro the digest failed to list.
- The author's macros are expanded later, in `normalize`. By then the structure decisions are already fixed. A heading that was not in the finder's list may reach pandoc as a plain `\section{...}` (or similar) with no heading token, or may not be a heading to pandoc at all.

This remaining case was traced by reading the code. No current sample paper uses a class-specific heading command that the digest does not list, so the exact XML such a heading produces has not been observed in the sample outputs. A unit fixture (`test_heading_finder.FinderForms.test_class_knowledge_addsec_is_found`) shows that a `class-knowledge` row for KOMA `\addsec` with `package: scrartcl` is found; code still does not verify that row's meaning.

## When it happens

- The paper uses a class or package with its own heading commands (KOMA-Script `scrartcl`/`scrreprt`, `memoir`, publisher classes), and those commands are not in `heading_commands`.
- A local `.sty`/`.cls` defines a new heading level and the paper uses it, and the digest does not list it.
- An author macro whose body is a heading command is missing from `heading_commands` (the digest missed it).

Author macros that the digest does list are no longer in this gap.

## Example

```latex
% Remaining gap: a class-specific command not in heading_commands
\documentclass{scrartcl}
\begin{document}
\section{Introduction}      % seen: standard command
\addsec{Data availability}  % KOMA-Script: not a known heading command unless the digest lists it
\end{document}
```

The earlier author-macro example (`\newcommand{\mysec}[1]{\section{#1}}` then `\mysec{Results}`) is the case the test paper covers, and it is handled when the digest lists the command.

## Effect on the output

For a heading command that is still missed:

- The heading may be missing its printed number in JATS (`<label>`), so the XML numbering differs from the PDF from that heading on.
- A `\ref` to such a heading may resolve with no number.
- Its role is not decided: an acknowledgments or appendix heading made by such a command stays an ordinary body section, not `<ack>` or `<app>`.
- If such a heading is the first heading of the body, the place where the article body starts (`first_body_heading`) may be chosen wrongly.
- The fidelity checks that still rely on the same command list as the finder will not flag the gap for a command the finder does not see.

## Sample papers affected

None. None of the 6 arXiv sample papers uses a class-specific heading command outside the digest. The local style files of 1406.2661v1 (`nips14submit_e.sty`) and 1409.0473v7 (`iclr2015.sty`) define `\subsubsubsection`, but neither paper uses it.

The test paper `1406.2661v1_authorheads` writes its headings through eight author commands. That author-macro case is closed on this paper: the digest listed all eight, structure assigned the same roles and titles as in 1406.2661v1, and the paper was ACCEPTED.

## Found

2026-11-23. Updated 2026-12-02 after checking the 1 Dec 2026 outputs, the current finder (`src/headings.py`, `structure.py`), and the schema-4 class-knowledge package check (`latex_digest.py`).

## Possible direction

The digest already asks the model to name class-knowledge commands. A real check of their meaning would need evidence other than the model's knowledge (the class file in the archive, or a PDF heading match tied to that command). No class-command dictionary belongs in the code.
