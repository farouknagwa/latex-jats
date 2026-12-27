# Closed: structure prompt matches verbatim printed labels

**Status.** Closed 2026-12-10. The prompt and the `label` schema field now say `label` is the printed number without a trailing stop, and skips/repeats follow the PDF. `verbatim_labels` is unchanged.

## What the tool does now

- `prompts/structure/core.md` no longer asks for a corrected sequence (`I`, `II`, `VI` → `III`).
- Code still copies `printed_label` into `label` (trailing stop removed).

## Residual

- Prompt text is part of replay identity; a paid `structure --update` is gated and was not run here. On-disk `structure.json` is still reused when headings match. State on 27 Dec 2026: the six arXiv samples and `_authorheads` still hold their `structure` replies of 6 Dec 2026 (no paid `structure --update` since); the sims built since 22 Dec were asked with the current prompt.

## Found

2026-11-23; closed 2026-12-10.
