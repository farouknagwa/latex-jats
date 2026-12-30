# Task: decide the heading structure of a LaTeX article for JATS

You receive the headings of one scientific article written in LaTeX (an arXiv
source), in document order, with the preamble lines that restyle heading
numbers, the structural markers of the body, and the first words under each
heading. Decide, for every heading, how it becomes a JATS `<sec>`.

A heading may be written through an author command. The line shows the standard
heading it produces and how it was written in the source (`written as
\mysection{...}`). Decide it like any other heading, from the produced command
and the title.

## What to return for each heading (by its id)

- `role`
  - `section`: an ordinary part of the article body.
  - `appendix`: a heading after `\appendix`, or one titled as an appendix.
  - `ack`: acknowledgements (any spelling), funding thanks.
  - `drop`: a heading that is not part of the article's structure at all, e.g. a
    hand-made table of contents heading. Give the `reason`. Never drop a heading
    that has article text under it.
- `level`: 1 for the top level of the article, 2 for the subsections of a level-1
  heading, and so on. Judge from how the author numbers and uses the headings,
  not from the command name alone: in `report`/`book` classes `\section` may be
  the top level; a `\subsection*` titled "§ 1." under a `\section` is level 2; a
  `\subsection*` numbered "4.1" that sits under "§ 4." is level 3.
- `printed_label`: the number exactly as the PDF prints it.
  - For a starred heading (`\section*`, `\subsection*`) the number, if any, is
    typed inside the title itself: move it into `printed_label` exactly as
    written, converting LaTeX to the characters it prints (`\S` → `§`, `\,` →
    nothing), e.g. `\S \, 1. General Axioms` → `§ 1.`, title `General Axioms`.
  - For a numbered heading (no star) give the number LaTeX would print, using
    the preamble's `\renewcommand{\thesection}` style (e.g. `\Roman{section}` →
    `I`, `II`) and every `\setcounter` shown before it — even when the result
    looks wrong.
  - Empty when the heading prints no number (Acknowledgements, most starred
    headings without a typed number).
- `label`: the number JATS will carry — the printed one, made consistent:
  - the same style as printed (Roman stays Roman, `§` stays), never a trailing
    full stop (`§ 1.` → `§ 1`, `3.1.` → `3.1`);
  - in unbroken sequence at its level: when the author's hand-set counters make
    the printed numbers skip or repeat (printed `I`, `II`, `VI`), give the
    corrected number (`III`) here and keep `VI` in `printed_label`;
  - a dotted number starts with its parent's number (`4.1` under `§ 4`).
  An automatic check rejects labels that skip, repeat or do not match their parent.
- `title_latex`: the title without its number, copied **character for
  character** from the source title (keep its LaTeX, math and spacing as
  written). Only cut the number off the start; never reword, translate, fix
  typos or drop words.

Also return `first_body_heading`: the id of the first heading that starts the
article body (everything before it — title, authors, abstract, a contents list
— is front matter handled elsewhere).

## Rules

- Answer every heading id exactly once, in order.
- The words of `printed_label` + `title_latex` must be exactly the words of the
  source title for a starred heading; for an unstarred heading `title_latex` alone must
  hold them. An automatic check enforces this and rejects the reply otherwise.
- Levels never skip: a heading is at most one level below the heading it sits
  under, whatever its command (a `\paragraph` straight under a `\section` is
  level 3, not 4). A skipped level is closed automatically to previous + 1.
- Level follows the label's depth the same way through the whole paper,
  appendices included: if `2.1` is level 2 then `A.1` is level 2 and `A` is
  level 1, even when the appendix uses other commands. An automatic check
  rejects a reply whose dotted labels sit at inconsistent levels.
- Use `notes` only for something a later stage must know; otherwise leave empty.
