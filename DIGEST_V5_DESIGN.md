# latex_digest v5 — design (approved direction 2026-12-14)

Goal: the model decides what LaTeX *means*; code measures, verifies and assembles. Hard-coded name tables
(CITE_COMMANDS, REF_COMMANDS, FRONT_COMMANDS, env-kind sets, LAYOUT, numbering regexes) stop being the decision
and become cross-checks. See REVIEW_2026-12-14.md §3–§5 for the evidence.

## Closing state, 27 December 2026

Every phase below is built, proved by paid runs and stored. The "status" sections that say "code done, no paid call made" are the status of their
date (16 and 22 Dec) and are kept as history; what followed is in REVIEW_2026-12-14.md ("Closing state, 27 December 2026"). In short:
- Pipeline: `latex_digest` → `facts` → `drawings` (no model) → `counters` → `style` → `structure` → …; 12 model steps; 46 fidelity checks.
- `data/output` holds 35 papers (six arXiv samples, `_authorheads`, 28 simulation papers), all with `facts.json` (re-asked once on 27 Dec with the
  `setup_args` prompt: 34 papers, $4.57) and `style.json`; all 35 ACCEPTED (`1406.2661v1_simnum` first stored a pub-date error from an arXiv metadata timeout; a $0 `--from sources` rerun fixed it).
- Nothing from the 22 December open list is open. Deliberate limits, not defects: multi-word algorithm2e forms (`\SetKwIF`, ...), `procedure` / `function`
  environments, algorithm2e language options and `pspicture` (needs pstricks) stay loud or LaTeX.
- Tests on 27 Dec 2026: 2,841 collected in 208 files; full run 2,801 passed, 40 skipped (the four opt-in groups), 0 failed.

## 0. Rules every new fact follows

1. **Completeness comes from code.** The token census (every body command and environment, after blanking
   definition sites and verbatim) already exists in `latex_digest.body_names`. Every census name must get
   exactly one `roles` row. A missing or duplicate row is a hard problem and comes back in a fix round.
2. **Every fact carries a witness code can check**: a verbatim `source` (from the paper or a local file), or
   `origin: package|class|latex-kernel` with the package really loaded, or a class-knowledge reason (stored with a
   warning, PDF is the evidence).
3. **Code cross-checks.** Where code has an independent reading (an argument that is a bib key, a `\label` key,
   an archive file; a probe expansion; the PDF text), a contradiction is a hard problem.
4. **Old tables become fallback + witness.** With a v4 digest (no facts) stages behave as today and log
   `facts: none (v4 digest)`. With v5, a table/model disagreement is written to the integrity report; the
   model's verified answer wins.
5. **No silent default.** A stage that needs a fact the digest marked `unknown` defers to its own model call
   or the PDF check; it never falls back to a guessed default.

## 1. Phase 2 — consume what is already paid for ($0, no schema change)

| Already returned | New consumer |
|---|---|
| `other_definitions` with `form` in `\newfloat`, `\DeclareFloatingEnvironment`, `\DeclareCaptionType` | float env names + own counter (float_counters, jats_walk `_scope_kind`, integrity) |
| `form` in `\lstnewenvironment`, `\DefineVerbatimEnvironment`, `\newminted`, `\newtcblisting` | verbatim env names (texutil VERB_ENV_NAMES, normalize, source_check) |
| `form` = `\newlist` (enumitem) | list env names (latexfix LIST_ENVS) |
| `form` = `\newif`, `\newtoggle` | conditional names (drop_dead_code input; values come in phase 4) |
| `non_heading_commands` reason `generated_list` | structure OTHER_MARKERS / layout generated lists |
| `theorems[].within` any counter | jats_walk theorem numbering (not only section/chapter) |
| `unresolved` | flag/gate the stages that touch those names (status note, body_raw payload) |
| macro `meaning` | body_raw payload for raw nodes that use the macro |

`form` is model text, so code checks that `\<form>` occurs in the verbatim `source` before using it.

### Phase 2 status (2026-12-16, code done, $0, no schema change)

`scripts/src/digest_forms.py` reads the rows (verified: `\<form>` and every name occur in the row's verbatim `source`,
names match `[A-Za-z@]+\*?`, values come from parsing the source, never from the model's summary text) and the consumers use it:

| Fact | Consumer |
|---|---|
| `\newlist` | `latexfix.item_labels(text, custom_lists)`: the env is renamed to its base list in normalize (pandoc reads a real list) |
| `lstnewenvironment`, `DefineVerbatimEnvironment`, `newminted`, `newtcblisting` | `texutil` per-process registry (`set_extra_verbatim_envs`, set once per stage by `digest_forms.register_for_paper`): `strip_comments`, `mask_verbatim`, `collect_macros`, normalize leftover check. **Not** the `sources` stage: it flattens (and strips comments) before the digest exists, so a `%` inside a custom code env is still lost there |
| `DeclareFloatingEnvironment`, `newfloat`, `DeclareCaptionType` | `float_counters.source_counters(flat, custom)` (own counter), `links.split_custom_floats` (own label "Supplementary Figure 1", out of the figure counter, xrefs and hand-typed mentions), integrity float regexes + label-word excuse, fidelity `figures`. `within` set on such a counter: not numbered (`custom_unsure`), no label |
| `theorems[].within` | `jats_walk`: any heading level (section..subparagraph) or another theorem counter; any other counter is a walker problem |
| `non_heading_commands` `generated_list` | `layout.layout_only` registry + `structure.other_markers`; accepted only when the source mentions a list generator (N4) |
| `unresolved` | `16_status/status.json` `notes` (information, no verdict) |
| macro `meaning` | `body_raw` payload line `MACRO \x (digest's note, a hint only)` for raw nodes that use the macro |

## 2. Phase 3 — new `facts` call (schema v5)

A separate call (`item = "facts"`), same base payload as call A (whole paper + local files + census), schema
`DigestFacts`. Reasons: call A already truncates on big papers (2106 needed 7 calls); facts can be re-asked
alone (a v4 digest upgrades with one call, not a full re-run); fix rounds stay small.

```text
DigestFacts
  roles: [RoleRow]                one per census name (command or environment)
  counters: [CounterRow]          phase 4
  conditionals: [ConditionalRow]  phase 4
  cite_style: CiteStyle | null    phase 5
  ref_names: [RefName]            phase 5
  printed_text: [PrintedText]     phase 5

RoleRow
  name, what: command|environment
  role: one of
    text            ordinary content (prints its arguments as text)          – default bulk
    math            math-mode command or environment content
    formatting      font/size/spacing; prints its argument(s) unchanged
    no_print        prints nothing (\label-like, \vspace, \phantomsection, setup)
    citation        cite_form: paren|text|author|year|number|nocite|other; key_arg (1-based)
    reference       ref_form: plain|page|name|auto|cref|Cref|sub|range; label_arg
    front           part: title|subtitle|author|affiliation|address|email|orcid|thanks|abstract|keywords|
                    date|msc|pacs|running_head|funding|other; content_arg
    back_block      part: ack|funding|data|code|coi|contrib|other
    float           float_kind: figure|table|algorithm|listing|scheme|chart|other; counter; printed_name
    subfloat        parent float_kind; counter
    caption         \caption-like; content_arg
    theorem         (already in theorems; role row only points there)
    proof
    math_display    numbering: whole|rows|none
    verbatim
    list            base: itemize|enumerate|description; label_format (e.g. "(\roman*)")
    graphic         file_arg
    drawing         tikz/xy/pstricks/quantikz… picture
    bibliography
    generated_list  toc/lof/lot/index/nomenclature/todos
    heading         (already in heading_commands)
    fixed_text      text: the words it prints (e.g. \etal → "et al.")
    other           note (≤200 chars)
  origin: local|package|class|latex-kernel ; package (as loaded)
```

Code checks for `roles`:
- every census name exactly once; `local` names are defined in the archive, `package/class` names are loaded
  (same rules as `external_names` today);
- `citation`: in ≥1 call the `key_arg` group holds keys that exist in the .bib/.bbl/thebibliography;
  conversely, a command whose argument is a bib key in every call but whose role is not `citation` is a problem;
- `reference`: the `label_arg` group is a `\label` key (or a list/range of them);
- `graphic`: `file_arg` resolves to an archive file (with TeX extension search);
- `float`/`subfloat`/`proof`/`verbatim`/`list`: environment names only; `float` with own counter must match a
  `\newfloat`/`\DeclareFloatingEnvironment` row or a loaded package;
- `front` content_arg / `caption` content_arg within nargs;
- `fixed_text`: the text appears in the expansion (local) or in the PDF text (package).

Consumers: one helper `src/facts.py` (`names_with(role, **fields)`, `role_of(name)`, `facts_or_fallback`)
replaces direct use of CITE_COMMANDS, REF_COMMANDS, FRONT_COMMANDS, VERB_ENV_NAMES, LIST_ENVS, MATH_ENVS,
float sets, GRAPHIC_CMD, LAYOUT, NON_TEXT_ARG_COMMANDS in normalize, references, front, body, jats_walk,
latexfix, integrity, fidelity. front.py sends every `front` command to the front model (complete input).

### Phase 3 v1 status (2026-12-16, code done, no paid call made)

`scripts/digest_facts.py` (pipeline sub-step `facts`, right after `latex_digest`, output `03_latex_digest/facts.json`),
prompt `prompts/latex_digest/facts/core.md` (a sub-folder, so call A's prompt text and its logged replays are untouched),
`src/facts.py` (registry + accessors, registered by `digest_forms.register_for_paper`).

- Schema: `RoleRow` (name, what, role, origin, package, cite_form/key_arg, ref_form/label_arg, part/content_arg,
  float_kind/parent/counter/printed_name, numbering, base, file_arg, text, note), `DigestFacts{roles}`. `counters`,
  `conditionals`, `cite_style`, `ref_names`, `printed_text` stay phase 4/5.
- Asked: every command called outside math in the body AND at the top level of the preamble (front matter is written
  there: `\emailAdd`, `\abstract`), every environment of the body, minus the digest's heading/non-heading commands and
  theorem environments; per name the call count, two example calls, and the local definition. One call per 120 names.
- Checks: every name once, none else; origin local/package/class against definitions and loaded packages; citation
  `key_arg` group = bibliography keys in >= 1 call (converse: advice only); reference `label_arg` = `\label` keys;
  front/caption `content_arg` and graphic `file_arg` within the calls (graphic file resolves); float/proof/verbatim/list
  environments only; fixed_text in the local definition. Fix rounds = `ask()` attempts (3, thinking escalates as
  configured); a row still failing is dropped (`dropped`), its consumer keeps the static tables.
- Consumers (static tables stay, model rows only add; `facts: <name> model=<role> static=<role>` on disagreement):
  `normalize` (CITE/REF/FRONT_ARG regexes; a model cite/ref command renders as the standard command its `cite_form` /
  `ref_form` stands for), `references`, `inventory` (rebuilt by the facts stage when cite commands were added),
  `integrity.source_xref_targets`, `front` (every `front` command to the front model, read up to its `content_arg`),
  `stymacros` (deny names with a model role), `texutil.tex_text` (cite keys/ref labels are not words),
  `jats_walk._scope_kind` (float kind). Only `key_arg == 1` / `label_arg == 1` commands are merged into the regexes;
  other positions are stored and verified, not yet read.
- Roles consumed (2026-12-22, code done, $0, no schema change). Rule for every row below: a verified role only ADDS or
  REFINES; the static table is the fallback and stays first; a disagreement is one `facts: ...` line and code wins when
  it counts MORE content; `unknown` defers. A row is read only for a name the archive does NOT define (origin package,
  class or latex-kernel, minus `digest_forms.CORE_ENVS`): a name the archive defines is read from its definition by
  code (typeset, normalize, digest_forms), so a mislabelled row can never make text vanish. Dropping source words
  (`no_print`, `fixed_text`) additionally needs proof from the paper's own PDF (`pdftotext -raw`, the words in order).

| Role | Consumer (accessor in `src/facts.py`) | Notes |
|---|---|---|
| `math_display` | `texutil.math_envs` / `is_display_env` / `_math` (numbering whole / rows / none from the row), `jats_walk._scope_kind` (label kind `disp-formula`) via `display_math_envs()` | IEEEeqnarray, empheq; a row without `numbering` invents no number |
| `back_block` | `front.ack_env_re` / `ack_runin_re` / `ack_end_re`, `integrity._cut_ack_spans` via `back_block_names()`; a LOCAL env: `src/ackblocks.py` (below) | parts `ack` and `funding` (funding extraction, order cut). Package/class names: read as before. A block the ARCHIVE defines (simgraph `thanksblock`, `_envs` `fundingnote`) is read only after code verified it (`ackblocks.verified_envs`: defined in the paper, called outside other environments, words in its body, first and last five of them in order in the paper's PDF; otherwise one `facts: ... not used as an acknowledgements block (why)` line) AND `front` has read it (front.json `ack_blocks`, written only by a `front` run that sees the block: one paid call, item a1). Then every reader agrees: `front` asks the model about its words (funding), `normalize` wraps each top-level call in `\begin{jatsack}..\end{jatsack}` before expanding environments, the walker writes it as a title-less `<ack specific-use="environment">` in `<back>` (words exactly once, not in the body), `structure` lists it as a marker, and the order check (`typeset.printed_flat(ack_blocks=True)` + `integrity._cut_ack_spans`) cuts it from the main stream and compares it with `<ack>` as its own segment. Headings checks skip that `<ack>` (it has no heading). Other parts: no downstream decision (data/COI statements stay body text) |
| `generated_list` | `layout.generated_list_calls`, `digest_forms.register_for_paper`, `structure.other_markers`, `pdf_words.split_generated` via `generated_list_commands()` | a stretch of PDF words that only repeats XML words is set aside as `generated_list_copies` only when the source calls a generated list |
| `fixed_text` | `texutil.render_fixed_text` / `render_logos`, `body.printed_words`, `integrity.s3_tex_logos` via `fixed_texts()` | package commands only; accepted only when the words are in the PDF in order, else one `facts: ... not used` line |
| `verbatim` | `texutil` extra-verbatim registry via `verbatim_envs()` (`digest_forms.register_for_paper`) | content is code, kept as typed |
| `bibliography` | `texutil.find_bibliography` / `bibliography_env_names`, `normalize.bibliography_span`, `references`, `inventory`, `typeset`, `front` (ends an ack block) via `bibliography_envs()` | a model env must contain `\bibitem` (`verified_bibliography_span`): a mislabelled `center` is never cut. Closes the wrapper gap (`bib_entries == []`) |
| `list` | `latexfix.verified_model_lists` -> `item_labels` via `list_envs()` | every `\begin{env}` must be followed by optional `[..]`, optional `\label`, then `\item`; an env with its own arguments (`tasks`) is declined |
| `proof` | `latexfix.rename_model_proofs` via `proof_envs()` | renamed to `proof` (IEEEproof) |
| `no_print` | `texutil.tex_text` via `unprinted_arg_commands()` | package commands only; first argument dropped from the word bag only when no call's argument words appear in the PDF |
| `caption`, `drawing`, `subfloat`, other `back_block` parts (not ack/funding) | raw-node hint: `facts.role_hint_lines` in the `body_raw` payload (`body.decide_raw`) | only for package/class names no static table knows, so papers without such names get no extra line. `caption`: no rename, because `float_counters` / `links` read the written `\caption`. `subfloat`: counters are already consumed in phase 4. `drawing`: also compiled by the second drawings pass (below); the hint stays for the name the pass could not use |
| `float`, `citation`, `reference`, `front`, `graphic`, `theorem` | phase 3 / phase 4 consumers listed above | unchanged |
| `math` | none | inline vs display is ambiguous per call; commands are covered by `ensuremath` and typeset expansion, environments by `math_display` |
| `formatting`, `text`, `other` | none | no decision: typeset already reads the definition (`model=formatting but its definition prints content`: code wins) |

  Tests: `tests/test_facts_math_display.py`, `tests/test_facts_roles.py` (stubbed rows, offline, one group per
  consumer: no row = static object returned unchanged; a mislabelled row changes nothing). Simulation papers for the
  cases no real paper has: `1406.2661v1_envs`, `1406.2661v1_subfig` (section 6; both have stored paid runs since 22 Dec).

## 3. Phase 4 — counters and conditionals

```text
CounterRow
  counter                     equation|figure|table|footnote|subfigure|subtable|<theorem counter>|<float>
  region: body|appendix|title (footnotes in \maketitle)
  format                      LaTeX text of \the<counter> in that region, e.g. "\thesection.\arabic{figure}",
                              "S\arabic{equation}", "\fnsymbol{footnote}", "(\alph{subfigure})" as printed in a label
  reset_by: [counter]         from \numberwithin, \counterwithin, \@addtoreset, \newtheorem[..], class rules
  source | origin class-knowledge + package + reason

ConditionalRow
  name                        ifanon, ifCLASSOPTIONcompsoc, toggle name, comment-env name
  kind: newif|class_option|toggle|comment_env|ifdefined|other
  value: true|false|unknown   at \begin{document} (and per-site if it changes)
  source                      the setting site(s), verbatim; class_option: the \documentclass line
```

Code checks: `source` verbatim; `format` probe-expanded with sample counter values gives a well-formed label;
the generated labels are compared with PDF labels where the PDF check exists (equations, floats, footnotes).
`unknown` → the stage defers (links model / PDF), never a default. Conditionals with a known value feed one
shared `live_text()` used by structure, front, normalize and the float counters, so every stage sees the same
typeset branch (fixes IEEEtran duplicated text).

Replaces: normalize `set_format`, float_counters `thefloat_plan`/`subfloat_style`/footnote plan regexes,
jats_walk theorem `\the<thm>` forms, links `within_section_numbers`.

### Phase 4 status (2026-12-16, code done, no paid call made)

`scripts/digest_counters.py` (pipeline sub-step `counters`, right after `facts`, output `03_latex_digest/counters.json`),
prompt `prompts/latex_digest/counters/core.md` (a sub-folder, call A and `facts` prompts untouched), `src/counters.py`
(registry, the shared format expander, consumers' accessors), `src/conditionals.py` (branch resolution). One call
covers counters and conditionals; 80 candidates per call; fix rounds are `ask()` attempts (3), `--update`,
`--no-model` and `--estimate` as for `facts`. Thinking level: `thinking.per_call.counters` (`medium`).

| Piece | State |
|---|---|
| Candidates measured from the source | counters: equation/figure/table/footnote when used, subfigure/subtable when used, every counter an event names, the digest's theorem and float counters; conditionals: `\newif` flags used by an `\if`, `\iftoggle` names, comment environments, `\ifdefined\x`, `\ifCLASSOPTION..`-style flags |
| Code measures what it can | `\renewcommand\the<c>`, `\numberwithin`/`\counterwithin`/`\counterwithout`, `\@addtoreset`, `\newcounter[..]`, `\newtheorem[..]..[..]`, `\captionsetup labelformat`; `\appendix` splits body/appendix; a setting inside a group or definition is `unmeasurable` (the model must give a verbatim source or class/package knowledge); conditional value read from `\newif` + `\<x>true/false` |
| Checks | every candidate exactly once (missing / duplicate / extra = hard problem), `source` verbatim in `main_flat.tex` or an archive file, a conditional `value` that contradicts code's reading is rejected (`unknown` is always accepted), `format` probe-expanded at counter 3 and 4 (well-formed and changing), `reset_by` names counters that exist, a measured format/reset must be stated as the source has it, a different format needs a verbatim source or class/package origin with a reason |
| Consumer: `live_text()` | `texutil.live_text` (= `drop_dead_code`, which every stage already reads through) resolves model-known `\if<flag>` / `\iftoggle` / `\ifdefined` / comment environments to the typeset branch; `headings.dead_positions` follows; byte-identical with no digest conditionals; `unknown` keeps both branches and writes a status note |
| Consumer: equation numbers | `normalize.Tokens.use_counters` renders the verified `equation` row (`S\arabic{equation}`, appendix `A.\arabic{equation}`, `\thesection` mixes) from the tracked heading labels; a row it cannot render keeps today's reading; adds a reset the source does not show, never removes one |
| Consumer: floats | `float_counters.thefloat_plan` (also `links.within_section_numbers`) takes the model plan when code read `default`/`unknown`/different; equal readings keep the static value (byte-identity); `subfloat_style` takes a verified `subfigure`/`subtable` row incl. `labelformat=simple` (`bare:alph`); `footnote_label_plan` takes the verified `footnote` title/body rows when the class file cannot be read or disagrees |
| Consumer: theorems | `jats_walk` `\the<thm>` format the walker cannot read is taken from the verified row only when it is exactly the format the model verified; number style (`\Roman{lemma}`) from the row |
| Not switched | (first Phase 4: all switched in the follow-up below, except the cases listed there) |
| unknown / unverifiable | today's behaviour is kept AND `status.json` `notes` say so (`counters: ...`); `counters: <what> model=<x> static=<y>` is printed once per disagreement |
| Missing or stale `counters.json` | exactly today (v4 digest, changed digest hash, changed `main_flat.tex` are ignored with one log line, never guessed) |

Tests: `scripts/tests/test_digest_counters.py` (82 tests, offline, stubbed model); full suite on copies of the outputs:
1829 passed, 23 skipped (Docker/PDF/Chrome switches), 0 failed. $0 proof on the two simulation papers
(`1406.2661v1_simnum`, `1406.2661v1_simfacts`, hand-written replies run through `verify()`): equations print `S1..`,
the `\ifsimlong` dead heading is gone, `printed` and `pdf_heading_recall` pass; what still fails there is outside
this phase (heading-wrapper words, subfigure caption order, preamble e-mail text in the authors check, PMC pub-date).
The seven real papers rerun at `--no-model` to byte-identical final XML with no `counters.json` and with a benign one.

Known consequence: a conditional with a known value changes the live heading set, so a stored `structure.json` no
longer matches (`refresh_offsets` finds a different heading list) and `structure` asks again; run `structure --update`
once after `counters` for such a paper. The stage also rebuilds `02_inventory` ($0) when the conditional values
differ from the ones the inventory was built with (`counters_conditionals` in `source_inventory.json`).

### Phase 4 follow-up status (2026-12-16, code done, no paid call made)

The cases the first Phase 4 left unswitched. Same rule: a verified row adds to the static reading, `unknown` defers.

| Case | State |
|---|---|
| Floats printed differently in the appendix | `counters.float_plans(kind)` = `{body: plan, appendix: plan}` from the two verified rows (`region: body|appendix`); `float_counters.thefloat_plans` reads each region from the source too (`_thefloat_plan_source(.., region)`: body ignores settings after `\appendix`, appendix counts only the floats after it as "first float") and logs a disagreement, the row wins; `source_counters` records `figure_regions`/`table_regions` (group-depth-0 `\appendix` or `\begin{appendices}`); `links.region_float_numbers` numbers each float by its region's plan (source counter for `prefix`/`arabic`, enclosing heading label for section/chapter plans). XML and source must agree on which floats sit in an `<app>`, counts must match one to one, a region plan of `unknown` (or a style/reset code does not follow) defers the kind to the links model; `links.json` `float_numbering.appendix_prints_differently` says who decided. The "print differently in the appendix" status note appears only for an unlinkable region |
| Float counter reset by `chapter` | a verified row `\thechapter.\arabic{figure}` (reset by chapter, from `\counterwithin` or class knowledge: book/report) becomes plan `('chapter', 'thechapter'\|'arabic', reset)`; applied only when `structure.json` says the top-level numbered headings are `\chapter` (`links.top_level_command`), and a section plan is no longer applied to such a paper (its `\thesection` is chapter.section). The static reader still answers `unknown` for chapter (the row is what adds it). **Reset by part / subsection / a custom counter, a prefix that is not a heading or a literal: stays `unknown`**, `status.json` notes say `counters: figure numbers print as ...; the links model decides`. Not proven on a real book (none of the 7 papers has chapters): synthetic XML + hand-written rows only |
| Equation formats with chapter / part | `normalize.Tokens` follows heading labels by the heading token's `command` (new field on HEAD tokens), so `\thechapter`, `\thepart` and a book's own `\thesection` render; `reset_by` chapter/part from a verified row resets the equation counter at that heading (adds a reset, never removes one). `\arabic{chapter}` (the VALUE of a chapter counter) is not tracked: today's reading, logged. Without counters rows nothing changes |
| `\theH<counter>` | an event of its own (`theH`), never a candidate, never a format, never a source witness: a `format` using it, or a `source` line setting it, is a hard problem; `expand_format` names it; the payload says "hyperref sets \theHfigure: the anchor NAME, ignore it"; the prompt says so. A counter the paper really declares with such a name (`\newcounter{Hypothesis}`) is a counter |
| `\ContinuedFloat` | with `caption`/`subcaption` loaded and the plain form: the caption does NOT step the float counter and prints the previous float's number (checked against `caption.sty` 2025 and a local pdflatex compile: no "(continued)" text unless the document sets one); `source_counters.figure_continued/table_continued`, links repeats the number (a reset-per-section plan only inside the same section). **Panel letters (2026-12-16 follow-up)**: the panel counter does not restart either (pdflatex in `latex-jats-tex:1`, floats of two panels each: (a)(b), then the continued float (c)(d), a chain goes on (e)(f), the next float that is not continued is (a)(b) again). `float_counters.continuation(flat)` says per kind how many floats hold it and why it cannot be followed (starred form, no caption package, a `\ContinuedFloat` outside a figure/table environment, `\ContinuedFloat` after a panel of its float, a panel after the float's own `\caption`: the compile showed that layout restarts the letters); `subfloat_style` is then the ordinary style (verified `sub<kind>` row / `\thesubfigure`; a row whose `reset_by` is not the float counter makes it `unknown`) and `subfloat_continues(flat, kind)` is true. Walker: `Context.subfig_continue`, `Walker.panel_run` (a float resets it unless its own content holds the raw `\ContinuedFloat`). Integrity source reader: `_panel_chain_starts` (per source unit, panels already stepped per kind; only the first unit of a split float environment is a new float) feeds `_source_subfloat_labels(.., start)`; the XML readers count nothing and needed no change. What is not read keeps `unknown` and the `status.json` note says why (`floats: \ContinuedFloat xN ...`) |
| `\DeclareCaptionSubType` | of another type (algorithm, listing) no longer blanks figure/table panel letters; of figure/table itself: the verified `sub<kind>` row or `unknown` + note |

Tests: `scripts/tests/test_counters_followups.py` (59 tests; hand-written replies through `verify()`), `scripts/tests/test_continued_panels.py`
(continued panels, the panel-marker check, the unnumbered-float note; `LATEX_JATS_DOCKER_TESTS=1` also compiles the fixture and reads the letters back).

### Panel markers and unnumbered custom floats (2026-12-16, code done, $0)

| Item | State |
|---|---|
| `integrity.check_panel_markers` (fidelity check `panel_markers`, CHK-04b) | for each `<fig-group>`: every panel marker in document order (`<label>` that is a marker, or a caption paragraph that is a whole bracketed marker: the "(a)" a minipage figure keeps as the panel's caption, which `_xml_panel_labels` never read) must be the source's: the typed markers of the paired source float (`_source_panel_labels`; `_source_image_panel_markers` for a minipage/parbox that holds the image and the typed marker) or the caption package's letters in the verified style counted along the `\ContinuedFloat` chain. No source reading: the canonical run of one style and one bracket shape from the first letter (or the chain's), each marker typed in the source float. A panel with two markers fails. The arXiv PDF (`pdftotext`): a caption's first words (2 to 4, found once) preceded by a marker in the PDF text must have the XML's marker (or the XML must have one). Mutations `panel markers swapped / removed / duplicated` in `tests/test_mutations.py` must fail THIS check (`REQUIRED_CATCHER`). `pdf_labels.py` reads caption numbers only, not panel letters, so the PDF witness lives in the new check |
| Custom float with no number | `links.py` `unnumbered_custom_floats` -> `links.json float_numbering.unnumbered_custom_floats` {env: {label, counter, floats, why}}; `status.py` turns each into a `floats: custom float environment ... got no number` NOTE. Never a reason, the verdict is unchanged |


### Float-environment gaps status (2026-12-16, code done, no paid call made)

The document's own float types (digest `other_definitions`: `\newfloat`, `\DeclareFloatingEnvironment`,
`\DeclareCaptionType`; `digest_forms.float_envs`) had three open gaps.

| Gap | State |
|---|---|
| `within` on a custom counter | `float_counters.custom_float_plan(counter, within)` reads the declared option (`within=section|chapter` is `\the<within>.\arabic{counter}`, any other `within` is `unknown`) and the model's verified counter row of that counter (`counters.float_plan`, so a `\numberwithin{suppfigure}{section}` the declaration does not show, or a `S.\arabic{suppfigure}` prefix, is read): equal readings keep the static one, a difference is logged (`counters: suppfigure numbers model=.. static=..`) and the verified row wins, body/appendix rows that differ stay `unknown`. `links.custom_float_numbers` applies the plan the way figure/table plans are applied (`within_section_numbers` with the enclosing heading's printed label; `\thechapter` only for a chapter paper; the source counter for a prefix row), and only when the XML floats of the counter and its counted source captions agree one to one. Anything else gets no number (no label, no link) and `links.json` `float_numbering.custom_plans` says why. A plain counter is read from the source as before |
| Hand-typed mention of the float | `links.custom_mentions`: the declared name (`label`) typed in full or each word as the period-ended abbreviation that word gives (`Suppl.`/`Supp.` for `Supplementary`, `Fig.`/`Figs.`/`Figures` for `Figure`, at least 3 letters, a period; nothing from outside the name) followed by a number or a list of numbers. A number an existing float has becomes an `<xref>` to that float (`ref-type` `fig` or `table` by the float's element); one it has not stays text. The mention is claimed whole, so the built-in `Fig. 2` / `Table 2` scan never turns `Suppl. Fig. 2` into Figure 2 (it did before: a wrong link). A custom name equal to a built-in word (`Figure`, `Table`) is never linked by name. Not read: `Fig. S1`-style names no declared word gives, a name with no number |
| Short caption (fidelity `figures`) | `float_counters.match_caption` needs 3 words, so `\caption{Overview.}` was not matched: the float stayed in the figure list and took a Figure number (every later figure shifted) and `source_custom_captions` did not equal `custom_floats`. `float_counters.align_custom_captions` matches by place: the XML's captioned top-level floats against the source's figure/table/custom captions one to one in order, only when both lists have the same length and every XML caption long enough for the word match agrees with its place; else {} (the check keeps failing honestly). `links.json` marks such a float `matched_by: position`. The fidelity check is unchanged |

Proof: variant `1406.2661v1_simfloat` (`scripts/sim_build.py`; the PDF prints "Supplementary Figure 2.1" and "4.1"), a $0 rerun with a
hand-written digest row, a hand-written raw-node reply (through `body`'s own `check`) and a hand-written counters reply (through
`digest_counters.verify`): labels `Supplementary Figure 2.1` / `4.1`, the typed `Supplementary Fig. 2.1`, `Suppl. Fig. 4.1`,
`Supplementary Figures 2.1 and 4.1` linked, `Suppl. Fig. 2`, `Supplementary Fig. 1`, `Suppl. Fig. 9` left as text, regular Figure 1..3
unshifted, fidelity `figures` and `printed` pass. The model's own `latex_digest`/`facts`/`counters`/
`body` replies for this paper are stored since the paid run of `_simfloat`. Tests: `scripts/tests/test_custom_float_within.py`.

### Source view: macros and environments that print (2026-12-16, code done, $0, no schema change)

The simulation paper `1406.2661v1_simgraph` defines `\myfig{#1}{#2}` (an `\includegraphics`), `proofsketch` and
`thanksblock` (`\newenvironment`, printed words and `$\square$` in the begin/end code) and calls each once. The PDF and the
XML hold the image, "Proof sketch.", "Thanks." and the formula; the source-side readers read only the call sites, so
`words` (png, trans), `words_extras` (sketch, thanks), `formulas` (200 vs 201) and `graphics` (insert trans) failed.
`src/typeset.py` is the one place that reads the source as a typesetter prints it, and it uses normalize's own code:

| Piece | Rule |
|---|---|
| Expander | `texutil.expand_macros` / `expand_delim_macros` for commands, `texutil.expand_environments` / `env_is_simple` / `collect_environments` for `\newenvironment` (moved out of normalize and `latex_digest.code_environments`, which now call them), `normalize`'s table rules as `typeset.apply_digest_macros` (complex out, model rewrites in, `not_expanded` out), `latexfix.TEX_REGISTER_RE` for glue |
| What is expanded | code decides from the definition: a macro / simple environment whose code prints words, a formula, `\includegraphics`, a footnote, a caption, a citation, a float or an equation, closed over the ones that call each other; only where a call site is. `\textbf{#1}`, `\subsection{#1}`, a lone `\label{#1}` and `\hskip..plus..minus` print nothing new: left as written (identity: a paper without such macros reads byte for byte as before) |
| Never expanded | `\renew*` (restyles LaTeX), a macro holding a heading command (structure stage), names the digest set aside, `NAME_DENY`, names with a model role `citation` / `reference` / `front`, an environment with arguments or defining TeX (as normalize), verbatim, formulas (shielded: counted whole) |
| Definition sites | blanked before counting (a definition is never content); a macro defined and never called adds nothing |
| Consumers | `inventory.build` (words, formulas, graphics, captions, figures, footnotes, cites), `integrity.source_graphics`, the order stream, float units, table cell readers, numbered rows, xref counts, algorithms (`typeset.printed_flat`, cached per flat file / digest / facts) |
| Facts rows | add, never remove. `graphic` + `file_arg`: a witness only: for a definition `collect_macros` cannot read (`\NewDocumentCommand`) it counts when code finds `\includegraphics{..#k..}` in the paper's own definition and `k == file_arg`; a package/class command, a definition without `\includegraphics`, or another parameter is NOT counted and one `facts:` line says so (unknown defers; the model's say-so alone never adds an image). `no_print` / `formatting` / `text` never veto code's reading of the definition: a disagreement is one `facts:` line and code wins (counting content is the direction that cannot hide loss) |

Tests: `scripts/tests/test_typeset.py` (offline); mutations `environment-printed word removed`, `macro-only graphic removed`
in `scripts/tests/test_mutations.py` (apply to a paper whose source defines such a macro: simgraph).
`fixed_text` rows of package commands are read in `texutil.render_fixed_text` (PDF-proven, section 2); the typeset source view does not add them; custom floats / float counters (`links.py`, `float_counters.py`: another agent's) still read the written source.
Float counters were switched on 2026-12-22 (next section).

### Float readers, table panels, appendix floats (2026-12-22, code done, $0, no schema change)

Four gaps that the "Still open" list of `REVIEW_2026-12-14.md` section 12 named, closed with the same principle (verified model
rows decide when there are any; code verifies; the static reading stays the fallback; unknown defers).

| Gap | Change |
|---|---|
| Link numbering of paper-defined floats | `float_counters.float_source(flat)` = `drop_dead_code(strip_comments(flat))` read through `typeset.printed_flat(.., counters=True)`; used by `source_counters`, `continuation`, `subfloat_style`, `subfloat_notes`, `_thefloat_plan_source`. `counters=True` leaves counter printers alone (`\def\thefigure{S\arabic{figure}}`, `\renewcommand{\thesubfigure}`): they are the plans being read, not content. A paper without such macros reads byte for byte as before; if the typeset view raises, the written source is read and one stderr line says so. `footnote_label_plan` reads the same view (a footnote inside a float macro is counted) |
| `\cite{#1}`-only parameter | `texutil.unprinted_params(macro, cites=)` / `drop_unprinted_args`: with `keys=True` (the word readers) a parameter used only inside `\label \ref \cite..` keys is not printed text; the citation reader (`keys=False`) still sees the call as written. Optional `[pre][post]` notes of a cite stay words. A parameter that is also printed elsewhere still counts |
| Table-panel letters | `latexfix.table_panels` rewrites a `table` float holding `subtable` for pandoc only (`\begin{figure}[jatstable]` with `subfigure`; an empty `\caption{}` is added when the float has none, because pandoc lends a lone panel's caption to a float that has none). `Walker._table_group` writes `<table-wrap-group id=tabN><label/><caption/><table-wrap id=tabN-a><label>(a)</label>..`, letters from `subfloat_style(.., "table")`, the panel counter restarting per float and continuing across `\ContinuedFloat` when `subfloat_continues` says so. `links.py` numbers the group as ONE table and `\ref` to a panel reads "Table 1a"; `integrity` (`float_units`, `panel_markers`, source units that no longer split on a subtable caption), `fidelity` printed numbers, `pdf_labels`, `validate.FLOATS`, preview (`table_group`, one nav entry), `pdf_prepare._flatten_table_groups` read it like a `fig-group`. LaTeX behaviour proved in Docker (`test_table_panels.DockerProof`): `(a)(b)`, `(c)(d)` after `\ContinuedFloat`, `(a)(b)` in a new float, and the continued float keeps "Table 1" |
| Appendix floats | The walker already put appendix floats in the `<app>` (or a `<sec>` inside it) and links numbered each region by its verified plan; new: a verified row `S\arabic{figure}` is the plan `("prefix","S")` (literal prefix, no dot, no reset; with a reset it is `unknown`), a hand-typed "(A.1)" / "(S2)" links to the formula that carries exactly that label (`EQ_RE`), and fixtures for `\appendix`, `\begin{appendices}` and back matter followed by `\appendix` (`tests/fixtures/appendix_floats`). A static dotless `S\arabic{figure}` stays `unknown` without a verified row (deliberate: a model row or the links model decides) |

| Definitions with arguments (b1, b2, 2026-12-22) | `typeset` expands what pandoc cannot: `\newenvironment{e}[n][default]{begin #1}{end #1}` (the begin code's arguments are also visible in the end code, `{`+begin ... end+`}` stack-paired) and the xparse family `\NewDocumentCommand` / `\NewDocumentEnvironment` / `\DeclareDocumentCommand` / `\DeclareDocumentEnvironment` / `\ProvideDocumentCommand` / `\NewExpandableDocumentCommand` (specs `m`, `o`, `O{..}`, `s`, `d..`, `D..{..}`, `r..`, `R..{..}`, `+`, `!`; `-NoValue-` is decided after substitution for `\IfValueTF`, `\IfValueT`, `\IfValueF`, `\IfBooleanTF/T/F`, `\BooleanTrue/False`). Definition text is blanked at its span; a spec code does not read (`e`, `E`, `u`, `g`, `G`, embellishments) is left unexpanded and logged once (`typeset: NAME: xparse argument spec {..} is not read (left unexpanded)`): the model row decides, as before. Identity rule: a paper with no such definition reads byte for byte as before (`test_typeset_args`, `test_typeset`, `test_float_typeset_view`) |
| Package panels in a table (b4, b9) | `latexfix.table_panels` also reads `\subfloat[list][caption]{content}` (subfig), `\subcaptionbox[list]{caption}[w][ipos][pos]{content}` (subcaption) and a `\begin{minipage} .. \subcaption{..} .. \end{minipage}` of a table float as `subfigure` panels for pandoc, the caption's `\label` staying on the panel; `\subfloat{..}` / `\subcaptionbox*{..}` print no letter (the starred box's words stay as text). `integrity._captioned_panel_kinds` / `_source_panel_labels` / `_panel_chain_starts` take the float's own kind (a `\subfloat` in a `table` steps the table-panel counter, `\subcaption` of a minipage is a panel in a table). Typed `(a)` / `(b)` minipages with no `\subcaption` stay the paper's text (no group, `panel_markers` reads nothing and flags nothing, `test_table_panels.TypedPanelMarkers`). Docker proof: `(a)(b)` for `\subcaptionbox`, minipage `\subcaption`, `\subfloat` |
| Panel without a tabular (b8) | `Walker._table_group`: a picture-only panel is `<graphic>` children of its `<table-wrap>` (after the caption), words are the panel's `<table-wrap-foot>`, a panel with no letter, no caption and no content is not written (its labels name the group, ids stay a, b, c), so no `<table-wrap>` is empty (PMC rule) and none holds a `<p>` directly. Schema-validated in `test_table_panels.PanelWithoutTabular` |
| Appendix region end (b7) | `texutil.appendices_end` finds `\end{appendices}` for a `\begin{appendices}`; `source_counters.region_at`, `_thefloat_plan_source`, `digest_counters` (`Paper.app_end`, `apply_events`), `normalize.Tokens.track` (`in_appendix` back to False) and `structure.OTHER_MARKERS` read it; `float_counters.xml_order` puts body floats that follow the appendix before the appendix floats (the XML holds `<back>` after the body) when links compares them with the XML. pandoc keeps the whole `appendices` environment as one raw block: `latexfix.appendices_env` (used by `body.py`) strips the begin and turns the end into a marker the walker (`_AppendicesEnd`) reads: it closes the appendix sections and later sections are body again. `\appendix` alone is unchanged. `prompts/structure/core.md` does not yet say that `\end{appendices}` ends the appendix (next paid structure run) |
| Preview PDF anchors (b10) | `pdf_prepare._flatten_table_groups` / `_flatten_fig_groups` write one `LJHT:<panel id>` paragraph per panel before the folded float (never in a caption: `\hypertarget` in a moving argument breaks hyperref), a table panel's pictures as one paragraph before it, its footer words after the "(a) caption" paragraph. Known preview limit: pandoc keeps only the last `<table>` of a `<table-wrap>`, so the other panels' cells are missing in the preview PDF (the HTML preview shows them) |

Tests: `test_float_typeset_view.py`, `test_appendix_floats.py`, `test_table_panels.py`, `test_unprinted_args.py` (offline). New sims
(`sim_build.py`): `_simmyfig` (a `myfig` environment and a `\figbox` macro called twice) and `_simsubtab` (table panels, continued float); round 2: `_simxparse`, `_simsubbox`, `_simsubfl`, `_simappend` (see the list below).

## 4. Phase 5 — style and words

- `cite_style {mode: numeric|author_year|alpha|superscript|other, open, close, sep, aysep, source|package}` →
  citestyle.py (replaces .bst tables and presets).
- `ref_names [{counter, autoref, cref, Cref, source|package}]` → refnames.py (babel-aware).
- `printed_text [{name, text, source|package}]` → algorithmic keywords (`\algorithmicrequire` → "Input:"),
  `\abstractname`, `\refname`, `\figurename`, `\tablename`, `\proofname`.

### Phase 5 status (2026-12-22, code done, no paid call made)

`scripts/digest_style.py` (pipeline sub-step `style`, after `facts` and `counters`, output `03_latex_digest/style.json`), prompt
`prompts/latex_digest/style/core.md` (a sub-folder: `prompting.assemble("latex_digest")` globs `*.md`, so call A, `facts` and
`counters` prompts are untouched), `src/style.py` (registry, accessors, the PDF text helper). One call per paper (80 candidates per
call), item `style`, fix rounds are `ask()` attempts (3), `--update`, `--no-model` and `--estimate` as for `counters`; thinking level
`thinking.per_call.style` (`medium`). No cost cap anywhere in the stage (cost is recorded and reported like every other call).

| Piece | State |
|---|---|
| Candidates built by code | `cite`: one row when the paper cites (code's own `citestyle.detect` reading, its evidence, the `\bibitem` labels and the PDF's reference-list shape are shown); `ref_names`: every counter that a used `\autoref` / `\cref` / `\Cref` can name, with hyperref / cleveref defaults and the paper's own definitions; `printed_text`: every name the paper redefines, every name the document prints for what it uses (figure, table, abstract, proof, the reference-list heading, `\contentsname`, ...), every algorithmic keyword of a command the paper calls. Language lines (babel / polyglossia) are measured and shown |
| Code measures what it can | `\renewcommand` / `\def` / `\algrenewcommand` / `\captionsetup{name=}` for a name (value, `source`, or `unmeasurable` for a definition inside `\addto` / a group / another macro), `\def\<c>autorefname`, `\crefname` / `\Crefname`, the natbib options / `\bibpunct` / `\setcitestyle` / biblatex style (through `citestyle.detect`) |
| Checks | every candidate answered exactly once (missing, duplicate, extra = hard problem); `source` verbatim in `main_flat.tex` or an archive file; a value the paper defines itself must equal the row; a firm static cite reading (natbib options, `\bibpunct`, `\setcitestyle`, biblatex style) must agree on mode, brackets and separator; a soft one (natbib loaded with no option, a bibitem rule, a `.bst` name) needs a verbatim source line or a loaded package plus a reason, and the arXiv PDF's reference list (`fidelity._pdf_cite_mode`) must not contradict the mode; a word that differs from the English default needs `origin` package / class-knowledge with a reason and the loaded package, or a verbatim source, AND the word must stand in the PDF text (a reference name in front of a number, a printed name anywhere); `unmeasurable` definitions need source and PDF; plain words only (no TeX); `cref`/`cref_plural` and `Cref`/`Cref_plural` go together; forms the paper never uses stay empty; an empty field is `unknown` and always accepted; no PDF: a differing word is rejected |
| Row fate | verified rows only ADD or REFINE; static code stays the fallback; a disagreement prints one line `style: <what> model=<x> static=<y>`; a row rejected after the fix rounds is dropped (listed under `dropped`, a `style:` note in `status.json`), never used; `reuse()` re-verifies a stored file with current code; validity = digest hash + `main_flat.tex` sha |
| Consumer: citations | `citestyle.detect` ends in `style.refine_cite_style`: a firm static reading wins (disagreement logged), a soft one is refined by the verified row (mode, brackets, separators; evidence line `style.json: model row verified`); every consumer of `detect` follows; `other` never refines |
| Consumer: reference names | `refnames.autoref_names` / `cleveref_names` = `style.merge_*` over `static_autoref_names` / `static_cleveref_names` (the old readers, split out unchanged): a verified word replaces the default, an empty field defers |
| Consumer: printed words | `latexfix` algorithm keywords (`**Require:**` -> `\textbf{Input:}`, composed keywords such as `end if` need every part verified), `integrity` (keyword words, generated headings, custom float label words are no longer reported as lost / extra), `links` label text (`Fig. 1` for `\figurename`), `assemble` reference-list `<title>` (`\refname` / `\bibname`), `fidelity` printed-label word lists and the PDF reference-heading search, `pdf_labels` caption words (the PDF caption of a renamed float is recognised) |
| New fidelity check | `style_words` (`integrity.check_style_words`): with a `style.json`, the XML must not still show the English default where the paper prints another (float label word, reference-list title, bold algorithm keyword). Gap it closes: no check compared these words with the PDF, an XML saying `Require:` under a PDF saying `Input:` passed every check. Three mutations in `tests/test_mutations.py` (`algorithm keyword reverted to the default`, `caption word reverted to the default`, `reference heading reverted to the default`, each required to be caught by `style_words`); they apply to papers with a `style.json` (all 35 stored papers since 27 Dec 2026; a paper without one prints `SKIP`) |
| Tests | `scripts/tests/test_digest_style.py`: candidate census, every `verify()` rejection path, stage run / dropped rows / no usable reply / API failure / `ModelBlocked` skip / reuse / changed digest / changed source / update / estimate / slices, every consumer, `style_words`, the mutations, pipeline order, prompt separation, status proof; `test_response_schemas.py` covers `DigestStyle` (no enum with an empty member: `origin`, punctuation fields and texts are plain strings) |
| Simulation `_alg` | `1406.2661v1_alg` (`sim_build.py` variant `v_simalg`): `\renewcommand{\algorithmicrequire}{\textbf{Input:}}` (the base uses `algorithmic`, not algorithmicx, so `\algrenewcommand` does not compile there; the offline test uses an algorithmicx fixture), `\renewcommand{\figurename}{Fig.}`, `\renewcommand{\refname}{Literature}`, natbib `numbers,sort&compress`. PDF checked: `Input:`, `Fig. 1:`, `Literature`. With a hand-written `style` reply through `digest_style.verify` (no model call) the XML shows `<bold>Input:</bold>`, `<label>Fig. N</label>`, `<title>Literature</title>` |
| Round 3 (2026-12-22, $0) | `\proofname`: the walker prints the verified word for the proof head pandoc hard-codes ("Proof."), the preview follows the XML label, `style_words` and the label excuses know it. Candidates beyond the algorithmic family: algorithm2e keyword commands (rows marked `kind: keyword` by code; value = the word without the colon; defaults `STATIC_ALG2E`), composed algpseudocode names measured from their parts (`ALG_COMPOSED`), and `<env>name` for the paper's own float environments (`kind: float_name`, `env`). Language: `style.language_reading` (babel / polyglossia / `\selectlanguage`) is shown to the model; the PDF witness folds accents (spacing accents stripped before NFKC); TeX accents in definitions are decoded; the English default under a non-English language must itself stand in the PDF; a plural `\cref` word is witnessed by its own occurrence in the PDF. `refname` vs `bibname`: `src/class_headings.py` reads the heading command through the class and `\LoadClass` chain, the short class list only as a fallback. `style_words` also checks compound keywords positively (with the flattened source). `pdf_labels`: a custom float name is a caption type of its own. Tests: `test_style_round3.py`, `test_sim_round3.py` |
| Not switched / open | nothing is open (27 Dec 2026). `links.py` takes the label word of custom floats from the `<env>name` row (`links.float_label`); the paid style runs of all sims are stored. Deliberate limit: algorithm2e multi-word forms (`\SetKwIF` ... fail loud by design; the simple forms and bodies convert since r3-2, `src/algo2e.py`); `algorithm*` converts like `algorithm` on both paths (round 6: `algo2e._FLOAT` takes the star, `latexfix.algorithms` writes the float back as `algorithm`) |

## 5. Rollout

The plan as written on 14 Dec 2026 (carried out 16-27 Dec; the owner approved the paid calls):

1. Phase 2 code ($0) with tests; 7 papers rerun `--no-model`, must stay ACCEPTED.
2. Phase 3–5 schema + checks + prompt; stubbed tests; one paid `facts` call per paper (estimated $0.10–0.30
   each: same input as call A, small output) only with the owner's OK.
3. Switch consumers one family at a time (citations → front → env kinds → counters → conditionals → style),
   each with a simulation variant (below) and the 7-paper rerun.

## 6. Simulation variants (test inputs built from existing papers)

Each variant copies an existing paper's archive, injects the construct, compiles the PDF in the Docker TeX
image, and is stored like `1406.2661v1_authorheads` (`data/input/<id>_<tag>.tar.gz` + `.pdf`).

| Variant | Injected construct | Proves |
|---|---|---|
| `_cites` | `\onlinecite`, `\citeauthoryear`-style class cite, `\Textcite` | citation role, keys kept |
| `_front` | `\emailAdd`, preamble `\abstract{..}`, `\altaffiliation` | front roles, abstract not lost |
| `_numbers` | `S\arabic{equation}`, `\thesection.\arabic{figure}` without reset, appendix `\thefigure` | counters |
| `_subfig` | `\captionsetup[sub]{labelformat=simple}`, uncaptioned first panel, `\subcaption` in minipages (built 2026-12-22; `\ContinuedFloat` is `_simcont`) | subfloat counters, subfloat role |
| `_cond` | IEEEtran-style `\ifCLASSOPTIONcompsoc..\else..\fi`, `\newif\ifanon` | conditionals |
| `_envs` | `IEEEproof`, `IEEEeqnarray`, `empheq`, `tasks`, `\hologo`, `\nomenclature`, `\listof{suppfigure}`, `\DeclareFloatingEnvironment{suppfigure}`, `\lstnewenvironment{python}`, enumitem `\newlist`, a local funding env, a `thebibliography` wrapper (built 2026-12-22) | env roles |
| `_alg` | `\algrenewcommand\algorithmicrequire{\textbf{Input:}}` | printed_text |
| `_simmyfig` | `\newenvironment{myfig}` and `\newcommand{\figbox}` that open a `figure`, the macro called twice | link numbering reads the typeset view |
| `_simsubtab` | `subtable` panels, a `\ContinuedFloat` table float, a new float | table-panel letters, one table number per group |
| `_simxparse` | `\NewDocumentEnvironment` with `O{h} m` (caption in the end code), `\NewDocumentCommand` with `s m m m` called with and without `*`, `\newenvironment{argfig}[1][h]` | xparse / argument environments expanded by typeset, link numbers 4..7 |
| `_simsubbox` | `\subcaptionbox` panels, minipage `\subcaption` panels, typed `(a)`/`(b)` minipages, a picture-only `subtable` | table-wrap-group letters, typed markers not flagged, picture panel is a `<graphic>` |
| `_simsubfl` | subfig `\subfloat` panels (two captioned, one not) in a table | table-wrap-group letters from `\subfloat` |
| `_simappend` | `\begin{appendices}` with `S\arabic{figure}` and `\setcounter`, `\end{appendices}`, then a body section with a figure (Figure 3, arabic) | appendix region end |
| `_drawing` (`1406.2661v1_drawing`) | a local package `myplot` whose environment wraps a tikzpicture, the paper's own `\newenvironment{plotbox}` and `\newcommand{\dotpic}` around tikz, a `quantikz` circuit (package environment) | first pass renders the three wrappers by code (section 8, d2); the circuit is the second pass's, after a paid `facts` row `drawing` (d1) |
| `_marks` | `$^{12}$`, `$^{1,2}$`, `${}^{13}$C`, `CO$_2$` in a title | script marks (N6–N8) |
| `_refs` | bib titles with `$\alpha$`, Cyrillic title, ADS-bibcode keys | R1, R9, R11 |

Names in this table are the design's; the built variants are the keys of `VARIANTS` in `scripts/sim_build.py`: `_numbers` = `simnum`, `_cond` = `simfacts`, `_cites` = `simcites`, `_front` = `simfront`, `_refs` = `simrefs`, `_subfig`/`_envs`/`_simmyfig`/`_simsubtab` as named; `_alg` = `1406.2661v1_alg` (built in phase 5, key `v_simalg`); `_marks` (title script marks N6-N8) is built too. Variants added after this table: `_algstar` = `1406.2661v1_algstar` (algorithm* float), `_simtitle` (title and authors through macros), `_simdotless` (S1/T1 numbering), `_drawingpgf` (local pgfpicture wrappers); `sim_build.py` holds 29 variants, 28 of them stored in `data/input` (`_simcont` is not stored).

## 7. Round 2 closures (2026-12-22): local acknowledgements blocks, second drawings pass, registries, log lines

**Activation follows `front` (a2).** The model's verified `back_block` row for an environment the archive defines is a
decision; code verifies it (`src/ackblocks.py`); but using it changes the text `front` asks the model about, so a paper
whose stored front reply never saw the block keeps today's output byte for byte (stored simgraph already has the
`thanksblock` row). `front` prints one note ("verified acknowledgements block(s) ... not in the stored front reply; kept as it
is (`front --update` reads them, one paid call)") and writes nothing. A `front` run that reads the block records its names in
front.json `ack_blocks`; from then on `ackblocks.active_envs()` (verified AND recorded) drives normalize, the walker's
input, the order check and structure markers. There is no switch and no config key. A block called inside another
environment is never wrapped (stays in the body, as before).

**Second drawings pass (a3).** `sources` compiles tikz-like drawings before any digest or facts exist (the flat file is hashed
into facts), so the pass is a sub-step `drawings` of `latex_digest`, right after `facts` (`digest_drawings.py`, no model):
the verified `drawing` rows of package/class names that the static table lacks (`facts.drawing_candidates`: environments
called in the body; commands only when every call has the same number of braced arguments, else one `facts:` note) are
compiled by the same `drawings.render_drawings` as the first pass (`static=False`: the static table is `sources`' business).
Code's witness on each compiled page (`drawings.drawing_witness`): at most 80 words of text and a drawn path or image in
`pdftocairo -svg`; a refusal is the same failure path as a failed compile: the call stays LaTeX and one log line says why.
Files are `jats-drawings/drawing-v<N>.pdf` (records tagged `"pass": 2` in sources.json, `drawings_verified` = rows signature +
flat hash). The flat file before the pass is saved as `main_flat_pre_drawings.tex`; `digest_facts.build_paper` reads that copy
so facts keep describing the text they were asked about (stored facts sha stays valid) and a rerun starts from it; `sources`
deletes the copy when it rewrites `main_flat.tex`. No verified row (or none usable): the flat file is restored and the copy
removed. Docker down: exit 5 (the same contract as `sources`). Papers without such names: no compile, no change.

**One registry function (a6).** `digest_forms.register_registries(digest)` sets the verbatim, generated-list and float
registries (digest union verified facts); `register_for_paper` and `inventory.register_facts` both call it, so the same
digest and facts give the same registry in every stage. The inventory records `facts_registries` (only when non-empty) and
`digest_facts.refresh_inventory` rebuilds it when they differ from the current ones.

**`facts:` lines once per paper per run (a8).** `facts.log_once` prints a distinct line once per paper per pipeline run
(pipeline.py sets `LATEX_JATS_PIPELINE_RUN`; a stage run alone is its own run) and records every stage that met it in
`03_latex_digest/facts_notes.jsonl` (latest run only). `typeset` uses the same function.
| `_marks` | `$^{12}$`, `$^{1,2}$`, `${}^{13}$C`, `CO$_2$` in the title and on authors / affiliations (built 2026-12-22, key `1406.2661v1_marks`) | script marks (N6–N8) |
| `_alg2` | algorithm2e: `\SetKwInOut{KwIn}{Given}`, `\SetKw{KwRet}{give back}`, `\KwData`, `\Return` (built 2026-12-22, key `1406.2661v1_alg2`) | printed_text keywords outside the algorithmic family (the algorithm2e body converts since r3-2: the XML shows 'Given:', 'give back', and `\Return`'s default 'return') |
| `_alg2p` | algpseudocode with a German `\algorithmicrequire`, `\algorithmicend`, `\algorithmicreturn` (`zur\"uck`), `\EndFor` (built 2026-12-22, key `1406.2661v1_alg2p`) | composed keyword measurement, TeX accents |
| `_lang` | `[ngerman]{babel}` and `[ngerman]{cleveref}`, `\autoref`, `\cref` with several labels, `\Cref`, a proof (built 2026-12-22, key `1406.2661v1_lang`) | language words, plural witness, `proofname` |
| `_lists` | `\tableofcontents`, `\listoffigures`, `\listoftables` that print (nips `\addcontentsline` restored; built 2026-12-22, key `1406.2661v1_lists`) | `pdf_words` copy share (calibration, section 5) |
| `_refs` | bib titles with `$\alpha$`, Cyrillic title, ADS-bibcode keys | R1, R9, R11 |

Names in this table are the design's; the built variants are the keys of `VARIANTS` in `scripts/sim_build.py`: `_numbers` = `simnum`, `_cond` = `simfacts`, `_cites` = `simcites`, `_front` = `simfront`, `_refs` = `simrefs`, `_subfig`/`_envs`/`_simmyfig`/`_simsubtab` as named; `_alg` = `1406.2661v1_alg` (built in phase 5, key `v_simalg`); `_marks`, `_alg2`, `_alg2p`, `_lang`, `_lists` = `1406.2661v1_<tag>` (built in round 3).

## 8. Round 4 closures (2026-12-22): title block, placement, preview panels, drawing wrappers, test modes

**Typeset view of the title block (c1).** `typeset.printed_body` reads the text after `\begin{document}`; the arguments of the
preamble's `\title`, `\subtitle`, `\author`, `\date` (and a bare `\thanks`) stand before it and `\maketitle` prints them, so a paper
macro that prints a footnote there (`\newcommand{\mytitle}{T\footnote{..}}` and `\title{\mytitle}`) was invisible to the readers.
`typeset.printed_title_block(flat)` expands only the ARGUMENTS of those commands with the same table and rules as the body (printing
macros / environments only; definitions, `\renewcommand\thefootnote` and class lines stay as written; identical string when nothing
there prints). It is opt-in (`printed_flat(..., title_block=True)`): `float_counters.float_source` (the footnote plan), `inventory`
(footnote text of `\title` / `\subtitle`; `preamble_title_math` still counts the written argument) and `digest_counters` (title-note
count that decides whether the model is asked about the footnote counter) use it; the integrity checks, which read the body, do not.
Two readings changed with it, both identity on papers without such macros: `title_scope_positions` now also reads a note inside
`\date{..}` (maketitle prints it, so it is a title note), and a `\thanks` / `\footnote` inside a DEFINITION is not a note at the
place of the definition (`typeset.definition_spans`; before, the definition site counted once, accidentally right for one use and wrong for
none or two). Since 24 Dec 2026 (e2) the front stage sends the model the title as the macro prints it (`front.front_source`, `typeset.printed_body`; the same for an `\author` argument that calls a macro the paper defines).

**`check_placement` (c3).** `fidelity.check_placement` starts at `\appendix` or `\begin{appendices}`; a declaration title that stands in
the source only after the `\end{appendices}` that closes the environment is body text again (as the walker treats it) and is not asked to
move to `<back>`.

**Preview PDF, folded table groups (c4).** pandoc keeps every `<table>` of a `<table-wrap>`; the loss was in `pdf_filter.lua`, whose `Div`
handler kept the LAST table. Now the first table carries the caption and the label (one `\caption`), the others follow in order as
captionless longtables, and `_flatten_table_groups` puts the panel's label as a paragraph in front of each later panel's table. A
`<table-wrap>` with one table is unchanged. Docker proof: `test_table_panels.DockerPreviewPdf` (pdftotext finds the cells of three panels).

**Drawing wrappers (d2) and the second pass (d1).** Decision for a LOCAL environment or command that wraps tikz (`\newenvironment{plotbox}[1]{..\begin{tikzpicture}[scale=#1]}{\end{tikzpicture}..}`,
in the file or in a local .sty, xparse environments included; `\newcommand` whose body holds a whole tikzpicture): code reads the
definition (`drawings.drawing_wrappers`: begin code opens and end code closes one static drawing environment) and the CALL is a
drawing of the first pass: the whole call is compiled in the paper's own preamble and replaced by the image. No model row, no new stage.
Why the call and not the "inner tikzpicture": the typeset view is a reader's view, never written back, and `sources` writes the flat file
every stage reads; compiling the call keeps the wrapper's own begin/end code (scale, clip, styles) inside the image and leaves the text
untouched when the compile fails (the usual failure path). The lean fallback preamble gets the wrapper definitions back (it keeps only
`\usepackage` / `\newcommand`-style definitions, each WHOLE: `drawings.lean_blocks` reads the full extent of a multi-line `\newcommand` / `\tikzset`, round 6); a definition in the body is added to both attempts. The second pass stays for what code cannot
read: a package's or class's name from a verified `drawing` row. A name the archive defines is local (`digest_facts` forces it), so
the pipeline never offers it to the second pass; `test_drawing_wrappers` proves the compile with a stubbed package-origin row for a local
package environment and with a real package (quantikz). Limits: a wrapper whose layout needs vertical mode (`\begin{center}`) fails in the
standalone class and stays LaTeX (e3: now tried again in `varwidth`); a local environment around non-static pgf code (`pgfpicture`, `pspicture`) is the second pass's since e5 (below); a paper whose
preamble has an error TeX survives in nonstopmode (`\newcommand` of a defined name) gets no drawing compiled (`-halt-on-error`).

**`ackblocks.defined_in` (d3).** The definition test already covered `\NewDocumentEnvironment` / `\DeclareDocumentEnvironment` /
`\ProvideDocumentEnvironment` (and `\newenvironment*`, NewEnviron, tcolorbox forms); `test_ack_blocks` now pins each form, a definition in an
archive .sty, the printed view of an xparse block with an argument (wrapped and cut as one block) and the walker's `<ack>`.

**Mutation test modes (d5).** `tests/test_mutations.py`: quick mode by default (one seed, a covering subset of the papers chosen from what
each mutation finds to change, a top-up for a kind that applies only elsewhere; about 200 of 1,735 applicable cases on 22 Dec, 254 of 4,081 on 27 Dec with 35 papers, about 4 minutes),
`LATEX_JATS_MUTATIONS_FULL=1` is the full matrix and the release gate (about 30 minutes on 22 Dec, about 67 minutes on 27 Dec, all 61 kinds 100%). `QuickPlanTest` asserts that no kind with an
applicable case anywhere loses its quick case.

**A verified LOCAL `drawing` row (e5, owner decision 2026-12-24).** A local environment or command that wraps drawing code the static table does not know
(`\newenvironment{pgfbox}{\begin{pgfpicture}..}{..\end{pgfpicture}}`) cannot be recognised by code from the definition, and `facts` already asks the
model about every local name with its definition, so the model may answer role `drawing`, origin `local`. Until e5 no consumer read such a row
(`_foreign` drops local names: code reads local definitions itself, but here it cannot). Now `facts.local_drawing_candidates()` lists them and the second
pass offers them after the package names (minus the names the first pass read by code: a wrapper that failed there is not compiled again). The row is a claim, not
a decision code takes on trust: the call is replaced only when the standalone compile succeeds in Docker AND `drawing_witness` passes (a drawn path or image, at most
80 words); otherwise the row is dropped and the call is LaTeX, as without the row. The wrapper's definition is written again in the cut-down preamble
(`drawings.local_definitions`: `\newenvironment`, `\newcommand` / `\def` and the xparse forms of the file; a multi-line `\newcommand` or `\tikzset` of the lean preamble is kept whole since round 6; a definition in a local `.sty` comes with its
`\usepackage`). A row only adds: a paper without a local `drawing` row runs no new code, and stored papers are byte-identical. No prompt change (the `drawing` line of
`prompts/latex_digest/facts/core.md` already covers it); the optional sentence that would make the model reach for it more often is NOT applied (it would
invalidate the stored facts prompts): "A local environment or command that only wraps drawing code (`pgfpicture`, `pspicture`, `\tikz`) is `drawing` with origin `local`."
Sim `1406.2661v1_drawingpgf` (not built into `data/input`) carries the case end to end. Known limit: a short text environment that draws a frame passes the
witness, so a wrong model row for it would image its words; the guard is the model's row plus the 80-word cap, not a code guess.

## 9. Round 7 (2026-12-27): `setup_args`, the arguments after `\begin{env}` are the model's fact, code measures and verifies

**Why.** `\begin{tasks}(2)` (the `tasks` package: `(2)` is the column count) cost about $0.30 in `body_raw`: the words check counted the `2` as printed, so every reply
that dropped it was refused and one that kept it printed a stray "(2)" (later linked to equation 2). What an argument does is knowledge about a package, so it is the model's
to say, and code measures and verifies, like every other role.

**Field.** One optional field on a facts row for an environment (any role): `setup_args`, a list (at most 4) of `{kind, prints}` in the order the arguments are written
right after `\begin{env}`. `kind` is the closed vocabulary `optional_brackets` (`[..]`), `mandatory_braces` (`{..}`), `parens` (`(..)`); `prints` is a boolean (does this
argument's own text print words). Default empty: today's reading. `\begin{theorem}[Name]` (prints) and `\begin{abstract}` (no argument) need no claim.

**Verifier** (`digest_facts.setup_check`, run in `accepted_rows`, also on reuse): (1) only an environment; (2) every declared form follows `\begin{env}` in the calls the
stage measured (`NameInfo.heads`, 200 characters after each `\begin`): a mandatory `{..}` in every call, an optional `[..]` / `(..)` in at least one, read in the declared
order (`facts.read_setup_args`; a `(..)` must follow directly, a `(1)` that starts a line of text is no argument; a `{..}` must be braced); (3) every `prints: false`
argument is set-up shaped in every call (`facts.is_setup_text`): at most 60 characters, no `$`, `\begin`, `\end`, `\item`, `\par`, blank line; after removing command
names, `key=` option names and number+unit, no alphabetic word except a single letter, a float placement (`htbp`, `H`, `F`) or a column specification (letters
`lcrpmbXCRLSs`, at most 8, not an all-capitals acronym). The whole `setup_args` of a row is kept or dropped (never a guess); the reason goes into the row's `witness`; the row
and its role stay and there is no fix round (a failing claim costs nothing).

**Use** (`facts.skip_setup_args`, `strip_setup_args`): only environments the archive does not define (code reads a local definition itself), that `texutil.ENV_ARGS` does not
read and that are not `CORE_ENVS`. The declared arguments are read in order; reading stops at the first one that prints or whose text IN THIS CALL is not set-up shaped. That second
check is the protection against a model that wrongly says `prints: false`: its words stay in the count whatever the row says. Readers: `texutil.tex_text` (every word reader),
`formula_symbols._drop_display_env_args` (same list for any declared environment, `math_display` byte-identical), and the walker's raw node (`jats_walk._raw`: the node the model
and the checks see has no such argument, so the XML never shows it).

**Prompt.** `prompts/latex_digest/facts/core.md`: one paragraph for `setup_args`, one check line, and the e5 sentence for local drawing wrappers (a local environment or command that
only wraps drawing code is `drawing` with origin `local`; one that wraps text is not). The `latex_digest` paper-call prompt is untouched.

**Tests** `tests/test_setup_args.py` (60): set-up shape, forms in order, verifier (tasks, multicols, minipage, theorem-like, abstract, wrong `{Key Idea}`, missing form, command),
`accepted_rows` (row kept, field dropped, witness, no fix round), schema closed, readers, `decision_problems` (right reply passes; lost word and stray "(2)" refused), `strip_setup_args`,
the walker's raw node and the stored-decision fallback; `tests/test_local_drawing_rows.py` (+2) for the e5 sentence and the local `drawing` row.

**Rollout.** Stored `facts.json` files do not carry the field and are not keyed on the prompt: `facts --update` per paper adds it. The stages after `facts` do not hash the facts; see
the lead's report in REVIEW_2026-12-14.md, Round 7, for which of them ask again.

