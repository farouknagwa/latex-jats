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


def source_autoref_names(tex: str) -> dict[str, tuple[str, list[str]]]:
    """{counter: (printed name, [verbatim definition sites])} for what the source itself defines (the last
    definition wins); nothing from hyperref's defaults."""
    out: dict[str, tuple[str, list[str]]] = {}
    for m in _DEF_RE.finditer(tex or ""):
        if "#" in tex[m.start():m.end()]:
            continue
        value, end = read_arg(tex, m.end())
        if value is None or "#" in value:  # a generic \csname #1autorefname\endcsname{#2} helper
            continue
        sites = (out.get(m.group(1)) or ("", []))[1] + [tex[m.start():end]]
        out[m.group(1)] = (_plain(value), sites)
    return out


def static_autoref_names(tex: str) -> dict[str, str]:
    """{counter: printed name}: hyperref's defaults overridden by the source's definitions (no model row)."""
    names = dict(HYPERREF_DEFAULTS)
    for counter, (value, _sites) in source_autoref_names(tex).items():
        names[counter] = value
    return names


def autoref_names(tex: str) -> dict[str, str]:
    """{counter: printed name}: hyperref's defaults overridden by the source's definitions and refined by the
    verified `ref_names` rows of 03_latex_digest/style.json (src/style.py; none: exactly the static answer)."""
    from src import style  # noqa: PLC0415
    return style.merge_autoref(static_autoref_names(tex))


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


# cleveref.sty, English: (singular, plural) for \cref; only equation and figure are abbreviated,
# and `noabbrev` spells them out. \Cref capitalises the first letter; the package option
# `capitalise` makes \cref do the same. \crefname / \Crefname{type}{singular}{plural} override.
CLEVEREF_DEFAULTS = {
    "equation": ("eq.", "eqs."), "figure": ("fig.", "figs."), "table": ("table", "tables"),
    "page": ("page", "pages"), "part": ("part", "parts"), "chapter": ("chapter", "chapters"),
    "section": ("section", "sections"), "appendix": ("appendix", "appendices"),
    "enumi": ("item", "items"), "footnote": ("footnote", "footnotes"), "theorem": ("theorem", "theorems"),
    "lemma": ("lemma", "lemmas"), "corollary": ("corollary", "corollaries"),
    "proposition": ("proposition", "propositions"), "definition": ("definition", "definitions"),
    "result": ("result", "results"), "example": ("example", "examples"), "remark": ("remark", "remarks"),
    "note": ("note", "notes"), "algorithm": ("algorithm", "algorithms"), "listing": ("listing", "listings"),
    "line": ("line", "lines"),
}
CLEVEREF_NOABBREV = {"equation": ("equation", "equations"), "figure": ("figure", "figures")}
_CREFNAME_RE = re.compile(r"\\(c|C)refname\s*\{([^{}]+)\}")
_CLEVEREF_PKG_RE = re.compile(r"\\usepackage\s*\[([^\]]*)\]\s*\{[^{}]*\bcleveref\b[^{}]*\}")


def _upper_first(s: str) -> str:
    return s[:1].upper() + s[1:]


def _lower_first(s: str) -> str:
    return s[:1].lower() + s[1:]


def source_crefnames(tex: str) -> tuple[dict[str, tuple[str, str]], dict[str, tuple[str, str]]]:
    """({counter: (singular, plural)} of \\crefname, the same of \\Crefname) as the source defines them."""
    lower: dict[str, tuple[str, str]] = {}
    upper: dict[str, tuple[str, str]] = {}
    for m in _CREFNAME_RE.finditer(tex or ""):
        sing, j = read_arg(tex, m.end())
        plur, _ = read_arg(tex, j) if sing is not None else (None, j)
        if sing is None or plur is None or "#" in sing + plur:
            continue
        (upper if m.group(1) == "C" else lower)[m.group(2).strip()] = (_plain(sing), _plain(plur))
    return lower, upper


def crefname_site(tex: str, counter: str) -> str:
    """The last verbatim \\crefname / \\Crefname line of this counter ('' when none)."""
    site = ""
    for m in _CREFNAME_RE.finditer(tex or ""):
        if m.group(2).strip() != counter:
            continue
        sing, j = read_arg(tex, m.end())
        plur, end = read_arg(tex, j) if sing is not None else (None, j)
        if sing is not None and plur is not None:
            site = tex[m.start():end]
    return site


def static_cleveref_names(tex: str) -> dict[str, dict[str, tuple[str, str]]]:
    """{counter: {"cref": (singular, plural), "Cref": (Singular, Plural)}} as cleveref prints them
    for this source: its defaults, the package options and the source's \\crefname / \\Crefname (no model row)."""
    opts = {o.strip() for m in _CLEVEREF_PKG_RE.finditer(tex or "") for o in m.group(1).split(",")}
    capitalise = bool(opts & {"capitalise", "capitalize"})
    base = dict(CLEVEREF_DEFAULTS, **(CLEVEREF_NOABBREV if "noabbrev" in opts else {}))
    lower, upper = source_crefnames(tex)
    out = {}
    for counter in set(base) | set(lower) | set(upper):
        if counter in lower:
            low = lower[counter]
        elif counter in upper:
            low = tuple(_lower_first(x) for x in upper[counter])
        else:
            low = base[counter]
        up = upper.get(counter) or tuple(_upper_first(x) for x in low)
        out[counter] = {"cref": up if capitalise else low, "Cref": up}
    return out


def cleveref_names(tex: str) -> dict[str, dict[str, tuple[str, str]]]:
    """static_cleveref_names refined by the verified `ref_names` rows of style.json (src/style.py; none: the static answer)."""
    from src import style  # noqa: PLC0415
    return style.merge_cleveref(static_cleveref_names(tex))


def cref_counter(kind: str, names: dict | None, *, level: int | None = None, role: str = "", name: str = "") -> str:
    """The cleveref type of a label target of walker kind `kind` ('' when unknown)."""
    if kind == "statement":
        return (name or "").strip().lower()
    if kind == "sec":
        if role == "appendix":
            return "appendix"
        counter = _SEC_LEVELS.get(level or 1, "section")
        return counter if counter in (names or {}) else "section"  # cleveref names subsections "section"
    return {"fig": "figure", "table": "table", "disp-formula": "equation", "fn": "footnote"}.get(kind, "")


def cref_forms(counter: str, names: dict | None, name: str = "") -> dict[str, tuple[str, str]]:
    """{"cref": (s, p), "Cref": (S, P)} for a counter; a theorem-like counter cleveref was not told
    about is named after its printed name (Theorem -> theorem / theorems). {} when unknown."""
    names = names if names is not None else cleveref_names("")
    if counter in names:
        return names[counter]
    if name:
        return {"cref": (name.lower(), name.lower() + "s"), "Cref": (name, name + "s")}
    return {}
