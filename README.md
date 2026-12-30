<div align="center">

# latex-jats

### From arXiv LaTeX to PMC-ready JATS 1.4 XML, with proof that nothing was lost

![Python 3.11](https://img.shields.io/badge/python-3.11-3776ab?logo=python&logoColor=white)
![JATS 1.4 Publishing](https://img.shields.io/badge/JATS-1.4%20Publishing%20%2B%20MathML%203-2f855a)
![35 of 35 papers accepted](https://img.shields.io/badge/sample%20papers-35%20of%2035%20accepted-2f855a)
![46 fidelity checks](https://img.shields.io/badge/fidelity%20checks-46-2f855a)
![Tests](https://img.shields.io/badge/tests-2813%20passed-2f855a)
![Model](https://img.shields.io/badge/model-Gemini%20(decisions%20only)-8e44ad)
![License: MIT](https://img.shields.io/badge/license-MIT-blue)

[Quick start](#quick-start) · [How it works](#how-it-works) · [Results](#results) · [Stage reference](#stage-reference) · [Documentation](#documentation) · [Troubleshooting](#troubleshooting-and-faq)

![The preview page: the JATS article rendered beside the arXiv PDF](Manual/assets/preview-1409.png)

*The preview the tool writes for every paper (`18_preview/index.html`): our JATS on the left and in the middle, the arXiv PDF on the right, with fidelity, schema, PMC and cost badges on top. It works offline.*

</div>

---

latex-jats turns the LaTeX source of a scientific paper into a **JATS 1.4 Publishing (MathML 3)** article and a delivery package for **PubMed Central**, and then **proves, word by word and formula by formula, that the XML still holds everything the author wrote**.

A deterministic Python pipeline does the bulk of the work. A language model (Gemini) is called only where a script would have to *guess* what LaTeX means: heading roles, front matter, reference fields, LaTeX that pandoc cannot read, figure numbering, ambiguous hand-typed references and schema errors. **The model never writes article text.** It returns decisions as JSON, and every reply is checked by code (words, formulas and ids kept) and asked again, with the problems listed, when it fails a check.

## Why you can trust the output

| | |
|---|---|
| **The model decides, code writes** | The model labels, classifies and picks between candidates. All XML is written by code from the source text or from a recorded decision. A verified model answer only *adds to or refines* what the static code already knew; `unknown` defers, it never guesses. |
| **Every reply is checked** | Words kept, formulas unchanged, ids kept, segments rejoining to the exact source. A failing reply is asked again with the problems listed; a row that still fails is dropped, never defaulted. |
| **Proof at the end** | `fidelity` counts everything in the source again (words, formulas, citations, references, figures, tables, footnotes, headings) and finds it in the XML: **46 checks**. Anything dropped on purpose is listed with its reason. |
| **The proof itself is tested** | A mutation harness damages the final XML of every stored paper (inserted, duplicated or swapped text, moved footnotes, altered numbers, swapped authors, …) and requires a fidelity check to fail on each damage: **61 kinds, 4,081 cases, all caught**. |
| **Nothing is published by accident** | A paper is `ACCEPTED` only when every gate holds (schema valid, all fidelity checks, PMC Style Checker with 0 errors, package verified, every model call accounted for). Anything doubtful is `QUARANTINED` with every reason listed, never silently "fixed". |
| **Cost is recorded, never capped** | An append-only ledger records every request; a kill switch blocks all model calls; cached replies are reused for $0. |

## How it works

Stages run in this order. Each reads only the output folders of earlier stages and writes its own folder `NN_<stage>/` under `data/output/<id>/`. Nine stages may call the model (blue in Figure 1; `fidelity` is a model stage when the paper has a PDF). Six of them (`latex_digest`, `structure`, `front`, `references`, `body`, `links`) accept `--update` and skip when their output exists; so do the three model sub-steps that run right after `latex_digest` in its folder, [`facts`](docs/stages/03a-facts.md#st-facts), [`counters`](docs/stages/03c-counters.md#st-counters) and [`style`](docs/stages/03d-style.md#st-style) (`03_latex_digest/facts.json`, `counters.json`, `style.json`; `pipeline.py --only facts`, `--skip counters`, `--from style`); between `facts` and `counters` runs the [`drawings`](docs/stages/03b-drawings.md#st-drawings) sub-step, which makes no model call. A valid `facts.json`, `counters.json` or `style.json` is re-verified with the current code at \$0 instead of being asked again; `body` and `links` also keep per-decision caches (`raw_decisions.json`, `model_decisions.json`). `formulas` and `validate` do not accept `--update` and recompute every run. `formulas` reruns `pandoc`, `latexmlmath` and the rules, then keeps an earlier model rewrite from its previous `formulas.json` when the formula's TeX is unchanged and its symbols check passes: only new formulas reach the model. `validate` revalidates the new assembled XML, and reuses an accepted fix for an identical block (or the same block under shifted ids) from its call logs, which `pipeline.py` keeps as its cache. Every model call goes through `ask()`, which tries [replay](docs/10-glossary.md#g-replay) first, so an identical request is never paid twice in any stage.

```mermaid
flowchart LR
  s01["01 sources<br/>unpack and flatten"] --> s02["02 inventory<br/>count and source check"]
  s02 --> s03["03 latex_digest<br/>+ facts, drawings, counters, style"]
  s03 --> s04["04 structure<br/>heading roles"]
  s03 --> s05["05 front<br/>title, authors, abstract"]
  s03 --> s06["06 references<br/>tag the bibliography"]
  s04 --> s07["07 normalize<br/>tokenize LaTeX"]
  s05 --> s07
  s06 --> s07
  s07 --> s08["08 formulas<br/>MathML twins"]
  s08 --> s09["09 body<br/>pandoc AST to JATS"]
  s09 --> s10["10 links<br/>numbers and hand refs"]
  s10 --> s11["11 assemble<br/>one JATS article"]
  s11 --> s12["12 validate<br/>DTD + XSD"]
  s12 --> s13["13 fidelity<br/>prove nothing was lost"]
  s13 --> s14["14 pmc_style<br/>PMC Style Checker"]
  s14 --> s15["15 package<br/>PMC delivery zip"]
  s15 --> s16["16 status<br/>verdict"]
  s16 --> s17["17 cost<br/>price every call"]
  s17 --> s18["18 preview<br/>JATS beside the PDF"]
  s18 --> s19["19 overview<br/>all papers"]
  classDef model fill:#e9f0f8,stroke:#2c5a8c;
  classDef gate fill:#e4f2ef,stroke:#1d7467;
  classDef out fill:#e6f4ec,stroke:#1f7a4d;
  class s03,s04,s05,s06,s08,s09,s10,s12 model;
  class s02,s13,s14,s16 gate;
  class s15,s18,s19 out;
```

*Blue: a model step. Teal: a gate or verdict. Green: a deliverable. White: code only.*

**Figure 1.** The 19 stages of `scripts/pipeline.py` (the `STAGES` list). Stage 03 also runs four sub-steps, in this order: `facts`, `drawings`, `counters` and `style`. `pipeline.py --list` prints them as lines of their own (23 lines); they write `facts.json`, `counters.json` and `style.json` into `03_latex_digest/` (`drawings` writes its pictures into `01_sources/`). `references` runs in parallel with `front`. `validate` calls the model only when the schemas report errors, and `formulas` only when no converter can read a formula.

### The 19 stages and their sub-steps

| # | stage | model | what it does |
|---|---|---|---|
| 01 | [`sources`](docs/stages/01-sources.md) | – | unpack and flatten |
| 02 | [`inventory`](docs/stages/02-inventory.md) | – | count and source check |
| 03 | [`latex_digest`](docs/stages/03-latex-digest.md) | ✓ | the model reads the whole paper once |
| 03a | [`facts`](docs/stages/03a-facts.md) | sub-step ✓ | the role of every command and environment name |
| 03b | [`drawings`](docs/stages/03b-drawings.md) | – | compile the drawings the facts name |
| 03c | [`counters`](docs/stages/03c-counters.md) | sub-step ✓ | how numbers print, which branch is typeset |
| 03d | [`style`](docs/stages/03d-style.md) | sub-step ✓ | how citations and names print |
| 03e | [`typeset view`](docs/stages/03e-typeset.md) | – | the typeset source view and live text |
| 04 | [`structure`](docs/stages/04-structure.md) | ✓ | heading roles |
| 05 | [`front`](docs/stages/05-front.md) | ✓ | title, authors, abstract |
| 06 | [`references`](docs/stages/06-references.md) | ✓ | tag the bibliography |
| 07 | [`normalize`](docs/stages/07-normalize.md) | – | tokenize LaTeX |
| 08 | [`formulas`](docs/stages/08-formulas.md) | fallback | MathML twins |
| 09 | [`body`](docs/stages/09-body.md) | for raw nodes | pandoc AST to JATS |
| 10 | [`links`](docs/stages/10-links.md) | ✓ | numbers and hand-typed references |
| 11 | [`assemble`](docs/stages/11-assemble.md) | – | one JATS article |
| 12 | [`validate`](docs/stages/12-validate.md) | on errors | DTD + XSD |
| 13 | [`fidelity`](docs/stages/13-fidelity.md) | for PDF pages | prove nothing was lost |
| 14 | [`pmc_style`](docs/stages/14-pmc_style.md) | – | PMC Style Checker |
| 15 | [`package`](docs/stages/15-package.md) | – | PMC delivery zip |
| 16 | [`status`](docs/stages/16-status.md) | – | the verdict |
| 17 | [`cost`](docs/stages/17-cost.md) | – | price every call |
| 18 | [`preview`](docs/stages/18-preview.md) | – | JATS beside the PDF |
| 19 | [`overview`](docs/stages/19-overview.md) | – | all papers on one page |

Every stage is a standalone script with its own numbered output folder, so a run can resume anywhere (`--from body`) or replay for $0. The full reference of each stage is in [Stage reference](#stage-reference) below and in [`docs/stages/`](docs/stages/).

## Results

**State on 27 December 2026.** `data/output` holds 35 converted papers, one for each of the 35 archives in `data/input`: the six arXiv samples **1406.2661v1**, **1409.0473v7**, **1801.00862v3**, **2106.09685v2**, **2610.35037v1** and **2610.35187v1**; the hand-made test variant **1406.2661v1_authorheads** (the first paper with its headings written through author commands); and 28 [simulation papers](docs/07-testing.md#t-sims) built by `sim_build.py` (27 on 1406.2661v1, one, `_simrefs`, on 2610.35187v1). All 35 are ACCEPTED. (**1406.2661v1_simnum** was QUARANTINED for a while only because the arXiv API timed out when its `sources` stage first ran: its `01_sources/arxiv_meta.json` held `TimeoutError` instead of the metadata, so the XML had no pub-date and the PMC Style Checker reported “article-meta must contain a real publication date”. `REVIEW_2026-12-14.md` (p9) had first called that quarantine “by design”; it was not. `pipeline.py 1406.2661v1_simnum --from sources --no-model` with network access (\$0) reread the metadata on 27 Dec 2026 and the paper is ACCEPTED.) Every stored run has all 46 fidelity checks, a `style.json` and a `facts.json` made with the current facts prompt. The overview page (`data/19_overview/index.html`) reads **35 papers · 35 accepted · 0 not accepted · model cost \$24.8814**; that is the sum of the 35 ledgers, which are cumulative (every paid rerun since the first conversion is in them, and no ledger is ever reset). The six arXiv samples account for \$5.4552 of it: 1406.2661v1 \$0.5654, 1409.0473v7 \$1.1951, 1801.00862v3 \$0.8484, 2106.09685v2 \$1.8229, 2610.35037v1 \$0.5520 and 2610.35187v1 \$0.4714.

The table below is the **fresh conversion from scratch of 1 Dec 2026**, kept as the record of what one clean conversion of the seven papers the release then shipped costs: the six arXiv samples plus the test variant **1406.2661v1_authorheads**. On 1 Dec 2026 the earlier outputs of all seven were moved to `latex-jats_backup/outputs_before_fresh_rerun_20261201_1353/` (nothing deleted then; that backup folder was deleted later and no longer exists), and every paper was converted again from scratch with fresh model calls (run R10 in the [appendix](docs/appendix-papers-and-runs.md#appendix)). All seven were ACCEPTED on the first try: 35 of 35 fidelity checks (the checks of that day), schema valid, 0 PMC errors and 0 PMC warnings, 0 integrity errors, and no admitted author macro left in the text. The costs are those of that run; the ledgers of the same papers have grown since, as stated above (the digest sub-steps `facts`, `counters` and `style` did not exist on 1 Dec).

<table style="width:99%;">
<colgroup>
<col style="width: 14%" />
<col style="width: 14%" />
<col style="width: 14%" />
<col style="width: 14%" />
<col style="width: 14%" />
<col style="width: 14%" />
<col style="width: 14%" />
</colgroup>
<thead>
<tr>
<th>Paper</th>
<th>Source</th>
<th>Formulas (MathML)</th>
<th>References / DOIs</th>
<th>Model calls</th>
<th>Cost</th>
<th>Status</th>
</tr>
</thead>
<tbody>
<tr>
<td><code>1406.2661v1</code><br />
Generative Adversarial Nets</td>
<td>3,925 words, 10 headings, 1 footnote, NIPS style file</td>
<td>200 / 200</td>
<td>31 / 9</td>
<td>latex_digest, structure, front, references ×2, heading_pages ×2 (7 calls, none rejected)</td>
<td>$0.1621</td>
<td>· ACCEPTED</td>
</tr>
<tr>
<td><code>1406.2661v1_authorheads</code><br />
test variant: headings through author commands</td>
<td>same source as 1406.2661v1, with author heading commands in the preamble</td>
<td>200 / 200</td>
<td>31 / 9</td>
<td>latex_digest, structure, front, references ×3 (1 rejected), heading_pages ×2 (8 calls)</td>
<td>$0.2060</td>
<td>· ACCEPTED</td>
</tr>
<tr>
<td><code>1409.0473v7</code><br />
Neural Machine Translation by Jointly Learning to Align and Translate</td>
<td>7,138 words, 31 headings, 8 footnotes, ICLR style file</td>
<td>200 / 200</td>
<td>29 / 12</td>
<td>latex_digest, structure, front, references ×4 (2 rejected), heading_pages ×2 (9 calls)</td>
<td>$0.3717</td>
<td>· ACCEPTED</td>
</tr>
<tr>
<td><code>1801.00862v3</code><br />
Quantum Computing in the NISQ era and beyond</td>
<td>10,587 words, 24 headings, 3 footnotes, <code>quantumarticle</code> class</td>
<td>69 / 69</td>
<td>57 / 39</td>
<td>latex_digest, structure, front, references ×3, <strong>body_raw ×4</strong> (1 rejected), heading_pages ×3 (13 calls)</td>
<td>$0.3967</td>
<td>· ACCEPTED</td>
</tr>
<tr>
<td><code>2106.09685v2</code><br />
LoRA: Low-Rank Adaptation of Large Language Models</td>
<td>12,558 words, 40 headings, 9 footnotes, ICLR style file</td>
<td>631 / 631</td>
<td>62 / 30</td>
<td><strong>latex_digest ×7</strong> (the whole-paper call and 5 answer slices; 1 slice rejected once; no fix round), structure, front, references ×5 (1 rejected), <strong>body_raw ×9</strong>, heading_pages ×4 (27 calls)</td>
<td>$1.3730</td>
<td>· ACCEPTED</td>
</tr>
<tr>
<td><code>2610.35037v1</code><br />
Intersection multiplicity of a sparse curve and a trinomial curve</td>
<td>2,707 words, 6 headings, 22 numbered theorems</td>
<td>392 / 392</td>
<td>16 / 7</td>
<td>latex_digest, structure, front ×2 (1 rejected), references, formulas ×5 (2 rejected), heading_pages ×2 (12 calls)</td>
<td>$0.1833</td>
<td>· ACCEPTED</td>
</tr>
<tr>
<td><code>2610.35187v1</code><br />
Fast Calibration of Generalized Posteriors via Dirichlet Reweighting</td>
<td>7,407 words, 18 headings, .bib bibliography</td>
<td>505 / 505</td>
<td>22 / 15 (no model: read from the .bib/<a href="10-glossary.md#g-bbl">.bbl</a>)</td>
<td>latex_digest, structure, front, formulas ×6 (2 rejected and re-asked), heading_pages ×5 (14 calls)</td>
<td>$0.1529</td>
<td>· ACCEPTED</td>
</tr>
</tbody>
</table>

Figures from each paper's `cost_ledger.jsonl` and call logs (`cost.py`), `16_status/status.json`, `13_fidelity/fidelity.json`, `02_inventory/source_inventory.json`, `data/output/run_history.jsonl` and `data/19_overview/index.html`, after run R10 (the fresh paid runs from scratch of 1 Dec 2026, all seven started between 15:08:48 and 15:09:24 Cairo time, one terminal per paper) and run R11 (a \$0 rerun of the DOI stage, see below). Each ledger started at \$0, so the cost column is the full cost of a conversion from scratch: **\$2.8457 for the seven papers** (\$2.6397 for the six arXiv samples). Wall time 446 s (1406.2661v1), 611 s (1406.2661v1_authorheads), 654 s (1409), 788 s (1801), 1,833 s (2106), 694 s (2610.35037) and 746 s (2610.35187); the seven ran at the same time, so each was slower than it would be alone. Every later replay of these papers costs \$0. The DOI column counts the references that carried a DOI in that run (found on Crossref by the `doi` stage, [removed on 14 Dec 2026](docs/stages/doi.md#st-doi), or printed in the source; today only the printed ones are kept); the formula column is formulas that have MathML, over formulas in the source.

Each paper was chosen because it exercises something the others do not:

| Paper | Citation style | Figures / tables | pandoc PDF | What it exercises |
|----|----|----|----|----|
| `1406.2661v1` | numeric (`natbib` with `numbers`), `[1]` | 3 / 4 | 9 pages | The affiliation block (“Montréal, QC”) that once made the model write a country the front page does not print, and whose lines the model once filed as the country (both handled in [stage 05](docs/stages/05-front.md#st-front)). |
| `1409.0473v7` | author-year (`iclr2015.sty` loads `natbib`) | 6 images in 3 figures (one with 4 sub-figures) / 3 | 15 pages | 8 footnotes; arXiv ids printed with a category (`1308.0850 [cs.NE]`), which the PDF link has to cut. |
| `1801.00862v3` | numeric, sorted and compressed ranges | 0 / 0 | 15 pages | A `\thanks` note in the title (the HELD NOTES case); a published version (`10.22331/q-2018-08-06-79`), so the XML is marked as a preprint; DOIs printed as URLs; 3 raw nodes decided by the model. |
| `2106.09685v2` | author-year (`iclr2022_conference.sty`) | 8 / 18 | 25 pages | 9 raw nodes decided by the model in stage 09 (paid re-ask, 9 calls, \$0.0180; 1801.00862v3 had 3 such calls); a lone footnote mark after the abstract; 18 tables; an equation at the foot of a page (the display-formula anchor). |
| `2610.35037v1` | alpha, `[BDF21]` | 0 / 0 | 13 pages | Mathematics: 392 formulas (79 display, 313 inline) in 2,707 words; the paper's own `stmaryrd`, `mathrsfs` and `amsxtra` packages in the PDF. |
| `2610.35187v1` | author-year, references read from a `.bib` | 2 / 3 | 18 pages | 505 formulas and 6 `formulas` calls; no `references` call at all. |
| `1406.2661v1_authorheads` | numeric (same as 1406.2661v1) | 3 / 4 | 9 pages | Headings written through author commands (`\mysection`, `\topic`, `\chain`, `\heading`, `\finalsec`, `\acksec`, unused `\ssec`); `latex_digest` + `pdf_heading_recall`. |

> **Why the costs differ so much**
>
> Two steps dominate. `latex_digest` grows with the size of the preamble: \$0.8513 of the \$1.3730 of 2106.09685v2 (466 macro rows, 7 calls, 735 s), against \$0.0302–\$0.1120 for one call on the other papers. `references` is the biggest step on a typed bibliography: \$0.3699 on 2106.09685v2 (5 calls, 1 rejected), \$0.1647 on 1801.00862v3 (3 calls) and \$0.1604 on 1409.0473v7 (4 calls, 2 rejected). The model's own “thinking” is the other cost: the single `front` call of 1409.0473v7 cost \$0.0557 (13,704 thinking tokens) while the same step cost \$0.0069 on 1801.00862v3, so a run can be several times dearer than the last one and the ledger, not an estimate, is the figure to trust. Stage 09 is cheap: 9 calls cost \$0.0182 on 2106.09685v2 and 4 calls \$0.0557 on 1801.00862v3.

![The preview page of paper 1409.0473v7: a navigation list on the left, the JATS article rendered in the middle and the arXiv PDF on the right, with status badges along the top.](Manual/assets/preview-1409.png)

**Figure 2.** `18_preview/index.html` for 1409.0473v7: our JATS, rendered by the tool's own renderer, beside the arXiv PDF. The screenshot was taken on 19 Nov 2026, when the badges showed fidelity 33/33 and cost \$0.0942; after the fresh run of 1 Dec 2026 the same badges read fidelity 35/35, schema valid, PMC 0 errors and cost \$0.3717. The find bar is open at the first of 61 hits for “alignment” (the page was opened with `#q=alignment&hit=1`). Click any image to enlarge it.

![The overview page: one row per paper with status, schema, PMC, fidelity, MathML, figures, cost and links](Manual/assets/overview-page.png)

*`data/19_overview/index.html`, the one overview page for all papers (screenshot of 23 Nov 2026; on 27 Dec 2026 it lists 35 papers, 35 accepted, model cost $24.8814).*

### Scope and limits

- The input is one LaTeX paper at a time (an arXiv id such as `1409.0473v7`, or any name with a local `--tar` archive). Batch runs are a loop over `pipeline.py`.
- A paper that is not on arXiv is converted the same way, with two differences: it is identified by a `publisher-id` instead of arXiv identifiers, and it gets a [placeholder pub-date](docs/10-glossary.md#g-placeholder) (the run date), announced by a `WARNING` line, until the publishing system sets the real date (see [stage 01](docs/stages/01-sources.md#st-sources)).
- The target is JATS 1.4 Publishing with MathML 3 (`tag_set` in `config.json`; `archiving` is also supported). The journal metadata is the Augmenta Press placeholder, including the **placeholder [ISSN](docs/10-glossary.md#g-issn) 0000-0000**.
- The model is [Gemini](docs/10-glossary.md#g-gemini) (`gemini-3.8-flash` by default) through the `google-genai` SDK. No other provider is wired in.
- The tool does not upload anything to PMC. It produces the package; delivery is a separate step.
- A paper is only ACCEPTED when every gate holds. Anything doubtful becomes QUARANTINED for a human, never silently "fixed".

## Quick start

1. **Set up once** (see *Requirements* below for the details):
   `pip install -r requirements.txt`, `brew install pandoc`, then `python3 -B scripts/setup.py`.
   Check with `python3 -B scripts/setup.py --check`, which installs nothing.
2. **Optional: test for free first.** Put the arXiv source in `data/input/<id>.tar.gz` (the PDF is optional) and run
   with the kill switch on. Nothing can be spent; stages that need the model stop with `MODEL BLOCKED` (exit 3):
   ```bash
   LATEX_JATS_NO_MODEL=1 python3 -B scripts/pipeline.py <id> --tar data/input/<id>.tar.gz --no-model
   ```
   A brand-new paper has no `latex_digest` yet, and the tool does not invent one. That run stops at stage 03 and prints the paid command `python3 -B scripts/pipeline.py <id> --only latex_digest --update`. After that one call, `--from inventory --no-model` is $0.
3. **Real run.** `export GOOGLE_API_KEY=...`, then `python3 -B scripts/pipeline.py <id> --tar <archive>`.
   - **There is no spending cap.** The tool never stops a run because of cost (owner decision 2026-12-17). Every call is recorded in `data/output/<id>/cost_ledger.jsonl` and shown in `17_cost/cost_report.html`, `16_status/status.json` and the overview; the ledger is never reset by the tool. To control spend, use `--no-model`, `LATEX_JATS_NO_MODEL=1` or `--estimate`. `pipeline.py --max-usd` is still accepted for old command lines and ignored.
4. **Read the verdict** in `data/output/<id>/16_status/status.json`:
   - `ACCEPTED`: the XML and the PMC zip are ready.
   - `QUARANTINED`: see the listed reasons.
   - `SOURCE_ERROR`: the LaTeX source itself is broken. Nothing was spent; fix the archive and rerun.

   Open `data/output/<id>/18_preview/index.html` to compare the result with the PDF.
5. **Money.**
   - `data/output/<id>/cost_ledger.jsonl` records every call the paper ever made. The tool never clears it.
   - A paper whose calls predate the ledger (before 2026-11-01 21:11 UTC) gets one `"event": "seed"` line with `"historical": true` and `"source": "from call logs"` (priced from `00_api_call_logs`; `"from run_history"` only when no call log survives). `16_status/status.json` shows it under `cost` (`historical_usd`, `historical_source`, `new_calls_usd`) and the overview labels the figure with its source.
   - `data/output/run_history.jsonl` records the cost of each run (follows `LATEX_JATS_OUTPUT`).
   - Batch-API rates apply only to a call log with `"batch_api": true` (a real Batch-API request; the tool sends none today). Until 2026-11-01, `cost.py` read references' chunk number (then logged as `"batch"`, now `"refs_chunk"`) as a Batch-API flag and priced those calls at half rate. The fix only appends: each affected ledger gets one `"event": "correction"`, `"kind": "batch_rate_fix"` line (the difference; `status.json` shows it as `cost.historical_corrections_usd`), and each run whose recorded cost the old rule reproduces from its surviving call logs gets one `"event": "cost_correction"` line in both run histories. `cost.py` adds any that are missing.
   - To reset a paper's cost count (it only affects the report), rename or delete its `cost_ledger.jsonl` yourself; a call log made after the ledger existed is not seeded again, so the count really starts at $0.
6. **Stop.** Ctrl-C or SIGTERM stops a run, and the stop is still recorded in `run_history.jsonl`.
   `LATEX_JATS_NO_MODEL=1` blocks every model call from that shell.

## Requirements

```bash
pip install -r requirements.txt        # python 3.11 (3.10 works)
brew install pandoc                    # pandoc 3.x (parser only, formulas); outputs were made with pandoc 3.12.1: another version can write different MathML
brew install latexml                   # optional: latexmlmath fallback for formulas
# Docker Desktop (running): TikZ drawings and preview article.pdf compile inside
# a pinned TeX Live + pandoc image (tag = Dockerfile hash: rebuilt when the Dockerfile
# changes; about 9.6 GB on disk, TeX Live full + pandoc 3.12.1). Host pdflatex/lualatex are never used.
python3 -B scripts/setup.py            # downloads the JATS 1.4 DTD + XSD, MathJax 3.2.2, pdf.js 6.5.438 (checksums pinned) and the PMC Style Checker into scripts/vendor/, brew-installs librsvg + cairo (SVG figures) only if missing, checks tools and key
python3 -B scripts/setup.py --check    # report only: downloads and installs nothing; exit 1 if anything is missing
```

API key: `GOOGLE_API_KEY` or `GEMINI_API_KEY`, read only from the environment
(e.g. `export GOOGLE_API_KEY=...` in `~/.zshrc`). No `.env` file is read.

## Everyday commands

```bash
python3 -B scripts/pipeline.py <id> --tar ~/Downloads/arXiv-<id>.tar.gz
python3 -B scripts/pipeline.py <id>                # downloads source + PDF from arXiv
python3 -B scripts/pipeline.py <id> --from body    # resume after a fix
python3 -B scripts/pipeline.py <id> --only fidelity cost preview
python3 -B scripts/pipeline.py --list
```

Then open `data/output/<paper_id>/18_preview/index.html` (works offline from file://): the JATS rendered beside the
arXiv PDF, with search over the article and the PDF text, and with fidelity / schema / PMC / cost on top. `data/19_overview/index.html` is the one overview page for all papers (numbers + links).
Stage 18 (`preview`, also `python3 -B scripts/preview.py <paper_id>`) also re-typesets the XML with pandoc + LuaLaTeX **inside Docker** by default (`18_preview/article.pdf`, the "pandoc PDF" button, and its text in the search). A LaTeX error prints a `warning:` line, the HTML preview is still written without the button, and the stage does not fail. If Docker is down the stage stops (exit 5) with `docker_pending.json`; it does not compile on the host; in the pipeline the verdict in status.json stands, `overview` still runs, and the run exits 5. TeX runs in an empty scratch folder (only `article.pdf` is copied into `18_preview/`), so a paper's TeX cannot write into the preview's JavaScript. The PDF loads the LaTeX packages the paper's own preamble loads (e.g. `stmaryrd` for `\llbracket`), minus those that clash with the pandoc template or only shape the paper's layout (fonts, geometry, hyperref, journal styles, `src/pdf_packages.py`). A package that breaks the build is isolated (named in the LaTeX error, else the packages are tested one by one) and only the culprits are dropped, every package that works stays; a safety cap of 2N+8 builds, then the build runs without any of them; `18_preview/pdf_packages.json` lists what was loaded, dropped and filtered out. `--no-pdf` skips it; `--pdf` is still accepted and does nothing.

`latex_digest`, `facts`, `counters`, `style`, `structure`, `front` and `references` skip work already on disk unless `--update` is given, which asks (and pays) again. `body` and `links` always run; `--update` discards their cached model decisions. `formulas`, `validate` and `fidelity` take no `--update`: formulas and validate recompute on every run and reuse the earlier accepted answer per formula / block; fidelity replays an identical request (a new PDF, prompt or mode asks again). Every model call first looks for an identical earlier request (replay) and pays only when there is none; replay finds nothing when that stage's old call logs are cleared (`--update` and the stage accepts it, or its output folder is missing or empty).
`--no-model` runs without any call (raw nodes stay marked, figures unnumbered).

## Reading the result

1.  **Verdict.** Open `data/output/<id>/16_status/status.json`. `ACCEPTED`: the XML and the zip are ready. `QUARANTINED`: read `reasons`. `SOURCE_ERROR`: the LaTeX is broken; fix the archive and rerun from `sources`.
2.  **Look at it.** Open `data/output/<id>/18_preview/index.html` (works offline): the XML rendered beside the PDF, with a find bar that searches the article and the PDF, and review overlays on anything that needs a human eye.
3.  **Evidence.** `13_fidelity/fidelity_report.html` (every check), `14_pmc_style/pmc_style_report.html` (PMC's own checker), `17_cost/cost_report.html`.
4.  **All papers.** `data/19_overview/index.html` has one row per paper.

![The overview page listing the six sample papers, all ACCEPTED, with schema, PMC errors, failed fidelity checks, MathML count, figures, tables, DOIs, cost and links; model cost \$1.2038.](Manual/assets/overview-page.png)

**Figure 4.** `data/19_overview/index.html` in the tool folder after the six-paper run of 19 Nov 2026 and the 1406.2661v1 and 2106.09685v2 runs of 23 Nov 2026: all ACCEPTED, \$1.2038 in total (screenshot of that date). After the fresh run of 1 Dec 2026 the page listed 7 papers, 7 accepted, model cost \$2.8457; on 27 Dec 2026 it lists 35 papers, 35 accepted, 0 not accepted, model cost \$24.8814. A paper that is not ACCEPTED shows its reasons under the status and its row is shaded. A paper with neither a final XML nor an `11_assemble` folder (manualdemo_c, stopped at `inventory`) has no row.

### What the output folder holds

```text
data/output/<paper_id>/
  00_api_call_logs/       one folder per model call: call.json, request.json, contents_*, response.json, problems.json
  00_api_call_logs_archive/<UTC time>_<stage>/   old call logs moved aside when a stage is asked again (never read, never deleted)
  01_sources/ … 18_preview/   one folder per stage, numbered in pipeline order (see the table); 18_preview/index.html = the preview page
  <paper_id>.xml          the JATS (written only when DTD and XSD both accept it)
  13_fidelity/fidelity_report.html   every check, and every intentional drop with its reason
  17_cost/cost_report.html
  16_status/status.json   ACCEPTED / QUARANTINED / SOURCE_ERROR + reasons, xml_sha256, cost_usd_total, cost{historical_usd, historical_source, new_calls_usd}
  cost_ledger.jsonl       every call this paper ever made (start/done); never cleared by the tool
  15_package/ + <paper_id>.zip   PMC delivery (see `package`)
data/19_overview/index.html   the one overview page over all papers
data/output/run_history.jsonl       one line per run: stages, seconds, status, cost of THIS run's calls only
```

Every XML file a stage writes (`09_body/body.xml`, `10_links/body.xml`, the article XML in `11_assemble`, `12_validate`, `15_package` and `<paper_id>.xml`) is indented for reading (`scripts/src/xmlpretty.py`); whitespace is added only between children of element-only content, never inside text, MathML, `<tex-math>` or `<preformat>`.

Run history survives call-log clearing: at the end of every run (also a stopped
one) the pipeline appends to `data/output/<id>/run_history.jsonl` and
`data/output/run_history.jsonl` the cost of the calls made during that run (logs dated
at or after its start), so cached stages are not counted again.

### Where everything lives

```text
latex-jats/
  README.md  requirements.txt
  docs/            the manual as Markdown (generated from Manual/MANUAL.html; one page per chapter and per stage)
  Manual/          MANUAL.html (the full manual, one searchable page), assets/ (its screenshots),
                   to_markdown.py (writes docs/ from it)
  DIGEST_V5_DESIGN.md  REVIEW_2026-12-14.md   design of the latex_digest redesign, and the review behind it
  Issues/          index of known limits the tool does not cover yet (Issues_README.md)
  prompts/<stage>/*.md   the model prompts
  scripts/         pipeline.py + one script per stage, config.json, prices.json
    src/           shared code (walker, checks, ledger, xmlpretty, ...)
    tests/         the test suite (tests/fixtures/: small source copies some tests need)
    vendor/        JATS DTD/XSD, PMC Style Checker, MathJax, pdf.js (as downloaded by setup.py; kept in git)
  data/
    input/<id>.tar.gz + <id>.pdf   arXiv sources
    output/<id>/   everything the pipeline writes for a paper (below); kept in git
    19_overview/   overview page
    output/run_history.jsonl   all runs (also per paper under output/<id>/)
    spend/<run id>/  spend report of paid calls (spend/<date>/ without LATEX_JATS_RUN_ID), created on the run's first model call; holds start and done lines
```

Backups and scratch folders live outside the project folder, never inside it.

## Core concepts

Six ideas explain almost everything the tool does. They are worth reading before the stage reference.

### Paper id, stages and folders

A run is always about one **paper id**: an arXiv id with version (`1409.0473v7`), or any name when the archive is given with `--tar` (`manualdemo_a`). Whether an id is an arXiv id is decided in one place, `src/common.py` `is_arxiv_id`, which tests the part before the first `_` (so a test variant such as `1409.0473v7_x` still counts as arXiv). Only arXiv ids get arXiv downloads, arXiv metadata and arXiv identifiers in the XML; any other id is a **local paper**, with a `publisher-id` and a placeholder pub-date ([stage 01](docs/stages/01-sources.md#st-sources), [stage 11](docs/stages/11-assemble.md#st-assemble)). Each stage is one script, `scripts/<stage>.py <paper_id>`, that can also be run on its own. It reads earlier folders and writes exactly one folder, numbered in pipeline order (`src/common.py` `STAGE_DIRS`):

| Folder | Stage | Folder | Stage |
|----|----|----|----|
| `00_api_call_logs` | every model call (all stages) | `09_body` | body |
| `01_sources` | sources | `10_links` | links |
| `02_inventory` | inventory | `11_assemble` | assemble |
| `03_latex_digest` | latex_digest, and its sub-steps `facts` (`facts.json`), `drawings` (writes into `01_sources`), `counters` (`counters.json`) and `style` (`style.json`): no folder of their own | `12_validate` | validate |
| `04_structure` | structure | `13_fidelity` | fidelity |
| `05_front` | front | `14_pmc_style` | pmc_style |
| `06_references` | references | `15_package` | package |
| `07_normalize` | normalize | `16_status` | status |
| `08_formulas` | formulas | `17_cost` | cost |
|  |  | `18_preview` | preview |

Stage 19, `overview`, is global: `data/19_overview/index.html`. Until 14 Dec 2026 there was a stage `07_doi` (Crossref DOI lookup) and the later folders were numbered one higher (`08_normalize` … `19_preview`, `data/20_overview`); `src/common.py` renames such folders on first use (`LEGACY_DIRS`) and leaves an old `07_doi/` where it is, unused. The output root follows `LATEX_JATS_OUTPUT` and the overview folder follows `LATEX_JATS_OVERVIEW`; both exist for scratch copies and tests.

### Tokens: how content is protected

pandoc is a good LaTeX parser but would rewrite formulas, guess citations and lose labels. So before pandoc sees the text, `normalize` replaces every formula, citation, [cross-reference](docs/10-glossary.md#g-xref), label and heading marker by an opaque **token**: a word pandoc cannot spoil, such as `XJATSINL0005X`. The exact original lives in `07_normalize/tokens.json`. After pandoc, the [walker](docs/10-glossary.md#g-walker) expands each token back into JATS elements. Six kinds exist:

| Token | Stands for | Becomes |
|----|----|----|
| `XJATSDISPnnnnX` | a display formula (its TeX, tags, labels) | `<disp-formula id><label/><alternatives><tex-math/><mml:math/></alternatives>` |
| `XJATSINLnnnnX` | an inline formula | `<inline-formula id><alternatives>…` |
| `XJATSCITEnnnnX` | one key of a `\cite` | `<xref ref-type="bibr" rid="rN">N</xref>` |
| `XJATSREFnnnnX` | a `\ref` / `\eqref` | `<xref>` to the element whose `\label` it names (resolved last) |
| `XJATSLABELnnnnX` | a `\label` | the `id` of the enclosing sec / fig / table-wrap / fn / statement |
| `XJATSHEADnnnnX` | a heading decided by `structure` | its label and role (section, appendix, ack) |

For 1409.0473v7 that is 339 [tokens](docs/10-glossary.md#g-token): 175 INL, 62 CITE, 31 HEAD, 31 REF, 25 DISP and 15 LABEL. The body stage reports "339/339 tokens placed": none was lost on the way through pandoc.

### The model contract

All model calls go through one function, `src/llm.py` `ask()`. A stage gives it a **[payload](docs/10-glossary.md#g-payload)** (plain text it built from the source), a **prompt** (the files in `prompts/<step>/`), a **response schema** (a pydantic class, sent as Gemini's JSON response schema) and a **check** function. A reply is used only when it parses into the schema and the check returns no problems. Otherwise the problems are sent back and the model is asked again, up to 4 attempts. What the model may decide is narrow by design:

| Step | The model decides | The check that keeps it honest |
|----|----|----|
| latex_digest (formerly macros) | what complex macro definitions mean (theorems, environments, delimited `\def`s) | every name, printed word and counter must come from the definitions; every listed item accounted for |
| [facts](docs/stages/03a-facts.md#st-facts) | the role of every command and environment name the body uses (citation, reference, front, float, display math, verbatim, …) | every name once; origin and package must be real; a citation’s key argument must hold bibliography keys, a reference’s label keys, a graphic’s file must be in the archive; a row that fails is dropped |
| [counters](docs/stages/03c-counters.md#st-counters) | how every counter prints and what resets it; the value of every conditional at `\begin{document}` | source lines verbatim; the format probe-expanded and compared with the paper’s own text; a conditional value must agree with code’s own reading, else `unknown` |
| [style](docs/stages/03d-style.md#st-style) | how citations print, the word `\autoref` / `\cref` put before a number, the words LaTeX prints for names and keywords (`Fig.`, `Abbildung`, `Input:`) | source lines verbatim; the paper’s own definition must be repeated exactly; a word that differs from the English default needs a witness (source, or a loaded package with a reason) and must stand in the arXiv PDF text; an empty field is `unknown` |
| structure | each heading's role, level and printed number | every heading answered once; title words exactly the source's; consistent level offset |
| front | which front-matter text is title, author, affiliation, e-mail, funding… | verbatim copies; every front-matter word lands somewhere or in `unused` with a reason |
| references | where each field of a reference starts and ends | the segments joined must equal the entry text, character for character |
| formulas | a converter-only rewrite of TeX that no engine can read | must convert, and keep the same letters, digits and symbols; the original TeX is still shipped |
| body_raw | what an unreadable raw LaTeX node prints (drop / text / latex / xml) | no word or formula token lost or added; well-formed, allowed elements only |
| links | printed numbers of custom-numbered figures; targets of ambiguous "(1.3)" mentions | each figure exactly one unique number; targets only from the given candidates |
| validate_fix | a markup-only repair of a block the schema rejects | same words, same tex-math, same ids, well-formed |

### Caching and \$0 replay

Nothing is paid for twice. Three layers make re-runs free:

1.  **Stage output on disk.** `latex_digest`, `facts`, `counters`, `style`, `structure`, `front`, `references` print "`exists (use --update to ask again)`" and do nothing (`facts`, `counters` and `style` first re-verify their rows with the current code, at \$0) when their JSON exists. `body` and `links` keep per-item caches (`raw_decisions.json`, `model_decisions.json`) and re-check them against today's rules.
2.  **Call-log replay.** Before any request, `llm.replay()` looks in `00_api_call_logs/` for an earlier *accepted* call of the same step with the same prompt text and the same payload hash (sha256, first 16 hex characters). If today's check still passes that reply, it is reused for \$0, even under the kill switch. Steps can widen the match: `validate` renumbers generated ids (`renumber`), `front` adapts an earlier reply (`adapt`) and may reuse a once-rejected reply that passes today (`reuse_rejected`).

Because the cost report sums the [call logs](docs/10-glossary.md#g-calllog), `pipeline.py` moves the old logs of a model stage that is about to be asked again (with `--update`, or when its output folder is empty) out of `00_api_call_logs/` into `00_api_call_logs_archive/<UTC time>_<stage>/` in the paper folder, and prints `` archived N old `stage` call logs to …: cost shows this run only (nothing deleted) ``. No reader looks in the archive, so archived calls are neither counted nor replayed, but nothing is lost. The ledger is never touched. (Before 1 Dec 2026 those logs were deleted.)

### Money: ledger, kill switch, no cap

- **There is no spending cap, at any level.** The tool never refuses or stops a model call because of how much has been spent. The owner decided this on 17 Dec 2026 and it was done on 20 Dec 2026: there is no per-paper lifetime cap, no run cap (not under `LATEX_JATS_RUN_ID` either), no projected worst-case check, and no `budget` block in `scripts/config.json`. `ledger.check_budget()`, `cap_usd()` and `run_cap_usd()` no longer exist, `status` adds no “budget cap reached” reason, and `cost` prints no cap. `pipeline.py --max-usd` is still accepted so old command lines run, prints one note and is ignored; the variables `LATEX_JATS_MAX_USD_PER_PAPER`, `LATEX_JATS_MAX_USD_PER_PAPER_RUN` and `LATEX_JATS_MAX_USD_RUN` do nothing. Cost is recorded and reported only. To control spend, use `--no-model`, `LATEX_JATS_NO_MODEL=1` or, for the three model sub-steps of the digest, `--estimate` (names or candidates, estimated tokens and projected cost, no call).
- **Ledger.** `data/output/<id>/cost_ledger.jsonl`: a `start` line before every request and a `done` line after it, rejected attempts included. The `start` line is written under one lock (a thread lock plus `flock` on a lock file in the system temp folder), so parallel threads and processes see each other. A `start` without `done` (a killed or crashed run, or a call still in flight) is charged its projection: the input estimate plus the call’s `max_output_tokens` at the output rate. The tool never deletes or rewrites this file; to reset a paper’s count, rename it by hand (calls made before 2026-11-01 21:11 UTC, when the ledger was introduced, are seeded again; later ones are not).
- **Projected cost.** The `start` line records `projected_usd`. Its only use is the charge for a call that never got a `done` line; it gates nothing. The ceiling is per call: the thinking allowance of the level (8,000 / 12,000 / 24,000 tokens for minimal / low / medium, 65,536 for high) plus room for the answer (three times the input, at least 4,096), at most 65,536 tokens. The ledger of 11 Nov 2026 quoted under [stage 17](docs/stages/17-cost.md#st-cost) shows \$0.246 per call, which is the flat 65,536-token ceiling of that date.
- **Run id and spend report.** When `LATEX_JATS_RUN_ID` is set (paid batch runs), each call also appends a `start` and a `done` line to `data/spend/<run id>/spend_report.jsonl`, and `spend_report.md` lists the paid calls. It is a report; it limits nothing. `LATEX_JATS_SPEND_DIR` moves it and `LATEX_JATS_PAID_REASON` sets the reason written on each line.
- **Unpriced model.** A model or date that `prices.json` has no rate for is refused before anything is sent (`UNPRICED MODEL`, exit 3, exception `llm.BudgetStop`), because the call would be paid and recorded as \$0. This is bookkeeping, not a cap, and the only cost-related refusal the tool has. The exception class keeps its old name; it now means only this.
- **Kill switch.** `LATEX_JATS_NO_MODEL=1` makes every call raise `MODEL BLOCKED` before anything is built, logged or sent (exit 3). Tests lift it only through the `model_calls_allowed` fixture.
- **Prices.** `scripts/prices.json`, effective-dated. gemini-3.8-flash costs \$0.75 per million input tokens and \$3.75 per million output tokens until 2026-12-31, then \$1.50 and \$7.50. **Thinking tokens are billed at the output rate.** Batch rates apply only to calls logged with `"batch_api": true`; the tool sends none today.

### Verdicts and exit codes

| Outcome | Meaning | Typical next step |
|----|----|----|
| · ACCEPTED | final XML exists; schema valid; every fidelity check ran and passed; 0 PMC errors outside `ACCEPTED_ERRORS`; the results carry the SHA-256 of the current XML; the package verifies; every model call succeeded or was provably resolved; the pipeline did not stop | deliver `<id>.zip` |
| · QUARANTINED | any gate failed or is missing; `reasons` lists every one | read reasons, fix the stage, prompt or source, rerun `--from` that stage |
| · SOURCE_ERROR | the input LaTeX is broken (no `\end{document}`, unclosed environment, missing figure or `\input` file…); model stages refuse to run until the source changes | fix the archive, rerun from `sources` |

| Exit code | From | Meaning |
|----|----|----|
| `0` | any script | success (`status.py`: ACCEPTED) |
| `1` | stages, `status.py` | done with issues / failed check / QUARANTINED. `pipeline.py` carries on after exit 1 from `fidelity`, `pmc_style`, `package` and `status`, and stops after any other stage. |
| `2` | `pipeline.py`, `setup.py` | a bad command line: an unknown flag, or a stage name that no longer exists (`macros` is now `latex_digest`, `doi` was removed on 14 Dec 2026) |
| `3` | model stages | `MODEL BLOCKED` or `UNPRICED MODEL` |
| `4` | `inventory`, `pipeline.py` | SOURCE_ERROR |
| `5` | `sources`, `drawings`, `preview`, `pipeline.py` | Docker is needed for a TeX compile and is not running, or the TeX image cannot be built (`docker_pending.json` in the stage folder). Start Docker Desktop and resume with `--from <stage>`. At `preview` (after `status`) the verdict stands and the run still ends with 5. |
| `130` | `pipeline.py` | killed by SIGINT/SIGTERM. The run is still recorded in `run_history.jsonl`. |

**Warnings.** Besides the verdict, `status.json` can carry a `warnings` list: facts a person should know that do not make the paper wrong. Today there are two (`status.py`): an arXiv paper whose license could not be fetched (the XML then has no `<license>`), and a local paper's placeholder pub-date. `status` prints each one as a `WARNING:` line after the verdict and its reasons. Warnings never change the verdict or the exit code, and the key is left out when there are none (as for the six sample papers).

## Cost guard, kill switch, early stop

- **No spending cap.** The tool never refuses or stops a model call because of how much has been spent (decided 2026-12-17, removed 2026-12-20: no per-paper, per-run or run-wide cap, no `budget` block in `config.json`; `--max-usd` is accepted and ignored). Cost is recorded and reported only.
- **The ledger is never wiped by the tool.** It holds one `start` line before and one `done` line after each call.
  A call with a `start` and no `done` (still in flight, or the run was killed or crashed) is charged its projection (input estimate + `max_output_tokens`). The `start` line is written under one lock (thread lock + `flock`, lock files in `$TMPDIR/latex-jats-locks/`), so parallel threads and processes see each other.
  Clearing call logs, `--update` and reruns all keep it.
  To start a paper's count again, delete or rename `cost_ledger.jsonl` yourself (calls made before 2026-11-01 21:11 UTC are seeded again, later ones are not).
  `17_cost/cost_report.html` shows the ledger total next to the cost of the latest run.
- **Kill switch.** With `LATEX_JATS_NO_MODEL=1` in the environment, every model call is refused
  (`MODEL BLOCKED`, exit 3). Combined with `--no-model`, a rerun can only replay cached replies and costs nothing:
  ```bash
  LATEX_JATS_NO_MODEL=1 python3 -B scripts/pipeline.py <id> --from inventory --no-model
  ```
  A **new paper has no reusable digest**. There is no stub: `--no-model` stops at `latex_digest` with `MODEL BLOCKED` and names the one paid call, then the free replay:
  ```bash
  python3 -B scripts/pipeline.py <id> --only latex_digest --update
  python3 -B scripts/pipeline.py <id> --from inventory --no-model
  ```
- **Unpriced model.** A model (or date) that `prices.json` does not price is refused before sending (`UNPRICED MODEL`, exit 3), because it would be recorded at $0. This is the only cost-related refusal.
- **Unreadable logs.** A truncated `call.json` is skipped and reported by `status` (a QUARANTINED reason), `cost` and `runlog` ("not priced" / unreadable). `call.json` and `write_text` are written atomically. A `status.py` crash makes the pipeline write QUARANTINED ("status.py did not decide"); `run_history` records a verdict only from a `status.json` written in this run.
- **After `status`.** A failure in `cost`, `preview` or `overview` is a warning: the verdict stands, the remaining stages still run, and the run exits 1 ("DONE … but failed after `status`").
- **Replay** matches the model too: a new PDF, prompt, mode or model asks again; with an identical payload the prompt must also match. An `advice:` is accepted only if that text was in the previous feedback.
- **Killed runs count.** Ctrl-C/SIGTERM on `pipeline.py` still appends to `run_history.jsonl`, with `stopped: killed ...`.
- **validate stops on a plateau.** The schema-fix loop stops when a round does not reduce the error count.
- **validate reuses its earlier fixes.** Before asking, a block whose request (prompt + block + errors) is
  identical to an earlier accepted call in `00_api_call_logs` gets that reply again, if today's checks still
  pass, for $0. A block that differs only by renumbered table/figure ids (`tabN`, `figN`) also reuses its earlier fix, with the ids renamed. This also works with `--no-model`. Its logs are kept, like every other cached stage, unless you pass `--update`.
- **SOURCE_ERROR.** `inventory` checks the LaTeX source itself and writes `02_inventory/source_check.json`.
  It flags these cases:
  - `\begin{document}` or `\end{document}` is missing;
  - an environment is opened but not closed;
  - a `}` closes nothing;
  - a figure file is missing from the archive;
  - an `\input` file is missing, or points outside the archive.

  Dead code (`\iffalse`, comments) is ignored, and a file named in `\IfFileExists` is optional (logged as "optional input not found").

  On any of them the paper gets status `SOURCE_ERROR` with the reason, and no model stage runs. **Nothing is spent.**
  Fix the source (`data/input/<id>.tar.gz`), then rerun from `sources`.
  Weaker signals (no `.bbl`, an unclosed `{` that LaTeX tolerates) are printed as warnings only.

`--model` / `--thinking-level` are forwarded to every model stage and override `scripts/config.json`.

Cost shows the latest run only: before running, `pipeline.py` moves the old call logs (`00_api_call_logs/*_<step>`) of each model stage that will call the model again (with `--update` or when its output folder is empty) to `data/output/<id>/00_api_call_logs_archive/<UTC time>_<stage>/` and prints ``archived N old `<stage>` call logs to …: cost shows this run only (nothing deleted)``. No reader looks in the archive, so those calls are neither counted nor replayed, but nothing is lost (until 1 Dec 2026 they were deleted). A stage that reuses its cached output keeps its logs, so the report still shows what that output cost; a note says so.

## Configuration

- `model`; `thinking.default` (`medium`) and `thinking.per_call` (`latex_digest` medium, `validate_fix` `high`). A call rejected `escalate_after_rejections` (2) times is retried at `escalate_to` (`high`).
- `tag_set`: `publishing` (JATS 1.4 Publishing, MathML3) or `archiving`; `validate` uses that DTD + XSD.
- `journal`: journal-meta written by `assemble`. **The ISSN `0000-0000` is a placeholder, not a real ISSN** (`issn_is_placeholder: true`); replace it once the journal's ISSN is issued.
API keys are read from the machine environment only; there is no `.env` file.

Every key of `scripts/config.json` and `scripts/prices.json`, and every environment variable, is in the [CLI reference](docs/06-cli-reference.md#cli-config).

## Stage reference

Each stage below opens to: its script, what it reads and writes, what it is for, and the rules the README has always kept about it. The complete page of a stage (examples, every table, every check) is linked from its block and lives in [`docs/stages/`](docs/stages/).

<details>
<summary><b>01 · sources</b> — unpack and flatten <i>(code only)</i></summary>

|  |  |
|----|----|
| Script | `scripts/sources.py <paper_id> [--tar TAR]` |
| Reads | the source archive, from (in order) `--tar` (copied to `data/input/<id>.tar.gz`), an existing `data/input/<id>.tar.gz`, or, for an arXiv id only, a download of `arxiv.org/src/<id>`. For an arXiv id the PDF is fetched beside it on a best-effort basis; a local paper's PDF must be placed at `data/input/<id>.pdf`. |
| Writes | `01_sources/files/` (the unpacked archive), `main_flat.tex`, `sources.json`, `arxiv_meta.json` |
| Read next by | every later stage (`main_flat.tex` is the single source of truth); `assemble` (arXiv metadata); `package` (figures, PDF) |

**Purpose.** Turn an archive of many files into one flat LaTeX file that later stages can read without knowing about `\input` or the archive layout.

**Rules and details** (kept from the project's earlier README):

- unpack (safely: paths confined to the archive, 2 GiB cap, `max_unpacked_mb` in config.json; a `00README` toplevel or `\input` outside the archive is refused), find main file (a `subfiles`/`standalone` file contributes only its body; commented-out `\documentclass` ignored), inline `\input` / `\import` / `\subimport` (a file input twice is kept twice), inline `.bbl`, read each file with its own encoding (inputenc, then main's, UTF-8, cp1252, latin-1; a guess is logged as `warning:`), fetch arXiv PDF

- also: TikZ / circuitikz / tikz-cd / chemfig drawings compiled to PDF figures **in Docker** (900 s time cap per paper; `src/drawings.py`); each drawing's page is reset to `standalone`'s own geometry after the paper's preamble (a style such as NIPS shifted drawings off the page) and then measured (`drawings.page_problem`: a blank page, or ink on one page edge with a wide blank band on the opposite side, is refused and the next preamble tried); a drawing that fails to compile or to pass that measurement stays as LaTeX and is logged; if Docker is down the stage stops (exit 5)

**[Full reference of this stage →](docs/stages/01-sources.md)**

</details>

<details>
<summary><b>02 · inventory</b> — count and source check <i>(code only · gate)</i></summary>

|  |  |
|----|----|
| Script | `scripts/inventory.py <paper_id>` |
| Reads | `01_sources/main_flat.tex`, `files/` |
| Writes | `02_inventory/source_inventory.json`, `source_check.json` |
| Read next by | `fidelity` (the yardstick), `pipeline.py` (the SOURCE_ERROR guard), `status` |

**Purpose.** Count everything a reader of the source would see, *before* any conversion and with no knowledge of later stages: words, display and inline formulas, citation keys, bibliography items, figures, graphics, captions, tables, footnotes, headings, labels, references and URLs. Every count must be found again in the final XML. It also checks the input itself for errors, so no money is spent on a broken paper.

**What is counted is what prints.** The inventory does not count the text as written; it counts what a typesetter would print, so it first reduces the body the way `normalize` will: dead code (`\iffalse`, a false branch) and definitions that print nothing are dropped; the paper's own macros and environments that print content are expanded (`src/typeset.py`, so `\title{\mytitle}` counts the formula and the footnote the macro prints); a macro argument that is only a `\label` or `\ref` key is not counted as words; `\caption[short]{long}` counts only the long text; `\ce{H2O}` counts as it prints. Formulas inside the bibliography are not counted here (they belong to `references`). The verified rows of `03_latex_digest` (cite commands, verbatim and generated-list names, known conditional values) are read too when they already exist, and the names used are stored in the file (`facts_registries`, `facts_cite_commands`, `counters_conditionals`) so a later stage can tell that a count was made with different registries. A first run, with no digest yet, uses the static tables only.

**[Full reference of this stage →](docs/stages/02-inventory.md)**

</details>

<details>
<summary><b>03 · latex_digest</b> — the model reads the whole paper once <i>(model)</i></summary>

|  |  |
|----|----|
| Script | `scripts/latex_digest.py <paper_id> [--update] [--model M] [--thinking-level L]` |
| Reads | the whole paper: `main_flat.tex`, archive `.tex` files flatten did not inline, every local `.sty` and `.cls` |
| Writes | `03_latex_digest/latex_digest.json` (and `required_sites.json` before the first call) |
| Read next by | `structure` (author heading commands), `normalize` (expansion + standard preamble), `body` (theorem table), `front`, `fidelity`; then its own four sub-steps, in this order: [`facts`](docs/stages/03a-facts.md#st-facts), [`drawings`](docs/stages/03b-drawings.md#st-drawings), [`counters`](docs/stages/03c-counters.md#st-counters) and [`style`](docs/stages/03d-style.md#st-style) |

**Purpose.** The model always runs (no complexity skip) and always receives the whole paper. It returns the full macro table, the author heading commands, theorems, environments, `other_definitions` and `external_names`. Code never guesses meaning: it verifies every row and fails loudly after the retry limit. An older `03_macros/macros.json` is renamed on first use to `03_latex_digest/latex_digest.json` (same `stage_dir` migration as the other legacy folders); `status` and `cost` still read the old names from ledger rows (`LEGACY_STEPS`). New runs write only `03_latex_digest`. Passing the old stage name `macros` to `pipeline.py --from/--to/--only/--skip` exits 2.

**Split = the answer list only, never the paper.** Every call sends the whole paper. When the answer is too long for one reply, only the rows still to return are split (`ROWS_PER_CALL` 100; a truncation halves that list). The paper text is not cut.

**Rules and details** (kept from the project's earlier README):

the model reads the whole paper (every call sends the whole paper; split = the answer list only) and returns the macro table, author heading commands, theorems, environments, `other_definitions` and `external_names`; code verifies every row: verbatim source, arguments, each definition site of a name defined twice (`superseded_rows`), heading coverage, theorem counters (shared, `\newaliascnt` aliases, wrapper-made theorems), and that every command/environment the body uses is covered. If more than 100 required macro sites, call `paper` (non-macro sections) then `digest_01`… (`ROWS_PER_CALL` 100). A/B calls (`paper`, `digest_*`) use `ask()` up to 4 attempts; fix rounds are one-shot. A stored digest is re-verified with the current code every time it is reused (no model call); if it no longer passes, the stage stops: `FAILED: stored latex_digest.json no longer verifies under current code …; rerun with --update`. Schema version 4 is not reused from a schema-3 file

**[Full reference of this stage →](docs/stages/03-latex-digest.md)**

</details>

<details>
<summary><b>03a · facts</b> — the role of every command and environment name <i>(model · sub-step)</i></summary>

|  |  |
|----|----|
| Script | `scripts/digest_facts.py <paper_id> [--update] [--model M] [--thinking-level L] [--no-model] [--estimate]` |
| Reads | `latex_digest.json` (so it must exist), `main_flat.tex`, the archive `.tex` files, local `.sty`/`.cls`, `02_inventory/source_inventory.json` (loaded packages, bibliography keys, label keys) |
| Writes | `03_latex_digest/facts.json`; rebuilds `02_inventory` at \$0 when the roles add a citation command the inventory did not know |
| Read next by | every stage that used a hand-kept list of command names (see the table “Where each role is consumed” below), through the one registry `src/facts.py` |

**Purpose.** `latex_digest` settles what a paper’s *own* definitions mean. It cannot say what a name from a package or a class does: `\citep` is a citation, `\ref` prints a number, `\begin{IEEEeqnarray}` is display math, `\hologo` prints a logo. Until the digest redesign (phases 2–4, `DIGEST_V5_DESIGN.md`) each stage kept its own static list of such names (`CITE_COMMANDS`, `FRONT_COMMANDS`, the display-math environments, …) and a name outside the list was silently misread. `facts` asks the model, once per paper, for the **role** of every command and environment name the body uses. Code checks each answer against the paper and the verified roles then *add to* or *refine* the static lists. The rule of the whole redesign holds here too: the model decides the meaning, code verifies, a row that cannot be verified is dropped, and a missing or stale file means the stages behave exactly as they did before this step existed. `facts` is not a numbered stage: it is addressed like one (`--only facts`, `--skip facts`, `--from facts`, `pipeline.py --list` prints it as the second line under `latex_digest`) and runs right after it, in the same output folder.

**What is asked.** Code builds the list, not the model. Every command (outside math, in the body and in the top-level preamble calls) and every environment the body uses, minus the names the digest already settled (the heading and non-heading commands, the theorem environments). For each name the payload shows how many times the body calls it, up to two example calls (160 characters each) and, when the archive defines it, its local definition (700 characters). A call carries at most `NAMES_PER_CALL` = 120 names; a longer list is split into `facts_01`, `facts_02`, … (every call still sends the whole paper).

**Rules and details** (kept from the project's earlier README):

a sub-step of `latex_digest`: it runs right after it (`pipeline.py <id> --only facts`, or `python3 -B scripts/digest_facts.py <id>`), in the same output folder, and writes `03_latex_digest/facts.json`. One more model call (item `facts`; one per 120 names) returns the role of every command and environment name the paper calls and the digest did not already decide: `citation` (`cite_form`, `key_arg`), `reference` (`ref_form`, `label_arg`), `front` (`part`, `content_arg`), `float` (`float_kind`, counter, printed name), and the roles `back_block`, `math`, `verbatim`, `list`, `graphic`, `drawing`, `bibliography`, `generated_list`, `fixed_text`, `proof`, `math_display`, `caption`, `subfloat`, `formatting`, `no_print`, `text`, `other` (stored and verified; since 22 Dec 2026 `math_display`, `back_block`, `generated_list`, `fixed_text`, `verbatim`, `bibliography`, `list`, `proof`, `no_print` and `drawing` are read by stages, the others are stored only). Code verifies each row (bibliography keys in the `key_arg` group, `\label` keys in the `label_arg` group, argument counts, archive files, loaded packages, environments-only roles); a rejected row goes back in a fix round (3 attempts) and a row that is still wrong is dropped, never defaulted. Consumers (`normalize`, `references`, `inventory`, `integrity`, `front`, `jats_walk`, `stymacros`, `texutil`) read it through `src/facts.py`, which merges the verified rows with the old name tables (a model fact only adds or refines, never removes) and prints `facts: <name> model=<role> static=<role>` when they disagree. A paper with no `facts.json`, or one whose `latex_digest.json` changed since (a hash of the digest's decisions ties them), behaves exactly as before. `--update` re-asks; `--no-model` reuses a valid `facts.json` and otherwise skips the step with one log line (never an error); `digest_facts.py <id> --estimate` prints names, estimated tokens and projected cost without a call. A failed `facts` call whose later `facts.json` keeps only checked rows is resolved in `status` (`resolved_calls`, "later facts file"). Thinking level: `thinking.per_call.facts` in `config.json`.

**[Full reference of this stage →](docs/stages/03a-facts.md)**

</details>

<details>
<summary><b>03b · drawings</b> — compile the drawings the facts name <i>(code only · sub-step)</i></summary>

|  |  |
|----|----|
| Script | `scripts/digest_drawings.py <paper_id> [--force]` (no model, no `--update`, no `--no-model`) |
| Reads | the verified `drawing` rows of `facts.json` (through `src/facts.py`), `01_sources/main_flat.tex` (or its copy from before this pass), the unpacked archive in `01_sources/files/`, the paper’s own preamble |
| Writes | in `01_sources/`: `jats-drawings/drawing-v1.pdf`, `drawing-v2.pdf`, … (and the PNG that `sources` would make from a PDF figure), a changed `main_flat.tex`, the copy `main_flat_pre_drawings.tex`, and in `sources.json` the records tagged `"pass": 2` and `drawings_verified`; it rebuilds `02_inventory` at \$0 when the flat file changed |
| Read next by | every later stage (`main_flat.tex` is still the single source of truth); `digest_facts` reads the pre-pass copy, so its question stays the same |

**Purpose.** pandoc cannot read a drawing made with TikZ, so `sources` (stage 01) compiles each one in Docker into a picture and puts `\includegraphics` in its place. It does that with a short *static* table of drawing environments it knows: `tikzpicture`, `circuitikz`, `tikzcd`, `chemfig`. But a package can bring a drawing environment of its own (the `quantikz` circuit environment, a `pstricks`-like command), and the only way to know that such a name draws a picture is to ask the model what it is, and the model is asked in `facts`, which runs *after* `sources`. The `drawings` sub-step is the second drawings pass, right after `facts`: it compiles what the verified facts call a drawing and the static table does not know. It makes no model call. The model says *this name draws*; code finds the calls, compiles them with the same code as `sources` (`drawings.render_drawings`, Docker, `pdflatex` then `lualatex`), and **measures the result** before it trusts the row.

**Rules and details** (kept from the project's earlier README):

**`drawings`** is the sub-step between `facts` and `counters` (`pipeline.py <id> --only drawings`, or `python3 -B scripts/digest_drawings.py <id> [--force]`). It makes **no model call**, so it has no `--update` or `--no-model`. `sources` compiles the static table of drawing environments (tikzpicture, circuitikz, tikzcd, chemfig) before any digest exists; `drawings` then compiles the package or class environments and commands that the verified `drawing` rows of `facts.json` name and the static table lacks (a name the archive defines itself is read from its definition, never from the model). The same Docker compile as `sources` (`drawings.render_drawings`), the same failure path (a call that does not compile stays LaTeX plus a log line), and the same page reset and page measurement, plus a witness on the result: at most 80 words of text and a drawn path or image in the compiled page, so a model row alone never turns words into an image. The flat source before the pass is kept as `01_sources/main_flat_pre_drawings.tex` (`digest_facts` reads that copy). Exit 5 when Docker is down (resume with `--from drawings`). Separately, the paper's own wrapper around a static drawing (a local environment or command whose definition opens and closes a `tikzpicture`) is rendered whole at its call by `sources`.

**[Full reference of this stage →](docs/stages/03b-drawings.md)**

</details>

<details>
<summary><b>03c · counters</b> — how numbers print, which branch is typeset <i>(model · sub-step)</i></summary>

|  |  |
|----|----|
| Script | `scripts/digest_counters.py <paper_id> [--update] [--model M] [--thinking-level L] [--no-model] [--estimate]` |
| Reads | `latex_digest.json` (so it must exist), `main_flat.tex`, archive `.tex` files, local `.sty`/`.cls`; the arXiv PDF in `data/input/` only for the title-note marks (read by the consumers, not by this script) |
| Writes | `03_latex_digest/counters.json`; rebuilds `02_inventory` at \$0 when a conditional value differs from what the inventory counted (`counters_conditionals` in `source_inventory.json`) |
| Read next by | `structure`, `front`, `normalize`, `inventory`, `links`, the walker, `fidelity`, through `src/counters.py` and `texutil.live_text` |

**Purpose.** Two questions about a paper cannot be answered by looking at one line of its source. **How does a counter print?** `\theequation` is `S\arabic{equation}`, `\thefigure` is `\thesection.\arabic{figure}`, a report class numbers equations by chapter, the appendix restarts figures as A.1. **Which branch of a conditional is typeset?** `\ifanon ... \else ... \fi`, `\ifCLASSOPTIONcompsoc`, an etoolbox toggle, a comment environment. The model states both, code measures the same facts from the source and the two must agree; the verified rows then feed the number plans of the link stage, the equation numbers of the normalizer, the walker’s theorem labels and the text every stage reads.

**What is asked.** Code decides the candidates, one call per 80 of them (`item = counters`, or `counters_01`, …; prompt `prompts/latex_digest/counters/core.md`; thinking `thinking.per_call.counters`; at most 3 attempts). **Counters:** equation, figure, table and footnote when the paper uses them; subfigure and subtable when it has sub-floats; every theorem counter of the digest; every custom float counter; every counter that `\newcounter`, `\renewcommand{\the<c>}`, `\numberwithin`, `\counterwithin`, `\counterwithout`, `\@addtoreset` or `\newtheorem[..]` mentions. Each gets a `body` row; an `appendix` row only when the paper has `\appendix` (or `appendices`) and prints it differently; a `title` row only for the footnote counter. A row has `counter`, `region`, `format` (the LaTeX text of `\the<counter>`), `reset_by`, `source` (verbatim lines of the paper), and, when a class or package decides, `origin` (`class-knowledge` or `package`), `package` and `reason`. **Conditionals:** every `\newif` flag, class-option switch and other non-primitive `\ifX` the paper uses, every `\iftoggle` / `\nottoggle`, every comment environment (`\excludecomment`, `\includecomment`, `\specialcomment`) and every `\ifdefined\X`. A row has `name`, `kind` (`newif`, `class_option`, `toggle`, `comment_env`, `ifdefined`, `other`), `value` (`true`, `false`, `unknown` at `\begin{document}`), `source`, and for a class option the `option` and a `reason`.

**Rules and details** (kept from the project's earlier README):

the next sub-step of `latex_digest` (after `facts` and `drawings`; `pipeline.py <id> --only counters`, or `python3 -B scripts/digest_counters.py <id>`) and writes `03_latex_digest/counters.json`. One model call (item `counters`; one per 80 candidates) answers, for every counter the paper uses and every conditional switch it contains (`\newif` flags, `\iftoggle`, comment environments, `\ifdefined`), what the paper prints and which branch is typeset. A counter row says how `\the<counter>` prints (`\arabic{equation}`, `S\arabic{equation}`, `\thesection.\arabic{figure}`, `(\alph{subfigure})`, `\fnsymbol{footnote}`), in the body, the appendix and the title block, and which counters reset it. Code first measures every candidate from the source and then checks each row: every candidate answered exactly once (missing, duplicate or extra rows are hard problems), `source` verbatim, a conditional `value` must agree with what code reads (`unknown` is always allowed), the format must expand to a well-formed label that changes with the counter, `reset_by` must name existing counters. A rejected row goes back in a fix round (3 attempts); a row still wrong is dropped, never defaulted. Consumers read it through `src/counters.py` and `src/conditionals.py` and only add to what the code already did: `texutil.live_text` (the typeset branch of every known conditional, used by every stage; `unknown` keeps both branches), `normalize` equation numbers, `float_counters` (figure/table numbers, panel letters, footnote labels), `jats_walk` theorem numbers; a disagreement prints `counters: <what> model=<x> static=<y>`, and an `unknown` or unverifiable row keeps today's behaviour and adds a `counters:` note to `status.json`. No `counters.json` (or one whose digest or `main_flat.tex` changed) behaves exactly as before. The mark a title note (`\thanks`, `\footnote` in `\title`/`\author`) prints is the class's: `src/class_maketitle.py` evaluates the `\if@titlepage ... \else ... \fi` structure of the class file's `\maketitle` for the options in force (article: notitlepage, `*`; report and book: titlepage, `1`; the options `titlepage` / `notitlepage` override) and answers unknown (no guess) when it cannot read it; `src/title_marks.py` then measures the PDF (the mark right after the author name and right before the note's own text must agree) and, when it contradicts the class / model reading, the PDF wins and one line `counters: title footnote labels class/model=<x> pdf=<y>` is printed. A title note alone makes `footnote` a candidate even when the body has no footnote. A conditional with a known value changes the live headings: run `structure --update` once after it, and `02_inventory` is rebuilt at $0 when the values changed. `--update` re-asks; `--no-model` reuses a valid file and otherwise skips with one log line; `digest_counters.py <id> --estimate` prints candidates, estimated tokens and projected cost without a call. Thinking level: `thinking.per_call.counters` in `config.json`.

**[Full reference of this stage →](docs/stages/03c-counters.md)**

</details>

<details>
<summary><b>03d · style</b> — how citations and names print <i>(model · sub-step)</i></summary>

|  |  |
|----|----|
| Script | `scripts/digest_style.py <paper_id> [--update] [--model M] [--thinking-level L] [--no-model] [--estimate]` |
| Reads | `latex_digest.json` (so it must exist), `main_flat.tex`, the archive `.tex` files, local `.sty`, `.cls` and `.bst` files, and the arXiv PDF `data/input/<id>.pdf` (its text through `pdftotext`) as the witness for every word that is not the English default |
| Writes | `03_latex_digest/style.json` (no folder of its own) |
| Read next by | `citestyle`, `refnames`, `latexfix`, `integrity`, `links`, `fidelity`, `pdf_labels`, `assemble` and `jats_walk`, through the one registry `src/style.py` (see the table “What reads the rows” below) |

**Purpose.** A paper prints many words its author never typed. LaTeX puts “Figure” in front of every figure number, “References” above the bibliography, “Proof.” at the start of a proof and “Require:” at the top of an algorithm. A journal class, a package, a language (German prints “Abbildung”) or one line of the author’s preamble can change any of them, and so can the way citations look: `[1]`, `(Smith, 2020)` or raised numbers. The XML has to carry the words the PDF shows, and before this step each stage guessed them from a short list of English defaults. `style` is the last of the sub-steps of `latex_digest` (phase 5 of the digest redesign, `DIGEST_V5_DESIGN.md`, section 4). The rule is the same as for `facts` and `counters`: **the model says what the paper prints, code builds the list of what to ask, and code checks every answer** against the paper’s own text and against the arXiv PDF. It is merged since 22 December 2026 and runs right after `counters`: the pipeline order is `latex_digest` → `facts` → `drawings` → `counters` → `style` → `structure` (`pipeline.py --only style`, `--skip style`, `--from style` work like for a stage).

**What is asked.** Code builds the list, never the model; every item is answered exactly once, and a paper that has nothing to ask about gets an empty file with no call. One call carries at most 80 items (`CANDIDATES_PER_CALL`); a longer list is split into `style_01`, `style_02`, … (every call still sends the whole paper). Three kinds of row:

**Rules and details** (kept from the project's earlier README):

the fourth and last sub-step of `latex_digest` (after `counters`; the order is `latex_digest`, `facts`, `drawings`, `counters`, `style`, then `structure`; `pipeline.py <id> --only style`, or `python3 -B scripts/digest_style.py <id>`) and writes `03_latex_digest/style.json`. One model call (item `style`; one per 80 candidates) answers how citations print (`cite_style`: numeric / author_year / alpha / superscript, brackets, separators), which word `\autoref` / `\cref` put before a number (`ref_names`, babel-aware) and which words LaTeX prints for names and keywords (`printed_text`: `\figurename`, `\tablename`, `\abstractname`, `\refname` / `\bibname`, `\proofname`, the `\algorithmic...` keywords, algorithm2e's `\KwIn` / `\KwRet` ..., `<env>name` of the paper's own float environments). Code builds the candidate list from the source and checks every row: each candidate answered exactly once, `source` verbatim, the paper's own definitions and settings must agree with the row, a word that differs from the English default needs a witness (verbatim source line, a loaded package with a reason, or a babel / polyglossia language code read from the source) AND must stand in the arXiv PDF text (accents folded; a plural `\cref` word is witnessed by its own occurrence) (`pdftotext` of `data/input/<id>.pdf`). `unknown` (an empty field) always defers; a rejected row is dropped after the fix rounds (3 attempts), never used. Consumers read it through `src/style.py` and only add to what the code already did: `citestyle.detect` (a firm setting of the paper wins, a soft guess is refined), `refnames`, `latexfix` algorithm keywords, `integrity` excuses, `links` / `fidelity` / `pdf_labels` caption words, the reference-list `<title>` in `assemble`; a disagreement prints `style: <what> model=<x> static=<y>`. No `style.json` (or one whose digest or `main_flat.tex` changed) behaves exactly as before. The fidelity check `style_words` compares the XML with the verified words. `--update` re-asks; `--no-model` reuses a valid file and otherwise skips with one log line; `digest_style.py <id> --estimate` prints candidates, tokens and projected cost without a call. Thinking level: `thinking.per_call.style` in `config.json`.

**[Full reference of this stage →](docs/stages/03d-style.md)**

</details>

<details>
<summary><b>03e · The typeset source view, live text, table panels, appendix floats and acknowledgement environments · not a stage: shared readers</b> — the typeset source view and live text <i>(code only)</i></summary>

| Form in the source | What the walker writes |
|----|----|
| `\begin{subtable}{..}\caption{..}\label{..}…\end{subtable}` | one lettered `<table-wrap>` inside the `<table-wrap-group>` |
| `\subfloat[list entry][caption]{content}` (package `subfig`) | a panel; the caption’s `\label` stays on the panel; `\subfloat{content}` without a caption prints no letter |
| `\subcaptionbox[list entry]{caption}[width][inner pos][pos]{content}` (package `subcaption`) | a panel; `\subcaptionbox*{..}` prints no letter |
| `\begin{minipage}{..}…\subcaption{..}…\end{minipage}` in a table float | a panel for each minipage |
| `\ContinuedFloat` float that holds panels | a group that repeats the number of the first float; its letters go on (c), (d), as the counter does |
| minipages that hold a table each and a **typed** `(a)` / `(b)` in the text, with **no** `\subcaption` | no group: the markers stay the paper’s text (`panel_markers` reads nothing and flags nothing). If the float has **one** caption and several tabulars, it is **one** `<table-wrap>` with the markers kept as text before it (`jats_walk` `marker_para`, `table_in_marked` and `_merge_shared_captions`; found by the first paid `_simsubbox` run) |

A panel that holds only a picture becomes a `<graphic>`; words next to a table go to `<table-wrap-foot>`; a panel with nothing in it is not written. `split_table_floats` (which splits a long table into pages for pandoc) leaves a float of panels whole: splitting it made pandoc fail (found by the first paid `_simsubtab` run, 64761d5). A `\ref` to a panel prints that panel’s **own letter**, taken from its label (`links.panel_letter`), not from its place in the group, so that panel (c) of a continued float reads “Table 1c”; `integrity._panel_numbers` teaches `xref_numbers` and the label excuse the same numbers (8a42d3e). In the inventory, `\subfloat` and `\subcaptionbox` inside a table float are table panels, not sub-figures (`package_subfigures`, b0b7ec7). The HTML preview follows: `pdf_filter.lua` puts the caption on the first table of the group and lets the others follow it, with an anchor for each panel (`LJHT:`).

**the JATS of a table with panels (shape)** — `scripts/tests/test_table_panels.py · the shape, not a stored run`

**[Full reference of this stage →](docs/stages/03e-typeset.md)**

</details>

<details>
<summary><b>04 · structure</b> — heading roles <i>(model)</i></summary>

|  |  |
|----|----|
| Script | `scripts/structure.py <paper_id> [--update] [--model M] [--thinking-level L]` |
| Reads | `main_flat.tex` (headings, preamble counter commands, structural markers such as `\appendix`) |
| Writes | `04_structure/structure.json` |
| Read next by | `front` (where the body starts), `normalize` (heading rewrite and HEAD tokens), `fidelity` |

**Purpose.** LaTeX headings say little about structure in arXiv sources: a `\section` may be a chapter, a `\subsection*` may carry a hand-typed "§ 1.", and counters are restyled. One model call reads the list of headings (ids `h01`, `h02`…, with the preamble's counter redefinitions and the first words under each) and returns, per heading, a `HeadingDecision`: `role` (section \| appendix \| ack \| drop), `level`, `printed_label`, `label`, `title_latex` and `reason`. A heading written through an author command is listed with the standard command it produces and a `written as \mysection{...}` line; the model decides it like any other heading, from the produced command and the title. Offsets come from the shared finder, not from a second parse.

**Checks** (a failing reply is asked again with the problems):

**[Full reference of this stage →](docs/stages/04-structure.md)**

</details>

<details>
<summary><b>05 · front</b> — title, authors, abstract <i>(model)</i></summary>

|  |  |
|----|----|
| Script | `scripts/front.py <paper_id> [--update] [--model M] [--thinking-level L]` |
| Reads | `main_flat.tex` from `\begin{document}` to the first body heading (from `structure`) plus the preamble's `\title`, `\author`, `\affiliation`, `\date`, `\keywords`…; the acknowledgement text (funding) |
| Writes | `05_front/front.json` |
| Read next by | `normalize` (title and abstract LaTeX), `assemble` (`<article-meta>`), `fidelity` |

**Purpose.** Turn the front matter into metadata fields without the model writing any text of its own.

**Rules and details** (kept from the project's earlier README):

title, authors, affiliations, e-mails, date, abstract, keywords — copied verbatim; every front-matter word accounted for. Affiliation parts (institution, department, city, postal_code, country) are each defined in the prompt and all required in the schema; a misfiled part (`src/affparts.py`: more than one line, not a country, a digit in city, no digit in postal code) or a printed piece in no part gets an `advice:` asked once (kept answer = accepted); misfiled and unprinted parts are blanked in the kept output, with a `note:`. An e-mail must be printed whole or come from a grouped list (`\{ann, bob\}@x.org` = `ann@x.org`, `bob@x.org`; `printed_emails()` in `src/texutil.py`, also used by CHK-01) Reuse of a stored reply is by SHA-256 of the front-matter source and of the acknowledgements (a reply from before the hashes is judged once by word count, then hashed). The check also fails when the region's abstract environment is not in `abstract_latex`, when a name prints only as "Surname Given" (parts swapped), and when `date_iso` disagrees with `date_text`.

**[Full reference of this stage →](docs/stages/05-front.md)**

</details>

<details>
<summary><b>06 · references</b> — tag the bibliography <i>(model)</i></summary>

|  |  |
|----|----|
| Script | `scripts/references.py <paper_id> [--update] [--model M] [--thinking-level L] [--batch N] [--workers N]` |
| Reads | `thebibliography` entries in `main_flat.tex` (hand-written or the inlined `.bbl`); otherwise `.bib` / biblatex `.bbl` files; the preamble and local `.sty` for the citation style |
| Writes | `06_references/references.json` |
| Read next by | `normalize` (citation formatting), `links` (\[n\] links), `assemble` (`<ref-list>`), `fidelity` |

**Rules and details** (kept from the project's earlier README):

each bibliography entry cut into `<mixed-citation>` fields; segments must rejoin to the entry text exactly; citation style (`numeric`/`authoryear`/`super`/`alpha`, brackets and separators) detected via `src/citestyle.py` A stored entry is reused only when its key and text both match, and only the model's fields (`publication_type`, `language`, `segments`) come back, so a partial rerun cannot revive an old `rN` id. A `.bib` is ordered as its style sorts it (plain/abbrv/alpha sorted, unsrt in citation order) and alpha labels follow `alpha.bst` ([A+02], [AB02a]); biblatex `labelalpha` is read; a group author in braces (`{ATLAS Collaboration}`) stays one collab. Math found in a reference goes only into title fields, at whole-word positions.

**[Full reference of this stage →](docs/stages/06-references.md)**

</details>

<details>
<summary><b>07 · normalize</b> — tokenize LaTeX <i>(code only)</i></summary>

|  |  |
|----|----|
| Script | `scripts/normalize.py <paper_id>` |
| Reads | `main_flat.tex`, `latex_digest.json`, `structure.json`, `front.json`, `references.json` (cite style) |
| Writes | `07_normalize/body.tex`, `front_title.tex`, `front_subtitle.tex`, `front_abstract.tex`, `tokens.json`, `drops.json` |
| Read next by | `formulas` (tokens), `body` (the `.tex` files and tokens), `fidelity` (drops) |

**Purpose.** Produce a clean, protected LaTeX that pandoc cannot spoil.

**Rules and details** (kept from the project's earlier README):

headings rewritten, every formula / `\cite` / `\ref` / `\label` replaced by a token, user macros expanded (a hard check stops the stage if an admitted macro is still in the text: `FAILED: \<name> was admitted for expansion but N use(s) remain after normalize`), TOC copies dropped (recorded); `algorithmic`/`algpseudocode` turned into nested unnumbered lists (`list-content="algorithm"`, line numbers only with `[n]`; `algorithm2e` with simple forms is converted by `src/algo2e.py`, multi-word forms such as `\SetKwIF`, `procedure`/`function` environments and language options fail loud) and `\ce{}` (mhchem) into text (`src/latexfix.py`)

**[Full reference of this stage →](docs/stages/07-normalize.md)**

</details>

<details>
<summary><b>08 · formulas</b> — MathML twins <i>(model fallback)</i></summary>

|  |  |
|----|----|
| Script | `scripts/formulas.py <paper_id> [--no-model] [--model M] [--thinking-level L]` |
| Reads | `07_normalize/tokens.json` |
| Writes | `08_formulas/formulas.json`: `{token: {mathml, engine, tex_for_mathml?, source_tex?}}` |
| Read next by | `body` (the walker puts MathML next to tex-math), `fidelity` (MathML number checks) |

**Purpose.** Give every formula a MathML twin. **The TeX itself is never changed**: `<tex-math>` always carries the original.

**[Full reference of this stage →](docs/stages/08-formulas.md)**

</details>

<details>
<summary><b>09 · body</b> — pandoc AST to JATS <i>(model for raw nodes)</i></summary>

|  |  |
|----|----|
| Script | `scripts/body.py <paper_id> [--update] [--no-model] [--approve-paid-regate] [--model M] [--thinking-level L]` |
| Reads | `07_normalize/*.tex` and `tokens.json`, `formulas.json`, `latex_digest.json` (theorems), `references.json`, `sources.json` (image map) |
| Writes | `09_body/body.xml`, `front_parts.json`, `back_parts.json`, `walk_report.json`, `raw_decisions.json`, and when needed `paid_lock_quarantine.json` / `n03_quarantine.json` |
| Read next by | `links`, then `assemble`; `fidelity` (raw markers, labels) |

**Purpose.** Convert the protected LaTeX into JATS. **pandoc parses and our walker writes**: pandoc's own JATS writer is never used.

**Rules and details** (kept from the project's earlier README):

Stage 09 (`body`) sends the raw nodes that neither pandoc nor the $0 rules can decide (a run-in heading, a custom box, an unknown environment) to the model, one decision per node, checked by the same word/formula-token rules. This paid re-ask is **open by default** (`config.json` `body_raw_regate_paid: true`) (there is no spending cap). Close it with `"body_raw_regate_paid": false` (nodes are quarantined: `09_body/paid_lock_quarantine.json`, stage 09 exits 1) or run with `--no-model` (nodes stay `unconverted-latex` markers, exit 0). `body.py --approve-paid-regate` and `LATEX_JATS_APPROVE_PAID_REGATE` were the old second key: they are still accepted and do nothing.

**[Full reference of this stage →](docs/stages/09-body.md)**

</details>

<details>
<summary><b>10 · links</b> — numbers and hand-typed references <i>(model)</i></summary>

|  |  |
|----|----|
| Script | `scripts/links.py <paper_id> [--update] [--no-model] [--model M] [--thinking-level L]` |
| Reads | `09_body/*`, `tokens.json`, `references.json`, `main_flat.tex` (counter commands, `src/float_counters.py`) |
| Writes | `10_links/body.xml`, `front_parts.json`, `back_parts.json`, `links.json`, `model_decisions.json` |
| Read next by | `assemble` |

**Purpose.** Many authors type "(1.3)", "Fig. 5.1" or "\[10, §16.1\]" instead of using `\ref` and `\cite`. This stage numbers the [floats](docs/10-glossary.md#g-float) and links those hand-typed mentions:

**Rules and details** (kept from the project's earlier README):

figure numbers; hand-typed "(1.3)", "Fig. 5.1", "[10]" turned into links; ambiguous ones decided by the model A saved decision is reused by the mention text plus 60 characters of context each side, and only if its target is still a candidate; cached figure/table numbers are kept only for the same id and caption. A number shared by two figures or tables links nothing and prints a WARNING. "(n)" enumerators are judged against the whole paragraph, formulas counting as words. `\autoref` / `\cref` / `\Cref` print the type name ("Table 5", "fig. 2", "eqs. (1) to (3)"), `\nameref` prints the heading or caption title, `\pageref` links the target and prints its number.

**[Full reference of this stage →](docs/stages/10-links.md)**

</details>

<details>
<summary><b>11 · assemble</b> — one JATS article <i>(code only)</i></summary>

|  |  |
|----|----|
| Script | `scripts/assemble.py <paper_id>` |
| Reads | `front.json`, `10_links/*`, `references.json`, `arxiv_meta.json`, `walk_report.json`, `config.json` (journal) |
| Writes | `11_assemble/<paper_id>.xml` |
| Read next by | `validate` |

**Rules and details** (kept from the project's earlier README):

`<front>`, `<body>`, `<back>` (ack, appendices, footnotes, ref-list) into one article Editors come only from a note that is a list of 2–5-word person names; an MSC/PACS label ("PACS numbers:") is the `<title>` of the `kwd-group`; a note that a title and an author both carry is printed once; a class whose `\thanks` print unmarked (quantumarticle) gets no invented mark.

**[Full reference of this stage →](docs/stages/11-assemble.md)**

</details>

<details>
<summary><b>12 · validate</b> — DTD + XSD <i>(model on errors · gate)</i></summary>

|  |  |
|----|----|
| Script | `scripts/validate.py <paper_id> [--no-model] [--rounds N] [--recheck] [--model M] [--thinking-level L]` |
| Reads | `11_assemble/<id>.xml`; the JATS DTD and XSD in `scripts/vendor/` ([tag set](docs/10-glossary.md#g-tagset) from `config.json`) |
| Writes | `12_validate/validation.json`, `12_validate/<id>.xml`, and the **final** `data/output/<id>/<id>.xml` |
| Read next by | `fidelity`, `pmc_style`, `package`, `status`, `preview` |

**[Full reference of this stage →](docs/stages/12-validate.md)**

</details>

<details>
<summary><b>13 · fidelity</b> — prove nothing was lost <i>(model for PDF pages · gate)</i></summary>

|  |  |
|----|----|
| Script | `scripts/fidelity.py <paper_id> [--recall-only] [--xml PATH] [--unsure-pages-only] [--no-model]` |
| Reads | `source_inventory.json`, every stage's drop records, the final XML, the arXiv PDF (`pdftotext`), `03_latex_digest/latex_digest.json` |
| Writes | `13_fidelity/fidelity.json`, `fidelity_report.html`, `integrity_report.json` |
| Read next by | `status`, `preview`, `overview`; `tests/test_mutations.py` |

**Purpose.** Prove nothing was lost. Every check counts something in the LaTeX source and finds it again in the XML. Content dropped on purpose (a printed table of contents, layout commands, front-matter text that is not metadata) is listed with the stage and reason that dropped it, and only that is excused. On 1409.0473v7 all 46 checks of the stored run (27 December 2026) pass, and every one of the 35 stored `fidelity.json` files holds the same 46 check names. The table below groups them and names all 46:

**Rules and details** (kept from the project's earlier README):

source inventory vs final XML, check by check (46 checks in every stored run: `words`, `words_extras`, `order`, `float_units`, `mathml_numbers`, `sec_membership`, `funding_ack`, `formulas`, `formula_mathml`, `disp_labels`, `citations`, `xref_targets`, `xref_numbers`, `style_words`, `references`, `unicode`, `ref_ids`, `cite_style`, `panel_markers`, `figures`, `graphics`, `tables`, `footnotes`, `author_note_marks`, `headings`, `titles`, `raw`, `sty_macros`, `label_kind`, `algorithm`, `placement`, `heading_commands`, `urls`, `front_dupes`, `unused_excuses`, `authors`, `front_order`, `tex_leaks`, `enumerator_xrefs`, `printed`, `pdf_labels`, `xref_form`, `pdf_outline`, `pdf_words` (advisory), `pdf_heading_recall`, `schema`; CHK-nn integrity checks run inside it); anything dropped on purpose is listed with its reason. `words` counts the text of a reference's `<comment>` like every printed field. `pdf_heading_recall` sends every PDF page as an image by default (8 per call); `--unsure-pages-only` sends only the pages code is unsure about. Check `pdf_labels` (`scripts/src/pdf_labels.py`) compares the XML's table/figure labels with the caption lines of the arXiv PDF (`pdftotext`): it fails **only** on a confirmed mismatch, i.e. an XML label the PDF neither captions nor prints, in a series the PDF numbers 1..n once each, explained by a float the XML repeats (same caption twice, PDF prints it once), or a caption shift. Anything ambiguous (no/short PDF text, PDF numbering with repeats, appendix series the PDF does not caption, extra labels with no duplicated float) is an informational note in `fidelity.json` (`data.level: info`) and never stops a paper. A check that could not run (`pdf_heading_recall` with the model blocked or no PDF) fails. Integrity excuses (Table A): the autoref-name excuse also covers `\cref` / `\Cref` names (from `refnames.cleveref_names`, budget = their keys) and `\nameref` titles (word for word the target's title, budget = `\nameref` keys). `panel_markers` (`integrity.check_panel_markers`): the (a), (b), ... markers of every figure's panels, including a minipage's typed marker kept as the panel caption, must be the source's (typed, or the caption package's letters continued across `\ContinuedFloat` floats), one per panel, and the PDF text must print the same marker before the panel caption. `xref_numbers` (a link whose text is a bare number must show the number its target prints) and `style_words` (the words the paper prints for names and keywords, from `style.json`, must be the XML's). Further checks: `formula_mathml`, `disp_labels`, `xref_targets`, `front_order`, `urls`, `graphics`, `author_note_marks`, `enumerator_xrefs`, and the advisory `pdf_words` (never a gate).

**[Full reference of this stage →](docs/stages/13-fidelity.md)**

</details>

<details>
<summary><b>14 · pmc_style</b> — PMC Style Checker <i>(code only · gate)</i></summary>

|  |  |
|----|----|
| Script | `scripts/pmc_style.py <paper_id> [--style {article,manuscript,book}]` |
| Reads | the final XML; PMC's Style Checker [XSLT](docs/10-glossary.md#g-xslt) in `scripts/vendor/nlm-style/` |
| Writes | `14_pmc_style/pmc_style.json`, `pmc_style_report.html` |
| Read next by | `status`, `preview`, `overview` |

Runs PMC's official downloadable Style Checker (version 5.49, XSLT 1.0) locally with lxml, with the article parsed against its DTD because several PMC tests use `id()`. The rules are the same as the web checker at pmc.ncbi.nlm.nih.gov/tools/stylechecker for the same version, with no upload. Exit 1 on any PMC `<error>` that is not in `ACCEPTED_ERRORS`; warnings are listed. **`ACCEPTED_ERRORS` is currently empty**, because the ISSN now comes from `config.json`.

**Rules and details** (kept from the project's earlier README):

PMC's official Style Checker (XSLT from pmc.ncbi.nlm.nih.gov/pub/stylechecker-info, vendored by `setup.py` into `scripts/vendor/nlm-style/`) run locally: exits 1 on any PMC **error**, lists warnings; `14_pmc_style/pmc_style.json` + `pmc_style_report.html`. Same rules as the web Style Checker, no upload needed. Errors PMC reports that we accept on purpose are listed in `ACCEPTED_ERRORS` at the top of `scripts/pmc_style.py` (currently empty: the ISSN comes from `scripts/config.json`): listed as "accepted", they do not fail the check. Does not stop the pipeline (like `fidelity`)

**[Full reference of this stage →](docs/stages/14-pmc_style.md)**

</details>

<details>
<summary><b>15 · package</b> — PMC delivery zip <i>(code only · deliverable)</i></summary>

|  |  |
|----|----|
| Script | `scripts/package.py <paper_id>` |
| Reads | the final XML, `01_sources/files/`, `data/input/<id>.pdf`, `config.json` `package.figure_format` |
| Writes | `15_package/` (`<id>.xml`, `<id>.pdf`, figures, `manifest.json`, `checksums.sha256`) and `data/output/<id>/<id>.zip` |
| Read next by | `status` (which stamps its verdict into the manifest and zip); PMC delivery |

**Rules and details** (kept from the project's earlier README):

PMC delivery folder `15_package/`: XML with flat graphic names, the PDF, figures converted to PMC formats, PNG by default or LZW TIFF via `config.json` → `package.figure_format` (PDF → PNG via pdftoppm at PMC's best resolution: 1200 dpi line art when the PDF has no embedded raster, else 900 dpi combination, long edge capped at 16000 px; SVG → PNG via CairoSVG (rsvg-convert fallback) at 1200/900 dpi; `\includesvg` is read as an SVG graphic; EPS → PNG via Ghostscript at 1200/900 dpi, transparent PNG → flattened on white; all RGB, lossless, other rasters kept), `manifest.json`, `checksums.sha256`, and `<id>.zip`. Then re-reads the package (`verify()`): every checksum, no extra or missing file, every `xlink:href` a flat PMC-format file in the package, built from the current XML, zip = folder; exits 1 and lists `problems` in the manifest otherwise. Runs before `status`, which stamps its verdict into the manifest and zip

**[Full reference of this stage →](docs/stages/15-package.md)**

</details>

<details>
<summary><b>16 · status</b> — the verdict <i>(code only)</i></summary>

|  |  |
|----|----|
| Script | `scripts/status.py <paper_id> [--stopped STAGE]` |
| Reads | validation, fidelity, PMC style, the package manifest, every call log (`00_api_call_logs`), `source_check.json`, the ledger |
| Writes | `16_status/status.json`; stamps the status into the manifest and zip |
| Read next by | you; `preview`, `overview`, `run_history` |

`decide()` returns ACCEPTED only when every gate in [Verdicts](docs/03-core-concepts.md#c-verdict) holds; otherwise it lists every failing reason. It also fills the `warnings` list: a missing license for an arXiv paper, and the placeholder pub-date for a local paper (the same text `sources` printed). The key is written only when the list is not empty, warnings never change the verdict, and `status` prints each one as `WARNING: <text>` after the verdict line and its `- reason` lines. Model calls are judged one chain per `call_id`, never collapsed by item name. A failed call counts as resolved only when its content was provably produced later (for formulas: MathML from the current TeX by a deterministic engine, or a later successful call; for other steps: the same request later succeeded). Those calls are listed in `resolved_calls`. An unresolved failed call becomes a reason. For a step that asks a call several times the reason reads `model call exhausted 4 of 4 attempts: references refs_01`. A/B `latex_digest` items (`paper`, `digest_*`) use `ask()` up to 4 attempts, so a failed A/B call uses that same exhausted wording (2106 `digest_05`: rejected attempt 1, accepted attempt 2). Fix rounds use `max_attempts=1`, so a failed fix-round call reads `model call rejected on its only attempt (latex_digest fix rounds use one attempt; A/B paper and digest_* calls use up to 4; in the call logs: N latex_digest call(s), R rejected, F fix round(s)): <item>`, with the counts taken from that step's call logs. (Until 1 Dec 2026 both read “model call exhausted 1 attempts”, which hid how many calls the stage had really made.) `pipeline.py` calls `status.py --stopped <stage>` when a run stops early. Exit 0 = ACCEPTED, 1 = QUARANTINED.

**Rules and details** (kept from the project's earlier README):

final verdict, `16_status/status.json`: **ACCEPTED** only if all hold: the final `<id>.xml` exists; schema valid; fidelity ran checks and all passed (a check that could not run, e.g. printed numbers without the PDF, fails); PMC checker ran with 0 errors outside `ACCEPTED_ERRORS`; validation, fidelity and PMC results carry the SHA-256 of the current XML; the package verifies with no problems; every model call (one chain per call, by `call_id`) succeeded, or its content is provably produced later (formulas: MathML from the current TeX by a deterministic engine, or by a later successful call; other steps: the same request later succeeded) and listed in `resolved_calls`; the pipeline did not stop. Otherwise **QUARANTINED** with every reason listed. A failed call reads `model call exhausted U of A attempts: <item>`. A failed `latex_digest` A/B call (`paper`, `digest_*`, up to 4 attempts) uses that same exhausted wording. A failed fix-round call (`max_attempts` 1) reads `model call rejected on its only attempt (latex_digest fix rounds use one attempt; A/B paper and digest_* calls use up to 4; in the call logs: N latex_digest call(s), R rejected, F fix round(s)): <item>`. If a stage stops the run, status is written as QUARANTINED ("pipeline stopped at …") An unreadable `call.json` and a `pdf_heading_recall` "not compared" are QUARANTINED reasons; a `status.py` crash makes the pipeline write QUARANTINED ("status.py did not decide"); `status` is null in `run_history` unless this run wrote `status.json`.

**[Full reference of this stage →](docs/stages/16-status.md)**

</details>

<details>
<summary><b>17 · cost</b> — price every call <i>(code only)</i></summary>

|  |  |
|----|----|
| Script | `scripts/cost.py <paper_id>` or `scripts/cost.py --all` |
| Reads | `00_api_call_logs/*/call.json`, `cost_ledger.jsonl`, `scripts/prices.json` |
| Writes | `17_cost/cost_report.html`; appends missing correction lines to the ledger and run histories |

Prices each call by its timestamp: uncached input × input rate + cached input × cached rate + (output + thinking) × output rate. Rejected attempts are paid too and are shown. The console line shows the cost of the surviving call logs next to the cumulative ledger total (it names interrupted calls, estimated at their projection, when there are any). It prints no cap: there is none.

**[Full reference of this stage →](docs/stages/17-cost.md)**

</details>

<details>
<summary><b>18 · preview</b> — JATS beside the PDF <i>(code only · deliverable)</i></summary>

|  |  |
|----|----|
| Script | `scripts/preview.py <paper_id> [--no-pdf] [--pdf] [--index-only]` |
| Reads | the final XML, the reports of `fidelity`, `validate` and `pmc_style`, `walk_report.json` and `links.json` (for the review overlays), `references.json` (the citation style), `01_sources/main_flat.tex` (packages, image sizes), the figure images of `01_sources`, the arXiv PDF (`data/input/<paper_id>.pdf`) |
| Writes | `18_preview/index.html` + `assets/` (including `pdf-text.js` and `search-core.js`), `article.pdf`, `for_pandoc.xml`, `for_pandoc.meta.json`, `pdf_packages.json`, and `pandoc_pdf_error.txt` when pandoc reports an error; also rebuilds `data/19_overview/index.html`. The folder `18_preview/` is deleted and rebuilt on every run. |

Our own renderer (`src/jats_html.py`) draws the article from the XML, with formulas from our MathML typeset by vendored MathJax 3. The arXiv PDF is drawn by vendored pdf.js on the right. After the keywords comes a **Funding** block, drawn from the `<funding-group>` of the XML: one line per `<award-group>` (funder, award ids, principal recipient) followed by the funding statement, so the grant numbers can be checked on screen. Every element the tool writes has a handler (for example `<article-version>` prints a “Version (preprint): preprint” line in the front, and `<isbn>` inside a reference prints the number only, because the text around it already says “ISBN”); an element with no handler would show red in the review overlay, and a test checks that the sample papers have none. The top bar shows the fidelity, schema, PMC and cost badges and the find bar. “Review” overlays mark what needs a human look. The two panes are not synchronised. Everything works from `file://` with no network.

**Find bar.** The box `#q` in the top bar searches the article and the text of the arXiv PDF together. A search starts at 3 letters or digits; below that the counter reads “min 3”. Matching ignores case, accents and punctuation, and a hit must start at the beginning of a word. Formulas are not searched. The counter shows `i / n` (its tooltip gives the split, for example “30 in article · 31 in PDF”), and the label beside it says where the current hit is (“Article · Abstract”, “PDF · p3”). The hits are ordered as the article in document order first, then the PDF by page and position. Enter or ▼ goes to the next hit, Shift+Enter or ▲ to the previous one, wrapping around at the ends; Esc clears the search and leaves the cursor in the box. Every hit in the article is highlighted and the current one stands out; in the PDF the hits on the current page are boxed and the current one is scrolled into view. A link such as `18_preview/index.html#q=term&hit=N` opens the page with the search already run and hit N selected. The page does not take over Ctrl+F or ⌘+F: the browser’s own find keeps working.

**Rules and details** (kept from the project's earlier README):

our JATS rendered by `scripts/src/jats_html.py` (MathML via MathJax 3) beside the arXiv PDF (pdf.js 6.5.438 ESM, checksum-pinned; `isEvalSupported: false` and `enableScripting: false` remain set), with search over the article and the PDF text and review overlays: `18_preview/index.html`; also builds pandoc's re-typeset PDF `18_preview/article.pdf` by default (a failure only warns; `preview.py --no-pdf` skips it) It keeps `title-group/fn-group`, `kwd-group/title` and `related-article`, never invents sub-figure labels, and drops `javascript:` links.

**[Full reference of this stage →](docs/stages/18-preview.md)**

</details>

<details>
<summary><b>19 · overview</b> — all papers on one page <i>(code only)</i></summary>

**Rules and details** (kept from the project's earlier README):

`data/19_overview/index.html`, the one overview page: one row per paper (paper name opens its preview; status, schema, PMC, fidelity, MathML, figures, DOIs, cost, preview time, links to XML/reports/zip). Also `python3 -B scripts/overview.py`; preview.py rebuilds it too

**[Full reference of this stage →](docs/stages/19-overview.md)**

</details>

**Stage `doi` removed (14 Dec 2026).** There is no Crossref lookup any more: a reference carries a DOI only when the paper's own source prints it (a `doi` field in the `.bib`, a DOI or doi.org URL in a `\bibitem` / `.bbl`), and the article's published DOI comes from arXiv's metadata (`01_sources/arxiv_meta.json`); those still become `<pub-id pub-id-type="doi">` / links as before. The `crossref` block of `config.json` and the `--require-journal` / `--no-require-journal` flags are gone. The later folders moved up by one (`08_normalize` … `19_preview` became `07_normalize` … `18_preview`, `data/20_overview` became `data/19_overview`). An existing output folder is renamed on first use (`src/common.py` `LEGACY_DIRS`). An old `07_doi/` (or `05b_doi/`) folder in an existing output is **not** deleted (it is your data): nothing reads it any more. See [the removed stage](docs/stages/doi.md).

The final XML is indented for reading wherever whitespace does not matter
(element-only content); paragraphs and other mixed content are left on one line,
because a newline there would add a visible space. MathML stays one line per formula.

Section numbers: `structure` keeps the number the PDF prints (`printed_label`,
checked against the PDF) verbatim in JATS (`label`), with only a trailing full
stop removed (`§ 1.` → `§ 1`).

## Model conversations

The model is [Gemini](docs/10-glossary.md#g-gemini) (`gemini-3.8-flash` by default) through the `google-genai` SDK; no other provider is wired in. There are **12 narrow model steps**, each with its own prompt in `prompts/<stage>/*.md` (joined in name order, `core.md` first; every call log keeps the exact prompt files it used, `python3 -B scripts/src/prompting.py` lists them) and its own checks:

| model step | what it decides | stage |
|---|---|---|
| `latex_digest` | reads the whole paper: macro table, heading commands, theorems, environments | stage 03 |
| `facts` | the role of every command and environment name the paper calls | 03a |
| `counters` | how every counter and conditional prints | 03c |
| `style` | citation style, `\autoref` words, printed names and keywords | 03d |
| `structure` | heading roles, levels, printed labels | 04 |
| `front` | title, authors, affiliations, abstract, keywords | 05 |
| `references` | bibliography entries cut into `<mixed-citation>` fields | 06 |
| `formulas` | rewrite a formula only for the converter (fallback) | 08 |
| `body_raw` | what a raw LaTeX fragment becomes in JATS | 09 |
| `links` | ambiguous hand-typed references and figure numbers | 10 |
| `validate_fix` | fix JATS markup that fails the schema | 12 |
| `heading_pages` | PDF pages as images: are the headings all found | 13 |

Prompt files (`prompts/`): body_raw, formulas, front, heading_pages, latex_digest, links, macros, references, structure, validate_fix. Some folders are shared by a step and its fix rounds; `macros` is the folder of an earlier step kept for old call logs.

```mermaid
flowchart TB
  a1["1 payload + prompt<br/>sha256 of the payload"] --> a2["2 replay cache<br/>same step, prompt and payload"]
  a2 --> a3["3 kill switch<br/>LATEX_JATS_NO_MODEL"]
  a3 --> a4["4 priced?<br/>model + date in prices.json"]
  a4 --> a5["5 ledger: start<br/>before anything is sent"]
  a5 --> a6["6 Gemini<br/>JSON schema, thinking level"]
  a6 --> a7["7 parse<br/>pydantic model_validate_json"]
  a7 --> a8["8 check<br/>the step's own rules"]
  a8 --> a9["9 log + ledger: done<br/>00_api_call_logs, usd"]
  a9 --> a10["10 return reply<br/>to the stage"]
```

**Figure 10.** `ask()` step by step (`src/llm.py`). The kill switch and the unpriced-model check are made *before* anything is sent (there is no spending cap); the ledger `start` line is written before the request and the `done` line after it.

1.  **Prompt.** `src/prompting.py` joins every `.md` file of `prompts/<step>/` in file-name order (`core.md` first by convention; later parts are named `10_*.md`, `20_*.md`…). Today every step has exactly one file, `core.md`.
2.  **Replay.** `replay()` reuses an earlier accepted reply with the same step, prompt text and payload hash when today's check still passes it. The console says "`reused the accepted reply of an identical earlier request (step, $0)`".
3.  **Kill switch.** `model_blocked_reason()`: with `LATEX_JATS_NO_MODEL=1`, `ModelBlocked` is raised and the stage exits 3.
4.  **Priced?** `ledger.project_call_usd()` looks up the rate for the model and today’s date; a model or date that `prices.json` does not price raises `llm.BudgetStop` (printed `UNPRICED MODEL`, exit 3). Nothing else is checked: there is no spending cap. The same step writes the ledger `start` line.
5.  **Request.** Contents are `[prompt, payload]`, plus a feedback part on a retry. There is no system instruction. Config: `response_mime_type="application/json"`, `response_schema` = the step's pydantic class, `thinking_level` from `config.json` (or `--thinking-level`), `max_output_tokens` = the call’s ceiling (thinking allowance of the level plus room for the answer, at most 65,536), automatic function calling disabled. `generate()` runs under a shared limiter (15 calls in flight per process; halved on HTTP 429 and recovered after successes) with jittered backoff (`rate_limit_retries` 6, base 2 s, max 60 s).
6.  **Parse and check.** `schema.model_validate_json()`, then the stage's `check()`. A transport, parse or rule failure all count as problems.
7.  **Accept or retry.** No problems: accepted. Problems: the next attempt carries `cumulative_feedback()`, the problems of this attempt plus every earlier one, once each. Problems that start with `advice:` are raised once; if the model keeps its answer after seeing them, it is accepted. After 2 rejections (`escalate_after_rejections`) thinking rises to `high`. A reply cut at `MAX_TOKENS` lowers thinking instead. Transport errors back off 2<sup>n</sup> s without feedback.
8.  **Record.** Every attempt gets its call-log folder and a ledger `done` line with its usage and dollars. When `LATEX_JATS_RUN_ID` is set, it also gets a spend-report line.

Rejections, feedback loops, a real call log shown in full, behaviour without the model and the complete prompt of every step: [Model conversations](docs/05-model-conversations.md).

## CLI reference

**usage**

```
pipeline.py [-h] [--tar TAR] [--from STAGE] [--to STAGE] [--only STAGE [STAGE ...]] [--skip STAGE [STAGE ...]]
            [--update] [--no-model] [--model MODEL] [--thinking-level {minimal,low,medium,high}]
            [--max-usd MAX_USD] [--unsure-pages-only] [--list] [--dry-run] [paper_id]
```

| Flag | Meaning |
|----|----|
| `paper_id` | arXiv id with version, or any name with `--tar`. Required except with `--list`. |
| `--tar TAR` | local source archive, passed to `sources` (copied to `data/input/<id>.tar.gz`) |
| `--from STAGE` / `--to STAGE` | run a contiguous range (inclusive). Typical: `--from body` to resume after a fix. |
| `--only STAGE …` | run exactly these stages, in pipeline order (overrides `--from`/`--to`) |
| `--skip STAGE …` | leave these out |
| `--update` | forwarded to stages that accept it (latex_digest, facts, counters, style, structure, front, references, body, links): ask the model again even when output exists. Pays again, and first moves those stages' old call logs to `00_api_call_logs_archive/<UTC time>_<stage>/` (never deleted; no reader counts or replays them). `formulas`, `validate` and `fidelity` ignore it. |
| `--no-model` | sets `LATEX_JATS_NO_MODEL=1` for every child, and forwards `--no-model` to the stages that have the flag: facts, counters, style, formulas, body, links, validate and fidelity (`latex_digest`, `structure`, `front` and `references` have none: they stop on the kill switch unless a stored answer replays) |
| `--model MODEL` | forwarded to every model stage (overrides `config.json` `model`) |
| `--thinking-level L` | forwarded to every model stage (overrides `thinking.per_call`) |
| `--max-usd X` | accepted and **ignored**: the tool has no spending cap (removed 20 Dec 2026). It prints one note (`--max-usd is ignored: the tool has no spending cap`) so that old command lines still run. The value must still be a finite number ≥ 0. |
| `--unsure-pages-only` | forwarded to `fidelity`: send only the PDF pages code is unsure about to the `pdf_heading_recall` model step (default: every page). `pipeline.py --update` does not re-ask `fidelity`. |
| `--list` | print the 19 stages and the four sub-steps `facts`, `drawings`, `counters` and `style` (23 lines, in pipeline order), marking those that use the model, and their scripts |
| `--dry-run` | print each stage's command line without running anything (no SOURCE_ERROR guard, no log clearing) |

Behaviour worth knowing: before a run that is not `--no-model`, a paper whose current source failed the source check is refused (exit 4) unless the run includes `inventory`. `front` and `references` run in parallel. A non-zero exit stops the run except from `fidelity`, `pmc_style`, `package` and `status`; a stop calls `status.py --stopped <stage>`. Every run, stopped or killed, ends with one line in `run_history.jsonl`.

**pipeline.py --list, then --dry-run (1409.0473v7 --no-model)** — `console capture, 22 Dec 2026, code of the current branch (the folder of the tool is shortened away; python3 stands for the interpreter’s full path)`

```
sources            scripts/sources.py
inventory          scripts/inventory.py
latex_digest model  scripts/latex_digest.py
facts       model  scripts/digest_facts.py
drawings           scripts/digest_drawings.py
counters    model  scripts/digest_counters.py
style       model  scripts/digest_style.py
structure   model  scripts/structure.py
front       model  scripts/front.py
references  model  scripts/references.py
normalize          scripts/normalize.py
formulas    model  scripts/formulas.py
body        model  scripts/body.py
links       model  scripts/links.py
assemble           scripts/assemble.py
validate    model  scripts/validate.py
fidelity    model  scripts/fidelity.py
pmc_style          scripts/pmc_style.py
package            scripts/package.py
status             scripts/status.py
cost               scripts/cost.py
preview            scripts/preview.py
overview           scripts/overview.py

=== sources ===
python3 -B scripts/sources.py 1409.0473v7

=== inventory ===
python3 -B scripts/inventory.py 1409.0473v7

=== latex_digest ===
python3 -B scripts/latex_digest.py 1409.0473v7

=== facts ===
python3 -B scripts/digest_facts.py 1409.0473v7 --no-model

=== drawings ===
python3 -B scripts/digest_drawings.py 1409.0473v7

=== counters ===
python3 -B scripts/digest_counters.py 1409.0473v7 --no-model

=== style ===
python3 -B scripts/digest_style.py 1409.0473v7 --no-model

=== structure ===
python3 -B scripts/structure.py 1409.0473v7

=== front ===
python3 -B scripts/front.py 1409.0473v7

=== references ===
python3 -B scripts/references.py 1409.0473v7

=== normalize ===
python3 -B scripts/normalize.py 1409.0473v7

=== formulas ===
python3 -B scripts/formulas.py 1409.0473v7 --no-model

=== body ===
python3 -B scripts/body.py 1409.0473v7 --no-model

=== links ===
python3 -B scripts/links.py 1409.0473v7 --no-model

=== assemble ===
python3 -B scripts/assemble.py 1409.0473v7

=== validate ===
python3 -B scripts/validate.py 1409.0473v7 --no-model

=== fidelity ===
python3 -B scripts/fidelity.py 1409.0473v7 --no-model

=== pmc_style ===
python3 -B scripts/pmc_style.py 1409.0473v7

=== package ===
python3 -B scripts/package.py 1409.0473v7

=== status ===
python3 -B scripts/status.py 1409.0473v7

=== cost ===
python3 -B scripts/cost.py 1409.0473v7

=== preview ===
python3 -B scripts/preview.py 1409.0473v7

=== overview ===
python3 -B scripts/overview.py 1409.0473v7

DONE in 0s
```

### Environment variables

| Variable | Effect |
|----|----|
| `GOOGLE_API_KEY` / `GEMINI_API_KEY` | the API key (environment only) |
| `LATEX_JATS_NO_MODEL=1` | kill switch: every model call raises `MODEL BLOCKED` before anything is sent (`pipeline.py --no-model` sets it for every stage) |
| `LATEX_JATS_RUN_ID` | names a run ([run id](docs/10-glossary.md#g-runid)): turns on the spend report, `data/spend/<run id>/spend_report.jsonl`. It limits nothing |
| `LATEX_JATS_SPEND_DIR` | where the spend report goes (default `data/spend/<run id>/`) |
| `LATEX_JATS_PAID_REASON` | reason written to spend-report lines: `fix-14d-regate` (default) or `changed-payload-no-replay` |
| `LATEX_JATS_MAX_USD_PER_PAPER`, `LATEX_JATS_MAX_USD_PER_PAPER_RUN`, `LATEX_JATS_MAX_USD_RUN` | ignored. They were the per-paper, per-paper-per-run and per-run spending caps, removed on 20 Dec 2026; nothing reads them any more |
| `LATEX_JATS_APPROVE_PAID_REGATE=1` | ignored. It was the second key of the body_raw paid lock; the lock is now open by default (`body_raw_regate_paid: true`), so the variable does nothing |
| `LATEX_JATS_MAX_ATTEMPTS=n` | fewer attempts per call (1–4); `1` = exactly one paid call, no retry |
| `LATEX_JATS_OUTPUT` / `LATEX_JATS_INPUT` | other output / input roots (scratch copies, tests) |
| `LATEX_JATS_OVERVIEW` | other overview folder (tests) |
| `LATEX_JATS_SIM_OUT` | where `scripts/sim_build.py` writes the simulation papers (default `/tmp/latex-jats-sim`) |
| `LATEX_JATS_DOCKER` | path to the `docker` binary that runs untrusted TeX (drawings, the preview PDF); default the first `docker` on `PATH` |
| `LATEX_JATS_DOCKER_TESTS=1` | test switch: the proofs that compile a fixture in the TeX Docker image (see [opt-in test groups](docs/07-testing.md#t-optin)) |
| `LATEX_JATS_MUTATION_SOURCE` | score another output tree in the [mutation test](docs/10-glossary.md#g-mutation) |
| `LATEX_JATS_MUTATIONS_FULL=1` | test switch: the [mutation test](docs/10-glossary.md#g-mutation) runs the full matrix (every paper, kind and seed; about 65 minutes with 35 papers), the release gate; without it a quick mode runs (one seed, a covering subset of the papers; about 4 minutes) |
| `LATEX_JATS_PDF_TESTS=1` | test switch: the tests that build `article.pdf` with pandoc and LuaLaTeX in Docker ([opt-in test groups](docs/07-testing.md#t-optin)) |
| `LATEX_JATS_FIND_TESTS=1` | test switch: the Chrome checks of the preview find bar (`test_preview_find_bar.py`) |
| `LATEX_JATS_CHK11_CORPUS=<folder>` | test switch: CHK-11 over a folder of earlier outputs (`test_chk11_corpus.py`) |
| `LATEX_JATS_CHROME`, `LATEX_JATS_FIND_WORK` | test only (find bar): path to the Chrome binary (default `/Applications/Google Chrome.app` on macOS), and a work folder for its profile (default a temporary folder outside the tool) |
| `LATEX_JATS_PIPELINE_RUN` | internal: `pipeline.py` sets it to the start time of the run, so every stage process of one run prints a `facts:` disagreement line once (`src/facts.py` `log_once`). Do not set it by hand |
| `LATEX_JATS_SIDECAR` | internal: `preview.py` sets it inside the Docker run of pandoc (the path of `for_pandoc.meta.json` in the container). Do not set it by hand |
| `PANDOC` | path to a specific pandoc binary |

The command line of every stage script is in the [CLI reference](docs/06-cli-reference.md#cli-stages).

## Testing

Full suite (run from `scripts/`; the log also goes to `pytest_full.log`):

```bash
cd scripts && python3 -B -m pytest tests -q -p no:cacheprovider 2>&1 | tee pytest_full.log
```

Full suite with the four opt-in groups on (no skips; Docker must be running; the CHK-11 corpus is any folder of earlier outputs, here the checkout's own `data/output`):

```bash
cd scripts && LATEX_JATS_PDF_TESTS=1 LATEX_JATS_FIND_TESTS=1 LATEX_JATS_DOCKER_TESTS=1 LATEX_JATS_CHK11_CORPUS=$PWD/../data/output python3 -B -m pytest tests -q -p no:cacheprovider 2>&1 | tee pytest_full.log
```

Latest full result (29 Dec 2026, the 35 papers of `data/output` present, opt-in groups off): `2813 passed, 41 skipped, 77 subtests passed in 419.42s` (0 failed; the 41 skips are the opt-in groups: 22 Docker, 14 PDF, 4 find bar, 1 CHK-11 corpus). `pytest --collect-only` collects 2,854 tests in 209 test files. Earlier results, kept as history: 24 Dec 2026 `2739 passed, 40 skipped`; 10 Dec 2026 `1607 passed, 19 skipped`; 1 Dec 2026 `1196 passed, 17 skipped, 43 subtests passed in 413.79s`; 23 Nov 2026 (no skips, six papers) `1016 passed, 114 subtests passed in 476.37s`, with the mutation harness at 306 of 306 (20 kinds).

One file, e.g. while working on one stage:

```bash
cd scripts && python3 -B -m pytest tests/test_xml_pretty.py -q -p no:cacheprovider
```

What it covers: every stage's rules on small LaTeX/JATS samples (macros, structure, front, references,
formulas, body walker, links, assemble, validate, fidelity and the integrity checks CHK-00..15, PMC
package, cost ledger, preview), XML pretty-printing, and the release mutation harness
(`tests/test_mutations.py`): it mutates the final XML of every paper present in `data/output`
(final `<id>.xml` + PDF in `data/input`; found automatically) — inserted/duplicated/swapped text, moved
footnotes, altered numbers, swapped authors/references, ... — and requires a fidelity check to fail on each one (a mutation of the harness's own oracle does not count). Current: 61 mutation kinds (20 run with 3 seeds, 41 with 2, per paper; the three `style_words` kinds apply only to a paper that has a `style.json`, which all 35 stored papers have, and print `SKIP` on one that has none), every applicable case caught; the harness prints the per-kind counts at each run.
A paper that already fails a check (QUARANTINED) still takes part: its own base failures are subtracted.

**Mutation test run modes (since 22 Dec 2026).** The full matrix (every paper x every kind x every seed: 4,081 applicable cases with the 35 papers of `data/output`) takes about 67 minutes (27 Dec 2026), so the default is a **quick mode** of about 4 minutes: every mutation kind on ONE seed (`QUICK_SEED = 0`) and on a covering subset of the papers (the best real arXiv paper first, then the papers that add the most kinds not yet covered: on 27 Dec 2026 1406.2661v1, `_alg`, `_simgraph`, `_simnum` and 2610.35187v1; 254 cases, all 61 kinds caught). The subset is chosen at run time from what each mutation finds to change, and every kind that applies anywhere in the full matrix keeps at least one case (a kind that only applies on another seed or paper is topped up with its first applicable case; `QuickPlanTest` asserts this on the real data), so a kind is never dropped silently. The report header names the mode and the papers. **The full matrix is the release gate**: run it with `LATEX_JATS_MUTATIONS_FULL=1` before a release and after a change to `fidelity.py` or `integrity.py`:

```bash
cd scripts && LATEX_JATS_MUTATIONS_FULL=1 python3 -B -m pytest tests/test_mutations.py -q -p no:cacheprovider
```

Full matrix of 27 Dec 2026 (35 papers): 13 other tests passed, 60 of 61 kinds 100%, and one apparent miss (`environment-printed word removed` on `_envs`: the mutation removed a word the XML holds twice because an excused duplicate repeats it, which is not a loss); the mutation was corrected (it now skips a word the XML holds more often than the source) and the kind still applies to two cases, both caught. The full matrix was run again after the fix: 14 tests passed, 4,081 cases, all 61 kinds 100% (67 minutes). With the quick default the whole suite takes about 7.5 minutes.
No model call, no network, no cost. Nothing outside the project is read (except the CHK-11 corpus folder when that variable is set), and nothing is written to `data/`:
tests work in temporary folders (the mutation harness copies the papers into one and removes it at the end).

Four groups of tests are opt-in and show as skipped unless their variable is set: `LATEX_JATS_DOCKER_TESTS=1` (TeX compiled in the Docker image: class_maketitle, continued_panels, table_panels incl. the preview-PDF panel tables, drawings_nested, page_layout, appendix_floats, drawing_lean, drawing_tolerance, drawing_wrappers, local_drawing_rows, tex_docker), `LATEX_JATS_PDF_TESTS=1` (pandoc/LuaLaTeX `--pdf` and stage-18 PDF tests), `LATEX_JATS_FIND_TESTS=1` (Chrome find-bar tests), `LATEX_JATS_CHK11_CORPUS=<dir of outputs>` (CHK-11 over a folder of old outputs). A clean run is `0 failed`. Named skips (printed at the end via `-rsfE`) are allowed when an optional tool or a paper is missing from this checkout, for example `pdftotext not installed`, `pandoc not installed`, `no pdflatex`, `Style Checker not vendored; run scripts/setup.py`, or `nips14submit_e.sty not in the 1406 output`. `MISS <mutation> <paper> s<seed>: ...` means that mutation was not caught. `SKIP <mutation>: no applicable cases` means the mutation could not be applied to the papers present.

Optional: `pymupdf` (PDF outline comparison in `src/pdf_outline.py`, informational). Not required by `setup.py --check`.

Scratch copies should set both `LATEX_JATS_OUTPUT` and `LATEX_JATS_OVERVIEW`. `run_history.jsonl` follows `LATEX_JATS_OUTPUT`; a remaining leak is `data/19_overview` when `LATEX_JATS_OVERVIEW` is unset.

### Simulation papers

Real arXiv papers do not contain every construct the pipeline must handle. A **simulation paper** is an existing archive with one probe injected, compiled to its own PDF in the Docker TeX image, and stored like any input: `data/input/<id>_<tag>.tar.gz` plus `<id>_<tag>.pdf`. The paid pipeline runs on it like on a real paper, so its `data/output/<id>_<tag>/` folder shows what the model decided and what code checked. `scripts/sim_build.py` builds them: each variant is a function that edits the source text of the base paper (an `adversarial.tex` of 1406.2661v1 or the `draft.tex` of 2610.35187v1), adds extra files when needed, writes a header comment into the main file naming the variant and its purpose, and tars the archive. The script has no `argparse`: `-h`, `--help`, no name or an unknown name prints the usage and the list of variants (exit 0 for a help flag, 2 otherwise).

    LATEX_JATS_SIM_OUT=/tmp/latex-jats-sim python3 -I scripts/sim_build.py 1406.2661v1_simnum --compile
    # writes $LATEX_JATS_SIM_OUT/1406.2661v1_simnum.tar.gz and .pdf; copy both to data/input/

`LATEX_JATS_SIM_OUT` defaults to `/tmp/latex-jats-sim`. `--compile` runs three `pdflatex` passes (and `bibtex` when the archive has a `.bib`) in the container of the pipeline’s own TeX image (`tex_docker.ensure_image()`, `latex-jats-tex:<hash of the Dockerfile>`; built if missing) with `--network none`; without it only the archive is written. The header comment that `sim_build.py` writes into every main file names the build date of the script (2026-12-14) and the review that asked for the probes. The variant name is the full key of the `VARIANTS` table.

| Variant (base paper) | What is injected | What it proves |
|----|----|----|
| `1406.2661v1_simnum` | subcaption panels with `labelformat=simple` and an uncaptioned first panel, `\renewcommand{\thefigure}{\thesection.\arabic{figure}}`, `\theequation` = `S\arabic{equation}`, a heading wrapper `\topicx[3]` whose third argument is a label, script marks (`${}^{13}$C`, `$^{12}$`, `H$_2$O`) in text, an appendix whose figures restart as A.1 | the `counters` rows, region-aware float plans, panel letters, script marks, appendix numbers |
| `1406.2661v1_simfacts` | cite and front commands the static lists do not know, a local `simfront.sty`, a `\newif\ifsimlong` set false, environment kinds, printed words | the `facts` roles and the conditional row |
| `1406.2661v1_simcites` | cite commands outside `CITE_COMMANDS`: `\citetalias`, `\citepalias` | the `citation` role, keys kept, alias text |
| `1406.2661v1_simfront` | front commands outside `FRONT_COMMANDS`: `\corrauthor`, `\runningtitle`, `\fundingnote` printed after the title; a second style file `simfront2.sty` | the `front` roles |
| `1406.2661v1_simbook` | a report-class document: chapters, figures, tables, equations and theorems numbered per chapter, an appendix chapter | chapter resets, class-knowledge rows, title-note marks of a class with a title page |
| `1406.2661v1_simauth` | `\citeauthor*` in numeric mode | the R15 excuse |
| `1406.2661v1_simgraph` | a custom graphics command `\myfig`, a `proofsketch` environment and a `thanksblock` environment, each called once | the typeset source view (`words`, `words_extras`, `formulas`, `graphics`) and the roles `graphic`, `proof`, `back_block` |
| `1406.2661v1_simfloat` | a custom float type numbered within sections with a short caption, and hand-typed mentions of it | custom float plans (`float_counters.custom_float_plan`), the typed mentions of the float (`links.custom_mentions`) |
| `1406.2661v1_simcont` | `\ContinuedFloat`: a float that repeats the previous float’s number; panels (c), (d) continue the letters | continuation, the panel chain of `panel_markers`. The built archive is not stored in `data/input` of this checkout |
| `1406.2661v1_envs` | package environments and commands no real paper has: `IEEEproof`, `IEEEeqnarray`, `empheq`, `tasks`, `\hologo`, `\nomenclature`, `\listof{suppfigure}` with `\DeclareFloatingEnvironment{suppfigure}`, `\lstnewenvironment{python}`, an enumitem `\newlist`, a local funding environment, a bibliography wrapper | the environment roles (`math_display`, `proof`, `list`, `bibliography`, `generated_list`, `verbatim`, `fixed_text`, `back_block`) |
| `1406.2661v1_subfig` | simple-letter sub captions (`labelformat=simple`), an uncaptioned first panel, `\subcaption` inside minipages | subfloat counters and roles |
| `1406.2661v1_simmyfig` | a `myfig` environment and a `\figbox` macro (called twice) that open a `figure` | link numbering reads the typeset view; a float definition is not a float |
| `1406.2661v1_simsubtab` | sub-tables: a table with panels (a), (b), a `\ContinuedFloat` table with (c), (d), and a new table | table panels, one table number per group, panel letters in links |
| `1406.2661v1_simxparse` | `\NewDocumentEnvironment` with `O{h} m` (the caption in the end code), `\NewDocumentCommand` with `s m m m` called with and without `*`, `\newenvironment{argfig}[1][h]` | the typeset view of xparse commands and of environments with arguments |
| `1406.2661v1_simsubbox` | `\subcaptionbox` panels, minipage `\subcaption` panels, typed (a)/(b) minipages, a picture-only subtable | the table panel forms, the typed-marker float with one caption, an empty or picture-only panel |
| `1406.2661v1_simsubfl` | subfig `\subfloat` panels in a table, two with a caption and one without | the `\subfloat` table panel, and that the inventory does not count it as a sub-figure |
| `1406.2661v1_simappend` | `\begin{appendices}` with `S\arabic{figure}` and `\setcounter`, then `\end{appendices}`, then a body section with a figure (Figure 3, arabic) | the appendices environment: the end of the appendix, the plan of the body again, the XML order |
| `1406.2661v1_alg` | `\renewcommand` of `algorithmicrequire` to “Input:”, of `figurename` to “Fig.” and of `refname` to “Literature”, natbib with `numbers,sort&compress` | the `style` sub-step: printed words, citation style, the `style_words` check (its `style.json` is the result of a real paid call of 22 Dec 2026, \$0.0171, not a hand-written file) |
| `1406.2661v1_algstar` | the base paper’s algorithm written as a starred float, `\begin{algorithm*}[ht]`, with the renamed `algorithmicrequire` of `_alg` | `algorithm*` behaves as `algorithm` (`test_algorithm_star.py`); first paid run 27 Dec 2026, \$0.44, ACCEPTED |
| `1406.2661v1_alg2` | algorithm2e keywords: `\SetKwInOut{KwIn}{Given}`, `\SetKw{KwRet}{give back}`, `\KwData`, `\Return`, `\For` | the algorithm2e keyword rows of `printed_text` |
| `1406.2661v1_alg2p` | algpseudocode keywords with a German `\algorithmicrequire`, `\algorithmicend`, `\algorithmicreturn` (`zur\"uck`) and `\EndFor` | composed keywords (`end for` = end + for) and TeX accents in a definition |
| `1406.2661v1_lang` | `[ngerman]{babel}` and `[ngerman]{cleveref}`; Abbildung, Tabelle, Literatur, Zusammenfassung, Beweis; `\autoref`, `\cref` with several labels, `\Cref`, a proof | the language words, the `ref_names` rows, the proof name |
| `1406.2661v1_marks` | script marks `${}^{13}$C` and `CO$_2$` in the title; `$^{1,2}$`, `$^{12}$` and `$^1$` on authors and affiliations | script marks in the title and in affiliation markers |
| `1406.2661v1_lists` | `\tableofcontents`, `\listoffigures` and `\listoftables` that print (the nips `\addcontentsline` is restored) | generated lists as marker text; calibrates the `pdf_words` copy share (0.9 kept; `tests/test_sim_round3.py`) |
| `1406.2661v1_drawing` | a local package `myplot` whose environment wraps `tikz`, the paper’s own `plotbox` environment and `\dotpic` command around `tikz`, and a `quantikz` circuit (a package environment for the second pass) | the drawing wrappers of the first pass and the second drawings pass |
| `1406.2661v1_simtitle` | the title and the first authors written through the paper’s own macros: `\title{\papertitle}` (an emphasised word and two formulas) and `\author{\leadauthors, …}` with a `\thanks` inside the macro | the title and authors as the macros print them (`test_front_title_macro.py`) |
| `1406.2661v1_simdotless` | figure numbers printed without a dot or a section, `S1`, `S2`, … (`\renewcommand{\thefigure}{S\arabic{figure}}`), and tables `T1`, `T2`, … | typed numbers and links of dotless counters |
| `1406.2661v1_drawingpgf` | local wrappers of non-static pgf code: the environment `sketchbox` and the command `\sketchdot` wrap `pgfpicture` (no `tikzpicture` in their begin code), plus a text environment `callout` that must stay text | a verified model `drawing` row for a LOCAL name renders only when the compile and `drawing_witness` agree (`test_local_drawing_rows.py`); the callout stays text |
| `2610.35187v1_simrefs` | bibliography titles with `$\alpha$`, a Cyrillic title, ADS-bibcode keys (the `.bib` is edited too) | reference rules R1, R9, R11 |

The stored `1406.2661v1_authorheads` (headings written through author commands) is the older, hand-made variant of the first test paper and is not built by `sim_build.py`. Each sim also feeds the mutation harness: the kinds *environment-printed word removed* and *macro-only graphic removed* apply to the papers whose source defines the macro. `VARIANTS` holds 29 keys (28 of `1406.2661v1_<tag>` and `2610.35187v1_simrefs`). The archives and PDFs of every variant but `simcont` are in `data/input`: 28 simulation papers, which with the six arXiv papers and `1406.2661v1_authorheads` make the 35 archives of `data/input`. **All 28 stored sims have a paid run in `data/output`** (27 Dec 2026): all 28 are ACCEPTED (`_simnum` needed a rerun of `sources` after an arXiv timeout; see chapter 1). Each has a `style.json` and a `facts.json` made with the current prompts. The first paid runs of the later variants were made in scratch copies and found real defects, listed below; the outputs now stored are the repeated runs in `data/output` itself, and offline tests cover their constructs.

### What the first paid runs found

A sim earns its place when the first paid run on it finds something. Each row is one defect that a first paid run on a sim showed in December 2026, and the commit that fixed it (each commit carries its own tests). Nothing here was found by a real paper: the real ones have no such construct. The rows are the defects of the rounds up to 22 Dec 2026; the later rounds (up to 27 Dec) are in [the closing state in the appendix](docs/appendix-papers-and-runs.md#app-open-1222) and in `REVIEW_2026-12-14.md`.

| Sim | Defect found | Fix (commit) |
|----|----|----|
| `_simsubtab` | the splitter of long tables (`split_table_floats`) cut a table float of panels in two, so pandoc failed on the body | a float of panels is left whole (64761d5) |
| `_simsubtab` | a link to a panel printed the letter from the panel’s place in the group instead of the letter of its label (a `\ContinuedFloat` must go on with (c), (d)) | `links.panel_letter`; `xref_numbers` and the label excuse know the panel numbers (8a42d3e) |
| `_simxparse`, `_envs` | \(a\) an `other_definitions` entry with no name failed every fix round of `latex_digest`; (b) `front` and `integrity` reported the arguments of a generated list (`\listof{suppfigure}{List of …}`) as unused text | \(a\) `drop_answered_other` drops it; (b) `_generated_list_argument` excuses it (372fba5) |
| `_simappend`, `_simsubfl` | \(a\) `fidelity` read a closed `egin{appendices}` in source order while the XML holds it last; (b) the inventory counted the `\subfloat` and `\subcaptionbox` panels of a table as sub-figures | \(a\) `appendices_last`, `body_again_titles`; (b) `package_subfigures` (b0b7ec7) |
| `_simxparse` | a digest row with an `arg_spec` was turned into a command with no arguments, and its call printed nothing; a float-holding xparse command was not expanded for pandoc | `apply_digest_macros` skips such a row; `normalize.expand_xparse_float_macros` (ff66207) |
| `_simsubbox` | a table float of minipage tabulars with typed (a)/(b) markers and one caption became one table per tabular | merged to one table; the markers stay text before it (46a7226) |
| `_envs` | \(a\) a generated list’s arguments were counted as source words; (b) the set-up arguments of a verified display environment (`egin{IEEEeqnarray}{rCl}`, `egin{empheq}[box=box]{align}`) were counted as formula content; (c) `formulas.py` did not register the paper’s facts; (d) the `formula_mathml` token check read the same set-up arguments | (a, b) `strip_generated_list_args`, `_drop_display_env_args` (18d2d80); (c) `digest_forms.register_for_paper` in `formulas.py` (73fed68); (d) `integrity.tex_math_tokens` (cf08437) |
| `_simmyfig` | the definition of a float environment in the preamble was counted as a float by `fidelity` | `typeset` blanks float definitions (3bd3977) |

**Nothing is waiting for a paid run any more.** The first paid `latex_digest`, `facts`, `counters`, `style` and `structure` calls on the newest sims (`_drawing`, `_simxparse`, `_alg2`, `_alg2p`, `_lang`, `_marks`) were made between 22 and 25 Dec 2026, the paid `front --update` that activates an acknowledgement environment (`_simgraph`, `_envs`) and the real-model answer on the picture-only and empty panels of `_simsubbox` were made in the same rounds, and the three `style_words` mutations run on every paper (all 35 stored runs have a `style.json`).

The opt-in test groups, with every command, and how to read the results: [Testing](docs/07-testing.md).

## Developer guide

### Stages are processes

`pipeline.py` runs each stage as a separate `python3 -B scripts/<stage>.py <id>`. Stages share nothing in memory; they communicate only through JSON, TeX and XML files in numbered folders. Any stage can be rerun alone, inspected, or replaced.

### One door to the model

`src/llm.py` `ask()` is the only code that sends a request. The kill switch, the unpriced-model check, the ledger, retries, replay and logging are therefore guaranteed for every call, including the ones added tomorrow.

### pandoc parses, we write

pandoc is used as a LaTeX parser (JSON AST) and a MathML converter, never as a JATS writer. `src/jats_walk.py` writes every element, so the output is entirely under our control.

### Measure twice

`inventory` counts before conversion; `fidelity` counts after. They are independent of the stages in between, so a bug anywhere shows up as a failed count, not as silently wrong output.

| Layer | What lives there |
|----|----|
| Orchestration | `scripts/pipeline.py` (STAGES, STEPS, log clearing, SOURCE_ERROR guard, signals, run history) |
| Stages | 19 scripts in `scripts/`, one per stage (`sources` … `overview`), each with argparse and a `main() -> int`; the three model sub-steps of `latex_digest` and the no-model `drawings` pass have their own scripts, `digest_facts.py`, `digest_counters.py`, `digest_style.py` and `digest_drawings.py`, and `setup.py` and `sim_build.py` are tools (26 `scripts/*.py` files in all) |
| Shared library | `scripts/src/`: paths, config, model client, ledger, walker, checks, renderers |
| Knowledge | `prompts/<step>/*.md`, `scripts/config.json`, `scripts/prices.json` |
| External tools | pandoc (host copy as parser; a second copy, 3.12.1, in the TeX image), LaTeXML (optional, `latexmlmath`), Docker with TeX Live (`pdflatex`, `lualatex`, `xelatex`: all TeX runs there), poppler, Ghostscript, librsvg/cairo, lxml (DTD/XSD/XSLT), arXiv, Gemini |
| Vendored standards | `scripts/vendor/`: JATS 1.4 DTD + XSD, PMC Style Checker 5.49, MathJax 3.2.2, pdf.js 6.5.438 |

### Conventions (the rules of the code)

1.  **The model labels and decides; code writes the XML and checks every reply.** Never let a model reply become article text without a check that ties it to the source.
2.  **Text that leaves the pipeline is either source text or a recorded decision.**
3.  **Never edit generated output by hand as a fix.** Fix the stage or prompt, then rerun from that stage (`--from`).
4.  **\$0 replay first.** Every change is tried with `LATEX_JATS_NO_MODEL=1 … --no-model` before any paid run. A paid run must be deliberate (there is no spending cap to catch a mistake, so check `--estimate` and the kill switch first) and visible in the ledger.
5.  **Ledgers are append-only.** `cost_ledger.jsonl` and `run_history.jsonl` are never rewritten by code. Corrections are new lines.
6.  **Fail loud, never guess.** An unknown pandoc node, an `algorithm2e` form the converter does not read (the multi-word forms such as `\SetKwIF`, `procedure`/`function` environments, language options) or an unconvertible figure is reported, not skipped. A doubtful PDF reading never stops a good paper, and a confirmed mismatch always does.
7.  **Deterministic output.** `ordered_map` keeps thread results in input order; the same inputs and cached replies give a byte-identical XML.
8.  **Clean tool folder.** Always run with `python3 -B` and pytest with `-p no:cacheprovider`. Backups, scratch copies and experiments live in a separate folder outside the tool, never inside it.
9.  **Secrets stay in the environment.** No `.env` file. Logs record that a key exists, never its value.

- The model labels and decides; code writes the XML and checks every reply.
- Text that leaves the pipeline is either source text or a recorded decision.
- Never edit generated output by hand as a fix: fix the stage or prompt and
  rerun from that stage.

### How to add a stage, a model step, a test or a feature

1.  Create `scripts/<name>.py` with a module docstring (it becomes `-h`), argparse with `paper_id`, and `main() -> int` returning 0, 1 (issues), 3 (model blocked) or 4 (source error). Read inputs with `need()` / `read_json()`; write only into `stage_dir(pid, "<name>")` with `write_json()` / `write_text()`. Print one summary line starting with `OK:` or `FAILED:`.
2.  Add the folder to `STAGE_DIRS` in `src/common.py`, in pipeline order, and the stage to `STAGES` in `pipeline.py` with its model, `--update` and `--no-model` flags (plus `STEPS` if it calls the model).
3.  If it is a gate, make `status.py` `decide()` read its result, and stamp the result with the current XML's SHA-256 so a stale result cannot pass.
4.  If it changes content, make sure `inventory` and `fidelity` still balance. Content dropped on purpose must be recorded with a reason, so fidelity can excuse it.
5.  Add tests (below), update the README stage table and this manual.

**A sub-step instead of a stage.** A step that is another question about the same input as an existing stage, and writes one more file into that stage’s folder, is a **sub-step**: add it to `SUB_STAGES` in `pipeline.py` (`facts`, `drawings`, `counters` and `style` are the examples, under `latex_digest`; `drawings` has no model, so it needs no `--update` or `--no-model`) and to `STEPS`, give it no `STAGE_DIRS` entry, and `pipeline.py` then runs it right after its parent, lists it in `--list` and accepts it in `--only`, `--skip`, `--from` and `--to`. Its model call logs end in the step name (`_facts`, `_counters`, `_style`), which `clear_logs` uses to archive them with `--update`. The reading side of such a step lives in a registry module (`src/facts.py`, `src/counters.py`, `src/style.py`) that every consumer asks and that answers “no row” when the file is missing or stale, so a paper without the file behaves as before.

**The shape of a stage: inventory.py main()** — `scripts/inventory.py`

``` python
def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    args = parser.parse_args()
    inv = build(args.paper_id)
    problem = no_text(inv)
    if problem:
        print(f"FAILED: {problem}")
        return 1
    out = stage_dir(args.paper_id, "inventory") / "source_inventory.json"
    write_json(out, inv)
    source_errors = run_source_check(args.paper_id)
    if source_errors:
        print("SOURCE_ERROR: the input LaTeX has errors (not a tool bug); fix the source, then rerun from `sources`:")
        for e in source_errors:
            print(f"  - {e}")
        return 4
    print(
        f"OK: {inv['words_total']} words, {len(inv['display_math'])} display + {len(inv['inline_math'])} inline formulas, "
        f"{len(inv['cites'])} citations, {len(inv['bibitems'])} references, {inv['figures']} figures, "
        f"{inv['tabulars']} tables, {inv['footnotes']} footnotes, {len(inv['headings'])} headings "
        f"-> {rel(out)}"
    )
    return 0
```

1.  **Prompt.** Write `prompts/<step>/core.md`: the task, the input format, the exact rules, and what *not* to do. Extra parts go in `10_*.md`, `20_*.md`. Any wording change changes the prompt hash, so cached replays stop matching and the next run pays.
2.  **Schema.** A pydantic `BaseModel` with `Field(description=…)`; Gemini receives it as the response schema.
3.  **Check.** A function `check(reply) -> list[str]` that ties every part of the reply to the payload: words kept, ids known, counts complete, nothing invented. Write each problem so the model can act on it (it is sent back verbatim). Use an `advice:` prefix for soft problems.
4.  **Call** `ask()`, then **cache** the accepted decision in the stage folder, and handle `ModelFailed` (degrade or fail) and `ModelBlocked`/`BudgetStop` (no-model switch / unpriced model: let them exit 3).
5.  **Config.** Add the step to `thinking.per_call` in `config.json`.
6.  **Without the model.** Decide what `--no-model` does: a safe degraded output, or a stop.

**Schema (links.py)** — `scripts/links.py`

``` python
class FigLabel(BaseModel):
    fig_id: str
    number: str = Field(description="the figure number as printed, e.g. '1.1' or '5'")

class MentionDecision(BaseModel):
    mention_id: str
    target_id: str = Field(description="the chosen formula id, or empty when the mention is not a link to this paper's formula")
    reason: str = ""

class TabLabel(BaseModel):
    table_id: str
    number: str = Field(description="the table number as printed, e.g. '2' or '3.1'")

class LinksReply(BaseModel):
    figures: list[FigLabel]
    tables: list[TabLabel] = Field(default_factory=list)
    mentions: list[MentionDecision] = Field(default_factory=list)
```

**Check, ask(), cache, failure (links.py)** — `scripts/links.py`

``` python
def check(reply: LinksReply) -> list[str]:
    problems = []
    got = [f.fig_id for f in reply.figures]
    for fid in (fig_ids if fig_custom else []):
        if got.count(fid) != 1:
            problems.append(f"figure {fid} must get exactly one number")
    got_t = [t.table_id for t in reply.tables]
    for tid in ([t.get("id") for t in tab_items] if tab_custom else []):
        if got_t.count(tid) != 1:
            problems.append(f"table {tid} must get exactly one number")
    nums = [f.number.strip() for f in reply.figures]
    dup = sorted({n for n in nums if nums.count(n) > 1})
    if dup:
        problems.append(f"figure numbers used twice: {dup}")
    for d in reply.mentions:
        m = mention_ids.get(d.mention_id)
        if not m:
            problems.append(f"unknown mention {d.mention_id}")
        elif d.target_id and d.target_id not in m["candidates"]:
            problems.append(f"{d.mention_id}: target {d.target_id} is not one of its candidates")
    for mid in mention_ids:
        if mid not in {d.mention_id for d in reply.mentions}:
            problems.append(f"mention {mid} not answered")
    return problems

try:
    if missing:
        asked_mentions = True
    reply = ask(pid, item="paper", step=STEP, prompt_stage="links", payload=payload, schema=LinksReply,
                check=check, model=args.model, thinking=args.thinking_level)
    if fig_custom:
        fig_numbers = {f.fig_id: f.number.strip() for f in reply.figures}
    if tab_custom:
        tab_numbers = {t.table_id: t.number.strip() for t in reply.tables}
    decisions = {d.mention_id: d.target_id for d in reply.mentions}
    write_json(cache_path, {"figures": fig_numbers, "tables": tab_numbers, "mentions": decisions,
                            "mention_texts": {m["mention_id"]: m["before"][-60:] + "<<" + m["text"] + ">>" + m["after"][:60] for m in mentions}})
except ModelFailed as error:
    print(f"  links: model failed ({error}); figures stay unnumbered, ambiguous mentions unlinked")
```

- Name it `scripts/tests/test_<topic>.py`; both `unittest.TestCase` classes and plain pytest functions are used.
- Test the rule on a small LaTeX or JATS sample written in the test, or a copy under `tests/fixtures/`.
- Never write into `data/`: use `tempfile` folders and point `LATEX_JATS_OUTPUT` / `LATEX_JATS_INPUT` / `LATEX_JATS_OVERVIEW` at them.
- Never call the model or the network. Set `LATEX_JATS_NO_MODEL=1` where a code path could reach `ask()`.
- A skip needs a reason naming the missing tool or paper. Warnings are errors (`pytest.ini`).
- For a new fidelity check, add a mutation to `tests/test_mutations.py` that the check must catch.

Example: support a new LaTeX construct.

1.  Reproduce it in a tiny hand-made paper (like manualdemo_b) inside a scratch copy of the tool kept outside the tool folder.
2.  Run it with `LATEX_JATS_NO_MODEL=1 … --no-model` and read `walk_report.json`, `fidelity.json` and the preview.
3.  Prefer a deterministic rule (`src/latexfix.py`, `src/layout.py`, the walker) over a model call. Use the model only when code would have to guess.
4.  Add a test for the rule, run the affected test files, then the full suite.
5.  Replay the sample papers for \$0 and confirm their final XML is unchanged, or changed only as intended.
6.  Update this manual. If the change leaves a known gap, or you find one, record it as its own file in `Issues/` and add it to the index in `Issues/Issues_README.md`.

### Onboarding path for a new engineer

| When | Do | Outcome |
|----|----|----|
| Day 1 | Read chapters 1–3 of this manual. Install, run `setup.py --check`, copy the tool into a scratch folder, replay `1409.0473v7` for \$0, open its preview and overview. | You can run the tool and read a verdict. |
| Day 2 | Walk manualdemo_a stage by stage ([chapter 4](docs/04-stage-reference.md#stages)), opening each output folder next to this manual. Read `pipeline.py` and `src/common.py`. | You know what every folder holds and who reads it. |
| Day 3 | Read `src/llm.py` and `src/ledger.py`; read the call logs of manualdemo_a; read all eight prompts. | You can explain every dollar and every model decision. |
| Day 4 | Read `normalize.py`, `body.py` and `src/jats_walk.py`; run the full test suite; break a rule on purpose and watch a test fail. | You can change conversion code safely. |
| Day 5 | Read `fidelity.py` and `tests/test_mutations.py`. Pick a path from [Paths no fresh run exercises yet](docs/08-developer-guide.md#dev-gaps), write a tiny paper that uses it, and turn what you find into a failing test, in a scratch copy. | First contribution, guarded by a test. |

The module map (every file of `scripts/src/` in one line), the paths no fresh run exercises yet, and how to keep the manual current: [Developer guide](docs/08-developer-guide.md).

## Troubleshooting and FAQ

| You see | Cause | Do |
|----|----|----|
| `MODEL BLOCKED: … model calls are switched off`, exit 3 | `LATEX_JATS_NO_MODEL=1` or `--no-model`, and this stage has no cached answer | Expected in a free run. For a real run, open a new shell without the variable. |
| `UNPRICED MODEL: …`, exit 3 | the model (or today’s date) has no rate in `scripts/prices.json`, so the call would be paid and recorded as \$0. It is refused before anything is sent. This is the only cost-related refusal; there is no spending cap | Add the rate to `prices.json`, or choose a priced model with `--model`. A `fidelity` row for `pdf_heading_recall` may read “stopped by budget cap”: that is the old wording for this same refusal. |
| `--max-usd is ignored: the tool has no spending cap` | an old command line still passes `--max-usd` | Nothing to fix: the flag is accepted for old commands and does nothing. Drop it. To spend nothing, run with `--no-model` or `LATEX_JATS_NO_MODEL=1`. |
| `FAILED: stored latex_digest.json no longer verifies under current code (…); rerun with --update` | the digest on disk was made by older code and fails today's checks (it is re-verified on every reuse) | `latex_digest.py <id> --update` (pays for a new digest), then `pipeline.py <id> --from structure`. |
| `FAILED: \<name> was admitted for expansion but N use(s) remain after normalize` | a macro the digest admitted is still in the text after expansion | A code or digest problem, never silently passed: check `03_latex_digest/latex_digest.json` for that name. |
| `style: stored style.json is not usable (…); asking again` | the digest or `main_flat.tex` changed since `style.json` was written, so its two hashes no longer match | Nothing to fix: the step asks again (one call per 80 items) or, with `--no-model`, is skipped. Use `digest_style.py --estimate` first to see the cost. |
| a `style:` note in `status.json`, or a row under `dropped` in `style.json` | a printed word or a citation reading failed its checks three times (no source line, or the word is not in the arXiv PDF text) and was dropped | None needed: the consumer keeps the default word or its own reading. Read `problems` of the row; if the paper really prints that word, check that the PDF is in `data/input`. |
| `style_words` fails in fidelity | the XML shows an English default (“Figure 1”, “Proof.”, “References”) where a verified `style.json` row says the paper prints another word | A stage did not read the row: find the stage in the table of consumers in [stage 03d](docs/stages/03d-style.md#st-style) and rerun from it (`--from links` or `--from assemble`). |
| `drawings` stops with exit 5, `docker_pending.json` in `01_sources` | Docker is down and a verified drawing name needs to be compiled (or a wrapper at `sources`) | Start Docker, then `pipeline.py <id> --from drawings` (or `--from sources` for a wrapper). The papers with nothing to compile never need Docker. |
| `typeset: NAME: xparse argument spec {..} is not read (left unexpanded)` | a `\NewDocumentCommand` uses a spec the typeset view does not read (`e`, `g`, `u`, embellishments) | Information only: that command is not expanded for the source readers, as before. Nothing is guessed. |
| `SOURCE_ERROR: …`, exit 4 | the LaTeX itself is broken (see `02_inventory/source_check.json`) | Fix the archive in `data/input/`, then rerun from `sources`. |
| `` STOPPED at `body` `` with "raw node(s) quarantined (paid re-ask closed: …)" | LaTeX pandoc cannot read, and the paid re-ask is closed (`body_raw_regate_paid` is false) | Either accept a marker (`--from body --no-model`, the paper becomes QUARANTINED), fix the source, add a deterministic rule, or reopen the re-ask: set `"body_raw_regate_paid": true` (the shipped `config.json` does). |
| `attempt 4/4 rejected … FAILED … no acceptable reply` | the model could not satisfy the check | Read `problems.json` of each attempt. If the check is right, improve the prompt; if the check is wrong (it rejects a faithful answer), fix the check, or decide the case by a rule so the model is not needed. Do not retry blindly: each attempt is paid. |
| QUARANTINED: `fidelity failed: sec_membership` | a section title of the XML differs from the titles decided in `04_structure/structure.json` (missing, extra, misplaced or out of order), or `structure.json` cannot be read | Open `13_fidelity/fidelity.json` → the `sec_membership` entry: its `data` lists the titles concerned. Compare them with `04_structure/structure.json`. |
| QUARANTINED: `fidelity failed: words` | a source word is missing in the XML, or tokenized differently | Open `13_fidelity/fidelity.json` → `missing`, then search the word in the preview. |
| QUARANTINED: `PMC style: … pub-date check` | an arXiv paper whose Atom metadata could not be fetched, so it has no posting date (local papers always get a placeholder pub-date) | Delete `01_sources/arxiv_meta.json` and rerun `sources` when arXiv is reachable. |
| `WARNING: arXiv license not fetched: …` | arXiv's OAI license request still failed after its retries | The paper is converted and can be ACCEPTED, but the XML has no `<license>`. Rerun `sources` when arXiv is reachable: a file without a license is always asked again. |
| `WARNING: <id> is not an arXiv paper: pub-date set to the run date … as a placeholder` | normal for a local paper; printed by `sources`, `assemble` and `status` | Nothing to do: the publishing system sets the real date. The policy lives in one function, `scripts/src/pubdate.py` `local_publication_dates`. |
| `note: skipped N macOS metadata file(s) (._*, .DS_Store, __MACOSX)` | the archive was made on macOS | Nothing to do: those files are not LaTeX inputs and are ignored. |
| `note: no PDF for a local paper: put it at data/input/<id>.pdf` | a local paper without its PDF | Put the PDF there and rerun: the PDF checks of `fidelity` (for example `printed`) cannot run without it, and a check that cannot run counts as failed. |
| `FAILED: no source archive (pass --tar PATH)` | a local paper with no `--tar` and no `data/input/<id>.tar.gz` (only arXiv ids are downloaded) | Pass the archive with `--tar`. |
| `` note: `X` reuses its cached output; its N earlier call logs are kept `` | informational: the cost report still shows what that output cost | Nothing to do. Use `--update` to re-ask (and pay). |
| `FAILED: no .tex file with \documentclass and \begin{document}` | no main file found | Check the archive. A `00README.json` with a `toplevel` entry decides the main file. |
| `warning: article.pdf not built (…)`, `warning: pandoc could not render a PDF: …` or `warning: PDF rendering timed out; article.pdf not built` | stage 18 could not re-typeset the XML inside the Docker image (a LaTeX or pandoc error, a timeout). With Docker down the stage stops with exit 5 instead of a warning | Nothing is wrong with the paper: the verdict is unchanged and the HTML preview is written without the “pandoc PDF” link. Read `18_preview/pandoc_pdf_error.txt` (the pandoc and LaTeX engines are those of the Docker image, so nothing needs installing on the host). `preview.py <id> --no-pdf` skips the PDF. |
| Different MathML after a machine change | another pandoc version | Use pandoc 3.12.1, or set `PANDOC` to that binary. |
| An interrupted run | Ctrl-C / SIGTERM | Exit 130; the run is in `run_history.jsonl`. A call in flight leaves a ledger start line with no done line; `cost` counts it as "lost" at an estimated price, so the money is never under-reported. Resume with `--from <stage>`. |

### FAQ

#### How much does a paper cost, and how do I know before paying?

**Current figures (fresh run from scratch, 1 Dec 2026, every ledger starting at \$0):** 2610.35187v1 \$0.1529, 1406.2661v1 \$0.1621, 2610.35037v1 \$0.1833, 1406.2661v1_authorheads \$0.2060, 1409.0473v7 \$0.3717, 1801.00862v3 \$0.3967 and 2106.09685v2 \$1.3730: \$2.8457 for the seven. With `latex_digest` and the page-image step of `fidelity` (both added after 23 Nov) a conversion costs more than the figures below; 2106.09685v2 is dearest because its digest has 466 macro rows (\$0.8513 in 7 calls). The older figures follow for history.

In the run of 19 Nov 2026 the six sample papers cost \$0.0637 (2610.35037v1), \$0.0762 (1406.2661v1), \$0.0942 (1409.0473v7), \$0.1151 (2610.35187v1), \$0.2111 (1801.00862v3) and \$0.3891 (2106.09685v2): \$0.9494 in all. On 23 Nov 2026 1406.2661v1 was converted again from scratch and its front step was asked again while the affiliation rule was reworked (R8): its ledger now holds \$0.1549, and the six papers \$1.0281 at that point. Later that day the front step of 2106.09685v2 was asked again after the grouped e-mail fix (R9): its ledger now holds \$0.5648 and the six papers \$1.2038 (the overview page). There is no spending cap (until 20 Dec 2026 a per-paper lifetime cap of \$2.00 and two run caps bounded these figures): cost is only recorded, so the ledger and `17_cost/cost_report.html` are the figure to trust, and `digest_facts.py --estimate`, `digest_counters.py --estimate` and `digest_style.py --estimate` project the cost of those three sub-steps before a call. To estimate: for a paper with a typed bibliography, references is the largest step (\$0.0731 for the 31 references of 1406.2661v1 on 23 Nov, \$0.1587 for the 57 of 1801.00862v3, \$0.3233 for the 62 of 2106.09685v2; 2610.35187v1 has a `.bib` and makes no references call). Structure cost \$0.0038–\$0.0194 and front \$0.0028–\$0.0106 on the six papers, with two exceptions: front on 2610.35187v1 cost \$0.0928 because the model spent 23,933 thinking tokens on one call, and front on 1406.2661v1 cost \$0.0707 on 23 Nov over 7 attempts while the affiliation rule was reworked (the accepted call: \$0.0104). The stage-09 paid re-ask is small: \$0.0180 for 9 calls on 2106.09685v2 and \$0.0290 for 3 on 1801.00862v3. Rejected replies are paid too and can multiply a stage's cost: in the run of 11 Nov 2026, front on 1406.2661v1 cost \$0.1316 after 3 rejected replies. `latex_digest` thinks at `medium` and rises to `high` only after 2 rejected replies; at `high` the old macros step once spent \$0.2971 on a two-line definition. On 30 Nov 2026 the test paper's digest + structure + front + references + heading_pages cost \$0.2074 (lifetime \$0.4671 including a 29 Nov truncated digest). A \$0 replay never pays.

#### I changed code. How do I re-run without paying?

`LATEX_JATS_NO_MODEL=1 python3 -B scripts/pipeline.py <id> --from <stage> --no-model`. Cached outputs and identical earlier calls are reused. A stage whose request changed will stop with `MODEL BLOCKED` rather than pay, so you learn which requests changed.

#### When should I use --update?

Only when you want a new model answer: a prompt was improved, or an old answer is wrong. It pays again. That stage's old call logs are moved to `00_api_call_logs_archive/` in the paper folder (nothing is deleted; the ledger keeps everything). A stored `latex_digest.json` that no longer verifies under the current code also needs it: the stage stops with `FAILED: stored latex_digest.json no longer verifies under current code … rerun with --update`.

#### Can I convert a paper that is not on arXiv?

Yes: `pipeline.py my-paper --tar my-paper.tar.gz`, with `data/input/my-paper.pdf` beside it for the PDF checks. Nothing is asked of arXiv. The XML identifies the paper by `<article-id pub-id-type="publisher-id">`, with no arXiv DOI or link, and carries a placeholder pub-date: the date of the first run, written once to `01_sources/arxiv_meta.json` and reused afterwards. `sources`, `assemble` and `status` each print one `WARNING` line about it, and `status.json` lists it under `warnings`; the verdict is not affected (manualdemo_a and manualdemo_b are ACCEPTED). The publishing system should set the real date; the policy lives in `scripts/src/pubdate.py` `local_publication_dates`.

#### My archive made on macOS lists .\_ files

macOS `tar` adds AppleDouble `._name` entries (and Finder archives can hold `.DS_Store` or a `__MACOSX` folder). `sources` skips all of them before unpacking and prints `note: skipped N macOS metadata file(s) (._*, .DS_Store, __MACOSX)`; they never reach `sources.json` or the image count. `COPYFILE_DISABLE=1 tar czf …` still makes a cleaner archive.

#### How do I convince a reviewer that nothing was lost?

Show `13_fidelity/fidelity_report.html` (every count, with every intentional drop and its reason), the PMC report, and the preview with the PDF side by side. The mutation test shows that the fidelity checks catch 100% of 20 kinds of deliberate damage.

#### Can I use another model?

`--model` sets the Gemini model id for every model stage, and `prices.json` must have its rates (`cost.py` refuses unknown models rather than guess). Other providers are not wired in: `src/llm.py` uses the `google-genai` SDK.

#### Is the ISSN real?

No. `0000-0000` is a placeholder (`issn_is_placeholder: true`). Replace it in `config.json` when Augmenta Press's ISSN is issued.

## Glossary

<details>
<summary><b>Open the glossary</b> (every term the tool uses)</summary>

Every abbreviation and term used in this manual. The first use of a term in the text links here.

- **ACCEPTED** — The verdict for a paper that passed every gate and can be published without review. See [Verdicts](docs/03-core-concepts.md#c-verdict).
- **ack** — Acknowledgements. A heading role in `structure`, and the JATS element `<ack>` in the back matter. An environment with no heading that the paper defines can become a title-less `<ack specific-use="environment">` once code has verified it. See [acknowledgement environments](docs/stages/03e-typeset.md#st-ack-env).
- **alternatives** — The JATS element that holds two equivalent forms of one formula: `<tex-math>` and `<mml:math>`.
- **API** — Application Programming Interface: here the Gemini API and arXiv's Atom/OAI APIs.
- **AppleDouble ( .\_ files)** — Hidden `._name` companions that macOS `tar` adds for file metadata. `sources` skips them, with `.DS_Store` and `__MACOSX`, when it unpacks an archive.
- **arXiv** — The open preprint server (arxiv.org). Its paper ids look like `1409.0473v7` (number plus version), and it serves each paper's LaTeX source at `arxiv.org/src/<id>`. `src/common.py` `is_arxiv_id` decides whether a paper id is one.
- **AST** — Abstract Syntax Tree: the parsed structure of a document. pandoc's JSON AST (Para, Header, Math, RawInline…) is what `src/jats_walk.py` walks.
- **.bbl** — The bibliography file BibTeX or biblatex compiles from a `.bib`. arXiv requires it; `sources` inlines it in place of `\bibliography{…}`.
- **.bib / BibTeX** — Structured bibliography database files. With no printed bibliography, `src/bibtex.py` reads them without the model.
- **budget cap (removed)** — There is none. Until 20 Dec 2026 the tool refused a call once a per-paper lifetime cap or a run cap was reached; the owner removed every cap (decision of 17 Dec 2026). Cost is recorded in the ledger and reported, never limited. See [Money](docs/03-core-concepts.md#c-money) and [unpriced model](docs/10-glossary.md#g-unpriced).
- **unpriced model** — A model or date that `scripts/prices.json` has no rate for. The call is refused before anything is sent (`UNPRICED MODEL`, exit 3, exception `llm.BudgetStop`) because it would be recorded as \$0. Bookkeeping, not a spending cap.
- **call_id** — A 12-hex-digit id for one `ask()`, shared by all its attempts. `status` follows each call's chain by it.
- **call log** — The folder `00_api_call_logs/<ts>_<item>_<call_id>-a<n>_<step>/` written for every attempt. See [Anatomy of a call log](docs/05-model-conversations.md#m-log).
- **CHK-nn** — Numbered integrity checks inside `fidelity` (for example CHK-01 words_extras, CHK-02 order, CHK-11 sec_membership, CHK-14 funding_ack), implemented in `src/integrity.py`.
- **conditional** — A TeX test whose branch is typeset or dropped: `\ifanon` of a `\newif`, a class-option switch, an etoolbox toggle, a comment environment, `\ifdefined`. The [counters](docs/10-glossary.md#g-counters) step records its value at `\begin{document}` (`true`, `false` or `unknown`); [live text](docs/10-glossary.md#g-livetext) keeps only the typeset branch. See [stage 03c](docs/stages/03c-counters.md#st-counters).
- **counters (step)** — The sub-step of `latex_digest` that writes `03_latex_digest/counters.json`: how every counter prints (`\theequation` = `S\arabic{equation}`), what resets it, and the value of each [conditional](docs/10-glossary.md#g-conditional). See [stage 03c](docs/stages/03c-counters.md#st-counters).
- **Crossref** — The DOI registration agency whose public API the `doi` stage queried until it was removed on 14 Dec 2026.
- **DTD** — Document Type Definition: the classic grammar of an XML format. `validate` checks the article against the official JATS 1.4 DTD.
- **DOI** — Digital Object Identifier, such as `10.1109/72.279181`: a permanent id for a publication. arXiv papers have `10.48550/arXiv.<id>`.
- **excuse** — A recorded, reasoned exception in `fidelity`: content dropped on purpose (a printed table of contents, layout commands) that is therefore not counted as lost.
- **facts (step)** — The sub-step of `latex_digest` that writes `03_latex_digest/facts.json`: the model’s verified [role](docs/10-glossary.md#g-role) of every command and environment name the body uses. See [stage 03a](docs/stages/03a-facts.md#st-facts).
- **fidelity** — Stage 13: the proof that the XML holds everything the source has, by counting both sides.
- **fingerprint** — The words, tex-math, ids and order of a block. `validate` accepts a model fix only when the fingerprint is unchanged.
- **float** — A figure or table that LaTeX places freely (`figure`, `table` environments). In JATS: `<fig>`, `<table-wrap>`.
- **Gemini** — Google's model family, used through the `google-genai` SDK. Default: `gemini-3.8-flash`.
- **ISSN** — International Standard Serial Number of a journal. Augmenta Press's is still a placeholder: `0000-0000`.
- **JATS** — Journal Article Tag Suite (ANSI/NISO Z39.96): the XML standard for journal articles that PMC and most publishers use. This tool writes JATS 1.4.
- **JATS Publishing / Archiving** — Two JATS tag sets. Publishing is stricter, for new content; Archiving (Green) is looser, for converting existing content. `config.json` `tag_set` chooses; the default is publishing.
- **kill switch** — `LATEX_JATS_NO_MODEL=1`: every model call is refused before anything is sent.
- **LaTeXML** — A LaTeX-to-XML converter from NIST. Its `latexmlmath` tool is the second MathML engine in `formulas`.
- **ledger** — `cost_ledger.jsonl`: the append-only record of every model request of a paper (start and done lines). The money truth.
- **live text** — `texutil.live_text()`: the source as LaTeX typesets it. Dead code and comment environments are gone and, for a [conditional](docs/10-glossary.md#g-conditional) with a verified value, only the selected branch is kept. Every stage reads the source through it. See [the shared readers](docs/stages/03e-typeset.md#st-typeset).
- **MathML** — Mathematical Markup Language (version 3 here): XML for formulas, prefixed `mml:` in JATS.
- **mixed-citation / element-citation** — JATS reference forms. `<mixed-citation>` keeps the printed text with tags around its fields (used for printed bibliographies); `<element-citation>` holds fields only (used for .bib data).
- **mutation test** — A test that damages correct output on purpose and requires the checks to notice. `tests/test_mutations.py` requires fidelity to catch 100%.
- **NLM / NCBI** — The U.S. National Library of Medicine and its National Center for Biotechnology Information, which maintain JATS, PMC and the PMC Style Checker.
- **NTP** — Network Time Protocol. Call-log timestamps come from network time (ntplib) when available.
- **OAI-PMH** — Open Archives Initiative Protocol for Metadata Harvesting. arXiv's OAI endpoint provides the paper's license. The request is retried on timeouts; if the license still cannot be fetched, the paper gets a warning, not a quarantine.
- **pandoc** — The universal document converter. Here it is a LaTeX parser (with `+raw_tex`), the texmath MathML converter, a plain-text converter for references, and the PDF re-typesetter of the `preview` stage.
- **paid lock** — The gate on the stage-09 (body_raw) model call that decides raw nodes no rule can decide, also called the paid re-ask. Until 19 Nov 2026 it was a three-key lock (`body_raw_regate_paid`, the CLI flag `--approve-paid-regate`, and the run caps) and closed by default. It is now **open by default**: it needs only `body_raw_regate_paid: true` (the run caps it once also needed were removed with every other cap on 20 Dec 2026), and the flag and its environment variable are ignored. Internally also called "Paid FIX-14d".
- **payload** — The text a stage builds for one model call (part 2 of the request). Its SHA-256 prefix identifies the request for replay.
- **placeholder pub-date** — The pub-date a local (non-arXiv) paper gets: the date of its first run, written once to `arxiv_meta.json` (`published_source: placeholder-run-date`) and announced by a `WARNING`. The publishing system should set the real date; the policy lives in `scripts/src/pubdate.py` `local_publication_dates`.
- **poppler (pdftoppm, pdftotext)** — PDF tools used to render PDF figures as PNG and to read the arXiv PDF's text and word boxes (evidence checks and the text index of the preview find bar).
- **PMC** — PubMed Central: the NIH/NLM full-text archive of biomedical and life-sciences literature. It ingests JATS XML packages.
- **PMC Style Checker** — PMC's official XSLT rules (version 5.49 here) for JATS submitted to PMC. Run locally by `pmc_style`.
- **prompt** — The instructions for one model step: `prompts/<step>/*.md` joined in name order.
- **publisher-id** — The `<article-id pub-id-type="publisher-id">` that identifies a local paper by its paper id, in place of the arXiv id, arXiv DOI and arXiv link.
- **pydantic** — The Python library used to define each step's reply schema and to parse the model's JSON into it.
- **QUARANTINED** — The verdict for a paper that failed or lacks at least one gate. It needs a human before publication.
- **raw node** — A piece of LaTeX that pandoc could not interpret and kept verbatim (`RawInline`/`RawBlock`). Decided by rule (layout dropped; a box or letter-spacing wrapper such as `\textls` unwrapped to its content) or by the body_raw step; otherwise it ships as an `unconverted-latex` marker.
- **replay** — Reusing an earlier accepted reply to an identical request (same step, prompt and payload hash) for \$0. See [Caching](docs/03-core-concepts.md#c-cache).
- **role** — What a command or environment does in the printed paper (citation, reference, front, float, math_display, verbatim, …), as stated by the model in `facts.json` and verified by code. See [stage 03a](docs/stages/03a-facts.md#st-facts).
- **run id** — `LATEX_JATS_RUN_ID`: a name for a batch of runs that turns on the spend report (`data/spend/<run id>/`). It used to switch on the run caps too; there are none now, so it only reports.
- **schema** — Either the XML grammar (DTD/XSD) the article must satisfy, or the JSON shape (pydantic) a model reply must have.
- **SHA-256** — A cryptographic hash. It ties results to the exact XML they checked, ties source checks to the exact flat source, identifies payloads, and verifies the package.
- **style (step)** — The sub-step of `latex_digest` that writes `03_latex_digest/style.json`: how citations print (`[1]`, `(Smith, 2020)`), the word `\autoref` / `\cref` put before a number, and the words LaTeX prints for names and keywords (`Fig.`, `Abbildung`, `Input:`, `Literature`, `Beweis`). The model says, code checks against the source and the arXiv PDF text. See [stage 03d](docs/stages/03d-style.md#st-style).
- **drawings (step)** — The sub-step of `latex_digest` (`digest_drawings.py`, no model) that renders the drawings the verified facts name and the static table of `sources` lacks, such as a package’s `\begin{myplot}`. See [stage 03b](docs/stages/03b-drawings.md#st-drawings).
- **simulation paper** — An existing arXiv archive with one probe construct injected by `scripts/sim_build.py` and compiled to its own PDF (for example `1406.2661v1_simnum`). It is stored in `data/input/` like any paper. See [Simulation papers](docs/07-testing.md#t-sims).
- **SOURCE_ERROR** — The verdict for a paper whose LaTeX source is itself broken. No model stage runs and nothing is spent.
- **stage** — One step of the pipeline: one script and one numbered output folder.
- **step** — One kind of model conversation (macros, structure, front, references, formulas, body_raw, links, validate_fix), with its own prompt folder.
- **tex-math** — The JATS element `<tex-math>` that carries a formula's TeX, exactly as the author wrote it (after macro expansion).
- **texmath** — The Haskell library inside pandoc that converts TeX math to MathML. It is the first MathML engine.
- **thinking** — Gemini's internal reasoning before it answers; levels minimal, low, medium, high. Each step's level is in `config.json` `thinking.per_call` (medium for every step except validate_fix, which is high) and rises to high after 2 rejected replies. Thinking tokens are billed at the output rate.
- **TikZ** — A LaTeX drawing language (with pgfplots, circuitikz, tikz-cd, chemfig). `sources` compiles such drawings to images.
- **token** — (1) A placeholder word such as `XJATSINL0005X` that protects content from pandoc; see [Tokens](docs/03-core-concepts.md#c-tokens). (2) A unit of model text that the API counts and bills.
- **typeset source view** — `src/typeset.py`: the paper’s own macros and environments that print words, formulas, images, notes or floats expanded at their call sites for the readers that count the source, so the readers and the XML agree. It also reads environments with arguments, the xparse family and the title block. See [the typeset source view](docs/stages/03e-typeset.md#st-typeset-view).
- **walker** — `src/jats_walk.py`: the code that visits every pandoc AST node and writes JATS.
- **warnings** — The optional `warnings` list in `status.json`: things to know that do not make a paper wrong (a missing arXiv license, a local paper's placeholder pub-date). Printed as `WARNING:` lines; they never change the verdict.
- **XML** — Extensible Markup Language: the format of JATS.
- **xref** — The JATS cross-reference element `<xref ref-type="bibr|fig|table|disp-formula|sec|statement" rid="…">`: a link to a reference, figure, table, formula, section or theorem.
- **XSD** — XML Schema Definition: a second, stricter grammar language. The article must pass both the JATS DTD and the JATS XSD.
- **XSLT** — Extensible Stylesheet Language Transformations. The PMC Style Checker is an XSLT 1.0 program run with lxml.

</details>

## Documentation

| | |
|---|---|
| [`docs/`](docs/index.md) | The whole manual as Markdown: one page per chapter and one page per pipeline stage. Generated from `Manual/MANUAL.html` by `python3 -B Manual/to_markdown.py`; do not edit by hand. |
| [`Manual/MANUAL.html`](Manual/MANUAL.html) | The same manual as one searchable page with a light/dark theme and its own screenshots. GitHub shows an HTML file as source: download it or clone the repository and open it in a browser. |
| [`DIGEST_V5_DESIGN.md`](DIGEST_V5_DESIGN.md) | Design of the `latex_digest` v5 redesign (the model decides what LaTeX means; code measures and verifies): phases 2 to 5, `facts`, `drawings`, `counters`, `style`. |
| [`REVIEW_2026-12-14.md`](REVIEW_2026-12-14.md) | The review that led to the redesign, with a dated log of every finding and the closing state of 27 Dec 2026 (full mutation matrix included). |
| [`Issues/`](Issues/Issues_README.md) | Index of known limits the tool does not cover yet. |
| [`prompts/`](prompts/) | The model prompts, one folder per model step. |

### The chapters

- [1 Overview](docs/01-overview.md) (18 KB)
- [2 Install and quick start](docs/02-install-and-quick-start.md) (32 KB)
- [3 Core concepts](docs/03-core-concepts.md) (14 KB)
- [4 Stage reference](docs/04-stage-reference.md) (3 KB)
- [5 Model conversations](docs/05-model-conversations.md) (104 KB)
- [6 CLI reference](docs/06-cli-reference.md) (61 KB)
- [7 Testing](docs/07-testing.md) (42 KB)
- [8 Developer guide](docs/08-developer-guide.md) (23 KB)
- [9 Troubleshooting and FAQ](docs/09-troubleshooting-and-faq.md) (13 KB)
- [10 Glossary](docs/10-glossary.md) (15 KB)
- [A Appendix: papers and runs used in this manual](docs/appendix-papers-and-runs.md) (20 KB)
- Stage pages: [01](docs/stages/01-sources.md), [02](docs/stages/02-inventory.md), [03](docs/stages/03-latex-digest.md), [03a](docs/stages/03a-facts.md), [03b](docs/stages/03b-drawings.md), [03c](docs/stages/03c-counters.md), [03d](docs/stages/03d-style.md), [03e](docs/stages/03e-typeset.md), [04](docs/stages/04-structure.md), [05](docs/stages/05-front.md), [06](docs/stages/06-references.md), [07](docs/stages/07-normalize.md), [08](docs/stages/08-formulas.md), [09](docs/stages/09-body.md), [10](docs/stages/10-links.md), [11](docs/stages/11-assemble.md), [12](docs/stages/12-validate.md), [13](docs/stages/13-fidelity.md), [14](docs/stages/14-pmc_style.md), [15](docs/stages/15-package.md), [16](docs/stages/16-status.md), [17](docs/stages/17-cost.md), [18](docs/stages/18-preview.md), [19](docs/stages/19-overview.md), [doi (removed)](docs/stages/doi.md)

## Appendix: papers and runs used in the manual

The seven papers of the first release, the demo papers `manualdemo_a`, `manualdemo_b`, `manualdemo_c`, every run (R1 to R11) and the dated change lists are in the [appendix](docs/appendix-papers-and-runs.md).

## License

The code, prompts and documentation of this repository are released under the [MIT License](LICENSE), copyright (c) 2026 Muhammad Farouk.

The license covers **our work only**. The arXiv source archives and PDFs in `data/input/`, and the outputs derived from them in `data/output/` (the converted articles, packages, previews and the call logs that quote the papers), belong to the authors of those papers and are distributed under each paper's own arXiv license; they are kept here as the sample corpus the tests and the manual refer to. The third-party software in `scripts/vendor/` (the JATS DTD/XSD, MathJax, pdf.js and the PMC Style Checker) keeps its own licenses.
