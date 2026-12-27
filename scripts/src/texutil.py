"""Small, deterministic LaTeX helpers: comments, groups, macros, math spans, words.

Nothing here tries to *understand* LaTeX. It finds spans (math, citations,
headings) precisely enough to protect them and count them. Anything this module
cannot read is left in place, where pandoc keeps it as a raw node and the `body`
stage asks the model about it.
"""

from __future__ import annotations

import functools
import itertools
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass, field

MATH_ENVS = (
    "equation", "equation*", "align", "align*", "alignat", "alignat*", "gather",
    "gather*", "multline", "multline*", "flalign", "flalign*", "eqnarray",
    "eqnarray*", "displaymath", "dmath", "dmath*", "math",
)
INLINE_ENVS = ("math",)
# Environments whose whole body is one formula; the delimiters are dropped
# from tex-math. The others keep \begin..\end, because their & and \\ only
# mean something inside them.
SINGLE_FORMULA_ENVS = ("equation", "equation*", "displaymath", "dmath", "dmath*", "math")


def math_display_numbering() -> dict[str, str]:
    """{env: whole | rows | none} of the verified model `math_display` environments the static MATH_ENVS table
    does not list (src/facts.py: only names the archive does not define). Empty without facts."""
    from src import facts
    return facts.display_math_envs()


def math_envs() -> tuple[str, ...]:
    """MATH_ENVS plus the model's verified display-math environments (IEEEeqnarray, empheq, ...): a static
    name stays, a model row only adds. With no facts this is MATH_ENVS itself."""
    extra = math_display_numbering()
    return MATH_ENVS + tuple(n for n in extra if n not in MATH_ENVS) if extra else MATH_ENVS

CITE_COMMANDS = (
    "cite", "citep", "citet", "citealp", "citealt", "citeauthor", "citeyear",
    "parencite", "textcite", "autocite", "footcite", "Cite", "Citep", "Citet",
    "citenum", "nocite",
    # ACL/apacite/natbib variants: \newcite{key} is \citet{key}
    "newcite", "shortcite", "citeyearpar", "citeA", "citeN", "Citealp", "Citealt", "Citeauthor",
    "smartcite", "supercite", "cites",  # amsrefs \cites{a,b}
)
REF_COMMANDS = ("ref", "eqref", "autoref", "cref", "Cref", "pageref", "nameref", "vref", "labelcref")
HEADING_COMMANDS = ("part", "chapter", "section", "subsection", "subsubsection", "paragraph", "subparagraph")
# Preamble commands that hold front-matter text (title, authors, notes). Used by front.py.
FRONT_COMMANDS = (
    "title", "subtitle", "author", "date", "affiliation", "affil", "address", "institute",
    "institution", "email", "thanks", "keywords", "keyword", "orcid", "orcidID", "corresp",
    "correspondingauthor", "received", "accepted", "published", "dedicatory", "subjclass",
    "pacs", "PACS", "msc", "titlerunning", "authorrunning", "shorttitle", "shortauthors",
)

# Arguments of these commands are not reader-visible text.
NON_TEXT_ARG_COMMANDS = {
    "foreignlanguage", "selectlanguage",  # babel language name (R14); NON_TEXT_ARG_COUNT: 1 each
    "label", "footnoteref", "ref", "eqref", "autoref", "cref", "Cref", "pageref", "nameref", "vref", "labelcref",
    "includegraphics", "begin", "end", "vspace", "hspace", "usepackage",
    "documentclass", "bibitem", "input", "include", "newcommand", "renewcommand",
    "providecommand", "setlength", "addtolength", "setcounter", "addtocounter",
    "newcounter", "bibliographystyle", "bibliography", "pagestyle", "thispagestyle", "pagenumbering", "pgfplotsset", "tikzset", "algrenewcommand", "algnewcommand",
    "titleformat", "titlespacing", "titlecontents", "DeclareMathOperator",
    "DeclareGraphicsExtensions", "graphicspath", "hypersetup", "numberwithin",
    "newtheorem", "theoremstyle", "color", "definecolor", "fontsize", "linespread",
    "addcontentsline", "addto", "def", "let", "newenvironment", "renewenvironment",
    "captionsetup", "geometry", "selectlanguage", "rule", "raisebox", "resizebox",
    "scalebox", "parbox", "makebox", "framebox", "colorbox", "includepdf",
    "@starttoc", "url", "href", "nolinkurl", "cmidrule", "specialrule", "cline", "addlinespace",
    "arrayrulecolor", "rowcolor", "cellcolor", "columncolor",
    *CITE_COMMANDS,
}


# ---------------------------------------------------------------------------
# Comments, groups
# ---------------------------------------------------------------------------

# % is a literal character inside these: verbatim-like environments, \verb-like commands,
# and the URL argument of \url / \href / \nolinkurl (url.sty reads it verbatim)
VERB_ENV_NAMES = ("verbatim", "verbatim*", "Verbatim", "Verbatim*", "BVerbatim", "LVerbatim", "lstlisting", "minted")

# Environments this document defines as code (lstnewenvironment, \newminted, ...), read by
# src/digest_forms.verbatim_env_names from the digest. One registry per process: a stage script
# sets it once at its start (register_digest_verbatim), every comment / mask / macro reader below
# then sees the same names. The module-level defaults above stay what they were; with no extra
# names the compiled patterns are those defaults.
_EXTRA_VERB_ENVS: tuple[str, ...] = ()


def set_extra_verbatim_envs(names) -> tuple[str, ...]:
    """Make these environment names verbatim for this process (replaces the previous set; empty
    clears it). Only plain environment names are kept."""
    global _EXTRA_VERB_ENVS
    _EXTRA_VERB_ENVS = tuple(dict.fromkeys(
        n for n in (names or ()) if isinstance(n, str) and re.fullmatch(r"[A-Za-z@]+\*?", n) and n not in VERB_ENV_NAMES))
    return _EXTRA_VERB_ENVS


def extra_verbatim_envs() -> tuple[str, ...]:
    return _EXTRA_VERB_ENVS


def register_digest_verbatim(digest: dict | None) -> tuple[str, ...]:
    """Set the registry from a loaded latex_digest.json (none or a v4 digest without such rows: cleared)."""
    from src.digest_forms import verbatim_env_names
    return set_extra_verbatim_envs(verbatim_env_names(digest or {}))


@functools.lru_cache(maxsize=16)
def _verb_patterns(extra: tuple[str, ...]):
    """(\\begin{verbatim-like} matcher, verbatim span regex) for the defaults plus the extra names."""
    alt = "|".join(re.escape(e) for e in VERB_ENV_NAMES + extra)
    begin = re.compile(r"\\begin\s*\{(" + alt + r")\}")
    span = re.compile(
        r"\\begin\s*\{(" + alt + r")\}.*?\\end\s*\{\1\}"
        r"|\\verb\*?([^A-Za-z\s*])[^\n]*?\2"
        r"|\\lstinline(?![A-Za-z@])\s*(?:\[[^\]]*\])?\s*(?:\{[^{}\n]*\}|([^A-Za-z\s{\[])[^\n]*?\3)"
        r"|\\mintinline\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}\s*(?:\{[^{}\n]*\}|([^A-Za-z\s{])[^\n]*?\4)",
        re.S,
    )
    return begin, span


_VERB_ENV_BEGIN, VERBATIM_SPAN_RE = _verb_patterns(())  # the defaults, as before


def verb_env_begin() -> re.Pattern:
    return _verb_patterns(_EXTRA_VERB_ENVS)[0]


def verbatim_span_re() -> re.Pattern:
    """VERBATIM_SPAN_RE for this process: the default names plus the registered ones."""
    return _verb_patterns(_EXTRA_VERB_ENVS)[1]
_VERB_INLINE = re.compile(r"\\(?:verb\*?|lstinline(?:\s*\[[^\]]*\])?|mintinline\s*(?:\[[^\]]*\])?\s*\{[^{}]*\})(?![A-Za-z@])")
_URL_CMD = re.compile(r"\\(?:url|href|nolinkurl)(?![A-Za-z@])\s*")


def _verb_inline_end(text: str, j: int) -> int:
    """End (exclusive) of a \\verb-like argument starting at text[j] (a delimiter or a {group}), or -1."""
    if j >= len(text) or text[j] in " \t\n":
        return -1
    if text[j] == "{":
        k = text.find("}", j + 1)
    else:
        k = text.find(text[j], j + 1)
    nl = text.find("\n", j + 1)
    if k < 0 or (0 <= nl < k):
        return -1
    return k + 1


def _comment_at(line: str, i: int) -> tuple[int | None, str | None]:
    """(index of the % that starts a comment, verbatim environment left open) scanning line from i."""
    n = len(line)
    while i < n:
        ch = line[i]
        if ch == "%":
            return i, None
        if ch != "\\":
            i += 1
            continue
        m = verb_env_begin().match(line, i)
        if m:
            e = re.compile(r"\\end\s*\{" + re.escape(m.group(1)) + r"\}").search(line, m.end())
            if not e:
                return None, m.group(1)
            i = e.end()
            continue
        m = _VERB_INLINE.match(line, i)
        if m:
            end = _verb_inline_end(line, m.end())
            if end > 0:
                i = end
                continue
        m = _URL_CMD.match(line, i)
        if m and m.end() < n and line[m.end()] == "{":
            end = match_brace(line, m.end())
            if end > 0:
                i = end + 1
                continue
        i += 2
    return None, None


def strip_comments(text: str) -> str:
    """Remove % comments (not \\%), as TeX reads them.

    A % inside a verbatim environment, a \\verb-like argument or a \\url / \\href URL is
    a character, not a comment. A comment also removes its end of line, so the next line
    joins this one with its leading blanks dropped (`foo%` + `bar` -> `foobar`); a blank
    line after it still ends the paragraph. A line that was only a comment disappears
    entirely, so it cannot become a paragraph break.
    """
    out: list[str] = []
    join = False      # the previous line ended in a comment: its end of line is gone
    verb_env = None   # inside this verbatim environment
    for line in text.split("\n"):
        if verb_env:
            e = re.compile(r"\\end\s*\{" + re.escape(verb_env) + r"\}").search(line)
            if not e:
                out.append(line)
                continue
            verb_env = None
            cut, verb_env = _comment_at(line, e.end())
        else:
            cut, verb_env = _comment_at(line, 0)
        content = line if cut is None else line[:cut]
        if join and out and (content.strip() or cut is not None):
            if content.strip():
                out[-1] += content.lstrip()
        elif cut is not None and not content.strip():
            pass  # a comment-only line is dropped
        else:
            out.append(content)
        join = cut is not None and (join or bool(content.strip()))
    return "\n".join(out)


_MASK_CALLS = itertools.count(1)


def mask_verbatim(text: str):
    """(text with each verbatim environment / \\verb / \\lstinline / \\mintinline replaced by a
    placeholder, restore function). What is masked is code: no formula, citation, \\ref, \\label
    or macro inside it is read; restore() puts it back unchanged."""
    saved: list[str] = []
    call = next(_MASK_CALLS)  # placeholders of nested masks never mix

    def keep(m: re.Match) -> str:
        saved.append(m.group(0))
        return f"\x00VERB{call}.{len(saved) - 1}\x00"

    masked = verbatim_span_re().sub(keep, text) if "\\" in text else text

    def restore(t: str) -> str:
        return re.sub(f"\x00VERB{call}\\.(\\d+)\x00", lambda m: saved[int(m.group(1))], t) if saved else t

    return masked, restore


def match_brace(text: str, start: int, open_ch: str = "{", close_ch: str = "}") -> int:
    """Index of the bracket closing the one at text[start], or -1."""
    depth = 0
    i = start
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == open_ch:
            depth += 1
        elif ch == close_ch:
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def skip_ws(text: str, i: int) -> int:
    while i < len(text) and text[i] in " \t\n":
        i += 1
    return i


def read_arg(text: str, i: int, optional: bool = False):
    """Read one {group} (or [opt] when optional) at/after i.

    Returns (content, end_index) or (None, i) when there is none. A single
    unbraced token counts as a mandatory argument, as in TeX.
    """
    j = skip_ws(text, i)
    if j >= len(text):
        return None, i
    if optional:
        if text[j] != "[":
            return None, i
        end = match_brace(text, j, "[", "]")
        if end < 0:
            return None, i
        return text[j + 1:end], end + 1
    if text[j] == "{":
        end = match_brace(text, j)
        if end < 0:
            return None, i
        return text[j + 1:end], end + 1
    if text[j] == "\\":
        m = re.match(r"\\([A-Za-z@]+|.)", text[j:])
        return m.group(0), j + len(m.group(0))
    return text[j], j + 1


# ---------------------------------------------------------------------------
# Macros
# ---------------------------------------------------------------------------

@dataclass
class Macro:
    name: str           # without backslash
    nargs: int
    default: str | None  # default for an optional first argument
    body: str
    source: str          # the definition as written


DEF_RE = re.compile(
    r"\\(newcommand|providecommand|DeclareRobustCommand|DeclareMathOperator)\*?\s*"
)


# Shared with macros.make_check (FIX-14g) and collect_macros (FIX-02).
# An @-internal control sequence, or a defining primitive, is never a simple text macro.
INTERNAL_RX = re.compile(
    r"\\(?:[A-Za-z]+@[A-Za-z@]*|@[A-Za-z][A-Za-z@]*|"
    r"(?:g|e|x)?def|let|global|expandafter|csname)(?![A-Za-z@])"
)
# \\footnoteref idiom: print the mark of the referenced footnote (1910).
FOOTNOTEREF_RX = re.compile(
    r"\\(?:protected)?@xdef\s*\\@thefnmark\s*"
    r"\{((?:[^{}]|\{[^{}]*\})*)\}\s*\\@footnotemark"
)

# commands a package defines, so a \providecommand of them (a .bbl's fallback) has no effect
PACKAGE_COMMANDS = {"url": ("url", "hyperref", "xurl"), "href": ("hyperref",), "nolinkurl": ("hyperref",)}


def collect_macros(text: str) -> tuple[dict[str, Macro], list[str], list[tuple[int, int]]]:
    """User macros defined with \\newcommand, \\def or \\DeclareMathOperator.

    \\renewcommand is deliberately not expanded: it almost always restyles a
    LaTeX internal (\\thesection, \\abstractname), and expanding it would rewrite
    text the author never typed. Returns (macros, skipped definitions, spans of
    the definitions in text). A definition inside verbatim / lstlisting / \\verb
    is not a macro (same skip as latex_digest.locate_sites).
    """
    macros: dict[str, Macro] = {}
    skipped: list[str] = []
    spans: list[tuple[int, int]] = []
    defined_at: dict[str, int] = {}   # first definition of each name (not \providecommand)
    provided: list[tuple[int, Macro]] = []
    verb_spans = [m.span() for m in verbatim_span_re().finditer(text)] if "\\" in text else []

    def _in_verb(pos: int) -> bool:
        return any(a <= pos < b for a, b in verb_spans)
    for m in DEF_RE.finditer(text):
        if _in_verb(m.start()):
            continue
        kind = m.group(1)
        i = m.end()
        name, i = read_arg(text, i)
        if not name:
            continue
        name = name.strip()
        if not name.startswith("\\"):
            continue
        if kind == "DeclareMathOperator":
            star = text[m.start():m.end()].rstrip().endswith("*")
            body, end = read_arg(text, i)
            if body is None:
                continue
            op = "\\operatorname*" if star else "\\operatorname"
            macros[name[1:]] = Macro(name[1:], 0, None, f"{op}{{{body}}}", text[m.start():end])
            defined_at.setdefault(name[1:], m.start())
            spans.append((m.start(), end))
            continue
        nargs_text, i2 = read_arg(text, i, optional=True)
        nargs = int(nargs_text) if nargs_text and nargs_text.strip().isdigit() else 0
        default, i3 = read_arg(text, i2, optional=True) if nargs else (None, i2)
        body, end = read_arg(text, i3)
        if body is None:
            continue
        # FIX-02: rewrite the footnoteref idiom; otherwise skip @-internals / defining primitives
        if INTERNAL_RX.search(body):
            idiom = FOOTNOTEREF_RX.fullmatch(body.strip())
            if idiom:
                body = r"\textsuperscript{" + idiom.group(1) + "}"  # arg is already \ref{#1}
            else:
                skipped.append(text[m.start():end])
                spans.append((m.start(), end))
                continue
        mac = Macro(name[1:], nargs, default, body, text[m.start():end])
        if kind == "providecommand":  # defines only a name nothing defined before it
            provided.append((m.start(), mac))
        else:
            macros[name[1:]] = mac
            defined_at.setdefault(name[1:], m.start())
        spans.append((m.start(), end))
    for m in re.finditer(r"\\(?:g|e|x)?def\s*\\([A-Za-z@]+)", text):
        if _in_verb(m.start()):  # a \def shown in a listing is not a definition (as above)
            continue
        name = m.group(1)
        j = m.end()
        params = ""
        while j < len(text) and text[j] != "{":
            params += text[j]
            j += 1
        if j >= len(text):
            continue
        end = match_brace(text, j)
        if end < 0:
            continue
        source = text[m.start():end + 1]
        if "@" in name:
            skipped.append(source)
            continue
        params = params.strip()
        if params and not re.fullmatch(r"(#\d)+", params):
            skipped.append(source)  # delimited parameters: leave to pandoc/model
            continue
        nargs = len(params) // 2
        body = text[j + 1:end]
        if INTERNAL_RX.search(body):
            idiom = FOOTNOTEREF_RX.fullmatch(body.strip())
            if idiom:
                body = r"\textsuperscript{" + idiom.group(1) + "}"  # arg is already \ref{#1}
            else:
                skipped.append(source)
                continue
        macros[name] = Macro(name, nargs, None, body, source)
        defined_at[name] = min(defined_at.get(name, m.start()), m.start())
        spans.append((m.start(), end + 1))
    # figure macros with helper definitions local to their environment become plain text
    loaded = {p.strip() for m in re.finditer(r"\\usepackage\s*(?:\[[^\]]*\])?\s*\{([^{}]*)\}", text)
              for p in m.group(1).split(",")}
    for pos, mac in provided:
        if loaded & set(PACKAGE_COMMANDS.get(mac.name, ())):
            continue  # \providecommand{\url}..: the loaded url/hyperref package already defines it
        if mac.name in macros and defined_at.get(mac.name, pos) <= pos:
            continue  # already defined (\newcommand, \def or an earlier \providecommand): no effect
        if mac.name not in macros:
            macros[mac.name] = mac
            defined_at[mac.name] = pos
    macros = {n: local_defs_inlined(m) for n, m in macros.items()}
    return macros, skipped, spans


DELIM_MACRO = re.compile(r"\s*(\\(begin|end)\s*\{[A-Za-z*]+\}|\\\[|\\\]|\$\$)\s*")


def expand_delim_macros(text: str, macros: dict) -> str:
    """\\be ... \\ee (\\newcommand{\\be}{\\begin{equation}}) and macros holding math: delimiters must exist before scan_math."""
    # also a macro whose body writes its own math or \\multirow (\\blocka{64}{2} -> \\multirow{3}{*}{\\(...\\)}):
    # expanded after the scan, its formulas would stay untokenized LaTeX
    delims = {k: v for k, v in (macros or {}).items()
              if (v.nargs == 0 and DELIM_MACRO.fullmatch(v.body))
              or "\\multirow" in v.body or "\\ensuremath" in v.body or re.search(r"(?<!\\)(?:\$|\\\(|\\\[)", v.body)}
    return ensuremath(expand_macros(text, delims) if delims else text)


def ensuremath(text: str) -> str:
    """\\ensuremath{>} in text is a formula: $>$ (inside math it changes nothing)."""
    if "\\ensuremath" not in text:
        return text
    spans = [(s.start, s.end) for s in scan_math(text)]
    out, pos = [], 0
    for m in re.finditer(r"\\ensuremath(?![A-Za-z])\s*", text):
        if m.start() < pos:
            continue
        arg, j = read_arg(text, m.end())
        if arg is None:
            continue
        inside = any(a <= m.start() < b for a, b in spans)
        out.append(text[pos:m.start()])
        out.append(arg if inside else f"${arg}$")
        pos = j
    out.append(text[pos:])
    return "".join(out)


def expand_macros(text: str, macros: dict[str, Macro], max_rounds: int = 12) -> str:
    if not macros:
        return text
    names = sorted(macros, key=len, reverse=True)
    pattern = re.compile(r"\\(" + "|".join(re.escape(n) for n in names) + r")(?![A-Za-z@])")
    for _ in range(max_rounds):
        changed = False
        out = []
        pos = 0
        for m in pattern.finditer(text):
            if m.start() < pos:
                continue
            if m.start() > 0 and text[m.start() - 1] == "\\" and not _escaped_backslash(text, m.start() - 1):
                continue
            macro = macros[m.group(1)]
            i = m.end()
            args = []
            ok = True
            if macro.nargs:
                if macro.default is not None:
                    opt, i_opt = read_arg(text, i, optional=True)
                    args.append(opt if opt is not None else macro.default)
                    i = i_opt
                    remaining = macro.nargs - 1
                else:
                    remaining = macro.nargs
                for _ in range(remaining):
                    arg, i_new = read_arg(text, i)
                    if arg is None:
                        ok = False
                        break
                    args.append(arg)
                    i = i_new
            if not ok:
                continue
            body = substitute_args(macro.body, args)
            # Keep a following letter from fusing with a control word the body ends in.
            if re.search(r"\\[A-Za-z]+$", body) and i < len(text) and text[i].isalpha():
                body += " "
            # ... and a body starting with a letter from fusing with a control word before it
            # (1005.3002: \rho\Y' with \Y = u gave \rhou', an unknown command)
            if body[:1].isalpha() and (cw := re.search(r"\\[A-Za-z]+$", text[:m.start()])) \
                    and not _escaped_backslash(text, cw.start()):
                body = " " + body
            out.append(text[pos:m.start()])
            out.append(body)
            pos = i
            changed = True
        out.append(text[pos:])
        text = "".join(out)
        if not changed:
            break
    return text


# A macro body (or environment code) that holds one of these is not formatting: it brings a float, an
# equation, a label, a citation or a reference into the text. normalize expands such macros before its math,
# citation and label scans (expand_float_macros); the source readers expand them for the same reason.
FLOAT_MACRO = re.compile(r"\\(?:label|cite[a-zA-Z]*|ref|eqref|autoref|cref|Cref)\s*[\[{]|\\begin\s*\{(?:figure|table|equation|align)")


# ---------------------------------------------------------------------------
# Environments (\newenvironment): shared by the digest, normalize and the source readers
# ---------------------------------------------------------------------------

NEWENV = re.compile(r"\\(newenvironment|renewenvironment)\*?\s*")
_DEFINING_CODE = re.compile(
    r"\\(newtheorem|newaliascnt|aliascntresetthe|newenvironment|renewenvironment|newcommand|"
    r"renewcommand|def|gdef|edef|csname|expandafter|let|newcounter|declaretheorem)(?![A-Za-z])")


def scan_environments(text: str) -> list[tuple[dict, int, int]]:
    """(row, start, end) of every \\newenvironment / \\renewenvironment in text. The row is what
    latex_digest stores for an environment: name, nargs, begin, end, source, simple ("simple": no
    optional default and no defining TeX in the begin/end code, so the begin/end code can be put in
    place of \\begin / \\end), by="code". A definition in verbatim or a \\verb is not one."""
    out = []
    verb_spans = [m.span() for m in verbatim_span_re().finditer(text)] if "\\" in text else []
    for m in NEWENV.finditer(text):
        if any(a <= m.start() < b for a, b in verb_spans):
            continue
        i = m.end()
        name, i = read_arg(text, i)
        if not name or "#" in name:
            continue
        nargs, i = read_arg(text, i, optional=True)
        default, i = read_arg(text, i, optional=True) if nargs else (None, i)
        begin, i = read_arg(text, i)
        end, i = read_arg(text, i)
        if begin is None or end is None:
            continue
        simple = default is None and not _DEFINING_CODE.search(begin + end)
        out.append(({"name": name.strip(), "nargs": int(nargs) if nargs and nargs.strip().isdigit() else 0,
                     "begin": begin, "end": end, "source": text[m.start():i], "simple": simple, "by": "code"},
                    m.start(), i))
    return out


def collect_environments(text: str) -> list[dict]:
    """The \\newenvironment / \\renewenvironment definitions of text (see scan_environments)."""
    return [row for row, _s, _e in scan_environments(text)]


def env_is_simple(env: dict) -> bool:
    """Same gate as collect_environments: a wrapper with no optional default whose begin/end is not
    defining TeX. Schema-4 digest stores every model environment, including description/thebibliography
    whose begin is \\list...\\let; expanding those leaves raw \\list/\\endlist the walker cannot
    convert (1801.00862v3)."""
    if env.get("simple") is False:
        return False
    if int(env.get("nargs") or 0) or env.get("default") not in (None, ""):
        return False
    return not LOCAL_DEFINING.search((env.get("begin") or "") + (env.get("end") or ""))


def expand_environments(body: str, envs: list[dict]) -> str:
    """\\begin{name}{args}...\\end{name} of simple \\newenvironment -> its begin/end code."""
    for env in envs:
        if not env_is_simple(env):
            continue
        name = env["name"]
        pat = re.compile(r"\\begin\s*\{" + re.escape(name) + r"\}")
        out, pos = [], 0
        for m in pat.finditer(body):
            if m.start() < pos:
                continue
            i, args = m.end(), []
            for _ in range(int(env.get("nargs", 0))):
                arg, i = read_arg(body, i)
                args.append(arg or "")
            begin = substitute_args(env.get("begin", ""), args)
            out.append(body[pos:m.start()] + "{" + begin)
            pos = i
        out.append(body[pos:])
        body = re.sub(r"\\end\s*\{" + re.escape(name) + r"\}", lambda _m: env.get("end", "") + "}", "".join(out))
    return body


_APPENDICES_TOKEN = re.compile(r"\\(begin|end)\s*\{appendices\}")


def appendices_end(text: str, at: int | None) -> int | None:
    r"""Offset of the `\end{appendices}` that closes the `\begin{appendices}` (appendix package) starting at `at`, or None:
    when `at` is None or is not that environment (a plain `\appendix` has no end: it runs to the end of the document), or
    when the environment is never closed. Nested `appendices` environments pair up. The appendix region is
    `[at, appendices_end)`; what follows it is body text again (the environment is a group: its counter settings end with it)."""
    if at is None or not re.match(r"\\begin\s*\{appendices\}", text[at:at + 40]):
        return None
    depth = 0
    for m in _APPENDICES_TOKEN.finditer(text, at):
        depth += 1 if m.group(1) == "begin" else -1
        if depth == 0:
            return m.start()
    return None


def appendices_last(flat: str) -> str:
    r"""`flat` with a closed `\begin{appendices}..\end{appendices}` that has body text after it moved to the end of the
    document text (before the bibliography, else before `\end{document}`): the order the XML holds it, since the walker puts
    the appendix in `<back>` after the body and the acknowledgements. The readers that compare the source's order of text and
    images with the XML's (fidelity order, graphics) read this. The same string for a paper with no such environment, an
    unclosed one, or one with nothing after it."""
    m = re.search(r"\\begin\s*\{appendices\}", flat or "")
    end = appendices_end(flat, m.start()) if m else None
    if end is None:
        return flat
    stop = end + len("\\end{appendices}")
    tail_start = stop
    doc_end = flat.rfind("\\end{document}")
    rest_limit = doc_end if doc_end >= 0 else len(flat)
    bib = find_bibliography(flat, stop)
    insert_at = bib[0] if bib else rest_limit
    if not flat[stop:insert_at].strip():
        return flat   # nothing after the appendices but the bibliography: already last
    return flat[:m.start()] + flat[tail_start:insert_at] + flat[m.start():stop] + "\n" + flat[insert_at:]


PARAM_RE = re.compile(r"#([1-9])")
CONTROL_WORD_END = re.compile(r"\\[A-Za-z@]+$")


def substitute_args(body: str, args: list[str]) -> str:
    """#1..#9 of a macro body replaced by the arguments. \\# is the character #, not a
    parameter. A space keeps a control word and a letter apart where they meet, as TeX's
    tokens kept them: \\lVert#1 with x is \\lVert x (not \\lVertx), #1x with \\alpha is \\alpha x."""
    out, pos = [], 0
    for m in PARAM_RE.finditer(body):
        n = int(m.group(1))
        if n > len(args):
            continue
        if m.start() and body[m.start() - 1] == "\\" and not _escaped_backslash(body, m.start() - 1):
            continue  # \#1: the character # then 1
        before = body[pos:m.start()]
        arg = args[n - 1]
        if arg[:1].isalpha() and CONTROL_WORD_END.search("".join(out) + before):
            arg = " " + arg
        after = body[m.end():m.end() + 1]
        if after.isalpha() and CONTROL_WORD_END.search(arg):
            arg += " "
        out.append(before + arg)
        pos = m.end()
    out.append(body[pos:])
    return "".join(out)


def _escaped_backslash(text: str, idx: int) -> bool:
    count = 0
    while idx >= 0 and text[idx] == "\\":
        count += 1
        idx -= 1
    return count % 2 == 0


# ---------------------------------------------------------------------------
# Document regions
# ---------------------------------------------------------------------------

def split_document(text: str) -> tuple[str, str, int]:
    """(preamble, body, body_offset). body excludes \\begin{document}/\\end{document}."""
    m = re.search(r"\\begin\s*\{document\}", text)
    if not m:
        return "", text, 0
    end = re.search(r"\\end\s*\{document\}", text[m.end():])
    body_end = m.end() + end.start() if end else len(text)
    return text[:m.start()], text[m.end():body_end], m.end()


def bibliography_env_names() -> tuple[str, ...]:
    """`thebibliography` plus the environments the model verified as the printed bibliography (a wrapper around it
    made with \\newenvironment, which no name table knows). With no facts: ("thebibliography",)."""
    from src import facts
    extra = [n for n in facts.bibliography_envs() if n != "thebibliography"]
    return ("thebibliography", *extra) if extra else ("thebibliography",)


def find_bibliography(text: str, start: int = 0):
    """find_env for the printed bibliography: `thebibliography` first (as every stage read it), else the first
    verified bibliography environment: (begin_start, content_start, content_end, end_end) or None."""
    for env in bibliography_env_names():
        span = find_env(text, env, start)
        if span and (env == "thebibliography" or verified_bibliography_span(text, span)):
            return span
    return None


def verified_bibliography_span(text: str, span) -> bool:
    r"""A model-named bibliography environment is a bibliography only when code finds `\bibitem` entries inside it:
    a mislabelled environment must never make its text disappear into the references stage."""
    return bool(re.search(r"\\bibitem(?![A-Za-z@])", text[span[1]:span[2]]))


def find_env(text: str, env: str, start: int = 0):
    """(begin_start, content_start, content_end, end_end) of the first env at/after start."""
    b = re.compile(r"\\begin\s*\{" + re.escape(env) + r"\}").search(text, start)
    if not b:
        return None
    e = re.compile(r"\\end\s*\{" + re.escape(env) + r"\}").search(text, b.end())
    if not e:
        return None
    return b.start(), b.end(), e.start(), e.end()


# ---------------------------------------------------------------------------
# Math spans
# ---------------------------------------------------------------------------

@dataclass
class MathSpan:
    start: int
    end: int
    display: bool
    env: str          # "$$", "$", "\\[", "\\(", or an environment name
    inner: str        # content between the delimiters
    tags: list[str] = field(default_factory=list)
    tag_starred: list[bool] = field(default_factory=list)
    labels: list[str] = field(default_factory=list)
    numbered: bool = False   # gets a number LaTeX assigns (no explicit tag)
    # each numbered row as (labels, explicit tag or None): None = LaTeX's next number.
    # equation/multline: one row; align/gather/...: one per row that prints a number
    rows: list = field(default_factory=list)


def scan_math(text: str) -> list[MathSpan]:
    spans: list[MathSpan] = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            nxt = text[i + 1] if i + 1 < n else ""
            if nxt in "[(":
                close = "\\]" if nxt == "[" else "\\)"
                end = _find_unescaped(text, close, i + 2)
                if end < 0:
                    i += 2
                    continue
                spans.append(_math(text, i, end + 2, nxt == "[", "\\" + nxt, text[i + 2:end]))
                i = end + 2
                continue
            m = re.match(r"\\begin\s*\{([A-Za-z]+\*?)\}", text[i:])
            if m and m.group(1) in math_envs():
                env = m.group(1)
                e = re.compile(r"\\end\s*\{" + re.escape(env) + r"\}").search(text, i + m.end())
                if e:
                    inner = text[i + m.end():e.start()]
                    spans.append(_math(text, i, e.end(), env not in INLINE_ENVS, env, inner))
                    i = e.end()
                    continue
            if nxt.isalpha() or nxt == "@":
                m2 = re.match(r"\\[A-Za-z@]+", text[i:])
                i += len(m2.group(0))
            else:
                i += 2
            continue
        if ch == "$":
            if text.startswith("$$", i):
                end = _find_unescaped(text, "$$", i + 2)
                if end < 0:
                    i += 2
                    continue
                spans.append(_math(text, i, end + 2, True, "$$", text[i + 2:end]))
                i = end + 2
                continue
            end = _find_inline_close(text, i + 1)
            if end < 0:
                i += 1
                continue
            spans.append(_math(text, i, end + 1, False, "$", text[i + 1:end]))
            i = end + 1
            continue
        i += 1
    return spans


def _find_inline_close(text: str, start: int) -> int:
    """Closing $ of inline math: the first unescaped $ outside braces opened
    inside the math (so `$a={\\mbox{$b$}}$` is one span). Falls back to the
    first unescaped $ when braces do not balance within the paragraph."""
    depth, i, n = 0, start, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth < 0:
                break
        elif c == "$" and depth == 0:
            return i
        elif c == "\n" and re.match(r"\n[ \t]*\n", text[i:i + 64]):
            break
        i += 1
    return _find_unescaped(text, "$", start)


def _find_unescaped(text: str, needle: str, start: int) -> int:
    i = start
    while True:
        j = text.find(needle, i)
        if j < 0:
            return -1
        k = j - 1
        slashes = 0
        while k >= 0 and text[k] == "\\":
            slashes += 1
            k -= 1
        if slashes % 2 == 0:
            return j
        i = j + 1


EQNO_RE = re.compile(r"\\(l?eqno)\s*(.*?)\s*$", re.S)
TAG_START_RE = re.compile(r"\\tag(\*?)(?![A-Za-z@])")
LABEL_RE = re.compile(r"\\label\s*\{([^{}]*)\}")
NONUMBER_RE = re.compile(r"\\(?:nonumber|notag)(?![A-Za-z@])")
# environments that take one number for the whole formula (amsmath multline: on its last line)
WHOLE_ENVS = ("equation", "dmath", "multline")
ROW_ENVS = ("align", "gather", "flalign", "alignat", "eqnarray")


def find_tags(inner: str) -> list[tuple[int, int, str, bool]]:
    """Every \\tag{..} / \\tag*{..} as (start, end, content, starred); the argument may hold braces."""
    out = []
    for m in TAG_START_RE.finditer(inner):
        if m.start() and inner[m.start() - 1] == "\\" and not _escaped_backslash(inner, m.start() - 1):
            continue
        arg, end = read_arg(inner, m.end())
        if arg is None or end == m.end():
            continue
        out.append((m.start(), end, arg.strip(), bool(m.group(1))))
    return out


def drop_tags(inner: str) -> str:
    for start, end, _arg, _star in reversed(find_tags(inner)):
        inner = inner[:start] + inner[end:]
    return inner


def _math(text, start, end, display, env, inner) -> MathSpan:
    span = MathSpan(start, end, display, env, inner)
    if display:
        found = find_tags(inner)
        span.tags = [t[2] for t in found]
        span.tag_starred = [t[3] for t in found]
        m = EQNO_RE.search(inner)
        if m:
            span.tags.append(m.group(2).strip())
            span.tag_starred.append(False)
        span.labels = LABEL_RE.findall(inner)
        base = env.rstrip("*")
        kind = "whole" if base in WHOLE_ENVS else "rows" if base in ROW_ENVS else None
        if kind is None and env not in MATH_ENVS:
            kind = {"whole": "whole", "rows": "rows"}.get(math_display_numbering().get(env, ""))  # the model's numbering
        if kind:
            # one number per row of align/gather (one for equation/multline): its own \tag, else
            # LaTeX's next number unless the row has \nonumber (a starred environment numbers none)
            for row in ([inner] if kind == "whole" else top_rows(inner)):
                tagged = find_tags(row)
                eqno = EQNO_RE.search(row)
                if tagged:
                    span.rows.append((LABEL_RE.findall(row), (tagged[0][2], tagged[0][3])))
                elif eqno:
                    span.rows.append((LABEL_RE.findall(row), (eqno.group(2).strip(), False)))
                elif not env.endswith("*") and row.strip() and not NONUMBER_RE.search(row):
                    span.rows.append((LABEL_RE.findall(row), None))
            span.numbered = any(tag is None for _labels, tag in span.rows)
    return span


def top_rows(inner: str) -> list[str]:
    """Split at \\\\ outside braces and nested environments (aligned, cases, ...)."""
    rows, depth, nest, start, i = [], 0, 0, 0, 0
    while i < len(inner):
        c = inner[i]
        if c == "\\":
            if inner.startswith("\\begin", i):
                nest += 1
            elif inner.startswith("\\end", i):
                nest -= 1
            elif inner.startswith("\\\\", i) and depth == 0 and nest == 0:
                rows.append(inner[start:i])
                start = i + 2
            i += 2
            continue
        depth += c == "{"
        depth -= c == "}"
        i += 1
    rows.append(inner[start:])
    return rows


def clean_formula(span: MathSpan) -> str:
    """The formula as tex-math keeps it: numbering and labels move to <label>/@id."""
    inner = span.inner
    inner = EQNO_RE.sub("", inner)
    inner = drop_tags(inner)
    inner = LABEL_RE.sub("", inner)
    inner = re.sub(r"\\(nonumber|notag)\b", "", inner)
    inner = inner.strip()
    if span.env not in ("$$", "$", "\\[", "\\(") and span.env not in SINGLE_FORMULA_ENVS:
        env = span.env
        return f"\\begin{{{env}}}{inner}\\end{{{env}}}"
    return inner


def norm_tex(tex: str) -> str:
    return " ".join(tex.split())


# ---------------------------------------------------------------------------
# Words (for the fidelity count)
# ---------------------------------------------------------------------------

WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)

ACCENTS = {"'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303", "=": "\u0304", ".": "\u0307", "u": "\u0306", "v": "\u030C", "H": "\u030B", "c": "\u0327", "k": "\u0328", "r": "\u030A", "d": "\u0323", "b": "\u0331"}


# environments whose \begin{env} takes non-text arguments (widest label, column spec, width)
# an environment head ending right here: \begin{minipage}[c][3cm][t]  (its next {..} is an argument)
ENV_HEAD_RE = re.compile(r"\\begin\s*\{[^{}]*\}(?:\s*\[[^\]]*\])*\s*$")

COLOR_ARGS_RE = re.compile(r"\\(?:textcolor|colorbox)\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}"
                           r"|\\fcolorbox\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}\s*\{[^{}]*\}")

ENV_ARGS = {
    "thebibliography": 1, "tabular": 1, "tabular*": 2, "tabularx": 2, "tabulary": 2, "array": 1,
    "longtable": 1, "minipage": 1, "multicols": 1, "wrapfigure": 2, "subfigure": 1,
    "adjustbox": 1, "alignat": 1, "alignat*": 1, "otherlanguage": 1, "list": 2, "adjustwidth": 2, "adjustwidth*": 2,
}

SPECIAL_LETTERS = {"L": "Ł", "l": "ł", "O": "Ø", "o": "ø", "ss": "ß", "ae": "æ", "AE": "Æ", "oe": "œ",
                   "OE": "Œ", "aa": "å", "AA": "Å", "i": "ı", "j": "ȷ", "DH": "Ð", "dh": "ð", "TH": "Þ",
                   "th": "þ", "NG": "Ŋ", "ng": "ŋ"}

NON_TEXT_ARG_COUNT = {
    "newcommand": 2, "renewcommand": 2, "providecommand": 2, "def": 2, "let": 2,
    "setcounter": 2, "addtocounter": 2, "setlength": 2, "addtolength": 2,
    "definecolor": 3, "titleformat": 6, "titlecontents": 6, "titlespacing": 5,
    "DeclareMathOperator": 2, "newtheorem": 2, "numberwithin": 2, "addto": 2,
    "addcontentsline": 3, "newenvironment": 3, "renewenvironment": 3, "rule": 2,
    "includepdf": 1, "href": 1, "resizebox": 2, "scalebox": 1, "raisebox": 1,
    "colorbox": 1, "parbox": 1, "makebox": 0, "framebox": 0,
    "foreignlanguage": 1, "selectlanguage": 1,  # babel: the language name is not printed text (R14)
    "fontsize": 2, "cmidrule": 1, "specialrule": 3, "cline": 1, "addlinespace": 0, "arrayrulecolor": 1,
}


def _accent(m) -> str:
    return _accent_parts(m.group(1), m.group(2))


def _accent_parts(mark: str, letter: str) -> str:
    combining = ACCENTS.get(mark)
    if not combining:
        return letter
    return unicodedata.normalize("NFC", letter + combining)


def strip_math(text: str) -> str:
    spans = scan_math(text)
    out = []
    pos = 0
    for s in spans:
        out.append(text[pos:s.start])
        out.append(" ")
        pos = s.end
    out.append(text[pos:])
    return "".join(out)


def multirow(text: str, marker: bool = False) -> str:
    """\\multirow{n}{width}{X} -> 'XJATSRSnnX X': the walker turns the marker into rowspan."""
    out = []
    pos = 0
    for m in re.finditer(r"\\multirow(?![A-Za-z])", text):
        if m.start() < pos:
            continue
        i = m.end()
        _, i = read_arg(text, i, optional=True)
        n, i = read_arg(text, i)
        _, i = read_arg(text, i, optional=True)
        width, i = read_arg(text, i)
        _, i = read_arg(text, i, optional=True)
        content, end = read_arg(text, i)
        if n is None or width is None or content is None:
            continue
        try:
            rows = int(n.strip())
        except ValueError:
            continue
        out.append(text[pos:m.start()])
        mark = f"XJATSRS{rows:02d}X " if marker and 1 < rows < 100 else ""
        out.append(f"{mark}{content}")
        pos = end
    out.append(text[pos:])
    return "".join(out)


def _drop_newcolumntype(text: str) -> str:
    out, pos = [], 0
    for m in re.finditer(r"\\newcolumntype(?![A-Za-z])\s*", text):
        if m.start() < pos:
            continue
        i = m.end()
        name, i = read_arg(text, i)
        if name is None:
            continue
        opt, j = read_arg(text, i, optional=True)
        if opt is not None:
            i = j
        body, i = read_arg(text, i)
        if body is None:
            continue
        out.append(text[pos:m.start()] + " ")
        pos = i
    return "".join(out) + text[pos:]


def _drop_table_specs(text: str) -> str:
    out, pos = [], 0
    for m in re.finditer(r"\\begin\s*\{(tabularx|tabulary|tabular\*)\}", text):
        if m.start() < pos:
            continue
        i, ok = m.end(), True
        for _ in range(2):
            arg, i = read_arg(text, i)
            if arg is None:
                ok = False
                break
        if ok:
            out.append(text[pos:m.start()] + " ")
            pos = i
    out.append(text[pos:])
    return "".join(out)


DIMEN_RE = re.compile(r"(?<![\w.])-?\d*\.?\d+(?:pt|cm|mm|em|ex|in|bp|pc|sp|mu)(?![A-Za-z])"
                      r"|(?<![\w.])-?\d*\.?\d+\s*\\(?:textwidth|linewidth|columnwidth|hsize|textheight|baselineskip)(?![A-Za-z])"
                      r"|\\mathhexbox\s*[0-9A-Fa-f]{3}")
WRAP_ARGS_RE = re.compile(r"(\\begin\s*\{wrap(?:figure|table)\*?\})\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}(?:\s*\[[^\]]*\])?")


BOX_SIZE_RE = re.compile(
    r"\\(hbox|vbox|vtop)\s*(?:to|spread)(?![A-Za-z])\s*"
    r"(?:-?\d*\.?\d+\s*(?:true\s*)?(?:pt|cm|mm|em|ex|in|bp|pc|sp|dd|cc|mu)(?![A-Za-z])"
    r"|(?:-?\d*\.?\d+\s*)?\\[A-Za-z@]+)")


def drop_dimensions(text: str) -> str:
    """Lengths (0.5cm, -.0cm, 0.5\\textwidth, \\raise .00ex), font-slot boxes (\\mathhexbox20D) and
    the placement argument of a wrapfigure ({r}) are layout, never words a reader sees.
    A length is matched only when the unit is written against the number, as LaTeX code does."""
    text = DIMEN_RE.sub(" ", WRAP_ARGS_RE.sub(r"\1", text))
    # \ooalign{..R..\crcr..}: glyphs overprinted into one symbol (a hand-made (R), (c)); no word
    while (m := re.search(r"\\ooalign(?![A-Za-z])\s*", text)):
        arg, j = read_arg(text, m.end())
        text = text[:m.start()] + " " + (text[j:] if arg is not None else text[m.end():])
    return text


# commands whose {argument} is printed: "\\mbox{B}" must not become "\\mboxB" when the braces
# around a single letter are removed. Unknown (user) macros keep the old behaviour: 1512's
# \\tabincell{c}{...} (c = column spec) must not count "c" as a word.
PRINTED_ARG_CMDS = {"mbox", "hbox", "makebox", "fbox", "framebox", "text", "textbf", "textit", "textsl", "textsc",
                    "textrm", "textsf", "texttt", "textup", "textnormal", "textmd", "emph", "underline", "uline",
                    "raisebox", "boldsymbol", "mathrm", "mathbf", "mathit", "mathsf", "mathtt", "mathcal", "mathbb"}


def _prints_arg(before: str) -> bool:
    m = re.search(r"\\([A-Za-z@]+)\*?\s*$", before)
    return bool(m and m.group(1) in PRINTED_ARG_CMDS)


# Longer names first so \\XeLaTeX is not rewritten as Xe + LaTeX.
LOGOS = {"XeLaTeX": "XeLaTeX", "BibTeX": "BibTeX", "LaTeX": "LaTeX", "TeX": "TeX"}


def printed_names() -> dict[str, str]:
    """LOGOS plus the model's verified `fixed_text` commands (src/facts.py: package/class commands whose words the
    paper's PDF prints), longest name first. With no such row this is LOGOS itself."""
    from src import facts
    extra = facts.fixed_texts()
    if not extra:
        return LOGOS
    merged = {**LOGOS, **{n: t for n, t in extra.items() if n not in LOGOS}}
    return dict(sorted(merged.items(), key=lambda kv: -len(kv[0])))


def render_fixed_text(text: str) -> str:
    """Only the model's PDF-proven `fixed_text` commands (not the TeX logos) written as the words they print:
    for a reader of a raw node (body.py), where today's reading of the TeX logos stays as it was. Identity without them."""
    extra = {n: t for n, t in printed_names().items() if n not in LOGOS}
    return _render_names(text, extra, glue=False) if extra else text


def _render_names(text: str, table: dict[str, str], glue: bool) -> str:
    for name, printed in table.items():
        lit = printed if glue else printed + " "  # a model command is never glued to the word after it
        sub = lambda m, p=lit: p  # noqa: E731  (a literal, never a regex template: the text may hold a backslash)
        text = re.sub(r"\{\\" + name + r"\}", sub, text)
        text = re.sub(r"\\" + name + r"\{\}", sub, text)
        text = re.sub(r"\\" + name + r"\\[ \t]?", lambda m, p=printed + " ": p, text)
        text = re.sub(r"\\" + name + r"(?![A-Za-z])[ \t]+(?=[A-Za-z])", sub, text)
        text = re.sub(r"\\" + name + r"(?![A-Za-z])", sub, text)
    return text


def render_logos(text: str) -> str:
    """Rewrite TeX logo commands to the letters they print, glued as pandoc 3.12.1 does.

    Probe ($0): printf '%s' 'a {\\TeX}book b \\TeX book c \\TeX{}book d \\LaTeX\\ x e \\LaTeX.' \\
    | pandoc -f latex+raw_tex -t plain
    -> a TeXbook b TeXbook c TeXbook d LaTeX x e LaTeX.
    (pandoc writes a nbsp after \\LaTeX\\ ; we use a normal space, which tokenizes the same.)
    Do not touch \\TeXt / \\TeXmacro (the name is not TeX).
    The model's PDF-proven `fixed_text` commands (src/facts.py) are written as their words too, never glued to what follows.
    """
    return render_fixed_text(_render_names(text, LOGOS, glue=True))


def tex_text(latex: str, keep_urls: bool = False) -> str:
    """Reader-visible words of LaTeX, math removed. Crude on purpose: it is the
    same crude reading on every run, and the count only has to agree with the
    words the JATS shows."""
    text = multirow(strip_math(latex))
    # \hbox to \linewidth{..}, \vbox spread 2pt{..}: "to <dimen>" / "spread <dimen>" is the box
    # size (TeX keyword + length), never words a reader sees; the box contents stay
    text = BOX_SIZE_RE.sub(lambda m: "\\" + m.group(1) + " ", text)
    # \itemsep=-1pt, \parskip=0pt: a register assignment is layout, not words
    text = re.sub(r"\\[A-Za-z@]+\s*=\s*-?\d*\.?\d+\s*(?:pt|em|ex|cm|mm|in|bp|sp|mu)?(?![A-Za-z])", " ", text)
    # \newcolumntype{y}{>{\centering}p{16pt}} in the body: a column definition, not words
    text = _drop_newcolumntype(text)
    text = drop_dimensions(text)
    text = re.sub(r"\\cmidrule\s*(\([^)]*\))?", r"\\cmidrule", text)
    # an accented dotless i/j is the accented letter: Mac\\'{\\i}as -> Macías
    text = re.sub(r"(\\[`'^\"~=.uvHc]\s*)(?:\{\s*\\([ij])\s*\}|\\([ij])(?![A-Za-z])[ \t]*)",
                  lambda m: m.group(1) + "{" + (m.group(2) or m.group(3)) + "}", text)
    # an accent wrapped in its own braces: J{\\"u}rgen, G{\\"{u}}l
    text = re.sub(r"\{(\\[`'^\"~=.]\s*(?:\{[A-Za-z]\}|[A-Za-z]))\}", r"\1", text)
    # \\multicolumn{n}{spec}{X}: n and the column spec are layout, not words
    text = re.sub(r"\\multicolumn\s*\{[^{}]*\}\s*\{(?:[^{}]|\{[^{}]*\})*\}", " ", text)  # spec may nest: {p{3cm}}
    # \makecell[c]{X}, \thead[l]{X}: the bracket is cell alignment, not words
    text = re.sub(r"\\(makecell|thead|tabularcell|Centerstack|shortstack)\*?\s*\[[^\]]*\]", r"\\\1", text)
    text = re.sub(r"\\([`'^\"~=.])\s*\{?([A-Za-z])\}?", _accent, text)
    text = re.sub(r"\\([uvHckrdb])(?:\s*\{([A-Za-z])\}|\s+([A-Za-z])(?![A-Za-z]))",
                  lambda m: _accent_parts(m.group(1), m.group(2) or m.group(3)), text)
    text = text.replace("\\&", "&").replace("\\%", "%").replace("\\_", "_").replace("\\#", "#")
    # letters LaTeX writes as commands (\L{}ukasz -> Łukasz)
    text = re.sub(r"\\(L|l|O|o|ss|ae|AE|oe|OE|aa|AA|i|j|DH|dh|TH|th|NG|ng)(?![A-Za-z])\s*(\{\})?",
                  lambda m: SPECIAL_LETTERS[m.group(1)], text)
    # \footnotemark[1] prints a mark, not the word "1"
    text = re.sub(r"\\footnotemark\s*(\[[^\]]*\])?", " ", text)
    # \footnote[0]{..} / \footnotetext[3]{..}: the bracket sets the mark number, not words
    text = re.sub(r"\\(footnote|footnotetext)\s*\[[^\]]*\]", r"\\\1", text)
    # \hyperref[sec:x]{text}: the bracket is a label to link to, not words
    text = re.sub(r"\\hyperref\s*\[[^\]]*\]", r"\\hyperref", text)
    # the letter-spacing amount is layout, not words
    text = re.sub(r"\\(textls|lsstyle)\*?\s*\[[^\]]*\]", r"\\\1", text)
    text = re.sub(r"\\alg(?:re)?newcommand\s*\\[A-Za-z@]+\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}", " ", text)  # algorithmic set-up
    # \begin{tabularx}{\linewidth}{X}: width and column spec are layout (the {X} is not a word)
    text = _drop_table_specs(text)
    text = COLOR_ARGS_RE.sub(" ", text)  # colour names first: \fcolorbox{a}{b}{X} (see below)
    # bibtex case-protection split in two groups: "{I}{I.}" prints "II." (2610.36548); not a
    # command's arguments (\\frac{a}{b}, \\rule{0pt}{2ex}: a letter or ] / } comes before)
    text = re.sub(r"(?<![A-Za-z@\]\}])\{([^{}\\\s]+)\}\{([^{}\\\s]+)\}", r"\1\2", text)
    # a letter left alone in braces belongs to its word: {\L}ukasz, Andr{\'e}s
    # (not an environment's argument: \begin{tabular}{c}, \begin{minipage}[t]{w} keep their braces)
    text = re.sub(r"\{([^\W\d_])\}",
                  lambda m: m.group(0) if (ENV_HEAD_RE.search(text, max(0, m.start() - 120), m.start())
                                           # \mbox{B}, \textbf{x}: unbracing would glue the letter
                                           # onto the command name and lose it (\mboxB)
                                           or _prints_arg(text[max(0, m.start() - 40):m.start()]))
                  else m.group(1), text)
    # case-protecting braces glued to the rest of a word: Neural {GPU}s
    text = re.sub(r"(?<![A-Za-z\\}\]])\{([^{}\\\s]+)\}(?=[A-Za-z0-9])", r"\1", text)  # also {2,3,4,5}e-5
    # (not a command's second argument: \rule{0pt}{2.2ex}Transformer)
    # \\[0.5ex]: extra row/line spacing, not words
    text = re.sub(r"\\\\\*?\s*\[[^\]]*\]", r"\\\\ ", text)
    # \setlength\itemsep{0.5em} (unbraced register) is layout, not words
    text = re.sub(r"\\(?:setlength|addtolength)\s*(?:\\[A-Za-z@]+|\{[^{}]*\})\s*\{[^{}]*\}", " ", text)
    # \textcolor{myred1}{X}, \colorbox[RGB]{..}{X}, \fcolorbox{a}{b}{X}: the colour names are not words
    text = COLOR_ARGS_RE.sub(" ", text)
    # \penalty0 (natbib .bbl) is a line-break penalty, not the word "0"
    text = re.sub(r"\\penalty\s*-?\d+", " ", text)
    # \urlstyle{rm} (natbib's \doi expansion in a .bbl) picks a font, not the word "rm"
    text = re.sub(r"\\urlstyle\s*\{[^{}]*\}", " ", text)
    from src import facts as _facts  # the model's verified citation / reference commands join the static tables
    cite_names, ref_names = _facts.cite_set(), _facts.ref_set()
    unprinted_names = _facts.unprinted_arg_commands()  # model no_print commands whose argument the PDF proves unprinted
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\\":
            m = re.match(r"\\([A-Za-z@]+)\*?", text[i:])
            if not m:
                out.append(" ")
                i += 2
                continue
            name = m.group(1)
            i += len(m.group(0))
            if name in cite_names:
                # the keys are not printed, but a note such as [Ch. V, (14.65)] is
                notes = []
                while True:
                    opt, j = read_arg(text, i, optional=True)
                    if opt is None:
                        break
                    notes.append(opt)
                    i = j
                k = skip_ws(text, i)
                if k < n and text[k] == "{":
                    _, i = read_arg(text, i)
                out.append(" " + " ".join(tex_text(x) for x in notes) + " ")
                continue
            if name == "begin":
                env, j = read_arg(text, i)
                if env is not None:
                    i = j
                    while True:  # placement such as [H], [!htbp]; minipage takes up to three: [c][3cm][t]
                        _, j = read_arg(text, i, optional=True)
                        if j == i:
                            break
                        i = j
                    if env.strip() in ENV_ARGS:
                        for _ in range(ENV_ARGS[env.strip()]):
                            _, i = read_arg(text, i, optional=True)
                            k = skip_ws(text, i)
                            if k < n and text[k] == "{":
                                _, i = read_arg(text, i)
                    else:  # the model's verified set-up arguments, `\begin{tasks}(2)` (src/facts.py setup_args)
                        i = _facts.skip_setup_args(text, i, env.strip())
                out.append(" ")
                continue
            if name in ("makebox", "framebox"):
                # \makebox[0pt][l]{x}: width and position brackets are layout; the box's
                # content prints (1910.10683: "l" x33, "r" x20 counted as words)
                while True:
                    _, j = read_arg(text, i, optional=True)
                    if j == i:
                        break
                    i = j
                out.append(" ")
                continue
            if keep_urls and name in ("url", "nolinkurl", "href"):
                # Printed text: \url{x}/\nolinkurl{x} -> x; \href{u}{t} -> t (N-09).
                while True:
                    _, j = read_arg(text, i, optional=True)
                    if j == i:
                        break
                    i = j
                if name == "href":
                    url_arg, j = read_arg(text, i)
                    if url_arg is None:
                        out.append(" ")
                        continue
                    i = j
                    link_text, j = read_arg(text, i)
                    if link_text is None:
                        out.append(" ")
                        continue
                    i = j
                    out.append(" " + tex_text(link_text, keep_urls=True) + " ")
                else:
                    arg, j = read_arg(text, i)
                    if arg is None:
                        out.append(" ")
                        continue
                    i = j
                    out.append(" " + arg + " ")
                continue
            if name in NON_TEXT_ARG_COMMANDS or name in ref_names or name in unprinted_names:
                # drop its optional and mandatory (braced) non-text arguments
                for _ in range(NON_TEXT_ARG_COUNT.get(name, 1)):
                    while True:
                        _, j = read_arg(text, i, optional=True)
                        if j == i:
                            break
                        i = j
                    k = skip_ws(text, i)
                    if k < n and text[k] == "{":
                        _, i = read_arg(text, i)
                    elif name in ("newcommand", "renewcommand", "providecommand", "def", "let") and k < n and text[k] == "\\":
                        _, i = read_arg(text, i)
                    else:
                        break
                out.append(" ")
                continue
            out.append(" ")
            continue
        if ch in "{}~&$^_#":
            out.append(" ")
            i += 1
            continue
        out.append(ch)
        i += 1
    return " ".join("".join(out).split())


def words(text: str) -> Counter:
    text = unicodedata.normalize("NFC", text)
    return Counter(w.casefold() for w in WORD_RE.findall(text))


def tex_words(latex: str) -> Counter:
    return words(tex_text(latex))


# ---- PMC tex-math wrapper -------------------------------------------------
# PMC style requires every <tex-math> to hold a complete LaTeX document. The
# formula's own TeX sits unchanged between TEX_DOC_HEAD + delimiter and
# delimiter + TEX_DOC_TAIL, so unwrap_tex() gives back the exact original.
TEX_DOC_HEAD = ("\\documentclass[12pt]{minimal}\\usepackage{amsmath}\\usepackage{amssymb}"
                "\\usepackage{amsfonts}\\usepackage{mathrsfs}\\begin{document}")
TEX_DOC_TAIL = "\\end{document}"
_TEX_DOC = re.compile(re.escape(TEX_DOC_HEAD) + r"(\$\$|\$|)(.*)\1" + re.escape(TEX_DOC_TAIL) + r"\Z", re.S)


DISPLAY_ENVS = re.compile(r"\\begin\s*\{(equation|align|alignat|flalign|gather|multline|eqnarray|displaymath|math)\*?\}")


def is_display_env(tex: str) -> bool:
    """True when the formula is itself a display-math environment (align, gather, ...). An inner
    environment such as cases, aligned, array or pmatrix is NOT: it needs math delimiters. A display
    environment the model verified (IEEEeqnarray, empheq) counts too."""
    if DISPLAY_ENVS.match(tex.lstrip()):
        return True
    extra = math_display_numbering()
    if extra:
        m = re.match(r"\\begin\s*\{([A-Za-z]+\*?)\}", tex.lstrip())
        return bool(m and m.group(1) in extra)
    return False


def tex_delims(tex: str, display: bool) -> str:
    """Math delimiters for the wrapper: none for a formula that is its own display environment."""
    if display and is_display_env(tex):
        return ""
    return "$$" if display else "$"


def wrap_tex(tex: str, display: bool) -> str:
    d = tex_delims(tex, display)
    return f"{TEX_DOC_HEAD}{d}{tex}{d}{TEX_DOC_TAIL}"


def unwrap_tex(text: str) -> str:
    """The formula's original TeX; text that is not wrapped comes back as is."""
    m = _TEX_DOC.match(text or "")
    return m.group(2) if m else text


GOBBLE_BODIES = {"", "\\ignorespaces", "\\relax", "\\unskip"}


def drop_gobbled(body: str, macros: dict, drops: list | None = None) -> str:
    r"""A user macro that prints none of its arguments (\newcommand{\eat}[1]{\ignorespaces},
    a comment-out macro) hides its arguments' words, formulas and citations, as normalize's
    expansion does: they are not source content."""
    names = [n for n, m in macros.items() if m.nargs >= 1 and m.default is None and m.body.strip() in GOBBLE_BODIES]
    if not names:
        return body
    call = re.compile(r"\\(" + "|".join(re.escape(n) for n in names) + r")(?![A-Za-z@])(?=\s*\{)")  # braced argument: not the name in its own definition
    out, last = [], 0
    for m in call.finditer(body):
        if m.start() < last:
            continue
        i = m.end()
        for _ in range(macros[m.group(1)].nargs):
            arg, i2 = read_arg(body, i)
            if arg is None:
                break
            i = i2
        else:
            out.append(body[last:m.start()])
            if drops is not None:
                drops.append({"what": "gobbled", "text": tex_text(body[m.end():i]),
                              "reason": f"argument of \\{m.group(1)}, a macro that prints nothing"})
            last = i
    return "".join(out) + body[last:]


# commands whose argument is a KEY (a name), never printed words: a parameter that only ever sits inside one
# of these in a macro body prints nothing of the argument it is given. \cite is not here: its argument is
# a real citation that the XML must carry, so a reader of CITATIONS keeps it. A reader of printed WORDS
# (`drop_unprinted_args(keys=True)`) also takes the braced key of a cite command as a key (CITE_COMMANDS and the
# model's verified cite roles): `\newcommand{\see}[1]{(see~\cite{#1})}` never prints the argument `smith2020`.
KEY_COMMANDS = ("label", "ref", "eqref", "autoref", "pageref", "nameref", "vref", "Vref", "cref", "Cref",
                "cpageref", "Cpageref")
_KEY_CALL_RE = re.compile(r"\\(?:" + "|".join(KEY_COMMANDS) + r")\*?\s*\{")
# any way a name can be (re)defined; a name defined twice, or redefined, has no single body to read
_REDEF_RE = re.compile(
    r"\\(?:(?:re)?newcommand|providecommand|DeclareRobustCommand|DeclareMathOperator)\*?\s*\{?\s*\\([A-Za-z@]+)"
    r"|\\(?:g|e|x)?def\s*\\([A-Za-z@]+)|\\let\s*\\([A-Za-z@]+)")


@functools.lru_cache(maxsize=16)
def _key_call_re(names: tuple[str, ...]):
    return re.compile(r"\\(?:" + "|".join(sorted((re.escape(n) for n in names), key=len, reverse=True)) + r")\*?(?![A-Za-z@])")


def _cite_key_spans(body: str) -> list[tuple[int, int]]:
    r"""Spans of the braced KEY argument of every cite command in `body`: `\cite[pre][post]{#1}` -> the `#1`
    (the optional notes are printed text, so a parameter in them is not a key). CITE_COMMANDS plus the model's
    verified cite and reference roles (src/facts.py; the static names alone when no registry is loaded)."""
    names = set(CITE_COMMANDS)
    try:
        from src import facts  # noqa: PLC0415  (facts imports this module: lazy)
        names |= set(facts.cite_commands()) | set(facts.ref_commands())
    except Exception:  # noqa: BLE001
        pass
    spans = []
    for m in _key_call_re(tuple(sorted(names))).finditer(body):
        i = m.end()
        for _ in range(2):  # \cite[pre][post]{key}
            opt, j = read_arg(body, i, optional=True)
            if opt is None:
                break
            i = j
        j = skip_ws(body, i)
        if j < len(body) and body[j] == "{":
            end = match_brace(body, j)
            if end > 0:
                spans.append((j + 1, end))
    return spans


def unprinted_params(macro: Macro, cites: bool = False) -> tuple[frozenset[int], frozenset[int]]:
    r"""(unused, key_only): the parameters of a user macro whose argument never reaches the page.

    unused: #n does not occur in the body at all (\newcommand{\topicx}[3]{\section{#2}..}: #1).
    key_only: every #n sits inside the braces of \label / \ref-like commands (\label{#3}): the argument
    is a name, not words. With `cites` (a reader of printed words, not of citations) the braced key of a cite
    command is a name too (\newcommand{\see}[1]{(see~\cite{#1})}: #1). Any other occurrence (an \ifx test, a
    nested macro call, a bare #n, a cite's optional note) makes the parameter used, so the argument counts as
    source content. A body with ## (a nested definition) is not analysed."""
    body = macro.body
    if macro.nargs < 1 or "##" in body:
        return frozenset(), frozenset()
    key_spans = []
    for m in _KEY_CALL_RE.finditer(body):
        end = match_brace(body, m.end() - 1)
        if end > 0:
            key_spans.append((m.end(), end))
    if cites:
        key_spans.extend(_cite_key_spans(body))
    plain, in_key = set(), set()
    for m in PARAM_RE.finditer(body):
        if m.start() and body[m.start() - 1] == "\\" and not _escaped_backslash(body, m.start() - 1):
            continue  # \#1: the character #, then 1
        n = int(m.group(1))
        (in_key if any(a <= m.start() < b for a, b in key_spans) else plain).add(n)
    every = set(range(1, macro.nargs + 1))
    return frozenset(every - plain - in_key), frozenset(in_key - plain)


def redefined_names(text: str) -> set[str]:
    r"""Macro names the text defines more than once, or redefines (\renewcommand, \let, \gdef..): which
    body a call site sees depends on where it stands, so no body is trusted for them."""
    seen: Counter = Counter()
    out: set[str] = set()
    for m in _REDEF_RE.finditer(text or ""):
        name = next(g for g in m.groups() if g)
        seen[name] += 1
        if "renewcommand" in m.group(0) or m.group(0).startswith("\\let") or re.match(r"\\[gex]def", m.group(0)):
            out.add(name)
    return out | {n for n, c in seen.items() if c > 1}


def drop_unprinted_args(body: str, macros: dict, drops: list | None = None, *, keys: bool = True,
                        defs_text: str = "") -> str:
    r"""A user macro that does not print some of its arguments hides them: with
    \newcommand{\topicx}[3]{\section{#2}\label{#3}}, \topicx{adv}{Adversarial nets}{sec:advnets} prints
    only "Adversarial nets"; #1 is never used and #3 is a \label key. Those arguments are not source
    words, formulas or citations (as normalize's expansion drops them). Each is replaced by {} at the
    call site (the call itself stays, so its other arguments read as before) and recorded in `drops`.

    keys=False drops only the parameters the body never mentions; keys=True also those that are only a
    \label / \ref key or a cite key (keys=True is for readers of printed words: a citation reader passes False
    and sees the call as written). Conservative on purpose: a macro redefined anywhere in defs_text, a call whose
    arguments are not all braced, an optional first argument, a body with ##, and any parameter that is
    used in any other way (a test, another macro, \cite) leave the call as written."""
    skip = redefined_names(defs_text) if defs_text else set()
    todo: dict[str, tuple[Macro, frozenset[int]]] = {}
    for name, mac in macros.items():
        if name in skip or mac.nargs < 1:
            continue
        unused, key_only = unprinted_params(mac, cites=keys)
        gone = unused | key_only if keys else unused
        if gone and mac.body.strip() not in GOBBLE_BODIES:  # those are drop_gobbled's, call and all
            todo[name] = (mac, gone)
    if not todo:
        return body
    call = re.compile(r"\\(" + "|".join(re.escape(n) for n in sorted(todo, key=len, reverse=True)) + r")(?![A-Za-z@])")
    out, last = [], 0
    for m in call.finditer(body):
        if m.start() < last:
            continue
        if m.start() and body[m.start() - 1] == "\\" and not _escaped_backslash(body, m.start() - 1):
            continue  # \\name: a line break, then letters
        mac, gone = todo[m.group(1)]
        i, spans, ok = m.end(), [], True
        first = 1
        if mac.default is not None:  # an optional first argument: present only when written in [..]
            opt, i2 = read_arg(body, i, optional=True)
            if opt is not None:
                spans.append((1, skip_ws(body, i), i2, opt))
                i = i2
            first = 2
        for n in range(first, mac.nargs + 1):
            j = skip_ws(body, i)
            if j >= len(body) or body[j] != "{":  # a macro called without braces: not read
                ok = False
                break
            arg, i2 = read_arg(body, i)
            if arg is None:
                ok = False
                break
            spans.append((n, j, i2, arg))
            i = i2
        if not ok:
            continue
        cut = [(n, a, b, arg) for n, a, b, arg in spans if n in gone and arg.strip()]
        if not cut:
            continue
        pieces = []
        for n, a, b, arg in cut:
            pieces.append((a, b, "[]" if body[a] == "[" else "{}"))
            if drops is not None:
                drops.append({"what": "unprinted-arg", "text": tex_text(arg),
                              "reason": f"argument {n} of \\{m.group(1)}: its definition never prints it "
                                        "(not used, or only a \\label / \\ref / \\cite key)",
                              "excuse": False})  # the inventory no longer counts it: nothing to excuse
        for a, b, rep in pieces:
            out.append(body[last:a])
            out.append(rep)
            last = b
    return "".join(out) + body[last:]


# etoolbox / ifthen / xifthen tests take their branches as arguments and have no \fi:
# counting them as \if would leave an \iffalse block unbalanced (kept in the text)
ARG_CONDITIONALS = (
    "thenelse", "toggle", "bool", "boolexpr", "boolexpe", "def", "undef", "csdef", "csundef", "defempty",
    "csempty", "defvoid", "csvoid", "defmacro", "csmacro", "defparam", "csparam", "defprefix", "csprefix",
    "defprotected", "csprotected", "defltxprotect", "csltxprotect", "defequal", "csequal", "defstring",
    "csstring", "defstrequal", "csstrequal", "defcounter", "cscounter", "ltxcounter", "deflength",
    "cslength", "defdimen", "csdimen", "strequal", "strempty", "blank", "numcomp", "numequal", "numgreater",
    "numless", "numodd", "numeven", "dimcomp", "dimequal", "dimgreater", "dimless", "inlist", "inlistcs",
    "rmnum", "isempty", "isin", "dimcompare", "numcompare",
)
IF_RE = re.compile(r"\\(?:if(?!(?:" + "|".join(sorted(ARG_CONDITIONALS, key=len, reverse=True))
                   + r")(?![A-Za-z@]))[A-Za-z@]*|else|fi)(?![A-Za-z@])")
COMMENT_ENV_RE = re.compile(r"\\begin\s*\{comment\}.*?\\end\s*\{comment\}", re.S)


# \\psfrag{tag}[pos][pos]{replacement}: typeset inside the figure's EPS, not in the text flow
PSFRAG_RE = re.compile(r"\\psfrag\*?\s*\{(?:[^{}]|\{[^{}]*\})*\}(?:\s*\[[^\]]*\]){0,4}\s*\{(?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*\}")


def live_text(text: str, drops: list | None = None) -> str:
    r"""The text LaTeX typesets: what every stage reads the source through. \iffalse and comment
    environments are dead (drop_dead_code), and so is the branch a conditional with a VERIFIED value
    does not select (src/conditionals.py, values from the digest's counters.json: \newif switches, class
    options, toggles, comment environments, \ifdefined). With no known conditional this is exactly
    drop_dead_code, byte for byte."""
    return drop_dead_code(text, drops)


def drop_dead_code(text: str, drops: list | None = None) -> str:
    r"""Text LaTeX never typesets: \iffalse A \else B \fi keeps only B, and a
    comment environment is removed. Nested \if...\fi pairs inside are skipped
    by counting (\ifthenelse has no \fi and is not counted). A conditional whose value the
    digest verified (src/conditionals.py) is resolved first, the same way."""
    from src import conditionals  # noqa: PLC0415  (conditionals imports this module's names lazily)
    if conditionals.active():
        text = conditionals.resolve(text, drops)

    def drop(chunk: str) -> None:
        if drops is not None and chunk.strip():
            drops.append({"what": "dead-code", "text": tex_text(chunk), "reason": "\\iffalse / comment environment: not typeset"})

    def comment_env(m: re.Match) -> str:
        drop(m.group(0))
        return ""

    text = COMMENT_ENV_RE.sub(comment_env, text)

    def psfrag(m: re.Match) -> str:
        if drops is not None:
            drops.append({"what": "psfrag", "text": tex_text(m.group(0)), "reason": "\\psfrag: a label replaced inside an EPS image, not body text"})
        return ""

    text = PSFRAG_RE.sub(psfrag, text)
    out, pos = [], 0
    while True:
        start = re.compile(r"\\iffalse(?![A-Za-z@])").search(text, pos)
        if not start:
            break
        depth, else_at, end = 1, None, None
        for m in IF_RE.finditer(text, start.end()):
            word = m.group(0)
            if word == "\\fi":
                depth -= 1
                if depth == 0:
                    end = m
                    break
            elif word == "\\else":
                if depth == 1 and else_at is None:
                    else_at = m
            else:
                depth += 1
        if end is None:
            break  # unbalanced: leave the source as written
        out.append(text[pos:start.start()])
        if else_at is not None:
            drop(text[start.end():else_at.start()])
            out.append(text[else_at.end():end.start()])
        else:
            drop(text[start.end():end.start()])
        pos = end.end()
    out.append(text[pos:])
    return "".join(out)


LOCAL_DEFINING = re.compile(r"\\(newtheorem|newaliascnt|aliascntresetthe|newenvironment|renewenvironment|newcommand|"
                            r"renewcommand|def|gdef|edef|csname|expandafter|let|newcounter|declaretheorem)(?![A-Za-z])")

def local_defs_inlined(mac):
    r"""A figure macro (\newcommand{\cows}{\begin{figure}\renewcommand{\impath}[1]{img/##1}
    ...\end{figure}}) defines helpers that live only inside its environment: expand them in
    place so the macro is plain text normalize can expand. Only argument-less macros
    wrapped in one environment; anything else is returned unchanged."""
    import dataclasses  # noqa: PLC0415
    body = mac.body.strip()
    if mac.nargs or not LOCAL_DEFINING.search(body) or not re.match(r"\\begin\s*\{", body) \
            or not re.search(r"\\end\s*\{[^{}]*\}$", body):
        return mac
    text = re.sub(r"\\renewcommand(?![A-Za-z])", r"\\newcommand", body.replace("##", "#"))
    local, _skipped, spans = collect_macros(text)
    if not local:
        return mac
    for start, end in sorted(spans, reverse=True):
        text = text[:start] + text[end:]
    text = expand_macros(text, local)
    if LOCAL_DEFINING.search(text):
        return mac
    return dataclasses.replace(mac, body=text)


_TOGGLE_RE = re.compile(r"\\(newtoggle|toggletrue|togglefalse|settoggle|iftoggle|nottoggle)\s*\{([^{}]*)\}")


def _brace_arg(text: str, i: int) -> tuple[str, int] | None:
    """The balanced {..} argument starting at or after i (whitespace skipped): (content, end)."""
    while i < len(text) and text[i] in " \t\n":
        i += 1
    if i >= len(text) or text[i] != "{":
        return None
    depth = 0
    for j in range(i, len(text)):
        if text[j] == "{" and (j == 0 or text[j - 1] != "\\"):
            depth += 1
        elif text[j] == "}" and text[j - 1] != "\\":
            depth -= 1
            if depth == 0:
                return text[i + 1:j], j + 1
    return None


def resolve_toggles(text: str, known: dict[str, bool] | None = None, drops: list | None = None) -> str:
    """etoolbox toggles: \\iftoggle{x}{A}{B} -> the branch the toggle selects at that point
    (\\newtoggle starts false; \\toggletrue / \\togglefalse / \\settoggle{x}{true} set it). The
    declarations are dropped. Toggles whose state cannot be read are left alone, except those in `known`
    ({name: value at \\begin{document}}, verified by the digest: src/conditionals.py): a toggle the text
    never declares (a local .sty does) takes that value, and the text's own settings still win from the
    place they stand. `drops` receives the branch that is not typeset (known toggles only)."""
    if "toggle" not in text:
        return text
    known = known or {}
    state: dict[str, bool] = {}
    out, pos = [], 0
    for m in _TOGGLE_RE.finditer(text):
        if m.start() < pos:
            continue
        cmd, name = m.group(1), m.group(2).strip()
        end, repl = m.end(), None
        if cmd == "newtoggle":
            state[name], repl = False, ""
        elif cmd in ("toggletrue", "togglefalse"):
            state[name], repl = cmd == "toggletrue", ""
        elif cmd == "settoggle":
            a = _brace_arg(text, end)
            if a and a[0].strip() in ("true", "false"):
                state[name], repl, end = a[0].strip() == "true", "", a[1]
        elif name in state or name in known:
            a = _brace_arg(text, end)
            b = a and _brace_arg(text, a[1])
            if a and b:
                value = state[name] if name in state else known[name]
                pick = value if cmd == "iftoggle" else not value
                repl, end = (a[0] if pick else b[0]), b[1]
                if name not in state and drops is not None and (b[0] if pick else a[0]).strip():
                    drops.append({"what": "dead-code", "text": tex_text(b[0] if pick else a[0]),
                                  "reason": f"toggle {name} is {'true' if value else 'false'} at \\begin{{document}}: "
                                            f"the other branch is not typeset"})
        if repl is None:
            continue
        out.append(text[pos:m.start()])
        out.append(repl)
        pos = end
    out.append(text[pos:])
    return "".join(out)


# ---- e-mail addresses as printed (front check and CHK-01 share this reading) ----
_EMAIL_NAME = r"[A-Za-z0-9._%+-]+"
_EMAIL_DOMAIN = r"[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+"
_EMAIL_RE = re.compile(_EMAIL_NAME + "@" + _EMAIL_DOMAIN)
# "\{edwardhu, yeshe\}@microsoft.com" prints one address per name: edwardhu@microsoft.com, yeshe@microsoft.com
_EMAIL_GROUP_RE = re.compile(r"\x01([^\x01\x02@]+)\x02\s*@\s*(" + _EMAIL_DOMAIN + ")")


def _email_plain(latex: str) -> str:
    """The source with e-mail markup dropped; a printed brace (\\{ \\} or \\textbraceleft/right)
    becomes \\x01 / \\x02. A bare brace only groups, so it prints nothing."""
    t = re.sub(r"(?<!\\)%[^\n]*", " ", latex or "")                    # comments
    t = re.sub(r"\\textbraceleft\b\s*(?:\{\})?|\\\{", "\x01", t)
    t = re.sub(r"\\textbraceright\b\s*(?:\{\})?|\\\}", "\x02", t)
    t = re.sub(r"\\([_%&#$~])", r"\1", t)                              # \\_ prints _
    t = re.sub(r"\\\\(?:\[[^\]]*\])?|\\[A-Za-z]+\*?|~", " ", t)   # line breaks, commands, ties
    return re.sub(r"[{}$]", "", t)                                      # grouping prints nothing


def grouped_emails(latex: str) -> list[str]:
    """Addresses printed by a grouped list ({a, b}@x.org gives a@x.org, b@x.org), in order, lower case."""
    out = []
    for m in _EMAIL_GROUP_RE.finditer(_email_plain(latex)):
        for name in re.split(r"[\s,;]+", m.group(1).strip()):
            if re.fullmatch(_EMAIL_NAME, name):
                out.append(f"{name}@{m.group(2)}".casefold())
    return out


def printed_emails(latex: str) -> set[str]:
    """Every e-mail address the source prints, grouped lists expanded (lower case)."""
    return {m.group(0).casefold() for m in _EMAIL_RE.finditer(_email_plain(latex))} | set(grouped_emails(latex))
