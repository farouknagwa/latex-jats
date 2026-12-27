# Closed: heading-number settings are collected whole by target

**Status.** Closed 2026-12-10. The structure payload lists whole heading-number commands (brace-matched), not one-line filters. Targets are heading counters, `secnumdepth`, `\the<counter>`, and `\@seccntformat`. Body positions and local `.sty`/`.cls` files are included. `usepackage` option lines for `titlesec` / `appendix` are shown raw. There is still no in-code printed-number engine.

Live `structure.json` caches are unchanged until a paid `structure --update` (gated; not run with this change). Existing papers still short-circuit on the on-disk reply when headings have not changed.

State on 27 Dec 2026: the stored `structure` replies of the six arXiv samples and `_authorheads` are still the ones of 6 Dec 2026 (call logs of that date); the simulation papers built since 22 Dec were asked with the current prompt. No paid `structure --update` has been run on the older seven.

## What the tool does now

- `structure.collect_heading_number_settings` reads `\renewcommand`/`\def`/`\let`/`\setcounter`/`\numberwithin`/`\titleformat` (and related) when they act on those targets.
- Multi-line `\renewcommand{\thesection}% … {…}` arrives as one command.
- The Issue fixture (`secnumdepth`, `\def\thesubsection`, `\@seccntformat`, Roman `\thesection`, `\usepackage[title]{appendix}`) is in the payload whole.

## Residual

- Unknown class files that are not in the archive are still unseen (PDF heading recall remains the check).
- A paid structure replay is needed only if `structure.json` is rebuilt.

## Found

2026-11-23; closed 2026-12-10.
