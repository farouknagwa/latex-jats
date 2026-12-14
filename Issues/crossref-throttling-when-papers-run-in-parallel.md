# Crossref throttling when several papers run in parallel

**Obsolete: 07_doi removed 2026-12-14.** There is no Crossref lookup any more; the text below describes the removed stage.

**Closed 2026-12-07.** `doi.query` takes the shared ledger flock (`_locked` / `_lock_file`) around the HTTP GET only; backoff `sleep` stays outside the lock. Parallel processes serialize Crossref requests.

**Summary.** When several papers are converted at the same time, each in its own `pipeline.py` run, their `doi` stages query Crossref together. Crossref then answers some queries with HTTP 429 (Too Many Requests), even after the stage's own retries, and those references are built without their DOI until the DOI stage runs again. Nothing is lost and the failure is reported loudly, but the first output misses DOIs it would otherwise have.

## What happens

- `doi.py` sends one Crossref bibliographic query per reference that has no DOI yet. Inside one process the queries run on a small worker pool (6 by default).
- A query refused with HTTP 429, 500, 502, 503 or 504, a timeout or a connection error is retried in the same run: up to 6 attempts, waiting 2, 4, 8, 16 and 32 s (plus up to 1 s of jitter), or the `Retry-After` the server sends, at most 60 s per wait.
- Each process backs off on its own. Separate runs do not know about each other, so several processes keep querying at once and the backoff of one does not slow down the others.
- When all attempts fail, the error is recorded in `07_doi/doi.json` as `HTTPError: HTTP Error 429: Too Many Requests (after 6 attempts)`, the console prints `warning: Crossref lookup for <key> failed after retries: … (no DOI added; asked again on the next run)`, and the paper is assembled without that DOI. The next run of the `doi` stage asks again for every entry with an error.

## When it happens

When two or more papers run their `doi` stages at about the same time, for example one terminal per paper. The more papers and the more references without a printed DOI, the more likely it is. A single run can hit it too when Crossref is busy (earlier on 1 Dec 2026, under the old 4-attempt retry, 2106.09685v2 lost one lookup while the papers ran one after another), but parallel runs make it far more likely.

## Example

On 1 Dec 2026 the seven sample papers were converted from scratch in seven terminals started within 36 seconds of each other. Fourteen lookups failed after 6 attempts each: 1406.2661v1_authorheads 3, 1801.00862v3 5, 2106.09685v2 1, 2610.35037v1 4 and 2610.35187v1 1. The release comparison flagged four papers as having fewer DOI pub-ids than before (1801.00862v3 85 → 84, 2106.09685v2 50 → 49, 2610.35037v1 7 → 5, 2610.35187v1 17 → 16). Rerunning only the DOI stage, one paper after another (`pipeline.py <id> --from doi --no-model`, no model call, $0), found all 14 DOIs with 0 errors, and every count returned to its earlier value.

## Effect on the output

The XML is valid and the paper can still be ACCEPTED, but references that should carry a Crossref DOI do not, until the DOI stage runs again. The missing DOIs are listed as errors in `07_doi/doi.json` and in the console warnings, so they are never silently lost. No wrong DOI is ever added.

## Sample papers affected

None in the current outputs: after the $0 rerun of the DOI stage all seven sample papers have every DOI the strict matching rules accept. The parallel run of 1 Dec 2026 had affected 1406.2661v1_authorheads, 1801.00862v3, 2106.09685v2, 2610.35037v1 and 2610.35187v1.

## Found

2026-12-01

## Possible direction

Share one rate limit across processes, for example a small lock file or token bucket under `data/` that every `doi.py` process takes before each Crossref query, so that the total request rate stays within Crossref's polite-pool limit however many papers run. Until then, run papers one after another, or rerun `--from doi --no-model` after a parallel batch.
