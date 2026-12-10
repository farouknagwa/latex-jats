# Closed: theorem counters follow setcounter / numberwithin in source order

**Status.** Closed 2026-12-07 for `\setcounter`, `\addtocounter`, `\stepcounter`, `\refstepcounter`, `\numberwithin`, `\counterwithin`, and `\counterwithout` on theorem counters. Custom `\renewcommand{\thetheorem}` formats are still in `other-numbering-counter-commands-not-followed.md`.

## What the tool does now

- `normalize.rewrite_thm_counters` turns those commands into `\jatsThmCnt{op}{name}{val}` on the digest preamble and on the body (including paper-preamble copies prefixed onto the body). LAYOUT no longer drops them.
- The walker applies them in source order: set/add/step the shared counter, switch `number_within`, consume `\theformat` when the argument is a known pattern (`\arabic`, `\thesection.\arabic`, `\fnsymbol`, …).
- Statement printed-number match uses `compact_label_found` so `Theorem1` is not accepted as a prefix of `Theorem1.5`.

## Residual

- `\renewcommand{\thetheorem}{...}` and other custom formats: `other-numbering-counter-commands-not-followed.md`.
- Unknown `\theformat` bodies are ignored (the statement still increments).
- Counter commands hidden inside author macros that the digest does not expand are still not seen.

## Sample papers

None of the six samples used these commands on theorem counters. The live case is `1406.2661v1_authorheads`: ProbeLemma 1.5 and ProbeTheorem 1.6 after `\numberwithin` + `\setcounter{4}` in the Introduction, ACCEPTED 2026-12-07.

## Found

2026-11-23; closed 2026-12-07.
