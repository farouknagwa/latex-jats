# Closed: caption word order and unmapped equation labels

**Status.** Closed 2026-12-07. CHK-02 now compares paired captions as sequences and fails the paper when a source display `\label` has no matching `disp-formula` id.

## What the tool does now

- After a source caption is paired with its XML caption (still by word bag, threshold 0.75), CHK-02 also runs `_seq_source_deletions` on the two word lists. Same words in a different order fail the paper.
- Display `\label`s are matched to `disp-formula` ids in `body` and in `app` / `app-group` (not `fig` / `table-wrap` / `ref-list`). Two `\label`s on one `align` that share one XML id (2610.35037 `eq:valsom` with `eq:inesommevaluation`) count as mapped. A remaining unmatched label is a CHK-02 error.

## Residual

None for caption sequence or dropped display labels. A label whose XML id is missing entirely still fails, which is the intended gate.

## Sample papers

- 1409.0473v7: `eq:annotation` in the appendix maps to `disp0177`; `main_unmapped_labels` is 0.
- 2610.35037v1: two labels on one align share `disp0151`; the paper is ACCEPTED.
- Caption sequence: no sample had swapped words; unit tests cover the swap.

## Found

2026-11-09; closed 2026-12-07.
