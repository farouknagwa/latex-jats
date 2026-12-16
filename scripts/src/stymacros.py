"""Simple macros defined only in a loaded local .sty file.

Never inlines a style file. Reads the same load order citestyle.py uses,
keeps only simple, used, non-structural definitions, and expands them
deterministically. No model, no file writes.
"""

from __future__ import annotations

import re
from pathlib import Path

from src.citestyle import _find_local_file
from src.texutil import (
    CITE_COMMANDS, FRONT_COMMANDS, HEADING_COMMANDS, LOCAL_DEFINING, Macro,
    REF_COMMANDS, collect_macros, expand_macros, read_arg, split_document, strip_comments,
)

PKG_RE = re.compile(r"\\(?:usepackage|RequirePackage)(?![A-Za-z])")
CS_RE = re.compile(r"\\([A-Za-z@]+)")
HASH_RE = re.compile(r"#(\d+)")
RENEW_RE = re.compile(r"\\(?:renewcommand|let)\s*\\([A-Za-z@]+)|\\(?:re)?newcommand\s*\{\\([A-Za-z@]+)\}")
DEF_NAME_RE = re.compile(r"\\(?:g|e|x)?def\s*\\([A-Za-z@]+)")
ONEDOT_ROBUST = re.sub(r"\s+", "", r"\DeclareRobustCommand\onedot{\futurelet\@let@token\@onedot}")
ONEDOT_INNER = re.sub(r"\s+", "", r"\def\@onedot{\ifx\@let@token.\else.\null\fi\xspace}")
ONEDOT_RE = re.compile(r"\\onedot(?![A-Za-z@])")
ONEDOT_DOT_RE = re.compile(r"\\onedot(?![A-Za-z@])\s*\.")

CTAN_SKIP = frozenset({
    "natbib", "biblatex", "cite", "hyperref", "url", "cleveref", "varioref", "nameref",
    "amsmath", "amssymb", "amsthm", "amsfonts", "mathtools", "bm", "bbm", "dsfont", "mathrsfs",
    "stmaryrd", "upgreek", "nicefrac", "xfrac", "units", "siunitx", "cancel", "thmtools", "physics",
    "algorithm", "algorithmic", "algorithmicx", "algpseudocode", "algorithm2e", "listings", "minted",
    "verbatim", "fancyvrb", "comment",
    "graphicx", "graphics", "epsfig", "xcolor", "color", "colortbl", "float", "wrapfig", "subfig",
    "subfigure", "subcaption", "caption", "sidecap", "rotating", "placeins", "booktabs", "multirow",
    "makecell", "array", "tabularx", "tabulary", "longtable", "threeparttable", "adjustbox",
    "pdfpages", "tikz", "pgf", "pgfplots",
    "geometry", "fancyhdr", "eso-pic", "titlesec", "titletoc", "tocloft", "setspace", "multicol",
    "enumitem", "footmisc", "lineno", "microtype", "inputenc", "fontenc", "lmodern", "times",
    "mathptmx", "helvet", "courier", "babel", "csquotes", "soul", "ulem", "pifont", "xspace",
    "appendix", "authblk", "todonotes",
    "etoolbox", "xparse", "ifthen", "xifthen", "calc", "kvoptions", "xkeyval",
})

SIZE_CMDS = (
    "tiny", "scriptsize", "footnotesize", "small", "normalsize", "large", "Large", "LARGE", "huge", "Huge",
)
FONT_SWITCHES = ("rm", "it", "bf", "sc", "sf", "tt", "sl", "em")
FONT_CMDS = (
    "textrm", "textit", "textbf", "textsc", "textsf", "texttt", "textsl", "emph",
    "mathrm", "mathit", "mathbf", "mathsf", "mathtt", "mathcal", "mathfrak",
)
NAME_DENY = frozenset({
    *HEADING_COMMANDS, *CITE_COMMANDS, *REF_COMMANDS, *FRONT_COMMANDS, *SIZE_CMDS, *FONT_SWITCHES, *FONT_CMDS,
    "maketitle", "footnote", "footnotetext", "footnotemark", "footnoterule", "caption", "appendix",
    "abstract", "and", "And", "AND", "item", "label", "newblock", "href", "url", "bibliography",
    "bibliographystyle", "today", "addr", "name", "email", "editor", "acks", "keywords",
})
ALLOWED_KINDS = {
    "newcommand", "providecommand", "DeclareRobustCommand", "DeclareMathOperator", "def", "gdef",
}
BODY_FORBIDDEN = re.compile(
    r"\\("
    r"vskip|hskip|vspace|hspace|addvspace|par|newline|linebreak|pagebreak|newpage|clearpage|"
    r"hfill|vfill|hfil|hss|kern|penalty|noindent|indent|centering|raggedright|raggedleft|"
    r"baselineskip|setlength|addtolength|fontsize|selectfont|"
    + "|".join(SIZE_CMDS + FONT_SWITCHES)
    + r"|thispagestyle|pagestyle|markboth|markright|global|relax|"
    r"if[A-Za-z@]*|else|fi|futurelet|expandafter|csname|unskip|nobreak|"
    r"hbox|vbox|makebox|parbox|rule|strut|hrule|vrule|begin|end|item|"
    r"setcounter|addtocounter|stepcounter|refstepcounter"
    r")(?![A-Za-z@])|\\\\"
)

MAX_DEPTH = 5


def loaded_local_styles(flat: str, files_dir: Path | None) -> list[tuple[Path, str]]:
    """Local .sty files loaded by the paper, in load order (not .cls, not CTAN copies)."""
    preamble, _, _ = split_document(flat)
    out: list[tuple[Path, str]] = []
    seen: set[Path] = set()

    def scan(text: str, depth: int) -> None:
        if depth > MAX_DEPTH:
            return
        for m in PKG_RE.finditer(text):
            i = m.end()
            _opt, i = read_arg(text, i, optional=True)
            pkgs_arg, i = read_arg(text, i)
            if not pkgs_arg:
                continue
            for pkg in (p.strip() for p in pkgs_arg.split(",") if p.strip()):
                if pkg.lower() in CTAN_SKIP:
                    continue
                path = _find_local_file(files_dir, pkg, ".sty")
                if path is None:
                    continue
                resolved = path.resolve()
                if resolved in seen:
                    continue
                seen.add(resolved)
                try:
                    raw = path.read_text(encoding="utf-8", errors="replace")
                except OSError:
                    continue
                sty = strip_comments(raw)
                out.append((path, sty))
                scan(sty, depth + 1)

    scan(strip_comments(preamble), 0)
    return out


def _kind(source: str) -> str:
    m = re.match(r"\\([A-Za-z]+)", source.lstrip())
    return m.group(1) if m else ""


def _line_of(text: str, snippet: str) -> int:
    i = text.find(snippet)
    return text[:i].count("\n") + 1 if i >= 0 else 0


def _onedot_fingerprint(sty_text: str) -> bool:
    compact = re.sub(r"\s+", "", sty_text)
    return ONEDOT_ROBUST in compact and ONEDOT_INNER in compact


def _tex_defined_names(flat: str) -> set[str]:
    macros, skipped, _ = collect_macros(flat)
    names = set(macros)
    for s in skipped:
        m = re.search(r"\\([A-Za-z@]+)", s)
        if m:
            names.add(m.group(1))
    for m in RENEW_RE.finditer(flat):
        names.add(m.group(1) or m.group(2))
    for m in DEF_NAME_RE.finditer(flat):
        names.add(m.group(1))
    return {n for n in names if n}


def _name_denied(name: str) -> str | None:
    if "@" in name:
        return "name contains @"
    if name in NAME_DENY:
        return "structural/front/cite/ref/font name"
    from src import facts  # the model's verified citation / reference / front commands (none without facts.json)
    if name in facts.known_names("citation", "reference", "front"):
        return "structural/front/cite/ref/font name (model role)"
    if name.startswith("the"):
        return "counter printer"
    if name.endswith("name"):
        return "name command"
    return None


def _body_reason(body: str, nargs: int) -> str | None:
    if "@" in body:
        return "body contains @"
    if LOCAL_DEFINING.search(body):
        return "body defines commands"
    for n in HASH_RE.findall(body):
        if int(n) > nargs:
            return f"#{n} exceeds nargs"
    if BODY_FORBIDDEN.search(body):
        return "layout or control primitive in body"
    return None


def resolve_onedot(text: str) -> str:
    """CVPR \\onedot: a following '.' stays one dot; otherwise insert '.' and keep the space."""
    if "\\onedot" not in text:
        return text
    text = ONEDOT_DOT_RE.sub(".", text)
    return ONEDOT_RE.sub(".", text)


def apply_sty_macros(text: str, accepted: dict[str, Macro]) -> str:
    if not accepted and "\\onedot" not in (text or ""):
        return text
    if accepted:
        text = expand_macros(text, accepted)
    return resolve_onedot(text)


def sty_macros(flat: str, files_dir: Path | None) -> tuple[dict[str, Macro], dict]:
    """Accepted simple macros from loaded local .sty files, plus a report of used names."""
    styles = loaded_local_styles(flat, files_dir)
    _, body, _ = split_document(flat)
    tex_names = _tex_defined_names(flat)
    by_name: dict[str, list[tuple[Macro, str, int, str]]] = {}
    onedot_ok = False
    style_names: list[str] = []

    for path, sty in styles:
        rel = path.name
        style_names.append(rel)
        if _onedot_fingerprint(sty):
            onedot_ok = True
        macros, skipped, _ = collect_macros(sty)
        for name, mac in macros.items():
            by_name.setdefault(name, []).append((mac, rel, _line_of(sty, mac.source), _kind(mac.source)))
        for s in skipped:
            pass

    accepted: dict[str, Macro] = {}
    used_entries: list[dict] = []
    unused_count = 0
    reasons: dict[str, tuple[str, dict]] = {}  # name -> (status, entry)

    # first pass: local rules 1-3, 6-7
    candidates: dict[str, tuple[Macro, str, int, str]] = {}
    for name, defs in by_name.items():
        bodies = {d[0].body for d in defs}
        first = defs[0]
        mac, rel, line, kind = first
        entry = {"name": name, "file": rel, "line": line, "kind": kind, "status": "rejected", "reason": ""}
        if len(bodies) > 1:
            files = ", ".join(sorted({d[1] for d in defs}))
            entry["reason"] = f"conflicting definitions in {files}"
            reasons[name] = ("rejected", entry)
            continue
        deny = _name_denied(name)
        if deny:
            entry["reason"] = deny
            reasons[name] = ("rejected", entry)
            continue
        if kind not in ALLOWED_KINDS or (kind in ("def", "gdef") and mac.nargs):
            entry["reason"] = f"kind {kind or 'unknown'} not accepted"
            reasons[name] = ("rejected", entry)
            continue
        body_r = _body_reason(mac.body, mac.nargs)
        if body_r:
            entry["reason"] = body_r
            reasons[name] = ("rejected", entry)
            continue
        if name in tex_names:
            entry["reason"] = "defined in the paper's .tex"
            reasons[name] = ("rejected", entry)
            continue
        if name == "onedot":
            continue  # only the fingerprinted idiom is accepted, never as a Macro
        candidates[name] = first

    sty_pool = set(by_name)

    def used_in(text: str, name: str) -> bool:
        return bool(re.search(r"\\" + re.escape(name) + r"(?![A-Za-z@])", text))

    # rule 4: transitive sty CS must themselves be acceptable (or onedot)
    changed = True
    while changed:
        changed = False
        for name in list(candidates):
            mac, rel, line, kind = candidates[name]
            bad = None
            for cs in CS_RE.findall(mac.body):
                if cs == name or cs not in sty_pool:
                    continue
                if cs == "onedot" and onedot_ok:
                    continue
                if cs not in candidates:
                    bad = f"uses rejected \\{cs}"
                    break
            if bad:
                entry = {"name": name, "file": rel, "line": line, "kind": kind, "status": "rejected", "reason": bad}
                reasons[name] = ("rejected", entry)
                del candidates[name]
                changed = True

    # rule 5: used in the body, or used by an accepted used macro
    used_names: set[str] = {n for n in candidates if used_in(body, n)}
    if onedot_ok and used_in(body, "onedot"):
        used_names.add("onedot")
    grew = True
    while grew:
        grew = False
        for name, (mac, *_rest) in candidates.items():
            if name in used_names:
                continue
            if any(used_in(candidates[u][0].body, name) for u in used_names if u in candidates):
                used_names.add(name)
                grew = True
        if onedot_ok and "onedot" not in used_names:
            if any(used_in(candidates[u][0].body, "onedot") for u in used_names if u in candidates):
                used_names.add("onedot")
                grew = True

    for name, first in candidates.items():
        mac, rel, line, kind = first
        if name not in used_names:
            unused_count += 1
            continue
        accepted[name] = mac
        entry = {"name": name, "file": rel, "line": line, "kind": kind, "status": "accepted", "reason": ""}
        reasons[name] = ("accepted", entry)

    if onedot_ok and "onedot" in used_names:
        # resolved after expand_macros; not a Macro (its body is \\futurelet)
        reasons["onedot"] = ("accepted", {
            "name": "onedot", "file": next((p.name for p, t in styles if _onedot_fingerprint(t)), ""),
            "line": 0, "kind": "DeclareRobustCommand", "status": "accepted", "reason": "fingerprinted onedot",
        })

    for name, (_status, entry) in reasons.items():
        if name in used_names or used_in(body, name):
            used_entries.append(entry)
        elif entry["status"] == "rejected" and used_in(body, name):
            used_entries.append(entry)

    # rejected used names that never entered candidates (deny/kind/body/tex/conflict)
    for name, (_status, entry) in reasons.items():
        if entry in used_entries:
            continue
        if used_in(body, name):
            used_entries.append(entry)

    report = {
        "styles": style_names,
        "unused_count": unused_count,
        "used": used_entries,
        "onedot": onedot_ok,
    }
    return accepted, report
