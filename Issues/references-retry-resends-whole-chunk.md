# A references retry re-sends the whole chunk, not only the failing entries

**Closed 2026-12-07.** After `ask()` exhausts on a chunk, if every remaining hard problem is `key: …` for a key in that batch, a second `ask()` (`refs_NN_fix`) sends only those entries; the merge is checked against the full batch and stored in `references.json`. Missing / duplicate / unknown keys still re-ask the whole chunk. Global `ask()` still requires a complete reply.

**Summary.** When the model's reply for a chunk of references fails the checks, the retry asks the model to tag the whole chunk again, including the entries it already tagged correctly. The final output is correct, but the retry costs more time and money than needed.

## What happens

- `references.py` sends the bibliography to the model in chunks (batches of entries). Each reply is checked per entry (`make_check`), and each problem names the entry key it belongs to, for example `smith2014: ...`. Some problems are about the chunk as a whole: an entry missing from the reply, an entry that appears twice, or an unknown key.
- When a reply has a hard problem, the shared retry in `src/llm.py` (`ask()`) sends the same prompt and the same full payload again, with feedback that lists the problems found so far. The previous reply is not sent back.
- So the model regenerates every entry of the chunk on each attempt. Entries that were already correct are tagged again, and may come back different.
- The retry goes up to 4 attempts with the usual escalation. The accepted reply replaces the whole chunk.

## When it happens

Any time one or more entries in a chunk fail a hard check, even if all the other entries in that chunk are correct. Longer chunks and longer entries make each retry more expensive.

## Example

A chunk holds 10 entries. The model tags 9 correctly and puts natbib's disambiguation letter (`\natexlab{a}`) of one entry into `year`. The retry sends all 10 entries again, so the model spends thinking tokens and time on the 9 entries that were already right.

## Effect on the output

None on correctness: an accepted reply passes the same checks, and the final XML is right. The cost is extra model spend and wall-clock time per retry.

## Sample papers affected

2106.09685v2, references chunk `refs_03`: the first attempt was rejected after about 27,851 thinking tokens and 258 s; the second attempt (whole chunk again, with feedback) was accepted after about 3,097 thinking tokens and 104 s. The output is correct. The prompt was later clarified so that this case is tagged correctly the first time.

## Found

2026-11-23

## Possible direction

When every hard problem names an entry key, re-ask the model about only the failing entries, keep the passing ones, merge the answers, and check the merged chunk again. Problems about the chunk as a whole would still re-ask the whole chunk. A cached merged reply would also need to be replayable at $0.
