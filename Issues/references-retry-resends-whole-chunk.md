# A references retry re-sends the whole chunk, not only the failing entries

**Closed 2026-12-07** for keyed field problems (`refs_NN_fix`). **Closed 2026-12-10** for missing, duplicate, and unknown extra keys: those messages are now `key: …` (extras are dropped, then missing keys retried). A subset that is the whole batch still re-asks the chunk. Global `ask()` still requires a complete reply for the payload it was given.

**Summary.** When the model's reply for a chunk of references fails the checks, a second `ask()` (`refs_NN_fix`) sends only the failing entries; passing entries are kept and the merge is checked against the full batch.

## What happens

- `references.py` sends the bibliography to the model in chunks. Each reply is checked per entry (`make_check`). Hard problems name the entry key (`smith2014: …`), including missing from the reply and appearing more than once.
- An extra key that is not in the chunk is dropped (it is not a chunk-level failure). Missing keys of that chunk are then retried.
- When `ask()` exhausts, if every remaining hard problem is `key: …` for a key in that batch and the subset is smaller than the batch, `refs_NN_fix` asks only those entries. The merge is stored in `references.json`.
- Inner `ask()` attempts still send the current payload (full chunk or subset), not a third protocol.

## When it happens

When one or more entries in a chunk fail a hard check and at least one other entry in that chunk is already correct.

## Effect on the output

None on correctness: an accepted merge passes the same checks. The cost is one smaller retry instead of regenerating the whole chunk.

## Sample papers affected

2106.09685v2, references chunk `refs_03` (historical whole-chunk retry; output correct). Stored replies of the sample papers were not re-asked.

## Found

2026-11-23
