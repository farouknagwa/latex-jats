"""Citation style detection and formatting (single source of truth).

Reads the paper's preamble and any local .sty/.cls files it actually loads in load
order, together with the bibliography's \\bibitem labels, and decides:
  - mode: "numeric" | "authoryear" | "super" | "alpha" | "unknown"
  - brackets and separators: open, close, sep, aysep, yysep

Used by:
  - references.py   (writes cite_style and per-ref num / author_label / year_label / label)
  - normalize.py    (formats \\cite / \\citep / \\citet / \\citealp / ... around CITE tokens)
  - jats_walk.py    (renders each CITE token's <xref ref-type="bibr"> by its form)
  - links.py        (links hand-typed [n] only in numeric/super mode)
  - assemble.py     (formats [[ref:KEY]] inside bibliography entries)
  - fidelity.py     (verifies citation style against the PDF and XML)
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import re

from src.bibtex import latex_to_text
from src.texutil import find_bibliography, read_arg, split_document, strip_comments

PAREN_CMDS = {"cite", "citep", "Cite", "Citep", "parencite", "autocite", "shortcite", "smartcite", "cites", "footcite"}
TEXT_CMDS = {"citet", "Citet", "textcite", "newcite", "citeN", "citeA"}
BARE_CMDS = {"citealp", "Citealp"}
BARE_NO_COMMA_CMDS = {"citealt", "Citealt"}
AUTHOR_CMDS = {"citeauthor", "Citeauthor"}
YEAR_CMDS = {"citeyear"}
YEAR_PAR_CMDS = {"citeyearpar"}
NUM_CMDS = {"citenum"}
SUPER_CMDS = {"supercite"}

NUMERIC_BST = {
    "plain", "unsrt", "abbrv", "ieeetr", "ieeetran", "acm", "siam",
    "apsrev", "apsrev4-1", "apsrev4-2", "elsarticle-num", "spmpsci",
    "naturemag", "vancouver", "habbrv", "hplain", "hunsrt",
}
# numeric styles that still sort the .bib by author (plain.bst), not citation order
SORTED_NUMERIC_BST = {"plain", "abbrv", "acm", "siam", "habbrv", "hplain"}
ALPHA_BST = {"alpha", "amsalpha", "halpha", "wmaainf"}
AUTHORYEAR_BST = {
    "apalike", "chicago", "astron", "authordate1", "authordate2", "authordate3", "authordate4",
    "harvard", "kluwer", "dcu", "agsm", "jmr", "jphysicsb", "named", "newapa", "acmsiggraph",
}
# How BibTeX orders the entries of a .bib (review 5.5): sorted styles by author, year, title (alpha: by
# its label first); citation-order styles as cited. A style in neither set keeps the old rule.
SORTED_BST = {
    "plain", "abbrv", "acm", "siam", "amsplain", "plainnat", "abbrvnat", "hplain", "habbrv",
    "apalike", "chicago", "astron", "named", "agsm", "dcu", "kluwer", "jmr", "newapa", "harvard",
    "authordate1", "authordate2", "authordate3", "authordate4", "jphysicsb", "acmsiggraph",
}
CITATION_ORDER_BST = {
    "unsrt", "unsrtnat", "ieeetr", "ieeetran", "hunsrt", "apsrev", "apsrev4-1", "apsrev4-2",
    "naturemag", "nature", "vancouver", "elsarticle-num", "elsarticle-num-names",
}
ABBREVIATED_BST = {"abbrv", "abbrvnat", "habbrv", "acm", "siam"}  # first names sorted as initials


def bib_style(flat: str) -> str:
    """The \\bibliographystyle name (lower case, no .bst), or ''."""
    m = re.search(r"\\bibliographystyle\s*\{([^{}]*)\}", strip_comments(flat or ""))
    return Path(m.group(1).strip()).stem.lower() if m else ""


def bst_order(flat: str) -> str | None:
    """'alpha', 'sorted' or 'citation' for a known BibTeX style; None when unknown."""
    bst = bib_style(flat)
    if bst in ALPHA_BST:
        return "alpha"
    if bst in SORTED_BST:
        return "sorted"
    if bst in CITATION_ORDER_BST:
        return "citation"
    return None


def biblatex_family(style_val: str) -> str:
    """biblatex style -> mode. Contributed styles are read by family: ext-numeric-comp and
    trad-plain are numeric, trad-alpha / ext-alphabetic alpha, ext-authoryear authoryear."""
    v = style_val.lower()
    if v.startswith("ext-"):
        v = v[len("ext-"):]
    if v.startswith("trad-"):
        return "alpha" if v.startswith("trad-alpha") else "numeric"
    if v.startswith(("numeric", "ieee", "nature", "vancouver", "chem-", "phys", "science", "lncs", "springer")):
        return "numeric"
    if v.startswith(("authoryear", "apa", "chicago-authordate", "harvard", "authortitle", "mla")):
        return "authoryear"
    if v.startswith("alphabetic"):
        return "alpha"
    return "unknown"


CITESTYLE_PRESETS = {
    "plain": ("numeric", "[", "]", ", ", ", ", ", "),
    "plainnat": ("numeric", "[", "]", ", ", ", ", ", "),
    "unsrtnat": ("numeric", "[", "]", ", ", ", ", ", "),
    "nature": ("super", "", "", ",", ", ", ", "),
    "aa": ("authoryear", "(", ")", "; ", " ", ", "),
    "agu": ("authoryear", "[", "]", "; ", ", ", ", "),
    "kluwer": ("authoryear", "(", ")", ", ", ", ", ", "),
    "dcu": ("authoryear", "(", ")", "; ", ", ", ", "),
    "apalike": ("authoryear", "(", ")", "; ", ", ", ", "),
    "chicago": ("authoryear", "(", ")", "; ", " ", ", "),
    "astron": ("authoryear", "(", ")", "; ", ", ", ", "),
    "authordate": ("authoryear", "(", ")", "; ", ", ", ", "),
    "harv": ("authoryear", "(", ")", "; ", ", ", ", "),
    "cospar": ("authoryear", "/", "/", ", ", ", ", ", "),
}


@dataclass(frozen=True)
class CiteStyle:
    mode: str = "numeric"         # "numeric" | "authoryear" | "super" | "alpha" | "unknown"
    open: str = "["
    close: str = "]"
    sep: str = ", "
    aysep: str = ", "
    yysep: str = ", "
    sort: bool = False
    compress: bool = False
    evidence: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        return {
            "mode": self.mode, "open": self.open, "close": self.close,
            "sep": self.sep, "aysep": self.aysep, "yysep": self.yysep,
            "sort": self.sort, "compress": self.compress,
            "evidence": list(self.evidence),
        }

    @classmethod
    def from_dict(cls, d: dict | None) -> "CiteStyle":
        if not d or not isinstance(d, dict):
            return cls()
        return cls(
            mode=d.get("mode", "numeric"),
            open=d.get("open", "["),
            close=d.get("close", "]"),
            sep=d.get("sep", ", "),
            aysep=d.get("aysep", ", "),
            yysep=d.get("yysep", ", "),
            sort=bool(d.get("sort", False)),
            compress=bool(d.get("compress", False)),
            evidence=tuple(d.get("evidence") or ()),
        )


def natbib_parts(raw_label: str) -> tuple[str, str, str]:
    """Split a \\bibitem[Short(Year)Long] label into (author_short, year, author_full).
    For a non-natbib label (alpha/plain), returns (cleaned_label, '', '')."""
    if not raw_label:
        return "", "", ""
    m = re.fullmatch(r"\s*([^()]+?)\s*\(([^()]*)\)(.*)", raw_label, re.S)
    if not m:
        cleaned = latex_to_text(raw_label) if re.search(r"[\\{}~]", raw_label) else raw_label
        return cleaned.strip(), "", ""
    short = latex_to_text(m.group(1)).strip()
    year = latex_to_text(m.group(2)).strip()
    full = latex_to_text(m.group(3)).strip()
    return short, year, full or short


def format_author_year(author: str, year: str, aysep: str = ", ") -> str:
    if not author:
        return year
    if not year:
        return author
    return f"{author}{aysep}{year}"


def cite_author_labels(people: list[dict] | None, etal: bool = False) -> tuple[str, str]:
    """natbib-style (short, full) author labels from structured name records.

    1 author:  "Smith" / "Smith"
    2 authors: "Smith and Jones" / "Smith and Jones"
    3+ or etal: "Smith et al." / "Smith, Jones, and Brown"
    A collab is used as a single name. Empty people -> ("", "").
    """
    names = []
    for p in people or []:
        name = (p.get("collab") or p.get("surname") or "").strip()
        if name:
            names.append(name)
    if not names:
        return "", ""
    if etal or len(names) >= 3:
        short = f"{names[0]} et al."
    elif len(names) == 2:
        short = f"{names[0]} and {names[1]}"
    else:
        short = names[0]
    if len(names) >= 3:
        full = ", ".join(names[:-1]) + ", and " + names[-1]
    elif len(names) == 2:
        full = f"{names[0]} and {names[1]}"
    else:
        full = names[0]
    return short, full


def alpha_label(el: dict | None) -> str:
    """BibTeX alpha.bst-style label: surname letters + last two year digits."""
    el = el or {}
    people = el.get("authors") or el.get("editors") or []
    year = re.sub(r"\D", "", str(el.get("year") or ""))[-2:]
    names = []
    for p in people:
        n = re.sub(r"[^A-Za-z]", "", (p.get("collab") or p.get("surname") or ""))
        if n:
            names.append(n)
    if not names:
        return year
    if len(names) == 1 and not el.get("etal"):
        letters = names[0][:3]
        letters = letters[:1].upper() + letters[1:].lower()
    else:
        take = names[:3] if (el.get("etal") or len(names) > 4) else names[:4]
        letters = "".join(n[0].upper() for n in take)
        if el.get("etal") or len(names) > 4:
            letters = letters[:3] + "+"
    return letters + year


def labels_from_element(el: dict | None) -> tuple[str, str, str]:
    """(author_short, year, author_full) from a structured element_from() record."""
    el = el or {}
    people = el.get("authors") or []
    etal = bool(el.get("etal"))
    if not people:
        people = el.get("editors") or []
    short, full = cite_author_labels(people, etal)
    year = str(el.get("year") or "").strip()
    return short, year, full or short


def disambiguate_year_labels(refs: list[dict]) -> None:
    """Append a, b, ... to year_label when the same short author+year appear more than once.

    Order is kept (bibliography order). Mutates refs in place."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for ref in refs:
        author = str(ref.get("author_label") or "").casefold()
        year = re.sub(r"[a-z]$", "", str(ref.get("year_label") or ""))
        if author and re.fullmatch(r"\d{4}", year):
            groups.setdefault((author, year), []).append(ref)
    for members in groups.values():
        if len(members) < 2:
            continue
        for i, ref in enumerate(members):
            year = re.sub(r"[a-z]$", "", str(ref.get("year_label") or ""))
            ref["year_label"] = year + chr(ord("a") + i)


def _unbrace(s: str) -> str:
    s = s.strip()
    while len(s) >= 2 and s.startswith("{") and s.endswith("}"):
        s = s[1:-1].strip()
    return s


def _norm_sep(s: str, default: str = ", ") -> str:
    val = _unbrace(s)
    if not val:
        return " "
    if val in (",", ";", ":"):
        return val + " "
    return val if val.endswith(" ") else val + " "


def _split_opts(opts: str) -> list[str]:
    """Split comma-separated package/setcitestyle options, respecting {..} groups."""
    out, cur, depth = [], [], 0
    for ch in opts or "":
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        elif ch == "," and depth == 0:
            tok = "".join(cur).strip()
            if tok:
                out.append(tok)
            cur = []
            continue
        cur.append(ch)
    tok = "".join(cur).strip()
    if tok:
        out.append(tok)
    return out


_CMD_SCAN_RE = re.compile(
    r"\\(documentclass|usepackage|RequirePackage|PassOptionsToPackage|setcitestyle|citestyle|bibpunct|bibliographystyle)(?![A-Za-z])"
)


def _find_local_file(files_dir: Path | None, name: str, ext: str) -> Path | None:
    if files_dir is None or not files_dir.is_dir():
        return None
    target = f"{name}{ext}".lower()
    direct = files_dir / f"{name}{ext}"
    if direct.is_file():
        return direct
    for p in sorted(files_dir.rglob(f"*{ext}")):
        if p.name.lower() == target:
            return p
    return None


def _extract_bibitems(flat: str) -> list[dict]:
    _, body, _ = split_document(flat)
    env = find_bibliography(body)   # thebibliography, or the wrapper the model verified as the printed bibliography (facts rows)
    if not env:
        return []
    content = body[env[1]:env[2]]
    out = []
    for m in re.finditer(r"\\bibitem\s*(\[[^\]]*\])?\s*\{([^}]*)\}", content):
        raw_opt = (m.group(1) or "")[1:-1] if m.group(1) else ""
        out.append({"key": m.group(2).strip(), "raw_opt": raw_opt})
    return out


def detect(flat: str, files_dir: Path | None = None, bibitems: list[dict] | None = None) -> CiteStyle:
    """Detect the paper's citation style from its preamble, loaded local .sty/.cls files, and bibitems."""
    clean_flat = strip_comments(flat)
    if bibitems is None:
        bibitems = _extract_bibitems(clean_flat)

    natbib_loaded = False
    biblatex_loaded = False
    mode: str | None = None
    open_b, close_b, sep, aysep, yysep = "[", "]", ", ", ", ", ", "
    sort = compress = False
    pass_opts: dict[str, list[str]] = {}
    evidence: list[str] = []
    seen_files: set[Path] = set()

    def ensure_natbib(origin: str) -> None:
        nonlocal natbib_loaded, mode, open_b, close_b, sep, aysep, yysep
        if not natbib_loaded:
            natbib_loaded = True
            mode = "authoryear"
            open_b, close_b, sep, aysep, yysep = "(", ")", "; ", ", ", ", "
            evidence.append(f"{origin}: natbib loaded")
            if pass_opts.get("natbib"):
                apply_natbib_opts(pass_opts["natbib"], origin)

    def apply_natbib_opts(tokens: list[str], origin: str) -> None:
        nonlocal mode, open_b, close_b, sep, aysep, yysep, sort, compress
        for tok in tokens:
            t = tok.strip()
            low = re.sub(r"\s+", "", t.lower())
            if low in ("numbers", "numeric"):
                mode = "numeric"
                open_b, close_b, sep = "[", "]", ", "
            elif low == "super":
                mode = "super"
                open_b, close_b, sep = "", "", ","
            elif low == "authoryear":
                mode = "authoryear"
                open_b, close_b, sep = "(", ")", "; "
            elif low == "round":
                open_b, close_b = "(", ")"
            elif low == "square":
                open_b, close_b = "[", "]"
            elif low in ("curly", "brace"):
                open_b, close_b = "{", "}"
            elif low == "angle":
                open_b, close_b = "<", ">"
            elif low == "comma":
                sep = ", "
            elif low == "semicolon":
                sep = "; "
            elif low == "colon":
                sep = ": "
            elif low == "sort":
                sort = True
            elif low in ("sort&compress", "compress"):
                sort = compress = True
            elif low.startswith("citesep="):
                sep = _norm_sep(t.split("=", 1)[1], "; ")
            elif low.startswith("aysep="):
                raw_ay = _unbrace(t.split("=", 1)[1])
                aysep = (raw_ay.strip() + " ") if raw_ay.strip() in (",", ";", ":") else (raw_ay or " ")
            elif low.startswith("yysep="):
                raw_yy = _unbrace(t.split("=", 1)[1])
                yysep = (raw_yy.strip() + " ") if raw_yy.strip() in (",", ";", ":") else (raw_yy or ", ")
            elif low.startswith("open="):
                open_b = _unbrace(t.split("=", 1)[1])
            elif low.startswith("close="):
                close_b = _unbrace(t.split("=", 1)[1])

    def apply_biblatex_opts(tokens: list[str], origin: str) -> None:
        nonlocal mode, open_b, close_b, sep, aysep, yysep
        style_val = "numeric"
        for tok in tokens:
            if "=" in tok:
                k, v = (x.strip() for x in tok.split("=", 1))
                if k.lower() in ("style", "citestyle"):
                    style_val = _unbrace(v).lower()
                    if k.lower() == "citestyle":
                        break
        family = biblatex_family(style_val)
        if family == "numeric":
            mode = "numeric"
            open_b, close_b, sep = "[", "]", ", "
        elif family == "authoryear":
            mode = "authoryear"
            open_b, close_b, sep, aysep, yysep = "(", ")", "; ", ", ", ", "
        elif family == "alpha":
            mode = "alpha"
            open_b, close_b, sep = "[", "]", ", "
        else:
            mode = "numeric"
            open_b, close_b, sep = "[", "]", ", "
            evidence.append(f"{origin}: biblatex style={style_val} treated as numeric")
        evidence.append(f"{origin}: biblatex style={style_val}")

    def scan_text(text: str, origin: str) -> None:
        nonlocal mode, open_b, close_b, sep, aysep, yysep, biblatex_loaded, sort
        for m in _CMD_SCAN_RE.finditer(text):
            cmd = m.group(1)
            i = m.end()
            if cmd in ("documentclass", "usepackage", "RequirePackage"):
                opt, i = read_arg(text, i, optional=True)
                pkgs_arg, i = read_arg(text, i)
                if not pkgs_arg:
                    continue
                opts = _split_opts(opt) if opt else []
                pkgs = [p.strip() for p in pkgs_arg.split(",") if p.strip()]
                ext = ".cls" if cmd == "documentclass" else ".sty"
                for pkg in pkgs:
                    if pkg == "natbib":
                        ensure_natbib(origin)
                        if opts:
                            apply_natbib_opts(opts, origin)
                            evidence.append(f"{origin}: \\{cmd}[{opt}]{{natbib}}")
                    elif pkg == "biblatex":
                        biblatex_loaded = True
                        all_opts = pass_opts.get("biblatex", []) + opts
                        apply_biblatex_opts(all_opts, origin)
                    elif pkg in ("cite", "overcite", "citesort"):
                        if not natbib_loaded and not biblatex_loaded:
                            mode = "numeric" if pkg != "overcite" else "super"
                            open_b, close_b, sep = ("[", "]", ", ") if mode == "numeric" else ("", "", ",")
                            evidence.append(f"{origin}: \\{cmd}{{{pkg}}}")
                    elif pkg in ("apacite", "harvard", "chicago", "astron"):
                        if not natbib_loaded and not biblatex_loaded:
                            mode = "authoryear"
                            open_b, close_b, sep = "(", ")", "; "
                            evidence.append(f"{origin}: \\{cmd}{{{pkg}}}")
                    local_path = _find_local_file(files_dir, pkg, ext)
                    if local_path is not None and local_path.resolve() not in seen_files:
                        seen_files.add(local_path.resolve())
                        try:
                            sub_text = strip_comments(local_path.read_text(encoding="utf-8", errors="replace"))
                        except OSError:
                            sub_text = ""
                        if sub_text:
                            scan_text(sub_text, local_path.name)
            elif cmd == "PassOptionsToPackage":
                opt_arg, i = read_arg(text, i)
                pkg_arg, i = read_arg(text, i)
                if opt_arg and pkg_arg:
                    toks = _split_opts(opt_arg)
                    for pkg in (p.strip() for p in pkg_arg.split(",") if p.strip()):
                        pass_opts.setdefault(pkg, []).extend(toks)
                        if pkg == "natbib" and natbib_loaded:
                            apply_natbib_opts(toks, origin)
                    evidence.append(f"{origin}: \\PassOptionsToPackage{{{opt_arg}}}{{{pkg_arg}}}")
            elif cmd == "setcitestyle":
                arg, i = read_arg(text, i)
                if arg:
                    ensure_natbib(origin)
                    apply_natbib_opts(_split_opts(arg), origin)
                    evidence.append(f"{origin}: \\setcitestyle{{{arg}}}")
            elif cmd == "citestyle":
                arg, i = read_arg(text, i)
                if arg and arg.strip() in CITESTYLE_PRESETS:
                    ensure_natbib(origin)
                    mode, open_b, close_b, sep, aysep, yysep = CITESTYLE_PRESETS[arg.strip()]
                    evidence.append(f"{origin}: \\citestyle{{{arg.strip()}}}")
            elif cmd == "bibpunct":
                _post, i = read_arg(text, i, optional=True)
                args = []
                for _ in range(6):
                    a, i = read_arg(text, i)
                    args.append(a)
                if all(a is not None for a in args):
                    ensure_natbib(origin)
                    o, c, s, st, ay, yy = args
                    open_b = o if o else "("
                    close_b = c if c else ")"
                    sep = _norm_sep(s, "; ") if s else "; "
                    st_ch = (st or "").strip().lower()[:1]
                    if st_ch == "n":
                        mode = "numeric"
                    elif st_ch == "s":
                        mode = "super"
                        open_b, close_b = "", ""
                    elif st_ch == "a":
                        mode = "authoryear"
                    if ay is not None:
                        ay_clean = _unbrace(ay)
                        aysep = (ay_clean.strip() + " ") if ay_clean.strip() in (",", ";", ":") else (ay_clean or " ")
                    if yy is not None:
                        yy_clean = _unbrace(yy)
                        yysep = (yy_clean.strip() + " ") if yy_clean.strip() in (",", ";", ":") else (yy_clean or ", ")
                    evidence.append(f"{origin}: \\bibpunct")
            elif cmd == "bibliographystyle":
                arg, i = read_arg(text, i)
                if arg:
                    bst = Path(arg.strip()).stem.lower()
                    if bst in NUMERIC_BST and not natbib_loaded and not biblatex_loaded:
                        mode = "numeric"
                        open_b, close_b, sep = "[", "]", ", "
                        if bst in SORTED_NUMERIC_BST:
                            sort = True
                        evidence.append(f"{origin}: \\bibliographystyle{{{arg.strip()}}}")
                    elif bst in ALPHA_BST and not natbib_loaded and not biblatex_loaded:
                        mode = "alpha"
                        open_b, close_b, sep = "[", "]", ", "
                        evidence.append(f"{origin}: \\bibliographystyle{{{arg.strip()}}}")
                    elif bst in AUTHORYEAR_BST and mode is None:
                        mode = "authoryear"
                        open_b, close_b, sep = "(", ")", "; "
                        evidence.append(f"{origin}: \\bibliographystyle{{{arg.strip()}}}")

    scan_text(clean_flat, "main_flat.tex")

    # Inspect bibitem optional arguments for rules (c) and (d)
    if bibitems:
        opts_present = []
        natbib_triples = 0
        for item in bibitems:
            raw_opt = item.get("raw_opt")
            if raw_opt is None:
                raw_opt = item.get("printed_label") or item.get("label") or ""
            raw_opt = str(raw_opt).strip()
            if raw_opt:
                opts_present.append(raw_opt)
                if re.fullmatch(r"\s*([^()]+?)\s*\(([^()]*)\)(.*)", raw_opt, re.S) or re.search(r",\s*\d{4}[a-z]?\s*$", raw_opt):
                    natbib_triples += 1
        if not opts_present:
            # Rule (d): plain \bibitem{key} with no [label] is always numeric in LaTeX
            if mode not in ("numeric", "super"):
                mode = "numeric"
                open_b, close_b, sep = "[", "]", ", "
                evidence.append("bibitems have no optional [label] -> numeric")
        elif mode is None:
            # Rule (c): neither natbib nor biblatex loaded
            if natbib_triples == len(opts_present) and re.search(r"\\cite[tp]\b", clean_flat):
                mode = "authoryear"
                open_b, close_b, sep = "(", ")", "; "
                evidence.append("natbib-form bibitems + \\citet/\\citep -> authoryear")
            else:
                mode = "alpha"
                open_b, close_b, sep = "[", "]", ", "
                evidence.append("non-natbib optional bibitem labels -> alpha")

    if mode is None:
        mode = "numeric"
        open_b, close_b, sep = "[", "]", ", "
        evidence.append("default -> numeric")

    from src import style as style_registry  # the model's verified cite_style row (03_latex_digest/style.json), if any
    return style_registry.refine_cite_style(CiteStyle(
        mode=mode, open=open_b, close=close_b, sep=sep,
        aysep=aysep, yysep=yysep, sort=sort, compress=compress,
        evidence=tuple(evidence),
    ))


def token_form_for(style: CiteStyle, cmd: str, star: bool = False) -> str:
    """Per-token rendering form for a citation command under `style`."""
    base = cmd.rstrip("*")
    is_num = style.mode in ("numeric", "super")
    if base in TEXT_CMDS:
        return "textual_full" if star else "textual"
    if base in AUTHOR_CMDS:
        return "author_full" if star else "author"
    if base in YEAR_CMDS or base in YEAR_PAR_CMDS:
        return "year"
    if base in NUM_CMDS or base in SUPER_CMDS:
        return "num"
    if base in BARE_NO_COMMA_CMDS:
        return "num" if is_num else ("author_year_bare_full" if star else "author_year_bare")
    return "num" if is_num else ("author_year_full" if star else "author_year")


def render_group(style: CiteStyle, cmd: str, tokens: list[str], pre: str = "", post: str = "") -> str:
    """Format the LaTeX text around a group of XJATSCITEnnnnX tokens in `normalize.py`."""
    base = cmd.rstrip("*")
    pre_s = pre.strip()
    post_s = post.strip()
    if base in TEXT_CMDS:
        # \citet: each token renders its own brackets around the year or number in jats_walk
        return ", ".join(tokens)
    if base in AUTHOR_CMDS:
        return ", ".join(tokens)
    if base in YEAR_CMDS:
        return style.yysep.join(tokens)
    if base in YEAR_PAR_CMDS:
        inner = style.yysep.join(tokens)
        if pre_s:
            inner = f"{pre_s} {inner}"
        if post_s:
            inner = f"{inner}, {post_s}"
        return f"{style.open}{inner}{style.close}"
    if base in NUM_CMDS:
        return ", ".join(tokens)
    if base in BARE_CMDS or base in BARE_NO_COMMA_CMDS:
        inner = style.sep.join(tokens)
        if pre_s:
            inner = f"{pre_s} {inner}"
        if post_s:
            inner = f"{inner}, {post_s}"
        return inner
    if base in SUPER_CMDS or style.mode == "super":
        inner = (style.sep or ",").join(tokens)
        return f"\\textsuperscript{{{inner}}}"
    inner = style.sep.join(tokens)
    if pre_s:
        inner = f"{pre_s} {inner}"
    if post_s:
        inner = f"{inner}, {post_s}"
    return f"{style.open}{inner}{style.close}"


def render_cite_xref(style: CiteStyle, ref: dict, form: str, pre: str = "", post: str = "",
                     attr_fn=None, esc_fn=None) -> str:
    """Render one CITE token as JATS <xref ref-type='bibr'> (and surrounding author text for numeric \\citet)."""
    from src.jats_walk import attr as _attr, esc as _esc
    attr = attr_fn or _attr
    esc = esc_fn or _esc

    rid = ref["id"]
    num = str(ref.get("num") or ref.get("label") or "")
    author = str(ref.get("author_label") or "")
    full_author = str(ref.get("full_author_label") or author)
    year = str(ref.get("year_label") or "")
    label = str(ref.get("label") or num)

    pre_part = f"{esc(pre.strip())} " if pre.strip() else ""
    post_part = f", {esc(post.strip())}" if post.strip() else ""

    if form == "num":
        return f"<xref ref-type=\"bibr\" rid={attr(rid)}>{esc(num)}</xref>"
    if form in ("author", "author_full"):
        chosen = full_author if form == "author_full" else author
        return f"<xref ref-type=\"bibr\" rid={attr(rid)}>{esc(chosen or label)}</xref>"
    if form == "year":
        return f"<xref ref-type=\"bibr\" rid={attr(rid)}>{esc(year or label)}</xref>"
    if form in ("textual", "textual_full"):
        chosen_author = full_author if form == "textual_full" else author
        if style.mode in ("numeric", "super"):
            op = style.open or "["
            cl = style.close or "]"
            lead = f"{esc(chosen_author)} " if chosen_author else ""
            return f"{lead}{op}{pre_part}<xref ref-type=\"bibr\" rid={attr(rid)}>{esc(num)}</xref>{post_part}{cl}"
        op = style.open or "("
        cl = style.close or ")"
        if chosen_author and year:
            inside = f"{chosen_author} {op}{pre_part}{year}{post_part}{cl}"
        else:
            inside = f"{pre_part}{label}{post_part}"
        return f"<xref ref-type=\"bibr\" rid={attr(rid)}>{esc(inside)}</xref>"
    if form in ("author_year_bare", "author_year_bare_full"):
        chosen_author = full_author if form.endswith("_full") else author
        text = f"{chosen_author} {year}".strip() if (chosen_author and year) else label
        return f"<xref ref-type=\"bibr\" rid={attr(rid)}>{esc(text)}</xref>"
    if form == "author_year_full" and full_author and year:
        text = format_author_year(full_author, year, style.aysep)
        return f"<xref ref-type=\"bibr\" rid={attr(rid)}>{esc(text)}</xref>"
    if form == "author_year" and author and year:
        text = format_author_year(author, year, style.aysep)
        return f"<xref ref-type=\"bibr\" rid={attr(rid)}>{esc(text)}</xref>"
    return f"<xref ref-type=\"bibr\" rid={attr(rid)}>{esc(label)}</xref>"


CITE_ALIAS_RE = re.compile(r"\\defcitealias\s*\{([^{}]*)\}\s*\{([^{}]*)\}")


def cite_alias_texts(flat: str, tex_text, strip_comments) -> dict[str, str]:
    """natbib \\defcitealias{key}{alias}: \\citetalias / \\citepalias print the alias, not the authors."""
    return {k.strip(): tex_text(a).strip() for k, a in CITE_ALIAS_RE.findall(strip_comments(flat))}
