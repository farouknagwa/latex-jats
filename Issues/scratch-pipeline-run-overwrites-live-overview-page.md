# A scratch pipeline run overwrites the live overview page

**Closed 2026-12-07.** `overview_dir()`: `LATEX_JATS_OVERVIEW` wins; else a scratch `LATEX_JATS_OUTPUT` writes `…/20_overview` next to that folder; unset both → `data/20_overview`.

**Summary.** A pipeline run against a scratch output folder (`LATEX_JATS_OUTPUT` set to a test folder) still writes the overview page to the live location `data/20_overview/index.html`. The live page then lists only the scratch papers until `overview.py` is run again on the real output.

## What happens

- `pipeline.py` always ends with the `overview` stage, including partial runs such as `--from normalize`.
- `overview.py` builds one page over every paper in the output folder. It reads the papers from `LATEX_JATS_OUTPUT` (the scratch folder in a test run) but writes the page to `LATEX_JATS_OVERVIEW`, which defaults to `data/20_overview`, the live location.
- Nothing ties the two together, so setting only `LATEX_JATS_OUTPUT` for a scratch run is not enough: the overview of the scratch folder replaces the live one.
- Only the overview page is affected. The real papers in `data/output/` are not touched.

## When it happens

Any pipeline run with `LATEX_JATS_OUTPUT` pointing at a scratch folder and `LATEX_JATS_OVERVIEW` not set: test reruns, end-to-end checks on a test paper, and any check that runs the pipeline on a copy.

## Example

```zsh
LATEX_JATS_OUTPUT=/tmp/scratch/output LATEX_JATS_NO_MODEL=1 \
  python3 -B scripts/pipeline.py 1406.2661v1_authorheads --from normalize --no-model
# data/20_overview/index.html now lists only 1406.2661v1_authorheads
```

This happened during the plan v8.2 build (P10.5, 29 Nov 2026). The page was copied aside and rebuilt from the real output, which showed the 6 papers, all accepted, again.

## Effect on the output

No paper output is wrong. The live overview page, which is what a reader opens first, can show the wrong set of papers and statuses until it is rebuilt. If nobody notices, a demo or a review could start from a misleading page.

## Sample papers affected

None in their output. The overview page that lists the 6 samples is the one overwritten.

## Found

2026-11-29

## Possible direction

When `LATEX_JATS_OUTPUT` is set and `LATEX_JATS_OVERVIEW` is not, write the overview inside the scratch area (for example next to the scratch output folder) instead of the live location. Until then, scratch runs set `LATEX_JATS_OVERVIEW` themselves.
