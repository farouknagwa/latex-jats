"""The name `\\autoref` prints before a reference number ("Table 5", "Section 3.1", "Appendix A").

hyperref prints `\\<counter>autorefname` + a no-break space + the number. The defaults are
hyperref's English ones (note the lower-case "section"); a paper may redefine any of them
(`\\def\\sectionautorefname{Section}`, `\\renewcommand{\\figureautorefname}{Fig.}`), and the
last definition in the source wins. `autoref_names(tex)` reads both; `autoref_name(...)`
picks the name for one label target of the walker.

Theorem-like statements are not handled here: their printed name comes from 03_latex_digest
(`printed_name`) and is stored on the label as "name".
"""

from __future__ import annotations

import re

from src.texutil import read_arg

# hyperref.sty, \HyLang@english
HYPERREF_DEFAULTS = {
    "figure": "Figure", "table": "Table", "part": "Part", "appendix": "Appendix", "equation": "Equation",
    "Item": "item", "item": "item", "chapter": "chapter", "section": "section", "subsection": "subsection",
    "subsubsection": "subsubsection", "paragraph": "paragraph", "subparagraph": "subparagraph",
    "footnote": "footnote", "FancyVerbLine": "line", "theorem": "Theorem", "page": "page",
}

# \def\Xautorefname, \gdef, \(re)newcommand(*){\Xautorefname}, \providecommand, with or without braces
_DEF_RE = re.compile(
    r"\\(?:[gex]?def|(?:re)?newcommand\*?|providecommand\*?)\s*\{?\s*\\([A-Za-z]+)autorefname(?![A-Za-z])\s*\}?")

_SEC_LEVELS = {1: "section", 2: "subsection", 3: "subsubsection", 4: "paragraph", 5: "subparagraph"}


def _plain(value: str) -> str:
    """The printed text of a short name such as `Sec.`, `\\S`, `{Appendix}` or `Fig.~`."""
    from src.bibtex import latex_to_text  # noqa: PLC0415 - keeps import time low for callers
    s = value.replace("\\S", "§").replace("\\textsection", "§")
    s = latex_to_text(s)
    s = s.replace("~", " ").replace("\\,", " ").replace("\\ ", " ")
    s = re.sub(r"\\[A-Za-z]+\s*", "", s)  # font switches (\textbf is gone with its braces below)
    s = s.replace("{", "").replace("}", "")
    return re.sub(r"\s+", " ", s).strip()


def autoref_names(tex: str) -> dict[str, str]:
    """{counter: printed name} — hyperref's defaults overridden by the source's definitions."""
    names = dict(HYPERREF_DEFAULTS)
    for m in _DEF_RE.finditer(tex or ""):
        if "#" in tex[m.start():m.end()]:
            continue
        value, _ = read_arg(tex, m.end())
        if value is None or "#" in value:  # a generic \csname #1autorefname\endcsname{#2} helper
            continue
        names[m.group(1)] = _plain(value)
    return names


def autoref_name(kind: str, names: dict[str, str] | None, *, level: int | None = None, role: str = "") -> str:
    """Name \\autoref prints for a target of walker kind `kind` ('' when hyperref prints none)."""
    names = names if names is not None else HYPERREF_DEFAULTS
    if kind == "fig":
        counter = "figure"
    elif kind == "table":
        counter = "table"
    elif kind == "disp-formula":
        counter = "equation"
    elif kind == "fn":
        counter = "footnote"
    elif kind == "sec":
        # hyperref's \appendix switches the top-level heading's name to \appendixautorefname
        counter = "appendix" if role == "appendix" and (level or 1) == 1 else _SEC_LEVELS.get(level or 1, "section")
    else:
        return ""
    return names.get(counter, HYPERREF_DEFAULTS.get(counter, ""))
