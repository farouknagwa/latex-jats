"""What a document class's \\maketitle does to \\thefootnote, read from the class file's own structure.

`article.cls`, `report.cls` and `book.cls` define \\maketitle twice:

    \\if@titlepage
      \\newcommand\\maketitle{\\begin{titlepage}% ... no \\thefootnote change: the notes print as 1, 2 ...
    \\else
      \\newcommand\\maketitle{\\par\\begingroup\\renewcommand\\thefootnote{\\@fnsymbol\\c@footnote}% ... *, dagger ...
    \\fi

Which branch is compiled depends on the class default (article: notitlepage; report, book: titlepage) and on the
`titlepage` / `notitlepage` option of \\documentclass. Looking for "a \\thefootnote fnsymbol line near \\maketitle"
finds the second branch in all three, which is wrong for report and book (1406.2661v1_simbook printed the digit 1
where the converter wrote *). This module evaluates the class text instead:

  1. the value of `\\if@titlepage` for the options in force: the class's own `\\DeclareOption{titlepage}{..}` /
     `{notitlepage}{..}` bodies, its default statements and `\\ExecuteOptions`, then the user's options;
  2. every `\\maketitle` definition with the conditionals around it (`\\if..` / `\\else` / `\\fi`); a definition in a
     branch that is not compiled is dropped;
  3. the surviving definition's body (and the class macros it calls) is searched for a `\\thefootnote` set to
     \\fnsymbol / \\@fnsymbol.

A class that defines no \\maketitle itself is followed through its \\LoadClass. Whatever cannot be read (an
unbalanced \\if..\\fi, a conditional other than \\if@titlepage around the definition, a definition inside a group,
a \\fnsymbol setting that no active \\maketitle reaches, a missing class file) answers None with the reason:
the caller defers, it never guesses.

Pure: text in, answer out (the caller reads the class files).
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Iterable

from src.texutil import read_arg, strip_comments

MAX_LOAD_DEPTH = 4
MACRO_DEPTH = 3

_NAME = r"[A-Za-z@]+"
_IF_TOKEN = re.compile(r"\\(if[A-Za-z@]*|else|fi)(?![A-Za-z@])")
# etoolbox / ifthen tests written \ifname{..}{..}{..}: macros that take their branches as arguments, no \fi
_MACRO_STYLE_IF = {
    "ifthenelse", "iftoggle", "ifbool", "ifstrequal", "ifdef", "ifundef", "ifcsdef", "ifcsundef", "ifdefempty",
    "ifdefvoid", "ifdefstring", "ifdefequal", "ifdefmacro", "ifdefparam", "ifdefprefix", "ifcsstring", "ifcsequal",
    "ifcsempty", "ifcsvoid", "ifcsmacro", "ifcsparam", "ifcsprefix", "ifblank", "ifstrempty", "ifnumcomp",
    "ifnumequal", "ifnumgreater", "ifnumless", "ifnumodd", "ifdimcomp", "ifdimequal", "ifdimgreater", "ifdimless",
    "ifboolexpr", "ifinlist", "ifinstring", "ifpatchable", "ifltxcounter", "ifrmnum", "ifnotblank", "ifnumber",
    "ifstrcmp", "ifstrequalexp", "ifdefined@cs", "ifundefined"}
_NOT_A_COND_BEFORE = re.compile(r"\\(?:newif|let|def|gdef|edef|xdef|csname|string|noexpand)\s*$")
_LET_VALUE = re.compile(r"\\let\s*\\[A-Za-z@]+\s*=?\s*$")
_FN_SET = re.compile(
    r"\\(?:re|provide)?newcommand\*?\s*\{?\s*\\thefootnote\s*\}?\s*(?:\[[^\]]*\]\s*)*\{[^{}]*fnsymbol"
    r"|\\(?:g|e|x)?def\s*\\thefootnote\s*\{[^{}]*fnsymbol")
_MAKETITLE_DEF = re.compile(
    r"\\(?P<cmd>(?:re|provide)?newcommand)\*?\s*\{?\s*\\maketitle\s*\}?"
    r"|\\(?:long|outer|global|e|g|x)*def\s*\\maketitle(?![A-Za-z@])"
    r"|\\let\s*\\maketitle(?![A-Za-z@])\s*=?\s*(?P<let>\\[A-Za-z@]+)?")
# the statements that set the class's titlepage switch: \@titlepagetrue, or the etoolbox toggle quantumarticle uses
_TP_SET = (r"\\@titlepage(?P<nl>true|false)(?![A-Za-z@])"
           r"|\\(?P<tg>toggletrue|togglefalse)\s*\{@titlepage\}"
           r"|\\settoggle\s*\{@titlepage\}\s*\{(?P<st>true|false)\}")
_LOADCLASS = re.compile(r"\\LoadClass(?P<with>WithOptions)?\*?\s*(?:\[(?P<opts>[^\]]*)\])?\s*\{(?P<name>[^}]+)\}")


@dataclass
class Reading:
    """`value`: True = the compiled \\maketitle sets \\thefootnote to \\fnsymbol, False = it does not, None = cannot
    tell (`why` says what code could not read). `titlepage`: the \\if@titlepage value used (None when it
    did not matter or could not be read)."""
    value: bool | None
    why: str = ""
    titlepage: bool | None = None


# ---------------------------------------------------------------------------
# Text helpers
# ---------------------------------------------------------------------------

def _depths(text: str) -> list[int]:
    """Group depth in front of every offset of text (len(text) + 1 entries)."""
    out = [0] * (len(text) + 1)
    depth, i, n = 0, 0, len(text)
    while i < n:
        out[i] = depth
        ch = text[i]
        if ch == "\\":
            if i + 1 < n:
                out[i + 1] = depth
            i += 2
            continue
        depth += (ch == "{") - (ch == "}")
        i += 1
    for j in range(i, n + 1):
        out[j] = depth
    return out


def _group_depths(text: str) -> list[int]:
    """Group depth in front of every offset; the two groups of \\iftoggle{..}{..}{..} are branches, not a macro
    body, and do not count (a definition in one is still the class's own flow)."""
    depth = _depths(text)
    for _n, a, b, _br in _toggle_spans(text):
        for k in range(a, b + 1):
            depth[k] -= 1
    return depth


def macro_body(text: str, i: int) -> str | None:
    """Replacement text of a \\def/\\newcommand whose name ended at `i` (parameter text and [n][default] skipped)."""
    j = i
    while j < len(text) and text[j] not in "{[":
        if text[j] == "%":
            nl = text.find("\n", j)
            j = len(text) if nl < 0 else nl + 1
            continue
        if text[j] in " \t\n":
            j += 1
            continue
        if text[j] == "#":
            j += 1
            while j < len(text) and text[j].isdigit():
                j += 1
            continue
        break
    while True:
        arg, k = read_arg(text, j, optional=True)
        if arg is None:
            break
        j = k
    body, _ = read_arg(text, j)
    return body


def _def_end(text: str, i: int) -> int:
    """Offset after the braced body of the definition whose name ended at i (i when there is none)."""
    j = i
    while j < len(text) and text[j] != "{":
        if text[j] == "[":
            _, k = read_arg(text, j, optional=True)
            if k == j:
                break
            j = k
        elif text[j] in " \t\n#" or text[j].isdigit():
            j += 1
        else:
            break
    _, k = read_arg(text, j)
    return k


@dataclass
class _Cond:
    name: str            # "if@titlepage", "iftrue", "ifx", ...
    branch: str          # "then" | "else"
    negated: bool


def _toggle_spans(text: str) -> list[tuple[str, int, int, str]]:
    """(condition name, start, end, branch) of the two groups of every `\\iftoggle{name}{then}{else}`; the toggle
    `@titlepage` is the same condition as `\\if@titlepage`."""
    out = []
    for m in re.finditer(r"\\iftoggle\s*\{([^{}]*)\}", text):
        name = "if@titlepage" if m.group(1).strip() == "@titlepage" else "toggle:" + m.group(1).strip()
        i = m.end()
        for branch in ("then", "else"):
            j = i
            while j < len(text) and text[j].isspace():
                j += 1
            arg, end = read_arg(text, j)
            if arg is None or text[j:j + 1] != "{":
                break
            out.append((name, j + 1, end - 1, branch))
            i = end
    return out


def _conditionals(text: str, positions: list[int], depth: list[int]) -> tuple[dict[int, list[_Cond]], str]:
    """({pos: the \\if.. branches around it, outermost first}, "" or why \\if/\\else/\\fi do not balance).

    Only the conditionals at group depth 0 are the class's structure: an \\if..\\fi inside a macro body is part of
    what that macro does when it runs and says nothing about which definitions are compiled."""
    want = sorted(set(positions))
    out: dict[int, list[_Cond]] = {}
    stack: list[list] = []   # [name, branch, negated]
    wi = 0
    spans = _toggle_spans(text)

    def chain() -> list[_Cond]:
        return [_Cond(c[0], c[1], c[2]) for c in stack]

    def at(pos: int) -> list[_Cond]:
        return chain() + [_Cond(n, br, False) for n, a, b, br in spans if a <= pos < b]
    for m in _IF_TOKEN.finditer(text):
        while wi < len(want) and want[wi] < m.start():
            out[want[wi]] = at(want[wi])
            wi += 1
        word = m.group(1)
        if depth[m.start()] > 0:
            continue
        if word == "fi":
            if not stack:
                return {}, f"\\fi without \\if at offset {m.start()}"
            stack.pop()
        elif word == "else":
            if not stack:
                return {}, f"\\else without \\if at offset {m.start()}"
            stack[-1][1] = "else"
        else:
            before = text[max(0, m.start() - 60):m.start()]
            if _NOT_A_COND_BEFORE.search(before) or _LET_VALUE.search(before):
                continue                      # \newif\if@x, \let\iffoo\iftrue: no \fi follows
            if word in _MACRO_STYLE_IF:
                continue                      # \ifthenelse{..}{..}{..}, \iftoggle{..}{..}{..}: a macro, no \fi
            negated = bool(re.search(r"\\unless\s*$", before))
            stack.append([word, "then", negated])
    while wi < len(want):
        out[want[wi]] = at(want[wi])
        wi += 1
    if stack:
        return {}, f"{len(stack)} \\if without \\fi at the end of the class file"
    return out, ""


def _chain_state(chain: list[_Cond], titlepage: bool | None) -> str:
    """active | inactive | unknown for a definition inside these \\if branches."""
    state = "active"
    for c in chain:
        if c.name == "if@titlepage":
            if titlepage is None:
                state = "unknown" if state == "active" else state
                continue
            value = titlepage != c.negated
        elif c.name in ("iftrue", "iffalse"):
            value = (c.name == "iftrue") != c.negated
        else:
            state = "unknown" if state == "active" else state
            continue
        if (c.branch == "then") != value:
            return "inactive"
    return state


# ---------------------------------------------------------------------------
# \if@titlepage
# ---------------------------------------------------------------------------

def _tp_value(m: re.Match) -> bool:
    return (m.group("nl") or m.group("st") or m.group("tg").replace("toggle", "")) == "true"


def _option_values(text: str) -> dict[str, bool]:
    """{option: \\@titlepage value it sets} from \\DeclareOption{titlepage}{..} / {notitlepage}{..} (and the X forms)."""
    out: dict[str, bool] = {}
    for m in re.finditer(r"\\DeclareOptionX?\*?\s*\{(" + _NAME + r")\}", text):
        body, _ = read_arg(text, m.end())
        if body is None:
            continue
        t = re.search(_TP_SET, body)
        if t:
            out[m.group(1)] = _tp_value(t)
    return out


def _user_titlepage(options: Iterable[str]) -> tuple[bool | None, str]:
    names = {o.split("=")[0].strip() for o in options}
    on, off = "titlepage" in names, "notitlepage" in names
    if on and off:
        return None, "both titlepage and notitlepage are in the options"
    return (True if on else False if off else None), ""


def titlepage_value(text: str, options: Iterable[str], read_class: Callable[[str], str | None],
                    _depth: int = 0, _seen: tuple = ()) -> tuple[bool | None, str]:
    """(value of \\if@titlepage when \\begin{document} is reached, "") or (None, why)."""
    opts = list(options)
    decl = _option_values(text)
    value: bool | None = None
    depth = _group_depths(text)
    statements = []
    for m in re.finditer(_TP_SET + r"|\\ExecuteOptionsX?\s*(?:\[[^\]]*\])?\s*\{(?P<ex>[^{}]*)\}", text):
        if depth[m.start()] != 0:
            continue                          # inside a \DeclareOption body or a macro: not the class's own flow
        statements.append(m)
    cond_at, why = _conditionals(text, [m.start() for m in statements], depth) if statements else ({}, "")
    if why:
        return None, why
    for m in statements:
        if cond_at.get(m.start()):
            return None, "a default of \\if@titlepage is set inside another \\if branch"
        if m.group("ex") is None:
            value = _tp_value(m)
        else:
            for name in [x.strip() for x in m.group("ex").split(",") if x.strip()]:
                if name in decl:
                    value = decl[name]
    user, why = _user_titlepage(opts)
    if why:
        return None, why
    if user is not None and ("titlepage" if user else "notitlepage") in decl:
        value = decl["titlepage" if user else "notitlepage"]
    elif user is not None:
        passed = _base_class(text, opts)
        if passed and _depth < MAX_LOAD_DEPTH and passed[0] not in _seen:
            base_text = read_class(passed[0])
            if base_text is not None:
                v, _w = titlepage_value(strip_comments(base_text), passed[1], read_class, _depth + 1, _seen + (passed[0],))
                if v is not None:
                    value = v
    if value is None:
        base = _base_class(text, opts, always=True)
        if base and _depth < MAX_LOAD_DEPTH and base[0] not in _seen:
            base_text = read_class(base[0])
            if base_text is None:
                return None, f"the class loads {base[0]}.cls, which cannot be read"
            return titlepage_value(strip_comments(base_text), base[1], read_class, _depth + 1, _seen + (base[0],))
        return None, "the class file sets no default for \\if@titlepage"
    return value, ""


def _base_class(text: str, options: list[str], always: bool = False) -> tuple[str, list[str]] | None:
    """(base class, the options it receives) of the class's first top-level \\LoadClass; options reach it by
    \\LoadClassWithOptions or \\PassOptionsToClass (always=True: the default too, which no option changes)."""
    m = _LOADCLASS.search(text)
    if not m:
        return None
    name = m.group("name").strip()
    if m.group("with"):
        return name, options
    given = [o.strip() for o in (m.group("opts") or "").split(",") if o.strip()]
    if "PassOptionsToClass" in text or always:
        return name, given + (options if "PassOptionsToClass" in text else [])
    return None


# ---------------------------------------------------------------------------
# \maketitle
# ---------------------------------------------------------------------------

def _macro_def_re(name: str) -> re.Pattern:
    return re.compile(r"\\(?:re|provide)?newcommand\*?\s*\{?\s*\\" + re.escape(name) + r"\s*\}?(?![A-Za-z@])"
                      r"|\\(?:long|outer|global|e|g|x)*def\s*\\" + re.escape(name) + r"(?![A-Za-z@])")


def _reached_text(text: str, depth: list[int], body: str, spans: list[tuple[int, int]],
                  start: int, end: int, levels: int, seen: set) -> str:
    """The body and (up to `levels` deep) the bodies of the class macros it names; their spans are added to `spans`."""
    spans.append((start, end))
    out = body
    if levels <= 0:
        return out
    for name in sorted(set(re.findall(r"\\(" + _NAME + r")", body))):
        if name in seen or name in ("maketitle", "thefootnote"):
            continue
        for m in _macro_def_re(name).finditer(text):
            if depth[m.start()] != 0:
                continue
            seen.add(name)
            b = macro_body(text, m.end())
            if b is None:
                continue
            e = _def_end(text, m.end())
            out += "\n" + _reached_text(text, depth, b, spans, m.start(), e, levels - 1, seen)
    return out


def maketitle_reading(text: str, options: Iterable[str], read_class: Callable[[str], str | None],
                      _depth: int = 0, _seen: tuple = ()) -> Reading:
    """Does the \\maketitle this class compiles (for these \\documentclass options) set \\thefootnote to \\fnsymbol?"""
    opts = [o.strip() for o in options if o and o.strip()]
    clean = strip_comments(text)
    depth = _group_depths(clean)
    defs = []
    for m in _MAKETITLE_DEF.finditer(clean):
        if m.group("let"):
            if m.group("let") == "\\relax" and depth[m.start()] > 0:
                continue                      # \global\let\maketitle\relax at the end of the definition itself
            if depth[m.start()] > 0:
                continue
            defs.append((m, "let"))
        else:
            defs.append((m, "def"))
    nested = [m for m, kind in defs if depth[m.start()] > 0]
    if nested:
        return Reading(None, f"\\maketitle is defined inside a group or macro at offset {nested[0].start()} of the class file")
    lets = [m for m, kind in defs if kind == "let"]
    if lets:
        return Reading(None, f"\\maketitle is \\let to another macro ({clean[lets[0].start():lets[0].end()].strip()[:40]})")
    if not defs:
        base = _base_class(clean, opts, always=True)
        if base is None or _depth >= MAX_LOAD_DEPTH or base[0] in _seen:
            return Reading(None, "the class file defines no \\maketitle and loads no other class")
        if base[0].startswith(("\\", "#")):
            return Reading(None, f"the class defines no \\maketitle and loads a class chosen at run time ({base[0]})")
        base_text = read_class(base[0])
        if base_text is None:
            return Reading(None, f"the class defines no \\maketitle and loads {base[0]}.cls, which cannot be read")
        return maketitle_reading(base_text, base[1], read_class, _depth + 1, _seen + (base[0],))
    cond_at, why = _conditionals(clean, [m.start() for m, _k in defs], depth)
    if why:
        return Reading(None, why)
    needs_tp = any(c.name == "if@titlepage" for m, _k in defs for c in cond_at[m.start()])
    titlepage = None
    if needs_tp:
        titlepage, why = titlepage_value(clean, opts, read_class)
        if titlepage is None:
            return Reading(None, f"cannot tell which branch of \\if@titlepage is compiled: {why}")
    active, inactive, unknown = [], [], []
    for m, _k in defs:
        state = _chain_state(cond_at[m.start()], titlepage)
        {"active": active, "inactive": inactive, "unknown": unknown}[state].append(m)
    if unknown:
        names = ", ".join(sorted({"\\" + c.name for m in unknown for c in cond_at[m.start()] if c.name != "if@titlepage"})) or "?"
        return Reading(None, f"\\maketitle is defined under a conditional the class text does not decide ({names})", titlepage)
    if not active:
        return Reading(None, "no \\maketitle definition is compiled for these options", titlepage)
    m = active[-1]                            # a later \renewcommand wins
    body = macro_body(clean, m.end())
    if body is None:
        return Reading(None, "the \\maketitle definition has no readable body", titlepage)
    spans: list[tuple[int, int]] = []
    reached = _reached_text(clean, depth, body, spans, m.start(), _def_end(clean, m.end()), MACRO_DEPTH, {"maketitle"})
    if _FN_SET.search(reached):
        return Reading(True, "", titlepage)
    dead = [(x.start(), _def_end(clean, x.end())) for x in inactive]
    stray = [f for f in _FN_SET.finditer(clean)
             if not any(a <= f.start() < b for a, b in spans) and not any(a <= f.start() < b for a, b in dead)]
    if stray:
        # at group depth 0 and under no undecided conditional it is a statement of the class's own flow: every
        # footnote counter prints as \fnsymbol from the start (slides.cls), \maketitle included
        top, why = _conditionals(clean, [f.start() for f in stray], depth)
        if not why and all(depth[f.start()] == 0 and _chain_state(top[f.start()], titlepage) == "active" for f in stray):
            return Reading(True, "", titlepage)
        return Reading(None, f"\\thefootnote is set to \\fnsymbol at offset {stray[0].start()} of the class file, "
                             f"outside the \\maketitle this class compiles", titlepage)
    return Reading(False, "", titlepage)
