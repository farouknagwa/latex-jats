#!/usr/bin/env python3
"""03_latex_digest: the model reads the whole paper and code verifies the table.

Every call sends the whole paper. Splitting is of the answer list only. Code never
guesses meaning: it checks verbatim source, nargs, one-level expansion of easy
macros, chain consistency and coverage, and fails loudly after the retry limit.

Output: 03_latex_digest/latex_digest.json
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from pydantic import BaseModel, Field  # noqa: E402

from src.common import DEFAULT_MODEL, THINKING_LEVELS, need, read_json, rel, stage_dir, write_json  # noqa: E402
from src.config import thinking_for  # noqa: E402
from src.stymacros import CTAN_SKIP, NAME_DENY, sty_macros as load_sty_macros  # noqa: E402
from src.texutil import (  # noqa: E402
    HEADING_COMMANDS, INTERNAL_RX, Macro, collect_environments, collect_macros, expand_macros, read_arg,
    VERBATIM_SPAN_RE, skip_ws, split_document, strip_comments,
)

STEP = "latex_digest"
DEFAULT_THINKING = thinking_for(STEP)
ROWS_PER_CALL = 100
SCHEMA_VERSION = 4  # 4: other_definitions, external_names, HeadingCommand.package
THINK_ALLOWANCE = {"minimal": 8000, "low": 12000, "medium": 24000, "high": 65536}
STANDARD_HEADINGS = set(HEADING_COMMANDS)
SECTIONING_IN_DEF = re.compile(
    r"\\(" + "|".join(HEADING_COMMANDS) + r"|@startsection|titleclass)(?![A-Za-z@])"
)
HEADING_EXP_RE = re.compile(
    r"\\(" + "|".join(HEADING_COMMANDS) + r"|@startsection)(?![A-Za-z])"
)
CS_RE = re.compile(r"\\([A-Za-z@]+[0-9]*)")
LOAD_CMD_RE = re.compile(r"\\(?:documentclass|LoadClass|usepackage|RequirePackage)(?![A-Za-z@])")
BEGIN_END_RE = re.compile(r"\\(begin|end)\s*\{([A-Za-z@*]+)\}")
AT_DOC_RE = re.compile(r"\\(?:AtBeginDocument|AtEndDocument)(?![A-Za-z@])")


NO_MACROS_EXTRA = (
    "ANSWER ONLY FOR THESE SECTIONS: heading_commands, non_heading_commands, theorems, environments, "
    "other_definitions, external_names, unresolved. macros must be empty: the macro rows are asked in "
    "separate calls."
)


def digest_output_ceiling(level: str, n_rows: int) -> int:
    return min(65536, THINK_ALLOWANCE.get(level, 65536) + 300 * max(0, n_rows) + 2000)

DEFINING = re.compile(
    r"\\(newtheorem|newaliascnt|aliascntresetthe|newenvironment|renewenvironment|newcommand|"
    r"renewcommand|def|gdef|edef|csname|expandafter|let|newcounter|declaretheorem)(?![A-Za-z])"
)
NEWTHM = re.compile(r"\\newtheorem(\*?)\s*")
THMSTYLE = re.compile(r"\\theoremstyle\s*\{(\w+)\}")
NEWENV = re.compile(r"\\(newenvironment|renewenvironment)\s*")
BEGIN = re.compile(r"\\begin\s*\{([A-Za-z@*]+)\}")

START_RE = re.compile(
    r"\\(?:"
    r"(?P<let>let)\s*"
    r"|(?P<defkind>(?:g|e|x)?def)\s*"
    r"|(?P<namedef>@namedef)"
    r"|(?P<cmd>"
    r"renewcommand|providecommand|newcommand|"
    r"DeclareRobustCommand|DeclareMathOperator|"
    r"NewDocumentCommand|RenewDocumentCommand|ProvideDocumentCommand|DeclareDocumentCommand|"
    r"newrobustcmd|newcommandx|csdef|"
    r"renewenvironment|newenvironment|"
    r"newtheorem"
    r")\*?"
    r")"
)


# ---------------------------------------------------------------------------
# Schemas
# ---------------------------------------------------------------------------

MacroKind = Literal[
    "newcommand", "renewcommand", "providecommand", "DeclareRobustCommand",
    "def", "gdef", "edef", "xdef", "let",
    "NewDocumentCommand", "RenewDocumentCommand", "ProvideDocumentCommand",
    "DeclareDocumentCommand", "DeclareMathOperator", "other",
]
HeadingProduces = Literal[
    "part", "chapter", "section", "subsection", "subsubsection",
    "paragraph", "subparagraph", "new-level",
]
UnresolvedReason = Literal[
    "cannot_tell_meaning", "depends_on_runtime_state", "defined_outside_archive",
]
NonHeadingReason = Literal["generated_list", "changes_state_only", "other"]


class TheoremDef(BaseModel):
    env: str
    printed_name: str
    counter: str = Field(description=(
        "the counter it is numbered with: if it shares a counter with another environment or a dummy "
        "counter (\\newtheorem{a}[b]{..}, \\newaliascnt{a}{dummy}, also inside a wrapper macro), that "
        "shared counter's name; else its own env; empty for an unnumbered environment"))
    within: str = ""
    numbered: bool = True
    style: str = Field(default="plain", max_length=40)
    source: str


class MacroDef(BaseModel):
    name: str = Field(description="command name without the backslash")
    kind: MacroKind = "other"
    nargs: int = 0
    default: str | None = None
    arg_spec: str = ""
    body: str = ""
    let_target: str = ""
    meaning: str = Field(default="", max_length=300)
    location: str = Field(default="", max_length=200)
    source: str = ""


class HeadingCommand(BaseModel):
    name: str
    produces: HeadingProduces
    starred: bool = False
    star_from_call: bool = False
    title_arg: bool = True
    title_arg_n: int = Field(default=1, ge=1, le=8, description=(
        "which mandatory argument is the title (1 = first). \\topic{label}{title} is 2."))
    short_arg: bool = False
    fixed_title: str = ""
    title_after_call: bool = False
    nargs: int = 0
    default: str | None = None
    prefix: str = ""
    suffix: str = ""
    runs_appendix: bool = False
    origin: Literal["class-knowledge"] | None = None
    package: str = Field(default="", max_length=80, description=(
        "origin class-knowledge only: the class or package name exactly as the document loads it "
        "(\\documentclass, \\usepackage, \\RequirePackage, \\LoadClass) that defines this command"))
    reason: str = Field(default="", max_length=300)
    location: str = Field(default="", max_length=200)
    source: str = ""
    startsection_level: int | None = None


class EnvDef(BaseModel):
    name: str
    nargs: int = 0
    begin: str = ""
    end: str = ""
    source: str


class Unresolved(BaseModel):
    source: str
    reason: UnresolvedReason
    file: str
    names: list[str] = Field(default_factory=list, max_length=50)
    note: str = Field(default="", max_length=200)


class NonHeadingCommand(BaseModel):
    name: str
    source: str
    reason: NonHeadingReason
    location: str = Field(default="", max_length=200)
    note: str = Field(default="", max_length=200)


DefinitionWhat = Literal["command", "environment", "theorem", "counter", "length", "other"]
ExternalOrigin = Literal["latex-kernel", "package", "class"]


class OtherDefinition(BaseModel):
    """A definition in main_flat.tex or a loaded local file that is not one of the code-listed
    definition sites (a defining form code does not read: \\DeclarePairedDelimiter, \\newif,
    \\newcounter, \\newlength, \\DeclareFloatingEnvironment, ...)."""
    names: list[str] = Field(default_factory=list, max_length=20, description=(
        "every name this definition creates, without the backslash"))
    what: DefinitionWhat = "command"
    form: str = Field(default="", max_length=60, description="the defining command, e.g. DeclarePairedDelimiter")
    file: str = Field(description="main_flat.tex or the local .sty/.cls file name the source is copied from")
    source: str


class ExternalName(BaseModel):
    """A command or environment the body uses that the archive does not define."""
    name: str = Field(description="command name without the backslash, or the environment name")
    what: Literal["command", "environment"] = "command"
    origin: ExternalOrigin
    package: str = Field(default="", max_length=80, description=(
        "origin package/class: the name exactly as the document (or a loaded local file) loads it with "
        "\\usepackage, \\RequirePackage, \\documentclass or \\LoadClass; empty for latex-kernel"))
    numbered_block: bool = Field(default=False, description=(
        "environment only: the package makes it a numbered block with a printed name, like a theorem "
        "(e.g. algorithm from the algorithm package: Algorithm 1)"))
    printed_name: str = Field(default="", max_length=60)
    counter: str = Field(default="", max_length=60)
    within: str = Field(default="", max_length=60)


class DigestReply(BaseModel):
    macros: list[MacroDef] = Field(default_factory=list)
    heading_commands: list[HeadingCommand] = Field(default_factory=list)
    non_heading_commands: list[NonHeadingCommand] = Field(default_factory=list)
    theorems: list[TheoremDef] = Field(default_factory=list)
    environments: list[EnvDef] = Field(default_factory=list)
    other_definitions: list[OtherDefinition] = Field(default_factory=list)
    external_names: list[ExternalName] = Field(default_factory=list)
    unresolved: list[Unresolved] = Field(default_factory=list)


class DigestMacrosReply(BaseModel):
    macros: list[MacroDef] = Field(default_factory=list)
    unresolved: list[Unresolved] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Small helpers kept from the macros stage
# ---------------------------------------------------------------------------

ALIASCNT = re.compile(r"\\newaliascnt\s*")
THM_DEFINING = re.compile(r"\\(newtheorem|newaliascnt)(?![A-Za-z@])")


def alias_counters(text: str) -> dict[str, str]:
    """\\newaliascnt{a}{b} (aliascnt): counter a is counter b."""
    out: dict[str, str] = {}
    for m in ALIASCNT.finditer(text or ""):
        a, i = read_arg(text, m.end())
        b, _ = read_arg(text, i)
        if a and b and "#" not in a + b:
            out[a.strip()] = b.strip()
    return out


def resolve_counter(name: str, alias: dict[str, str]) -> str:
    seen = set()
    while name in alias and name not in seen:
        seen.add(name)
        name = alias[name]
    return name


def code_theorems(preamble: str) -> list[dict]:
    """Plain \\newtheorem lines (not inside a macro body: no #). The counter follows
    \\newtheorem{a}[b] and \\newaliascnt{a}{b} to the counter really stepped."""
    styles = [(m.start(), m.group(1)) for m in THMSTYLE.finditer(preamble)]
    alias = alias_counters(preamble)
    out = []
    for m in NEWTHM.finditer(preamble):
        i = m.end()
        env, i = read_arg(preamble, i)
        if not env or "#" in env:
            continue
        shared, i = read_arg(preamble, i, optional=True)
        name, i = read_arg(preamble, i)
        if name is None or "#" in name:
            continue
        within, j = read_arg(preamble, i, optional=True)
        style = next((s for pos, s in reversed(styles) if pos < m.start()), "plain")
        out.append({"env": env.strip(), "printed_name": name.strip(),
                    "counter": resolve_counter((shared or env).strip(), alias),
                    "within": (within or "").strip(), "numbered": not m.group(1), "style": style,
                    "source": preamble[m.start():j if within is not None else i], "by": "code"})
    return out


def wrapper_theorems(preamble: str, rows: list, direct: list[dict], sites: list | None = None) -> list[dict]:
    """Theorems made by calling a wrapper macro (2610.35037: \\mynewtheorem{theorem}{Theorem} with
    \\newaliascnt{#1}{dummy}\\newtheorem{#1}[#1]{#2}): code expands the wrapper calls with the
    macro table's rows (verbatim, nargs checked) and reads the result with its own
    \\newtheorem / \\newaliascnt reader. Only envs not already read directly are returned."""
    wrappers: dict[str, Macro] = {}
    for r in rows or []:
        body = getattr(r, "body", "") or ""
        if body and THM_DEFINING.search(body) and r.name not in STANDARD_HEADINGS:
            wrappers[r.name] = Macro(r.name, int(r.nargs or 0), r.default, body, r.source)
    if not wrappers:
        return []
    text = preamble
    for site in sites or []:  # the definitions themselves are not calls
        if site.file == "main_flat.tex" and site.name in wrappers and site.end <= len(text):
            text = text[:site.start] + " " * (site.end - site.start) + text[site.end:]
    for r in rows or []:
        if r.name in wrappers and r.source and r.source in text:
            text = text.replace(r.source, " " * len(r.source))
    try:
        expanded = expand_macros(text, wrappers, max_rounds=4)
    except Exception:  # noqa: BLE001 - code cannot expand it: nothing to compare
        return []
    have = {t["env"] for t in direct}
    out = []
    for t in code_theorems(expanded):
        if t["env"] in have:
            continue
        t = dict(t)
        t["by"] = "code-expanded"
        out.append(t)
    return out


def code_environments(preamble: str) -> list[dict]:
    """The \\newenvironment rows code reads (texutil.collect_environments: the one reader normalize and the
    source readers share)."""
    return collect_environments(preamble)


def standard_preamble(theorems: list[dict]) -> str:
    """\\newtheorem lines in standard form; shared counters are declared first."""
    lines = ["\\usepackage{amsthm}"]
    envs = {t["env"] for t in theorems}
    counters = sorted({t["counter"] for t in theorems if t.get("numbered", True) and t.get("counter") and t["counter"] not in envs})
    for c in counters:
        lines.append(f"\\newtheorem{{{c}}}{{{c}}}")
    style = None
    ordered = sorted(theorems, key=lambda t: t["counter"] != t["env"])
    for t in ordered:
        if t["style"] != style:
            style = t["style"]
            lines.append(f"\\theoremstyle{{{style}}}")
        star = "" if t["numbered"] else "*"
        shared = f"[{t['counter']}]" if t["numbered"] and t["counter"] != t["env"] else ""
        within = f"[{t['within']}]" if t["numbered"] and t["within"] and not shared else ""
        lines.append(f"\\newtheorem{star}{{{t['env']}}}{shared}{{{t['printed_name']}}}{within}")
    return "\n".join(lines) + "\n"


def unescape_newlines(source: str, norm: str) -> str:
    r"""Repair a reply that wrote a line break as the two characters \\n."""
    if " ".join(source.split()) in norm:
        return source
    fixed = re.sub(r"\\n(?![A-Za-z@])", "\n", source)
    return fixed if " ".join(fixed.split()) in norm else source


_JSON_CTRL = re.compile(r"[\x08\x0c]|[\t\r](?=[A-Za-z])")
_JSON_CTRL_BACK = {"\x08": "\\b", "\x0c": "\\f", "\t": "\\t", "\r": "\\r"}


def repair_json_escapes(text: str, norm_hay: str) -> str:
    r"""Repair a reply whose JSON wrote a LaTeX command as a string escape: "\feps" decoded as
    form feed + "eps" (2106 rerun6: \def\eps came back as \def<FF>eps and cost a fix round), likewise
    \b (\beta), \t (\textbf), \r (\right). Kept only when the repaired text is verbatim in the
    sources (norm_hay = ws_norm of them) and the original is not: code verifies, never guesses."""
    if not text or not _JSON_CTRL.search(text):
        return text
    if ws_norm(text) in norm_hay:
        return text
    fixed = _JSON_CTRL.sub(lambda m: _JSON_CTRL_BACK[m.group(0)], text)
    return fixed if ws_norm(fixed) in norm_hay else text


def ws_norm(text: str) -> str:
    return " ".join((text or "").split())


def _strip_name(raw: str | None) -> str:
    if not raw:
        return ""
    raw = raw.strip()
    return raw[1:] if raw.startswith("\\") else raw


def _read_cs(text: str, i: int) -> tuple[str, int]:
    j = skip_ws(text, i)
    if j < len(text) and text[j] == "\\":
        m = re.match(r"\\([A-Za-z@]+|.)", text[j:])
        if m:
            return m.group(1) if m.group(1) != "." else m.group(0)[1:], j + len(m.group(0))
    if j < len(text) and text[j] == "{":
        arg, end = read_arg(text, j)
        return _strip_name(arg), end
    return "", i


# ---------------------------------------------------------------------------
# Load scanner (P2): measurement of load commands, not a definition parser
# ---------------------------------------------------------------------------

def scan_loaded_files(main_flat: str, files_dir: Path | None) -> dict[str, Path]:
    """name -> archive Path for each \\documentclass/\\LoadClass/\\usepackage/\\RequirePackage
    in main_flat.tex and inside every loaded local .sty/.cls, transitively. CTAN names included.
    Does not reuse stymacros.loaded_local_styles.
    """
    if files_dir is None or not files_dir.is_dir():
        return {}
    found: dict[str, Path] = {}
    seen_files: set[Path] = set()

    def lookup(name: str) -> Path | None:
        for ext in (".sty", ".cls"):
            for cand in (
                files_dir / f"{name}{ext}",
                *files_dir.rglob(f"{name}{ext}"),
            ):
                if cand.is_file():
                    return cand
        return None

    def scan(text: str, depth: int) -> None:
        if depth > 8:
            return
        for m in LOAD_CMD_RE.finditer(text):
            i = m.end()
            _opt, i = read_arg(text, i, optional=True)
            arg, i = read_arg(text, i)
            if not arg:
                continue
            for pkg in (p.strip() for p in arg.split(",") if p.strip()):
                path = lookup(pkg)
                if path is None:
                    continue
                found[pkg] = path
                resolved = path.resolve()
                if resolved in seen_files:
                    continue
                seen_files.add(resolved)
                try:
                    raw = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                scan(strip_comments(raw), depth + 1)

    scan(main_flat, 0)
    return found


def all_local_style_files(files_dir: Path | None) -> list[Path]:
    if files_dir is None or not files_dir.is_dir():
        return []
    out = []
    for p in sorted(files_dir.rglob("*")):
        if p.is_file() and p.suffix.lower() in {".sty", ".cls"}:
            out.append(p)
    return out


def other_tex_not_inlined(files_dir: Path | None) -> list[tuple[str, str]]:
    """Archive .tex files flatten does not inline. `seen` seeded with the main file, which is the one
    `sources` chose (sources.json beside files/); the drawings `sources` compiled (jats-drawings/,
    each a copy of the preamble) are the tool's, not the author's."""
    if files_dir is None or not files_dir.is_dir():
        return []
    from sources import find_main, flatten  # noqa: PLC0415
    from src.drawings import OUT_DIR as DRAWINGS_DIR  # noqa: PLC0415
    main_tex = None
    try:
        chosen = json.loads((files_dir.parent / "sources.json").read_text(encoding="utf-8")).get("main")
        if chosen and (files_dir / chosen).is_file():
            main_tex = files_dir / chosen
    except (OSError, ValueError, AttributeError):
        pass
    if main_tex is None:
        names = []
        for p in files_dir.rglob("*"):
            if p.is_file():
                try:
                    names.append(str(p.relative_to(files_dir)))
                except ValueError:
                    names.append(p.name)
        try:
            main_tex = find_main(files_dir, names)
        except SystemExit:
            return []
    seen: set[Path] = {main_tex.resolve()}
    flatten(main_tex, files_dir, seen, [])
    others = []
    for p in sorted(files_dir.rglob("*.tex")):
        if p.resolve() in seen or p.relative_to(files_dir).parts[0] == DRAWINGS_DIR:
            continue
        try:
            rel_name = str(p.relative_to(files_dir))
        except ValueError:
            rel_name = p.name
        others.append((rel_name, p.read_text(encoding="utf-8", errors="replace")))
    return others


# ---------------------------------------------------------------------------
# Definition-site locator (P4.2)
# ---------------------------------------------------------------------------

@dataclass
class Site:
    file: str
    start: int
    end: int
    name: str
    form: str
    source: str
    group: str  # macro | theorem | environment
    nargs_decl: int | None = None
    default_decl: str | None = None
    has_optional: bool = False


def _parse_newcommand_extent(text: str, cmd: str, i: int) -> tuple[str, int, int | None, str | None, bool] | None:
    star = False
    if i < len(text) and text[i] == "*":
        star = True
        i += 1
    name, i = _read_cs(text, i)
    if not name:
        return None
    if cmd == "DeclareMathOperator":
        body, end = read_arg(text, i)
        if body is None:
            return None
        return name, end, 0, None, False
    if cmd in {"NewDocumentCommand", "RenewDocumentCommand", "ProvideDocumentCommand", "DeclareDocumentCommand"}:
        spec, i = read_arg(text, i)
        body, end = read_arg(text, i)
        if spec is None or body is None:
            return None
        return name, end, None, None, False
    if cmd in {"newenvironment", "renewenvironment"}:
        nargs_text, i = read_arg(text, i, optional=True)
        default, i = read_arg(text, i, optional=True) if nargs_text else (None, i)
        begin, i = read_arg(text, i)
        end_body, end = read_arg(text, i)
        if begin is None or end_body is None:
            return None
        nargs = int(nargs_text) if nargs_text and nargs_text.strip().isdigit() else 0
        return name, end, nargs, default, default is not None
    if cmd == "newtheorem":
        shared, i = read_arg(text, i, optional=True)
        printed, i = read_arg(text, i)
        if printed is None:
            return None
        within, j = read_arg(text, i, optional=True)
        return name, (j if within is not None else i), None, None, False
    nargs_text, i = read_arg(text, i, optional=True)
    nargs = int(nargs_text) if nargs_text and nargs_text.strip().isdigit() else 0
    default, i = (read_arg(text, i, optional=True) if nargs else (None, i))
    body, end = read_arg(text, i)
    if body is None:
        return None
    return name, end, nargs, default, default is not None


def locate_sites(text: str, file_name: str) -> list[Site]:
    """Definition sites in `text` of `file_name`, with start and end offsets. A \\newcommand shown
    inside verbatim / lstlisting / \\verb is code on the page, not a definition."""
    sites: list[Site] = []
    occupied: list[tuple[int, int]] = [m.span() for m in VERBATIM_SPAN_RE.finditer(text)] if "\\" in text else []

    def taken(pos: int) -> bool:
        return any(a <= pos < b for a, b in occupied)

    for m in START_RE.finditer(text):
        if taken(m.start()):
            continue
        if m.group("let") is not None:
            i = m.end()
            name, i = _read_cs(text, i)
            if not name:
                continue
            j = skip_ws(text, i)
            if j < len(text) and text[j] == "=":
                j += 1
            target, end = _read_cs(text, j)
            if not target:
                # unbraced one-token target
                j = skip_ws(text, j)
                if j < len(text):
                    end = j + 1
                    target = text[j]
                else:
                    continue
            src = text[m.start():end]
            occupied.append((m.start(), end))
            sites.append(Site(file_name, m.start(), end, name, "let", src, "macro"))
            continue
        if m.group("defkind") is not None:
            kind = m.group("defkind")
            i = m.end()
            name, i = _read_cs(text, i)
            if not name:
                continue
            j = i
            while j < len(text) and text[j] != "{":
                j += 1
            if j >= len(text):
                continue
            params = text[i:j]
            body, end = read_arg(text, j)
            if body is None:
                continue
            src = text[m.start():end]
            occupied.append((m.start(), end))
            nargs = None
            stripped = params.strip()
            if stripped and re.fullmatch(r"(#\d)+", stripped):
                nargs = len(stripped) // 2
            elif not stripped:
                nargs = 0
            sites.append(Site(file_name, m.start(), end, name, kind, src, "macro", nargs_decl=nargs))
            continue
        if m.group("namedef") is not None:
            i = m.end()
            name, i = read_arg(text, i)
            body, end = read_arg(text, i)
            if not name or body is None:
                continue
            src = text[m.start():end]
            occupied.append((m.start(), end))
            sites.append(Site(file_name, m.start(), end, _strip_name(name), "@namedef", src, "macro"))
            continue
        cmd = m.group("cmd")
        parsed = _parse_newcommand_extent(text, cmd, m.end())
        if not parsed:
            continue
        name, end, nargs, default, has_opt = parsed
        src = text[m.start():end]
        occupied.append((m.start(), end))
        if cmd == "newtheorem":
            group = "theorem"
        elif cmd in {"newenvironment", "renewenvironment"}:
            group = "environment"
        else:
            group = "macro"
        sites.append(Site(
            file_name, m.start(), end, name, cmd, src, group,
            nargs_decl=nargs, default_decl=default, has_optional=has_opt,
        ))
    sites.sort(key=lambda s: s.start)
    return sites


def locate_all(main_flat: str, local_files: dict[str, str]) -> list[Site]:
    sites = locate_sites(main_flat, "main_flat.tex")
    for name, text in local_files.items():
        sites.extend(locate_sites(text, name))
    return sites


def file_texts(main_flat: str, files_dir: Path | None) -> dict[str, str]:
    """Local .sty/.cls contents, comments stripped, keyed by file name."""
    out: dict[str, str] = {}
    for path in all_local_style_files(files_dir):
        try:
            out[path.name] = strip_comments(path.read_text(encoding="utf-8", errors="replace"))
        except OSError:
            continue
    return out


# ---------------------------------------------------------------------------
# Coverage (P4.5): required set before any call, from locator source text
# ---------------------------------------------------------------------------

def _non_at_names(text: str) -> set[str]:
    return {n for n in CS_RE.findall(text or "") if "@" not in n}


def required_sites(main_flat: str, local_texts: dict[str, str], loaded_names: set[str]) -> tuple[list[Site], dict[str, list[Site]]]:
    """(required sites, leftover local sites per file for unresolved lists)."""
    all_sites = locate_all(main_flat, local_texts)
    loaded_files = set()
    for fname in local_texts:
        stem = Path(fname).stem
        if stem in loaded_names or fname in loaded_names:
            loaded_files.add(fname)

    required: list[Site] = [s for s in all_sites if s.file == "main_flat.tex"]
    req_ids = {(s.file, s.start, s.name) for s in required}
    for s in all_sites:
        if s.file in loaded_files and SECTIONING_IN_DEF.search(s.source):
            key = (s.file, s.start, s.name)
            if key not in req_ids:
                required.append(s)
                req_ids.add(key)

    _, body, _ = split_document(main_flat)
    reachable = _non_at_names(body)
    for s in required:
        if s.file == "main_flat.tex":
            reachable |= _non_at_names(s.source)
    local_by_name: dict[str, list[Site]] = {}
    for s in all_sites:
        if s.file in loaded_files:
            local_by_name.setdefault(s.name, []).append(s)
    changed = True
    while changed:
        changed = False
        for name in list(reachable):
            for s in local_by_name.get(name, []):
                key = (s.file, s.start, s.name)
                if key in req_ids:
                    continue
                required.append(s)
                req_ids.add(key)
                extra = _non_at_names(s.source)
                if extra - reachable:
                    reachable |= extra
                changed = True

    leftover: dict[str, list[Site]] = {}
    for s in all_sites:
        if s.file == "main_flat.tex":
            continue
        if (s.file, s.start, s.name) in req_ids:
            continue
        leftover.setdefault(s.file, []).append(s)
    return required, leftover


def split_required(required: list[Site]) -> tuple[list[Site], list[Site], list[Site]]:
    macros = [s for s in required if s.group == "macro"]
    thms = [s for s in required if s.group == "theorem"]
    envs = [s for s in required if s.group == "environment"]
    return macros, thms, envs


# ---------------------------------------------------------------------------
# Payload (P2): whole paper on every call
# ---------------------------------------------------------------------------

def build_payload(main_flat: str, files_dir: Path | None, required: list[Site], leftover: dict[str, list[Site]],
                  loaded: dict[str, Path], slice_sites: list[Site] | None = None,
                  slice_note: str = "") -> str:
    local_texts = file_texts(main_flat, files_dir)
    others = other_tex_not_inlined(files_dir)
    parts = ["MAIN DOCUMENT (main_flat.tex):", main_flat]
    parts.append("\nOTHER .tex FILES IN THE ARCHIVE (not inlined by flatten):")
    if others:
        for name, text in others:
            parts.append(f"--- {name} (not compiled into the paper) ---\n{text}")
    else:
        parts.append("(none)")
    parts.append("\nLOCAL STYLE AND CLASS FILES:")
    if local_texts:
        loaded_stems = set(loaded)
        for fname, text in local_texts.items():
            stem = Path(fname).stem
            loaded_flag = "loaded by the document" if stem in loaded_stems else "not loaded by a load command"
            known = "known CTAN package name" if stem.lower() in CTAN_SKIP else "not a listed known-CTAN name"
            parts.append(f"--- {fname} ({loaded_flag}; {known}) ---\n{text}")
    else:
        parts.append("(none)")
    parts.append("\nDEFINITION SITES FOUND BY CODE:")
    req_ids = {(s.file, s.start) for s in required}
    by_file: dict[str, list[Site]] = {}
    for s in locate_all(main_flat, local_texts):
        by_file.setdefault(s.file, []).append(s)
    for fname, sites in by_file.items():
        parts.append(f"file {fname}:")
        for s in sites:
            first = s.source.splitlines()[0][:120] if s.source else ""
            tag = "required row" if (s.file, s.start) in req_ids else "internal: listed by code, no row"
            parts.append(f"  [{tag}] {s.form} \\{s.name} offsets {s.start}-{s.end}: {first}")
    if slice_note:
        parts.append("\n" + slice_note)
    if slice_sites is not None:
        parts.append("ANSWER ONLY FOR THESE DEFINITION SITES:")
        for s in slice_sites:
            parts.append(f"  {s.file} {s.form} \\{s.name} offsets {s.start}-{s.end}")
    return "\n".join(parts)


def payload_files_info(main_flat: str, files_dir: Path | None) -> list[dict]:
    rows = [{"name": "main_flat.tex", "chars": len(main_flat)}]
    for name, text in other_tex_not_inlined(files_dir):
        rows.append({"name": name, "chars": len(text)})
    for path in all_local_style_files(files_dir):
        try:
            n = path.stat().st_size
        except OSError:
            n = 0
        rows.append({"name": path.name, "chars": n})
    return rows


# ---------------------------------------------------------------------------
# Verifier (P4)
# ---------------------------------------------------------------------------

def _file_text(location: str, main_flat: str, local_texts: dict[str, str]) -> str:
    if location.startswith("main_flat.tex"):
        return main_flat
    return local_texts.get(location) or local_texts.get(Path(location).name) or ""


def match_site(row_source: str, sites: list[Site]) -> Site | None:
    want = ws_norm(row_source)
    for s in sites:
        if ws_norm(s.source) == want:
            return s
    return None


def check_verbatim_containment(row: MacroDef | HeadingCommand | TheoremDef | EnvDef | Unresolved | NonHeadingCommand,
                               main_flat: str, local_texts: dict[str, str],
                               loaded_stems: set[str]) -> list[str]:
    problems = []
    loc = getattr(row, "location", "") or getattr(row, "file", "") or ""
    label = (
        f"\\{row.name}" if hasattr(row, "name") and getattr(row, "name", "")
        else (f"theorem {row.env}" if hasattr(row, "env") else f"unresolved({loc or 'unknown'})")
    )
    source = unescape_newlines(
        getattr(row, "source", "") or "",
        ws_norm(_file_text(loc, main_flat, local_texts) or main_flat),
    )
    origin = getattr(row, "origin", None)
    if origin == "class-knowledge" or (isinstance(row, HeadingCommand) and row.origin == "class-knowledge"):
        if (getattr(row, "source", "") or "").strip():
            problems.append(f"{label}: class-knowledge row must have empty source")
        reason = getattr(row, "reason", "") or ""
        if not reason.strip():
            problems.append(f"{label}: class-knowledge row needs a reason")
        # the package is checked against every load command in class_knowledge_problems
        return problems
    blob = _file_text(loc, main_flat, local_texts) if loc and loc != "main_flat.tex preamble" and loc != "main_flat.tex body" else main_flat
    if loc.startswith("main_flat"):
        blob = main_flat
    elif loc and loc in local_texts:
        blob = local_texts[loc]
    elif loc:
        blob = local_texts.get(Path(loc).name, main_flat)
    if not ws_norm(source) or ws_norm(source) not in ws_norm(blob):
        problems.append(f"{label}: source is not verbatim in {loc or 'the document'}")
    body = getattr(row, "body", "") or ""
    if body and ws_norm(body) not in ws_norm(source):
        problems.append(f"{label}: body is not contained in source")
    let_target = getattr(row, "let_target", "") or ""
    if let_target and ws_norm(let_target) not in ws_norm(source) and ("\\" + let_target) not in source:
        problems.append(f"{label}: let_target is not contained in source")
    return problems


def check_unresolved_row(u: Unresolved, main_flat: str, local_texts: dict[str, str],
                         loaded_stems: set[str]) -> list[str]:
    problems = check_verbatim_containment(u, main_flat, local_texts, loaded_stems)
    src = u.source or ""
    src_cs = set(CS_RE.findall(src))
    for raw_n in u.names or []:
        clean = _strip_name(raw_n)
        if not clean or (clean not in src_cs and f"{{{clean}}}" not in src and clean not in src):
            problems.append(f"unresolved({u.file}): name {raw_n!r} does not occur in source")
    if len(u.note or "") > 200:
        problems.append(f"unresolved({u.file}): note exceeds 200 characters")
    return problems


def trim_and_build_unresolved(
    leftover: dict[str, list[Site]],
    model_rows: list[Unresolved],
) -> tuple[list[dict], list[dict]]:
    code_rows = [
        {
            "file": f,
            "names": [s.name for s in lsites],
            "reason": "internal, not reached by user-level names",
            "by": "code",
        }
        for f, lsites in leftover.items()
        if lsites
    ]
    ignored: list[dict] = []
    model_out: list[dict] = []
    for u in model_rows:
        fname = Path(u.file).name if u.file else ""
        lsites = leftover.get(u.file) or leftover.get(fname) or []
        code_names = {s.name for s in lsites}
        kept: list[str] = []
        for raw_n in u.names or []:
            clean = _strip_name(raw_n)
            if clean in code_names:
                ignored.append({"file": fname or u.file, "name": clean})
            elif clean:
                kept.append(clean)
        d = u.model_dump()
        d["names"] = kept
        d["by"] = "model"
        model_out.append(d)
    return code_rows + model_out, ignored


def check_nargs_default(row: MacroDef, site: Site | None) -> list[str]:
    if site is None or site.nargs_decl is None:
        return []
    problems = []
    if row.nargs != site.nargs_decl:
        problems.append(f"\\{row.name}: nargs {row.nargs} != declared {site.nargs_decl}")
    if site.has_optional:
        if row.default is None:
            problems.append(f"\\{row.name}: default is null but the definition has an optional argument")
        elif site.default_decl is not None and row.default != site.default_decl:
            problems.append(f"\\{row.name}: default {row.default!r} != declared {site.default_decl!r}")
    else:
        if row.default not in (None,):
            # a macro without an optional argument has null
            if site.form not in {"let", "def", "gdef", "edef", "xdef"}:
                problems.append(f"\\{row.name}: default should be null (no optional argument)")
    return problems


def _probe_strings(name: str, nargs: int, default: str | None) -> list[str]:
    mandatory = nargs - 1 if default is not None and nargs else nargs
    letters = "ABCDEFGH"
    groups = "".join("{ARG" + letters[i] + "}" for i in range(max(0, mandatory)))
    tail = "{ZZTAIL}"
    probes = [f"\\{name}{groups}{tail}"]
    if default is not None:
        probes.append(f"\\{name}[OPTA]{groups}{tail}")
    return probes


def one_level_expand(probe: str, mac: Macro) -> str:
    return expand_macros(probe, {mac.name: mac}, max_rounds=1)


def code_entry_is_rewrite(mac: Macro) -> bool:
    return ws_norm(mac.body) not in ws_norm(mac.source)


def match_code_macro(code_macros: dict[str, Macro], row: MacroDef) -> Macro | None:
    return code_macros.get(row.name)


def site_reading(site: Site | None, name: str) -> Macro | None:
    """Code's own reading of one definition site on its own (not the last-wins table)."""
    if site is None or site.group != "macro":
        return None
    try:
        return collect_macros(site.source)[0].get(name)
    except Exception:  # noqa: BLE001 - a site code cannot read alone has no reading
        return None


def _probes_equal(row: MacroDef, mac: Macro) -> bool:
    model_mac = Macro(row.name, row.nargs, row.default, row.body, row.source)
    for p in _probe_strings(row.name, row.nargs, row.default):
        if ws_norm(one_level_expand(p, mac)) != ws_norm(one_level_expand(p, model_mac)):
            return False
    return True


def d2_case(row: MacroDef, code_mac: Macro | None, sites: list[Site]) -> int:
    """1 equal probes, 2 later site, 3 same-site mismatch, 4 no reading, 5 rewrite,
    6 the row's own (earlier, overridden) site: it matches code's reading of that same site.

    2106 rerun6: \\rvu is defined twice (\\def\\rvu{{\\mathbf{i}}}, later {{\\mathbf{u}}}). The row for
    the first site was compared with code's last-wins reading of the second one, which no
    reply can satisfy. Each definition site is now checked against code's reading of that
    same site; only the in-force row feeds simple_macros."""
    if code_mac is None:
        return 4
    if code_entry_is_rewrite(code_mac):
        return 5
    if _probes_equal(row, code_mac):
        return 1
    row_site = match_site(row.source, sites)
    code_site = match_site(code_mac.source, sites)
    if row_site is not None and code_site is not None and row_site.start > code_site.start:
        return 2
    if row_site is not None and (code_site is None or row_site.start != code_site.start):
        own = site_reading(row_site, row.name)
        if own is not None and not code_entry_is_rewrite(own) and _probes_equal(row, own):
            return 6
    return 3


def d2_problems(row: MacroDef, code_mac: Macro | None, sites: list[Site]) -> tuple[int, list[str]]:
    case = d2_case(row, code_mac, sites)
    if case in (1, 2, 4, 5, 6):
        return case, []
    probes = _probe_strings(row.name, row.nargs, row.default)
    model_mac = Macro(row.name, row.nargs, row.default, row.body, row.source)
    row_site = match_site(row.source, sites)
    code_site = match_site(code_mac.source, sites)
    ref = code_mac
    where = "at the site code read"
    if row_site is not None and (code_site is None or row_site.start != code_site.start):
        own = site_reading(row_site, row.name)
        if own is not None:
            ref = own
            where = f"at this row's own site (offset {row_site.start})"
    bits = []
    for p in probes:
        bits.append(f"code {one_level_expand(p, ref)!r} vs model {one_level_expand(p, model_mac)!r}")
    return case, [f"\\{row.name}: expansion probes differ {where}: " + "; ".join(bits)]


def coverage_problems(required: list[Site], leftover: dict[str, list[Site]],
                      macros: list[MacroDef], headings: list[HeadingCommand],
                      theorems: list[TheoremDef], environments: list[EnvDef],
                      unresolved: list[Unresolved],
                      main_flat: str) -> list[str]:
    problems = []
    macro_sites = [s for s in required if s.group == "macro"]
    thm_sites = [s for s in required if s.group == "theorem"]
    env_sites = [s for s in required if s.group == "environment"]
    row_sources = [ws_norm(unescape_newlines(m.source, ws_norm(m.source))) for m in macros]
    row_sources += [ws_norm(h.source) for h in headings if h.source]
    for s in macro_sites:
        if ws_norm(s.source) not in row_sources and not any(m.name == s.name and ws_norm(m.source) == ws_norm(s.source) for m in macros):
            if not any(ws_norm(m.source) == ws_norm(s.source) for m in macros):
                problems.append(f"missing row for {s.file} site \\{s.name} at {s.start}")
    for s in thm_sites:
        if not any(t.env == s.name or ws_norm(t.source) == ws_norm(s.source) for t in theorems):
            problems.append(f"missing theorem row for {s.file} site {s.name} at {s.start}")
    for s in env_sites:
        if not any(e.name == s.name or ws_norm(e.source) == ws_norm(s.source) for e in environments):
            problems.append(f"missing environment row for {s.file} site {s.name} at {s.start}")
    return problems


def _model_macros_dict(rows: list[MacroDef]) -> dict[str, Macro]:
    out: dict[str, Macro] = {}
    for r in rows:
        out[r.name] = Macro(r.name, r.nargs, r.default, r.body or (r.let_target and ("\\" + r.let_target.lstrip("\\")) or ""), r.source)
    return out


def _cov_msg(name: str, command: str) -> str:
    return f"\\{name} expands to \\{command} but has no heading_commands or non_heading_commands row"


def _loaded_name_set(loaded_files) -> set[str]:
    if not loaded_files:
        return set()
    if isinstance(loaded_files, dict):
        return set(loaded_files)
    return set(loaded_files)


def _cs_names(text: str) -> set[str]:
    return set(CS_RE.findall(text or ""))


def _at_document_seeds(text: str) -> set[str]:
    seeds: set[str] = set()
    for m in AT_DOC_RE.finditer(text or ""):
        arg, _ = read_arg(text, m.end())
        if arg:
            seeds |= _cs_names(arg)
    return seeds


def _blank_body_sites(body: str, body_off: int, sites: list[Site]) -> str:
    chars = list(body)
    n = len(chars)
    for s in sites:
        if s.file != "main_flat.tex" or s.start < body_off:
            continue
        a = s.start - body_off
        b = s.end - body_off
        if a >= n:
            continue
        for i in range(max(0, a), min(n, max(a, b))):
            chars[i] = " "
    return "".join(chars)


def _def_texts(
    name: str,
    macros: list[MacroDef],
    headings: list[HeadingCommand],
    environments: list[EnvDef],
    sty_macros: dict[str, Macro] | None,
) -> list[str]:
    texts: list[str] = []
    for m in macros or []:
        if m.name != name:
            continue
        if m.body:
            texts.append(m.body)
        elif m.let_target:
            texts.append("\\" + m.let_target.lstrip("\\"))
        elif m.source:
            texts.append(m.source)
    if sty_macros and name in sty_macros:
        mac = sty_macros[name]
        texts.append(getattr(mac, "body", "") or "")
    for h in headings or []:
        if h.name == name and h.source:
            texts.append(h.source)
    for e in environments or []:
        if e.name == name:
            texts.append(" ".join(x for x in (e.begin, e.end, e.source) if x))
        if name == "end" + e.name:
            texts.append(e.end or e.source or "")
    return texts


def reached_names(
    main_flat: str,
    local_texts: dict[str, str],
    loaded_files,
    macros: list[MacroDef],
    headings: list[HeadingCommand],
    environments: list[EnvDef],
    sty_macros: dict[str, Macro] | None,
) -> set[str]:
    """Control-sequence names the document reaches (body seeds + definition closure)."""
    preamble, body, body_off = split_document(main_flat)
    sites = locate_all(main_flat, local_texts or {})
    blanked = _blank_body_sites(body, body_off, sites)
    seeds = _cs_names(blanked)
    for m in BEGIN_END_RE.finditer(blanked):
        env = m.group(2)
        seeds.add(env if m.group(1) == "begin" else "end" + env)
    seeds |= _at_document_seeds(preamble)
    loaded = _loaded_name_set(loaded_files)
    for fname, text in (local_texts or {}).items():
        stem = Path(fname).stem
        if stem in loaded or fname in loaded:
            seeds |= _at_document_seeds(text)
    reached = set(seeds)
    stack = list(seeds)
    while stack:
        n = stack.pop()
        for text in _def_texts(n, macros, headings, environments, sty_macros):
            for x in _cs_names(text):
                if x not in reached:
                    reached.add(x)
                    stack.append(x)
    return reached


def _hit_file(row: MacroDef, req_macro_sites: list[Site] | None) -> str:
    if req_macro_sites is not None:
        site = match_site(row.source, req_macro_sites)
        if site:
            return site.file
        named = [s for s in req_macro_sites if s.name == row.name]
        if named:
            return named[0].file
    loc = row.location or ""
    return loc.split()[0] if loc else ""


def _heading_coverage_hits(
    macros: list[MacroDef],
    headings: list[HeadingCommand],
    required: list[Site] | None = None,
    sty_macros: dict[str, Macro] | None = None,
) -> list[tuple[str, str, str]]:
    """(name, expands_to, file) for every probe hit not already in heading_commands."""
    hits: list[tuple[str, str, str]] = []
    heading_names = {h.name for h in headings}
    req_macro_sites = [s for s in required if s.group == "macro"] if required is not None else None
    full_table: dict[str, Macro] = {}
    if sty_macros:
        for k, v in sty_macros.items():
            if k not in STANDARD_HEADINGS:
                full_table[k] = v
    for k, v in _model_macros_dict(macros).items():
        if k not in STANDARD_HEADINGS:
            full_table[k] = v
    for h in headings:
        if h.name not in full_table and h.produces:
            cmd = h.produces if h.produces != "new-level" else "@startsection"
            full_table[h.name] = Macro(h.name, h.nargs or 0, h.default, "\\" + cmd, h.source or "")
    for r in macros:
        if r.name in STANDARD_HEADINGS or r.name in heading_names:
            continue
        if req_macro_sites is not None:
            if match_site(r.source, req_macro_sites) is None and not any(s.name == r.name for s in req_macro_sites):
                continue
        target = (r.let_target or "").lstrip("\\")
        if (r.kind == "let" or target) and (target in STANDARD_HEADINGS or target in heading_names):
            cmd = target
            if target in heading_names and target not in STANDARD_HEADINGS:
                for h in headings:
                    if h.name == target:
                        cmd = h.produces if h.produces != "new-level" else "@startsection"
                        break
            hits.append((r.name, cmd, _hit_file(r, req_macro_sites)))
            continue
        mand = max(0, (r.nargs or 0) - (1 if r.default is not None else 0))
        letters = "ABCDEFGH"
        groups = "".join("{ARG" + letters[i] + "}" for i in range(mand))
        opt = "[OPTA]" if r.default is not None else ""
        probe = f"\\{r.name}{opt}{groups}{{ZZTAIL}}"
        got = expand_macros(probe, full_table, max_rounds=8)
        m_sec = HEADING_EXP_RE.search(got)
        if m_sec:
            hits.append((r.name, m_sec.group(1), _hit_file(r, req_macro_sites)))
    return hits


def heading_coverage_problems(
    macros: list[MacroDef],
    headings: list[HeadingCommand],
    required: list[Site] | None = None,
    sty_macros: dict[str, Macro] | None = None,
    reached: set[str] | None = None,
    non_heading: set[str] | None = None,
) -> list[str]:
    non_h = non_heading or set()
    problems: list[str] = []
    for name, cmd, _file in _heading_coverage_hits(macros, headings, required=required, sty_macros=sty_macros):
        if name in non_h:
            continue
        if reached is not None and name not in reached:
            continue
        problems.append(_cov_msg(name, cmd))
    return problems


def heading_coverage_info_rows(
    macros: list[MacroDef],
    headings: list[HeadingCommand],
    required: list[Site] | None = None,
    sty_macros: dict[str, Macro] | None = None,
    reached: set[str] | None = None,
    non_heading: set[str] | None = None,
) -> list[dict]:
    if reached is None:
        return []
    non_h = non_heading or set()
    info: list[dict] = []
    for name, cmd, file in _heading_coverage_hits(macros, headings, required=required, sty_macros=sty_macros):
        if name in non_h:
            continue
        if name not in reached:
            info.append({"name": name, "file": file, "expands_to": cmd, "reached": False})
    return info


# Titles and commands that mark a heading as a generated list (bibliography, contents, index...).
_LIST_NAME_RE = re.compile(
    r"\{?\s*\\(?:refname|bibname|contentsname|listfigurename|listtablename|indexname|abstractname"
    r"|glossaryname|nomname|listalgorithmname|lstlistlistingname|acronymname)\s*\}?"
)
_LIST_COMMAND_RE = re.compile(
    r"\\(?:tableofcontents|listoffigures|listoftables|listofalgorithms|lstlistoflistings|printbibliography"
    r"|bibliography|printindex|printglossar(?:y|ies)|printnomenclature|printacronyms)(?![A-Za-z@])"
    r"|\\begin\s*\{(?:thebibliography|theindex)\}"
)
_HEADING_DEF_PREFIX = re.compile(
    r"\\(?:(?:re)?(?:new|provide)command|DeclareRobustCommand|(?:g|e|x)?def|let)\s*$"
)


def non_heading_wrapper_problems(
    row: NonHeadingCommand,
    macros: list[MacroDef],
    sty_macros: dict[str, Macro] | None = None,
) -> list[str]:
    """A command whose expansion is a heading wrapper cannot sit in non_heading_commands.

    Discriminator: the produced sectioning command takes a title from this call's arguments,
    or the expansion is only that heading call (fixed title, nothing else). An \\appendix that
    \\def's \\section, a generated list (bibliography ``\\bibsection`` → ``\\chapter*{\\bibname}``,
    ``\\tableofcontents``), or extra material after the title, stays allowed. The model's own
    ``generated_list`` label is believed only when the code sees it too: the heading title is a
    list-name macro (``\\refname``, ``\\bibname``…) or the expansion runs a list command.
    """
    table = {k: v for k, v in _model_macros_dict(macros).items() if k not in STANDARD_HEADINGS}
    for k, v in (sty_macros or {}).items():
        if k not in STANDARD_HEADINGS and k not in table:
            table[k] = v
    mac = table.get(row.name)
    if mac is None:
        return []
    mand = max(0, int(mac.nargs or 0) - (1 if mac.default is not None else 0))
    groups = "".join("{ARG" + "ABCDEFGH"[i] + "}" for i in range(min(mand, 8)))
    got = expand_macros(f"\\{row.name}{groups}{{ZZTAIL}}", table, max_rounds=8)
    m = HEADING_EXP_RE.search(got)
    if not m:
        return []
    if _HEADING_DEF_PREFIX.search(got[:m.start()]):
        return []
    cmd = m.group(1)
    rest = got[m.end():]
    j = skip_ws(rest, 0)
    if j < len(rest) and rest[j] == "*":
        j += 1
    _slot, i_slot = read_arg(rest, j, optional=True)
    title, i_title = read_arg(rest, i_slot)
    if title is None:
        return []
    if getattr(row, "reason", None) == "generated_list" and (
            _LIST_NAME_RE.fullmatch(title.strip()) or _LIST_COMMAND_RE.search(got)):
        return []
    if re.search(r"ARG[A-H]|ZZTAIL", title):
        return [f"\\{row.name}: expands to a heading (\\{cmd}); list it in heading_commands, "
                f"not non_heading_commands"]
    before = got[:m.start()]
    after = _strip_tail(rest[i_title:])
    if not ws_norm(before) and not ws_norm(after):
        return [f"\\{row.name}: expands to a heading (\\{cmd}); list it in heading_commands, "
                f"not non_heading_commands"]
    return []


def check_non_heading_row(
    row: NonHeadingCommand,
    headings: list[HeadingCommand],
    sites: list[Site],
    main_flat: str,
    local_texts: dict[str, str],
    loaded_stems: set[str],
    macros: list[MacroDef] | None = None,
    sty_macros: dict[str, Macro] | None = None,
) -> list[str]:
    problems = check_verbatim_containment(row, main_flat, local_texts, loaded_stems)
    if row.name in STANDARD_HEADINGS:
        problems.append(f"\\{row.name}: non_heading_commands cannot list a standard heading name")
    if row.name in {h.name for h in headings}:
        problems.append(f"\\{row.name}: listed in both heading_commands and non_heading_commands")
    named = [s for s in sites if s.name == row.name]
    if match_site(row.source, named) is None:
        problems.append(f"\\{row.name}: source is not a definition site of {row.name}")
    if row.reason == "other" and not (row.note or "").strip():
        problems.append(f"\\{row.name}: reason other requires a note")
    if "\n" in (row.note or ""):
        problems.append(f"\\{row.name}: note must be one line")
    if macros is not None:
        problems += non_heading_wrapper_problems(row, macros, sty_macros)
    return problems


def consistency_problems(
    macros: list[MacroDef],
    headings: list[HeadingCommand],
    required: list[Site] | None = None,
    sty_macros: dict[str, Macro] | None = None,
    reached: set[str] | None = None,
    non_heading: set[str] | None = None,
) -> list[str]:
    problems = []
    table = _model_macros_dict(macros)
    chain_table = {k: v for k, v in table.items() if k not in STANDARD_HEADINGS}
    if sty_macros:
        for k, v in sty_macros.items():
            if k not in STANDARD_HEADINGS and k not in chain_table:
                chain_table[k] = v
    for r in macros:
        if r.kind == "let" or r.let_target:
            target = r.let_target.lstrip("\\")
            probes = _probe_strings(r.name, r.nargs or 0, r.default)
            mac = table.get(r.name)
            if mac is None:
                continue
            if target:
                # the row's own \let, not another row of the same name (`\let\addcontentsline\sim@acl` in the preamble and the
                # package's `\def\addcontentsline#1#2#3{}`: the table keeps one of them, and the probe asks about this row)
                mac = Macro(r.name, r.nargs or 0, r.default, "\\" + target, r.source)
            got = expand_macros(probes[0], {**chain_table, r.name: mac}, max_rounds=8)
            # one round: `\let\sim@acl\addcontentsline ... \let\addcontentsline\sim@acl` (save and restore) cycles back to the
            # first name when the chain is followed to the end, yet the row's own `\let` did land on its target
            first = expand_macros(probes[0], {**chain_table, r.name: mac}, max_rounds=1)
            if target and ("\\" + target) not in got and target not in got and ("\\" + target) not in first and target not in first:
                problems.append(f"\\{r.name}: \\let probe does not land on \\{target}")
    for h in headings:
        if not h.source:
            continue
        mac = table.get(h.name)
        if mac is None:
            body = (h.prefix or "") + "\\" + (h.produces if h.produces != "new-level" else "@startsection") + (h.suffix or "")
            mac = Macro(h.name, h.nargs, h.default, body, h.source)
        # every mandatory argument (\\topicx[3]{..}{..}{..} needs three groups to expand)
        mand_h = max(0, (h.nargs or 0) - (1 if h.default is not None else 0))
        if mand_h == 0 and (h.nargs or h.title_arg):
            mand_h = 1
        probe = f"\\{h.name}" + "".join("{ARG" + "ABCDEFGH"[i] + "}" for i in range(min(mand_h, 8))) + "{ZZTAIL}"
        got = expand_macros(probe, {**chain_table, h.name: mac}, max_rounds=8)
        claimed = h.produces if h.produces != "new-level" else "@startsection"
        if claimed != "new-level" and ("\\" + claimed) not in got and claimed not in STANDARD_HEADINGS:
            problems.append(f"\\{h.name}: heading probe does not reach \\{claimed}")
        elif claimed in STANDARD_HEADINGS and ("\\" + claimed) not in got:
            problems.append(f"\\{h.name}: heading chain does not reach a sectioning command")
        if h.short_arg and claimed in STANDARD_HEADINGS:
            mand = max(0, (h.nargs or 0) - (1 if h.default is not None else 0))
            if (h.title_after_call or h.title_arg) and mand == 0:
                mand = 1
            letters = "ABCDEFGH"
            groups = "".join("{ARG" + letters[i] + "}" for i in range(mand))
            short_probe = f"\\{h.name}[ZZSHORT]{groups}{{ZZTAIL}}"
            got_short = expand_macros(short_probe, {**chain_table, h.name: mac}, max_rounds=8)
            idx = got_short.find("\\" + claimed)
            rest = got_short[idx:] if idx >= 0 else got_short
            m_cmd = re.match(r"\\" + re.escape(claimed) + r"(\*)?", rest)
            i_cmd = m_cmd.end() if m_cmd else 0
            slot, after_slot = read_arg(rest, i_cmd, optional=True)
            title_g, _after_title = read_arg(rest, after_slot)
            in_slot = bool(slot is not None and "ZZSHORT" in slot)
            in_title = bool(title_g is not None and "ZZSHORT" in title_g)
            in_prefix = idx > 0 and "ZZSHORT" in got_short[:idx]
            in_suffix = bool(_after_title is not None and "ZZSHORT" in rest[_after_title:])
            dropped = "ZZSHORT" not in got_short
            if not (dropped or in_slot) or in_title or in_prefix or in_suffix:
                problems.append(
                    f"\\{h.name}: ZZSHORT must land in the produced command's [..] slot "
                    f"or be dropped, not in the title/prefix/suffix"
                )
    problems.extend(heading_coverage_problems(
        macros, headings, required=required, sty_macros=sty_macros,
        reached=reached, non_heading=non_heading,
    ))
    return problems


def theorem_problems(model: list[TheoremDef], code_rows: list[dict], sites: list[Site]) -> list[str]:
    problems = []
    have = {t["env"]: t for t in code_rows}
    seen = set()
    for t in model:
        seen.add(t.env)
        c = have.get(t.env)
        if c is None:
            if not any(s.group == "theorem" and s.name == t.env for s in sites) and not t.source:
                problems.append(f"theorem {t.env}: only the model has it and source is not a locator site")
            continue
        for key in ("printed_name", "counter", "within", "numbered", "style"):
            if key == "counter" and not c.get("numbered") and not t.numbered and t.counter in ("", c.get("counter")):
                continue
            if getattr(t, key) != c.get(key):
                problems.append(f"theorem {t.env}: {key} model={getattr(t, key)!r} code={c.get(key)!r}")
    for env, c in have.items():
        if env not in seen:
            problems.append(f"theorem {env}: only code has it (the model must give the full table)")
    return problems


# ---------------------------------------------------------------------------
# Schema 4 checks: the full definition list, names from outside the archive, heading-command
# fields, environment text, class-knowledge rows. Code measures and compares; the model reads.
# ---------------------------------------------------------------------------

VERBATIM_ENVS = ("verbatim", "verbatim*", "Verbatim", "lstlisting", "minted", "comment")
VERB_INLINE_RE = re.compile(r"\\verb\*?([^A-Za-z\s*])(?:(?!\1).)*\1", re.S)
APPENDIX_RE = re.compile(r"\\appendix(?![A-Za-z@])")
PKG_NAME_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.+\-]*")


def load_command_names(main_flat: str, local_texts: dict[str, str] | None, loaded_stems: set[str]) -> dict[str, str]:
    """name -> "class" | "package" for every \\documentclass/\\LoadClass and \\usepackage/\\RequirePackage
    in main_flat.tex and in each loaded local .sty/.cls, CTAN names included. A measurement of the
    load commands (what is loaded), not a reading of what any package defines."""
    out: dict[str, str] = {}
    texts = [main_flat or ""] + [t for f, t in (local_texts or {}).items()
                                 if Path(f).stem in loaded_stems or f in loaded_stems]
    for text in texts:
        for m in LOAD_CMD_RE.finditer(text):
            kind = "class" if m.group(0)[1:].startswith(("documentclass", "LoadClass")) else "package"
            _opt, i = read_arg(text, m.end(), optional=True)
            arg, _ = read_arg(text, i)
            for pkg in (p.strip() for p in (arg or "").split(",") if p.strip()):
                if PKG_NAME_RE.fullmatch(pkg):  # a load inside a macro body (#1, \x) names no package
                    out.setdefault(pkg, kind)
    return out


def _strip_verbatim(text: str) -> str:
    for env in VERBATIM_ENVS:
        pat = re.compile(r"\\begin\s*\{" + re.escape(env) + r"\}.*?\\end\s*\{" + re.escape(env) + r"\}", re.S)
        text = pat.sub(lambda m: " " * len(m.group(0)), text)
    return VERB_INLINE_RE.sub(lambda m: " " * len(m.group(0)), text)


def body_names(main_flat: str, sites: list[Site]) -> tuple[set[str], set[str]]:
    """(command names, environment names) the document body uses: definition sites blanked,
    verbatim material removed, @-names and \\begin/\\end themselves left out."""
    _pre, body, body_off = split_document(main_flat)
    text = _strip_verbatim(_blank_body_sites(body, body_off, sites))
    text = text.replace("\\\\", "  ")  # a line break: "\\University" uses no \University
    envs = {m.group(1) for m in BEGIN.finditer(text)}
    cmds = {n for n in CS_RE.findall(text) if "@" not in n and n not in {"begin", "end"}}
    return cmds, envs


def _env_base(name: str) -> str:
    return name[:-1] if name.endswith("*") else name


def _in_loaded(file_name: str, loaded_stems: set[str]) -> bool:
    return file_name == "main_flat.tex" or Path(file_name).stem in loaded_stems or file_name in loaded_stems


def defined_in_archive(sites: list[Site], loaded_stems: set[str], macros: list[MacroDef],
                       headings: list[HeadingCommand], theorems: list[TheoremDef], environments: list[EnvDef],
                       other_defs: list[OtherDefinition], sty_macros: dict | None) -> tuple[set[str], set[str]]:
    """(command names, environment names) that main_flat.tex or a loaded local file defines, from the
    locator sites and from every verified row."""
    cmds: set[str] = set(sty_macros or {})
    envs: set[str] = set()
    for s in sites:
        if not _in_loaded(s.file, loaded_stems):
            continue
        if s.group == "macro":
            cmds.add(s.name)
        else:
            envs.add(s.name)
    cmds |= {m.name for m in macros} | {h.name for h in headings if h.origin != "class-knowledge"}
    envs |= {t.env for t in theorems} | {e.name for e in environments}
    for o in other_defs:
        names = {_strip_name(n) for n in o.names if _strip_name(n)}
        if o.what in ("environment", "theorem"):
            envs |= names
        else:
            cmds |= names
    return cmds, envs


def drop_answered_other(entries: list, bad: set[int], reply_names: set[str]) -> list:
    """`entries` (other_definitions rows) without the failing ones (`bad`: their indexes) that the fix reply answers: one of
    their names is named again by the reply. A failing entry with NO names can never be answered by a name, so it is dropped
    too (the coverage rule asks for whatever the body uses and no row covers); kept, it failed every round to the end."""
    return [o for i, o in enumerate(entries)
            if not (i in bad and (not o.names or {_strip_name(n) for n in o.names} & reply_names))]


def other_definition_problems(rows: list[OtherDefinition], main_flat: str, local_texts: dict[str, str],
                              sites: list[Site]) -> dict[str, list[str]]:
    """Each other_definitions entry: source verbatim in its named file, every name in the source,
    and not a site code already lists (those are answered as rows)."""
    out: dict[str, list[str]] = {}
    for idx, r in enumerate(rows):
        probs: list[str] = []
        f = (r.file or "").strip()
        text = main_flat if f.startswith("main_flat") else (local_texts.get(f) or local_texts.get(Path(f).name))
        label = "other_definitions " + (", ".join(r.names) or "(no names)")
        if text is None:
            probs.append(f"{label}: file {f!r} is not main_flat.tex or a local .sty/.cls of the archive")
        elif not ws_norm(r.source) or ws_norm(r.source) not in ws_norm(text):
            probs.append(f"{label}: source is not verbatim in {f}")
        if not r.names:
            probs.append(f"{label}: names is empty (give every name this definition creates)")
        for n in r.names:
            clean = _strip_name(n)
            if not clean or clean not in (r.source or ""):
                probs.append(f"{label}: name {n!r} does not occur in source")
        if r.source and match_site(r.source, sites) is not None:
            probs.append(f"{label}: this is a definition site code lists; answer it as a macro, theorem, "
                         f"environment or heading row, not in other_definitions")
        if probs:
            out[f"other_definition:{idx}"] = probs
    return out


def external_name_problems(rows: list[ExternalName], load_names: dict[str, str],
                           local_cmds: set[str], local_envs: set[str]) -> dict[str, list[str]]:
    """Each external_names entry: not defined in the archive, and its package or class is really
    loaded (\\documentclass, \\usepackage, \\RequirePackage, \\LoadClass)."""
    out: dict[str, list[str]] = {}
    for r in rows:
        name = _strip_name(r.name)
        shown = ("\\" + name) if r.what == "command" else name
        label = f"external_names {r.what} {shown}"
        probs: list[str] = []
        local = local_cmds if r.what == "command" else local_envs
        if name in local or (r.what == "environment" and _env_base(name) in local):
            probs.append(f"{label}: it is defined in the archive; it needs a row, not an external_names entry")
        if r.origin in ("package", "class"):
            pkg = (r.package or "").strip()
            if not pkg:
                probs.append(f"{label}: origin {r.origin} needs the {r.origin} name in package")
            elif pkg not in load_names:
                probs.append(f"{label}: {r.origin} {pkg!r} is not loaded by \\documentclass, \\usepackage, "
                             f"\\RequirePackage or \\LoadClass")
        if r.numbered_block:
            if r.what != "environment":
                probs.append(f"{label}: numbered_block is for environments only")
            if not (r.printed_name or "").strip():
                probs.append(f"{label}: numbered_block needs printed_name")
        if probs:
            out[f"external:{r.what}:{name}"] = probs
    return out


def body_coverage_problems(cmds: set[str], envs: set[str], covered_cmds: set[str], covered_envs: set[str]) -> list[str]:
    """Every command and environment the body uses has a row, an other_definitions entry or an
    external_names entry: closes the gap where code's locator and the model both miss a definition."""
    probs = [f"body uses \\{n} but no row, other_definitions entry or external_names entry covers it"
             for n in sorted(cmds - covered_cmds)]
    for e in sorted(envs):
        if e in covered_envs or _env_base(e) in covered_envs:
            continue
        probs.append(f"body uses \\begin{{{e}}} but no theorem or environment row, other_definitions entry "
                     f"or external_names entry covers it")
    return probs


def class_knowledge_problems(h: HeadingCommand, load_names: dict[str, str], local_texts: dict[str, str]) -> list[str]:
    """A heading command from a class or package whose file is not in the archive: the model names
    the package; code checks it is loaded and that its file is really absent (else the row must
    come from that file's source)."""
    label = f"\\{h.name}"
    pkg = (h.package or "").strip()
    if not pkg:
        return [f"{label}: class-knowledge heading row needs package (the class or package that defines it)"]
    probs = []
    if pkg not in load_names:
        probs.append(f"{label}: class-knowledge package {pkg!r} is not loaded by \\documentclass, \\usepackage, "
                     f"\\RequirePackage or \\LoadClass")
    return probs


def _heading_reading(h: HeadingCommand, macros: list[MacroDef], sites: list[Site]) -> Macro | None:
    """The definition a heading row is checked against: the macro row with the same source (verified
    on its own), else code's reading of the matching definition site."""
    for m in macros:
        if m.name == h.name and ws_norm(m.source) == ws_norm(h.source):
            body = m.body or (("\\" + m.let_target.lstrip("\\")) if m.let_target else "")
            if body:
                return Macro(m.name, int(m.nargs or 0), m.default, body, m.source)
    site = match_site(h.source, [s for s in sites if s.name == h.name])
    if site is None:
        return None
    if site.form == "let":
        _name, i = _read_cs(site.source, len("\\let"))
        j = skip_ws(site.source, i)
        if j < len(site.source) and site.source[j] == "=":
            j += 1
        target, _ = _read_cs(site.source, j)
        return Macro(h.name, 0, None, "\\" + target, site.source) if target else None
    return site_reading(site, h.name)


def _strip_tail(text: str) -> str:
    t = text.rstrip()
    return t[: -len("{ZZTAIL}")] if t.endswith("{ZZTAIL}") else text


def _zzshort_landing(h: HeadingCommand, mac: Macro, table: dict[str, Macro], claimed: str
                     ) -> tuple[bool, bool, bool, bool, bool]:
    """Where ZZSHORT lands in a `[ZZSHORT]` probe of this heading command.

    Returns (in_slot, in_title, in_prefix, in_suffix, dropped). Same measurement as the
    older chain-probe in consistency_problems: expand, then read the produced command's
    optional slot and title group.
    """
    mand = max(0, int(mac.nargs or 0) - (1 if mac.default is not None else 0))
    if (h.title_after_call or h.title_arg) and mand == 0:
        mand = 1
    groups = "".join("{ARG" + "ABCDEFGH"[i] + "}" for i in range(min(mand, 8)))
    got_short = expand_macros(f"\\{h.name}[ZZSHORT]{groups}{{ZZTAIL}}", {**table, h.name: mac}, max_rounds=8)
    idx = got_short.find("\\" + claimed)
    rest = got_short[idx:] if idx >= 0 else got_short
    m_cmd = re.match(r"\\" + re.escape(claimed) + r"(\*)?", rest)
    i_cmd = m_cmd.end() if m_cmd else 0
    slot, after_slot = read_arg(rest, i_cmd, optional=True)
    title_g, after_title = read_arg(rest, after_slot)
    in_slot = bool(slot is not None and "ZZSHORT" in slot)
    in_title = bool(title_g is not None and "ZZSHORT" in title_g)
    in_prefix = idx > 0 and "ZZSHORT" in got_short[:idx]
    in_suffix = bool(after_title is not None and "ZZSHORT" in rest[after_title:])
    dropped = "ZZSHORT" not in got_short
    return in_slot, in_title, in_prefix, in_suffix, dropped


def _local_pkg_text(pkg: str, local_texts: dict[str, str] | None) -> str | None:
    if not pkg or not local_texts:
        return None
    for name, text in local_texts.items():
        if Path(name).stem == pkg:
            return text
    return None


def heading_field_problems(h: HeadingCommand, macros: list[MacroDef], sites: list[Site],
                           sty_macros: dict[str, Macro] | None = None,
                           local_texts: dict[str, str] | None = None) -> list[str]:
    """Every field of a heading row (nargs, default, starred, star_from_call, title_arg, title_arg_n,
    short_arg, fixed_title, title_after_call, prefix, suffix, runs_appendix, startsection_level) against code's
    expansion of the verified definition with probe arguments. A row code cannot read fails loudly."""
    work = h
    extra_sites = list(sites)
    if h.origin == "class-knowledge":
        pkg = (h.package or "").strip()
        text = _local_pkg_text(pkg, local_texts)
        if text is None:
            return []
        fname = next(n for n, t in local_texts.items() if Path(n).stem == pkg)
        local_sites = [s for s in locate_all("", {fname: text}) if s.name == h.name]
        if not local_sites:
            return [f"\\{h.name}: class-knowledge package {pkg} is in the archive but has no definition "
                    f"of \\{h.name} code can read"]
        if len({ws_norm(re.sub(r"^\s*\\[A-Za-z@]+\*?", "", s.source)) for s in local_sites}) > 1:
            # TeX uses the definition in effect when the heading runs; with several different ones
            # (conditional branches, redefinitions) code cannot tell which: the row must come from source
            return [f"\\{h.name}: class-knowledge package {pkg} is in the archive and defines \\{h.name} "
                    f"{len(local_sites)} different ways; give the heading row from its source, not class-knowledge"]
        work = h.model_copy(update={"origin": None, "source": local_sites[-1].source})
        extra_sites = local_sites
    if not (work.source or "").strip():
        return []
    lab = f"\\{work.name}"
    mac = _heading_reading(work, macros, extra_sites)
    if mac is None:
        return [f"{lab}: heading row has no definition code can read (no macro row with the same source "
                f"and no readable definition site), so its fields cannot be checked"]
    probs: list[str] = []
    if int(h.nargs or 0) != int(mac.nargs or 0):
        probs.append(f"{lab}: heading nargs {h.nargs} != definition {mac.nargs}")
    if h.default != mac.default:
        probs.append(f"{lab}: heading default {h.default!r} != definition {mac.default!r}")
    table = {k: v for k, v in _model_macros_dict(macros).items() if k not in STANDARD_HEADINGS}
    for k, v in (sty_macros or {}).items():
        if k not in STANDARD_HEADINGS and k not in table:
            table[k] = v
    table[h.name] = mac
    mand = max(0, int(mac.nargs or 0) - (1 if mac.default is not None else 0))
    groups = "".join("{ARG" + "ABCDEFGH"[i] + "}" for i in range(min(mand, 8)))
    got = expand_macros(f"\\{h.name}{groups}{{ZZTAIL}}", table, max_rounds=8)
    m = HEADING_EXP_RE.search(got)
    if not m:
        return probs + [f"{lab}: heading probe {got[:120]!r} reaches no sectioning command or \\@startsection"]
    cmd = m.group(1)
    if cmd != "@startsection" and h.produces != "new-level" and cmd != h.produces:
        probs.append(f"{lab}: heading produces {h.produces} but the expansion reaches \\{cmd}")
    before, rest = got[:m.start()], got[m.end():]
    i = 0
    if cmd == "@startsection":
        args = []
        for _ in range(6):
            a, i2 = read_arg(rest, i)
            if a is None:
                break
            args.append(a)
            i = i2
        if len(args) < 6:
            return probs + [f"{lab}: \\@startsection in the expansion does not have its 6 arguments"]
        lv = args[1].strip()
        level = int(lv) if re.fullmatch(r"-?\d+", lv) else None
        if h.produces == "new-level" and level != h.startsection_level:
            probs.append(f"{lab}: startsection_level {h.startsection_level} != level {lv!r} in the expansion")
    j = skip_ws(rest, i)
    star = j < len(rest) and rest[j] == "*"
    if star:
        i = j + 1
    slot, i_slot = read_arg(rest, i, optional=True)
    title, i_title = read_arg(rest, i_slot)
    if title is None:
        return probs + [f"{lab}: the produced \\{cmd} has no title group in the expansion {got[:120]!r}"]
    after = rest[i_title:]
    tail_fed = ws_norm(title) == "ZZTAIL" and not ws_norm(after)
    if tail_fed:
        kind = "after"
    elif "ARGA" in title:
        kind = "arg"
    elif re.search(r"ARG[B-H]|ZZTAIL", title):
        kind = "other-arg"
    else:
        kind = "fixed"
    exp_sfc = kind == "after" and not star and slot is None
    if bool(h.star_from_call) != exp_sfc:
        probs.append(f"{lab}: star_from_call {h.star_from_call} but code expects {exp_sfc} "
                     f"(the call's * reaches \\{cmd} only for a bare alias)")
    if not exp_sfc and bool(h.starred) != star:
        probs.append(f"{lab}: starred {h.starred} but the expansion gives \\{cmd}{'*' if star else ''}")
    if kind == "arg":
        if int(h.title_arg_n or 1) != 1:
            probs.append(f"{lab}: the title is the first mandatory argument: title_arg_n must be 1")
        if not h.title_arg or h.title_after_call or (h.fixed_title or "").strip():
            probs.append(f"{lab}: the title is the first mandatory argument: title_arg true, title_after_call "
                         f"false, fixed_title empty")
    elif kind == "other-arg":
        want = int(h.title_arg_n or 1)
        letter = "ABCDEFGH"[want - 1] if 1 <= want <= 8 else ""
        if letter and f"ARG{letter}" in (title or ""):
            if not h.title_arg or h.title_after_call or (h.fixed_title or "").strip():
                probs.append(f"{lab}: the title is mandatory argument {want}: title_arg true, "
                             f"title_arg_n {want}, title_after_call false, fixed_title empty")
        else:
            probs.append(f"{lab}: the title of \\{cmd} is not mandatory argument {want} "
                         f"({title.strip()!r})")
    elif kind == "after":
        if mand > 0:
            probs.append(f"{lab}: the title comes after the command's own {mand} argument(s); the heading finder "
                         f"reads the first group after the call as the title, so this command is not supported")
        if (h.fixed_title or "").strip() or not (h.title_arg or h.title_after_call or int(h.nargs or 0) == 0):
            probs.append(f"{lab}: the title is the group written after the call: fixed_title empty and "
                         f"title_arg or title_after_call true")
    else:
        if h.title_arg:
            probs.append(f"{lab}: the expansion prints a fixed title {title.strip()!r}: title_arg must be false")
        if CS_RE.search(title):
            if not (h.fixed_title or "").strip():
                probs.append(f"{lab}: fixed_title is empty but the expansion prints {title.strip()!r}")
        elif ws_norm(h.fixed_title) != ws_norm(title):
            probs.append(f"{lab}: fixed_title {h.fixed_title!r} != {title.strip()!r} in the expansion")
    if kind == "arg":
        title_ph = "ARGA"
    elif kind == "other-arg" and 1 <= int(h.title_arg_n or 1) <= 8:
        title_ph = "ARG" + "ABCDEFGH"[int(h.title_arg_n or 1) - 1]
    else:
        title_ph = "ZZTITLE"
    opt_n = 1 if mac.default is not None else 0

    def hash_ph(m: re.Match) -> str:
        """#1 is the title (the prompt's rule); #k (k > 1) is the definition's argument k."""
        k = int(m.group(1))
        if k == 1:
            return title_ph
        idx = k - 1 - opt_n
        return "ARG" + "ABCDEFGH"[idx] if 0 <= idx < min(mand, 8) else m.group(0)

    def model_side(text: str) -> str:
        return ws_norm(expand_macros(re.sub(r"#([1-9])", hash_ph, text or ""), table, max_rounds=8))

    if re.search(r"ARG[A-H]|ZZ[A-Z]+", (h.prefix or "") + (h.suffix or "")):
        probs.append(f"{lab}: prefix/suffix carry a probe placeholder; write #1 for the title and #k for "
                     f"the definition's argument k (\\label{{#3}})")
    if model_side(h.prefix) != ws_norm(before):
        probs.append(f"{lab}: prefix {h.prefix!r} but the expansion has {before.strip()!r} before \\{cmd}")
    exp_suffix = after if tail_fed else _strip_tail(after)
    if model_side(h.suffix) != ws_norm(exp_suffix):
        probs.append(f"{lab}: suffix {h.suffix!r} but the expansion has {exp_suffix.strip()!r} after the title")
    has_app = bool(APPENDIX_RE.search(got))
    if bool(h.runs_appendix) != has_app:
        probs.append(f"{lab}: runs_appendix {h.runs_appendix} but \\appendix is {'' if has_app else 'not '}in the expansion")
    if cmd in STANDARD_HEADINGS:
        has_opt = mac.default is not None or bool(h.star_from_call)
        if not has_opt:
            if h.short_arg:
                probs.append(f"{lab}: short_arg true but the definition has no optional argument and is not a bare alias")
        else:
            in_slot, in_title, in_prefix, in_suffix, dropped = _zzshort_landing(h, mac, table, cmd)
            if h.short_arg:
                if not (dropped or in_slot) or in_title or in_prefix or in_suffix:
                    probs.append(f"{lab}: short_arg true: ZZSHORT must land in the produced command's [..] slot "
                                 f"or be dropped, not in the title/prefix/suffix")
            elif in_slot:
                probs.append(f"{lab}: short_arg false but ZZSHORT landed in the produced command's [..] slot")
    return probs


def environment_problems(envs: list[EnvDef], sites: list[Site], hay_norm: str) -> dict[str, list[str]]:
    """begin/end/nargs of each environment row against code's reading of its \\newenvironment site;
    a row with no site (made by a wrapper call) has begin and end contained in its verbatim source."""
    out: dict[str, list[str]] = {}
    env_sites = [s for s in sites if s.group == "environment"]
    for e in envs:
        probs: list[str] = []
        site = match_site(e.source, env_sites)
        if site is not None:
            rd = code_environments(site.source)
            if rd:
                c = rd[0]
                if c["name"] != e.name:
                    probs.append(f"environment {e.name}: its source defines {c['name']}")
                for key in ("begin", "end"):
                    if ws_norm(c[key]) != ws_norm(getattr(e, key)):
                        probs.append(f"environment {e.name}: {key} {getattr(e, key)!r} differs from the "
                                     f"\\newenvironment source ({c[key]!r})")
                if int(e.nargs or 0) != int(c["nargs"] or 0):
                    probs.append(f"environment {e.name}: nargs {e.nargs} != declared {c['nargs']}")
        else:
            if not ws_norm(e.source) or ws_norm(e.source) not in hay_norm:
                probs.append(f"environment {e.name}: source is not verbatim in the archive")
            for key in ("begin", "end"):
                val = getattr(e, key) or ""
                if val and ws_norm(val) not in ws_norm(e.source):
                    probs.append(f"environment {e.name}: {key} is not contained in its source")
        if probs:
            out["environment:" + e.name] = probs
    return out


def external_theorems(externals: list[ExternalName], have: set[str], used_envs: set[str]) -> list[dict]:
    """Theorem-table entries for verified external numbered blocks the body uses (e.g. algorithm from
    the algorithm package): printed name and counter from the model, package load checked by code.
    The style is a rendering choice (upright text, as for a definition)."""
    out = []
    for x in externals:
        name = _env_base(_strip_name(x.name))    # a row naming `algorithm*` is the theorem `algorithm` (the star is the PDF's columns)
        if x.what != "environment" or not x.numbered_block or name in have:
            continue
        if name not in used_envs and (name + "*") not in used_envs:
            continue
        out.append({"env": name, "printed_name": x.printed_name.strip(), "counter": (x.counter or name).strip(),
                    "within": (x.within or "").strip(), "numbered": True, "style": "definition",
                    "source": f"(external: {x.package or x.origin})", "by": "external"})
    return out


NOT_IN_BODY = "name does not occur in the document body"


def _admission_static(row: MacroDef, heading_names: set[str], sites: list[Site],
                      loaded_files: set[str]) -> str | None:
    """Every admission condition except "the document reaches the name"."""
    if row.name in heading_names:
        return "heading_commands row"
    if row.name in NAME_DENY:
        return "NAME_DENY"
    if INTERNAL_RX.search(row.body or ""):
        return "body contains @-internal"
    loc = row.location or ""
    if loc and not loc.startswith("main_flat.tex") and Path(loc).name not in loaded_files and Path(loc).stem not in loaded_files:
        if loc not in loaded_files:
            return "location is not a loaded file"
    if row.kind in {"renewcommand", "RenewDocumentCommand"}:
        earlier = [s for s in sites if s.name == row.name]
        row_site = match_site(row.source, sites)
        if row_site is None or not any(s.start < row_site.start for s in earlier):
            if not any(s.name == row.name and (row_site is None or s.start < row_site.start) for s in sites):
                return "renewcommand with no earlier definition site"
    return None


def body_reach(rows: list[MacroDef], main_flat: str, heading_names: set[str], sites: list[Site],
               loaded_files: set[str], code_all: dict[str, Macro] | None = None) -> set[str]:
    """Names the document body uses directly, or through the bodies of names it reaches whose
    rows may be expanded (fixpoint). 1409: the body has \\vx only, and \\vx -> \\vect{x}, so
    \\vect is reached too; a direct-occurrence test left 16 \\vect unexpanded (rerun6).

    Bodies followed: the model rows' body / let_target and code's own reading of the name
    (code_all: what normalize really expands, e.g. \\operatorname*{..} of a DeclareMathOperator)."""
    _, body, _ = split_document(main_flat)
    by_name: dict[str, list[MacroDef]] = {}
    for r in rows:
        by_name.setdefault(r.name, []).append(r)
    reach = set(CS_RE.findall(body))
    stack = list(reach)
    while stack:
        name = stack.pop()
        texts: list[str] = []
        named = by_name.get(name, [])
        ok_rows = [r for r in named if _admission_static(r, heading_names, sites, loaded_files) is None]
        for r in ok_rows:
            texts.append(r.body or "")
            if r.let_target:
                texts.append("\\" + r.let_target.lstrip("\\"))
        if code_all and name in code_all and (ok_rows or not named):
            texts.append(getattr(code_all[name], "body", "") or "")
        for x in CS_RE.findall(" ".join(texts)):
            if x not in reach:
                reach.add(x)
                stack.append(x)
    return reach


def admission(row: MacroDef, main_flat: str, heading_names: set[str], sites: list[Site],
              loaded_files: set[str], reach: set[str] | None = None) -> str | None:
    """Failed condition, or None if the row may be expanded.

    `reach` (body_reach): names the body reaches directly or through admitted bodies. Without
    it only a direct occurrence in the body counts (kept for callers that check one row)."""
    if row.name in heading_names:
        return "heading_commands row"
    if row.name in NAME_DENY:
        return "NAME_DENY"
    if INTERNAL_RX.search(row.body or ""):
        return "body contains @-internal"
    if reach is not None:
        if row.name not in reach:
            return NOT_IN_BODY
    else:
        _, body, _ = split_document(main_flat)
        if not re.search(r"\\" + re.escape(row.name) + r"(?![A-Za-z@])", body):
            return NOT_IN_BODY
    return _admission_static(row, heading_names, sites, loaded_files)


# ---------------------------------------------------------------------------
# Reuse check (P2)
# ---------------------------------------------------------------------------

class DigestStale(RuntimeError):
    pass


def digest_update_hint(pid: str) -> str:
    """The paid command that writes a reusable digest, then the $0 replay."""
    return (
        f"python3 -B scripts/pipeline.py {pid} --only latex_digest --update "
        f"(paid, once); then python3 -B scripts/pipeline.py {pid} --from inventory --no-model ($0)"
    )


def _blocked_digest(pid: str, error: Exception):
    """Re-raise ModelBlocked from ask() with the paid-update command. Stubbed ask() is unchanged.

    A BudgetStop (the model cannot be priced) stays a BudgetStop with its own advice:
    the paid --update command would be refused for the same reason (review 2026-12-14 R8)."""
    from src.llm import BudgetStop, ModelBlocked  # noqa: PLC0415
    if isinstance(error, BudgetStop):
        raise BudgetStop(
            f"{error}. latex_digest was refused because its model cannot be priced; nothing was sent. Add the "
            f"model's rate to scripts/prices.json, "
            f"then resume with: python3 -B scripts/pipeline.py {pid} --from latex_digest"
        ) from error
    msg = str(error)
    if "--only latex_digest --update" in msg:
        raise error
    raise ModelBlocked(
        f"{error}. A new paper needs one paid latex_digest; there is no stub digest. "
        f"Run: {digest_update_hint(pid)}"
    ) from error


def _simple_dump(mac: Macro) -> dict:
    return {"nargs": mac.nargs, "default": mac.default, "body": mac.body}


def _sty_dump(accepted: dict, report: dict) -> dict:
    used = {u["name"]: u for u in report.get("used", [])}
    out = {}
    for name, mac in accepted.items():
        rec = used.get(name, {})
        out[name] = {"nargs": mac.nargs, "default": mac.default, "body": mac.body,
                     "file": rec.get("file", ""), "line": rec.get("line", 0)}
    return out


def reuse_ok(stored: dict, main_flat: str, files_dir: Path | None) -> None:
    """Raise DigestStale if schema_version != SCHEMA_VERSION (missing counts) or code's reading of the
    sources changed. Schema 4 added other_definitions, external_names and HeadingCommand.package: a
    schema-3 digest has none of them and is never reused (rerun with --update)."""
    if stored.get("schema_version") != SCHEMA_VERSION:
        n = stored["schema_version"] if "schema_version" in stored else "missing"
        raise DigestStale(f"digest schema_version {n} is not {SCHEMA_VERSION}; rerun with --update")
    preamble, _body, _ = split_document(main_flat)
    code_macros, _skipped, _spans = collect_macros(preamble)
    sty_acc, sty_report = load_sty_macros(main_flat, files_dir if files_dir and files_dir.is_dir() else None)
    stored_simple = stored.get("simple_macros") or {}
    # a fresh run fills simple_macros from code's reading of the preamble AND of accepted local .sty
    # files (code_all below); look a stored row up in the same place (rerun7: a .sty macro was "gone")
    code_read = {**code_macros, **sty_acc}
    for name, entry in stored_simple.items():
        cur = code_read.get(name)
        if cur is None:
            raise DigestStale(f"digest stale: stored simple_macros \\{name} is gone; rerun with --update")
        now = _simple_dump(cur)
        if now.get("nargs") != entry.get("nargs") or now.get("body") != entry.get("body") or now.get("default") != entry.get("default"):
            raise DigestStale("digest stale: code's reading of the sources changed; rerun with --update")
    now_sty = _sty_dump(sty_acc, sty_report)
    stored_sty = stored.get("sty_macros") or {}
    if now_sty != stored_sty:
        raise DigestStale("digest stale: code's reading of the sources changed; rerun with --update")
    if "sty_report" in stored and sty_report != stored.get("sty_report"):
        raise DigestStale("digest stale: code's reading of the sources changed; rerun with --update")
    table = stored.get("macro_table")
    table_names = {r["name"] if isinstance(r, dict) else r.name for r in (table or [])}
    for name in list(code_macros) + list(sty_acc):
        if name in stored_simple:
            continue
        if table is None:
            continue
        if name not in table_names:
            raise DigestStale("digest stale: code's reading of the sources changed; rerun with --update")
    # triage partition: recompute over stored table
    local_texts = file_texts(main_flat, files_dir)
    sites = locate_all(main_flat, local_texts)
    code_all = dict(code_macros)
    code_all.update(sty_acc)
    simple, not_readable, case5 = set(), set(), set()
    for raw in table or []:
        row = MacroDef.model_validate(raw) if not isinstance(raw, MacroDef) else raw
        cm = code_all.get(row.name)
        if cm is None:
            case = 4
        else:
            case, _ = d2_problems(row, cm, sites)
        if case == 1:
            simple.add(row.name)
        elif case == 2:
            not_readable.add(row.name)
        elif case == 5:
            case5.add(row.name)
    stored_simple_names = set(stored_simple)
    stored_nr = set(stored.get("not_readable_by_code") or [])
    # extra names code reads that have a macro_table row are not stale (P2)
    extra = (simple | not_readable | case5) - stored_simple_names - stored_nr
    if extra - table_names:
        raise DigestStale("digest stale: code's reading of the sources changed; rerun with --update")
    if stored.get("not_readable_by_code") is not None and not_readable != stored_nr:
        raise DigestStale("digest stale: code's reading of the sources changed; rerun with --update")


# ---------------------------------------------------------------------------
# Call loop (P2, P4.9)
# ---------------------------------------------------------------------------

def _site_key(s: Site) -> str:
    return f"{s.file}:{s.start}:{s.name}"


def _macro_key(row: MacroDef) -> str:
    return f"{row.name}:{ws_norm(row.source)[:80]}"


def load_heading_commands(pid: str) -> list[dict] | None:
    path = stage_dir(pid, "latex_digest", create=False) / "latex_digest.json"
    if not path.is_file():
        return None
    try:
        data = read_json(path)
    except Exception:
        return None
    rows = data.get("heading_commands")
    return rows if isinstance(rows, list) else []


def _whole_check(slice_names: set[str] | None, allow_empty: bool, want_headings: bool = False,
                 macros_must_be_empty: bool = False):
    """Reply-level checks. A requested name is answered by a macro row or by an `unresolved`
    entry naming it (2106 rerun6: an unresolved answer for \\rvu was counted as missing).
    `macros_must_be_empty`: the payload told the model to send no macro rows (call A without a
    macro slice, the sections call); any macro row is a hard problem."""
    def check(reply) -> list[str]:
        problems = []
        macros = list(getattr(reply, "macros", []) or [])
        if macros_must_be_empty:
            if macros:
                problems.append(
                    f"macros must be empty in this call (the macro rows are asked in separate calls); "
                    f"got {len(macros)} row(s)"
                )
            return problems
        names = {m.name for m in macros}
        answered = set(names)
        for u in list(getattr(reply, "unresolved", []) or []):
            answered |= {_strip_name(n) for n in (u.names or []) if _strip_name(n)}
        if slice_names is not None and not allow_empty:
            missing = slice_names - answered
            if missing:
                problems.append(f"reply missing requested names {sorted(missing)}")
            # extras allowed on B calls
        if not allow_empty and slice_names and not macros and not (slice_names & answered):
            problems.append("empty macros list for a non-empty slice")
        if allow_empty and not macros:
            return []
        return problems
    return check


def _halved_item(item: str, which: str) -> str:
    return item + which


# Tables code derives from the model rows; on reuse they must come out the same as stored.
REDERIVED_KEYS = ("simple_macros", "model_macros", "not_expanded", "not_readable_by_code",
                  "superseded_rows", "theorems", "preamble", "unresolved", "heading_coverage_info")


def _canon(value) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False)


def _first_difference(old, new) -> str:
    """Short, readable account of where a stored table and code's table part (list/dict aware)."""
    if isinstance(old, list) and isinstance(new, list):
        o = {_canon(x) for x in old}
        n = {_canon(x) for x in new}
        gone, added = sorted(o - n)[:3], sorted(n - o)[:3]
        if gone or added:
            return f"only stored: {'; '.join(x[:160] for x in gone) or '-'} | only now: {'; '.join(x[:160] for x in added) or '-'}"
    if isinstance(old, dict) and isinstance(new, dict):
        keys = sorted(k for k in set(old) | set(new) if _canon(old.get(k)) != _canon(new.get(k)))[:5]
        return "entries differ: " + ", ".join(keys)
    return f"stored {_canon(old)[:160]} | now {_canon(new)[:160]}"


def stored_model_rows(stored: dict) -> dict[str, list]:
    """The model's rows of a stored digest, as the models a fresh run would hold before its checks.
    Rows code wrote itself (`by: code` or `by: external`: fallback theorems/environments, leftover
    unresolved files) are not model rows. A row the schema rejects → DigestStale."""
    def rows(key: str, cls, skip_code: bool = True) -> list:
        out = []
        for raw in stored.get(key) or []:
            if not isinstance(raw, dict) or (skip_code and raw.get("by") in ("code", "external")):
                continue
            data = {k: v for k, v in raw.items() if k not in ("by", "used_in_body")}
            try:
                out.append(cls.model_validate(data))
            except Exception as error:  # noqa: BLE001
                raise DigestStale(f"digest stale: stored {key} row does not fit the current schema "
                                  f"({type(error).__name__}: {str(error).splitlines()[0][:160]}); rerun with --update")
        return out
    unres = []
    for raw in stored.get("unresolved") or []:
        if isinstance(raw, dict) and raw.get("by") == "model":
            unres.append(raw)
    return {
        "macros": rows("macro_table", MacroDef, skip_code=False),
        "headings": rows("heading_commands", HeadingCommand, skip_code=False),
        "non_headings": rows("non_heading_commands", NonHeadingCommand, skip_code=False),
        "theorems": rows("theorems", TheoremDef),
        "environments": rows("environments", EnvDef),
        "other_definitions": rows("other_definitions", OtherDefinition, skip_code=False),
        "external_names": rows("external_names", ExternalName, skip_code=False),
        "unresolved": rows_from(unres, Unresolved),
    }


def rows_from(raws: list[dict], cls) -> list:
    out = []
    for raw in raws:
        data = {k: v for k, v in raw.items() if k != "by"}
        try:
            out.append(cls.model_validate(data))
        except Exception as error:  # noqa: BLE001
            raise DigestStale(f"digest stale: stored unresolved row does not fit the current schema "
                              f"({type(error).__name__}); rerun with --update")
    return out


def run_digest(pid: str, model: str, thinking: str, update: bool) -> int:
    from src.llm import Degenerate, ModelBlocked, ModelFailed, Truncated, ask, logger_for, lower_thinking  # noqa: PLC0415

    out = stage_dir(pid, "latex_digest") / "latex_digest.json"
    flat = need(stage_dir(pid, "sources", create=False) / "main_flat.tex", "sources").read_text(encoding="utf-8")
    files_dir = stage_dir(pid, "sources", create=False) / "files"
    files_dir_ok = files_dir if files_dir.is_dir() else None
    preamble, body, _ = split_document(flat)
    local_texts = file_texts(flat, files_dir_ok)
    loaded = scan_loaded_files(flat, files_dir_ok)
    loaded_stems = set(loaded)
    load_names = load_command_names(flat, local_texts, loaded_stems)
    required, leftover = required_sites(flat, local_texts, loaded_stems)
    macro_sites, thm_sites, env_sites = split_required(required)
    marker = stage_dir(pid, "latex_digest") / "required_sites.json"
    write_json(marker, {
        "required": [{"file": s.file, "start": s.start, "end": s.end, "name": s.name, "form": s.form, "group": s.group} for s in required],
        "unresolved": {f: [s.name for s in sites] for f, sites in leftover.items()},
    })

    # A stored digest is reused only if current code would accept it: code's reading of the sources
    # (reuse_ok) AND the same row checks, fix-round gate and derived tables as a fresh run
    # (rerun7: rerun6's 2610.35037 digest with counter 'theorem' for [dummy] and Mult "not in body"
    # was reused silently). No model call on this path; a digest that fails is never reused.
    reuse = out.exists() and not update
    stored: dict = {}
    if reuse:
        stored = read_json(out)
        try:
            reuse_ok(stored, flat, files_dir_ok)
        except DigestStale as error:
            print(f"FAILED: {error}\n  Run: {digest_update_hint(pid)}", file=sys.stderr)
            return 1

    sites = locate_all(flat, local_texts)
    b_cmds, b_envs = body_names(flat, sites)
    code_macros, _skipped, _spans = collect_macros(preamble)
    sty_acc, sty_report = load_sty_macros(flat, files_dir_ok)
    sty_dump = _sty_dump(sty_acc, sty_report)
    # the whole document: a \newtheorem written in the body is compared too
    code_thm = code_theorems(flat)
    code_env = code_environments(preamble)

    base_payload = build_payload(flat, files_dir_ok, required, leftover, loaded)
    a_has_macros = len(macro_sites) <= ROWS_PER_CALL
    calls_log: list[dict] = []

    def record(item: str, outcome: str, call_id: str | None = None, superseded_by: list[str] | None = None, slice_n: int = 0):
        entry = {"item": item, "slice": slice_n, "outcome": outcome}
        if call_id:
            entry["call_id"] = call_id
        if superseded_by:
            entry["superseded_by"] = superseded_by
        calls_log.append(entry)

    def do_ask(item, schema, extra, check, thinking_level, n_rows: int = 0, max_attempts=None):
        payload = base_payload + (("\n\n" + extra) if extra else "")
        ceiling = digest_output_ceiling(thinking_level, n_rows)
        try:
            return ask(
                pid, item=item, step=STEP, prompt_stage="latex_digest", payload=payload,
                schema=schema, check=check, model=model, thinking=thinking_level,
                on_truncation="raise", max_attempts=max_attempts,
                max_output_tokens=ceiling,
            )
        except ModelBlocked as error:
            _blocked_digest(pid, error)

    collected_macros: list[MacroDef] = []
    collected_headings: list[HeadingCommand] = []
    collected_non_h: list[NonHeadingCommand] = []
    collected_thms: list[TheoremDef] = []
    collected_envs: list[EnvDef] = []
    collected_unres: list[Unresolved] = []
    collected_other: list[OtherDefinition] = []
    collected_ext: list[ExternalName] = []

    hay_norm = ws_norm("\n".join([flat, *local_texts.values()]))

    def repair_row(r):
        """JSON string-escape and \\n repairs, kept only when the result is verbatim (see above)."""
        if getattr(r, "source", ""):
            r.source = unescape_newlines(repair_json_escapes(r.source, hay_norm), hay_norm)
        src_norm = ws_norm(getattr(r, "source", "") or "")
        for f in ("body", "let_target", "begin", "end"):
            val = getattr(r, f, None)
            if isinstance(val, str) and val:
                setattr(r, f, unescape_newlines(repair_json_escapes(val, src_norm or hay_norm), src_norm or hay_norm))
        return r

    def ingest_macros(rows: list[MacroDef], replace: bool = False):
        by_key = {_macro_key(m): m for m in collected_macros}
        for m in rows:
            repair_row(m)
            k = _macro_key(m)
            if k in by_key:
                if replace:
                    idx = next(i for i, x in enumerate(collected_macros) if _macro_key(x) == k)
                    collected_macros[idx] = m
                    by_key[k] = m
                else:
                    old = by_key[k]
                    if ws_norm(old.body) != ws_norm(m.body) or old.nargs != m.nargs or old.default != m.default:
                        raise ModelFailed(f"duplicate row \\{m.name} disagrees with an earlier copy")
            elif replace and any(x.name == m.name for x in collected_macros):
                idx = next(i for i, x in enumerate(collected_macros) if x.name == m.name)
                old_k = _macro_key(collected_macros[idx])
                by_key.pop(old_k, None)
                collected_macros[idx] = m
                by_key[k] = m
            else:
                collected_macros.append(m)
                by_key[k] = m

    def ingest_headings(rows: list[HeadingCommand]):
        for h in rows:
            repair_row(h)
            idx = next((i for i, x in enumerate(collected_headings) if x.name == h.name), None)
            if idx is not None:
                collected_headings[idx] = h
            else:
                collected_headings.append(h)

    def ingest_non_headings(rows: list[NonHeadingCommand]):
        for r in rows:
            repair_row(r)
            idx = next((i for i, x in enumerate(collected_non_h) if x.name == r.name), None)
            if idx is not None:
                collected_non_h[idx] = r
            else:
                collected_non_h.append(r)

    def ingest_thms(rows: list[TheoremDef]):
        for t in rows:
            repair_row(t)
            idx = next((i for i, x in enumerate(collected_thms) if x.env == t.env), None)
            if idx is not None:
                collected_thms[idx] = t
            else:
                collected_thms.append(t)

    def ingest_envs(rows: list[EnvDef]):
        for e in rows:
            repair_row(e)
            idx = next((i for i, x in enumerate(collected_envs) if x.name == e.name), None)
            if idx is not None:
                collected_envs[idx] = e
            else:
                collected_envs.append(e)

    def ingest_other(rows: list[OtherDefinition]):
        for o in rows:
            repair_row(o)
            idx = next((i for i, x in enumerate(collected_other) if ws_norm(x.source) == ws_norm(o.source)), None)
            if idx is not None:
                collected_other[idx] = o
            else:
                collected_other.append(o)

    def ingest_ext(rows: list[ExternalName]):
        for x in rows:
            idx = next((i for i, y in enumerate(collected_ext)
                        if _strip_name(y.name) == _strip_name(x.name) and y.what == x.what), None)
            if idx is not None:
                collected_ext[idx] = x
            else:
                collected_ext.append(x)

    def ingest_sections(reply):
        ingest_headings(list(reply.heading_commands))
        ingest_non_headings(list(reply.non_heading_commands))
        ingest_thms(list(reply.theorems))
        ingest_envs(list(reply.environments))
        ingest_other(list(reply.other_definitions))
        ingest_ext(list(reply.external_names))

    def chunk(sites_list: list[Site], n: int) -> list[list[Site]]:
        """Slices of n sites; a last slice below 10 sites joins the slice before it (asked together,
        never a failure after paid calls)."""
        out = [sites_list[i:i + n] for i in range(0, len(sites_list), n)] if sites_list else []
        if len(out) >= 2 and len(out[-1]) < 10:
            last = out.pop()
            out[-1] = out[-1] + last
        return out

    if not reuse:
        # Call A. Without a macro slice (more macro sites than ROWS_PER_CALL) the payload says so and
        # code enforces it: 2106 rerun6 listed every macro anyway and was cut at MAX_TOKENS twice.
        a_extra = "" if a_has_macros else NO_MACROS_EXTRA
        a_slice = list(macro_sites) if a_has_macros else []
        # call A also lists other_definitions and external_names (about one short entry per body name)
        n_body_names = (len(b_cmds) + len(b_envs)) // 4
        a_n_rows = (len(required) + 20 if a_has_macros else len(thm_sites) + len(env_sites) + 20) + n_body_names
        a_check = (_whole_check({s.name for s in a_slice}, allow_empty=False, want_headings=True) if a_has_macros
                   else _whole_check(set(), allow_empty=True, want_headings=True, macros_must_be_empty=True))
        try:
            try:
                reply_a = do_ask("paper", DigestReply, a_extra, a_check, thinking, n_rows=a_n_rows)
                record("paper", "accepted", slice_n=len(a_slice))
            except Truncated as err_a:
                if a_has_macros or lower_thinking(thinking) == thinking:
                    raise
                # nothing to split: ask the same sections once more with less thinking (it ran out of room)
                record("paper", "truncated", getattr(err_a, "call_id", None), superseded_by=["paper_lower"])
                reply_a = do_ask("paper_lower", DigestReply, a_extra, a_check, lower_thinking(thinking), n_rows=a_n_rows)
                record("paper_lower", "accepted", slice_n=0)
            ingest_macros(list(reply_a.macros))
            ingest_sections(reply_a)
            collected_unres.extend(reply_a.unresolved)
        except Truncated as err:
            if a_has_macros:
                b_chunks = chunk(macro_sites, ROWS_PER_CALL)
                sup = ["sections"] + [f"digest_{i+1:02d}" for i in range(len(b_chunks))]
                record("paper", "truncated", getattr(err, "call_id", None), superseded_by=sup)
                a_has_macros = False
                sec_extra = NO_MACROS_EXTRA
                try:
                    reply_sec = do_ask(
                        "sections", DigestReply, sec_extra,
                        _whole_check(set(), allow_empty=True, want_headings=True, macros_must_be_empty=True),
                        thinking,
                        n_rows=len(thm_sites) + len(env_sites) + 20 + (len(b_cmds) + len(b_envs)) // 4,
                    )
                    record("sections", "accepted", slice_n=0)
                    ingest_sections(reply_sec)
                    collected_unres.extend(reply_sec.unresolved)
                except Truncated as e2:
                    raise ModelFailed("sections: reply cut at MAX_TOKENS", call_id=getattr(e2, "call_id", None)) from e2
                except ModelFailed as e2:
                    if getattr(e2, "no_response", False):
                        print(f"FAILED: API error, digest stopped: {e2}", file=sys.stderr)
                        return 1
                    raise
            else:
                raise ModelFailed("call A truncated with no macro slice", call_id=getattr(err, "call_id", None)) from err
        except ModelFailed as err:
            if getattr(err, "no_response", False):
                print(f"FAILED: API error, digest stopped: {err}", file=sys.stderr)
                return 1
            raise

        # B calls
        remaining = [] if a_has_macros else list(macro_sites)

        queue = [(f"digest_{i+1:02d}", sl) for i, sl in enumerate(chunk(remaining, ROWS_PER_CALL))]
        while queue:
            item, sl = queue.pop(0)
            extra = "ANSWER ONLY FOR THESE DEFINITION SITES:\n" + "\n".join(
                f"  {s.file} {s.form} \\{s.name} offsets {s.start}-{s.end}" for s in sl
            )
            try:
                r = do_ask(item, DigestMacrosReply, extra, _whole_check({s.name for s in sl}, False), thinking, n_rows=len(sl))
                record(item, "accepted", slice_n=len(sl))
                ingest_macros(list(r.macros))
                collected_unres.extend(r.unresolved)
            except Truncated as err:
                # any slice of 2 or more sites is halved and asked again; only one site that still
                # does not fit is a failure
                if len(sl) < 2:
                    raise ModelFailed(f"{item}: a single definition site still truncates",
                                      call_id=getattr(err, "call_id", None)) from err
                mid = max(len(sl) // 2, 1)
                a_item, b_item = _halved_item(item, "a"), _halved_item(item, "b")
                record(item, "truncated", getattr(err, "call_id", None), superseded_by=[a_item, b_item])
                queue = [(a_item, sl[:mid]), (b_item, sl[mid:])] + queue
            except ModelFailed as err:
                if getattr(err, "no_response", False):
                    print(f"FAILED: API error, digest stopped: {err}", file=sys.stderr)
                    return 1
                raise
    else:
        # reuse: the stored model rows, exactly as written, go through the checks below
        try:
            stored_rows = stored_model_rows(stored)
        except DigestStale as error:
            print(f"FAILED: {error}", file=sys.stderr)
            return 1
        collected_macros.extend(stored_rows["macros"])
        collected_headings.extend(stored_rows["headings"])
        collected_non_h.extend(stored_rows["non_headings"])
        collected_thms.extend(stored_rows["theorems"])
        collected_envs.extend(stored_rows["environments"])
        collected_unres.extend(stored_rows["unresolved"])
        collected_other.extend(stored_rows["other_definitions"])
        collected_ext.extend(stored_rows["external_names"])

    # Row problems and fix rounds
    code_all = dict(code_macros)
    code_all.update(sty_acc)

    def row_problems(m: MacroDef) -> list[str]:
        probs = check_verbatim_containment(m, flat, local_texts, loaded_stems)
        site = match_site(m.source, sites)
        probs += check_nargs_default(m, site)
        cm = code_all.get(m.name)
        _case, dp = d2_problems(m, cm, sites)
        if (m.location or "").endswith(".cls") or Path(m.location or "").suffix == ".cls":
            dp = []
        probs += dp
        return probs

    def all_row_problems() -> dict[str, list[str]]:
        outp: dict[str, list[str]] = {}
        reached = reached_names(
            flat, local_texts, loaded_stems, collected_macros, collected_headings,
            collected_envs, sty_acc,
        )
        non_h_names = {r.name for r in collected_non_h}
        for m in collected_macros:
            p = row_problems(m)
            if p:
                outp[_macro_key(m)] = p
        for h in collected_headings:
            p = check_verbatim_containment(h, flat, local_texts, loaded_stems)
            if h.origin == "class-knowledge":
                p += class_knowledge_problems(h, load_names, local_texts)
                p += heading_field_problems(h, collected_macros, sites, sty_acc, local_texts)
            elif not p:
                p += heading_field_problems(h, collected_macros, sites, sty_acc, local_texts)
            if p:
                outp["heading:" + h.name] = p
        outp.update(environment_problems(collected_envs, sites, hay_norm))
        outp.update(other_definition_problems(collected_other, flat, local_texts, sites))
        local_cmds, local_envs = defined_in_archive(sites, loaded_stems, collected_macros, collected_headings,
                                                    collected_thms, collected_envs, collected_other, sty_acc)
        outp.update(external_name_problems(collected_ext, load_names, local_cmds, local_envs))
        unres_names = {_strip_name(n) for u in collected_unres for n in (u.names or []) if _strip_name(n)}
        covered_cmds = (local_cmds | non_h_names | unres_names
                        | {_strip_name(x.name) for x in collected_ext if x.what == "command"}
                        | {h.name for h in collected_headings})
        covered_envs = (local_envs | unres_names
                        | {_strip_name(x.name) for x in collected_ext if x.what == "environment"})
        body_cov = body_coverage_problems(b_cmds, b_envs, covered_cmds, covered_envs)
        for nh in collected_non_h:
            p = check_non_heading_row(
                nh, collected_headings, sites, flat, local_texts, loaded_stems,
                macros=collected_macros, sty_macros=sty_acc,
            )
            if p:
                outp["non_heading:" + nh.name] = p
        for idx, u in enumerate(collected_unres):
            p = check_unresolved_row(u, flat, local_texts, loaded_stems)
            if p:
                outp[f"unresolved:{u.file}:{idx}"] = p
        outp_cov = coverage_problems(required, leftover, collected_macros, collected_headings,
                                     collected_thms, collected_envs, collected_unres, flat)
        cons = consistency_problems(
            collected_macros, collected_headings, required=required, sty_macros=sty_acc,
            reached=reached, non_heading=non_h_names,
        )
        thp = theorem_problems(collected_thms, code_thm + wrapper_theorems(flat, collected_macros, code_thm, sites), sites)
        extra = outp_cov + cons + thp + body_cov
        if extra:
            outp["__global__"] = extra
        return outp

    if reuse:
        problems_now = all_row_problems()
        if problems_now:
            lines = [f"{k}: {'; '.join(v[:3])}" for k, v in list(problems_now.items())[:8]]
            print("FAILED: stored latex_digest.json no longer verifies under current code "
                  f"({sum(len(v) for v in problems_now.values())} problem(s)); rerun with --update\n  "
                  + "\n  ".join(lines), file=sys.stderr)
            return 1

    attempts: dict[str, int] = {}
    round_i = 0
    while True:
        failed = all_row_problems()
        failed_keys = [k for k in failed if k != "__global__"]
        global_probs = failed.get("__global__") or []
        if not failed_keys and not global_probs:
            break
        global_keys = [f"global:{p}" for p in global_probs]
        all_keys = failed_keys + global_keys
        by_key = {_macro_key(m): m for m in collected_macros}
        rows_to_fix = [by_key[k] for k in failed_keys if k in by_key]
        missing_sites = []
        for msg in global_probs:
            m = re.search(r"missing row for (\S+) site \\(\S+) at (\d+)", msg)
            if m:
                missing_sites.append((m.group(1), m.group(2), int(m.group(3)), msg))
        for k in all_keys:
            attempts[k] = attempts.get(k, 1)
            if attempts[k] >= 4:
                detail = "; ".join(failed[k][:5]) if k in failed else k.removeprefix("global:")
                raise ModelFailed(f"{k}: still failing after 4 attempts: {detail}")
        round_i += 1
        item = f"fix_{round_i:02d}"
        # config.json thinking.escalate_after_rejections: a key rejected that many times is asked
        # again with escalate_to (a rejected *answer*; a cut reply thinks less, see Truncated below)
        from src.config import escalation  # noqa: PLC0415
        _n, escalate_to = escalation()
        third = any(attempts.get(k, 1) >= _n for k in all_keys)
        level = escalate_to if third else thinking
        extra_lines = ["ROWS TO FIX:"]
        for k in failed_keys:
            extra_lines.append(f"- {k}: " + "; ".join(failed[k]))
        for tup in missing_sites:
            extra_lines.append(f"- missing {tup[0]} \\{tup[1]} at {tup[2]}: {tup[3]}")
        for p in global_probs:
            if not p.startswith("missing row for "):
                extra_lines.append(f"- {p}")
        extra_lines.append("ACCEPTED ROWS (context):")
        for m in collected_macros:
            if _macro_key(m) not in failed:
                extra_lines.append(f"\\{m.name} nargs={m.nargs} body={m.body[:80]}")
        need_full_schema = (
            any(k.startswith(("heading:", "non_heading:", "environment:", "other_definition:", "external:"))
                for k in failed_keys)
            or any(
                "heading_commands" in p or "non_heading_commands" in p
                or "heading probe" in p or "heading chain" in p
                or "ZZSHORT" in p or "theorem" in p or "environment" in p
                or "external_names" in p or "other_definitions" in p
                for p in global_probs
            )
        )
        if need_full_schema and not rows_to_fix and not missing_sites and all(
            "heading" in p or "ZZSHORT" in p or "non_heading" in p for p in global_probs
        ) and all(k.startswith("heading:") or k.startswith("non_heading:") for k in failed_keys):
            extra_lines.append("ANSWER ONLY FOR THESE SECTIONS: heading_commands, non_heading_commands.")
        extra = "\n".join(extra_lines)
        requested = {m.name for m in rows_to_fix} | {t[1] for t in missing_sites}
        fix_schema = DigestReply if need_full_schema else DigestMacrosReply
        fix_n_rows = len(rows_to_fix) + len(missing_sites) + len(global_probs) + 5
        try:
            r = do_ask(
                item, fix_schema,
                extra, _whole_check(requested if requested else None, allow_empty=not requested),
                level, n_rows=fix_n_rows, max_attempts=1,
            )
            record(item, "accepted")
            ingest_macros(list(r.macros), replace=True)
            if hasattr(r, "heading_commands") and r.heading_commands:
                ingest_headings(list(r.heading_commands))
            if hasattr(r, "non_heading_commands") and r.non_heading_commands:
                ingest_non_headings(list(r.non_heading_commands))
            if hasattr(r, "theorems") and r.theorems:
                ingest_thms(list(r.theorems))
            if hasattr(r, "environments") and r.environments:
                ingest_envs(list(r.environments))
            # a failing other_definitions / external_names entry is dropped when the reply answers one of
            # its names again (a corrected entry or a row); otherwise it stays and fails again loudly
            reply_names = ({m.name for m in r.macros}
                           | {h.name for h in getattr(r, "heading_commands", [])}
                           | {t.env for t in getattr(r, "theorems", [])}
                           | {e.name for e in getattr(r, "environments", [])}
                           | {_strip_name(n) for o in getattr(r, "other_definitions", []) for n in o.names})
            bad_other = {int(k.rsplit(":", 1)[1]) for k in failed_keys if k.startswith("other_definition:")}
            if bad_other:
                collected_other[:] = drop_answered_other(collected_other, bad_other, reply_names)
            bad_ext = {k.split(":", 1)[1] for k in failed_keys if k.startswith("external:")}
            if bad_ext:
                collected_ext[:] = [x for x in collected_ext
                                    if not (f"{x.what}:{_strip_name(x.name)}" in bad_ext and _strip_name(x.name) in reply_names)]
            if hasattr(r, "other_definitions") and r.other_definitions:
                ingest_other(list(r.other_definitions))
            if hasattr(r, "external_names") and r.external_names:
                ingest_ext(list(r.external_names))
            if any(k.startswith("unresolved:") for k in failed_keys):
                bad_idxs = {int(k.rsplit(":", 1)[1]) for k in failed_keys if k.startswith("unresolved:")}
                collected_unres = [u for i, u in enumerate(collected_unres) if i not in bad_idxs]
            collected_unres.extend(r.unresolved)
            for k in all_keys:
                attempts[k] = attempts.get(k, 1) + 1
        except Truncated as err:
            # a cut reply ran out of room: the retry thinks less, never more (llm.ask's rule too)
            cut_level = lower_thinking(level)
            if len(rows_to_fix) <= 1 and not missing_sites:
                raise ModelFailed(f"{item}: a single row still truncates", call_id=getattr(err, "call_id", None)) from err
            mid = max(len(rows_to_fix) // 2, 0)
            record(item, "truncated", getattr(err, "call_id", None),
                   superseded_by=[item + "a", item + "b"])

            def half_ask(suffix, subset):
                it = item + suffix
                ex = "ROWS TO FIX:\n" + "\n".join(f"- {_macro_key(m)}: " + "; ".join(failed[_macro_key(m)]) for m in subset)
                rr = do_ask(it, DigestMacrosReply, ex, _whole_check({m.name for m in subset}, False), cut_level, n_rows=len(subset) + 5, max_attempts=1)
                record(it, "accepted")
                ingest_macros(list(rr.macros), replace=True)
            try:
                if rows_to_fix[:mid]:
                    half_ask("a", rows_to_fix[:mid])
                if rows_to_fix[mid:]:
                    half_ask("b", rows_to_fix[mid:])
            except Truncated as e2:
                raise ModelFailed(f"{item}: truncated half still truncates", call_id=getattr(e2, "call_id", None)) from e2
            except ModelFailed as e2:
                if getattr(e2, "no_response", False):
                    print(f"FAILED: API error, digest stopped: {e2}", file=sys.stderr)
                    return 1
                record(item, "rejected", getattr(e2, "call_id", None), superseded_by=[f"fix_{round_i+1:02d}"])
                for k in all_keys:
                    attempts[k] = attempts.get(k, 1) + 1
        except ModelFailed as err:
            if getattr(err, "no_response", False):
                print(f"FAILED: API error, digest stopped: {err}", file=sys.stderr)
                return 1
            record(item, "rejected", getattr(err, "call_id", None), superseded_by=[f"fix_{round_i+1:02d}"])
            for k in all_keys:
                attempts[k] = attempts.get(k, 1) + 1

    # Build stored tables (D2a)
    simple_macros: dict = {}
    not_readable: list[str] = []
    not_expanded: list[dict] = []
    model_macros: list[dict] = []
    heading_names = {h.name for h in collected_headings}
    loaded_file_names = set(local_texts) | loaded_stems
    reach = body_reach(collected_macros, flat, heading_names, sites, loaded_file_names, code_all)
    superseded_rows: list[dict] = []
    for m in collected_macros:
        cm = code_all.get(m.name)
        case, _ = d2_problems(m, cm, sites)
        if cm is not None and (m.location or "").endswith(".cls"):
            case = 4
        if case == 6:
            site6 = match_site(m.source, sites)
            superseded_rows.append({"name": m.name, "file": site6.file if site6 else "",
                                    "start": site6.start if site6 else None,
                                    "note": "earlier definition, overridden by a later site; verified against "
                                            "code's reading of its own site"})
        if case == 1 and cm is not None:
            simple_macros[m.name] = _simple_dump(cm)
        elif case == 5 and cm is not None:
            simple_macros[m.name] = _simple_dump(cm)
        elif case == 2:
            not_readable.append(m.name)
        cond = admission(m, flat, heading_names, sites, loaded_file_names, reach)
        if cond:
            not_expanded.append({"name": m.name, "reason": cond})
        elif case in (2, 4) or (case != 1 and case != 5):
            if case in (2, 4) and cond is None:
                model_macros.append(m.model_dump())
        elif case in (2,) and cond is None:
            model_macros.append(m.model_dump())
        if case == 2 and cond is None:
            if m.model_dump() not in model_macros:
                model_macros.append(m.model_dump())

    # admitted N4 rows (not_readable) go to model_macros
    for m in collected_macros:
        if m.name in not_readable:
            cond = admission(m, flat, heading_names, sites, loaded_file_names, reach)
            if cond is None and not any(x.get("name") == m.name for x in model_macros):
                model_macros.append(m.model_dump())

    verified_thms = [t.model_dump() for t in collected_thms]
    if not verified_thms:
        verified_thms = list(code_thm)
    # a numbered block from a loaded package (e.g. algorithm) comes from the model's external_names
    # entry, package load checked by code; no guessed entry (an uncovered \begin{algorithm} failed above)
    verified_thms += external_theorems(collected_ext, {t["env"] for t in verified_thms}, b_envs)
    class_knowledge = [{"name": h.name, "package": h.package, "reason": h.reason}
                       for h in collected_headings if h.origin == "class-knowledge"]
    for ck in class_knowledge:
        print(f"WARNING: \\{ck['name']} accepted from knowledge of {ck['package']} (loaded, file not in the archive); "
              f"code cannot read its definition, the PDF heading check is the evidence")

    final_unresolved, ignored_model_unresolved = trim_and_build_unresolved(leftover, collected_unres)

    written_at = logger_for(pid).utc_now().isoformat()
    reached_final = reached_names(
        flat, local_texts, loaded_stems, collected_macros, collected_headings,
        collected_envs, sty_acc,
    )
    non_h_names = {r.name for r in collected_non_h}
    cov_info = heading_coverage_info_rows(
        collected_macros, collected_headings, required=required, sty_macros=sty_acc,
        reached=reached_final, non_heading=non_h_names,
    )
    result = {
        "schema_version": SCHEMA_VERSION,
        "simple_macros": simple_macros,
        "complex_macros": [],
        "skipped": [],
        "theorems": verified_thms,
        "environments": [e.model_dump() for e in collected_envs] or [e for e in code_env if e.get("simple")],
        "model_macros": model_macros,
        "unresolved": final_unresolved,
        "ignored_model_unresolved": ignored_model_unresolved,
        "model": model,
        "sty_macros": sty_dump,
        "sty_report": sty_report,
        "preamble": standard_preamble(verified_thms) if verified_thms else "",
        "macro_table": [m.model_dump() for m in collected_macros],
        "heading_commands": [h.model_dump() for h in collected_headings],
        "non_heading_commands": [r.model_dump() for r in collected_non_h],
        "heading_coverage_info": cov_info,
        "class_knowledge_headings": class_knowledge,
        "other_definitions": [dict(o.model_dump(), used_in_body=bool({_strip_name(n) for n in o.names} & (b_cmds | b_envs)))
                              for o in collected_other],
        "external_names": [x.model_dump() for x in collected_ext],
        "not_readable_by_code": not_readable,
        "superseded_rows": superseded_rows,
        "not_expanded": not_expanded,
        "required_sites": [{"file": s.file, "start": s.start, "end": s.end, "name": s.name, "form": s.form, "group": s.group} for s in required],
        "payload_files": payload_files_info(flat, files_dir_ok),
        "written_at": written_at,
        "calls": calls_log,
    }
    if reuse:
        # a key added after the digest was written (e.g. superseded_rows) agrees when it comes out empty
        diffs = [k for k in REDERIVED_KEYS
                 if not (k not in stored and not result.get(k))
                 and _canon(result.get(k)) != _canon(stored.get(k))]
        if diffs:
            print("FAILED: stored latex_digest.json differs from what current code derives from its own "
                  f"rows ({', '.join(diffs)}); rerun with --update", file=sys.stderr)
            for k in diffs[:4]:
                print(f"  {k}: {_first_difference(stored.get(k), result.get(k))}", file=sys.stderr)
            return 1
        print(f"OK: {rel(out)} exists, re-verified with current code (use --update to ask again)")
        return 0
    write_json(out, result)
    print(f"OK: {len(collected_macros)} macro rows, {len(collected_headings)} heading command(s), "
          f"{len(verified_thms)} theorem env(s) -> {rel(out)}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    parser.add_argument("--update", action="store_true")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking-level", default=DEFAULT_THINKING, choices=THINKING_LEVELS)
    args = parser.parse_args()
    out = stage_dir(args.paper_id, "latex_digest") / "latex_digest.json"
    if out.exists() and not args.update:
        return run_digest(args.paper_id, args.model, args.thinking_level, False)
    try:
        return run_digest(args.paper_id, args.model, args.thinking_level, args.update)
    except Exception as error:
        from src.llm import Degenerate, ModelFailed  # noqa: PLC0415
        if isinstance(error, Degenerate):
            print(f"FAILED: reply degenerated twice in {error.section}.{error.field} (call {error.call_id})", file=sys.stderr)
            return 1
        if isinstance(error, ModelFailed):
            print(f"FAILED: {error}", file=sys.stderr)
            return 1
        raise


if __name__ == "__main__":
    sys.exit(main())
