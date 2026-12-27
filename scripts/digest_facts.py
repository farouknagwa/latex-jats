#!/usr/bin/env python3
"""03_latex_digest/facts.json: the model decides the ROLE of every command/environment name the body uses,
code verifies each answer against the paper (DIGEST_V5_DESIGN.md, Phase 3).

    python3 -B scripts/digest_facts.py 1406.2661v1            # ask (paid) unless facts.json is valid
    python3 -B scripts/digest_facts.py 1406.2661v1 --update   # ask again
    python3 -B scripts/digest_facts.py 1406.2661v1 --estimate # names, tokens and projected cost; no call
    python3 -B scripts/digest_facts.py 1406.2661v1 --no-model # reuse facts.json, else skip (LATEX_JATS_NO_MODEL=1 too)
    python3 -B scripts/pipeline.py 1406.2661v1 --only facts   # the same, as a pipeline stage

Runs right after latex_digest (pipeline stage `facts`, same output folder). One model call per 120 names
(`item = "facts"`), through the same `llm.ask` as latex_digest: thinking level from config.json
(`thinking.per_call.facts`), cost ledger (no cap), replay of an identical earlier request at $0,
fix rounds (a rejected reply goes back with its problems, at most 3 attempts).

What is asked: every command and environment the paper calls (the body after \\begin{document} and the
top-level calls of the preamble, where front matter is written; outside verbatim; math spans left out for
commands; the insides of definitions left out) except names the digest already decided (heading_commands,
non_heading_commands, theorems). What comes back is a row per name with a role (`citation`, `reference`,
`front`, `float`, ... see src/facts.py) and its role fields. Code checks each row:

  * every asked name exactly once, no other name;
  * origin: `local` names are defined in the archive, `package`/`class` names name a loaded package or class;
  * citation: the key_arg group holds bibliography keys (.bib/.bbl/thebibliography) in >= 1 call;
    conversely a command whose argument is a bibliography key in every call but is not `citation` is advised;
  * reference: the label_arg group holds \\label keys in >= 1 call;
  * front / caption / graphic: content_arg / file_arg exists in the calls (and a graphic file resolves);
  * float, proof, verbatim, list: environments only;
  * fixed_text: for a local name, the words occur in its definition.

A row that fails goes back in a fix round. A row still failing after the rounds is DROPPED from use (listed
under `dropped`); the consumer then falls back to today's tables for that name, never to a guessed default.

Output: 03_latex_digest/facts.json {schema_version 1, digest_sha256, main_flat_sha256, roles, dropped, ...}.
A changed latex_digest.json (its decisions, not its timestamp) invalidates the file. Consumers read it only
through src/facts.py; a paper without a valid facts.json behaves exactly as before.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from pydantic import BaseModel, Field  # noqa: E402

from src import facts as F  # noqa: E402
from src.common import DEFAULT_MODEL, THINKING_LEVELS, need, read_json, rel, stage_dir, write_json  # noqa: E402
from src.config import thinking_for  # noqa: E402
from src.texutil import HEADING_COMMANDS, read_arg, scan_math, split_document  # noqa: E402

STEP = "facts"
PROMPT_STAGE = "latex_digest/facts"
DEFAULT_THINKING = thinking_for(STEP)
THINK_ALLOWANCE = {"minimal": 8000, "low": 12000, "medium": 24000, "high": 65536}
NAMES_PER_CALL = 120
MAX_ATTEMPTS = 3          # fix rounds: a rejected reply is asked again with its problems, at most this often
TOKENS_PER_ROW = 150      # output estimate per row (a row with its role fields is about 40-70 tokens)
EXAMPLES_PER_NAME = 2
EXAMPLE_CHARS = 160
DEF_CHARS = 700
MAX_CALLS_KEPT = 200      # call sites measured per name

Role = Literal[
    "text", "math", "formatting", "no_print", "citation", "reference", "front", "back_block", "float",
    "subfloat", "caption", "proof", "math_display", "verbatim", "list", "graphic", "drawing",
    "bibliography", "generated_list", "fixed_text", "other",
]
CiteForm = Literal["paren", "text", "author", "year", "number", "nocite", "other"]
RefForm = Literal["plain", "page", "name", "auto", "cref", "Cref", "sub", "range"]
Part = Literal["title", "subtitle", "author", "affiliation", "address", "email", "orcid", "thanks", "abstract",
               "keywords", "date", "msc", "pacs", "running_head", "funding", "other",
               "ack", "data", "code", "coi", "contrib"]
FloatKind = Literal["figure", "table", "algorithm", "listing", "scheme", "chart", "other"]
Origin = Literal["local", "package", "class", "latex-kernel"]
ENV_ONLY_ROLES = ("float", "proof", "verbatim", "list")
SetupKind = Literal["optional_brackets", "mandatory_braces", "parens"]
HEAD_CHARS = 200          # source kept after each \begin{env}: where its set-up arguments are read


class SetupArg(BaseModel):
    kind: SetupKind = Field(description="the form of the argument: [..] optional_brackets, {..} mandatory_braces, (..) parens")
    prints: bool = Field(description="true when the argument's own text is printed words; false when it only sets the environment up")


class RoleRow(BaseModel):
    name: str = Field(description="the command name without the backslash, or the environment name")
    what: Literal["command", "environment"]
    role: Role
    origin: Origin
    package: str = Field(default="", max_length=80, description=(
        "origin package/class: the name exactly as the document (or a loaded local file) loads it; empty for "
        "local and latex-kernel"))
    cite_form: CiteForm | None = Field(default=None, description="role citation: how the citation prints")
    key_arg: int | None = Field(default=None, ge=1, le=6, description=(
        "role citation: which mandatory {argument} holds the bibliography keys (1 = first; [optional] arguments "
        "are not counted)"))
    ref_form: RefForm | None = Field(default=None, description="role reference: what the reference prints")
    label_arg: int | None = Field(default=None, ge=1, le=6, description=(
        "role reference: which mandatory {argument} holds the \\label key(s)"))
    part: Part | None = Field(default=None, description=(
        "role front: title|subtitle|author|affiliation|address|email|orcid|thanks|abstract|keywords|date|msc|"
        "pacs|running_head|funding|other; role back_block: ack|funding|data|code|coi|contrib|other"))
    content_arg: int | None = Field(default=None, ge=1, le=6, description=(
        "role front or caption: which mandatory {argument} holds the printed text"))
    float_kind: FloatKind | None = Field(default=None, description="role float: what the float is")
    parent: FloatKind | None = Field(default=None, description="role subfloat: the kind of float it sits in")
    counter: str = Field(default="", max_length=60, description="roles float and subfloat: the counter it steps")
    printed_name: str = Field(default="", max_length=60, description="role float: the word printed before the number")
    numbering: Literal["whole", "rows", "none"] | None = Field(default=None, description=(
        "role math_display: one number for the whole environment, one per row, or none"))
    base: Literal["itemize", "enumerate", "description"] | None = Field(default=None, description="role list")
    file_arg: int | None = Field(default=None, ge=1, le=6, description="role graphic: which {argument} names the file")
    text: str = Field(default="", max_length=200, description="role fixed_text: the words the name prints")
    note: str = Field(default="", max_length=200, description="one line; only when the role is other")
    setup_args: list[SetupArg] = Field(default_factory=list, max_length=4, description=(
        "environments only, optional: the arguments written right after \\begin{env}, in order, each as kind + prints "
        "(prints false = a count, a dimension, a column spec, an option list: nothing a reader sees). Leave empty "
        "unless the calls show such arguments and you are sure what they do"))


class DigestFacts(BaseModel):
    roles: list[RoleRow] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# What the paper contains (code's measurement)
# ---------------------------------------------------------------------------

BEGIN_RE = re.compile(r"\\begin\s*\{([A-Za-z@*]+)\}")
CS_RE = re.compile(r"\\([A-Za-z@]+)")
LABEL_RE = re.compile(r"\\label\s*\{([^}]*)\}")
BIBITEM_RE = re.compile(r"\\bibitem\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
BIBTEX_KEY_RE = re.compile(r"@(?!comment\b|string\b|preamble\b)[A-Za-z]+\s*[{(]\s*([^,\s{}()]+)\s*,", re.I)
BBL_KEY_RE = re.compile(r"\\(?:entry|bib)\s*\{([^}]*)\}\s*\{")  # biblatex \entry{key}{type}, amsrefs \bib{key}{type}
GRAPHIC_EXTS = ("", ".pdf", ".png", ".jpg", ".jpeg", ".eps", ".svg", ".tif", ".tiff", ".gif", ".tex", ".bmp")


@dataclass
class NameInfo:
    name: str
    what: str
    calls: list[list[str]] = field(default_factory=list)   # mandatory arguments of each call (up to 6)
    n_calls: int = 0
    examples: list[str] = field(default_factory=list)
    heads: list[str] = field(default_factory=list)         # environments: the source right after each \\begin{env} (HEAD_CHARS)
    defs: list[str] = field(default_factory=list)          # local definitions, verbatim
    in_preamble: bool = False                              # also called in the preamble (front matter lives there)


@dataclass
class Paper:
    """Everything the checks compare a row with."""
    names: dict[tuple[str, str], NameInfo]
    bib_keys: set[str]
    labels: set[str]
    load_names: dict[str, str]
    local_cmds: set[str]
    local_envs: set[str]
    files: set[str]


def _strip_math(text: str) -> str:
    chars = list(text)
    for s in scan_math(text):
        for i in range(s.start, min(s.end, len(chars))):
            if chars[i] != "\n":
                chars[i] = " "
    return "".join(chars)


def body_census(flat: str, sites: list) -> tuple[str, set[str], set[str], set[str]]:
    """(text, commands, environments, commands called in the preamble).

    text is the preamble followed by the body, definition sites blanked and verbatim removed (the census
    latex_digest checks coverage with). Commands are counted outside math spans only: a formula's \\frac and
    \\alpha need no role here; environments include every math environment. The preamble's top-level calls
    count too: front matter is written there (\\title, \\author, \\emailAdd, \\abstract); the insides of
    definitions do not (their sites are blanked)."""
    import latex_digest as D  # noqa: PLC0415
    pre, body, body_off = split_document(flat)
    chars = list(pre)
    for st in sites:
        if st.file == "main_flat.tex" and st.start < len(chars):
            for i in range(max(0, st.start), min(len(chars), max(st.start, st.end))):
                chars[i] = " "
    pre_text = D._strip_verbatim("".join(chars)).replace("\\\\", "  ")
    body_text = D._strip_verbatim(D._blank_body_sites(body, body_off, sites)).replace("\\\\", "  ")
    envs = {m.group(1) for m in BEGIN_RE.finditer(body_text)}
    skip = {"begin", "end"}
    pre_cmds = {n for n in CS_RE.findall(pre_text) if "@" not in n and n not in skip}
    cmds = {n for n in CS_RE.findall(_strip_math(body_text)) if "@" not in n and n not in skip} | pre_cmds
    return pre_text + "\n" + body_text, cmds, envs, pre_cmds


def digest_decided(digest: dict) -> tuple[set[str], set[str]]:
    """(command names, environment names) the digest already decided: heading and non-heading commands,
    theorem environments, the 7 standard headings."""
    cmds = set(HEADING_COMMANDS)
    cmds |= {h.get("name") for h in digest.get("heading_commands") or [] if h.get("name")}
    cmds |= {h.get("name") for h in digest.get("non_heading_commands") or [] if h.get("name")}
    envs = {t.get("env") for t in digest.get("theorems") or [] if t.get("env")}
    envs |= {e.rstrip("*") for e in envs}
    return cmds, envs


def local_names(digest: dict, sites: list, loaded_stems: set[str]) -> tuple[set[str], set[str]]:
    """(commands, environments) the archive defines: digest rows and the locator's sites in loaded files."""
    import latex_digest as D  # noqa: PLC0415
    cmds = {m.get("name") for m in digest.get("macro_table") or [] if m.get("name")}
    cmds |= {h.get("name") for h in digest.get("heading_commands") or []
             if h.get("name") and h.get("origin") != "class-knowledge"}
    cmds |= set((digest.get("sty_macros") or {}).get("accepted", {}) if isinstance(digest.get("sty_macros"), dict) else ())
    envs = {e.get("name") for e in digest.get("environments") or [] if e.get("name")}
    envs |= {t.get("env") for t in digest.get("theorems") or [] if t.get("env")}
    for o in digest.get("other_definitions") or []:
        names = {D._strip_name(n) for n in o.get("names") or [] if D._strip_name(n)}
        if o.get("what") in ("environment", "theorem"):
            envs |= names
        else:
            cmds |= names
    for s in sites:
        if not D._in_loaded(s.file, loaded_stems):
            continue
        (cmds if s.group == "macro" else envs).add(s.name)
    envs |= {e.rstrip("*") for e in envs}
    return {c for c in cmds if c}, {e for e in envs if e}


def definitions(digest: dict, sites: list) -> dict[tuple[str, str], list[str]]:
    """(what, name) -> the verbatim local definitions (at most 2, DEF_CHARS each)."""
    import latex_digest as D  # noqa: PLC0415
    out: dict[tuple[str, str], list[str]] = {}

    def add(what: str, name: str, source: str) -> None:
        name = D._strip_name(name)
        source = (source or "").strip()
        if not name or not source:
            return
        have = out.setdefault((what, name), [])
        if source not in have and len(have) < 2:
            have.append(source[:DEF_CHARS])

    for m in digest.get("macro_table") or []:
        add("command", m.get("name"), m.get("source"))
    for h in digest.get("heading_commands") or []:
        add("command", h.get("name"), h.get("source"))
    for e in digest.get("environments") or []:
        add("environment", e.get("name"), e.get("source"))
    for o in digest.get("other_definitions") or []:
        what = "environment" if o.get("what") in ("environment", "theorem") else "command"
        for n in o.get("names") or []:
            add(what, n, o.get("source"))
    for s in sites:
        add("command" if s.group == "macro" else "environment", s.name, s.source)
    return out


def measure_calls(text: str, infos: dict[tuple[str, str], NameInfo]) -> None:
    """Fill calls / n_calls / examples of every command and environment from the body text."""
    for (what, name), info in infos.items():
        if what == "command":
            pat = re.compile(r"\\" + re.escape(name) + r"(?![A-Za-z@])(\*?)")
        else:
            pat = re.compile(r"\\begin\s*\{" + re.escape(name) + r"\}")
        for m in pat.finditer(text):
            info.n_calls += 1
            if len(info.calls) >= MAX_CALLS_KEPT:
                continue
            args, end = F.call_args(text, m.end())
            info.calls.append(args)
            if what == "environment":
                info.heads.append(text[m.end():m.end() + HEAD_CHARS])
            if len(info.examples) < EXAMPLES_PER_NAME:
                ex = " ".join(text[m.start():end].split())
                if ex not in info.examples:
                    info.examples.append(ex[:EXAMPLE_CHARS])


def bib_key_set(flat: str, files_dir: Path | None) -> set[str]:
    keys = {k.strip() for m in BIBITEM_RE.finditer(flat) for k in [m.group(1)] if k.strip()}
    keys |= {m.group(1).strip() for m in BBL_KEY_RE.finditer(flat)}
    if files_dir is not None and files_dir.is_dir():
        for p in sorted(files_dir.rglob("*")):
            if not p.is_file() or p.suffix.lower() not in (".bib", ".bbl", ".ltb"):
                continue
            try:
                t = p.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            keys |= {m.group(1).strip() for m in BIBTEX_KEY_RE.finditer(t)} if p.suffix.lower() == ".bib" else set()
            keys |= {m.group(1).strip() for m in BIBITEM_RE.finditer(t)}
            keys |= {m.group(1).strip() for m in BBL_KEY_RE.finditer(t)}
    return {k for k in keys if k}


def archive_files(files_dir: Path | None) -> set[str]:
    if files_dir is None or not files_dir.is_dir():
        return set()
    return {str(p.relative_to(files_dir)) for p in files_dir.rglob("*") if p.is_file()}


def build_paper(pid: str) -> tuple[Paper, dict, str, Path | None, list, dict[str, str]]:
    """(measured paper, digest, flat text, files_dir, sites, local_texts) for the stored digest."""
    import latex_digest as D  # noqa: PLC0415
    from src.drawings import PRE_FLAT  # noqa: PLC0415
    sources_dir = stage_dir(pid, "sources", create=False)
    # the flat file as the names were first seen: the second drawings pass (digest_drawings.py) replaces the calls it
    # renders in main_flat.tex and keeps the text before that beside it, so a rerun asks about the same names
    pre = sources_dir / PRE_FLAT
    flat = (pre if pre.is_file() else need(sources_dir / "main_flat.tex", "sources")).read_text(encoding="utf-8")
    files_dir = stage_dir(pid, "sources", create=False) / "files"
    files_dir = files_dir if files_dir.is_dir() else None
    digest = read_json(need(stage_dir(pid, "latex_digest", create=False) / "latex_digest.json", "latex_digest"))
    local_texts = D.file_texts(flat, files_dir)
    loaded = D.scan_loaded_files(flat, files_dir)
    loaded_stems = set(loaded)
    load_names = D.load_command_names(flat, local_texts, loaded_stems)
    sites = D.locate_all(flat, local_texts)
    text, cmds, envs, pre_cmds = body_census(flat, sites)
    d_cmds, d_envs = digest_decided(digest)
    asked = [("command", n) for n in sorted(cmds - d_cmds)] + \
            [("environment", n) for n in sorted(envs - d_envs - {"document"}) if n.rstrip("*") not in d_envs]
    defs = definitions(digest, sites)
    infos = {(w, n): NameInfo(n, w, defs=list(defs.get((w, n.rstrip("*")), defs.get((w, n), [])))) for w, n in asked}
    measure_calls(text, infos)
    for (w, n), info in infos.items():
        info.in_preamble = w == "command" and n in pre_cmds
    lc, le = local_names(digest, sites, loaded_stems)
    paper = Paper(names=infos, bib_keys=bib_key_set(flat, files_dir), labels={m.group(1).strip() for m in LABEL_RE.finditer(flat)},
                  load_names=load_names, local_cmds=lc, local_envs=le, files=archive_files(files_dir))
    return paper, digest, flat, files_dir, sites, local_texts


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

def key(what: str, name: str) -> str:
    return f"{what}:{name}"


def label_of(what: str, name: str) -> str:
    return f"\\{name}" if what == "command" else f"\\begin{{{name}}}"


def _group_tokens(arg: str) -> list[str]:
    return [t.strip() for t in arg.split(",")]


def _is_keys(arg: str, pool: set[str]) -> bool:
    toks = _group_tokens(arg)
    return bool(toks) and all(t and t in pool for t in toks)


def file_resolves(arg: str, files: set[str]) -> bool:
    a = arg.strip().strip('"').lstrip("./")
    if not a:
        return False
    base = {Path(f).name for f in files}
    stems = {str(Path(f).with_suffix("")) for f in files} | {Path(f).stem for f in files}
    for ext in GRAPHIC_EXTS:
        cand = a + ext
        if cand in files or Path(cand).name in base:
            return True
    return a in stems or Path(a).stem in stems


def row_problems(r: RoleRow, info: NameInfo, paper: Paper) -> tuple[list[str], str]:
    """(problems, witness) for one row of a name that was asked."""
    lab = label_of(r.what, r.name)
    probs: list[str] = []
    witness = ""
    max_args = max((len(c) for c in info.calls), default=0)

    # origin
    base = r.name.rstrip("*")
    local = (base in paper.local_cmds) if r.what == "command" else (base in paper.local_envs or r.name in paper.local_envs)
    if r.origin == "local":
        if not local:
            probs.append(f"{lab}: origin local, but nothing in main_flat.tex or a loaded local file defines it "
                         f"(a name from a package or class has origin package/class/latex-kernel)")
    else:
        if r.origin in ("package", "class") and not local:
            pkg = (r.package or "").strip()
            if not pkg:
                probs.append(f"{lab}: origin {r.origin} needs the {r.origin} name in package")
            elif pkg not in paper.load_names:
                probs.append(f"{lab}: {r.origin} {pkg!r} is not loaded by \\documentclass, \\usepackage, "
                             f"\\RequirePackage or \\LoadClass (see LOADED CLASSES AND PACKAGES)")

    if r.role in ENV_ONLY_ROLES and r.what != "environment":
        probs.append(f"{lab}: role {r.role} is for environments; this is a command")

    if r.role == "citation":
        if r.key_arg is None or r.cite_form is None:
            probs.append(f"{lab}: role citation needs cite_form and key_arg")
        elif r.what != "command":
            probs.append(f"{lab}: role citation is for commands")
        elif r.key_arg > max_args:
            probs.append(f"{lab}: key_arg {r.key_arg}, but no call has {r.key_arg} mandatory {{argument}}s "
                         f"(at most {max_args}; [optional] arguments are not counted). Examples: {'; '.join(info.examples)}")
        elif paper.bib_keys:
            hits = [c for c in info.calls if len(c) >= r.key_arg and _is_keys(c[r.key_arg - 1], paper.bib_keys)]
            if not hits:
                seen = ", ".join(c[r.key_arg - 1].strip()[:40] for c in info.calls[:3] if len(c) >= r.key_arg)
                probs.append(f"{lab}: argument {r.key_arg} is not a bibliography key group in any of its "
                             f"{info.n_calls} call(s) (arguments seen: {seen or 'none'}); the keys of a citation are "
                             f"keys of the paper's .bib/.bbl/thebibliography")
            else:
                witness = f"argument {r.key_arg} holds bibliography keys in {len(hits)} of {len(info.calls)} call(s)"
        else:
            witness = "unchecked: the archive has no bibliography keys"
    elif r.role == "reference":
        if r.label_arg is None or r.ref_form is None:
            probs.append(f"{lab}: role reference needs ref_form and label_arg")
        elif r.what != "command":
            probs.append(f"{lab}: role reference is for commands")
        elif r.label_arg > max_args:
            probs.append(f"{lab}: label_arg {r.label_arg}, but no call has {r.label_arg} mandatory {{argument}}s "
                         f"(at most {max_args}). Examples: {'; '.join(info.examples)}")
        elif paper.labels:
            hits = [c for c in info.calls if len(c) >= r.label_arg and _is_keys(c[r.label_arg - 1], paper.labels)]
            if not hits:
                seen = ", ".join(c[r.label_arg - 1].strip()[:40] for c in info.calls[:3] if len(c) >= r.label_arg)
                probs.append(f"{lab}: argument {r.label_arg} is not a \\label key group in any of its "
                             f"{info.n_calls} call(s) (arguments seen: {seen or 'none'})")
            else:
                witness = f"argument {r.label_arg} holds \\label keys in {len(hits)} of {len(info.calls)} call(s)"
        else:
            witness = "unchecked: the paper has no \\label"
    elif r.role in ("front", "back_block"):
        allowed = F.FRONT_PARTS if r.role == "front" else F.BACK_PARTS
        if r.part is None or r.part not in allowed:
            probs.append(f"{lab}: role {r.role} needs part, one of {', '.join(allowed)}")
        if r.role == "front":
            if r.content_arg is None and r.what == "command":
                probs.append(f"{lab}: role front needs content_arg (which mandatory argument holds the text); "
                             f"a command that only starts the title block (\\maketitle) is role no_print")
            elif r.what == "command" and r.content_arg is not None and r.content_arg > max_args:
                probs.append(f"{lab}: content_arg {r.content_arg}, but no call has {r.content_arg} mandatory "
                             f"{{argument}}s (at most {max_args}). Examples: {'; '.join(info.examples)}")
    elif r.role == "caption":
        if r.content_arg is None:
            probs.append(f"{lab}: role caption needs content_arg")
        elif r.what == "command" and r.content_arg > max_args:
            probs.append(f"{lab}: content_arg {r.content_arg} exceeds the arguments of its calls (at most {max_args})")
    elif r.role == "float":
        if r.float_kind is None:
            probs.append(f"{lab}: role float needs float_kind")
    elif r.role == "graphic":
        if r.file_arg is None:
            probs.append(f"{lab}: role graphic needs file_arg")
        elif r.file_arg > max_args:
            probs.append(f"{lab}: file_arg {r.file_arg} exceeds the arguments of its calls (at most {max_args})")
        elif paper.files and not any(len(c) >= r.file_arg and file_resolves(c[r.file_arg - 1], paper.files)
                                     for c in info.calls):
            probs.append(f"{lab}: argument {r.file_arg} names no file of the archive in any call "
                         f"(arguments seen: {', '.join(c[r.file_arg - 1].strip()[:40] for c in info.calls[:3] if len(c) >= r.file_arg) or 'none'})")
    elif r.role == "fixed_text":
        if not r.text.strip():
            probs.append(f"{lab}: role fixed_text needs text, the words it prints")
        elif info.defs:
            words = [w for w in re.findall(r"[A-Za-z0-9]+", r.text)]
            blob = " ".join(info.defs)
            if words and not all(w in blob for w in words):
                probs.append(f"{lab}: fixed_text {r.text!r} does not occur in the local definition")
    elif r.role == "other" and not r.note.strip():
        probs.append(f"{lab}: role other needs a note (one line)")

    # converse of the citation check: a key group in every call, role not citation (asked once, then accepted)
    if (r.role not in ("citation", "bibliography", "generated_list") and r.what == "command"
            and paper.bib_keys and info.calls and r.name not in F._static().CITE_COMMANDS):
        for g in range(1, min(3, max_args) + 1):
            if all(len(c) >= g and _is_keys(c[g - 1], paper.bib_keys) for c in info.calls):
                probs.append(f"advice: {lab}: argument {g} is a bibliography key group in all {len(info.calls)} "
                             f"call(s) but its role is {r.role}; if it cites, give role citation (cite_form, "
                             f"key_arg {g}), otherwise keep your answer")
                break
    return probs, witness


def setup_check(r: RoleRow, info: NameInfo) -> tuple[list[SetupArg], str]:
    r"""(the row's `setup_args` as verified, a witness or the reason they were dropped). The model's claim about the arguments
    after `\begin{env}` is kept only when the paper agrees, whole or not at all (a part that fails is unknown, never guessed):

      * only an environment has set-up arguments;
      * every declared form follows `\begin{env}` in the paper's calls: a mandatory `{..}` in EVERY call, an optional
        `[..]` / `(..)` in at least one (reading goes in the declared order);
      * a `prints: false` argument is set-up shaped (src/facts.is_setup_text: a count, a dimension, a placement, a column
        specification, an option list; no word a reader could see) in every call the stage kept (at most MAX_CALLS_KEPT).
    A `prints: true` argument only has to follow. At every use, src/facts.skip_setup_args checks the text of that call again,
    so a row that is wrong for a call it did not see still drops nothing a reader sees."""
    if not r.setup_args:
        return [], ""

    def out(why: str) -> tuple[list[SetupArg], str]:
        return [], f"setup_args dropped: {why}"

    if r.what != "environment":
        return out("only an environment has set-up arguments after \\begin")
    if not info.heads:
        return out("no call of the environment was measured")
    kinds = [a.kind for a in r.setup_args]
    seen = [0] * len(kinds)
    for head in info.heads:
        for idx, (a, val) in enumerate(zip(r.setup_args, F.read_setup_args(head, 0, kinds))):
            if val is None:
                if a.kind == "mandatory_braces":
                    return out(f"argument {idx + 1} (mandatory_braces) does not follow \\begin{{{r.name}}} in a call: "
                               f"{' '.join(head[:50].split())!r}")
                continue
            seen[idx] += 1
            if not a.prints and not F.is_setup_text(val):
                return out(f"argument {idx + 1} is declared prints false, but {' '.join(val.split())[:40]!r} is not a count, "
                           f"a dimension, a placement, a column specification or an option list")
    for idx, n in enumerate(seen):
        if not n:
            return out(f"argument {idx + 1} ({kinds[idx]}) never follows \\begin{{{r.name}}} in the paper's calls")
    shown = ", ".join(f"{a.kind} {'prints' if a.prints else 'sets up'}" for a in r.setup_args)
    return list(r.setup_args), f"setup_args verified in {len(info.heads)} call(s): {shown}"


def verify(rows: list[RoleRow], asked: list[tuple[str, str]], paper: Paper) -> tuple[dict[str, list[str]], list[str], dict[str, str]]:
    """(problems per row key, problems about the reply as a whole, witness per row key)."""
    per: dict[str, list[str]] = {}
    whole: list[str] = []
    wit: dict[str, str] = {}
    want = set(asked)
    seen: dict[tuple[str, str], int] = {}
    for r in rows:
        k = (r.what, r.name.strip().lstrip("\\"))
        seen[k] = seen.get(k, 0) + 1
    for k, n in seen.items():
        if k not in want:
            whole.append(f"{label_of(*k)}: not in the list of names asked; return rows only for the names listed")
        elif n > 1:
            whole.append(f"{label_of(*k)}: {n} rows; every name gets exactly one row")
    missing = [k for k in asked if k not in seen]
    if missing:
        names = ", ".join(label_of(*k) for k in missing[:40])
        whole.append(f"missing rows for {len(missing)} name(s): {names}" + (" ..." if len(missing) > 40 else ""))
    for r in rows:
        k = (r.what, r.name.strip().lstrip("\\"))
        if k not in want or seen[k] > 1:
            continue
        base_name = k[1].rstrip("*")
        is_local = (base_name in paper.local_cmds) if r.what == "command" else (
            base_name in paper.local_envs or k[1] in paper.local_envs)
        if is_local and r.origin != "local":  # the archive's own text decides (a .sty in the archive is local)
            r.origin, r.package = "local", ""
        probs, w = row_problems(r.model_copy(update={"name": k[1]}), paper.names[k], paper)
        if probs:
            per[key(*k)] = probs
        if w:
            wit[key(*k)] = w
    return per, whole, wit


def merge_kept(good: list[dict], dropped: list[dict], kept: dict) -> tuple[list[dict], list[dict]]:
    """Rows that verified in an earlier attempt win over a later attempt that dropped or changed them."""
    have = {(r["what"], r["name"]) for r in good}
    out = [kept.get((r["what"], r["name"]), r) for r in good]
    for k, row in kept.items():
        if k not in have:
            out.append(row)
    dropped = [d for d in dropped if (d["what"], d["name"]) not in kept]
    return out, dropped


def problems_of(rows, asked, paper) -> list[str]:
    per, whole, _ = verify(rows, asked, paper)
    return whole + [p for ps in per.values() for p in ps]


def accepted_rows(rows: list[RoleRow], asked, paper) -> tuple[list[dict], list[dict]]:
    """(verified rows as dicts with their witness, dropped [{name, what, problems}]). A row that fails, is
    duplicated or was not asked is dropped; a name without a usable row is dropped with its reason."""
    per, whole, wit = verify(rows, asked, paper)
    seen: dict[tuple[str, str], int] = {}
    for r in rows:
        k = (r.what, r.name.strip().lstrip("\\"))
        seen[k] = seen.get(k, 0) + 1
    good: list[dict] = []
    dropped: list[dict] = []
    done: set[tuple[str, str]] = set()
    for r in rows:
        k = (r.what, r.name.strip().lstrip("\\"))
        if k in done or k not in set(asked):
            continue
        done.add(k)
        hard = [p for p in per.get(key(*k), []) if not p.startswith("advice:")]
        if seen[k] > 1 or hard:
            dropped.append({"name": k[1], "what": k[0], "problems": hard or [f"{seen[k]} rows"]})
            continue
        setup, setup_note = setup_check(r, paper.names[k])
        row = r.model_copy(update={"name": k[1], "setup_args": setup}).model_dump(exclude_none=True)
        row = {f: v for f, v in row.items() if v not in ("", [])}
        note = "; ".join(x for x in (wit.get(key(*k), ""), setup_note) if x)
        if note:
            row["witness"] = note
        good.append(row)
    for k in asked:
        if k not in seen:
            dropped.append({"name": k[1], "what": k[0], "problems": ["no row"]})
    return good, dropped


# ---------------------------------------------------------------------------
# Payload
# ---------------------------------------------------------------------------

def build_payload(flat: str, files_dir: Path | None, local_texts: dict[str, str], loaded: set[str],
                  paper: Paper, names: list[tuple[str, str]], slice_note: str = "") -> str:
    import latex_digest as D  # noqa: PLC0415
    parts = ["MAIN DOCUMENT (main_flat.tex):", flat]
    others = D.other_tex_not_inlined(files_dir)
    parts.append("\nOTHER .tex FILES IN THE ARCHIVE (not inlined by flatten):")
    if others:
        parts.extend(f"--- {name} (not compiled into the paper) ---\n{text}" for name, text in others)
    else:
        parts.append("(none)")
    parts.append("\nLOCAL STYLE AND CLASS FILES:")
    if local_texts:
        for fname, text in local_texts.items():
            flag = "loaded by the document" if Path(fname).stem in loaded else "not loaded by a load command"
            parts.append(f"--- {fname} ({flag}) ---\n{text}")
    else:
        parts.append("(none)")
    parts.append("\nLOADED CLASSES AND PACKAGES (as the document or a loaded local file loads them; code measured):")
    classes = sorted(n for n, k in paper.load_names.items() if k == "class")
    pkgs = sorted(n for n, k in paper.load_names.items() if k == "package")
    parts.append("  class: " + (", ".join(classes) or "(none)"))
    parts.append("  packages: " + (", ".join(pkgs) or "(none)"))
    sample = sorted(paper.bib_keys)[:6]
    parts.append(f"\nBIBLIOGRAPHY KEYS IN THE ARCHIVE (code measured): {len(paper.bib_keys)}"
                 + (f"; for example {', '.join(sample)}" if sample else ""))
    lsample = sorted(paper.labels)[:6]
    parts.append(f"\\label KEYS IN THE PAPER (code measured): {len(paper.labels)}"
                 + (f"; for example {', '.join(lsample)}" if lsample else ""))
    parts.append("\nNAMES TO CLASSIFY (return exactly one row for each, no other name):")
    for what, name in names:
        info = paper.names[(what, name)]
        head = f"\\{name}" if what == "command" else f"environment {name}"
        parts.append(f"- {head}  ({what}, {info.n_calls} call(s)" + (", some in the preamble" if info.in_preamble else "") + ")")
        for ex in info.examples:
            parts.append(f"    call: {ex}")
        for d in info.defs:
            parts.append(f"    local definition: {d}")
    if slice_note:
        parts.append("\n" + slice_note)
    return "\n".join(parts)


def output_ceiling(level: str, n_rows: int) -> int:
    return min(65536, THINK_ALLOWANCE.get(level, 65536) + TOKENS_PER_ROW * max(0, n_rows) + 2000)


def chunks(names: list, n: int | None = None) -> list[list]:
    n = n or NAMES_PER_CALL
    out = [names[i:i + n] for i in range(0, len(names), n)] if names else []
    if len(out) >= 2 and len(out[-1]) < 10:
        last = out.pop()
        out[-1] = out[-1] + last
    return out


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Stage
# ---------------------------------------------------------------------------

def facts_file(pid: str) -> Path:
    return stage_dir(pid, "latex_digest") / F.FACTS_FILE


def refresh_inventory(pid: str) -> None:
    """02_inventory counts citations with the cite commands known when it ran (before this stage on a first
    run), and reads the verbatim / generated-list registries (digest rows UNION verified facts rows). When the
    facts add cite commands, verbatim environments or generated-list commands, the inventory is rebuilt ($0,
    deterministic) so every later stage compares against the same count."""
    inv_path = stage_dir(pid, "inventory", create=False) / "source_inventory.json"
    if not inv_path.exists():
        return
    from inventory import facts_registries  # noqa: PLC0415
    extra = [n for n in F.cite_commands() if n not in F._static().CITE_COMMANDS]
    regs = facts_registries()
    try:
        stored = read_json(inv_path)
        have = stored.get("facts_cite_commands") or []
        have_regs = stored.get("facts_registries") or {}
    except (OSError, ValueError):
        have, have_regs = [], {}
    if sorted(have) == sorted(extra) and have_regs == regs:
        return
    what = f"cite commands {extra or '(none)'}" if sorted(have) != sorted(extra) else f"registries {regs or '(none)'}"
    print(f"facts: {what} differ from the inventory's; rebuilding 02_inventory ($0)")
    subprocess.call([sys.executable, "-B", str(SCRIPT_DIR / "inventory.py"), pid])


def write_facts(pid: str, digest: dict, flat: str, model: str, thinking: str, asked: list, good: list[dict],
                dropped: list[dict], calls_log: list[dict], logger_now: str) -> Path:
    out = facts_file(pid)
    write_json(out, {
        "schema_version": F.SCHEMA_VERSION,
        "paper_id": pid,
        "model": model,
        "thinking": thinking,
        "digest_sha256": F.digest_hash(digest),
        "main_flat_sha256": sha256_text(flat),
        "asked": [{"name": n, "what": w} for w, n in asked],
        "roles": good,
        "dropped": dropped,
        "written_at": logger_now,
        "calls": calls_log,
    })
    return out


def estimate(pid: str, thinking: str) -> dict:
    """Names, estimated input/output tokens and projected cost of the facts call(s). No call."""
    from src.llm import ask  # noqa: F401, PLC0415  (import check only)
    from src import ledger  # noqa: PLC0415
    from src.prompting import assemble  # noqa: PLC0415
    import latex_digest as D  # noqa: PLC0415
    paper, digest, flat, files_dir, _sites, local_texts = build_paper(pid)
    asked = list(paper.names)
    loaded = set(D.scan_loaded_files(flat, files_dir))
    prompt = assemble(PROMPT_STAGE).text
    total_in = total_out = 0
    usd = 0.0
    sl = chunks(asked) or [[]]
    for names in sl:
        payload = build_payload(flat, files_dir, local_texts, loaded, paper, names)
        est_in = (len(prompt) + len(payload)) // 3
        ceiling = output_ceiling(thinking, len(names))
        total_in += est_in
        total_out += ceiling
        usd += ledger.project_call_usd(DEFAULT_MODEL, est_in, ceiling)
    return {"paper_id": pid, "names": len(asked), "commands": sum(1 for w, _ in asked if w == "command"),
            "environments": sum(1 for w, _ in asked if w == "environment"), "calls": len(sl),
            "est_input_tokens": total_in, "output_tokens_cap": total_out,
            "est_answer_tokens": TOKENS_PER_ROW * len(asked), "projected_usd": round(usd, 4)}


def run(pid: str, model: str, thinking: str, update: bool) -> int:
    from src.llm import Degenerate, ModelBlocked, ModelFailed, BudgetStop, ask, logger_for  # noqa: PLC0415

    paper, digest, flat, files_dir, _sites, local_texts = build_paper(pid)
    asked = list(paper.names)
    import latex_digest as D  # noqa: PLC0415
    loaded = set(D.scan_loaded_files(flat, files_dir))
    out = facts_file(pid)
    flat_sha = sha256_text(flat)

    if out.exists() and not update:
        stored, why = F.load_valid(pid, digest, flat_sha)
        if stored is not None:
            return reuse(pid, stored, digest, flat, asked, paper, model, thinking)
        print(f"facts: stored facts.json is not usable ({why}); asking again")

    if not asked:
        write_facts(pid, digest, flat, model, thinking, asked, [], [], [], logger_for(pid).utc_now().isoformat())
        print(f"OK: no names to ask about -> {rel(out)}")
        refresh_inventory(pid)
        return 0

    good: list[dict] = []
    dropped: list[dict] = []
    calls_log: list[dict] = []
    slices = chunks(asked)
    for idx, names in enumerate(slices, 1):
        item = "facts" if len(slices) == 1 else f"facts_{idx:02d}"
        note = ("ANSWER ONLY FOR THE NAMES LISTED ABOVE under NAMES TO CLASSIFY: one row each."
                if len(slices) > 1 else "")
        payload = build_payload(flat, files_dir, local_texts, loaded, paper, names, note)

        kept: dict[tuple[str, str], dict] = {}  # rows that verified in any attempt stay, whatever a later attempt says

        def check(reply: DigestFacts, names=names, kept=kept) -> list[str]:
            g_now, _d = accepted_rows(reply.roles, names, paper)
            for row in g_now:
                kept.setdefault((row["what"], row["name"]), row)
            return problems_of(reply.roles, names, paper)

        try:
            reply = ask(
                pid, item=item, step=STEP, prompt_stage=PROMPT_STAGE, payload=payload, schema=DigestFacts,
                check=check, model=model, thinking=thinking, max_attempts=MAX_ATTEMPTS,
                max_output_tokens=output_ceiling(thinking, len(names)),
            )
            g, d = accepted_rows(reply.roles, names, paper)
            g, d = merge_kept(g, d, kept)
            calls_log.append({"item": item, "outcome": "accepted", "names": len(names)})
        except BudgetStop:
            raise
        except ModelBlocked as error:
            print(f"facts: skipped, no model call ({error}); the static tables stay in use")
            return 0
        except Degenerate as error:
            print(f"FAILED: facts reply degenerated twice in {error.section}.{error.field} (call {error.call_id})", file=sys.stderr)
            return 1
        except ModelFailed as error:
            if getattr(error, "no_response", False):
                print(f"FAILED: API error, facts stopped: {error}", file=sys.stderr)
                return 1
            if error.reply is None:
                g, d = [], [{"name": n, "what": w, "problems": ["no usable reply"]} for w, n in names]
            else:  # rows that passed are kept; the ones that did not are dropped from use
                g, d = accepted_rows(error.reply.roles, names, paper)
                g, d = merge_kept(g, d, kept)
            calls_log.append({"item": item, "outcome": "partial", "call_id": getattr(error, "call_id", None),
                              "names": len(names), "kept": len(g), "dropped": len(d)})
            print(f"facts: {item}: {len(d)} of {len(names)} name(s) unresolved after {MAX_ATTEMPTS} attempts, "
                  f"dropped from use (their consumers keep the static tables): "
                  + ", ".join(label_of(x['what'], x['name']) for x in d[:12]), file=sys.stderr)
        good.extend(g)
        dropped.extend(d)

    path = write_facts(pid, digest, flat, model, thinking, asked, good, dropped, calls_log,
                       logger_for(pid).utc_now().isoformat())
    summarize(pid, good, dropped, path)
    F.register_for_paper(pid, digest)
    refresh_inventory(pid)
    return 0


def reuse(pid: str, stored: dict, digest: dict, flat: str, asked, paper, model, thinking) -> int:
    """A valid facts.json: its rows go through today's checks again ($0). Rows that fail now are dropped and
    the file is rewritten; nothing else changes."""
    from src.llm import logger_for  # noqa: PLC0415
    rows: list[RoleRow] = []
    for r in stored.get("roles") or []:
        try:
            rows.append(RoleRow.model_validate({k: v for k, v in r.items() if k != "witness"}))
        except Exception:  # noqa: BLE001 - a row that no longer fits the schema is dropped below
            continue
    want = {(a.get("what"), a.get("name")) for a in stored.get("asked") or []}
    asked_now = list(asked)
    known = [k for k in asked_now if k in want]
    good, dropped = accepted_rows(rows, known, paper)
    new = [k for k in asked_now if k not in want]   # names the census has now and the stored call never saw
    dropped += [{"name": n, "what": w, "problems": ["not asked: the names changed since the call; use --update"]}
                for w, n in new]
    out = facts_file(pid)
    canon = lambda rows_: sorted(json.dumps(r, sort_keys=True) for r in rows_)  # noqa: E731
    unchanged = (canon(good) == canon(stored.get("roles") or []) and canon(dropped) == canon(stored.get("dropped") or [])
                 and want == set(known))
    if new:
        print(f"facts: {len(new)} name(s) were not in the stored call: " + ", ".join(label_of(w, n) for w, n in new[:10])
              + ("" if len(new) <= 10 else " ...") + "; they use the static tables (--update asks again)")
    if unchanged:
        print(f"OK: {rel(out)} exists, re-verified with current code ({len(good)} role(s), "
              f"{len(stored.get('dropped') or [])} dropped; use --update to ask again)")
    else:
        write_facts(pid, digest, flat, stored.get("model", model), stored.get("thinking", thinking), known, good,
                    dropped, stored.get("calls") or [], logger_for(pid).utc_now().isoformat())
        print(f"OK: {rel(out)} re-verified with current code and rewritten ({len(good)} role(s), {len(dropped)} dropped)")
    F.register_for_paper(pid, digest)
    refresh_inventory(pid)
    return 0


def summarize(pid: str, good: list[dict], dropped: list[dict], path: Path) -> None:
    by_role: dict[str, int] = {}
    for r in good:
        by_role[r["role"]] = by_role.get(r["role"], 0) + 1
    shown = ", ".join(f"{n} {k}" for k, n in sorted(by_role.items(), key=lambda x: -x[1]))
    print(f"OK: {len(good)} role(s) ({shown}), {len(dropped)} dropped -> {rel(path)}")
    for r in good:
        if r["role"] in ("citation", "reference", "front", "float"):
            static = F.static_role(r["name"], r["what"])
            tag = "" if static == r["role"] else (" (new)" if static is None else f" (static says {static})")
            print(f"  {label_of(r['what'], r['name'])}: {r['role']}{tag}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    parser.add_argument("--update", action="store_true", help="ask again even if facts.json is valid")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking-level", default=DEFAULT_THINKING, choices=THINKING_LEVELS)
    parser.add_argument("--no-model", action="store_true", help="never call the model: reuse facts.json or skip")
    parser.add_argument("--estimate", action="store_true", help="print names, tokens and projected cost; no call")
    args = parser.parse_args()
    if args.no_model:
        import os  # noqa: PLC0415
        os.environ["LATEX_JATS_NO_MODEL"] = "1"
    if args.estimate:
        print(json.dumps(estimate(args.paper_id, args.thinking_level), indent=2))
        return 0
    dig = stage_dir(args.paper_id, "latex_digest", create=False) / "latex_digest.json"
    if not dig.exists():
        print(f"FAILED: {rel(dig)} is missing; run latex_digest first", file=sys.stderr)
        return 1
    return run(args.paper_id, args.model, args.thinking_level, args.update)


if __name__ == "__main__":
    sys.exit(main())
