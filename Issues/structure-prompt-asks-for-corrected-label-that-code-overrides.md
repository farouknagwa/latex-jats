# The structure prompt asks for a corrected section label, but the code always keeps the printed one

**Summary.** The structure prompt tells the model that `label` should count without gaps and should "correct" the author's numbers when they skip or repeat. The code then replaces `label` with the printed number whenever there is one. The prompt's correction rule therefore never reaches the output. The prompt and the code do not agree.

## What happens

- For each heading the model returns `printed_label` (the number exactly as the PDF prints it) and `label` (the number JATS will carry).
- The prompt says that when the author's hand-set counters make the printed numbers skip or repeat (printed `I`, `II`, `VI`), `label` should hold the corrected number (`III`) and `printed_label` should keep `VI`.
- After the model replies, and again when a cached `structure.json` is read, the code sets `label` to `printed_label` whenever `printed_label` is not empty. It only removes a trailing full stop and extra spaces, so `§ 1.` becomes `§ 1` and `3.1.` becomes `3.1`.
- The sequence check accepts a level whose labels all equal their printed labels, even when they skip.
- So the final `label` is always the author's printed number, which is the intended behaviour (the XML matches the PDF). The "corrected number" instruction in the prompt is dead text.

## When it happens

On every paper, because the code step always runs. It is visible only when the author's numbers skip or repeat, since otherwise the corrected and printed numbers are the same.

## Example

```text
PDF prints:      I   II   VI
Prompt asks for: label  I   II   III    printed_label  I  II  VI
Code writes:     label  I   II   VI     (printed number kept)
```

## Effect on the output

The output is not wrong: section labels match the PDF. The cost is clarity and a little model effort. The prompt asks the model to do work that is then thrown away, and anyone reading the prompt gets the wrong idea of what the tool outputs.

## Sample papers affected

None in output. In the 6 sample papers no section numbers skip or repeat, so `label` and `printed_label` already agree.

## Found

2026-11-23

## Possible direction

Make the prompt match the code: `label` is the printed number without its trailing stop, and it may skip when the author's numbers skip.
