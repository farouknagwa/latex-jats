"""Layout-only LaTeX vocabulary and predicates shared by body.py and jats_walk.py.

Pure layout commands (spacing, page breaks, font-size switches, register settings)
print no reader-visible words: body.py drops them deterministically, and jats_walk.py
treats them as noise when attaching a float's \\label to its table or figure.
"""

from __future__ import annotations

import re

from src.texutil import read_arg, tex_words

LAYOUT = {
    "vspace", "hspace", "clearpage", "cleardoublepage", "newpage", "pagebreak", "nopagebreak",
    "noindent", "indent", "centering", "raggedright", "raggedleft", "medskip", "bigskip",
    "smallskip", "sloppy", "fussy", "par", "linebreak", "nolinebreak", "newline", "makeatletter",
    "makeatother", "setcounter", "addtocounter", "addcontentsline", "phantomsection", "protect",
    "small", "large", "Large", "LARGE", "huge", "Huge", "normalsize", "footnotesize",
    "scriptsize", "tiny", "bfseries", "itshape", "rmfamily", "sffamily", "ttfamily", "upshape",
    "mdseries", "normalfont", "selectfont", "thispagestyle", "pagestyle", "null", "hfill", "vfill",
    "hfil", "vfil", "FloatBarrier", "balance", "enlargethispage", "allowbreak", "maketitle",
    "tableofcontents", "listoffigures", "listoftables", "relax", "strut", "displaystyle",
    "baselineskip", "parindent", "parskip", "onecolumn", "twocolumn", "frenchspacing",
    "captionsetup", "titlespacing", "titleformat", "restoregeometry", "newgeometry",
    "label", "nocite", "hline", "smallbreak", "medbreak", "bigbreak", "vskip", "hskip",
    "kern", "ignorespaces", "unskip", "nobreak", "goodbreak", "filbreak", "@starttoc",
    "appendix", "bibliographystyle", "bibliography", "printbibliography", "addbibresource",
    "cmidrule", "specialrule", "toprule", "midrule", "bottomrule", "cline", "addlinespace", "boldmath",
    "unboldmath", "arrayrulecolor", "rowcolor", "cellcolor", "columncolor", "rule", "linewidth", "frontmatter", "mainmatter", "backmatter", "normalcolor",
    # spacing, grouping and length setting (they print nothing a reader reads)
    *{"quad", "qquad", "enspace", "enskip", "thinspace", "negthinspace", "medspace", "negmedspace", "thickspace",
      "negthickspace", "hspace", "vspace", "hfill", "hfil", "hss", "vss", "begingroup", "endgroup", "bgroup", "egroup",
      "setlength", "addtolength", "newlength", "settowidth", "settoheight", "eject", "arraybackslash", "protected",
      "fontsize", "color", "linespread", "raggedbottom", "flushbottom", "offinterlineskip", "tabcolsep", "arraystretch",
      "extracolsep", "textwidth", "textheight", "columnsep", "hbadness", "vbadness", "hfuzz", "vfuzz", "tolerance",
      "pretolerance", "emergencystretch", "renewcommand"},
}
# Commands that print a generated list (the digest's non_heading_commands reason generated_list, verified by
# src/digest_forms.generated_list_commands). Like \tableofcontents in LAYOUT they print no words of the paper.
# One registry per process, set by the stage at its start (digest_forms.register_for_paper).
_GENERATED_LISTS: frozenset[str] = frozenset()


def set_generated_list_commands(names) -> None:
    global _GENERATED_LISTS
    _GENERATED_LISTS = frozenset(n for n in (names or ()) if isinstance(n, str) and n and n not in ("begin", "end"))


def is_layout_name(name: str) -> bool:
    return name in LAYOUT or name in _GENERATED_LISTS


# The commands every LaTeX document knows that print a generated list. The digest's rows and the model's verified
# `generated_list` rows (src/facts.py) add the paper's own (\printmylist); these only start the search.
STATIC_GENERATED = ("tableofcontents", "listoffigures", "listoftables", "listofalgorithms", "lstlistoflistings",
                    "printindex", "printglossary", "printglossaries", "printnomenclature", "printacronyms")


def strip_generated_list_args(text: str) -> str:
    r"""`text` with the arguments written right after a generated-list call removed (`\listof{suppfigure}{List of
    Supplementary Figures}`: the float's name and the list's title; `\tableofcontents[depth]`). The command prints the
    list, so these words are not text the XML should hold, as the list's own words are not (src/pdf_words.py). Only
    groups that follow the command on its own line count: a `{...}` after a line break is text. The same string when the
    text calls no generated list with arguments."""
    names = tuple(dict.fromkeys(STATIC_GENERATED + tuple(sorted(_GENERATED_LISTS))))
    if not text or not names:
        return text
    pat = re.compile(r"\\(?:" + "|".join(re.escape(n) for n in names) + r")\*?(?![A-Za-z@])")
    out, pos = [], 0
    for m in pat.finditer(text):
        if m.start() < pos:
            continue
        j = m.end()
        for _ in range(4):
            k = j
            while k < len(text) and text[k] in " \t":
                k += 1
            if k >= len(text) or text[k] not in "[{":
                break
            arg, e = read_arg(text, k, optional=text[k] == "[")
            if arg is None:
                break
            j = e
        if j > m.end():
            out.append(text[pos:m.end()])
            pos = j
    if not out:
        return text
    out.append(text[pos:])
    return "".join(out)


def generated_list_calls(text: str) -> list[str]:
    """The generated-list commands the source calls (static names plus the registered ones), in order of first
    use. The PDF prints each list (a contents page, a list of figures, an index); the source holds only the
    call, so its words are not in the XML and are not missing from it either (src/pdf_words.py)."""
    names = tuple(dict.fromkeys(STATIC_GENERATED + tuple(sorted(_GENERATED_LISTS))))
    found = []
    for m in re.finditer(r"\\([A-Za-z@]+)\*?(?![A-Za-z@])", text or ""):
        if m.group(1) in names and m.group(1) not in found:
            found.append(m.group(1))
    return found


# commands whose arguments are lengths, names of lengths or colours, never text: dropped with them
LAYOUT_ARGS = {"setlength": 2, "addtolength": 2, "newlength": 1, "settowidth": 1, "settoheight": 1, "fontsize": 2,
               "color": 1, "hspace": 1, "vspace": 1, "linespread": 1}
# \hbadness=10000, \tabcolsep=3pt, \arraystretch 1.2: a TeX register assignment
REGISTER_RE = re.compile(r"\\([A-Za-z@]+)\s*(=?)\s*-?\s*(?:\d+(?:\.\d*)?|\.\d+)\s*(?:(?:pt|em|ex|cm|mm|in|bp|sp|pc|dd|cc|mu)(?![A-Za-z]))?"
                         r"|\\([A-Za-z@]+)\s*(=)\s*\\[A-Za-z@]+")
SPACING_SYMBOL_RE = re.compile(r"\\[,;:!> ]|~")


def strip_layout_args(text: str) -> str:
    """Remove the arguments of length/colour setting commands (\\setlength{\\tabcolsep}{3pt}) and
    TeX register assignments (\\hbadness=10000): neither holds reader text."""
    # without "=" only a known layout register (\tabcolsep 3pt): \foo 3 may be a macro and its argument
    text = REGISTER_RE.sub(lambda m: " \\relax " if (m.group(2) or m.group(4) or m.group(1) in LAYOUT) else m.group(0), text)
    out, i = [], 0
    for m in re.finditer(r"\\([A-Za-z@]+)\*?(?![A-Za-z@])", text):
        if m.start() < i or m.group(1) not in LAYOUT_ARGS:
            continue
        j = m.end()
        opt, k = read_arg(text, j, optional=True)
        if opt is not None:
            j = k
        for _ in range(LAYOUT_ARGS[m.group(1)]):
            arg, k = read_arg(text, j)
            if arg is None:
                break
            j = k
        out.append(text[i:m.end()])
        i = j
    return "".join(out) + text[i:]


def layout_only(text: str) -> bool:
    """Pure layout: only layout/spacing/grouping commands (\\quad, \\;, \\begingroup, \\setlength{..}{..},
    \\hbadness=10000, ...) and no reader words."""
    if tex_words(text):
        return False
    rest = strip_layout_args(text)
    names = re.findall(r"\\([A-Za-z@]+)\*?", rest)
    if any(not is_layout_name(n) for n in names):
        return False
    return bool(names) or bool(SPACING_SYMBOL_RE.search(rest))


# Hand-typed panel markers in a minipage/parbox: '(a)' or 'a)'. Shared by the walker
# (on inlines() HTML, tags NOT stripped) and CHK-04 (on panel_plain TeX).
PANEL_MARK_RE = re.compile(r"^\(\s*[A-Za-z]\s*\)$|^[A-Za-z]\)$")
_FONT_WRAP = {"textbf", "emph", "textit"}
_CMD_EAT_ARG = {"label", "nocite"}


def is_panel_marker(text: str) -> bool:
    """True when `text` is a panel marker. Does not strip tags: '<bold>(a)</bold>' is False."""
    return bool(PANEL_MARK_RE.fullmatch(text or ""))


def canonical_panel(text: str) -> str:
    """Drop inner whitespace: '( a )' -> '(a)', 'a )' -> 'a)'."""
    return re.sub(r"\s+", "", text or "")


def _drop_cmd_with_arg(text: str, names: set[str]) -> str:
    """Remove \\name{arg} (command plus its brace group) via read_arg."""
    out, i = [], 0
    for m in re.finditer(r"\\([A-Za-z@]+)\*?(?![A-Za-z@])", text):
        if m.start() < i or m.group(1) not in names:
            continue
        arg, k = read_arg(text, m.end())
        if arg is None:
            continue
        out.append(text[i:m.start()])
        i = k
    return "".join(out) + text[i:]


def _drop_layout_names(text: str) -> str:
    """Drop \\name whose name is in LAYOUT, leaving any leftover arguments as-is."""
    out, i = [], 0
    for m in re.finditer(r"\\([A-Za-z@]+)\*?(?![A-Za-z@])", text):
        if m.start() < i:
            continue
        if is_layout_name(m.group(1)):
            out.append(text[i:m.start()])
            i = m.end()
    return "".join(out) + text[i:]


def _unwrap_one_font(text: str) -> str:
    s = text.strip()
    m = re.match(r"\\(textbf|emph|textit)\*?\s*", s)
    if not m or m.group(1) not in _FONT_WRAP:
        return s
    arg, end = read_arg(s, m.end())
    if arg is None or s[end:].strip():
        return s
    return arg


def panel_plain(tex: str) -> str:
    """Source-side only: layout-strip a minipage/parbox body to a candidate panel marker.

    Order: whole \\label{..}/\\nocite{..} via read_arg, then strip_layout_args, then LAYOUT
    names, then \\\\ / spacing symbols, then one font wrapper, then whitespace.
    """
    s = tex or ""
    s = _drop_cmd_with_arg(s, _CMD_EAT_ARG)
    s = strip_layout_args(s)
    s = _drop_layout_names(s)
    s = re.sub(r"\\\\", " ", s)
    s = SPACING_SYMBOL_RE.sub(" ", s)
    s = _unwrap_one_font(s)
    return " ".join(s.split())
