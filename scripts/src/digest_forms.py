"""Verified readers for facts latex_digest already returns and later stages used to guess (DIGEST_V5_DESIGN.md, Phase 2).

latex_digest.json (schema 4) holds model-written rows. This module turns them into small, safe facts:

  float_envs(digest)          custom float environments: {env: {label, counter, within, form, label_from}}
  verbatim_env_names(digest)  environments whose body is code (lstnewenvironment, newminted, ...)
  list_envs(digest)           enumitem \\newlist environments: {name: base list type}
  list_env_names(digest)      the same, names only
  conditional_names(digest)   \\newif / \\newtoggle names (values: src/counters.py, Phase 4)
  generated_list_commands(digest)   non_heading_commands the model labelled generated_list
  unresolved_names(digest)    [{file, names, reason}] the digest could not resolve
  macro_meanings(digest)      {macro name: model's one-line meaning}, for prompts only

The model's text is never trusted as it stands. A row is used only when

  * the defining command (`\\<form>`) occurs in the row's verbatim `source`;
  * every name we return occurs in that `source` (or is derived from it by a fixed rule, see
    verbatim_env_names for \\newminted) and matches [A-Za-z@]+\\*? ;
  * the name is also one the row lists in `names` (the model and the source agree).

The values (label, counter, within, base type) are read from the source by code, never from the model's
own summary fields. Everything is pure: no files, no model.
"""

from __future__ import annotations

import re
from typing import Iterable

from src.texutil import read_arg

NAME_RE = re.compile(r"[A-Za-z@]+\*?")
INFO_NAME_RE = re.compile(r"[A-Za-z0-9@_.:*-]+")  # names shown in a note only (digits occur in internal names)

FLOAT_FORMS = ("DeclareFloatingEnvironment", "newfloat", "DeclareCaptionType")
VERBATIM_FORMS = ("lstnewenvironment", "DefineVerbatimEnvironment", "CustomVerbatimEnvironment",
                  "RecustomVerbatimEnvironment", "newminted", "newtcblisting", "NewTCBListing",
                  "DeclareTCBListing")
LIST_FORMS = ("newlist",)
CONDITIONAL_FORMS = ("newif", "newtoggle")
LIST_BASES = ("itemize", "enumerate", "description")  # \newlist also takes the inline forms (enumerate*)
CORE_ENVS = frozenset({"document", "figure", "table", "equation", "align", "itemize", "enumerate",
                       "description", "verbatim", "tabular", "abstract"})  # never redefined by these forms


# ---------------------------------------------------------------------------
# Row access
# ---------------------------------------------------------------------------

def _strip(name) -> str:
    return str(name or "").strip().lstrip("\\")


def _valid_name(name: str) -> bool:
    return bool(NAME_RE.fullmatch(name))


def _form_of(row: dict) -> str:
    return _strip(row.get("form"))


def _calls(digest: dict, forms: Iterable[str]):
    """(form, row, source, index just after the command) for every verified use of one of the forms.

    Verified: the row's own `form` field names the form and `\\<form>` occurs in the row's source.
    A source holding several calls (one row for two \\newlist lines) yields each of them."""
    wanted = set(forms)
    for row in (digest or {}).get("other_definitions") or []:
        if not isinstance(row, dict):
            continue
        form = _form_of(row)
        source = row.get("source")
        if form not in wanted or not isinstance(source, str):
            continue
        for m in re.finditer(r"\\" + re.escape(form) + r"(?![A-Za-z@])", source):
            yield form, row, source, m.end()


def _listed(row: dict, name: str) -> bool:
    return name in {_strip(n) for n in row.get("names") or []}


def _opt_and_args(source: str, i: int, n_args: int) -> tuple[str | None, list[str], int]:
    """[optional] then up to n_args {mandatory} groups after a command; a missing group ends the read."""
    opt, i = read_arg(source, i, optional=True)
    args: list[str] = []
    for _ in range(n_args):
        arg, j = read_arg(source, i)
        if arg is None:
            break
        args.append(arg)
        i = j
    return opt, args, i


def _split_options(opts: str | None) -> dict[str, str]:
    """key=value list at top brace level: `name={Supplementary Figure}, within=section`."""
    out: dict[str, str] = {}
    if not opts:
        return out
    parts, depth, cur = [], 0, []
    for ch in opts:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        if ch == "," and depth == 0:
            parts.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    parts.append("".join(cur))
    for part in parts:
        k, eq, v = part.partition("=")
        if not eq:
            continue
        v = v.strip()
        if v.startswith("{") and v.endswith("}"):
            v = v[1:-1]
        out[k.strip()] = v.strip()
    return out


def _clean_text(text: str) -> str:
    """A printed name as plain text: one-line, no braces. A name still holding a macro is returned empty
    (the caller then keeps its default, never a half-read name)."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if "\\" in text:
        return ""
    return text.replace("{", "").replace("}", "")


def _within(value: str) -> str:
    value = (value or "").strip()
    return "" if value.lower() in ("", "none") or not _valid_name(value) else value


# ---------------------------------------------------------------------------
# Float environments
# ---------------------------------------------------------------------------

def float_envs(digest: dict) -> dict[str, dict]:
    """{env: {label, counter, within, form, label_from}} for DeclareFloatingEnvironment, newfloat and
    DeclareCaptionType.

    label is the printed name ("Supplementary Figure"): from name=... (or the caption type's [name]), from
    a \\floatname{env}{Name} in any other_definitions source, else the environment name with a capital
    first letter (label_from "default"). counter is the env's own counter (its name, or counter=...);
    within is the counter that resets it ("" when none is written)."""
    out: dict[str, dict] = {}
    floatnames = _floatnames(digest)
    for form, row, source, i in _calls(digest, FLOAT_FORMS):
        if form == "DeclareFloatingEnvironment":
            opt, args, _ = _opt_and_args(source, i, 1)
            opts = _split_options(opt)
            name = _strip(args[0]) if args else ""
            label_text, within, counter = opts.get("name", ""), opts.get("within", ""), opts.get("counter", "")
        elif form == "newfloat":
            # \newfloat{type}{placement}{ext}[within]
            _, args, j = _opt_and_args(source, i, 3)
            name = _strip(args[0]) if args else ""
            wopt, _ = read_arg(source, j, optional=True)
            label_text, within, counter = "", wopt or "", ""
        else:  # DeclareCaptionType[options]{type}[name][list name]
            opt, args, j = _opt_and_args(source, i, 1)
            opts = _split_options(opt)
            name = _strip(args[0]) if args else ""
            nm, _ = read_arg(source, j, optional=True)
            label_text = nm or opts.get("name", "")
            within, counter = opts.get("within", ""), opts.get("counter", "")
        if not name or not _valid_name(name) or name in CORE_ENVS or name not in source or not _listed(row, name):
            continue
        label, label_from = _clean_text(label_text), "name option" if form != "newfloat" else ""
        if not label and name in floatnames:
            label, label_from = floatnames[name], "floatname"
        if not label:
            label, label_from = name[0].upper() + name[1:], "default"
        counter = _strip(counter) if _valid_name(_strip(counter)) else name
        out[name] = {"label": label, "counter": counter, "within": _within(within), "form": form,
                     "label_from": label_from}
    return out


def _floatnames(digest: dict) -> dict[str, str]:
    """{type: printed name} from \\floatname{type}{Name} written in any other_definitions source."""
    out: dict[str, str] = {}
    for row in (digest or {}).get("other_definitions") or []:
        source = row.get("source") if isinstance(row, dict) else None
        if not isinstance(source, str) or "\\floatname" not in source:
            continue
        for m in re.finditer(r"\\floatname(?![A-Za-z@])", source):
            t, j = read_arg(source, m.end())
            label, _ = read_arg(source, j)
            t = _strip(t)
            if t and _valid_name(t) and label is not None and _clean_text(label):
                out[t] = _clean_text(label)
    return out


# ---------------------------------------------------------------------------
# Verbatim and list environments
# ---------------------------------------------------------------------------

def verbatim_env_names(digest: dict) -> tuple[str, ...]:
    """Environments the document defines whose body is code: \\lstnewenvironment{name}, \\DefineVerbatimEnvironment
    {name}, \\newtcblisting{name}, and \\newminted: with [name] that name, without it `<language>code`
    (the minted rule; the one name that is derived from the source and not literally in it)."""
    names: list[str] = []
    for form, row, source, i in _calls(digest, VERBATIM_FORMS):
        if form == "newminted":
            opt, args, _ = _opt_and_args(source, i, 1)
            if opt is not None:
                name, witness = _strip(opt), _strip(opt)
            elif args:
                witness = _strip(args[0])
                name = witness + "code"
            else:
                continue
            if (not name or not _valid_name(name) or name in CORE_ENVS or witness not in source
                    or not (_listed(row, name) or _listed(row, witness))):
                continue
        else:
            _, args, _ = _opt_and_args(source, i, 1)
            name = _strip(args[0]) if args else ""
            if not name or not _valid_name(name) or name in CORE_ENVS or name not in source or not _listed(row, name):
                continue
        if name not in names:
            names.append(name)
    return tuple(names)


def verbatim_env_names_in_text(text: str) -> tuple[str, ...]:
    """The same names as verbatim_env_names, read straight from LaTeX text (no digest). The `sources` stage runs
    before any digest exists and strips `%` comments while it flattens: a `%` inside a custom code environment is
    code (`50\\%`, `# 50% done`), so the archive's own definitions are measured first. Code measures what the
    text defines; nothing here decides what a name means beyond the five definition forms."""
    forms = "|".join(VERBATIM_FORMS)
    names: list[str] = []
    text = re.sub(r"(?<!\\)%[^\n]*", "", text or "")  # a commented-out definition defines nothing
    for m in re.finditer(r"\\(" + forms + r")\*?(?![A-Za-z@])", text):
        form, i = m.group(1), m.end()
        if form == "newminted":
            opt, args, _ = _opt_and_args(text, i, 1)
            name = _strip(opt) if opt is not None else (_strip(args[0]) + "code" if args else "")
        else:
            _, args, _ = _opt_and_args(text, i, 1)
            name = _strip(args[0]) if args else ""
        if name and _valid_name(name) and name not in CORE_ENVS and name not in names:
            names.append(name)
    return tuple(names)


def list_envs(digest: dict) -> dict[str, str]:
    """{name: base type} for enumitem \\newlist{name}{type}{maxdepth}; the base type is as written
    (itemize, enumerate, description, or an inline form such as enumerate*). Only a known base is accepted."""
    out: dict[str, str] = {}
    for _form, row, source, i in _calls(digest, LIST_FORMS):
        _, args, _ = _opt_and_args(source, i, 2)
        if len(args) < 2:
            continue
        name, base = _strip(args[0]), args[1].strip()
        if (not _valid_name(name) or name in CORE_ENVS or name not in source or not _listed(row, name)
                or base.rstrip("*") not in LIST_BASES):
            continue
        out[name] = base
    return out


def list_env_names(digest: dict) -> tuple[str, ...]:
    return tuple(list_envs(digest))


# ---------------------------------------------------------------------------
# Conditionals, generated lists, unresolved names, macro meanings
# ---------------------------------------------------------------------------

def conditional_rows(digest: dict) -> list[dict]:
    """[{name, kind, source}] for \\newif\\ifX (name "ifX", the command that appears in the text; the
    switches are \\Xtrue / \\Xfalse) and \\newtoggle{X} (name "X"). No value: that comes in a later phase."""
    out: list[dict] = []
    for form, row, source, i in _calls(digest, CONDITIONAL_FORMS):
        if form == "newif":
            m = re.compile(r"\s*\\(if[A-Za-z@]+)").match(source, i)
            name = m.group(1) if m else ""
        else:
            arg, _ = read_arg(source, i)
            name = _strip(arg)
        if not name or not _valid_name(name) or name not in source or not _listed(row, name):
            continue
        item = {"name": name, "kind": "toggle" if form == "newtoggle" else "newif", "source": source}
        if item not in out:
            out.append(item)
    return out


def conditional_names(digest: dict) -> tuple[str, ...]:
    names: list[str] = []
    for r in conditional_rows(digest):
        if r["name"] not in names:
            names.append(r["name"])
    return tuple(names)


# What a generated list's definition mentions: a list-name macro (\\refname, \\contentsname, ...), a table-of-
# contents / index / bibliography command, or the list machinery of a bibliography. A cross-check on the
# model's label (REVIEW_2026-12-14 N4: `\\newcommand\\relwork{\\section{Related Work}}` labelled
# generated_list would make a real heading vanish): a definition with none of these is not accepted.
GENERATOR_MARKERS = re.compile(
    r"\\(?:refname|bibname|contentsname|listfigurename|listtablename|indexname|glossaryname|nomenclature|"
    r"abbrevname|@starttoc|tableofcontents|listoffigures|listoftables|listofalgorithms|listofschemes|printindex|"
    r"printbibliography|printnomenclature|printglossaries|printglossary|printacronyms|bibitem|list|endlist|"
    r"@biblabel|bibsection|bibliography|@mkboth|index|makeindex)(?![A-Za-z@])|thebibliography")


def generated_list_commands(digest: dict) -> tuple[str, ...]:
    """Names of non_heading_commands rows with reason generated_list (a command or environment that prints a
    generated list: bibliography, contents, index). Accepted only when the name occurs in the row's source
    and that source mentions a list generator (GENERATOR_MARKERS): the model's label alone does not make a
    command disappear from the text."""
    out: list[str] = []
    for row in (digest or {}).get("non_heading_commands") or []:
        if not isinstance(row, dict) or row.get("reason") != "generated_list":
            continue
        name, source = _strip(row.get("name")), row.get("source")
        if (name and _valid_name(name) and isinstance(source, str) and name in source
                and GENERATOR_MARKERS.search(source) and name not in out):
            out.append(name)
    return tuple(out)


def unresolved_names(digest: dict) -> list[dict]:
    """[{file, names, reason}] from the digest's `unresolved` rows (printable identifiers only; for notes, not decisions)."""
    out = []
    for row in (digest or {}).get("unresolved") or []:
        if not isinstance(row, dict):
            continue
        names = [n for n in (_strip(x) for x in row.get("names") or []) if n and INFO_NAME_RE.fullmatch(n)]
        if names:
            out.append({"file": str(row.get("file") or ""), "names": names,
                        "reason": str(row.get("reason") or "")})
    return out


def unresolved_notes(digest: dict, per_file: int = 8) -> list[str]:
    """One line per file for the status note: "latex_digest left 27 name(s) unresolved in nips14submit_e.sty
    (internal, not reached by user-level names): topfraction, textfraction, ... (+19 more)". Information
    only; no verdict depends on it."""
    by_file: dict[tuple[str, str], list[str]] = {}
    for row in unresolved_names(digest):
        bucket = by_file.setdefault((row["file"], row["reason"]), [])
        bucket.extend(n for n in row["names"] if n not in bucket)
    notes = []
    for (file, reason), names in by_file.items():
        shown = ", ".join(names[:per_file]) + (f", ... (+{len(names) - per_file} more)" if len(names) > per_file else "")
        notes.append(f"latex_digest left {len(names)} name(s) unresolved in {file or '(no file)'}"
                     + (f" ({reason})" if reason else "") + f": {shown}")
    return notes


def macro_meanings(digest: dict) -> dict[str, str]:
    """{macro name: meaning} from macro_table. The meaning is the model's note, kept only when the
    row's name is a valid name that occurs in the row's own source; use it as a hint, never as a decision."""
    out: dict[str, str] = {}
    for row in (digest or {}).get("macro_table") or []:
        if not isinstance(row, dict):
            continue
        name, meaning, source = _strip(row.get("name")), str(row.get("meaning") or "").strip(), row.get("source")
        if name and meaning and _valid_name(name) and isinstance(source, str) and name in source:
            out[name] = re.sub(r"\s+", " ", meaning)[:200]
    return out


# ---------------------------------------------------------------------------
# Per-process registry for stage scripts
# ---------------------------------------------------------------------------

_REGISTERED_FLOATS: dict[str, dict] = {}


def registered_float_envs() -> dict[str, dict]:
    """float_envs of the digest this process registered (register_for_paper); {} before or without one.
    Name checks deep inside integrity / fidelity read it instead of taking a digest argument."""
    return _REGISTERED_FLOATS


def set_registered_float_envs(envs: dict[str, dict] | None) -> None:
    global _REGISTERED_FLOATS
    _REGISTERED_FLOATS = dict(envs or {})


def register_registries(digest: dict | None) -> None:
    """Set the process registries that depend on the digest AND the verified facts, in ONE place: both
    `register_for_paper` (every stage that reads the digest) and `inventory.register_facts` (the stage that
    runs before it, and again when facts rebuild it) call this, so the same digest and facts always give the
    same registry:

      * texutil's extra verbatim environments = the digest's (`verbatim_env_names`) UNION the model's verified
        `verbatim` environments from packages/classes (src/facts.py);
      * layout's generated-list commands = the digest's verified rows UNION the model's verified `generated_list`
        commands from packages/classes;
      * registered_float_envs() = the digest's float environments."""
    from src.layout import set_generated_list_commands
    from src import facts
    from src.texutil import extra_verbatim_envs, register_digest_verbatim, set_extra_verbatim_envs
    digest = digest if isinstance(digest, dict) else None
    register_digest_verbatim(digest)
    set_registered_float_envs(float_envs(digest or {}))
    set_generated_list_commands(generated_list_commands(digest or {}) + tuple(facts.generated_list_commands()))
    set_extra_verbatim_envs(extra_verbatim_envs() + facts.verbatim_envs())


def register_for_paper(paper_id: str) -> dict | None:
    """Stage entry point: read 03_latex_digest/latex_digest.json when it exists and set this process's
    registries from it: texutil's extra verbatim environments (lstnewenvironment, \\newminted, ...) and
    registered_float_envs(), layout's generated-list commands and src/facts.py's role registry (digest_facts.py's
    03_latex_digest/facts.json, when it belongs to this digest). Returns the digest (None when there is none: the defaults stay). Call once
    at the start of a stage's main(). Pipeline stages are separate processes, so a registry never leaks
    from one paper to the next. The verbatim / generated-list / float registries are `register_registries`."""
    from src.common import read_json, stage_dir
    path = stage_dir(paper_id, "latex_digest", create=False) / "latex_digest.json"
    digest = None
    if path.exists():
        try:
            digest = read_json(path)
        except (OSError, ValueError):
            digest = None
    digest = digest if isinstance(digest, dict) else None
    from src import facts  # the model's verified roles (cite/ref/front/float names); cleared without a valid facts.json
    facts.register_for_paper(paper_id, digest)
    register_registries(digest)
    from src import counters  # the model's verified counter formats and conditional values; cleared without a valid counters.json
    counters.register_for_paper(paper_id, digest)
    from src import style  # the model's verified cite style, reference names and printed words; cleared without a valid style.json
    style.register_for_paper(paper_id, digest)
    from src import typeset  # the digest's macro rules: which macros / environments the source readers expand
    typeset.register_digest(digest)
    return digest
