r"""The source text as a typesetter prints it: the paper's own macros and environments that ADD content.

The source-side readers (inventory words / formulas / graphics / captions, the order and graphics checks)
read the LaTeX the author wrote. A paper's own

    \newcommand{\myfig}[2]{\includegraphics[width=#1\linewidth]{#2}}
    \newenvironment{proofsketch}{\par\emph{Proof sketch.}\ }{\hfill$\square$\par}

prints a graphic, words and a formula that the written call sites never show: the PDF prints them and
normalize / pandoc expand them, so the XML holds them. A reader that does not expand them counts the file name
`trans.png` as words, misses "Proof sketch." and the `$\square$`, and has one image fewer than the XML.

This module is the one place that does the expansion for the readers. It SHARES normalize's code: the same
`texutil.expand_macros` (and `expand_delim_macros`) for commands, the same `texutil.expand_environments` /
`env_is_simple` for `\newenvironment`, the same digest rules for which macros are expanded
(`apply_digest_macros`, moved out of normalize), the same register clean-up (`latexfix.TEX_REGISTER_RE`) and the
same idea of "this body brings a float, citation, equation" that normalize's `texutil.FLOAT_MACRO` has.

What is expanded is decided by CODE, from the definition: only a macro / environment whose code PRINTS or ADDS
something the readers count (words, a formula, an `\includegraphics`, a footnote, a caption, a float, a citation) is expanded, and only where a call site is. A macro that only restyles (`\textbf{#1}`)
or only passes an argument on (`\subsection{#1}`) is left as written: its argument is already read at the call
site. A macro defined but never called prints nothing and adds nothing; a definition site is never content
(it is blanked here); verbatim is not read; math is shielded (a macro in a formula is not touched, the formula
is counted whole). `\renewcommand` / `\renewenvironment` are not expanded (they restyle LaTeX internals, as in
collect_macros). A macro whose body holds a heading command is the structure stage's, not expanded here.

Verified model facts (03_latex_digest/facts.json, src/facts.py) ADD to this, never remove from it:

  * a name with a model role citation / reference / front is structural: never expanded here (the same deny
    stymacros uses);
  * a `graphic` row with a verified `file_arg` makes that argument of a call an image when code cannot expand the
    definition itself (a package or class command). For a LOCAL definition the row is only a witness: the
    definition must hold `\includegraphics` (code's measure, and the expansion then yields the image); a local
    macro the model calls a graphic whose definition has none is NOT counted and a line says so;
  * `no_print` / `formatting` / `text` rows never veto: code reads the definition, and a disagreement
    (the model says nothing is printed, the code finds printed content) is logged `facts: ...` and code wins
    (counting the content is the direction that cannot hide a loss).

`unknown` is not in the rows, so it defers to code. No model, no network, no stage output is read.
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import re
from dataclasses import dataclass

from src import facts
from src.latexfix import TEX_REGISTER_RE
from src.texutil import (
    HEADING_COMMANDS,
    LOCAL_DEFINING,
    NEWENV,
    PARAM_RE,
    Macro,
    collect_environments,
    collect_macros,
    env_is_simple,
    expand_delim_macros,
    expand_environments,
    expand_macros,
    mask_verbatim,
    match_brace,
    read_arg,
    scan_environments,
    find_bibliography,
    scan_math,
    skip_ws,
    split_document,
    substitute_args,
    tex_words,
    verbatim_span_re,
)
from src.texutil import _escaped_backslash  # noqa: E402  (the one escape rule expand_macros uses)

# commands that put something the readers count into the text, whatever their arguments are: an image, a note,
# a caption, a citation, a float or an equation. A \label / \ref key alone is NOT content (it prints no word and
# the inventory has never counted a key: drop_unprinted_args reads them as unprinted), unlike normalize's
# FLOAT_MACRO, which also expands those for its label scan.
_COUNTED_CMD = re.compile(
    r"\\(?:includegraphics|includesvg|footnote|footnotetext|caption)(?![A-Za-z@])"
    r"|\\cite[a-zA-Z]*\s*[\[{]|\\begin\s*\{(?:figure|table|equation|align)")
# math the readers count as a formula (delimiters, or a display environment)
_MATH_CODE = re.compile(
    r"(?<!\\)\$|\\\(|\\\[|\\begin\s*\{(?:equation|align|alignat|gather|multline|flalign|eqnarray|displaymath|math|dmath)\*?\}")
_HEADING_CALL = re.compile(r"\\(?:" + "|".join(HEADING_COMMANDS) + r")\*?(?![A-Za-z@])")
_BEGIN_ENV = re.compile(r"\\begin\s*\{([^{}]*)\}")


# ---------------------------------------------------------------------------
# The digest's rules for which macros are expanded (shared with normalize)
# ---------------------------------------------------------------------------

def model_macro(row: dict) -> Macro:
    """A 03_latex_digest model_macros row as a Macro. An empty optional default ([] in
    \\newcommand\\x[1][]{..}) stays "" (an optional argument); only a missing one is None."""
    return Macro(row["name"], int(row["nargs"]), row.get("default"), row["body"], row["source"])


def apply_digest_macros(macros: dict[str, Macro], mac: dict | None) -> dict[str, Macro]:
    """03_latex_digest rules on a macro table, IN PLACE: drop the macros the digest calls complex, add the
    model's standard rewrites (model_macros, and macro_table rows code cannot read whose body is verbatim in
    their source), drop what it set aside (`not_expanded`: unused names, NAME_DENY, heading commands).
    normalize builds its table with this; the source readers build theirs with it, so both see one table."""
    if not mac:
        return macros
    for name in mac.get("complex_macros", []):
        macros.pop(name, None)
    for m in mac.get("model_macros", []):
        if (m.get("arg_spec") or "").strip():   # an xparse command: its spec is not a Macro's nargs (the row says nargs 0): xparse_definitions reads it
            continue
        macros[m["name"]] = model_macro(m)
    not_expanded_names = {
        (x.get("name") if isinstance(x, dict) else x)
        for x in (mac.get("not_expanded") or [])
    }
    for m in mac.get("macro_table") or []:
        name = m.get("name")
        if not name or name in not_expanded_names:
            continue
        if name not in (mac.get("not_readable_by_code") or []):
            continue
        body_txt = m.get("body") or ""
        src = m.get("source") or ""
        if (m.get("arg_spec") or "").strip():
            continue   # an xparse command (see model_macros above)
        if body_txt and body_txt not in src:
            continue
        macros[name] = Macro(name, int(m.get("nargs") or 0), m.get("default"), body_txt, src)
    for name in not_expanded_names:
        macros.pop(name, None)
    return macros


# ---------------------------------------------------------------------------
# Registry: the stage's digest (set once per stage, as src/facts.py is)
# ---------------------------------------------------------------------------

_DIGEST: dict | None = None
_DIGEST_KEY = ""


def register_digest(digest: dict | None) -> None:
    """Set this process's digest (stage entry points call it with the stored latex_digest.json, or None)."""
    global _DIGEST, _DIGEST_KEY
    _DIGEST = digest if isinstance(digest, dict) else None
    _DIGEST_KEY = hashlib.sha256(repr(sorted(
        (k, repr(v)) for k, v in (_DIGEST or {}).items()
        if k in ("complex_macros", "model_macros", "macro_table", "not_readable_by_code", "not_expanded", "environments")
    )).encode("utf-8")).hexdigest() if _DIGEST else ""
    _flat_cached.cache_clear()
    _table_cached.cache_clear()


# ---------------------------------------------------------------------------
# Definitions with arguments: xparse commands / environments and \newenvironment{x}[n][default]
# ---------------------------------------------------------------------------
# texutil.collect_macros reads \newcommand / \def (it expands the optional first argument and the mandatory ones);
# texutil.collect_environments reads \newenvironment but only an environment WITHOUT arguments can be put in place of
# \begin / \end (env_is_simple: normalize hands the others to pandoc, which expands them itself). The XML therefore holds
# what such a definition prints, and the source readers must too (REVIEW_2026-12-14 section 13, b1 and b2):
#
#   \NewDocumentCommand{\hello}{m O{x}}{Hello #1 (#2)}          \NewDocumentEnvironment{xfig}{O{h} m}{\begin{figure}[#1]}{\caption{#2}\end{figure}}
#   \newenvironment{myfig}[1][h]{\begin{figure}[#1]\centering}{\end{figure}}
#
# Argument specs read: m (mandatory), o / O{default} (optional [..]), s (star), t<c> (optional token), d<l><r> /
# D<l><r>{default} (delimited optional), r<l><r> / R<l><r>{default} (delimited required); `+` and `!` prefixes are layout.
# Anything else (e, E, g, G, u, v, b: embellishments, verbatim, until) is NOT read: the definition is left unexpanded and
# one line on stderr names it (unknown defers, nothing is guessed). An absent optional argument without a default is
# xparse's own `-NoValue-`; `\IfValueTF` / `\IfNoValueTF` / `\IfBooleanTF` (and the T / F forms) are decided from it after
# the substitution. Identity: a paper without such definitions reads byte for byte as before.

NO_VALUE = "-NoValue-"
BOOL_TRUE, BOOL_FALSE = r"\BooleanTrue", r"\BooleanFalse"
_XDEF = re.compile(r"\\(New|Declare|Provide)(?:Expandable)?Document(Command|Environment)(?![A-Za-z@])\s*")
_XCOND = re.compile(r"\\(If(?:No)?Value|IfBoolean)(TF|T|F)(?![A-Za-z@])")


@dataclass
class XMacro(Macro):
    """A command defined with an xparse argument spec: Macro's name / body / source, and the spec the arguments are
    read by (`nargs` counts its parameters). expand_macros cannot read it: typeset expands it with `expand_xmacros`."""
    spec: tuple = ()


def parse_arg_spec(spec: str) -> tuple | None:
    """xparse argument spec -> tuple of ("m",) | ("o", default|None) | ("s",) | ("t", char) | ("d", l, r, default|None) |
    ("r", l, r, default|None); None when it holds anything this reader does not know."""
    out: list[tuple] = []
    i = 0
    while i < len(spec):
        c = spec[i]
        i += 1
        if c.isspace() or c in "+!":
            continue
        if c == "m":
            out.append(("m",))
        elif c == "o":
            out.append(("o", None))
        elif c == "s":
            out.append(("s",))
        elif c == "O":
            default, j = read_arg(spec, i)
            if default is None or spec[skip_ws(spec, i):skip_ws(spec, i) + 1] != "{":
                return None
            out.append(("o", default))
            i = j
        elif c == "t":
            if i >= len(spec) or spec[i] in "\\{}" or spec[i].isspace():
                return None
            out.append(("t", spec[i]))
            i += 1
        elif c in "dDrR":
            if i + 1 >= len(spec) or any(ch in "\\{}" or ch.isspace() for ch in spec[i:i + 2]):
                return None
            l, r = spec[i], spec[i + 1]
            i += 2
            default = None
            if c in "DR":
                default, j = read_arg(spec, i)
                if default is None or spec[skip_ws(spec, i):skip_ws(spec, i) + 1] != "{":
                    return None
                i = j
            out.append(("d" if c in "dD" else "r", l, r, default))
        else:
            return None
    return tuple(out)


def _read_delimited(text: str, i: int, left: str, right: str) -> tuple[str | None, int]:
    """The text between `left` and `right` that start at/after i (brace groups skipped), (None, i) when there is none."""
    j = skip_ws(text, i)
    if text[j:j + 1] != left:
        return None, i
    depth, k = 0, j + 1
    while k < len(text):
        ch = text[k]
        if ch == "\\":
            k += 2
            continue
        if ch == "{":
            end = match_brace(text, k)
            if end < 0:
                return None, i
            k = end + 1
            continue
        if ch == right and depth == 0:
            return text[j + 1:k], k + 1
        if left != right and ch == left:
            depth += 1
        elif left != right and ch == right:
            depth -= 1
        k += 1
    return None, i


def read_spec_args(text: str, i: int, spec: tuple) -> tuple[list[str], int] | None:
    """The arguments a spec takes from `text` at i: (values for #1.., end offset), None when a required one is missing."""
    args: list[str] = []
    for item in spec:
        kind = item[0]
        if kind == "m":
            a, i2 = read_arg(text, i)
            if a is None:
                return None
        elif kind == "o":
            opt, i2 = read_arg(text, i, optional=True)
            a = opt if opt is not None else (item[1] if item[1] is not None else NO_VALUE)
        elif kind in ("s", "t"):
            j = skip_ws(text, i)
            tok = "*" if kind == "s" else item[1]
            if text[j:j + 1] == tok:
                a, i2 = BOOL_TRUE, j + 1
            else:
                a, i2 = BOOL_FALSE, i
        else:   # d / r: delimited
            got, i2 = _read_delimited(text, i, item[1], item[2])
            if got is None:
                if kind == "r" and item[3] is None:
                    return None
                a, i2 = (item[3] if item[3] is not None else NO_VALUE), i
            else:
                a = got
        args.append(a)
        i = i2
    return args, i


def default_args(spec: tuple) -> list[str]:
    """What the arguments are when none were given (an `\\end{x}` whose `\\begin{x}` is not in the text)."""
    out = []
    for item in spec:
        k = item[0]
        if k == "m":
            out.append("")
        elif k in ("s", "t"):
            out.append(BOOL_FALSE)
        elif k == "o":
            out.append(item[1] if item[1] is not None else NO_VALUE)
        else:
            out.append(item[3] if item[3] is not None else NO_VALUE)
    return out


def _xparse_conditions(text: str) -> str:
    r"""`\IfValueTF{<arg>}{T}{F}`, `\IfNoValueTF`, `\IfBooleanTF` (and the T / F forms) of a body whose parameters are
    already substituted: the branch is chosen from the argument. A test whose argument is not settled (still holds a
    parameter, or is some other text) is left as written."""
    if "\\If" not in text:
        return text
    for _ in range(8):
        out, pos, changed = [], 0, False
        for m in _XCOND.finditer(text):
            if m.start() < pos:
                continue
            arg, i = read_arg(text, m.end())
            if arg is None or "#" in arg:
                continue
            form = m.group(2)
            branches = []
            for _k in range(2 if form == "TF" else 1):
                b, i = read_arg(text, i)
                if b is None:
                    break
                branches.append(b)
            if len(branches) != (2 if form == "TF" else 1):
                continue
            a = arg.strip()
            if m.group(1) == "IfBoolean":
                if a not in (BOOL_TRUE, BOOL_FALSE):
                    continue
                cond = a == BOOL_TRUE
            else:
                cond = (a == NO_VALUE) if "No" in m.group(1) else (a != NO_VALUE)
            pick = (branches[0] if cond else (branches[1] if form == "TF" else "")) if form != "F" else ("" if cond else branches[0])
            out.append(text[pos:m.start()])
            out.append(pick)
            pos, changed = i, True
        out.append(text[pos:])
        text = "".join(out)
        if not changed:
            break
    return text


def _filled(body: str, args: list[str]) -> str:
    """A definition body with its parameters substituted and the xparse tests decided."""
    return _xparse_conditions(substitute_args(body, args))


def expand_xmacros(text: str, table: dict[str, XMacro], max_rounds: int = 12) -> str:
    """The call sites of xparse commands replaced by their bodies (same fusing rules as texutil.expand_macros).
    A call whose arguments cannot be read is left as written."""
    if not table:
        return text
    names = sorted(table, key=len, reverse=True)
    pattern = re.compile(r"\\(" + "|".join(re.escape(n) for n in names) + r")(?![A-Za-z@])")
    for _ in range(max_rounds):
        out, pos, changed = [], 0, False
        for m in pattern.finditer(text):
            if m.start() < pos:
                continue
            if m.start() > 0 and text[m.start() - 1] == "\\" and not _escaped_backslash(text, m.start() - 1):
                continue
            mac = table[m.group(1)]
            got = read_spec_args(text, m.end(), mac.spec)
            if got is None:
                continue
            args, i = got
            body = _filled(mac.body, args)
            if re.search(r"\\[A-Za-z]+$", body) and i < len(text) and text[i].isalpha():
                body += " "
            if body[:1].isalpha() and (cw := re.search(r"\\[A-Za-z]+$", text[:m.start()])) \
                    and not _escaped_backslash(text, cw.start()):
                body = " " + body
            out.append(text[pos:m.start()])
            out.append(body)
            pos, changed = i, True
        out.append(text[pos:])
        text = "".join(out)
        if not changed:
            break
    return text


def expand_arg_environments(text: str, rows: list[dict]) -> str:
    r"""`\begin{name}[opt]{arg}..\end{name}` of environments that take arguments -> `{begin code` .. `end code}` with the
    arguments of the `\begin` substituted in both parts (xparse lets the end code use them; \newenvironment does not, and
    substituting there is harmless). Nested environments of one name pair up as a stack. A `\begin` whose arguments cannot
    be read is left as written together with its `\end`."""
    for env in rows:
        name, spec = env["name"], env["spec"]
        pat = re.compile(r"\\(begin|end)\s*\{" + re.escape(name) + r"\}")
        out, pos, stack = [], 0, []
        for m in pat.finditer(text):
            if m.start() < pos:
                continue
            if m.group(1) == "begin":
                got = read_spec_args(text, m.end(), spec)
                if got is None:
                    stack.append(None)
                    continue
                args, i = got
                out.append(text[pos:m.start()] + "{" + _filled(env.get("begin") or "", args))
                pos = i
                stack.append(args)
            else:
                args = stack.pop() if stack else default_args(spec)
                if args is None:
                    continue
                out.append(text[pos:m.start()] + _filled(env.get("end") or "", args) + "}")
                pos = m.end()
        out.append(text[pos:])
        text = "".join(out)
    return text


def _newenv_args(row: dict) -> tuple[int, str | None]:
    """(nargs, default of the first optional argument) of a \\newenvironment row: the row stores nargs; the default
    is in the definition as written (a digest row may carry it as a key)."""
    nargs = int(row.get("nargs") or 0)
    if "default" in row and row["default"] is not None:
        return nargs, row["default"]
    m = NEWENV.match((row.get("source") or "").lstrip())
    if not m or not nargs:
        return nargs, None
    _name, i = read_arg(row["source"].lstrip(), m.end())
    _n, i = read_arg(row["source"].lstrip(), i, optional=True)
    default, _i = read_arg(row["source"].lstrip(), i, optional=True)
    return nargs, default


def _with_spec(row: dict) -> dict:
    r"""A \newenvironment row as typeset reads it: the same dict when it has no arguments (the identity path, expanded by
    texutil.expand_environments); otherwise a copy with its argument spec (`[n][d]` = O{d} then n-1 mandatory)."""
    nargs, default = _newenv_args(row)
    if not nargs:
        return row
    spec = tuple([("o", default)] + [("m",)] * (nargs - 1)) if default is not None else tuple([("m",)] * nargs)
    code = (row.get("begin") or "") + (row.get("end") or "")
    return {**row, "nargs": nargs, "spec": spec, "simple": not LOCAL_DEFINING.search(code)}


def xparse_definitions(text: str) -> tuple[dict[str, XMacro], list[dict], list[tuple[int, int]]]:
    r"""(commands, environments, definition spans) of the xparse definitions of `text`: \NewDocumentCommand,
    \DeclareDocumentCommand, \ProvideDocumentCommand (and the Expandable forms), \NewDocumentEnvironment,
    \DeclareDocumentEnvironment, \ProvideDocumentEnvironment. \Renew... restyles a LaTeX internal and is not read
    (as \renewcommand is not). A \Provide... defines only a name nothing defined before it. A spec this reader does not
    know leaves the definition unexpanded, one line on stderr; a definition in verbatim is not one."""
    cmds: dict[str, XMacro] = {}
    envs: list[dict] = []
    spans: list[tuple[int, int]] = []
    if "Document" not in text:
        return cmds, envs, spans
    verb = [m.span() for m in verbatim_span_re().finditer(text)]
    seen_env: set[str] = set()
    for m in _XDEF.finditer(text):
        if any(a <= m.start() < b for a, b in verb):
            continue
        kind, what = m.group(1), m.group(2)
        name, i = read_arg(text, m.end())
        if not name:
            continue
        name = name.strip()
        spec_txt, i = read_arg(text, i)
        if spec_txt is None:
            continue
        begin, i = read_arg(text, i)
        end_code = None
        if what == "Environment":
            if begin is None:
                continue
            end_code, i = read_arg(text, i)
            if end_code is None:
                continue
        body = begin
        if body is None:
            continue
        source = text[m.start():i]
        spans.append((m.start(), i))
        spec = parse_arg_spec(spec_txt)
        if spec is None:
            _log_once(f"typeset: {name}: xparse argument spec {{{spec_txt}}} is not read (left unexpanded)")
            continue
        if what == "Command":
            if not name.startswith("\\"):
                continue
            key = name[1:]
            if kind == "Provide" and key in cmds:
                continue
            cmds[key] = XMacro(key, len(spec), None, body, source, spec)
        else:
            if name in seen_env and kind == "Provide":
                continue
            seen_env.add(name)
            envs = [e for e in envs if e["name"] != name]
            envs.append({"name": name, "nargs": len(spec), "begin": body, "end": end_code, "source": source,
                         "simple": not LOCAL_DEFINING.search(body + end_code), "by": "code", "spec": spec})
    return cmds, envs, spans


def _merge_spans(spans: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Spans with the ones that overlap joined (a definition inside another definition is one cut)."""
    out: list[tuple[int, int]] = []
    for s, e in sorted(set(spans)):
        if out and s < out[-1][1]:
            out[-1] = (out[-1][0], max(out[-1][1], e))
        else:
            out.append((s, e))
    return out


# ---------------------------------------------------------------------------
# What a definition prints (code's measure)
# ---------------------------------------------------------------------------

def prints_content(code: str) -> bool:
    r"""Whether macro body / environment code puts something into the text that the readers count: words (outside
    its parameters and layout), a formula, an image, a footnote, a caption, a float, a label / citation /
    reference. `\textbf{#1}` and `\subsection{#1}` do not: they print their argument, which the call site
    already holds."""
    clean = TEX_REGISTER_RE.sub("", code or "")  # \hskip 0.9em plus 0.3em minus 0.3em: glue, not words
    if _COUNTED_CMD.search(clean) or _MATH_CODE.search(clean):
        return True
    return bool(tex_words(PARAM_RE.sub(" ", clean)))


def _arg_env_ok(env: dict) -> bool:
    """An environment with arguments (typeset's `spec`) that code can put in place of \\begin / \\end: its code is not
    defining TeX (the same gate texutil.env_is_simple applies to the argument-less ones)."""
    return env.get("spec") is not None and env.get("simple") is not False


def _denied() -> frozenset[str]:
    from src.stymacros import NAME_DENY  # noqa: PLC0415
    return frozenset(NAME_DENY) | facts.known_names("citation", "reference", "front")


def _clean(code: str) -> str:
    return TEX_REGISTER_RE.sub("", code)


def content_tables(macros: dict[str, Macro], envs: list[dict]) -> tuple[dict[str, Macro], list[dict]]:
    """(macros, environments) whose definition prints or adds content, closed over the ones that call each
    other (a macro that only calls a printing macro prints). Denied names, heading macros and environments
    that are not simple are left out."""
    deny = _denied()
    macro_ok = {n: m for n, m in macros.items()
                if n not in deny and "@" not in n and not _HEADING_CALL.search(m.body or "")}
    env_ok = [e for e in envs if env_is_simple(e) or _arg_env_ok(e)]
    printing_m = {n for n, m in macro_ok.items() if prints_content(m.body)}
    printing_e = {e["name"] for e in env_ok if prints_content((e.get("begin") or "") + " " + (e.get("end") or ""))}

    def calls(code: str) -> tuple[set[str], set[str]]:
        names = set(re.findall(r"\\([A-Za-z@]+)", code or ""))
        return names, {n.strip() for n in _BEGIN_ENV.findall(code or "")}

    changed = True
    while changed:
        changed = False
        for n, m in macro_ok.items():
            if n in printing_m:
                continue
            names, env_names = calls(m.body)
            if (names & printing_m) - {n} or env_names & printing_e:
                printing_m.add(n)
                changed = True
        for e in env_ok:
            if e["name"] in printing_e:
                continue
            names, env_names = calls((e.get("begin") or "") + " " + (e.get("end") or ""))
            if names & printing_m or (env_names & printing_e) - {e["name"]}:
                printing_e.add(e["name"])
                changed = True
    out_m = {n: dataclasses.replace(m, body=_clean(m.body)) for n, m in macro_ok.items() if n in printing_m}
    out_e = [{**e, "begin": _clean(e.get("begin") or ""), "end": _clean(e.get("end") or "")}
             for e in env_ok if e["name"] in printing_e]
    _log_roles(macros, envs, out_m, out_e)
    return out_m, out_e


def _log_roles(macros: dict[str, Macro], envs: list[dict], out_m: dict, out_e: list[dict]) -> None:
    """One `facts:` line where the model's role and code's reading of the definition disagree (code wins)."""
    if not facts.has_facts():
        return
    printing_e = {e["name"] for e in out_e}
    for (what, name), row in sorted((((r["what"], r["name"]), r) for r in facts.rows())):
        if row["role"] not in ("no_print", "formatting"):
            continue
        if (what == "command" and name in out_m) or (what == "environment" and name in printing_e):
            line = f"facts: {name} model={row['role']} but its definition prints content (typeset view keeps expanding it)"
            _log_once(line)


# ---------------------------------------------------------------------------
# Expansion
# ---------------------------------------------------------------------------

def _expand_outside_math(text: str, table: dict[str, Macro], expand=expand_macros) -> str:
    """expand_macros (or `expand`, for the xparse table) on the text between formulas: a formula is shielded whole
    (its macros stay as written), a call whose argument holds a formula still expands (the formula comes back where
    the body puts it)."""
    spans = scan_math(text)
    if not spans:
        return expand(text, table)
    saved: list[str] = []
    out, pos = [], 0
    for s in spans:
        if s.start < pos:
            continue
        out.append(text[pos:s.start])
        out.append(f"\x01{len(saved)}\x02")
        saved.append(text[s.start:s.end])
        pos = s.end
    out.append(text[pos:])
    expanded = expand("".join(out), table)
    return re.sub(r"\x01(\d+)\x02", lambda m: saved[int(m.group(1))], expanded)


def _blank_math(text: str) -> str:
    """text with every formula replaced by a space (same string when there is none)."""
    spans = scan_math(text)
    if not spans:
        return text
    out, pos = [], 0
    for sp in spans:
        if sp.start < pos:
            continue
        out.append(text[pos:sp.start])
        out.append(" ")
        pos = sp.end
    out.append(text[pos:])
    return "".join(out)


def _graphic_rows() -> dict[str, int]:
    """Commands whose verified model row says an argument is an image file: {name: file_arg}."""
    out = {}
    for name in facts.names_with("graphic", "command"):
        n = (facts.row_of(name, "command") or {}).get("file_arg")
        if isinstance(n, int) and 1 <= n <= 6:
            out[name] = n
    return out


_NATIVE_GRAPHICS = frozenset({"includegraphics", "includesvg"})  # the readers already count these by name
_LOCAL_DEF = r"\\(?:(?:re)?newcommand|providecommand|DeclareRobustCommand|(?:New|Renew|Provide|Declare)DocumentCommand|newrobustcmd|(?:g|e|x)?def)\*?\s*\{?\s*\\{name}(?![A-Za-z@])"
_FILE_PARAM = re.compile(r"\\includegraphics\*?\s*(?:\[[^\]]*\])?\s*\{[^{}]*#([1-9])[^{}]*\}")


def _defined_file_param(defs_text: str, name: str) -> int | None:
    r"""The parameter number of the image file in the paper's own definition of \name, read from the source: the
    `#k` inside the `\includegraphics{..}` of the definition's body (the groups right after the name:
    xparse's argument spec, then the body). None when there is no definition code can read, or none holds
    \includegraphics with a parameter as its file: the code-measured confirmation of a `graphic` row."""
    m = re.search(_LOCAL_DEF.replace("{name}", re.escape(name)), defs_text or "")
    if not m:
        return None
    i = m.end()
    if defs_text[m.start():m.end()].lstrip("\\ ").startswith(("def", "gdef", "edef", "xdef")):
        j = defs_text.find("{", i)
        if j < 0:
            return None
        group, _ = read_arg(defs_text, j)
        found = _FILE_PARAM.search(group or "")
        return int(found.group(1)) if found else None
    if defs_text[i:i + 1] == "}":
        i += 1
    for _ in range(4):  # [nargs][default]{body}, or {argspec}{body}
        opt, j = read_arg(defs_text, i, optional=True)
        if opt is not None:
            i = j
            continue
        group, j = read_arg(defs_text, i)
        if group is None or defs_text[skip_ws(defs_text, i):skip_ws(defs_text, i) + 1] != "{":
            return None
        found = _FILE_PARAM.search(group)
        if found:
            return int(found.group(1))
        i = j
    return None


def _graphic_witness(macros: dict[str, Macro], expanded: dict[str, Macro], defs_text: str) -> dict[str, int]:
    r"""The `graphic` rows code may act on that the macro table does not already expand. A row is a witness
    only: it counts when code confirms it from the paper's own definition (the definition holds
    \includegraphics whose file is parameter #k, and k is the row's `file_arg`), for a definition
    collect_macros cannot read (\NewDocumentCommand). A row code cannot confirm (a package or class command, a
    definition without \includegraphics, another parameter) is logged and NOT counted: the model's say-so is
    never enough to add an image."""
    out = {}
    for name, n in _graphic_rows().items():
        if name in _NATIVE_GRAPHICS:
            continue
        if name in expanded:  # the definition prints the image: the expansion yields \includegraphics, the row agrees
            m = macros[name]
            found = _FILE_PARAM.search(m.body or "")
            if found and int(found.group(1)) != n:
                _log_once(f"facts: {name} model=graphic file_arg={n} but its definition shows the file as #{found.group(1)} "
                          "(code's reading is the expansion)")
            continue
        if name in macros:
            continue  # code read the definition and it prints no image: nothing to confirm the row
        k = _defined_file_param(defs_text, name)
        if k is None:
            _log_once(f"facts: {name} model=graphic file_arg={n}, but no definition of it in the paper holds an "
                      "\\includegraphics code can read (not counted as an image)")
        elif k != n:
            _log_once(f"facts: {name} model=graphic file_arg={n} but its definition shows the file as #{k} "
                      "(not counted as an image)")
        else:
            out[name] = n
    return out


def _log_once(line: str) -> None:
    facts.log_once(line)   # once per paper per run (not once per stage process)


def _call_args_images(text: str, rows: dict[str, int]) -> str:
    r"""\name[opt]{a}{file}... of a verified package/class `graphic` command -> \includegraphics{file}."""
    if not rows:
        return text
    pat = re.compile(r"\\(" + "|".join(re.escape(n) for n in sorted(rows, key=len, reverse=True)) + r")(?![A-Za-z@])\*?")
    out, pos = [], 0
    for m in pat.finditer(text):
        if m.start() < pos:
            continue
        n = rows[m.group(1)]
        args, end = facts.call_args(text, m.end(), limit=n)
        if len(args) < n or not args[n - 1].strip():
            continue
        out.append(text[pos:m.start()])
        out.append("\\includegraphics{" + args[n - 1].strip() + "}")
        pos = end
    out.append(text[pos:])
    return "".join(out)


# a counter's own definition (`\def\thefigure{A\arabic{figure}}`) is a setting a counter reader needs where it stands
_COUNTER_DEF = re.compile(r"\\(?:g|e|x)?def\s*\\the[A-Za-z]+")
# the body of a counter's printed form: `\the<counter>` defined as \arabic{c}, \Alph{c}, ... is never float content
_COUNTER_PRINTER = re.compile(r"\\(?:arabic|roman|Roman|alph|Alph|fnsymbol|number|the[A-Za-z]+)(?![A-Za-z@])")


def printed_body(body: str, macros: dict[str, Macro], envs: list[dict], *, defs_text: str = "", max_rounds: int = 4,
                 counters: bool = False) -> str:
    """`body` (the text after \\begin{document}, comments and dead code already out) with the macros and
    environments that print content expanded at their call sites, and the definition sites that are IN the
    body blanked. Identity (the very same string) when nothing in it calls such a macro / environment, so a
    paper without them reads exactly as before. `counters` (the float counter readers, src/float_counters.py)
    keeps the body's own `\\def\\the<counter>` settings where they stand: they are not content, but the
    reader needs their place."""
    if not body or "\\" not in body:
        return body
    if counters:  # `\thefigure` printers (the counter readers' own subject) are not expanded
        macros = {n: m for n, m in macros.items() if not (n.startswith("the") and _COUNTER_PRINTER.search(m.body or ""))}
    table, cenvs = content_tables(macros, envs)
    xtable = {n: m for n, m in table.items() if isinstance(m, XMacro)}
    table = {n: m for n, m in table.items() if n not in xtable}
    aenvs = [e for e in cenvs if e.get("spec") is not None]    # environments with arguments (xparse, \newenvironment[n])
    cenvs = [e for e in cenvs if e.get("spec") is None]
    text, unmask = mask_verbatim(body)
    # a definition written in the body defines, prints nothing (collect_macros / scan_environments / xparse spans)
    spans = [(s, e) for s, e in collect_macros(text)[2]] + [(s, e) for _r, s, e in scan_environments(text)]
    spans += xparse_definitions(text)[2]
    if counters:
        spans = [(s, e) for s, e in spans if not _COUNTER_DEF.match(text, s)]
    for s, e in reversed(_merge_spans(spans)):
        text = text[:s] + text[e:]
    live = _blank_math(text)  # a call inside a formula is not expanded: it does not make the text one that prints
    used_m = {n for n in {**table, **xtable} if re.search(r"\\" + re.escape(n) + r"(?![A-Za-z@])", live)}
    used_e = [e for e in cenvs + aenvs if re.search(r"\\begin\s*\{" + re.escape(e["name"]) + r"\}", live)]
    rows = _graphic_witness(macros, {**table, **xtable}, defs_text)
    used_g = {n: k for n, k in rows.items() if re.search(r"\\" + re.escape(n) + r"(?![A-Za-z@])", live)}
    if not used_m and not used_e and not used_g:
        return body
    for _ in range(max_rounds):
        before = text
        text = expand_environments(text, cenvs)
        text = expand_arg_environments(text, aenvs)
        text = expand_delim_macros(text, table)  # macros with math delimiters: before the formulas are read
        text = _expand_outside_math(text, table)
        if xtable:
            text = _expand_outside_math(text, xtable, expand_xmacros)
        if text == before:
            break
    text = _call_args_images(text, used_g)
    return unmask(text)


# ---------------------------------------------------------------------------
# The paper's tables, and the flat file as the readers take it
# ---------------------------------------------------------------------------

def environments_of(flat: str) -> list[dict]:
    """The paper's own \\newenvironment rows (not \\renewenvironment: that restyles a class environment, as
    collect_macros leaves \\renewcommand alone), the xparse \\NewDocumentEnvironment ones, plus the digest's rows made by
    a wrapper that code cannot see as a definition. A row with arguments carries its argument `spec` (`_with_spec`,
    `xparse_definitions`): it is expanded by `expand_arg_environments`; the others by texutil.expand_environments."""
    rows = [_with_spec(r) for r in collect_environments(flat) if r["source"].lstrip().startswith("\\newenvironment")]
    have = {r["name"] for r in rows}
    for r in xparse_definitions(flat)[1]:
        if r["name"] not in have:
            rows.append(r)
            have.add(r["name"])
    for r in (_DIGEST or {}).get("environments") or []:
        if isinstance(r, dict) and r.get("name") and r["name"] not in have \
                and str(r.get("source") or "").lstrip().startswith("\\newenvironment") \
                and r.get("simple") is not False and r.get("begin") is not None and r.get("end") is not None:
            rows.append(_with_spec({"name": r["name"], "nargs": int(r.get("nargs") or 0), "begin": r["begin"], "end": r["end"],
                                    "source": r.get("source", ""), "simple": True, "by": "digest",
                                    **({"default": r["default"]} if r.get("default") is not None else {})}))
    return rows


def paper_table(flat: str) -> tuple[dict[str, Macro], list[dict]]:
    """(the paper's macro table as normalize reads it, its environments). Cached per flat file and digest. The table
    also holds the paper's xparse commands (`XMacro`) the digest does not set aside."""
    return _table_cached(hashlib.sha256(flat.encode("utf-8")).hexdigest(), _DIGEST_KEY, flat)


@functools.lru_cache(maxsize=4)
def _table_cached(_sha: str, _digest_key: str, flat: str) -> tuple[dict[str, Macro], list[dict]]:
    macros = dict(collect_macros(flat)[0])
    for name, xm in xparse_definitions(flat)[0].items():
        macros.setdefault(name, xm)
    macros = apply_digest_macros(macros, _DIGEST)
    return macros, environments_of(flat)


UNUSED_IN_BODY = "name does not occur in the document body"


def front_table(flat: str) -> tuple[dict[str, Macro], list[dict]]:
    """`paper_table` for the FRONT MATTER readers (front.py: a title or author written through the paper's own macro). The digest
    sets a macro aside as "name does not occur in the document body" when only the preamble uses it (`\\title{\\papertitle}`),
    which is right for normalize (the body) and wrong here: such a name is kept in this table. Every other digest rule applies."""
    mac = _DIGEST
    if mac and any(isinstance(x, dict) and x.get("reason") == UNUSED_IN_BODY for x in (mac.get("not_expanded") or [])):
        mac = {**mac, "not_expanded": [x for x in mac.get("not_expanded") or []
                                       if not (isinstance(x, dict) and x.get("reason") == UNUSED_IN_BODY)]}
        macros = dict(collect_macros(flat)[0])
        for name, xm in xparse_definitions(flat)[0].items():
            macros.setdefault(name, xm)
        return apply_digest_macros(macros, mac), environments_of(flat)
    return paper_table(flat)


_FLOATISH_DEF = re.compile(r"\\(?:begin|end)\s*\{[A-Za-z@]*(?:figure|table|float|wrap|sideways|algorithm)[A-Za-z@*]*\}", re.I)


_DEF_NAME = re.compile(
    r"\\(?:(?:newcommand|renewcommand|providecommand|DeclareRobustCommand|NewDocumentCommand|DeclareDocumentCommand|ProvideDocumentCommand|NewExpandableDocumentCommand)\*?\s*\{?\\([A-Za-z@]+)"
    r"|(?:newenvironment|NewDocumentEnvironment|DeclareDocumentEnvironment|ProvideDocumentEnvironment)\*?\s*\{([A-Za-z@*]+)\}"
    r"|def\s*\\([A-Za-z@]+))")


def _blank_float_definitions(flat: str, off: int, macros: dict | None = None, envs: list | None = None) -> str:
    """`flat` with the definitions in its PREAMBLE that hold a float environment (\\newenvironment{myfig}{\\begin{figure}}{..},
    \\newcommand{\\figbox}[3]{\\begin{figure}..}, the xparse forms) blanked to spaces (newlines kept, so every offset is the
    same), but only definitions the view EXPANDS (a macro or environment it cannot expand stays: its call is then the
    only place the float is, and the definition stands for it). A definition is never content: the call sites carry the float (printed_body expands them), and the readers that
    scan the whole flat file for float environments (fidelity float units, order) must not count the definition's own
    \\begin{figure}..\\caption{#2}\\label{#3} as one more float. The same string when the preamble defines no such macro."""
    pre = flat[:off]
    if "\\begin" not in pre or not _FLOATISH_DEF.search(pre):
        return flat
    table, cenvs = content_tables(macros or {}, envs or [])
    expanded = set(table) | {e["name"] for e in cenvs}
    spans = [(a, b) for a, b in collect_macros(pre)[2]] + [(a, b) for _r, a, b in scan_environments(pre)]
    spans += xparse_definitions(pre)[2]
    chars = list(pre)
    hit = False
    for a, b in _merge_spans(spans):
        m = _DEF_NAME.match(pre, a)
        if m and next(g for g in m.groups() if g) in expanded and _FLOATISH_DEF.search(pre[a:b]):
            hit = True
            for i in range(a, b):
                if chars[i] != "\n":
                    chars[i] = " "
    return "".join(chars) + flat[off:] if hit else flat


# ---------------------------------------------------------------------------
# The title block: \title / \subtitle / \author / \date (and a bare \thanks) of the preamble
# ---------------------------------------------------------------------------
# `printed_body` reads the text after \begin{document}. The arguments of these commands stand in the PREAMBLE, and
# `\maketitle` prints them, so a macro of the paper that prints a footnote / \thanks / words there
# (`\newcommand{\mytitle}{A title\footnote{Funded by X.}}` and `\title{\mytitle}`) holds content the PDF and the XML have
# and the written call site does not show. Only the ARGUMENTS of these commands are expanded (the definitions around
# them, `\renewcommand\thefootnote`, the class and package lines stay as written). Identity: a title block that
# calls no printing macro / environment reads byte for byte as before.
_TITLE_CMD = re.compile(r"\\(title|subtitle|author|date|thanks)(?![A-Za-z@])\s*\*?")


def printed_title_block(flat: str, *, counters: bool = False, macros: dict | None = None, envs: list | None = None) -> str:
    r"""`flat` with the braced arguments of the preamble's \title, \subtitle, \author, \date and \thanks expanded the
    way `printed_body` expands the body (printing macros and environments only). The very same string when there is
    nothing to expand there."""
    if not flat or "\\" not in flat:
        return flat
    pre = split_document(flat)[0]
    if not pre or not _TITLE_CMD.search(pre):
        return flat
    if macros is None or envs is None:
        macros, envs = front_table(flat)   # a title block reader: a macro only the preamble uses is not set aside (front_table)
    if not macros and not envs and not facts.names_with("graphic", "command"):
        return flat
    cuts: list[tuple[int, int, str]] = []
    pos = 0
    for m in _TITLE_CMD.finditer(pre):
        if m.start() < pos:      # a \thanks / \footnote inside the argument of the command before: expanded with it
            continue
        if m.start() > 0 and pre[m.start() - 1] == "\\" and not _escaped_backslash(pre, m.start() - 1):
            continue
        i = m.end()
        _opt, i = read_arg(pre, i, optional=True)
        start = skip_ws(pre, i)
        arg, end = read_arg(pre, i)
        if arg is None or pre[start:start + 1] != "{":
            continue
        pos = end
        new = printed_body(arg, macros, envs, defs_text=flat, counters=counters)
        if new != arg:
            cuts.append((start + 1, end - 1, new))
    if not cuts:
        return flat
    for a, b, new in reversed(cuts):
        flat = flat[:a] + new + flat[b:]
    return flat


def definition_spans(text: str) -> list[tuple[int, int]]:
    r"""Where the paper defines something in `text` (\newcommand / \def, \newenvironment, the xparse forms), merged: a
    `\thanks` or `\footnote` there is part of a definition, not a note at that place."""
    spans = [(s, e) for s, e in collect_macros(text)[2]] + [(s, e) for _r, s, e in scan_environments(text)]
    spans += xparse_definitions(text)[2]
    return _merge_spans(spans)


def printed_flat(flat: str, *, counters: bool = False, ack_blocks: bool = False, title_block: bool = False) -> str:
    """The flat file with its body as printed_body returns it (the preamble is not text): what a reader that
    takes the whole flat file (the order and graphics checks) should scan. The same string when the body calls
    no macro / environment that prints content. `counters`: the view of the float counter readers
    (printed_body). `ack_blocks`: every call of a verified heading-less acknowledgements environment of the paper
    (src/ackblocks.py) is wrapped in \\begin{jatsack}..\\end{jatsack} before the expansion, so the order check can
    cut the block (its expanded words included) as normalize wraps it for the walker; off, the text is unchanged.
    `title_block`: the arguments of the preamble's \\title / \\author / \\date are expanded too (printed_title_block);
    off, the preamble is left as written."""
    if not flat or "\\" not in flat:
        return flat
    return _flat_cached(hashlib.sha256(flat.encode("utf-8")).hexdigest(), _DIGEST_KEY, facts.version(), flat, counters,
                        ack_blocks, title_block)


@functools.lru_cache(maxsize=8)
def _flat_cached(_sha: str, _digest_key: str, _facts_version: int, flat: str, counters: bool = False,
                 ack_blocks: bool = False, title_block: bool = False) -> str:
    out = _flat_body_view(flat, counters, ack_blocks)
    if not title_block:
        return out
    macros, envs = paper_table(flat)
    return printed_title_block(out, counters=counters, macros=macros, envs=envs)


def _flat_body_view(flat: str, counters: bool, ack_blocks: bool) -> str:
    macros, envs = paper_table(flat)
    pre, orig, off = split_document(flat)
    body = orig
    if ack_blocks:
        from src import ackblocks  # noqa: PLC0415
        body = ackblocks.wrap(orig)
    flat = _blank_float_definitions(flat, off, macros, envs)  # a float written inside a definition is not a float of the paper
    if not macros and not envs and not facts.names_with("graphic", "command"):
        return flat if body == orig else flat[:off] + body + flat[off + len(orig):]
    # the printed bibliography is the references stage's (its own \providecommand set-up, \doi): not read here,
    # exactly as inventory.build leaves it
    bib = find_bibliography(body)
    if bib:
        new_body = (printed_body(body[:bib[0]], macros, envs, defs_text=flat, counters=counters) + body[bib[0]:bib[3]]
                    + printed_body(body[bib[3]:], macros, envs, defs_text=flat, counters=counters))
    else:
        new_body = printed_body(body, macros, envs, defs_text=flat, counters=counters)
    if new_body == orig:
        return flat
    return flat[:off] + new_body + flat[off + len(orig):]
