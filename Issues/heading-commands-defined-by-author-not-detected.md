# Heading commands defined by the author are not detected

**Summary.** Author-defined heading macros that `latex_digest` lists in `heading_commands` are now seen by `structure` (and by the shared heading finder). The test paper `1406.2661v1_authorheads` proves this. When a class-knowledge row names a package whose `.cls`/`.sty` **is in the archive**, `heading_field_problems` now checks `produces` / `starred` / `title_arg_n` from that file (fixture: `dummycls.cls` `\addsec`). When the file is **absent**, code still only checks that the package is loaded; it does not invent KOMA meaning. There is no class-command dictionary. A command the digest omits is still missed.

## What happens

- `03_latex_digest` records the author's heading macros in `heading_commands` (name, the standard command they produce, title flags, and so on). The shared finder in `src/headings.py` treats the seven standard LaTeX heading commands (`\part`, `\chapter`, `\section`, `\subsection`, `\subsubsection`, `\paragraph`, `\subparagraph`) plus each verified `heading_commands` row as headings. `structure.py` passes the digest into that finder, so those author macros are sent to the structure model and get a decision about level, role and printed number.
- On `1406.2661v1_authorheads` the digest listed eight commands (`\mysection`, `\mysubsec`, `\topic`, `\chain`, `\heading`, `\finalsec`, `\ssec`, `\acksec`). `04_structure/structure.json` has the same ten headings as the original 1406 paper, with the acknowledgments role set correctly, and the paper was ACCEPTED on 1 Dec 2026.
- A heading command that is not in the standard list and is not listed in `heading_commands` is still missed. Class-specific commands such as KOMA-Script's `\addsec` fall here unless the digest describes them. When the digest lists a class-knowledge row and the class file is in the archive, meaning fields are verified from that file. When the file is absent, only the load check runs; PDF heading recall is the evidence for meaning.
- The author's macros are expanded later, in `normalize`. By then the structure decisions are already fixed. A heading that was not in the finder's list may reach pandoc as a plain `\section{...}` (or similar) with no heading token, or may not be a heading to pandoc at all.

A unit fixture finds `\addsec` from a digest row (`test_heading_finder`). Meaning of that row is verified only when `scrartcl.cls` (or a stub) is in the archive.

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
