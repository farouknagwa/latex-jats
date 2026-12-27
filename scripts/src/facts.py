"""Verified model facts about command and environment names (DIGEST_V5_DESIGN.md, Phase 3).

`scripts/digest_facts.py` asks the model for the ROLE of every name the paper's body uses (citation,
reference, front, float, ...), checks each row against the paper (bib keys, \\label keys, argument
counts, archive files) and writes `03_latex_digest/facts.json`. This module is the reading side: one
per-process registry, set once per stage by `digest_forms.register_for_paper` (which calls
`register_for_paper` here), and the accessors every consumer uses.

The model decides, code verifies, the old tables stay:

  * A consumer asks `cite_commands()`, `ref_commands()`, `front_commands()` or `float_kind(env)`.
    The answer is the static table (texutil.CITE_COMMANDS, REF_COMMANDS, FRONT_COMMANDS, the
    substring guess for float kinds) MERGED with the verified model rows. A model row only adds a
    name or refines a kind; it never removes a static entry.
  * With no facts (no facts.json, a stale one, an older schema) every accessor returns exactly the
    static answer, so a paper without facts behaves as it did before this module existed.
  * When the model and a static table disagree about a name, one line is printed:
    `facts: <name> model=<role> static=<role>`.

Everything here is pure: reading one JSON file, no model, no network.
"""

from __future__ import annotations

import functools
import hashlib
import json
import re
import sys
from pathlib import Path

SCHEMA_VERSION = 1
FACTS_FILE = "facts.json"

ROLES = (
    "text", "math", "formatting", "no_print", "citation", "reference", "front", "back_block", "float",
    "subfloat", "caption", "proof", "math_display", "verbatim", "list", "graphic", "drawing",
    "bibliography", "generated_list", "fixed_text", "other",
)
CITE_FORMS = ("paren", "text", "author", "year", "number", "nocite", "other")
REF_FORMS = ("plain", "page", "name", "auto", "cref", "Cref", "sub", "range")
FRONT_PARTS = ("title", "subtitle", "author", "affiliation", "address", "email", "orcid", "thanks", "abstract",
               "keywords", "date", "msc", "pacs", "running_head", "funding", "other")
BACK_PARTS = ("ack", "funding", "data", "code", "coi", "contrib", "other")
FLOAT_KINDS = ("figure", "table", "algorithm", "listing", "scheme", "chart", "other")
ORIGINS = ("local", "package", "class", "latex-kernel")
# what a cite_form / ref_form / float_kind stands for in the existing machinery (citestyle, refnames, walker)
CITE_EQUIVALENT = {"paren": "citep", "text": "citet", "author": "citeauthor", "year": "citeyear",
                   "number": "citenum", "nocite": "nocite", "other": "cite"}
REF_EQUIVALENT = {"plain": "ref", "page": "pageref", "name": "nameref", "auto": "autoref", "cref": "cref",
                  "Cref": "Cref", "sub": "ref"}
FLOAT_WALK_KIND = {"figure": "fig", "scheme": "fig", "chart": "fig", "table": "table", "algorithm": "statement"}
NAME_RE = re.compile(r"[A-Za-z@]+\*?")
SETUP_KINDS = ("optional_brackets", "mandatory_braces", "parens")   # what can follow \begin{env}: [..] {..} (..)
MAX_SETUP_ARGS = 4


# ---------------------------------------------------------------------------
# Static tables (the fallback and the cross-check)
# ---------------------------------------------------------------------------

def _static():
    from src import texutil
    return texutil


def static_role(name: str, what: str = "command") -> str | None:
    """The role the old hard-coded tables give this name, or None. Headings are included so that a
    model row for a sectioning command is reported against what code believes."""
    if what != "command":
        return None
    t = _static()
    if name in t.CITE_COMMANDS:
        return "citation"
    if name in t.REF_COMMANDS:
        return "reference"
    if name in t.FRONT_COMMANDS:
        return "front"
    if name in t.HEADING_COMMANDS:
        return "heading"
    return None


def static_float_kind(env: str) -> str | None:
    """The old guess from the environment name: 'table' / 'figure' / 'algorithm' (substring of the name)."""
    base = env.rstrip("*")
    low = env.lower()
    if "table" in low:
        return "table"
    if "figure" in low:
        return "figure"
    if base == "algorithm":
        return "algorithm"
    return None


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

_ROWS: dict[tuple[str, str], dict] = {}
_VERSION = 0  # bumped on every set, so cached sets never outlive the registry they came from
_LOGGED: set[str] = set()
RUN_ENV = "LATEX_JATS_PIPELINE_RUN"   # set by pipeline.py: every stage of one run shares it
NOTES_FILE = "facts_notes.jsonl"       # 03_latex_digest/: the `facts:` lines of the paper's latest run, by stage


def log_once(line: str) -> None:
    """Print one `facts:` disagreement line to stderr, each distinct line ONCE per paper per run.

    A pipeline run is many processes (`normalize`, `body`, `links`, `integrity` ... each registers the same facts and
    meets the same disagreement), so a per-process set was not enough: the lines repeated on every stage. The
    run's id (pipeline.py sets LATEX_JATS_PIPELINE_RUN; a stage run alone is its own run, keyed by its process)
    and the line are looked up in 03_latex_digest/facts_notes.jsonl; the stage that meets a line first prints it,
    the later stages do not. Every stage that meets a line is still recorded there (run, stage, line), so
    the stage log keeps what each stage saw; the file keeps the latest run only. No paper folder (a unit test, a
    stage before the digest): only the per-process set."""
    if line in _LOGGED:
        return
    _LOGGED.add(line)
    if _note(line):
        print(line, file=sys.stderr)


def _note(line: str) -> bool:
    """Record (run, stage, line) in the paper's notes file; True when no other stage of this run printed the line."""
    import os
    if not _PAPER_ID:
        return True
    try:
        from src.common import stage_dir
        folder = stage_dir(_PAPER_ID, "latex_digest", create=False)
        if not folder.is_dir():
            return True
        run = os.environ.get(RUN_ENV) or f"process-{os.getpid()}"
        stage = Path(sys.argv[0] or "stage").stem or "stage"
        path = folder / NOTES_FILE
        records = []
        if path.is_file():
            for raw in path.read_text(encoding="utf-8").splitlines():
                try:
                    rec = json.loads(raw)
                except ValueError:
                    continue
                if isinstance(rec, dict) and rec.get("run") == run:   # an older run's notes are replaced
                    records.append(rec)
        first = not any(r.get("line") == line for r in records)
        if not any(r.get("line") == line and r.get("stage") == stage for r in records):
            records.append({"run": run, "stage": stage, "line": line})
            tmp = path.with_suffix(".tmp")
            tmp.write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in records), encoding="utf-8")
            tmp.replace(path)
        return first
    except OSError:
        return True


def clear() -> None:
    set_rows([])


def set_rows(rows) -> dict[tuple[str, str], dict]:
    """Make these (verified) rows the process registry; empty clears it. A row needs a valid name, a
    known `what` and a known `role`; anything else is ignored. Names are kept without a backslash."""
    global _ROWS, _VERSION
    out: dict[tuple[str, str], dict] = {}
    for r in rows or ():
        if not isinstance(r, dict):
            continue
        name = str(r.get("name") or "").strip().lstrip("\\")
        what = r.get("what")
        if what not in ("command", "environment") or not NAME_RE.fullmatch(name) or r.get("role") not in ROLES:
            continue
        out[(what, name)] = {**r, "name": name}
    _ROWS = out
    _VERSION += 1
    _cache_clear()
    _log_disagreements()
    return out


def rows() -> list[dict]:
    return list(_ROWS.values())


def paper_id() -> str | None:
    """The paper whose facts this process registered (None before register_for_paper)."""
    return _PAPER_ID


def has_facts() -> bool:
    return bool(_ROWS)


def version() -> int:
    """Changes every time the registry is set: a cache keyed on it never outlives the rows it was made from."""
    return _VERSION


def _cache_clear() -> None:
    _names_cached.cache_clear()
    _frozen_cached.cache_clear()
    _display_math_cached.cache_clear()
    _fixed_cached.cache_clear()
    _unprinted_cached.cache_clear()
    _setup_cached.cache_clear()


def _log_disagreements() -> None:
    for (what, name), r in sorted(_ROWS.items()):
        static = static_role(name, what)
        if static is None or static == r["role"]:
            continue
        log_once(f"facts: {name} model={r['role']} static={static}")


def role_of(name: str, what: str | None = None) -> str | None:
    """The verified model role of a name, or None (no facts: callers fall back)."""
    name = str(name or "").strip().lstrip("\\")
    for w in ((what,) if what else ("command", "environment")):
        r = _ROWS.get((w, name))
        if r:
            return r["role"]
    return None


def row_of(name: str, what: str | None = None) -> dict | None:
    name = str(name or "").strip().lstrip("\\")
    for w in ((what,) if what else ("command", "environment")):
        r = _ROWS.get((w, name))
        if r:
            return r
    return None


def names_with(role: str, what: str | None = None, **fields) -> tuple[str, ...]:
    """Names whose verified model row has this role (and every given field value), in file order."""
    return _names_cached(_VERSION, role, what, tuple(sorted(fields.items())))


@functools.lru_cache(maxsize=256)
def _names_cached(_version: int, role: str, what: str | None, fields: tuple) -> tuple[str, ...]:
    out = []
    for (w, name), r in _ROWS.items():
        if r["role"] != role or (what and w != what):
            continue
        if all(r.get(k) == v for k, v in fields):
            out.append(name)
    return tuple(out)


def _merged(static: tuple[str, ...], role: str, **fields) -> tuple[str, ...]:
    extra = [n for n in names_with(role, "command", **fields) if n not in static]
    return tuple(static) + tuple(extra)


def cite_commands() -> tuple[str, ...]:
    """texutil.CITE_COMMANDS plus the model's citation commands whose keys are the first argument."""
    return _merged(_static().CITE_COMMANDS, "citation", key_arg=1)


def ref_commands() -> tuple[str, ...]:
    """texutil.REF_COMMANDS plus the model's reference commands whose label is the first argument."""
    t = _static()
    extra = [n for n in names_with("reference", "command", label_arg=1)
             if n not in t.REF_COMMANDS and _ROWS[("command", n)].get("ref_form") != "range"]
    return tuple(t.REF_COMMANDS) + tuple(extra)


def front_commands() -> tuple[str, ...]:
    """texutil.FRONT_COMMANDS plus every command the model gave the role `front`."""
    return _merged(_static().FRONT_COMMANDS, "front")


def front_content_arg(name: str) -> int:
    """Which mandatory argument of a front command holds its text: 1 for a static command (as before); for a
    command only the model knows, its verified content_arg."""
    if name in _static().FRONT_COMMANDS:
        return 1
    r = _ROWS.get(("command", name))
    n = (r or {}).get("content_arg")
    return n if isinstance(n, int) and 1 <= n <= 6 else 1


def cite_set() -> frozenset[str]:
    return _frozen("cite", cite_commands())


def ref_set() -> frozenset[str]:
    return _frozen("ref", ref_commands())


@functools.lru_cache(maxsize=64)
def _frozen_cached(_version: int, _kind: str, names: tuple[str, ...]) -> frozenset[str]:
    return frozenset(names)


def _frozen(kind: str, names: tuple[str, ...]) -> frozenset[str]:
    return _frozen_cached(_VERSION, kind, names)


def cite_equivalent(name: str) -> str:
    """The standard command a citation command stands for (what citestyle understands): a static name is
    itself, a model name is mapped by its cite_form (paren -> citep, text -> citet, ...)."""
    base = name.rstrip("*")
    if base in _static().CITE_COMMANDS:
        return name
    r = _ROWS.get(("command", base))
    if r and r["role"] == "citation":
        return CITE_EQUIVALENT.get(r.get("cite_form") or "other", "cite") + ("*" if name.endswith("*") else "")
    return name


def ref_equivalent(name: str) -> str:
    """The standard \\ref-family command a reference command stands for (jats_walk understands these)."""
    if name in _static().REF_COMMANDS:
        return name
    r = _ROWS.get(("command", name))
    if r and r["role"] == "reference":
        return REF_EQUIVALENT.get(r.get("ref_form") or "plain", "ref")
    return name


def model_float_kind(env: str) -> str | None:
    """The verified model's float kind for this environment (figure | table | algorithm | listing | scheme |
    chart | other), or None without a model row. Logs one line when the old name guess disagrees."""
    base = env.rstrip("*")
    r = _ROWS.get(("environment", env)) or _ROWS.get(("environment", base))
    if not r or r["role"] != "float" or not r.get("float_kind"):
        return None
    kind = r["float_kind"]
    guess = static_float_kind(env)
    if guess and guess != kind:
        log_once(f"facts: {base} model=float:{kind} static=float:{guess}")
    return kind


def float_kind(env: str) -> str | None:
    """figure | table | algorithm | listing | scheme | chart | other for a float environment: the verified
    model kind wins (a refinement: `scheme`, `suppfigure` = figure); with no model row the old name guess
    answers; None when neither knows."""
    return model_float_kind(env) or static_float_kind(env)


def walk_kind(env: str) -> str | None:
    """The kind the label scanner uses (jats_walk: 'fig' | 'table' | 'statement') for a float environment the
    model knows, or None (no model row, or a kind with no walker equivalent: the old guess decides)."""
    kind = model_float_kind(env)
    return FLOAT_WALK_KIND.get(kind) if kind else None


def float_env_names() -> tuple[str, ...]:
    return names_with("float", "environment")


def known_names(*roles: str) -> frozenset[str]:
    return frozenset(n for (_w, n), r in _ROWS.items() if r["role"] in roles)


# ---------------------------------------------------------------------------
# Roles that only ADD names to a static table (the consumers of DIGEST_V5_DESIGN.md "roles consumed")
# ---------------------------------------------------------------------------
#
# One rule for all of them: the model's knowledge is needed for names the paper does NOT define (a package,
# class or kernel name whose meaning lives where code cannot read it). A name the archive defines locally is
# read from its definition by the code (typeset.py, normalize's environment expansion), so a local row is
# never added to a table here: a verified row can only ADD a name, never remove a static entry, and code wins
# wherever it can read the definition itself.

def _foreign(role: str, what: str, **fields) -> tuple[str, ...]:
    """Names with this verified role whose origin is not the archive (package, class or latex-kernel), minus the
    structural environments no row may redefine (digest_forms.CORE_ENVS: document, figure, equation, ...)."""
    from src.digest_forms import CORE_ENVS
    return tuple(n for n in names_with(role, what, **fields)
                 if _ROWS[(what, n)].get("origin") != "local" and not (what == "environment" and n.rstrip("*") in CORE_ENVS))


def display_math_envs() -> dict[str, str]:
    """{environment: numbering (whole | rows | none)} for verified `math_display` environments the archive does
    not define and the static MATH_ENVS table does not list (IEEEeqnarray, empheq, ...). `numbering` is the
    model's; a row without one is read as `none` (no number is invented). Same dict object until the rows change."""
    return _display_math_cached(_VERSION)


@functools.lru_cache(maxsize=4)
def _display_math_cached(_version: int) -> dict[str, str]:
    static = _static().MATH_ENVS
    out = {}
    for n in _foreign("math_display", "environment"):
        if n in static:
            continue
        num = _ROWS[("environment", n)].get("numbering")
        out[n] = num if num in ("whole", "rows", "none") else "none"
    return out


def back_block_names(parts=("ack", "funding")) -> dict[str, tuple[str, ...]]:
    """{"environment": names, "command": names} of verified `back_block` rows whose part is one of `parts`
    (acknowledgements and funding by default) and whose name the archive does not define (a class's or package's
    `acknowledgements` block, ...): the blocks whose text `front` reads for the funding statement.
    A block the archive defines is NOT read yet: taking it as the acknowledgements changes the text `front` asks
    the model about, so a stored paper with such a block (1406.2661v1_simgraph: `thanksblock`) would need one paid
    `front` re-ask. Switch: drop the origin test below once the owner has agreed to that re-ask."""
    out: dict[str, list[str]] = {"environment": [], "command": []}
    for what in out:
        out[what] = [n for n in _foreign("back_block", what) if _ROWS[(what, n)].get("part") in parts]
    return {k: tuple(v) for k, v in out.items()}


def bibliography_envs() -> tuple[str, ...]:
    """Environments the model calls the printed bibliography (`thebibliography` and its look-alikes, a wrapper
    around it). The static BIB_ENVS stay first; these only add."""
    return names_with("bibliography", "environment")


def generated_list_commands() -> tuple[str, ...]:
    """Commands the model says print a generated list (contents, list of figures, index, glossary) that the
    archive does not define: nothing in the archive can make such a call print words of the paper, and a call
    with a braced argument keeps its words anyway (layout_only needs no words left). A command the archive
    defines is the digest's (digest_forms.generated_list_commands: its definition must name a list generator)."""
    return _foreign("generated_list", "command")


def verbatim_envs() -> tuple[str, ...]:
    """Verified `verbatim` environments the archive does not define (Verbatim variants of fancyvrb, tcblisting,
    codeblock, ...): their content is code, kept as typed. Local ones are the digest's (digest_forms)."""
    return _foreign("verbatim", "environment")


def list_envs() -> dict[str, str]:
    """{environment: base list} for verified `list` environments the archive does not define (a package's
    `tasks`, `compactitem`-like lists), base itemize | enumerate | description. Local ones: digest_forms.list_envs."""
    out = {}
    for n in _foreign("list", "environment"):
        base = _ROWS[("environment", n)].get("base")
        if base in ("itemize", "enumerate", "description"):
            out[n] = base
    return out


def proof_envs() -> tuple[str, ...]:
    """Verified `proof` environments the archive does not define (IEEEproof, ...): not the standard `proof`, whose
    reading is built into pandoc."""
    return tuple(n for n in _foreign("proof", "environment") if n.rstrip("*") != "proof")


def caption_commands() -> dict[str, int]:
    """{command: content_arg} for verified `caption` commands the archive does not define and that are not the
    standard \\caption / \\captionof (a class's \\figcaption, \\sidecaption)."""
    out = {}
    for n in _foreign("caption", "command"):
        if n in ("caption", "captionof", "subcaption", "subcaptionbox"):
            continue
        arg = _ROWS[("command", n)].get("content_arg")
        if isinstance(arg, int) and 1 <= arg <= 6:
            out[n] = arg
    return out


def subfloat_envs() -> dict[str, str]:
    """{environment: parent float kind} for verified `subfloat` environments (subfigure, subtable and any other
    panel environment the model knows); the static panel names stay first."""
    return {n: (_ROWS[("environment", n)].get("parent") or "") for n in names_with("subfloat", "environment")}


def drawing_names() -> dict[str, tuple[str, ...]]:
    """{"environment": names, "command": names} the model calls drawings (a picture, not text)."""
    return {"environment": names_with("drawing", "environment"), "command": names_with("drawing", "command")}


def drawing_candidates() -> dict[str, tuple[str, ...]]:
    """The verified `drawing` names the SECOND drawings pass (scripts/digest_drawings.py) may compile: package / class
    / kernel names only (a name the archive defines is read from its definition by code, never from the model's
    word) and not the ones the first pass (src/drawings.py, before the digest exists) already renders from the
    static table: tikzpicture, circuitikz, tikzcd, chemfig. Whether a candidate is used is code's to decide
    (digest_drawings: it compiles, and measures the result)."""
    from src.drawings import STATIC_COMMANDS, STATIC_ENVS
    return {"environment": tuple(n for n in _foreign("drawing", "environment") if n.rstrip("*") not in STATIC_ENVS),
            "command": tuple(n for n in _foreign("drawing", "command") if n not in STATIC_COMMANDS + ("schemestop",))}


def local_drawing_candidates() -> dict[str, tuple[str, ...]]:
    """The verified `drawing` names the archive DEFINES (origin local) that the static table lacks: an environment or command
    of the paper (or of its own .sty) that wraps drawing code no static table reads (`pgfpicture`, `pspicture`, `\\tikz`).
    Code cannot tell from the definition that such a name draws, so the model's row is the only claim; unlike a package
    name it is NOT enough: scripts/digest_drawings.py uses it only for a call whose compile succeeds and whose compiled
    page passes `drawings.drawing_witness`, otherwise the call stays LaTeX (DIGEST_V5_DESIGN.md, `e5`). The wrappers code
    reads itself (`drawings.drawing_wrappers`: a begin/end code holding a static drawing environment) are the first pass's
    and are left out by the caller."""
    from src.digest_forms import CORE_ENVS
    from src.drawings import STATIC_COMMANDS, STATIC_ENVS
    envs = tuple(n for n in names_with("drawing", "environment")
                 if _ROWS[("environment", n)].get("origin") == "local" and n.rstrip("*") not in STATIC_ENVS
                 and n.rstrip("*") not in CORE_ENVS)
    cmds = tuple(n for n in names_with("drawing", "command")
                 if _ROWS[("command", n)].get("origin") == "local" and n not in STATIC_COMMANDS + ("schemestop",))
    return {"environment": envs, "command": cmds}


# ---------------------------------------------------------------------------
# Set-up arguments after \begin{env} (the row field `setup_args`)
# ---------------------------------------------------------------------------
#
# `\begin{tasks}(2)`, `\begin{multicols}{2}`, `\begin{minipage}[t]{0.5\textwidth}`, `\begin{IEEEeqnarray}{rCl}`: arguments that
# set the environment up and print nothing. The model says, per environment, which argument forms follow `\begin{env}` and
# whether each prints words (`setup_args`: [{kind, prints}], in order). Code verifies the claim twice and never takes the
# model's word alone for dropping words from a count (the one direction that could hide a loss):
#   * at the facts stage (digest_facts.setup_check): the declared form follows `\begin{env}` in the paper's calls, and every
#     `prints: false` argument is set-up shaped (`is_setup_text`) in every call;
#   * at every use (`skip_setup_args`): the argument text of THIS call is set-up shaped, whatever the row says.
# Only environments the archive does not define and that code does not already read (texutil.ENV_ARGS, the structural
# CORE_ENVS) are used: a local environment's arguments are read from its definition, a static one from the static table.

_COLUMN_LETTERS = frozenset("lcrpmbXCRLSs")
_PLACEMENT_RE = re.compile(r"[htbp]{1,4}|[HF]")
_UNIT_RE = re.compile(r"(?<![A-Za-z])(?:pt|cm|mm|in|em|ex|bp|sp|mu|pc|dd|cc|nd|nc)(?![A-Za-z])")
_SETUP_MAX_CHARS = 60
_SETUP_BAD_RE = re.compile(r"\\(?:begin|end|par|item|verb|\\)(?![A-Za-z])|\$|\n\s*\n")


def is_setup_text(arg: str) -> bool:
    r"""True when an argument's text is only a count, a dimension, a placement, a column specification or a `key=value` option
    list: short, atomic and free of words a reader could see. `2`, `t`, `0.5\textwidth`, `rCl`, `box=\fbox`, `htbp`: yes;
    `Key Idea`, `Name`, `nosep`, `\textbf{Hi}`, `$x$`, anything that spans an environment: no. Command names never count as
    words (`\textwidth`), their braced text does. Used by the verifier and again at every use."""
    a = (arg or "").strip()
    if len(a) > _SETUP_MAX_CHARS or _SETUP_BAD_RE.search(a):
        return False
    t = re.sub(r"\\[A-Za-z@]+\*?|\\.", " ", a)           # command names and escaped symbols
    t = re.sub(r"[A-Za-z][A-Za-z@]*\s*=", " ", t)        # option keys (width=, box=)
    t = _UNIT_RE.sub(" ", t)                             # 3cm, 1.5em
    for tok in re.findall(r"[A-Za-z]+", t):
        if len(tok) == 1 or _PLACEMENT_RE.fullmatch(tok):
            continue
        if len(tok) <= 8 and set(tok) <= _COLUMN_LETTERS and not (len(tok) >= 3 and tok.isupper()):
            continue
        return False
    return True


def read_setup_arg(text: str, i: int, kind: str) -> tuple[str | None, int]:
    """One declared argument of `kind` at i: (its inside, the index after it), or (None, i) when that form does not follow.
    `(..)` must follow directly (a `(1)` that starts a line of text is not an argument); `[..]` and `{..}` may follow after
    spaces and line breaks, as TeX reads them. A `{..}` is only an argument when written with braces."""
    from src.texutil import match_brace, skip_ws
    n = len(text)
    if kind == "parens":
        if i < n and text[i] == "(":
            m = re.compile(r"\(([^()\n]{0,%d})\)" % _SETUP_MAX_CHARS).match(text, i)
            if m:
                return m.group(1), m.end()
        return None, i
    j = skip_ws(text, i)
    if j >= n:
        return None, i
    if kind == "optional_brackets" and text[j] == "[":
        end = match_brace(text, j, "[", "]")
        return (text[j + 1:end], end + 1) if end >= 0 else (None, i)
    if kind == "mandatory_braces" and text[j] == "{":
        end = match_brace(text, j)
        return (text[j + 1:end], end + 1) if end >= 0 else (None, i)
    return None, i


def read_setup_args(text: str, i: int, kinds) -> list[str | None]:
    """The declared argument forms read in order after position i (right after `\\begin{env}`): the inside of each, or None
    when that form is not there (an optional one may be absent; reading goes on with the next declared form)."""
    out: list[str | None] = []
    for kind in kinds:
        arg, j = read_setup_arg(text, i, kind)
        out.append(arg)
        if arg is not None:
            i = j
    return out


def _clean_setup(raw) -> tuple[tuple[str, bool], ...]:
    """The declared `setup_args` of a row as ((kind, prints), ...), or () when it is not well formed."""
    if not isinstance(raw, (list, tuple)) or not 0 < len(raw) <= MAX_SETUP_ARGS:
        return ()
    out = []
    for a in raw:
        kind, prints = (a.get("kind"), a.get("prints")) if isinstance(a, dict) else (None, None)
        if kind not in SETUP_KINDS or not isinstance(prints, bool):
            return ()
        out.append((kind, prints))
    return tuple(out)


def setup_arg_envs() -> dict[str, tuple[tuple[str, bool], ...]]:
    """{environment: ((kind, prints), ...)} for verified rows that declare at least one non-printing set-up argument, of an
    environment the archive does not define, that texutil.ENV_ARGS does not already read and that is not structural."""
    return _setup_cached(_VERSION)


@functools.lru_cache(maxsize=4)
def _setup_cached(_version: int) -> dict[str, tuple[tuple[str, bool], ...]]:
    from src.digest_forms import CORE_ENVS
    static = _static().ENV_ARGS
    out = {}
    for (what, name), r in _ROWS.items():
        if what != "environment" or r.get("origin") == "local" or name in static or name.rstrip("*") in CORE_ENVS:
            continue
        args = _clean_setup(r.get("setup_args"))
        if any(not prints for _k, prints in args):
            out[name] = args
    return out


def skip_setup_args(text: str, i: int, env: str) -> int:
    """The index after the leading non-printing set-up arguments of `\\begin{env}` (i is right after the closing brace of the
    name). Declared arguments are read in order; one that does not follow is skipped when optional (and ends the reading when
    mandatory); reading ends at the first argument that prints or whose text here is not set-up shaped (`is_setup_text`),
    and nothing after it is skipped. No row for `env`: i."""
    spec = setup_arg_envs().get(env)
    if not spec:
        return i
    for kind, prints in spec:
        arg, j = read_setup_arg(text, i, kind)
        if arg is None:
            if kind == "mandatory_braces":
                break
            continue
        if prints or not is_setup_text(arg):
            break
        i = j
    return i


_BEGIN_ENV_RE = re.compile(r"\\begin\s*\{([A-Za-z@]+\*?)\}")


def strip_setup_args(text: str) -> tuple[str, list[dict]]:
    """`text` without the non-printing set-up arguments of the environments the facts verified (`\\begin{tasks}(2)` ->
    `\\begin{tasks}`), and what was removed ([{env, text}]); the same text and [] when no row applies. Used on the raw LaTeX
    nodes pandoc could not read: they go to the model and to the word checks without text no reader sees."""
    names = setup_arg_envs()
    if not names or "\\begin" not in text:
        return text, []
    out, removed, pos = [], [], 0
    for m in _BEGIN_ENV_RE.finditer(text):
        if m.start() < pos or m.group(1) not in names:
            continue
        j = skip_setup_args(text, m.end(), m.group(1))
        if j > m.end():
            out.append(text[pos:m.end()])
            removed.append({"env": m.group(1), "text": text[m.end():j]})
            pos = j
    out.append(text[pos:])
    return "".join(out), removed


def fixed_texts() -> dict[str, str]:
    """{command: printed words} for verified `fixed_text` commands the archive does not define (a package's
    \\etal, \\ie), WITHOUT the TeX logos texutil.LOGOS already prints and only the ones the paper's own PDF
    proves: every printed word must occur, in this order, in the PDF text (the design's witness for a package
    command; a local command is read from its definition by typeset.py). No PDF, no pdftotext or a word the PDF
    does not print: the row is not used and one `facts:` line says why."""
    return _fixed_cached(_VERSION, _PAPER_ID)


_NAME_ONLY_RE = re.compile(r"[A-Za-z]+")
_PAPER_ID: str | None = None


def unprinted_arg_commands() -> frozenset[str]:
    """Commands whose first argument is NOT text, proven: the model's verified `no_print` commands the archive does not
    define, for which code finds, in every call of the paper's flattened source, a braced argument none of whose word
    sequences the paper's own PDF prints. Dropping words from the source count is the one direction that could hide a
    loss, so the model's word alone never does it: no PDF, a call without an argument, or an argument the PDF prints
    (a `\\centering {Words}` that only looks like an argument) and the command is not used. Static commands
    (texutil.NON_TEXT_ARG_COMMANDS) stay as they are."""
    return _unprinted_cached(_VERSION, _PAPER_ID)


@functools.lru_cache(maxsize=8)
def _unprinted_cached(_version: int, paper_id: str | None) -> frozenset[str]:
    t = _static()
    cand = [n for n in _foreign("no_print", "command")
            if n not in t.NON_TEXT_ARG_COMMANDS and n not in t.CITE_COMMANDS and n not in t.REF_COMMANDS
            and _NAME_ONLY_RE.fullmatch(n)]
    if not cand or not paper_id:
        return frozenset()
    from src.common import stage_dir
    from src.layout import is_layout_name
    flat_path = stage_dir(paper_id, "sources", create=False) / "main_flat.tex"
    stream = pdf_word_stream(paper_id)
    if stream is None or not flat_path.is_file():
        return frozenset()
    flat = t.split_document(flat_path.read_text(encoding="utf-8", errors="replace"))[1]
    flat = t.strip_comments(flat)
    out = set()
    for n in cand:
        if is_layout_name(n):
            continue
        groups, bad = 0, False
        for m in re.finditer(r"\\" + re.escape(n) + r"(?![A-Za-z@])\*?", flat):
            args, _end = call_args(flat, m.end(), limit=1)
            if not args:
                continue
            want = word_tokens(re.sub(r"\\[A-Za-z@]+", " ", args[0]))  # (not tex_text: it reads this very set)
            groups += 1
            if want and _in_order(want, stream):
                bad = True
                break
        if groups and not bad:
            out.add(n)
        elif bad:
            log_once(f"facts: {n} model=no_print not used (its argument words are printed in the paper's PDF)")
    return frozenset(out)


@functools.lru_cache(maxsize=8)
def _fixed_cached(_version: int, paper_id: str | None) -> dict[str, str]:
    logos = _static().LOGOS
    cand = {}
    for n in _foreign("fixed_text", "command"):
        text = " ".join(str(_ROWS[("command", n)].get("text") or "").split())
        if text and n not in logos and _NAME_ONLY_RE.fullmatch(n):
            cand[n] = text
    if not cand:
        return {}
    stream = pdf_word_stream(paper_id)
    out = {}
    for n, text in cand.items():
        want = word_tokens(text)
        if want and stream is not None and _in_order(want, stream):
            out[n] = text
        else:
            why = "no PDF to prove it" if stream is None else "the paper's PDF does not print those words"
            log_once(f"facts: {n} model=fixed_text {text!r} not used ({why})")
    return out


def word_tokens(text: str) -> list[str]:
    """Casefolded letter/digit words, ligatures and accents decomposed (what pdftotext may print differently)."""
    import unicodedata
    t = unicodedata.normalize("NFKD", text or "")
    t = "".join(c for c in t if not unicodedata.combining(c))
    return [w.casefold() for w in re.findall(r"[^\W_]+", t)]


def _in_order(want: list[str], stream: list[str]) -> bool:
    n = len(want)
    return any(stream[i:i + n] == want for i in range(len(stream) - n + 1) if stream[i] == want[0])


_PDF_WORDS: dict[str, list[str] | None] = {}


def pdf_word_stream(paper_id: str | None) -> list[str] | None:
    """The words of data/input/<id>.pdf in reading order (pdftotext -raw), or None (no id, no PDF, no pdftotext).
    Read once per process."""
    if not paper_id:
        return None
    if paper_id not in _PDF_WORDS:
        import shutil
        import subprocess
        from src.common import INPUT_DIR
        pdf = INPUT_DIR / f"{paper_id}.pdf"
        words = None
        if pdf.is_file() and shutil.which("pdftotext"):
            try:
                out = subprocess.run(["pdftotext", "-raw", str(pdf), "-"], capture_output=True, text=True, timeout=120).stdout
                words = word_tokens(out)
            except (OSError, subprocess.SubprocessError):
                words = None
        _PDF_WORDS[paper_id] = words
    return _PDF_WORDS[paper_id]


# Roles whose only consumer in a raw node (a LaTeX fragment pandoc could not read, decided by body_raw) is a one-line
# note for the reader of that node. The decision stays the model's, checked by body's own word/token gates. Only names
# of a package or class (the model's knowledge is needed there), never a static table's name (\caption, \tableofcontents,
# \vspace ...): a node the static code already reads gets no extra line, so its request does not change.
HINT_ROLES = ("caption", "drawing", "back_block", "subfloat", "proof", "generated_list", "math_display", "list",
              "verbatim", "fixed_text")
STANDARD_CAPTIONS = ("caption", "captionof", "subcaption", "subcaptionbox", "subfloat")


def _hint(r: dict) -> str:
    role = r["role"]
    if role == "caption":
        return f"a caption command; its text is argument {r.get('content_arg') or 1}"
    if role == "drawing":
        return "a drawing: picture code, not text; words inside it are labels the figure prints"
    if role == "back_block":
        return f"a back-matter block ({r.get('part') or 'other'}); its words are the paper's own"
    if role == "subfloat":
        return f"a panel of a {r.get('parent') or 'figure'}"
    if role == "proof":
        return "a proof environment"
    if role == "generated_list":
        return "prints a generated list (contents, index, glossary): none of the paper's own text"
    if role == "math_display":
        return f"display math (numbering: {r.get('numbering') or 'unknown'})"
    if role == "list":
        return f"a {r.get('base') or 'plain'} list"
    if role == "verbatim":
        return "code, kept as typed"
    return f"prints the fixed words {str(r.get('text') or '')[:60]!r}"


def _static_name(name: str) -> bool:
    """A name a static table already reads (layout, generated lists, cite/ref/front, math environments, logos)."""
    from src.layout import STATIC_GENERATED, is_layout_name
    t = _static()
    return (is_layout_name(name) or name in STATIC_GENERATED or name in t.CITE_COMMANDS or name in t.REF_COMMANDS
            or name in t.FRONT_COMMANDS or name in t.MATH_ENVS or name in t.LOGOS or name in t.VERB_ENV_NAMES)


def role_hint_lines(text: str, limit: int = 4) -> str:
    """One line per name of a raw node whose verified role is in HINT_ROLES ("ROLE \\figcaption (verified role caption:
    a caption command ...)"): a hint for the reader of the node, from facts.json. The node's own LaTeX stays the
    evidence; "" when no row applies (and always without facts)."""
    if not _ROWS or not text:
        return ""
    seen, lines = set(), []
    for m in re.finditer(r"\\begin\s*\{([A-Za-z@]+\*?)\}|\\([A-Za-z@]+)", text):
        what, name = ("environment", m.group(1)) if m.group(1) else ("command", m.group(2))
        if (what, name) in seen or name in ("begin", "end"):
            continue
        seen.add((what, name))
        r = _ROWS.get((what, name))
        if r and r["role"] in HINT_ROLES and r.get("origin") in ("package", "class") and name not in STANDARD_CAPTIONS \
                and not _static_name(name):
            lab = f"\\begin{{{name}}}" if what == "environment" else f"\\{name}"
            lines.append(f"ROLE {lab} (digest facts, verified role {r['role']}; a hint only): {_hint(r)}\n")
            if len(lines) >= limit:
                break
    return "".join(lines)


# ---------------------------------------------------------------------------
# Regexes built per paper
# ---------------------------------------------------------------------------

@functools.lru_cache(maxsize=64)
def compile_names(template: str, names: tuple[str, ...], flags: int = 0):
    """Compile `template` with the token @NAMES@ replaced by the alternation of `names`. Cached by the
    names tuple, so a paper without facts compiles the same pattern the module-level tables gave."""
    return re.compile(template.replace("@NAMES@", "|".join(re.escape(n) for n in names)), flags)


# ---------------------------------------------------------------------------
# Reading the arguments of a call (shared by the stage's checks and the consumers)
# ---------------------------------------------------------------------------

def call_args(text: str, i: int, limit: int = 6) -> tuple[list[str], int]:
    """The mandatory `{...}` arguments that follow position i (a name's end, a star already skipped), in
    order, with optional `[...]` groups between them skipped. At most `limit`; returns (args, end)."""
    from src.texutil import read_arg, skip_ws
    args: list[str] = []
    n = len(text)
    while len(args) < limit:
        opt, j = read_arg(text, i, optional=True)
        if opt is not None:
            i = j
            continue
        j = skip_ws(text, i)
        if j >= n or text[j] != "{":
            break
        arg, k = read_arg(text, j)
        if arg is None:
            break
        args.append(arg)
        i = k
    return args, i


# ---------------------------------------------------------------------------
# File
# ---------------------------------------------------------------------------

def digest_hash(digest: dict | None) -> str:
    """Hash of what facts depend on: the digest's decisions, not its bookkeeping. `written_at`, `calls`
    and the model name change when the same rows are written again; the rows below do not."""
    keep = ("macro_table", "heading_commands", "non_heading_commands", "theorems", "environments",
            "other_definitions", "external_names")
    data = {k: (digest or {}).get(k) for k in keep}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def facts_path(paper_id: str) -> Path:
    from src.common import stage_dir
    return stage_dir(paper_id, "latex_digest", create=False) / FACTS_FILE


def load_valid(paper_id: str, digest: dict | None, flat_sha: str | None = None) -> tuple[dict | None, str]:
    """(facts, "") when facts.json exists, has this schema and belongs to this digest; else (None, why)."""
    path = facts_path(paper_id)
    if not path.exists():
        return None, "no facts.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "facts.json is unreadable"
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        return None, "facts.json has another schema version"
    if digest is None:
        return None, "no latex_digest.json"
    if data.get("digest_sha256") != digest_hash(digest):
        return None, "latex_digest.json changed since the facts were asked"
    if flat_sha is not None and data.get("main_flat_sha256") not in (None, flat_sha):
        return None, "main_flat.tex changed since the facts were asked"
    return data, ""


def register_for_paper(paper_id: str, digest: dict | None) -> dict | None:
    """Stage entry point (called by digest_forms.register_for_paper): set the registry from this paper's
    facts.json when it is valid for the stored digest; else clear it (every accessor then answers with the
    static tables). Returns the facts or None."""
    global _PAPER_ID
    _PAPER_ID = paper_id
    facts, why = load_valid(paper_id, digest)
    if facts is None:
        if why not in ("no facts.json", "no latex_digest.json"):
            log_once(f"facts: ignored ({why}); re-ask with `python3 -B scripts/digest_facts.py {paper_id} --update`")
        clear()
        return None
    set_rows(facts.get("roles") or [])
    return facts
