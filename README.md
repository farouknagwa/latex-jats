# latex-jats (PoC)

Convert an arXiv LaTeX paper into **JATS 1.4 Publishing (MathML 3)** (tag set in `config.json`) XML, with a
proof that nothing of the content was lost.

A deterministic pipeline does the bulk; the model (Gemini) is called only
where a script would guess: heading structure, front matter, reference fields,
LaTeX pandoc cannot read, figure numbering, ambiguous hand-typed references,
and schema errors. The model never rewrites content: it returns decisions
as JSON, and every reply is checked (words, formulas, ids kept) and asked
again with the problems when it fails a check.

## Quick start (new user)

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

## Run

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
**`facts` (Phase 3, DIGEST_V5_DESIGN.md §2)** is a sub-step of `latex_digest`: it runs right after it (`pipeline.py <id> --only facts`, or `python3 -B scripts/digest_facts.py <id>`), in the same output folder, and writes `03_latex_digest/facts.json`. One more model call (item `facts`; one per 120 names) returns the role of every command and environment name the paper calls and the digest did not already decide: `citation` (`cite_form`, `key_arg`), `reference` (`ref_form`, `label_arg`), `front` (`part`, `content_arg`), `float` (`float_kind`, counter, printed name), and the roles `back_block`, `math`, `verbatim`, `list`, `graphic`, `drawing`, `bibliography`, `generated_list`, `fixed_text`, `proof`, `math_display`, `caption`, `subfloat`, `formatting`, `no_print`, `text`, `other` (stored and verified; since 22 Dec 2026 `math_display`, `back_block`, `generated_list`, `fixed_text`, `verbatim`, `bibliography`, `list`, `proof`, `no_print` and `drawing` are read by stages, the others are stored only). Code verifies each row (bibliography keys in the `key_arg` group, `\label` keys in the `label_arg` group, argument counts, archive files, loaded packages, environments-only roles); a rejected row goes back in a fix round (3 attempts) and a row that is still wrong is dropped, never defaulted. Consumers (`normalize`, `references`, `inventory`, `integrity`, `front`, `jats_walk`, `stymacros`, `texutil`) read it through `src/facts.py`, which merges the verified rows with the old name tables (a model fact only adds or refines, never removes) and prints `facts: <name> model=<role> static=<role>` when they disagree. A paper with no `facts.json`, or one whose `latex_digest.json` changed since (a hash of the digest's decisions ties them), behaves exactly as before. `--update` re-asks; `--no-model` reuses a valid `facts.json` and otherwise skips the step with one log line (never an error); `digest_facts.py <id> --estimate` prints names, estimated tokens and projected cost without a call. A failed `facts` call whose later `facts.json` keeps only checked rows is resolved in `status` (`resolved_calls`, "later facts file"). Thinking level: `thinking.per_call.facts` in `config.json`.
Stage 09 (`body`) sends the raw nodes that neither pandoc nor the $0 rules can decide (a run-in heading, a custom box, an unknown environment) to the model, one decision per node, checked by the same word/formula-token rules. This paid re-ask is **open by default** (`config.json` `body_raw_regate_paid: true`) (there is no spending cap). Close it with `"body_raw_regate_paid": false` (nodes are quarantined: `09_body/paid_lock_quarantine.json`, stage 09 exits 1) or run with `--no-model` (nodes stay `unconverted-latex` markers, exit 0). `body.py --approve-paid-regate` and `LATEX_JATS_APPROVE_PAID_REGATE` were the old second key: they are still accepted and do nothing.
**`drawings`** is the sub-step between `facts` and `counters` (`pipeline.py <id> --only drawings`, or `python3 -B scripts/digest_drawings.py <id> [--force]`). It makes **no model call**, so it has no `--update` or `--no-model`. `sources` compiles the static table of drawing environments (tikzpicture, circuitikz, tikzcd, chemfig) before any digest exists; `drawings` then compiles the package or class environments and commands that the verified `drawing` rows of `facts.json` name and the static table lacks (a name the archive defines itself is read from its definition, never from the model). The same Docker compile as `sources` (`drawings.render_drawings`), the same failure path (a call that does not compile stays LaTeX plus a log line), and the same page reset and page measurement, plus a witness on the result: at most 80 words of text and a drawn path or image in the compiled page, so a model row alone never turns words into an image. The flat source before the pass is kept as `01_sources/main_flat_pre_drawings.tex` (`digest_facts` reads that copy). Exit 5 when Docker is down (resume with `--from drawings`). Separately, the paper's own wrapper around a static drawing (a local environment or command whose definition opens and closes a `tikzpicture`) is rendered whole at its call by `sources`.
**`counters` (Phase 4, DIGEST_V5_DESIGN.md §3)** is the next sub-step of `latex_digest` (after `facts` and `drawings`; `pipeline.py <id> --only counters`, or `python3 -B scripts/digest_counters.py <id>`) and writes `03_latex_digest/counters.json`. One model call (item `counters`; one per 80 candidates) answers, for every counter the paper uses and every conditional switch it contains (`\newif` flags, `\iftoggle`, comment environments, `\ifdefined`), what the paper prints and which branch is typeset. A counter row says how `\the<counter>` prints (`\arabic{equation}`, `S\arabic{equation}`, `\thesection.\arabic{figure}`, `(\alph{subfigure})`, `\fnsymbol{footnote}`), in the body, the appendix and the title block, and which counters reset it. Code first measures every candidate from the source and then checks each row: every candidate answered exactly once (missing, duplicate or extra rows are hard problems), `source` verbatim, a conditional `value` must agree with what code reads (`unknown` is always allowed), the format must expand to a well-formed label that changes with the counter, `reset_by` must name existing counters. A rejected row goes back in a fix round (3 attempts); a row still wrong is dropped, never defaulted. Consumers read it through `src/counters.py` and `src/conditionals.py` and only add to what the code already did: `texutil.live_text` (the typeset branch of every known conditional, used by every stage; `unknown` keeps both branches), `normalize` equation numbers, `float_counters` (figure/table numbers, panel letters, footnote labels), `jats_walk` theorem numbers; a disagreement prints `counters: <what> model=<x> static=<y>`, and an `unknown` or unverifiable row keeps today's behaviour and adds a `counters:` note to `status.json`. No `counters.json` (or one whose digest or `main_flat.tex` changed) behaves exactly as before. The mark a title note (`\thanks`, `\footnote` in `\title`/`\author`) prints is the class's: `src/class_maketitle.py` evaluates the `\if@titlepage ... \else ... \fi` structure of the class file's `\maketitle` for the options in force (article: notitlepage, `*`; report and book: titlepage, `1`; the options `titlepage` / `notitlepage` override) and answers unknown (no guess) when it cannot read it; `src/title_marks.py` then measures the PDF (the mark right after the author name and right before the note's own text must agree) and, when it contradicts the class / model reading, the PDF wins and one line `counters: title footnote labels class/model=<x> pdf=<y>` is printed. A title note alone makes `footnote` a candidate even when the body has no footnote. A conditional with a known value changes the live headings: run `structure --update` once after it, and `02_inventory` is rebuilt at $0 when the values changed. `--update` re-asks; `--no-model` reuses a valid file and otherwise skips with one log line; `digest_counters.py <id> --estimate` prints candidates, estimated tokens and projected cost without a call. Thinking level: `thinking.per_call.counters` in `config.json`.

**`style` (Phase 5, DIGEST_V5_DESIGN.md §4)** is the fourth and last sub-step of `latex_digest` (after `counters`; the order is `latex_digest`, `facts`, `drawings`, `counters`, `style`, then `structure`; `pipeline.py <id> --only style`, or `python3 -B scripts/digest_style.py <id>`) and writes `03_latex_digest/style.json`. One model call (item `style`; one per 80 candidates) answers how citations print (`cite_style`: numeric / author_year / alpha / superscript, brackets, separators), which word `\autoref` / `\cref` put before a number (`ref_names`, babel-aware) and which words LaTeX prints for names and keywords (`printed_text`: `\figurename`, `\tablename`, `\abstractname`, `\refname` / `\bibname`, `\proofname`, the `\algorithmic...` keywords, algorithm2e's `\KwIn` / `\KwRet` ..., `<env>name` of the paper's own float environments). Code builds the candidate list from the source and checks every row: each candidate answered exactly once, `source` verbatim, the paper's own definitions and settings must agree with the row, a word that differs from the English default needs a witness (verbatim source line, a loaded package with a reason, or a babel / polyglossia language code read from the source) AND must stand in the arXiv PDF text (accents folded; a plural `\cref` word is witnessed by its own occurrence) (`pdftotext` of `data/input/<id>.pdf`). `unknown` (an empty field) always defers; a rejected row is dropped after the fix rounds (3 attempts), never used. Consumers read it through `src/style.py` and only add to what the code already did: `citestyle.detect` (a firm setting of the paper wins, a soft guess is refined), `refnames`, `latexfix` algorithm keywords, `integrity` excuses, `links` / `fidelity` / `pdf_labels` caption words, the reference-list `<title>` in `assemble`; a disagreement prints `style: <what> model=<x> static=<y>`. No `style.json` (or one whose digest or `main_flat.tex` changed) behaves exactly as before. The fidelity check `style_words` compares the XML with the verified words. `--update` re-asks; `--no-model` reuses a valid file and otherwise skips with one log line; `digest_style.py <id> --estimate` prints candidates, tokens and projected cost without a call. Thinking level: `thinking.per_call.style` in `config.json`.

Cost shows the latest run only: before running, `pipeline.py` moves the old call logs (`00_api_call_logs/*_<step>`) of each model stage that will call the model again (with `--update` or when its output folder is empty) to `data/output/<id>/00_api_call_logs_archive/<UTC time>_<stage>/` and prints ``archived N old `<stage>` call logs to …: cost shows this run only (nothing deleted)``. No reader looks in the archive, so those calls are neither counted nor replayed, but nothing is lost (until 1 Dec 2026 they were deleted). A stage that reuses its cached output keeps its logs, so the report still shows what that output cost; a note says so.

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

## Configuration (`scripts/config.json`)

- `model`; `thinking.default` (`medium`) and `thinking.per_call` (`latex_digest` medium, `validate_fix` `high`). A call rejected `escalate_after_rejections` (2) times is retried at `escalate_to` (`high`).
- `tag_set`: `publishing` (JATS 1.4 Publishing, MathML3) or `archiving`; `validate` uses that DTD + XSD.
- `journal`: journal-meta written by `assemble`. **The ISSN `0000-0000` is a placeholder, not a real ISSN** (`issn_is_placeholder: true`); replace it once the journal's ISSN is issued.
API keys are read from the machine environment only; there is no `.env` file.

## Stages

| # | stage | model | what it does |
|---|---|---|---|
| 01 | `sources` | – | unpack (safely: paths confined to the archive, 2 GiB cap, `max_unpacked_mb` in config.json; a `00README` toplevel or `\input` outside the archive is refused), find main file (a `subfiles`/`standalone` file contributes only its body; commented-out `\documentclass` ignored), inline `\input` / `\import` / `\subimport` (a file input twice is kept twice), inline `.bbl`, read each file with its own encoding (inputenc, then main's, UTF-8, cp1252, latin-1; a guess is logged as `warning:`), fetch arXiv PDF |
| 01 | (sources) | – | also: TikZ / circuitikz / tikz-cd / chemfig drawings compiled to PDF figures **in Docker** (900 s time cap per paper; `src/drawings.py`); each drawing's page is reset to `standalone`'s own geometry after the paper's preamble (a style such as NIPS shifted drawings off the page) and then measured (`drawings.page_problem`: a blank page, or ink on one page edge with a wide blank band on the opposite side, is refused and the next preamble tried); a drawing that fails to compile or to pass that measurement stays as LaTeX and is logged; if Docker is down the stage stops (exit 5) |
| 02 | `inventory` | – | count everything in the source: words, formulas, citations, references, figures, tables, footnotes, headings |
| 03 | `latex_digest` | ✓ | the model reads the whole paper (every call sends the whole paper; split = the answer list only) and returns the macro table, author heading commands, theorems, environments, `other_definitions` and `external_names`; code verifies every row: verbatim source, arguments, each definition site of a name defined twice (`superseded_rows`), heading coverage, theorem counters (shared, `\newaliascnt` aliases, wrapper-made theorems), and that every command/environment the body uses is covered. If more than 100 required macro sites, call `paper` (non-macro sections) then `digest_01`… (`ROWS_PER_CALL` 100). A/B calls (`paper`, `digest_*`) use `ask()` up to 4 attempts; fix rounds are one-shot. A stored digest is re-verified with the current code every time it is reused (no model call); if it no longer passes, the stage stops: `FAILED: stored latex_digest.json no longer verifies under current code …; rerun with --update`. Schema version 4 is not reused from a schema-3 file |
| 04 | `structure` | ✓ | each heading: role (section/appendix/ack/drop), level, printed label, title — words checked against the source |
| 05 | `front` | ✓ | title, authors, affiliations, e-mails, date, abstract, keywords — copied verbatim; every front-matter word accounted for. Affiliation parts (institution, department, city, postal_code, country) are each defined in the prompt and all required in the schema; a misfiled part (`src/affparts.py`: more than one line, not a country, a digit in city, no digit in postal code) or a printed piece in no part gets an `advice:` asked once (kept answer = accepted); misfiled and unprinted parts are blanked in the kept output, with a `note:`. An e-mail must be printed whole or come from a grouped list (`\{ann, bob\}@x.org` = `ann@x.org`, `bob@x.org`; `printed_emails()` in `src/texutil.py`, also used by CHK-01) Reuse of a stored reply is by SHA-256 of the front-matter source and of the acknowledgements (a reply from before the hashes is judged once by word count, then hashed). The check also fails when the region's abstract environment is not in `abstract_latex`, when a name prints only as "Surname Given" (parts swapped), and when `date_iso` disagrees with `date_text`. |
| 06 | `references` | ✓ | each bibliography entry cut into `<mixed-citation>` fields; segments must rejoin to the entry text exactly; citation style (`numeric`/`authoryear`/`super`/`alpha`, brackets and separators) detected via `src/citestyle.py` A stored entry is reused only when its key and text both match, and only the model's fields (`publication_type`, `language`, `segments`) come back, so a partial rerun cannot revive an old `rN` id. A `.bib` is ordered as its style sorts it (plain/abbrv/alpha sorted, unsrt in citation order) and alpha labels follow `alpha.bst` ([A+02], [AB02a]); biblatex `labelalpha` is read; a group author in braces (`{ATLAS Collaboration}`) stays one collab. Math found in a reference goes only into title fields, at whole-word positions. |
| 07 | `normalize` | – | headings rewritten, every formula / `\cite` / `\ref` / `\label` replaced by a token, user macros expanded (a hard check stops the stage if an admitted macro is still in the text: `FAILED: \<name> was admitted for expansion but N use(s) remain after normalize`), TOC copies dropped (recorded); `algorithmic`/`algpseudocode` turned into nested unnumbered lists (`list-content="algorithm"`, line numbers only with `[n]`; `algorithm2e` with simple forms is converted by `src/algo2e.py`, multi-word forms such as `\SetKwIF`, `procedure`/`function` environments and language options fail loud) and `\ce{}` (mhchem) into text (`src/latexfix.py`) |
| 08 | `formulas` | fallback | MathML for each formula: pandoc → latexmlmath → model rewrite (only for the converter); tex-math always the original TeX |
| 09 | `body` | for raw nodes | pandoc parses (`latex+raw_tex`), our walker writes every JATS element; raw LaTeX: layout (`src/layout.py`) dropped by rule, the rest decided by the model under word/token checks |
| 10 | `links` | ✓ | figure numbers; hand-typed "(1.3)", "Fig. 5.1", "[10]" turned into links; ambiguous ones decided by the model A saved decision is reused by the mention text plus 60 characters of context each side, and only if its target is still a candidate; cached figure/table numbers are kept only for the same id and caption. A number shared by two figures or tables links nothing and prints a WARNING. "(n)" enumerators are judged against the whole paragraph, formulas counting as words. `\autoref` / `\cref` / `\Cref` print the type name ("Table 5", "fig. 2", "eqs. (1) to (3)"), `\nameref` prints the heading or caption title, `\pageref` links the target and prints its number. |
| 11 | `assemble` | – | `<front>`, `<body>`, `<back>` (ack, appendices, footnotes, ref-list) into one article Editors come only from a note that is a list of 2–5-word person names; an MSC/PACS label ("PACS numbers:") is the `<title>` of the `kwd-group`; a note that a title and an author both carry is printed once; a class whose `\thanks` print unmarked (quantumarticle) gets no invented mark. |
| 12 | `validate` | on errors | official JATS 1.4 MathML3 (tag set from `config.json`) **DTD and XSD**; errors fixed block by block under text/formula/id checks |
| 13 | `fidelity` | ✓ (PDF pages) | source inventory vs final XML, check by check (46 checks in every stored run: `words`, `words_extras`, `order`, `float_units`, `mathml_numbers`, `sec_membership`, `funding_ack`, `formulas`, `formula_mathml`, `disp_labels`, `citations`, `xref_targets`, `xref_numbers`, `style_words`, `references`, `unicode`, `ref_ids`, `cite_style`, `panel_markers`, `figures`, `graphics`, `tables`, `footnotes`, `author_note_marks`, `headings`, `titles`, `raw`, `sty_macros`, `label_kind`, `algorithm`, `placement`, `heading_commands`, `urls`, `front_dupes`, `unused_excuses`, `authors`, `front_order`, `tex_leaks`, `enumerator_xrefs`, `printed`, `pdf_labels`, `xref_form`, `pdf_outline`, `pdf_words` (advisory), `pdf_heading_recall`, `schema`; CHK-nn integrity checks run inside it); anything dropped on purpose is listed with its reason. `words` counts the text of a reference's `<comment>` like every printed field. `pdf_heading_recall` sends every PDF page as an image by default (8 per call); `--unsure-pages-only` sends only the pages code is unsure about. Check `pdf_labels` (`scripts/src/pdf_labels.py`) compares the XML's table/figure labels with the caption lines of the arXiv PDF (`pdftotext`): it fails **only** on a confirmed mismatch, i.e. an XML label the PDF neither captions nor prints, in a series the PDF numbers 1..n once each, explained by a float the XML repeats (same caption twice, PDF prints it once), or a caption shift. Anything ambiguous (no/short PDF text, PDF numbering with repeats, appendix series the PDF does not caption, extra labels with no duplicated float) is an informational note in `fidelity.json` (`data.level: info`) and never stops a paper. A check that could not run (`pdf_heading_recall` with the model blocked or no PDF) fails. Integrity excuses (Table A): the autoref-name excuse also covers `\cref` / `\Cref` names (from `refnames.cleveref_names`, budget = their keys) and `\nameref` titles (word for word the target's title, budget = `\nameref` keys). `panel_markers` (`integrity.check_panel_markers`): the (a), (b), ... markers of every figure's panels, including a minipage's typed marker kept as the panel caption, must be the source's (typed, or the caption package's letters continued across `\ContinuedFloat` floats), one per panel, and the PDF text must print the same marker before the panel caption. `xref_numbers` (a link whose text is a bare number must show the number its target prints) and `style_words` (the words the paper prints for names and keywords, from `style.json`, must be the XML's). Further checks: `formula_mathml`, `disp_labels`, `xref_targets`, `front_order`, `urls`, `graphics`, `author_note_marks`, `enumerator_xrefs`, and the advisory `pdf_words` (never a gate). |
| 14 | `pmc_style` | – | PMC's official Style Checker (XSLT from pmc.ncbi.nlm.nih.gov/pub/stylechecker-info, vendored by `setup.py` into `scripts/vendor/nlm-style/`) run locally: exits 1 on any PMC **error**, lists warnings; `14_pmc_style/pmc_style.json` + `pmc_style_report.html`. Same rules as the web Style Checker, no upload needed. Errors PMC reports that we accept on purpose are listed in `ACCEPTED_ERRORS` at the top of `scripts/pmc_style.py` (currently empty: the ISSN comes from `scripts/config.json`): listed as "accepted", they do not fail the check. Does not stop the pipeline (like `fidelity`) |
| 15 | `package` | – | PMC delivery folder `15_package/`: XML with flat graphic names, the PDF, figures converted to PMC formats, PNG by default or LZW TIFF via `config.json` → `package.figure_format` (PDF → PNG via pdftoppm at PMC's best resolution: 1200 dpi line art when the PDF has no embedded raster, else 900 dpi combination, long edge capped at 16000 px; SVG → PNG via CairoSVG (rsvg-convert fallback) at 1200/900 dpi; `\includesvg` is read as an SVG graphic; EPS → PNG via Ghostscript at 1200/900 dpi, transparent PNG → flattened on white; all RGB, lossless, other rasters kept), `manifest.json`, `checksums.sha256`, and `<id>.zip`. Then re-reads the package (`verify()`): every checksum, no extra or missing file, every `xlink:href` a flat PMC-format file in the package, built from the current XML, zip = folder; exits 1 and lists `problems` in the manifest otherwise. Runs before `status`, which stamps its verdict into the manifest and zip |
| 16 | `status` | – | final verdict, `16_status/status.json`: **ACCEPTED** only if all hold: the final `<id>.xml` exists; schema valid; fidelity ran checks and all passed (a check that could not run, e.g. printed numbers without the PDF, fails); PMC checker ran with 0 errors outside `ACCEPTED_ERRORS`; validation, fidelity and PMC results carry the SHA-256 of the current XML; the package verifies with no problems; every model call (one chain per call, by `call_id`) succeeded, or its content is provably produced later (formulas: MathML from the current TeX by a deterministic engine, or by a later successful call; other steps: the same request later succeeded) and listed in `resolved_calls`; the pipeline did not stop. Otherwise **QUARANTINED** with every reason listed. A failed call reads `model call exhausted U of A attempts: <item>`. A failed `latex_digest` A/B call (`paper`, `digest_*`, up to 4 attempts) uses that same exhausted wording. A failed fix-round call (`max_attempts` 1) reads `model call rejected on its only attempt (latex_digest fix rounds use one attempt; A/B paper and digest_* calls use up to 4; in the call logs: N latex_digest call(s), R rejected, F fix round(s)): <item>`. If a stage stops the run, status is written as QUARANTINED ("pipeline stopped at …") An unreadable `call.json` and a `pdf_heading_recall` "not compared" are QUARANTINED reasons; a `status.py` crash makes the pipeline write QUARANTINED ("status.py did not decide"); `status` is null in `run_history` unless this run wrote `status.json`. |
| 17 | `cost` | – | price of every call from `scripts/prices.json` An unreadable or unpriced log is listed as skipped, not fatal. |
| 18 | `preview` | – | our JATS rendered by `scripts/src/jats_html.py` (MathML via MathJax 3) beside the arXiv PDF (pdf.js 6.5.438 ESM, checksum-pinned; `isEvalSupported: false` and `enableScripting: false` remain set), with search over the article and the PDF text and review overlays: `18_preview/index.html`; also builds pandoc's re-typeset PDF `18_preview/article.pdf` by default (a failure only warns; `preview.py --no-pdf` skips it) It keeps `title-group/fn-group`, `kwd-group/title` and `related-article`, never invents sub-figure labels, and drops `javascript:` links. |
| 19 | `overview` | – | `data/19_overview/index.html`, the one overview page: one row per paper (paper name opens its preview; status, schema, PMC, fidelity, MathML, figures, DOIs, cost, preview time, links to XML/reports/zip). Also `python3 -B scripts/overview.py`; preview.py rebuilds it too |

The final XML is indented for reading wherever whitespace does not matter
(element-only content); paragraphs and other mixed content are left on one line,
because a newline there would add a visible space. MathML stays one line per formula.

Section numbers: `structure` keeps the number the PDF prints (`printed_label`,
checked against the PDF) verbatim in JATS (`label`), with only a trailing full
stop removed (`§ 1.` → `§ 1`).


## Sample results

**State on 27 Dec 2026.** `data/output` holds 35 converted papers, one for each of the 35 archives in `data/input`: the six arXiv samples (1406.2661v1, 1409.0473v7, 1801.00862v3, 2106.09685v2, 2610.35037v1, 2610.35187v1), the test variant `1406.2661v1_authorheads` and 28 simulation papers built by `scripts/sim_build.py` (a probe injected into a real paper, see the Manual, "Simulation papers"). All 35 are **ACCEPTED**. (`1406.2661v1_simnum` was QUARANTINED for a while only because the arXiv API timed out when its `sources` stage first ran, so its XML had no publication date; a `--from sources` rerun with network access, $0, fixed it on 27 Dec 2026.) Every stored run has all 46 fidelity checks, a `facts.json` and a `style.json`. The overview page shows 35 papers, 35 accepted, model cost $24.8814 (the sum of the 35 cumulative ledgers; the six arXiv samples account for $5.4552 of it).

### Fresh run from scratch, 1 Dec 2026 (the seven papers of the first release)

Every earlier output was moved to a backup folder outside the tool first (it no longer exists), so each paper's ledger started at $0 and nothing was replayed. The cost column is what one clean conversion cost on that day, before the digest sub-steps `facts`, `counters` and `style` existed; the ledgers have grown since. All seven papers were **ACCEPTED on the first try**: 35/35 fidelity checks, schema valid, 0 PMC errors, 0 integrity errors, no admitted macro left in the text.

| paper | model calls | cost (ledger) |
|---|---|---|
| 1406.2661v1 | 7 | $0.1621 |
| 1406.2661v1_authorheads | 8 (1 rejected) | $0.2060 |
| 1409.0473v7 | 9 (2 rejected) | $0.3717 |
| 1801.00862v3 | 13 (1 rejected) | $0.3967 |
| 2106.09685v2 | 27 (2 rejected); `latex_digest` 7 requests (6 accepted, 1 rejected then accepted on attempt 2), $0.8513, no fix round | $1.3730 |
| 2610.35037v1 | 12 (3 rejected) | $0.1833 |
| 2610.35187v1 | 14 (2 rejected) | $0.1529 |
| **total** | **90** | **$2.8457** |

The seven ran in parallel; Crossref then refused 14 DOI lookups even after the retries, and a $0 `--from doi --no-model` rerun, one paper at a time, recovered all of them (the `doi` stage was removed on 14 Dec 2026, see below). Compared with the moved outputs no paper is worse (2610.35187v1 is byte-identical; the others differ only in some reference-field wording, same reference count). The Manual (`Manual/MANUAL.html`, chapter 1 and the appendix) has the details.

## Project layout

```text
latex-jats/
  README.md  requirements.txt
  Manual/          MANUAL.html (the full manual) + assets/ (its screenshots)
  Issues/          one file per known gap the tool does not cover yet (Issues_README.md there is the index)
  prompts/<stage>/*.md   the model prompts
  scripts/         pipeline.py + one script per stage, config.json, prices.json
    src/           shared code (walker, checks, ledger, xmlpretty, ...)
    tests/         the test suite (tests/fixtures/: small source copies some tests need)
    vendor/        JATS DTD/XSD, PMC Style Checker, MathJax, pdf.js (filled by setup.py)
  data/
    input/<id>.tar.gz + <id>.pdf   arXiv sources
    output/<id>/   everything the pipeline writes for a paper (below)
    19_overview/   overview page
    output/run_history.jsonl   all runs (also per paper under output/<id>/)
    spend/<run id>/  spend report of paid calls (spend/<date>/ without LATEX_JATS_RUN_ID), created on the run's first model call; holds start and done lines
```

Backups and scratch folders live outside the project folder, never inside it. (The only backup made on 27 Dec 2026, `data/output_before_phase6/`, was deleted by the owner on 28 Dec 2026.)

## Output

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

**Stage `doi` removed (14 Dec 2026).** There is no Crossref lookup any more: a reference carries a DOI only when the paper's own source prints it (a `doi` field in the `.bib`, a DOI or doi.org URL in a `\bibitem` / `.bbl`), and the article's published DOI comes from arXiv's metadata (`01_sources/arxiv_meta.json`); those still become `<pub-id pub-id-type="doi">` / links as before. The `crossref` block of `config.json` and the `--require-journal` / `--no-require-journal` flags are gone. The later folders moved up by one (`08_normalize` … `19_preview` became `07_normalize` … `18_preview`, `data/20_overview` became `data/19_overview`). An existing output folder is renamed on first use (`src/common.py` `LEGACY_DIRS`: every stage folder of the paper at once, from the layout before 14 Dec 2026 or the one before 29 Oct 2026; a folder whose new name already exists is left alone). An old `07_doi/` (or `05b_doi/`) folder in an existing output is **not** deleted (it is your data): nothing reads it any more, delete it yourself if you like.

Every XML file a stage writes (`09_body/body.xml`, `10_links/body.xml`, the article XML in `11_assemble`, `12_validate`, `15_package` and `<paper_id>.xml`) is indented for reading (`scripts/src/xmlpretty.py`); whitespace is added only between children of element-only content, never inside text, MathML, `<tex-math>` or `<preformat>`.

Run history survives call-log clearing: at the end of every run (also a stopped
one) the pipeline appends to `data/output/<id>/run_history.jsonl` and
`data/output/run_history.jsonl` the cost of the calls made during that run (logs dated
at or after its start), so cached stages are not counted again.

## Tests

Full suite (run from `scripts/`; the log also goes to your Desktop):

```bash
cd /Users/user/work/WORK_SCRIPTS/latex-jats/scripts && python3 -B -m pytest tests -q -p no:cacheprovider 2>&1 | tee ~/Desktop/pytest_full.log
```

Full suite with the four opt-in groups on (no skips; Docker must be running; the CHK-11 corpus is any folder of earlier outputs, here the checkout's own `data/output`):

```bash
cd /Users/user/work/WORK_SCRIPTS/latex-jats/scripts && LATEX_JATS_PDF_TESTS=1 LATEX_JATS_FIND_TESTS=1 LATEX_JATS_DOCKER_TESTS=1 LATEX_JATS_CHK11_CORPUS=/Users/user/work/WORK_SCRIPTS/latex-jats/data/output python3 -B -m pytest tests -q -p no:cacheprovider 2>&1 | tee ~/Desktop/pytest_full.log
```

Latest full result (29 Dec 2026, the 35 papers of `data/output` present, opt-in groups off): `2813 passed, 41 skipped, 77 subtests passed in 419.42s` (0 failed; the 41 skips are the opt-in groups: 22 Docker, 14 PDF, 4 find bar, 1 CHK-11 corpus). `pytest --collect-only` collects 2,854 tests in 209 test files. Earlier results, kept as history: 24 Dec 2026 `2739 passed, 40 skipped`; 10 Dec 2026 `1607 passed, 19 skipped`; 1 Dec 2026 `1196 passed, 17 skipped, 43 subtests passed in 413.79s`; 23 Nov 2026 (no skips, six papers) `1016 passed, 114 subtests passed in 476.37s`, with the mutation harness at 306 of 306 (20 kinds).

One file, e.g. while working on one stage:

```bash
cd /Users/user/work/WORK_SCRIPTS/latex-jats/scripts && python3 -B -m pytest tests/test_xml_pretty.py -q -p no:cacheprovider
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
cd /Users/user/work/WORK_SCRIPTS/latex-jats/scripts && LATEX_JATS_MUTATIONS_FULL=1 python3 -B -m pytest tests/test_mutations.py -q -p no:cacheprovider
```

Full matrix of 27 Dec 2026 (35 papers): 13 other tests passed, 60 of 61 kinds 100%, and one apparent miss (`environment-printed word removed` on `_envs`: the mutation removed a word the XML holds twice because an excused duplicate repeats it, which is not a loss); the mutation was corrected (it now skips a word the XML holds more often than the source) and the kind still applies to two cases, both caught. The full matrix was run again after the fix: 14 tests passed, 4,081 cases, all 61 kinds 100% (67 minutes). With the quick default the whole suite takes about 7.5 minutes.
No model call, no network, no cost. Nothing outside the project is read (except the CHK-11 corpus folder when that variable is set), and nothing is written to `data/`:
tests work in temporary folders (the mutation harness copies the papers into one and removes it at the end).

Four groups of tests are opt-in and show as skipped unless their variable is set: `LATEX_JATS_DOCKER_TESTS=1` (TeX compiled in the Docker image: class_maketitle, continued_panels, table_panels incl. the preview-PDF panel tables, drawings_nested, page_layout, appendix_floats, drawing_lean, drawing_tolerance, drawing_wrappers, local_drawing_rows, tex_docker), `LATEX_JATS_PDF_TESTS=1` (pandoc/LuaLaTeX `--pdf` and stage-18 PDF tests), `LATEX_JATS_FIND_TESTS=1` (Chrome find-bar tests), `LATEX_JATS_CHK11_CORPUS=<dir of outputs>` (CHK-11 over a folder of old outputs). A clean run is `0 failed`. Named skips (printed at the end via `-rsfE`) are allowed when an optional tool or a paper is missing from this checkout, for example `pdftotext not installed`, `pandoc not installed`, `no pdflatex`, `Style Checker not vendored; run scripts/setup.py`, or `nips14submit_e.sty not in the 1406 output`. `MISS <mutation> <paper> s<seed>: ...` means that mutation was not caught. `SKIP <mutation>: no applicable cases` means the mutation could not be applied to the papers present.

Optional: `pymupdf` (PDF outline comparison in `src/pdf_outline.py`, informational). Not required by `setup.py --check`.

Scratch copies should set both `LATEX_JATS_OUTPUT` and `LATEX_JATS_OVERVIEW`. `run_history.jsonl` follows `LATEX_JATS_OUTPUT`; a remaining leak is `data/19_overview` when `LATEX_JATS_OVERVIEW` is unset.

## Prompts

`prompts/<stage>/*.md`, joined in name order (`core.md` first). Every call log
keeps the exact prompt files it used. `python3 -B scripts/src/prompting.py`
lists them.

## Rules of the code

- The model labels and decides; code writes the XML and checks every reply.
- Text that leaves the pipeline is either source text or a recorded decision.
- Never edit generated output by hand as a fix: fix the stage or prompt and
  rerun from that stage.
