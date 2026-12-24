"""Verified model facts about citation style and printed words (DIGEST_V5_DESIGN.md, Phase 5).

`scripts/digest_style.py` asks the model for (a) how citations print (`cite_style`: numeric, author-year,
alpha, superscript, the brackets and separators), (b) the words `\\autoref` / `\\cref` print before a number
(`ref_names`: "Figure", "Fig.", "Abbildung") and (c) the words LaTeX prints for names and keywords
(`printed_text`: `\\algorithmicrequire` -> "Input:", `\\figurename`, `\\abstractname`, `\\refname`, ...).
Code checks each row against the paper (verbatim source, its own reading of the paper's definitions, the
arXiv PDF text) and writes `03_latex_digest/style.json`. This module is the reading side:

  * one per-process registry, set once per stage by `digest_forms.register_for_paper`;
  * the accessors the consumers use (`refine_cite_style`, `merge_autoref`, `merge_cleveref`, `printed`,
    `algorithm_template`, `keyword_words`, `label_word`, ...).

The model decides, code verifies, the old tables stay: an answer here only ADDS or REFINES what the consumer's
own code read (`citestyle.detect`, `refnames` tables, latexfix's keyword templates), and is never used when
this module answers None (no row, `unknown`, a row that did not verify). With no `style.json` (a v4 digest, a
stale file) every accessor answers None / the static value and the stages behave exactly as before this module
existed. When the model and the static code disagree one line is printed: `style: <what> model=<x> static=<y>`.

Everything here is pure: reading one JSON file (and, for the verifier, the PDF text), no model, no network.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import unicodedata
from functools import lru_cache
from pathlib import Path

SCHEMA_VERSION = 1
STYLE_FILE = "style.json"

CITE_MODES = ("numeric", "author_year", "alpha", "superscript", "other")
# the mode names the static code (citestyle.CiteStyle) uses
STATIC_MODE = {"numeric": "numeric", "author_year": "authoryear", "alpha": "alpha", "superscript": "super"}
ORIGINS = ("", "package", "class-knowledge")
NAME_RE = re.compile(r"[A-Za-z@]+")
COUNTER_RE = re.compile(r"[A-Za-z@][A-Za-z0-9@]*")

# ---------------------------------------------------------------------------
# Static tables (the fallback and the cross-check): the English words LaTeX, the standard classes and the
# algorithmic packages print when nothing changes them
# ---------------------------------------------------------------------------

STATIC_PRINTED = {
    "figurename": "Figure", "tablename": "Table", "abstractname": "Abstract", "refname": "References",
    "bibname": "Bibliography", "proofname": "Proof", "contentsname": "Contents",
    "listfigurename": "List of Figures", "listtablename": "List of Tables", "lstlistingname": "Listing",
    "algorithmicrequire": "Require:", "algorithmicensure": "Ensure:", "algorithmicinput": "Input:",
    "algorithmicoutput": "Output:", "algorithmicif": "if", "algorithmicthen": "then", "algorithmicelse": "else",
    "algorithmicelsif": "else if", "algorithmicendif": "end if", "algorithmicfor": "for",
    "algorithmicforall": "for all", "algorithmicdo": "do", "algorithmicendfor": "end for",
    "algorithmicwhile": "while", "algorithmicendwhile": "end while", "algorithmicrepeat": "repeat",
    "algorithmicuntil": "until", "algorithmicloop": "loop", "algorithmicendloop": "end loop",
    "algorithmicfunction": "function", "algorithmicendfunction": "end function",
    "algorithmicprocedure": "procedure", "algorithmicendprocedure": "end procedure", "algorithmicreturn": "return",
    "algorithmicend": "end",    # algpseudocode / algorithmicx: the "end" of every composed \algorithmicend\ \algorithmicif
}

# algorithm2e (algorithm2e.sty: \SetKwInput{KwIn}{Input} ...): the words of its predefined keyword commands. A paper renames
# them with \SetKw / \SetKwInput / \SetKwInOut (the word is the second argument; the colon the input / output commands print
# after it is not part of the word) or a language option ([german]), which only the PDF shows.
STATIC_ALG2E = {"KwIn": "Input", "KwOut": "Output", "KwData": "Data", "KwResult": "Result", "KwTo": "to", "KwRet": "return",
                "Return": "return"}

# algpseudocode / algorithmicx print these keywords as parts of one another: \EndIf is \algorithmicend\ \algorithmicif.
# (algorithmic.sty has \algorithmicendif of its own: then the name is measured like any other.)
ALG_COMPOSED = {
    "algorithmicendif": ("algorithmicend", "algorithmicif"), "algorithmicendfor": ("algorithmicend", "algorithmicfor"),
    "algorithmicendwhile": ("algorithmicend", "algorithmicwhile"), "algorithmicendloop": ("algorithmicend", "algorithmicloop"),
    "algorithmicendfunction": ("algorithmicend", "algorithmicfunction"),
    "algorithmicendprocedure": ("algorithmicend", "algorithmicprocedure"),
    "algorithmicelsif": ("algorithmicelse", "algorithmicif"),
}


def static_word(name: str) -> str | None:
    """The English / package default of a printed name (the kernel and algorithmic tables, algorithm2e's keywords)."""
    return STATIC_PRINTED.get(name) if name in STATIC_PRINTED else STATIC_ALG2E.get(name)


# latexfix's algorithm template of a command -> (the bold words it prints, the name that prints each). A template
# is rewritten only when EVERY name of the command has a verified row.
ALG_PARTS = {
    "require": [("Require:", "algorithmicrequire")], "ensure": [("Ensure:", "algorithmicensure")],
    "input": [("Input:", "algorithmicinput")], "output": [("Output:", "algorithmicoutput")],
    "if": [("if", "algorithmicif"), ("then", "algorithmicthen")],
    "elsif": [("else if", "algorithmicelsif"), ("then", "algorithmicthen")],
    "elseif": [("else if", "algorithmicelsif"), ("then", "algorithmicthen")],
    "else": [("else", "algorithmicelse")], "endif": [("end if", "algorithmicendif")],
    "for": [("for", "algorithmicfor"), ("do", "algorithmicdo")],
    "forall": [("for all", "algorithmicforall"), ("do", "algorithmicdo")],
    "endfor": [("end for", "algorithmicendfor")],
    "while": [("while", "algorithmicwhile"), ("do", "algorithmicdo")],
    "endwhile": [("end while", "algorithmicendwhile")], "repeat": [("repeat", "algorithmicrepeat")],
    "until": [("until", "algorithmicuntil")], "loop": [("loop", "algorithmicloop")],
    "endloop": [("end loop", "algorithmicendloop")],
    "function": [("function", "algorithmicfunction")], "endfunction": [("end function", "algorithmicendfunction")],
    "procedure": [("procedure", "algorithmicprocedure")],
    "endprocedure": [("end procedure", "algorithmicendprocedure")], "return": [("return", "algorithmicreturn")],
}


def collapse(text: str) -> str:
    return " ".join((text or "").split())


def norm_text(text: str) -> str:
    """Text as the PDF and the rows compare it: NFKC (so a decomposed u + diaeresis is the umlaut, a ligature its letters),
    soft hyphens dropped, no-break spaces and dashes plain, blanks collapsed."""
    t = unicodedata.normalize("NFKC", text or "")
    t = t.replace("\u00ad", "").replace("\u00a0", " ").replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")
    return collapse(t)


# spacing accent characters pdftotext prints when a font builds an accented letter from an accent and a letter (OT1 encoding:
# "Demostracio´n", "zuru¨ck"): the accent stands next to the letter instead of on it
_SPACING_ACCENTS = "\u00a8\u00b4`\u02c6\u02dc\u00b8\u00af\u02d8\u02d9\u02da\u02dd\u02db\u02c7^~"


def fold_accents(text: str) -> str:
    """norm_text with every accent taken off: combining marks, the spacing accents of an OT1 PDF, and the folded
    letters (ß = ss, ø, æ, œ). Used only as a second chance after the exact comparison failed: umlaut words are
    printed by pdftotext either composed (ü) or as an accent beside the letter (u¨)."""
    t = norm_text("".join(c for c in (text or "") if c not in _SPACING_ACCENTS))   # before any NFK*: it turns a spacing accent into blank + mark
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
    return t.replace("\u00df", "ss").replace("\u00f8", "o").replace("\u00d8", "O").replace("\u00e6", "ae").replace("\u0153", "oe")


# ---------------------------------------------------------------------------
# The PDF as the arbiter of printed words (the verifier only; consumers never read it)
# ---------------------------------------------------------------------------

@lru_cache(maxsize=8)
def _pdf_text(path: str, mtime: float) -> str:
    if not shutil.which("pdftotext"):
        return ""
    try:
        run = subprocess.run(["pdftotext", path, "-"], capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return ""
    return run.stdout if run.returncode == 0 else ""


def pdf_text(paper_id: str) -> str | None:
    """pdftotext of data/input/<id>.pdf (None when there is no PDF or no pdftotext, so a verifier knows it has no
    witness rather than an empty one)."""
    from src.common import INPUT_DIR
    pdf = INPUT_DIR / f"{paper_id}.pdf"
    try:
        if not pdf.is_file():
            return None
        text = _pdf_text(str(pdf), pdf.stat().st_mtime)
    except OSError:
        return None
    return text if len(text.strip()) >= 200 else None


def in_pdf(pdf: str, words: str) -> bool:
    """The words stand in the PDF text as printed (blanks collapsed, ligatures and no-break spaces plain); a second
    chance with every accent folded, because pdftotext prints a letter built from an accent and a letter either way."""
    w = norm_text(words)
    if not w:
        return False
    if w in norm_text(pdf):
        return True
    f = fold_accents(words)
    return bool(f) and f in fold_accents(pdf)


def _before_number_re(word: str) -> "re.Pattern":
    return re.compile(r"(?<![^\W\d_])" + re.escape(word) + r"\s*[\dA-Z(\[]")


def word_before_number(pdf: str, word: str) -> bool:
    """`word` stands right before a number or a capital (a reference name: "Abbildung 3", "Fig. 2", "Appendix A"); with
    accents folded as a second chance (see in_pdf)."""
    w = norm_text(word)
    if not w:
        return False
    if _before_number_re(w).search(norm_text(pdf)):
        return True
    f = fold_accents(word)
    return bool(f) and bool(_before_number_re(f).search(fold_accents(pdf)))


def caption_word_in_pdf(pdf: str, word: str) -> bool:
    """`word` starts a line of the PDF text in front of a number ("Abbildung 3: ...", "Fig. S2."): a float caption, the place
    where \\figurename / \\tablename / a custom float's name is printed (a word in running text is no evidence of it)."""
    def search(w: str, text: str) -> bool:
        return bool(w) and bool(re.search(r"(?m)^\s*" + r"\s+".join(re.escape(x) for x in w.split()) + r"\s*(?:[A-Z]{1,2}\.?)?\d", text))

    w = norm_text(word)
    return search(w, "\n".join(norm_text(ln) for ln in (pdf or "").splitlines())) or search(
        fold_accents(word), "\n".join(fold_accents(ln) for ln in (pdf or "").splitlines()))


# ---------------------------------------------------------------------------
# The paper's language (babel / polyglossia), read from the source
# ---------------------------------------------------------------------------

# babel option / polyglossia name -> the language it selects. Only a name -> language map (no translated word anywhere):
# what the words ARE is the model's answer, witnessed by the PDF.
LANGUAGE_OF = {
    "english": "english", "american": "english", "british": "english", "usenglish": "english", "ukenglish": "english",
    "australian": "english", "canadian": "english", "newzealand": "english", "en": "english",
    "german": "german", "ngerman": "german", "germanb": "german", "austrian": "german", "naustrian": "german",
    "swissgerman": "german", "nswissgerman": "german", "de": "german",
    "french": "french", "francais": "french", "frenchb": "french", "acadian": "french", "canadien": "french",
    "spanish": "spanish", "espanol": "spanish", "catalan": "catalan", "galician": "galician", "basque": "basque",
    "italian": "italian", "portuguese": "portuguese", "portuges": "portuguese", "brazil": "portuguese", "brazilian": "portuguese",
    "dutch": "dutch", "czech": "czech", "slovak": "slovak", "polish": "polish", "russian": "russian", "ukrainian": "ukrainian",
    "bulgarian": "bulgarian", "serbian": "serbian", "croatian": "croatian", "slovene": "slovene", "greek": "greek",
    "polutonikogreek": "greek", "turkish": "turkish", "swedish": "swedish", "danish": "danish", "norsk": "norwegian",
    "nynorsk": "norwegian", "norwegian": "norwegian", "finnish": "finnish", "icelandic": "icelandic", "hungarian": "hungarian",
    "magyar": "hungarian", "romanian": "romanian", "latin": "latin", "esperanto": "esperanto", "estonian": "estonian",
    "latvian": "latvian", "lithuanian": "lithuanian", "hebrew": "hebrew", "arabic": "arabic", "persian": "persian",
    "farsi": "persian", "vietnamese": "vietnamese", "indonesian": "indonesian", "bahasa": "indonesian", "malay": "malay",
    "thai": "thai", "japanese": "japanese", "chinese": "chinese", "korean": "korean", "afrikaans": "afrikaans",
    "irish": "irish", "welsh": "welsh", "scottish": "scottish", "albanian": "albanian", "armenian": "armenian",
    "hindi": "hindi", "sanskrit": "sanskrit", "ukraineb": "ukrainian", "russianb": "russian",
}
_BABEL_RE = re.compile(r"\\(?:usepackage|RequirePackage)\s*(?:\[([^\]]*)\])?\s*\{([^}]*)\}")
_DOCCLASS_OPTS_RE = re.compile(r"\\documentclass\s*(?:\[([^\]]*)\])?\s*\{[^}]*\}")
_POLY_MAIN_RE = re.compile(r"\\setmainlanguage\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
_POLY_OTHER_RE = re.compile(r"\\(?:setotherlanguage|setotherlanguages)\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
_SELECT_RE = re.compile(r"\\(?:selectlanguage|foreignlanguage|begin\s*\{otherlanguage\*?\})\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")


def _lang_names(raw: str) -> list[str]:
    return [x.strip().lower() for x in raw.split(",") if x.strip()]


def language_reading(text: str) -> dict:
    """What the source itself says about the language: {"main": language | None, "others": [..], "systems": ["babel" |
    "polyglossia"], "lines": [verbatim lines]}. Babel: the `main=` option, else the LAST language option of `\\usepackage
    [..]{babel}` (and of the `\\documentclass` options when babel is loaded); polyglossia: `\\setmainlanguage`;
    `\\selectlanguage` / `\\foreignlanguage` / `otherlanguage` name languages used in places. `main` is None when the source
    selects none (English)."""
    out = {"main": None, "others": [], "systems": [], "lines": []}
    found: list[str] = []
    cls_opts: list[str] = []
    for m in _DOCCLASS_OPTS_RE.finditer(text or ""):
        cls_opts += _lang_names(m.group(1) or "")
    babel_opts: list[str] = []
    main_opt = None
    for m in _BABEL_RE.finditer(text or ""):
        pkgs = [x.strip() for x in m.group(2).split(",")]
        if "babel" not in pkgs and not any(x in LANGUAGE_OF for x in pkgs):
            continue
        if "babel" in pkgs:
            out["systems"].append("babel") if "babel" not in out["systems"] else None
            for o in (m.group(1) or "").split(","):
                o = o.strip()
                if o.lower().startswith("main="):
                    main_opt = o.split("=", 1)[1].strip().lower()
                elif o.lower() in LANGUAGE_OF:
                    babel_opts.append(o.lower())
        else:   # \usepackage{ngerman} / \usepackage{german}: the older packages that select a language
            babel_opts += [x.lower() for x in pkgs if x.lower() in LANGUAGE_OF]
        out["lines"].append(collapse(m.group(0)))
    if "babel" in out["systems"] or babel_opts:
        babel_opts = [o for o in cls_opts if o in LANGUAGE_OF] + babel_opts if "babel" in out["systems"] else babel_opts
        if main_opt and main_opt in LANGUAGE_OF:
            out["main"] = LANGUAGE_OF[main_opt]
        elif babel_opts:
            out["main"] = LANGUAGE_OF[babel_opts[-1]]
        found += [LANGUAGE_OF[o] for o in babel_opts]
    pm = _POLY_MAIN_RE.findall(text or "")
    if pm:
        if "polyglossia" not in out["systems"]:
            out["systems"].append("polyglossia")
        name = pm[-1].strip().lower()
        out["main"] = LANGUAGE_OF.get(name, out["main"])
        out["lines"] += [collapse(m.group(0)) for m in _POLY_MAIN_RE.finditer(text)]
    for m in _POLY_OTHER_RE.finditer(text or ""):
        found += [LANGUAGE_OF[n] for n in _lang_names(m.group(1)) if n in LANGUAGE_OF]
        out["lines"].append(collapse(m.group(0)))
    for m in _SELECT_RE.finditer(text or ""):
        n = m.group(1).strip().lower()
        if n in LANGUAGE_OF:
            found.append(LANGUAGE_OF[n])
    out["others"] = sorted({x for x in found if x != out["main"]})
    return out


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

_CITE: dict | None = None
_REFS: dict[str, dict] = {}
_PRINTED: dict[str, dict] = {}
_DROPPED: list[dict] = []
_LOGGED: set[str] = set()


def clear() -> None:
    set_rows(None, [], [], [])


def set_rows(cite, refs, printed, dropped=None) -> None:
    """Make these (verified) rows the process registry; empty clears it. Rows with an unknown shape are ignored."""
    global _CITE, _REFS, _PRINTED, _DROPPED
    _CITE = None
    if isinstance(cite, dict) and cite.get("mode") in CITE_MODES:
        _CITE = dict(cite)
    r_out: dict[str, dict] = {}
    for r in refs or ():
        if isinstance(r, dict):
            name = str(r.get("counter") or "").strip()
            if COUNTER_RE.fullmatch(name):
                r_out[name] = {**r, "counter": name}
    p_out: dict[str, dict] = {}
    for r in printed or ():
        if isinstance(r, dict):
            name = str(r.get("name") or "").strip().lstrip("\\")
            if NAME_RE.fullmatch(name) and isinstance(r.get("text"), str):
                p_out[name] = {**r, "name": name}
    _REFS, _PRINTED, _DROPPED = r_out, p_out, [d for d in (dropped or ()) if isinstance(d, dict)]


def has_rows() -> bool:
    return bool(_CITE or _REFS or _PRINTED)


def dropped_rows() -> list[dict]:
    return list(_DROPPED)


def _log_once(line: str) -> None:
    if line not in _LOGGED:
        _LOGGED.add(line)
        print(line, file=sys.stderr)


def log_disagreement(what: str, model, static) -> None:
    """One line `style: <what> model=<x> static=<y>` per distinct disagreement."""
    if model != static:
        _log_once(f"style: {what} model={model} static={static}")


# ---------------------------------------------------------------------------
# cite_style
# ---------------------------------------------------------------------------

# evidence of citestyle.detect that is NOT a reading of the paper's own settings: a default, a rule about the
# bibitems, or a name table for .bst files (the code guess this phase replaces). A model row may refine these.
SOFT_EVIDENCE = ("default ->", "bibitems have no optional", "natbib-form bibitems", "non-natbib optional bibitem",
                 "treated as numeric", "natbib loaded")   # bare "natbib loaded" = no option said anything: natbib's default


def evidence_is_firm(evidence) -> bool:
    """True when the decision citestyle.detect ended with is a setting the paper itself makes (natbib options,
    \\bibpunct, \\setcitestyle, biblatex style, ...), not a default, a bibitem rule or a .bst name: the LAST evidence
    line decides, because every rule overrides the ones before it."""
    ev = [str(e) for e in (evidence or ())]
    if not ev:
        return False
    last = ev[-1]
    return not (any(k in last for k in SOFT_EVIDENCE) or "\\bibliographystyle" in last)


def cite_row() -> dict | None:
    return dict(_CITE) if _CITE else None


def _sep(value: str, mode: str, *, ay: bool = False) -> str:
    """A separator the way citestyle writes it: `,` -> `, ` (superscripts keep the bare comma)."""
    v = value if value.strip() else ("" if mode == "super" and not ay else value)
    s = v.strip()
    if s in (",", ";", ":"):
        return s if (mode == "super" and not ay) else s + " "
    return v


def refine_cite_style(static):
    """The CiteStyle a stage uses: `static` (citestyle.detect's reading) unless the verified model row refines
    it. A setting code read from the paper itself (natbib options, \\bibpunct, ...) always wins and a difference
    is logged; a reading that rests on a default, a bibitem rule or a .bst name is refined by the row. `other`
    never refines. Equal readings return `static` itself (byte-identical output)."""
    row = _CITE
    if not row or row.get("mode") == "other":
        return static
    from dataclasses import replace  # noqa: PLC0415
    mode = STATIC_MODE[row["mode"]]
    open_, close = row.get("open", ""), row.get("close", "")
    sep = _sep(row.get("sep", ""), mode) or static.sep
    aysep = _sep(row.get("aysep", ""), mode, ay=True) if row.get("aysep", "") != "" else static.aysep
    if mode != static.mode:
        log_disagreement("cite mode", row["mode"], static.mode)
    elif (open_, close) != (static.open, static.close):
        log_disagreement("cite brackets", f"{open_}{close}", f"{static.open}{static.close}")
    if evidence_is_firm(static.evidence):
        return static
    new = replace(static, mode=mode, open=open_, close=close, sep=sep, aysep=aysep)
    if new == static:
        return static
    return replace(new, evidence=tuple(static.evidence) + (f"style.json: model row verified ({row.get('witness', 'witness')})",))


# ---------------------------------------------------------------------------
# ref_names
# ---------------------------------------------------------------------------

def ref_row(counter: str) -> dict | None:
    r = _REFS.get(counter)
    return dict(r) if r else None


def merge_autoref(names: dict[str, str]) -> dict[str, str]:
    """`names` ({counter: word \\autoref prints}) with the verified rows' `autoref` words. A row for a counter the
    static table has refines it (disagreement logged); a counter it lacks is added. An empty `autoref` defers."""
    if not _REFS:
        return names
    out = dict(names)
    for counter, r in _REFS.items():
        word = (r.get("autoref") or "").strip()
        if not word:
            continue
        log_disagreement(f"autoref {counter}", word, names.get(counter))
        out[counter] = word
    return out


def merge_cleveref(names: dict[str, dict]) -> dict[str, dict]:
    """`names` ({counter: {"cref": (s, p), "Cref": (S, P)}}) with the verified rows' words. Only the forms the row
    gives are replaced; an empty field defers to the static form."""
    if not _REFS:
        return names
    out = {k: dict(v) for k, v in names.items()}
    for counter, r in _REFS.items():
        cur = out.get(counter, {})
        low = (r.get("cref") or "").strip(), (r.get("cref_plural") or "").strip()
        up = (r.get("Cref") or "").strip(), (r.get("Cref_plural") or "").strip()
        new = dict(cur)
        if low[0] and low[1]:
            log_disagreement(f"cref {counter}", low, tuple(cur.get("cref") or ()) or None)
            new["cref"] = low
        if up[0] and up[1]:
            log_disagreement(f"Cref {counter}", up, tuple(cur.get("Cref") or ()) or None)
            new["Cref"] = up
        if new and new != cur:
            out[counter] = new
    return out


# ---------------------------------------------------------------------------
# printed_text
# ---------------------------------------------------------------------------

def printed(name: str, static: str | None = None) -> str | None:
    """The words LaTeX prints for `\\<name>` from the verified row; `static` (or the kernel table) when there is
    none. None when neither exists. An empty verified text means `unknown`: the static value is returned."""
    name = name.lstrip("\\")
    r = _PRINTED.get(name)
    fallback = static if static is not None else STATIC_PRINTED.get(name)
    text = collapse(r["text"]) if r else ""
    if text:
        log_disagreement(name, text, fallback)
        return text
    return fallback


def has_printed(name: str) -> bool:
    r = _PRINTED.get(name.lstrip("\\"))
    return bool(r and collapse(r.get("text") or ""))


def printed_rows() -> dict[str, str]:
    return {n: collapse(r["text"]) for n, r in _PRINTED.items() if collapse(r.get("text") or "")}


def label_word(kind: str, default: str) -> str:
    """The word a float label starts with: `\\figurename` / `\\tablename` (kind figure / table) as the paper prints it."""
    return printed({"figure": "figurename", "table": "tablename"}[kind], default) or default


def label_words(kind: str) -> list[str]:
    """The verified words only (not the defaults): what a label may start with besides the built-in ones."""
    name = {"figure": "figurename", "table": "tablename"}[kind]
    return [collapse(_PRINTED[name]["text"])] if name in _PRINTED and collapse(_PRINTED[name].get("text") or "") else []


def reference_heading(default: str = "References") -> str:
    """The heading of the reference list: the verified `refname` / `bibname` text, else the default."""
    for name in ("refname", "bibname"):
        if has_printed(name):
            return collapse(_PRINTED[name]["text"])
    return default


def keyword_rows() -> dict[str, str]:
    """{name: printed text} of the verified algorithm keyword rows: the `algorithmic*` names (algorithmic, algpseudocode)
    and the algorithm2e keyword commands (rows the stage marked `kind: keyword`: \\KwIn, \\KwRet, a paper's own \\SetKw name)."""
    return {n: collapse(r["text"]) for n, r in _PRINTED.items()
            if (n.startswith("algorithmic") or r.get("kind") == "keyword") and collapse(r.get("text") or "")}


def keyword_words() -> set[str]:
    """Lower-case words of the verified algorithm keywords ("input", "given", "give back", ...): words LaTeX prints in an
    algorithm that the author did not write in the source's body (the definition site is blanked)."""
    out: set[str] = set()
    for text in keyword_rows().values():
        out |= set(re.findall(r"\w+", norm_text(text).casefold()))
    return out


def end_words() -> set[str]:
    """The first word (lower case) of every verified `algorithmicend*` row that prints another word than the default
    ("ende" for `\\algrenewcommand\\algorithmicend{\\textbf{Ende}}`): the word the XML shows where the source has `\\EndFor`."""
    out: set[str] = set()
    for name, text in keyword_rows().items():
        if name.startswith("algorithmicend"):
            w = re.findall(r"\w+", norm_text(text).casefold())
            if w and w[0] != "end":
                out.add(w[0])
    return out


def keyword_defaults() -> dict[str, list[tuple[str, str]]]:
    """{default word, case folded: [(name, the word the paper prints)]} for the verified keyword rows that print another
    word than the package default: what a bold keyword of the XML must not still show."""
    out: dict[str, list[tuple[str, str]]] = {}
    for name, text in keyword_rows().items():
        default = static_word(name)
        if default is not None and norm_text(text) != norm_text(default):
            out.setdefault(norm_text(default).casefold(), []).append((name, text))
    return out


def float_name_rows() -> dict[str, str]:
    """{environment: printed name} of the verified rows for the paper's own float environments (`suppfigurename` ->
    "Supplementary Figure"; the stage marks them `kind: float_name` and `env`)."""
    out = {}
    for r in _PRINTED.values():
        env = str(r.get("env") or "")
        text = collapse(r.get("text") or "")
        if r.get("kind") == "float_name" and env and text:
            out[env] = text
    return out


def custom_float_words() -> list[str]:
    """The verified names of the paper's own float environments ("Supplementary Figure", "Abb. S"), longest first."""
    return sorted(set(float_name_rows().values()), key=len, reverse=True)


def proof_name(default: str = "Proof") -> str:
    """The word a `proof` environment starts with: the verified `proofname` text, else `default`."""
    return printed("proofname", default) or default


def _latex(text: str) -> str | None:
    """A keyword text as a piece of LaTeX inside latexfix's template (a keyword may hold `&`, `%`, `_`, `#`); None for
    a text with braces or a backslash (the template is run through str.format; such a row is not used)."""
    if re.search(r"[{}\\]", text):
        return None
    t = text.replace("*", "")
    return re.sub(r"([&%#_$])", r"\\\1", t)


def algorithm_template(cmd: str, tpl: str) -> str:
    """latexfix's template of algorithmic command `cmd` with the bold words the paper prints. Unchanged unless EVERY
    name the command prints has a verified row (a half-known command keeps the static words: unknown defers)."""
    parts = ALG_PARTS.get(cmd)
    if not parts or not _PRINTED:
        return tpl
    texts = []
    for static_word, name in parts:
        if not has_printed(name):
            return tpl
        texts.append(collapse(_PRINTED[name]["text"]))
    out = tpl
    for (static_word, name), text in zip(parts, texts):
        if f"**{static_word}**" not in out:
            return tpl
        tex = _latex(text)
        if tex is None:
            return tpl
        log_disagreement(name, text, static_word)
        out = out.replace(f"**{static_word}**", f"**{tex}**", 1)
    return out


# ---------------------------------------------------------------------------
# File
# ---------------------------------------------------------------------------

def digest_hash(digest: dict | None) -> str:
    """What the rows depend on: the same digest decisions the counters rows depend on."""
    from src import counters
    return counters.digest_hash(digest)


def style_path(paper_id: str) -> Path:
    from src.common import stage_dir
    return stage_dir(paper_id, "latex_digest", create=False) / STYLE_FILE


def load_valid(paper_id: str, digest: dict | None, flat_sha: str | None = None) -> tuple[dict | None, str]:
    """(file, "") when style.json exists, has this schema and belongs to this digest and source; else (None, why)."""
    path = style_path(paper_id)
    if not path.exists():
        return None, "no style.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "style.json is unreadable"
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        return None, "style.json has another schema version"
    if digest is None:
        return None, "no latex_digest.json"
    if data.get("digest_sha256") != digest_hash(digest):
        return None, "latex_digest.json changed since the style was asked"
    if flat_sha is not None and data.get("main_flat_sha256") not in (None, flat_sha):
        return None, "main_flat.tex changed since the style was asked"
    return data, ""


def register_for_paper(paper_id: str, digest: dict | None) -> dict | None:
    """Stage entry point (called by digest_forms.register_for_paper): set the registry from this paper's style.json
    when it is valid for the stored digest AND the flattened source it was asked about; else clear it (every accessor
    then answers None / the static value)."""
    flat_sha = None
    try:
        from src.common import stage_dir
        flat = stage_dir(paper_id, "sources", create=False) / "main_flat.tex"
        if flat.exists():
            flat_sha = hashlib.sha256(flat.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
    except OSError:
        flat_sha = None
    data, why = load_valid(paper_id, digest, flat_sha)
    if data is None:
        if why not in ("no style.json", "no latex_digest.json"):
            _log_once(f"style: ignored ({why}); re-ask with `python3 -B scripts/digest_style.py {paper_id} --update`")
        clear()
        return None
    cite = data.get("cite_style")
    set_rows(cite if isinstance(cite, dict) else None, data.get("ref_names") or [], data.get("printed_text") or [],
             data.get("dropped") or [])
    return data


# ---------------------------------------------------------------------------
# Status notes
# ---------------------------------------------------------------------------

def notes() -> list[str]:
    """Lines for status.json `notes` (information, no verdict): what the stages could not take from the model."""
    out: list[str] = []
    if not _DROPPED:
        return out
    names = []
    for d in _DROPPED:
        names.append({"cite": "cite_style"}.get(d.get("kind"), str(d.get("counter") or d.get("name") or d.get("kind"))))
    out.append(f"style: {len(_DROPPED)} row(s) did not verify and are not used (the stage keeps its own reading): "
               + ", ".join(names[:12]) + (f" (+{len(names) - 12} more)" if len(names) > 12 else ""))
    return out
