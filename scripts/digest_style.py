#!/usr/bin/env python3
"""03_latex_digest/style.json: the model decides how the paper's CITATIONS print and which WORDS LaTeX prints (the
names `\\autoref` / `\\cref` put before a number, `\\figurename`, `\\abstractname`, `\\refname`, the algorithmic
keywords `\\algorithmicrequire` ...); code builds the candidate list and verifies every answer
(DIGEST_V5_DESIGN.md, Phase 5).

    python3 -B scripts/digest_style.py 1406.2661v1            # ask (paid) unless style.json is valid
    python3 -B scripts/digest_style.py 1406.2661v1 --update   # ask again
    python3 -B scripts/digest_style.py 1406.2661v1 --estimate # candidates, tokens and projected cost; no call
    python3 -B scripts/digest_style.py 1406.2661v1 --no-model # reuse style.json, else skip (LATEX_JATS_NO_MODEL=1 too)
    python3 -B scripts/pipeline.py 1406.2661v1 --only style   # the same, as a pipeline stage

Runs right after latex_digest, facts and counters (pipeline stage `style`, same output folder). One model call per 80
candidates (`item = "style"`), through the same `llm.ask` as latex_digest: thinking level from config.json
(`thinking.per_call.style`), cost ledger, replay of an identical earlier request at $0, fix rounds (a rejected
reply goes back with its problems, at most 3 attempts).

CODE decides what is asked (completeness):

  cite_style   one row when the paper cites (a \\cite-like command or a bibliography).
  ref_names    when the paper uses \\autoref / \\cref: one row per counter the paper has (figure, table, equation,
               the heading levels it uses, appendix, footnote, algorithm, the theorem names of the digest).
  printed_text every name the paper (re)defines with \\renewcommand / \\def / \\algrenewcommand / \\captionsetup
               name=, plus the names the document prints for what it uses (figurename for a figure, abstractname
               for an abstract, refname / bibname for a bibliography, proofname, contentsname, ...) and the
               algorithmic keywords of the commands its algorithms call.

and CHECKS every row against the paper. A witness is always a thing code can see:

  * `source` lines are verbatim in main_flat.tex, a local file or another archive .tex file;
  * where the paper's own text defines the word (\\renewcommand\\figurename{Fig.}, \\def\\figureautorefname{..},
    \\crefname{figure}{..}{..}, \\algrenewcommand\\algorithmicrequire{..}, \\captionsetup{name=..}) the row must say
    the same; a setting inside a group or a definition (babel's \\addto\\captionsngerman) is not read by code: the
    row then needs a verbatim source line AND the word in the arXiv PDF text;
  * a word the paper does not define: equal to the kernel/package default it passes; a different word needs the
    arXiv PDF text to hold it (and origin package / class-knowledge with a reason, the package loaded), since a
    babel language or a class changes the words and only the PDF shows what was printed;
  * cite_style: where code reads the paper's own settings (natbib options, \\bibpunct, \\setcitestyle, biblatex)
    the row must say the same; where code only has a default, a bibitem rule or a .bst name, the row needs a
    verbatim source line or a loaded package, and the PDF's reference list (numbered / author-year) must not
    contradict it.

An empty field or text means `unknown`: the consumer defers to its static reading. A row that fails goes back in a
fix round; a row still failing after the rounds is DROPPED from use (listed under `dropped`), never used.

Output: 03_latex_digest/style.json {schema_version 1, digest_sha256, main_flat_sha256, cite_style, ref_names,
printed_text, dropped, ...}. A changed latex_digest.json (its decisions) or main_flat.tex invalidates the file.
Consumers read it only through src/style.py; a paper without a valid style.json behaves exactly as before.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from pydantic import BaseModel, Field  # noqa: E402

import digest_counters as DC  # noqa: E402  (the shared measuring helpers: depths, verbatim, chunks, hashes)
from src import style as S  # noqa: E402
from src.common import DEFAULT_MODEL, THINKING_LEVELS, need, read_json, rel, stage_dir, write_json  # noqa: E402
from src.config import thinking_for  # noqa: E402
from src.texutil import drop_dead_code, read_arg  # noqa: E402

STEP = "style"
PROMPT_STAGE = "latex_digest/style"
DEFAULT_THINKING = thinking_for(STEP)
THINK_ALLOWANCE = DC.THINK_ALLOWANCE
CANDIDATES_PER_CALL = 80
MAX_ATTEMPTS = 3
TOKENS_PER_ROW = 80
CHAPTER_CLASSES = ("book", "report", "memoir", "scrbook", "scrreprt", "amsbook")   # the fallback of src/class_headings.py

# plain strings, not Literals, for every field that may be empty: Gemini's response schema refuses an enum with an
# empty member ("enum[0]: cannot be empty"). verify() checks the values.
Origin = str


class CiteStyleRow(BaseModel):
    mode: Literal["numeric", "author_year", "alpha", "superscript", "other"] = Field(description=(
        "how a citation prints in the PDF: numeric [1], author_year (Smith, 2020), alpha [Smi20], superscript "
        "(numbers raised), other (anything else: then say nothing more, code keeps its own reading)"))
    open: str = Field(default="", max_length=8, description="the bracket before the group: ( [ { < or empty (superscript)")
    close: str = Field(default="", max_length=8, description="the bracket after the group")
    sep: str = Field(default="", max_length=8, description="between two cited works in one group: , or ;")
    aysep: str = Field(default="", max_length=8, description="author_year only: between the author and the year (, or a blank)")
    source: str = Field(default="", max_length=800, description=(
        "verbatim lines of the paper (or a local file) that set the style: \\usepackage[numbers]{natbib}, "
        "\\bibpunct{(}{)}{;}{a}{,}{,}, \\bibliographystyle{..}; one per line; empty when none"))
    package: str = Field(default="", max_length=80, description=(
        "when no line of the archive shows it: the loaded class or package that decides, exactly as loaded"))
    reason: str = Field(default="", max_length=240, description="package / class knowledge: one line why")


class RefNameRow(BaseModel):
    counter: str = Field(max_length=60, description="the counter (figure, table, equation, section, appendix, ...) exactly as listed")
    autoref: str = Field(default="", max_length=40, description=(
        "the word \\autoref prints before the number (Figure, Abbildung, Fig.); empty = unknown or not asked"))
    cref: str = Field(default="", max_length=40, description="cleveref \\cref singular (fig., figure); empty = unknown / not asked")
    cref_plural: str = Field(default="", max_length=40, description="cleveref \\cref plural (figs.)")
    Cref: str = Field(default="", max_length=40, description="cleveref \\Cref singular (Fig., Figure)")
    Cref_plural: str = Field(default="", max_length=40, description="cleveref \\Cref plural (Figs.)")
    source: str = Field(default="", max_length=600, description=(
        "verbatim line(s) of the paper that set the word (\\def\\figureautorefname{Fig.}, \\crefname{figure}{fig.}{figs.}, "
        "a babel language option); empty when none"))
    origin: Origin = Field(default="", description=(
        "empty when the paper (or hyperref / cleveref's English default) decides; class-knowledge or package when a "
        "class, a package or a babel language decides and the archive does not state the word"))
    package: str = Field(default="", max_length=80, description="origin package: as the document loads it")
    reason: str = Field(default="", max_length=240, description="origin class-knowledge or package: one line why")


class PrintedTextRow(BaseModel):
    name: str = Field(max_length=60, description="the LaTeX name without backslash (figurename, algorithmicrequire), exactly as listed")
    text: str = Field(default="", max_length=80, description=(
        "the words LaTeX prints for it in this paper, plain text (Input:, Fig., Abbildung); empty = unknown, code keeps its reading"))
    source: str = Field(default="", max_length=600, description=(
        "verbatim line(s) of the paper that define it (\\renewcommand\\figurename{Fig.}, \\algrenewcommand\\algorithmicrequire"
        "{\\textbf{Input:}}); empty when none"))
    origin: Origin = Field(default="", description=(
        "empty when the paper or LaTeX's English default decides; class-knowledge or package when a class, a package or "
        "a babel language decides and the archive does not state the word"))
    package: str = Field(default="", max_length=80, description="origin package: as the document loads it")
    reason: str = Field(default="", max_length=240, description="origin class-knowledge or package: one line why")


class DigestStyle(BaseModel):
    cite_style: CiteStyleRow | None = None
    ref_names: list[RefNameRow] = Field(default_factory=list)
    printed_text: list[PrintedTextRow] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# What the paper contains (code's measurement)
# ---------------------------------------------------------------------------

CITE_USE_RE = re.compile(r"\\[A-Za-z]*cite[A-Za-z]*\*?(?![A-Za-z@])|\\nocite\b|\\begin\s*\{thebibliography\}|\\bibliography\s*\{|\\printbibliography")
AUTOREF_RE = re.compile(r"\\[Aa]utoref(?![A-Za-z@])")
CREF_RE = re.compile(r"\\(?:[cC]ref(?:range)?|labelcref|namecref|nameCref|lcnamecref|cpageref|Cpageref)\*?(?![A-Za-z@])")
LANG_RE = re.compile(r"\\(?:usepackage|RequirePackage)\s*(?:\[[^\]]*\])?\s*\{[^}]*\b(?:babel|polyglossia|ngerman|german|french|spanish|russian|"
                     r"italian|portuguese|greek|dutch|czech|polish|turkish|swedish|danish|norsk|finnish)\b[^}]*\}"
                     r"|\\(?:selectlanguage|setdefaultlanguage|setmainlanguage|setotherlanguage|foreignlanguage)\s*(?:\[[^\]]*\])?\s*\{[^}]*\}")
DOCCLASS_RE = DC.DOCCLASS_RE

# names printed for what the document uses: (name, regex that finds the use)
USE_RES = [
    ("figurename", r"\\begin\s*\{(?:figure|wrapfigure|sidewaysfigure|SCfigure)\*?\}|\\captionof\s*\{figure\}"),
    ("tablename", r"\\begin\s*\{(?:table|wraptable|sidewaystable|longtable)\*?\}|\\captionof\s*\{table\}"),
    ("abstractname", r"\\begin\s*\{abstract\}|\\abstract(?![A-Za-z@])"),
    ("proofname", r"\\begin\s*\{proof\}"),
    ("contentsname", r"\\tableofcontents(?![A-Za-z@])"),
    ("listfigurename", r"\\listoffigures(?![A-Za-z@])"),
    ("listtablename", r"\\listoftables(?![A-Za-z@])"),
    ("lstlistingname", r"\\begin\s*\{lstlisting\}|\\lstinputlisting(?![A-Za-z@])"),
]
BIBLIOGRAPHY_USE_RE = re.compile(r"\\bibliography\s*\{|\\begin\s*\{thebibliography\}|\\printbibliography")
# algorithm2e: \SetKw{Name}{word}, \SetKwInput{Name}{word}, \SetKwInOut{Name}{word} (the word is what the command prints; the
# input / output commands add a colon of their own); the predefined commands are S.STATIC_ALG2E
ALG2E_DEF_RE = re.compile(r"\\SetKw(Input|InOut)?\*?\s*\{\s*\\?([A-Za-z]+)\s*\}\s*(?=\{)")
ALGPSEUDO_PKGS = ("algpseudocode", "algorithmicx", "algpseudocodex")
ALGORITHMIC_ENV_RE = re.compile(r"\\begin\s*\{algorithmic\}(?:\[[^\]]*\])?(.*?)\\end\s*\{algorithmic\}", re.S)
DEF_FORMS = r"renewcommand|newcommand|providecommand|DeclareRobustCommand|def|gdef|edef|xdef|algrenewcommand|algnewcommand|algdef"
REDEFINED_RE = re.compile(r"\\(" + DEF_FORMS + r")(\*?)\s*\{?\s*\\((?:[A-Za-z]+name|algorithmic[A-Za-z]+))\}?(?![A-Za-z@])")
CAPTIONSETUP_RE = re.compile(r"\\captionsetup\s*(?:\[([^\]]*)\])?\s*\{")
HEADING_USE = {"section": r"\\section(?![A-Za-z@])", "subsection": r"\\subsection(?![A-Za-z@])",
               "subsubsection": r"\\subsubsection(?![A-Za-z@])", "paragraph": r"\\paragraph(?![A-Za-z@])"}
MARKUP_RE = re.compile(r"\\(?:textbf|textit|textsc|textrm|textsf|texttt|emph|text|mbox|textnormal|textup|textsl|mathrm|"
                       r"mathbf|bfseries|itshape|scshape|rmfamily|sffamily|ttfamily|normalfont|upshape|slshape|mdseries)"
                       r"(?![A-Za-z@])\s*")


_ACCENT_MARKS = {'"': "\u0308", "'": "\u0301", "`": "\u0300", "^": "\u0302", "~": "\u0303", "=": "\u0304", ".": "\u0307",
                 "c": "\u0327", "v": "\u030c", "u": "\u0306", "H": "\u030b", "k": "\u0328", "r": "\u030a"}
_ACCENT_RE = re.compile(r"\\([\"'`^~=.])\s*(?:\{\s*(\\?[A-Za-z])\s*\}|(\\?[A-Za-z]))|\\([cvuHkr])(?:\s+|(?=\{))(?:\{\s*([A-Za-z])\s*\}|([A-Za-z]))")
_LETTER_COMMANDS = {"ss": "\u00df", "o": "\u00f8", "O": "\u00d8", "ae": "\u00e6", "AE": "\u00c6", "oe": "\u0153", "OE": "\u0152",
                    "aa": "\u00e5", "AA": "\u00c5", "l": "\u0142", "L": "\u0141", "i": "i", "j": "j"}


def tex_accents(text: str) -> str:
    """TeX accent commands as the letters they print (\\"u -> ü, \\'{e} -> é, \\c c -> ç, \\ss -> ß): a word of a
    definition written for an 8-bit-free source (`zur\\"uck`) is the plain word it prints."""
    def acc(m: re.Match) -> str:
        mark, base = (m.group(1), m.group(2) or m.group(3)) if m.group(1) else (m.group(4), m.group(5) or m.group(6))
        base = _LETTER_COMMANDS.get(base.lstrip("\\"), base.lstrip("\\")) if base.startswith("\\") else base
        return unicodedata.normalize("NFC", base + _ACCENT_MARKS[mark])

    t = _ACCENT_RE.sub(acc, text)
    return re.sub(r"\\(ss|ae|AE|oe|OE|aa|AA|o|O|l|L)(?![A-Za-z])(?:\{\})?\s?", lambda m: _LETTER_COMMANDS[m.group(1)], t)


def plain_value(body: str | None) -> str | None:
    """The printed text of a definition body ({\\textbf{Input:}} -> "Input:"), None when it holds anything code cannot read
    as plain words (another macro, math, an argument). TeX accents are letters (`zur\\"uck` -> "zurück")."""
    if body is None:
        return None
    t = MARKUP_RE.sub("", tex_accents(body))
    t = t.replace("\\ ", " ").replace("\\,", " ").replace("~", " ")
    t = re.sub(r"\\([&%#_$])", r"\1", t)
    if "\\" in t or "#" in t or "$" in t:
        return None
    t = S.norm_text(t.replace("{", "").replace("}", ""))
    return t or None


@dataclass
class Measured:
    value: str | None = None
    status: str = "default"    # default | source | unmeasurable
    sites: list[str] = field(default_factory=list)
    why: str = ""


@dataclass
class PrintCand:
    name: str
    why: str                   # what asked for it: "redefined in the paper", "figure floats", "\REQUIRE", ...
    count: int = 0
    measured: Measured = field(default_factory=Measured)
    kind: str = "name"         # name | keyword (an algorithm keyword) | float_name (the paper's own float environment)
    default: str | None = None # the default code knows when it is not in the static tables (a custom float's declared name)
    env: str = ""              # float_name: the environment


@dataclass
class RefCand:
    counter: str
    forms: tuple[str, ...]     # autoref | cref
    uses: int = 0
    static_auto: str | None = None
    static_cref: tuple | None = None
    auto_sites: list[str] = field(default_factory=list)   # verbatim definitions of the source
    cref_sites: list[str] = field(default_factory=list)
    auto_src: str | None = None                           # the source's own word
    cref_src: tuple | None = None                         # (lower, upper) pair of tuples from \crefname / \Crefname


@dataclass
class Paper:
    flat: str
    text: str
    body_at: int
    corpus: list[str]
    load_names: dict[str, str]
    doc_class_line: str
    chapters: bool
    pdf: str | None
    cite: bool                                  # a cite_style row is asked
    static_cite: object | None                  # citestyle.CiteStyle: code's own reading
    n_refs: int
    refs: dict[str, RefCand]
    prints: dict[str, PrintCand]
    uses_autoref: bool
    uses_cref: bool
    lang_lines: list[str]
    language: dict             # src/style.py language_reading: main language, others, systems, verbatim lines
    heading_why: str           # why the reference-list heading is refname / bibname (the class file, or the fallback list)
    bibitem_labels: list[str]
    local_files: list[str]


def _strip_for_scan(flat: str) -> str:
    return DC._strip_for_scan(flat)


def read_definition(text: str, m: re.Match, depths: dict[int, int]) -> tuple[str | None, bool, bool, str]:
    """(plain value or None, nested, unparsed, verbatim site) of one definition match of a name."""
    j = m.end()
    k = j
    while k < len(text) and text[k] in " \t\n":
        k += 1
    kind = m.group(1)
    nested = depths.get(m.start(), 0) > 0
    if (k < len(text) and text[k] == "[") or (kind in ("def", "gdef", "xdef", "edef") and k < len(text) and text[k] == "#"):
        return None, nested, True, text[m.start():j]
    body, end = read_arg(text, j)
    if body is None:
        return None, nested, True, text[m.start():j]
    return plain_value(body), nested, False, text[m.start():end]


def measure_name(paper_text: str, name: str, region_pos: int | None = None, kind_of: str | None = None) -> Measured:
    """What the paper's own text says `\\<name>` prints: the last plain definition (renewcommand, def, algrenewcommand,
    \\captionsetup name=), `unmeasurable` when a definition stands inside a group or a definition (babel's
    \\addto\\captionsngerman) or is not plain words. `kind_of`: the float type whose `\\captionsetup[type]{name=}` sets
    this name (figure / table for \\figurename / \\tablename, the environment of a custom float's name)."""
    rx = re.compile(r"\\(" + DEF_FORMS + r")(\*?)\s*\{?\s*\\" + re.escape(name) + r"\}?(?![A-Za-z@])")
    found = list(rx.finditer(paper_text))
    kind_of = kind_of or {"figurename": "figure", "tablename": "table"}.get(name)
    cap_hits: list[tuple[int, str | None, str]] = []
    if kind_of:
        for m in CAPTIONSETUP_RE.finditer(paper_text):
            target = (m.group(1) or "").strip()
            if target and target not in (kind_of, "figure,table", "table,figure"):
                continue
            body, end = read_arg(paper_text, m.end() - 1)
            if body is None:
                continue
            nm = re.search(r"(?:^|,)\s*name\s*=\s*(\{[^{}]*\}|[^,{}]*)", body)
            if nm:
                cap_hits.append((m.start(), plain_value(nm.group(1).strip().strip("{}")), paper_text[m.start():end]))
    if not found and not cap_hits:
        return Measured()
    depths = DC._depths(paper_text, [m.start() for m in found])
    result = Measured(status="source")
    items: list[tuple[int, str | None, bool, bool, str]] = []
    for m in found:
        value, nested, unparsed, site = read_definition(paper_text, m, depths)
        items.append((m.start(), value, nested, unparsed, site))
    for pos, value, site in cap_hits:
        items.append((pos, value, False, False, site))
    items.sort(key=lambda x: x[0])
    for pos, value, nested, unparsed, site in items:
        result.sites.append(site)
        if nested:
            result.status, result.why = "unmeasurable", f"{DC.collapse(site)[:60]} stands inside a group or a definition"
        elif unparsed or value is None:
            result.status, result.why = "unmeasurable", f"{DC.collapse(site)[:60]} is not plain words code reads"
        elif result.status != "unmeasurable":
            result.value = value
    if result.status == "unmeasurable":
        result.value = None
    return result


def measure_composed(paper_text: str, name: str) -> Measured | None:
    """algpseudocode / algorithmicx print `\\EndIf` as `\\algorithmicend\\ \\algorithmicif`: the printed text of a composed
    keyword is its parts' printed texts, each the paper's definition or the package default. None for a name that is not
    composed. `unmeasurable` when a part is."""
    parts = S.ALG_COMPOSED.get(name)
    if not parts:
        return None
    words: list[str] = []
    sites: list[str] = []
    changed = False
    for part in parts:
        m = measure_name(paper_text, part)
        if m.status == "unmeasurable":
            return Measured(status="unmeasurable", sites=m.sites, why=f"a part of it (\\{part}): {m.why}")
        if m.status == "source" and m.value is not None:
            words.append(m.value)
            sites += m.sites
            changed = True
        else:
            words.append(S.STATIC_PRINTED[part])
    if not changed:
        return Measured()
    return Measured(value=" ".join(words), status="source", sites=sites)


def measure_alg2e(paper_text: str, name: str) -> Measured:
    """What `\\<name>` (an algorithm2e keyword command) prints, from the paper's own \\SetKw / \\SetKwInput / \\SetKwInOut
    definition: the last plain one; `unmeasurable` for a definition in a group or one that is not plain words."""
    found = [m for m in ALG2E_DEF_RE.finditer(paper_text) if m.group(2) == name]
    if not found:
        return Measured()
    depths = DC._depths(paper_text, [m.start() for m in found])
    result = Measured(status="source")
    for m in found:
        word, end = read_arg(paper_text, m.end())
        site = paper_text[m.start():end] if word is not None else paper_text[m.start():m.end()]
        value = plain_value(word)
        result.sites.append(site)
        if depths.get(m.start(), 0) > 0:
            result.status, result.why = "unmeasurable", f"{DC.collapse(site)[:60]} stands inside a group or a definition"
        elif value is None:
            result.status, result.why = "unmeasurable", f"{DC.collapse(site)[:60]} is not plain words code reads"
        elif result.status != "unmeasurable":
            result.value = value
    if result.status == "unmeasurable":
        result.value = None
    return result


def alg2e_names(body: str, text: str) -> dict[str, int]:
    """{keyword command: uses} of the algorithm2e commands the algorithms call: the predefined ones, and every name the
    paper defines with \\SetKw / \\SetKwInput / \\SetKwInOut that the body calls."""
    names = set(S.STATIC_ALG2E) | {m.group(2) for m in ALG2E_DEF_RE.finditer(text)}
    out: dict[str, int] = {}
    for n in sorted(names):
        k = len(re.findall(r"\\" + re.escape(n) + r"(?![A-Za-z@])", body))
        if k:
            out[n] = k
    return out


def build_paper(pid: str) -> tuple[Paper, dict, str, Path | None, dict[str, str]]:
    """(measured paper, digest, flat text, files_dir, local_texts) for the stored digest."""
    import latex_digest as D  # noqa: PLC0415
    from src import citestyle, digest_forms, refnames  # noqa: PLC0415
    digest_forms.register_for_paper(pid)   # the digest's conditionals: the text below is the typeset branch
    S.clear()                              # code reads the raw source here, not through an earlier answer
    flat = need(stage_dir(pid, "sources", create=False) / "main_flat.tex", "sources").read_text(encoding="utf-8")
    files_dir = stage_dir(pid, "sources", create=False) / "files"
    files_dir = files_dir if files_dir.is_dir() else None
    digest = read_json(need(stage_dir(pid, "latex_digest", create=False) / "latex_digest.json", "latex_digest"))
    local_texts = D.file_texts(flat, files_dir)
    loaded = set(D.scan_loaded_files(flat, files_dir))
    load_names = D.load_command_names(flat, local_texts, loaded)
    text = drop_dead_code(_strip_for_scan(flat))
    body_m = re.search(r"\\begin\s*\{document\}", text)
    body_at = body_m.start() if body_m else 0
    body = text[body_at:]
    others = D.other_tex_not_inlined(files_dir)
    corpus = [DC.collapse(flat)] + [DC.collapse(t) for t in local_texts.values()] + [DC.collapse(t) for _n, t in others]
    dm = DOCCLASS_RE.search(text)
    docname = (dm.group(2).strip() if dm else "").lower()
    from src import class_headings  # noqa: PLC0415
    from src.float_counters import documentclass_of  # noqa: PLC0415
    doc_cls, doc_opts = documentclass_of(text)
    chapters, heading_why = class_headings.uses_bibname(doc_cls if dm else "", doc_opts, files_dir)   # the class file decides, the list of chapter classes only falls back

    cite = bool(CITE_USE_RE.search(body))
    static_cite = citestyle.detect(flat, files_dir) if cite else None
    bibitems = citestyle._extract_bibitems(flat)
    labels = [str(b.get("raw_opt") or "") for b in bibitems if b.get("raw_opt")][:5]
    import digest_facts as F  # noqa: PLC0415
    n_refs = len(bibitems) or len(F.bib_key_set(flat, files_dir))

    uses_autoref = bool(AUTOREF_RE.search(body))
    uses_cref = bool(CREF_RE.search(body))
    refs: dict[str, RefCand] = {}
    if uses_autoref or uses_cref:
        counters: dict[str, int] = {}
        for counter, rx in DC.STD_FLOATS.items():
            if counter in ("figure", "table", "equation", "footnote"):
                n = len(re.findall(rx, body))
                if n:
                    counters[counter] = n
        for counter, rx in HEADING_USE.items():
            n = len(re.findall(rx, body))
            if n:
                counters[counter] = n
        if DC.APPENDIX_RE.search(body):
            counters["appendix"] = 1
        if re.search(r"\\begin\s*\{algorithm\*?\}", body):
            counters["algorithm"] = len(re.findall(r"\\begin\s*\{algorithm\*?\}", body))
        if uses_cref:
            for t in digest.get("theorems") or []:
                if isinstance(t, dict) and t.get("numbered") is not False:
                    pn = str(t.get("printed_name") or t.get("env") or "").strip().lower()
                    if pn and re.fullmatch(r"[a-z][a-z ]*", pn):
                        counters.setdefault(pn, 0)
        forms = tuple(f for f, on in (("autoref", uses_autoref), ("cref", uses_cref)) if on)
        auto_static = refnames.static_autoref_names(flat)
        cref_static = refnames.static_cleveref_names(flat)
        auto_src = refnames.source_autoref_names(text)
        lower_src, upper_src = refnames.source_crefnames(text)
        for counter, n in counters.items():
            c = RefCand(counter, forms, n)
            c.static_auto = auto_static.get(counter)
            c.static_cref = cref_static.get(counter)
            if counter in auto_src:
                c.auto_src, c.auto_sites = auto_src[counter]
            if counter in lower_src or counter in upper_src:
                c.cref_src = (lower_src.get(counter), upper_src.get(counter))
                c.cref_sites = [x for x in (refnames.crefname_site(text, counter),) if x]
            refs[counter] = c

    prints: dict[str, PrintCand] = {}

    def want(name: str, why: str, count: int = 0) -> None:
        cand = prints.setdefault(name, PrintCand(name, why, 0))
        cand.count += count

    for m in REDEFINED_RE.finditer(text):
        name, form = m.group(3), m.group(1)
        if name.endswith("autorefname") or name.endswith("crefname") or name.endswith("Crefname"):
            continue
        if name in S.STATIC_PRINTED or form in ("renewcommand", "algrenewcommand"):
            want(name, "the paper redefines it", 1)
    for m in CAPTIONSETUP_RE.finditer(text):
        body, _end = read_arg(text, m.end() - 1)
        if body and re.search(r"(?:^|,)\s*name\s*=", body):
            target = (m.group(1) or "").strip()
            for nm, kind in (("figurename", "figure"), ("tablename", "table")):
                if not target or kind in target:
                    want(nm, "\\captionsetup name= sets it", 1)
    for name, rx in USE_RES:
        n = len(re.findall(rx, body))
        if n:
            want(name, "the document prints it for what it uses", n)
    if BIBLIOGRAPHY_USE_RE.search(body):
        want("bibname" if chapters else "refname", "the document prints the heading of its reference list", 1)
    alg_cmds: dict[str, int] = {}
    from src import latexfix  # noqa: PLC0415
    for env in ALGORITHMIC_ENV_RE.finditer(body):
        for m in latexfix._CMD.finditer(env.group(1)):
            alg_cmds[m.group(1).lower()] = alg_cmds.get(m.group(1).lower(), 0) + 1
    for cmd, n in sorted(alg_cmds.items()):
        for _word, name in S.ALG_PARTS.get(cmd, ()):
            want(name, f"an algorithm calls \\{cmd.upper() if cmd in ('require', 'ensure') else cmd}", n)
    alg2e = "algorithm2e" in load_names
    algpseudo = any(p in load_names for p in ALGPSEUDO_PKGS)
    for name, n in (alg2e_names(body, text).items() if alg2e else ()):   # algorithm2e: \KwIn, \KwRet, a \SetKw name the body calls
        want(name, "an algorithm2e keyword command", n)
        prints[name].kind = "keyword"
    from src.digest_forms import registered_float_envs  # noqa: PLC0415
    for env, info in sorted(registered_float_envs().items()):   # the paper's own float environments print a name of their own
        if re.fullmatch(r"[A-Za-z]+", env) and info.get("label"):
            n = len(re.findall(r"\\begin\s*\{" + re.escape(env) + r"\*?\}", body))
            if n:
                want(env + "name", "the document's own float environment prints its name", n)
                cand = prints[env + "name"]
                cand.kind, cand.env, cand.default = "float_name", env, str(info["label"])
    for name, cand in prints.items():
        if name.startswith("algorithmic") and cand.kind == "name":
            cand.kind = "keyword"
        if cand.kind == "float_name":
            cand.measured = measure_name(text, name, kind_of=cand.env)
        elif cand.kind == "keyword" and not name.startswith("algorithmic"):
            cand.measured = measure_alg2e(text, name)
        else:
            composed = measure_composed(text, name) if algpseudo else None
            cand.measured = composed if composed is not None else measure_name(text, name)

    lang_lines = [DC.collapse(m.group(0)) for m in LANG_RE.finditer(text)][:8]
    language = S.language_reading(text)
    local_names = sorted(p.name for p in files_dir.rglob("*") if p.is_file())[:120] if files_dir else []
    paper = Paper(flat=flat, text=text, body_at=body_at, corpus=corpus, load_names=load_names,
                  doc_class_line=DC.collapse(dm.group(0)) if dm else "", chapters=chapters, pdf=S.pdf_text(pid),
                  cite=cite, static_cite=static_cite, n_refs=n_refs, refs=refs, prints=prints,
                  uses_autoref=uses_autoref, uses_cref=uses_cref, lang_lines=lang_lines, language=language,
                  heading_why=heading_why, bibitem_labels=labels, local_files=local_names)
    return paper, digest, flat, files_dir, local_texts


def candidate_keys(paper: Paper) -> list[tuple]:
    out: list[tuple] = []
    if paper.cite:
        out.append(("cite",))
    order = ["figure", "table", "equation", "section", "subsection", "subsubsection", "paragraph", "appendix", "footnote", "algorithm"]
    key = lambda c: (order.index(c), c) if c in order else (len(order), c)  # noqa: E731
    out += [("ref", c) for c in sorted(paper.refs, key=key)]
    out += [("print", n) for n in sorted(paper.prints)]
    return out


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

SHAPE_RE = re.compile(r"[^\w\\{}$#^_&%~]{0,8}")


def source_lines(source: str) -> list[str]:
    return DC.source_lines(source)


def source_problems(lab: str, source: str, paper: Paper) -> list[str]:
    bad = [ln for ln in source_lines(source) if not DC.verbatim(ln, paper)]
    return [f"{lab}: source is not verbatim in main_flat.tex or an archive file: {bad[0][:80]!r}"] if bad else []


def origin_problems(lab: str, r, paper: Paper) -> list[str]:
    probs: list[str] = []
    if r.origin not in S.ORIGINS:
        probs.append(f"{lab}: origin must be empty (the paper or the English default decides), class-knowledge or package, not {r.origin!r}")
    if r.origin == "package":
        pkg = (r.package or "").strip()
        if not pkg:
            probs.append(f"{lab}: origin package needs the package name")
        elif pkg not in paper.load_names:
            probs.append(f"{lab}: package {pkg!r} is not loaded by \\documentclass, \\usepackage or \\RequirePackage")
    if r.origin in ("class-knowledge", "package") and not (r.reason or "").strip():
        probs.append(f"{lab}: origin {r.origin} needs a one-line reason")
    return probs


def cite_problems(r: CiteStyleRow, paper: Paper) -> tuple[list[str], str, str]:
    lab = "cite_style"
    probs: list[str] = []
    for field_name in ("open", "close", "sep", "aysep"):
        v = getattr(r, field_name)
        if not SHAPE_RE.fullmatch(v):
            probs.append(f"{lab}: {field_name} {v!r} must be punctuation only (a bracket, a comma, a semicolon, blanks)")
    if r.mode == "other":
        return probs, "mode other: code keeps its own reading", ""
    if r.mode == "superscript" and (r.open.strip() or r.close.strip()):
        probs.append(f"{lab}: superscript citations print no brackets; open and close must be empty")
    probs += source_problems(lab, r.source, paper)
    static = paper.static_cite
    firm = static is not None and S.evidence_is_firm(static.evidence)
    witness, warning = "", ""
    if static is not None:
        smode = {v: k for k, v in S.STATIC_MODE.items()}.get(static.mode)
        if firm:
            if smode is not None and r.mode != smode:
                probs.append(f"{lab}: the paper's own settings make the style {smode} ({'; '.join(static.evidence[:2])}); "
                             f"the row says {r.mode}")
            elif smode is not None and (r.open, r.close) != (static.open, static.close):
                probs.append(f"{lab}: the paper's own settings give the brackets {static.open!r} {static.close!r} "
                             f"({'; '.join(static.evidence[:2])}); the row says {r.open!r} {r.close!r}")
            elif smode is not None and r.sep.strip() and S._sep(r.sep, static.mode) != static.sep:
                probs.append(f"{lab}: the paper's own settings give the separator {static.sep!r} "
                             f"({'; '.join(static.evidence[:2])}); the row says {r.sep!r}")
            elif smode is not None:
                witness = "as code reads the paper's settings: " + "; ".join(static.evidence[:2])
    if not witness:
        if source_lines(r.source):
            witness = "verbatim source: " + DC.collapse(source_lines(r.source)[0])[:80]
        elif (r.package or "").strip():
            pkg = r.package.strip()
            if pkg not in paper.load_names:
                probs.append(f"{lab}: package {pkg!r} is not loaded by \\documentclass, \\usepackage or \\RequirePackage")
            elif not (r.reason or "").strip():
                probs.append(f"{lab}: a package row needs a one-line reason")
            else:
                witness = f"package {pkg} (knowledge, not in the archive)"
        else:
            probs.append(f"{lab}: nothing the paper shows decides this; give the verbatim source lines (natbib options, "
                         f"\\bibpunct, \\bibliographystyle, a local .bst) or the loaded package, else answer mode other")
    if paper.pdf is not None and paper.n_refs:
        import fidelity  # noqa: PLC0415
        p_mode, p_reason = fidelity._pdf_cite_mode(paper.pdf, paper.n_refs)
        want = {"numeric": "numeric", "superscript": "numeric", "author_year": "authoryear"}.get(r.mode)
        if p_mode in ("numeric", "authoryear") and want and want != p_mode:
            probs.append(f"{lab}: the arXiv PDF's reference list is {p_mode} ({p_reason}); the row says {r.mode}")
        elif p_mode in ("numeric", "authoryear") and want == p_mode and witness:
            witness += f"; PDF agrees ({p_reason})"
        elif witness and not firm:
            warning = f"the PDF could not confirm the style ({p_reason}); the {'package' if r.package else 'source line'} is the evidence"
    elif witness and not firm:
        warning = "no PDF text to confirm the style"
    return probs, witness, warning


def value_matches(row_value: str, source_value: str | None) -> bool:
    return S.norm_text(row_value) == S.norm_text(source_value or "")


def ref_problems(r: RefNameRow, cand: RefCand, paper: Paper) -> tuple[list[str], str, str]:
    lab = f"ref_names {cand.counter}"
    probs = origin_problems(lab, r, paper) + source_problems(lab, r.source, paper)
    fields = {"autoref": r.autoref, "cref": r.cref, "cref_plural": r.cref_plural, "Cref": r.Cref, "Cref_plural": r.Cref_plural}
    for f, v in fields.items():
        if v.strip() and not re.fullmatch(r"[^\\{}$#]{1,40}", v.strip()):
            probs.append(f"{lab}: {f} {v!r} must be plain words (no TeX)")
    if r.autoref.strip() and "autoref" not in cand.forms:
        probs.append(f"{lab}: autoref given but the paper never uses \\autoref; leave it empty")
    if any(fields[f].strip() for f in ("cref", "cref_plural", "Cref", "Cref_plural")) and "cref" not in cand.forms:
        probs.append(f"{lab}: cref forms given but the paper never uses \\cref / \\Cref; leave them empty")
    if bool(r.cref.strip()) != bool(r.cref_plural.strip()):
        probs.append(f"{lab}: cref and cref_plural go together (both or neither)")
    if bool(r.Cref.strip()) != bool(r.Cref_plural.strip()):
        probs.append(f"{lab}: Cref and Cref_plural go together (both or neither)")
    witnesses: list[str] = []
    warns: list[str] = []
    if r.autoref.strip() and "autoref" in cand.forms:
        w, p, wa = _word_check(lab + " autoref", [r.autoref], [cand.static_auto] if cand.static_auto else [],
                               [cand.auto_src] if cand.auto_src is not None else None, cand.auto_sites, r, paper)
        probs += p
        witnesses += w
        warns += wa
    for f, static_idx, src_idx in (("cref", 0, 0), ("Cref", 0, 1)):
        if not (fields[f].strip() and "cref" in cand.forms):
            continue
        plural = fields[f + "_plural"]
        row = [fields[f], plural]
        stat = list((cand.static_cref or {}).get(f) or ())
        src_pair = (cand.cref_src or (None, None))[src_idx]
        w, p, wa = _word_check(f"{lab} {f}", row, stat, list(src_pair) if src_pair else None, cand.cref_sites, r, paper, plural_free=True)
        probs += p
        witnesses += w
        warns += wa
    return probs, "; ".join(witnesses), "; ".join(warns)


def language_of(paper: Paper) -> tuple[str | None, str]:
    """(the main language the source selects when it is not English, the verbatim line that selects it)."""
    lang = (paper.language or {}).get("main")
    if not lang or lang == "english":
        return None, ""
    lines = (paper.language or {}).get("lines") or []
    return lang, (lines[0] if lines else "")


def _word_check(lab: str, row: list[str], static: list[str], src: list[str] | None, sites: list[str], r, paper: Paper,
                plural_free: bool = False) -> tuple[list[str], list[str], list[str]]:
    """(witnesses, problems, warnings) for the words of one reference-name field. `src`: the paper's own words (None:
    the paper does not define them); `static`: the default / option reading of code. A babel / polyglossia language the
    source selects (`language_of`) makes the English default doubtful (the PDF must hold it) and a different word
    plausible (the PDF must hold it, no origin needed). A plural form is witnessed by the PDF too: a plural word standing
    before a number is evidence of its own, and the only evidence when the paper cites one float at a time or only several."""
    row = [S.norm_text(x) for x in row]
    if src is not None:
        want = [S.norm_text(x) for x in src]
        if row != want and row[:len(want)] != want:
            return [], [f"{lab}: the paper defines it as {want} ({'; '.join(DC.collapse(s)[:70] for s in sites[:2])}); the row says {row}"], []
        return [f"{lab}: as the paper defines it"], [], []
    lang, lang_line = language_of(paper)
    plural = row[1] if plural_free and len(row) > 1 and row[1] else ""

    def seen(word: str) -> bool:
        return bool(word) and paper.pdf is not None and S.word_before_number(paper.pdf, word)

    if static and row == [S.norm_text(x) for x in static]:
        if lang and paper.pdf is not None and not seen(row[0]) and not seen(plural):
            return [], [f"{lab}: the source selects the language {lang} ({lang_line}), and the English default {row[0]!r} does not stand "
                        f"before a number anywhere in the arXiv PDF text; give the word the PDF prints, or leave the field empty"], []
        return [f"{lab}: same as the default code reads"], [], []
    # a word the paper does not define and the default does not give: a language, a class or a package decided it
    if not r.origin and not source_lines(r.source) and not lang:
        return [], [f"{lab}: {row} is not what hyperref / cleveref print by default ({static or 'unknown'}) and the paper does not "
                    f"define it; give origin class-knowledge / package with a reason (a babel language is a package), "
                    f"a verbatim source line, or leave the field empty"], []
    if paper.pdf is None:
        return [], [f"{lab}: {row[0]!r} differs from the default and there is no arXiv PDF text to confirm it; leave the field empty"], []
    if not seen(row[0]) and not seen(plural):
        return [], [f"{lab}: {row[0]!r} does not stand before a number anywhere in the arXiv PDF text; the PDF is the evidence, "
                    f"leave the field empty when you cannot find the word printed"], []
    by = f" (language {lang}: {lang_line})" if lang and not r.origin and not source_lines(r.source) else ""
    witnesses, warns = [], []
    if seen(row[0]):
        witnesses.append(f"{lab}: {row[0]!r} stands before a number in the arXiv PDF{by}")
    if plural and seen(plural):
        witnesses.append(f"{lab}: plural {plural!r} stands before a number in the arXiv PDF" if plural != row[0]
                         else f"{lab}: the plural is the same word")
    elif plural:
        warns.append(f"{lab}: plural {plural!r} not seen in the PDF" + (" (singular is)" if seen(row[0]) else ""))
    if not seen(row[0]):
        witnesses.append(f"{lab}: the singular {row[0]!r} is not used before a number; the plural is the evidence")
    return witnesses, [], warns


def print_problems(r: PrintedTextRow, cand: PrintCand, paper: Paper) -> tuple[list[str], str, str]:
    lab = f"printed_text {cand.name}"
    probs = origin_problems(lab, r, paper) + source_problems(lab, r.source, paper)
    text = S.norm_text(r.text)
    if not text:
        return probs, "", ""
    if len(text) > 80 or re.search(r"[\\{}$#]", text):
        probs.append(f"{lab}: text {r.text!r} must be the plain printed words (no TeX, at most 80 characters)")
        return probs, "", ""
    m = cand.measured
    static = cand.default if cand.default is not None else S.static_word(cand.name)
    lang, lang_line = language_of(paper)
    own = bool(r.origin or source_lines(r.source))
    witness, warning = "", ""
    if m.status == "source":
        if S.norm_text(text) != S.norm_text(m.value or ""):
            probs.append(f"{lab}: the paper's own text makes it print {m.value!r} ({'; '.join(DC.collapse(s)[:70] for s in m.sites[:3])}); "
                         f"the row says {text!r}")
        else:
            witness = f"as the paper defines it: {DC.collapse(m.sites[-1])[:80]}"
    elif m.status == "default":
        if static is not None and text == S.norm_text(static):
            caption_name = cand.name in ("figurename", "tablename") or cand.kind == "float_name"
            seen = (S.caption_word_in_pdf(paper.pdf, text) if caption_name else S.in_pdf(paper.pdf, text)) if paper.pdf is not None else True
            if lang and not seen:
                probs.append(f"{lab}: the source selects the language {lang} ({lang_line}) and the English default {text!r} is not "
                             f"{'the start of a caption line in' if caption_name else 'in'} the arXiv PDF text; the PDF is the evidence, "
                             f"give the words it prints or leave text empty")
            else:
                witness = "the English default; nothing in the paper changes it"
        elif not own and not lang:
            probs.append(f"{lab}: nothing in the paper defines it, so it prints the default ({static or 'unknown'}); a different word "
                         f"({text!r}) needs origin class-knowledge / package with a reason (a babel language is a package) or a "
                         f"verbatim source line, and it must stand in the arXiv PDF; else leave text empty")
        elif paper.pdf is None:
            probs.append(f"{lab}: {text!r} differs from the default ({static or 'unknown'}) and there is no arXiv PDF text to confirm it; "
                         f"leave text empty")
        elif not S.in_pdf(paper.pdf, text):
            probs.append(f"{lab}: {text!r} is not in the arXiv PDF text; the PDF is the evidence, leave text empty when you cannot "
                         f"find the words printed")
        else:
            witness = f"{text!r} stands in the arXiv PDF" + (f" (language {lang}: {lang_line})" if lang and not own else "")
    else:  # unmeasurable
        if not own and not (lang and paper.pdf is not None):
            probs.append(f"{lab}: code cannot read the definition ({m.why}); give a verbatim source line or origin "
                         f"class-knowledge / package with a reason")
        elif paper.pdf is None:
            warning = f"unmeasured by code ({m.why}) and no PDF text to confirm {text!r}"
            witness = "model value on a verbatim site"
        elif not S.in_pdf(paper.pdf, text):
            probs.append(f"{lab}: {text!r} is not in the arXiv PDF text (code could not read the definition: {m.why}); "
                         f"the PDF is the evidence, leave text empty when you cannot find the words printed")
        else:
            witness = f"unmeasured by code ({m.why}); {text!r} stands in the arXiv PDF"
    return probs, witness, warning


def cite_key() -> str:
    return "cite"


def rkey(counter: str) -> str:
    return f"ref:{counter}"


def pkey(name: str) -> str:
    return f"print:{name}"


def norm_name(n: str) -> str:
    return (n or "").strip().lstrip("\\")


def verify(cite_row: CiteStyleRow | None, ref_rows: list[RefNameRow], print_rows: list[PrintedTextRow], asked: list[tuple], paper: Paper):
    """(problems per row key, problems about the reply as a whole, witness per key, warnings per key)."""
    per: dict[str, list[str]] = {}
    whole: list[str] = []
    wit: dict[str, str] = {}
    warn: dict[str, str] = {}
    want_cite = ("cite",) in asked
    want_r = {a[1] for a in asked if a[0] == "ref"}
    want_p = {a[1] for a in asked if a[0] == "print"}
    if cite_row is not None and not want_cite:
        whole.append("cite_style: the paper cites nothing; leave cite_style null")
    if want_cite and cite_row is None:
        whole.append("missing cite_style: the paper cites; answer one cite_style row (mode other when nothing decides)")
    seen_r: dict[str, int] = {}
    for r in ref_rows:
        seen_r[r.counter.strip()] = seen_r.get(r.counter.strip(), 0) + 1
    seen_p: dict[str, int] = {}
    for r in print_rows:
        seen_p[norm_name(r.name)] = seen_p.get(norm_name(r.name), 0) + 1
    for c, n in seen_r.items():
        if c not in want_r:
            whole.append(f"ref_names {c}: not in the list asked; return ref_names rows only for the counters listed")
        elif n > 1:
            whole.append(f"ref_names {c}: {n} rows; one row per counter")
    for c, n in seen_p.items():
        if c not in want_p:
            whole.append(f"printed_text {c}: not in the list asked; return rows only for the names listed")
        elif n > 1:
            whole.append(f"printed_text {c}: {n} rows; one row per name")
    missing = [c for c in sorted(want_r) if c not in seen_r]
    if missing:
        whole.append(f"missing ref_names row(s) for counter(s): {', '.join(missing[:40])}")
    missing_p = [c for c in sorted(want_p) if c not in seen_p]
    if missing_p:
        whole.append(f"missing printed_text row(s) for name(s): {', '.join(missing_p[:40])}")
    if cite_row is not None and want_cite:
        probs, w, wa = cite_problems(cite_row, paper)
        if probs:
            per[cite_key()] = probs
        if w:
            wit[cite_key()] = w
        if wa:
            warn[cite_key()] = wa
    for r in ref_rows:
        c = r.counter.strip()
        if c not in want_r or seen_r[c] > 1:
            continue
        probs, w, wa = ref_problems(r.model_copy(update={"counter": c}), paper.refs[c], paper)
        if probs:
            per[rkey(c)] = probs
        if w:
            wit[rkey(c)] = w
        if wa:
            warn[rkey(c)] = wa
    for r in print_rows:
        n = norm_name(r.name)
        if n not in want_p or seen_p[n] > 1:
            continue
        probs, w, wa = print_problems(r.model_copy(update={"name": n}), paper.prints[n], paper)
        if probs:
            per[pkey(n)] = probs
        if w:
            wit[pkey(n)] = w
        if wa:
            warn[pkey(n)] = wa
    return per, whole, wit, warn


def problems_of(cite_row, ref_rows, print_rows, asked, paper) -> list[str]:
    per, whole, _, _ = verify(cite_row, ref_rows, print_rows, asked, paper)
    return whole + [p for ps in per.values() for p in ps]


def _clean(row: dict) -> dict:
    return {f: v for f, v in row.items() if v not in ("", [], None)}


def accepted_rows(cite_row, ref_rows, print_rows, asked, paper):
    """(good cite row or None, good ref rows, good printed rows, dropped): verified rows as dicts with their witness;
    a row that fails, is duplicated or was not asked is dropped; a candidate without a usable row is dropped with its reason."""
    per, whole, wit, warn = verify(cite_row, ref_rows, print_rows, asked, paper)
    want_cite = ("cite",) in asked
    want_r = {a[1] for a in asked if a[0] == "ref"}
    want_p = {a[1] for a in asked if a[0] == "print"}
    good_cite = None
    good_r: list[dict] = []
    good_p: list[dict] = []
    dropped: list[dict] = []
    if want_cite:
        if cite_row is None:
            dropped.append({"kind": "cite", "problems": ["no row"]})
        elif per.get(cite_key()):
            dropped.append({"kind": "cite", "problems": per[cite_key()]})
        else:
            good_cite = _clean(cite_row.model_dump(exclude_none=True))
            if cite_key() in wit:
                good_cite["witness"] = wit[cite_key()]
            if cite_key() in warn:
                good_cite["warning"] = warn[cite_key()]
    seen_r: dict[str, int] = {}
    for r in ref_rows:
        seen_r[r.counter.strip()] = seen_r.get(r.counter.strip(), 0) + 1
    seen_p: dict[str, int] = {}
    for r in print_rows:
        seen_p[norm_name(r.name)] = seen_p.get(norm_name(r.name), 0) + 1
    done: set = set()
    for r in ref_rows:
        c = r.counter.strip()
        if c in done or c not in want_r:
            continue
        done.add(c)
        hard = per.get(rkey(c), [])
        if seen_r[c] > 1 or hard:
            dropped.append({"kind": "ref", "counter": c, "problems": hard or [f"{seen_r[c]} rows"]})
            continue
        row = _clean(r.model_copy(update={"counter": c}).model_dump(exclude_none=True))
        if rkey(c) in wit:
            row["witness"] = wit[rkey(c)]
        if rkey(c) in warn:
            row["warning"] = warn[rkey(c)]
        good_r.append(row)
    for c in sorted(want_r):
        if c not in seen_r:
            dropped.append({"kind": "ref", "counter": c, "problems": ["no row"]})
    done = set()
    for r in print_rows:
        n = norm_name(r.name)
        if n in done or n not in want_p:
            continue
        done.add(n)
        hard = per.get(pkey(n), [])
        if seen_p[n] > 1 or hard:
            dropped.append({"kind": "print", "name": n, "problems": hard or [f"{seen_p[n]} rows"]})
            continue
        row = _clean(r.model_copy(update={"name": n}).model_dump(exclude_none=True))
        row.setdefault("text", "")
        cand = paper.prints[n]
        if cand.kind != "name":     # set by code, never by the model: how a consumer reads the row (an algorithm keyword, a custom float's name)
            row["kind"] = cand.kind
        if cand.env:
            row["env"] = cand.env
        if pkey(n) in wit:
            row["witness"] = wit[pkey(n)]
        if pkey(n) in warn:
            row["warning"] = warn[pkey(n)]
        good_p.append(row)
    for n in sorted(want_p):
        if n not in seen_p:
            dropped.append({"kind": "print", "name": n, "problems": ["no row"]})
    return good_cite, good_r, good_p, dropped


def merge_kept(good_cite, good_r, good_p, dropped, kept_cite, kept_r: dict, kept_p: dict):
    """Rows that verified in an earlier attempt win over a later attempt that dropped or changed them."""
    cite = kept_cite if kept_cite is not None else good_cite
    have_r = {r["counter"] for r in good_r}
    out_r = [kept_r.get(r["counter"], r) for r in good_r] + [row for k, row in kept_r.items() if k not in have_r]
    have_p = {r["name"] for r in good_p}
    out_p = [kept_p.get(r["name"], r) for r in good_p] + [row for k, row in kept_p.items() if k not in have_p]
    keep = []
    for d in dropped:
        if d["kind"] == "cite" and kept_cite is not None:
            continue
        if d["kind"] == "ref" and d["counter"] in kept_r:
            continue
        if d["kind"] == "print" and d["name"] in kept_p:
            continue
        keep.append(d)
    return cite, out_r, out_p, keep


# ---------------------------------------------------------------------------
# Payload
# ---------------------------------------------------------------------------

def build_payload(flat: str, files_dir: Path | None, local_texts: dict[str, str], loaded: set[str], paper: Paper,
                  asked: list[tuple], slice_note: str = "") -> str:
    import latex_digest as D  # noqa: PLC0415
    parts = ["MAIN DOCUMENT (main_flat.tex):", flat]
    others = D.other_tex_not_inlined(files_dir)
    parts.append("\nOTHER .tex FILES IN THE ARCHIVE (not inlined by flatten):")
    if others:
        parts.extend(f"--- {name} (not compiled into the paper) ---\n{text}" for name, text in others)
    else:
        parts.append("(none)")
    parts.append("\nLOCAL STYLE AND CLASS FILES:")
    if local_texts:
        for fname, text in local_texts.items():
            flag = "loaded by the document" if Path(fname).stem in loaded else "not loaded by a load command"
            parts.append(f"--- {fname} ({flag}) ---\n{text}")
    else:
        parts.append("(none)")
    bst = [p for p in (files_dir.rglob("*.bst") if files_dir else [])][:4]
    if bst:
        parts.append("\nLOCAL .bst FILES (head):")
        for p in bst:
            try:
                parts.append(f"--- {p.name} ---\n" + "\n".join(p.read_text(encoding="utf-8", errors="replace").splitlines()[:60]))
            except OSError:
                continue
    parts.append("\nFILES OF THE ARCHIVE (code measured): " + (", ".join(paper.local_files) or "(none)"))
    parts.append("\nLOADED CLASSES AND PACKAGES (as the document or a loaded local file loads it; code measured):")
    classes = sorted(n for n, k in paper.load_names.items() if k == "class")
    pkgs = sorted(n for n, k in paper.load_names.items() if k == "package")
    parts.append("  class: " + (", ".join(classes) or "(none)"))
    parts.append("  packages: " + (", ".join(pkgs) or "(none)"))
    parts.append(f"\nDOCUMENT CLASS LINE (code measured): {paper.doc_class_line or '(none)'}")
    parts.append("LANGUAGE (code measured, verbatim): " + ("; ".join(paper.lang_lines) if paper.lang_lines else
                                                          "(no babel / polyglossia / language command: English)"))
    lang = paper.language or {}
    if lang.get("main") or lang.get("others"):
        parts.append("LANGUAGE READING (code, from the lines above): main language "
                     + (f"{lang['main']} ({', '.join(lang.get('systems') or ['class option'])})" if lang.get("main") else "none selected (English)")
                     + ("; other languages used: " + ", ".join(lang["others"]) if lang.get("others") else "")
                     + ". The language changes the words LaTeX prints (Abbildung, Tabelle, Literatur, Zusammenfassung, Beweis for German) "
                       "unless the class or a package prints its own English word (some journal styles print 'Abstract' whatever the language "
                       "is): answer what the PDF prints, never what you expect.")
    if "bibname" in paper.prints or "refname" in paper.prints:
        parts.append(f"REFERENCE-LIST HEADING MACRO (code, from the class file): {'bibname' if 'bibname' in paper.prints else 'refname'}; {paper.heading_why}")
    if ("cite",) in asked:
        st = paper.static_cite
        parts.append("\nCITATION STYLE TO ANSWER (cite_style: one row):")
        parts.append(f"  code's own reading: mode={st.mode} open={st.open!r} close={st.close!r} sep={st.sep!r} aysep={st.aysep!r}; "
                     f"evidence: {'; '.join(st.evidence) or '(none)'}"
                     + ("  [a setting of the paper itself]" if S.evidence_is_firm(st.evidence) else
                        "  [only a default, a bibitem rule or a .bst name: decide from the paper and the PDF]"))
        if paper.bibitem_labels:
            parts.append("  \\bibitem optional labels (first): " + " | ".join(DC.collapse(x)[:60] for x in paper.bibitem_labels))
        if paper.pdf is not None and paper.n_refs:
            import fidelity  # noqa: PLC0415
            mode, reason = fidelity._pdf_cite_mode(paper.pdf, paper.n_refs)
            parts.append(f"  the arXiv PDF's reference list reads as: {mode} ({reason})")
        else:
            parts.append("  no arXiv PDF text is available to code")
    want_r = [a[1] for a in asked if a[0] == "ref"]
    parts.append("\nREFERENCE NAMES TO ANSWER (ref_names: one row per counter, no other counter; a field only for a form the paper uses):")
    if not want_r:
        parts.append("(none)")
    for c in want_r:
        cand = paper.refs[c]
        line = f"- {c}  (forms used: {', '.join(cand.forms)}; counter occurs {cand.uses} time(s))"
        parts.append(line)
        if "autoref" in cand.forms:
            parts.append(f"    code's default for \\autoref: {cand.static_auto!r}"
                         + (f"; the paper defines it: {'; '.join(DC.collapse(s)[:100] for s in cand.auto_sites[:2])}" if cand.auto_sites else ""))
        if "cref" in cand.forms:
            parts.append(f"    code's default for \\cref / \\Cref: {cand.static_cref!r}"
                         + (f"; the paper defines it: {'; '.join(DC.collapse(s)[:100] for s in cand.cref_sites[:2])}" if cand.cref_sites else ""))
    want_p = [a[1] for a in asked if a[0] == "print"]
    parts.append("\nPRINTED TEXT TO ANSWER (printed_text: one row per name, no other name; `name` exactly as listed, without backslash):")
    if not want_p:
        parts.append("(none)")
    for n in want_p:
        cand = paper.prints[n]
        static = cand.default if cand.default is not None else S.static_word(n)
        what = {"keyword": "algorithm keyword", "float_name": f"name of the float environment {cand.env}"}.get(cand.kind, "")
        parts.append(f"- {n}  ({cand.why}; {cand.count} time(s)){'  [' + what + ']' if what else ''}; "
                     + (f"{'declared name' if cand.default is not None else 'English default'}: {static!r}" if static is not None
                        else "no default known to code"))
        if cand.measured.sites:
            parts.append("    definitions code found (verbatim, in order): "
                         + "; ".join(DC.collapse(s)[:160] for s in cand.measured.sites[:4]))
        if cand.measured.status == "source":
            parts.append(f"    code reads it as: {cand.measured.value!r}")
        elif cand.measured.status == "unmeasurable":
            parts.append(f"    code could not read it: {cand.measured.why}")
    if slice_note:
        parts.append("\n" + slice_note)
    return "\n".join(parts)


def output_ceiling(level: str, n_rows: int) -> int:
    return min(65536, THINK_ALLOWANCE.get(level, 65536) + TOKENS_PER_ROW * max(0, n_rows) + 2000)


# ---------------------------------------------------------------------------
# Stage
# ---------------------------------------------------------------------------

def style_file(pid: str) -> Path:
    return stage_dir(pid, "latex_digest") / S.STYLE_FILE


def write_style(pid: str, digest: dict, flat: str, model: str, thinking: str, asked: list, cite, good_r: list[dict],
                good_p: list[dict], dropped: list[dict], calls_log: list[dict], now: str) -> Path:
    out = style_file(pid)
    write_json(out, {
        "schema_version": S.SCHEMA_VERSION,
        "paper_id": pid,
        "model": model,
        "thinking": thinking,
        "digest_sha256": S.digest_hash(digest),
        "main_flat_sha256": DC.sha256_text(flat),
        "asked": [list(a) for a in asked],
        "cite_style": cite,
        "ref_names": good_r,
        "printed_text": good_p,
        "dropped": dropped,
        "written_at": now,
        "calls": calls_log,
    })
    return out


def estimate(pid: str, thinking: str) -> dict:
    """Candidates, estimated input/output tokens and projected cost of the style call(s). No call."""
    from src.prompting import assemble  # noqa: PLC0415
    import latex_digest as D  # noqa: PLC0415
    paper, digest, flat, files_dir, local_texts = build_paper(pid)
    asked = candidate_keys(paper)
    loaded = set(D.scan_loaded_files(flat, files_dir))
    prompt = assemble(PROMPT_STAGE).text
    total_in = total_out = 0
    usd = 0.0
    sl = DC.chunks(asked, CANDIDATES_PER_CALL) or [[]]
    try:
        from src import ledger  # noqa: PLC0415
        project = getattr(ledger, "project_call_usd", None)
    except ImportError:
        project = None
    for items in sl:
        payload = build_payload(flat, files_dir, local_texts, loaded, paper, items)
        est_in = (len(prompt) + len(payload)) // 3
        ceiling = output_ceiling(thinking, len(items))
        total_in += est_in
        total_out += ceiling
        if project is not None:
            usd += project(DEFAULT_MODEL, est_in, ceiling)
    return {"paper_id": pid, "candidates": len(asked), "cite": int(paper.cite), "ref_names": len(paper.refs),
            "printed_text": len(paper.prints), "calls": len(sl), "est_input_tokens": total_in,
            "output_tokens_ceiling": total_out, "est_answer_tokens": TOKENS_PER_ROW * len(asked),
            "projected_usd_worst_case": round(usd, 4)}


def label_of(a: tuple) -> str:
    return "cite_style" if a[0] == "cite" else a[1]


def drop_all(items: list[tuple], why: str) -> list[dict]:
    out = []
    for a in items:
        if a[0] == "cite":
            out.append({"kind": "cite", "problems": [why]})
        elif a[0] == "ref":
            out.append({"kind": "ref", "counter": a[1], "problems": [why]})
        else:
            out.append({"kind": "print", "name": a[1], "problems": [why]})
    return out


def run(pid: str, model: str, thinking: str, update: bool) -> int:
    from src.llm import Degenerate, ModelBlocked, ModelFailed, BudgetStop, ask, logger_for  # noqa: PLC0415
    import latex_digest as D  # noqa: PLC0415

    paper, digest, flat, files_dir, local_texts = build_paper(pid)
    asked = candidate_keys(paper)
    loaded = set(D.scan_loaded_files(flat, files_dir))
    out = style_file(pid)
    flat_sha = DC.sha256_text(flat)

    if out.exists() and not update:
        stored, why = S.load_valid(pid, digest, flat_sha)
        if stored is not None:
            return reuse(pid, stored, digest, flat, asked, paper, model, thinking)
        print(f"style: stored style.json is not usable ({why}); asking again")

    if not asked:
        write_style(pid, digest, flat, model, thinking, asked, None, [], [], [], [], logger_for(pid).utc_now().isoformat())
        print(f"OK: nothing to ask about -> {rel(out)}")
        return 0

    good_cite = None
    good_r: list[dict] = []
    good_p: list[dict] = []
    dropped: list[dict] = []
    calls_log: list[dict] = []
    slices = DC.chunks(asked, CANDIDATES_PER_CALL)
    for idx, items in enumerate(slices, 1):
        item = "style" if len(slices) == 1 else f"style_{idx:02d}"
        note = ("ANSWER ONLY FOR THE ITEMS LISTED ABOVE: one row each." if len(slices) > 1 else "")
        payload = build_payload(flat, files_dir, local_texts, loaded, paper, items, note)
        kept: dict = {"cite": None, "ref": {}, "print": {}}

        def check(reply: DigestStyle, items=items, kept=kept) -> list[str]:
            gc, gr, gp, _d = accepted_rows(reply.cite_style, reply.ref_names, reply.printed_text, items, paper)
            if gc is not None and kept["cite"] is None:
                kept["cite"] = gc
            for row in gr:
                kept["ref"].setdefault(row["counter"], row)
            for row in gp:
                kept["print"].setdefault(row["name"], row)
            return problems_of(reply.cite_style, reply.ref_names, reply.printed_text, items, paper)

        try:
            reply = ask(
                pid, item=item, step=STEP, prompt_stage=PROMPT_STAGE, payload=payload, schema=DigestStyle,
                check=check, model=model, thinking=thinking, max_attempts=MAX_ATTEMPTS,
                max_output_tokens=output_ceiling(thinking, len(items)),
            )
            gc, gr, gp, d = accepted_rows(reply.cite_style, reply.ref_names, reply.printed_text, items, paper)
            gc, gr, gp, d = merge_kept(gc, gr, gp, d, kept["cite"], kept["ref"], kept["print"])
            calls_log.append({"item": item, "outcome": "accepted", "candidates": len(items)})
        except BudgetStop:
            raise
        except ModelBlocked as error:
            print(f"style: skipped, no model call ({error}); the stages keep their own reading")
            return 0
        except Degenerate as error:
            print(f"FAILED: style reply degenerated twice in {error.section}.{error.field} (call {error.call_id})", file=sys.stderr)
            return 1
        except ModelFailed as error:
            if getattr(error, "no_response", False):
                print(f"FAILED: API error, style stopped: {error}", file=sys.stderr)
                return 1
            if error.reply is None:
                gc, gr, gp, d = None, [], [], drop_all(items, "no usable reply")
            else:  # rows that passed are kept; the ones that did not are dropped from use
                gc, gr, gp, d = accepted_rows(error.reply.cite_style, error.reply.ref_names, error.reply.printed_text, items, paper)
                gc, gr, gp, d = merge_kept(gc, gr, gp, d, kept["cite"], kept["ref"], kept["print"])
            calls_log.append({"item": item, "outcome": "partial", "call_id": getattr(error, "call_id", None),
                              "candidates": len(items), "kept": int(gc is not None) + len(gr) + len(gp), "dropped": len(d)})
            print(f"style: {item}: {len(d)} of {len(items)} candidate(s) unresolved after {MAX_ATTEMPTS} attempts, "
                  f"dropped from use (their consumers keep their own reading): "
                  + ", ".join(str(x.get("counter") or x.get("name") or "cite_style") for x in d[:12]), file=sys.stderr)
        good_cite = gc if gc is not None else good_cite
        good_r.extend(gr)
        good_p.extend(gp)
        dropped.extend(d)

    path = write_style(pid, digest, flat, model, thinking, asked, good_cite, good_r, good_p, dropped, calls_log,
                       logger_for(pid).utc_now().isoformat())
    summarize(good_cite, good_r, good_p, dropped, path)
    S.register_for_paper(pid, digest)
    return 0


def reuse(pid: str, stored: dict, digest: dict, flat: str, asked: list, paper: Paper, model: str, thinking: str) -> int:
    """A valid style.json: its rows go through today's checks again ($0). Rows that fail now are dropped and the file is
    rewritten; nothing else changes."""
    from src.llm import logger_for  # noqa: PLC0415
    cite = None
    if isinstance(stored.get("cite_style"), dict):
        try:
            cite = CiteStyleRow.model_validate({k: v for k, v in stored["cite_style"].items() if k not in ("witness", "warning")})
        except Exception:  # noqa: BLE001 - a row that no longer fits the schema is dropped below
            cite = None
    rrows: list[RefNameRow] = []
    for r in stored.get("ref_names") or []:
        try:
            rrows.append(RefNameRow.model_validate({k: v for k, v in r.items() if k not in ("witness", "warning")}))
        except Exception:  # noqa: BLE001
            continue
    prows: list[PrintedTextRow] = []
    for r in stored.get("printed_text") or []:
        try:
            prows.append(PrintedTextRow.model_validate({k: v for k, v in r.items() if k not in ("witness", "warning", "kind", "env")}))
        except Exception:  # noqa: BLE001
            continue
    want = {tuple(a) for a in stored.get("asked") or []}
    known = [a for a in asked if a in want]
    good_cite, good_r, good_p, dropped = accepted_rows(cite, rrows, prows, known, paper)
    new = [a for a in asked if a not in want]   # candidates the paper has now and the stored call never saw
    dropped += drop_all(new, "not asked: the candidates changed since the call; use --update")
    out = style_file(pid)
    canon = lambda rows_: sorted(json.dumps(r, sort_keys=True) for r in rows_)  # noqa: E731
    unchanged = (json.dumps(good_cite, sort_keys=True) == json.dumps(stored.get("cite_style"), sort_keys=True)
                 and canon(good_r) == canon(stored.get("ref_names") or []) and canon(good_p) == canon(stored.get("printed_text") or [])
                 and canon(dropped) == canon(stored.get("dropped") or []) and want == {tuple(a) for a in known})
    if new:
        print(f"style: {len(new)} candidate(s) were not in the stored call: " + ", ".join(label_of(a) for a in new[:10])
              + ("" if len(new) <= 10 else " ...") + "; the stages keep their own reading (--update asks again)")
    n_rows = int(good_cite is not None) + len(good_r) + len(good_p)
    if unchanged:
        print(f"OK: {rel(out)} exists, re-verified with current code ({n_rows} row(s), {len(stored.get('dropped') or [])} dropped; "
              f"use --update to ask again)")
    else:
        write_style(pid, digest, flat, stored.get("model", model), stored.get("thinking", thinking), known, good_cite, good_r,
                    good_p, dropped, stored.get("calls") or [], logger_for(pid).utc_now().isoformat())
        print(f"OK: {rel(out)} re-verified with current code and rewritten ({n_rows} row(s), {len(dropped)} dropped)")
    S.register_for_paper(pid, digest)
    return 0


def summarize(cite, good_r: list[dict], good_p: list[dict], dropped: list[dict], path: Path) -> None:
    print(f"OK: {int(cite is not None)} cite_style, {len(good_r)} ref name row(s), {len(good_p)} printed text row(s), "
          f"{len(dropped)} dropped -> {rel(path)}")
    if cite:
        print(f"  cite_style: {cite.get('mode')} open={cite.get('open', '')!r} close={cite.get('close', '')!r}")
    for r in good_r:
        words = ", ".join(f"{k}={r[k]!r}" for k in ("autoref", "cref", "Cref") if r.get(k))
        print(f"  {r['counter']}: {words}")
    for r in good_p:
        if r.get("text") and S.norm_text(r["text"]) != S.norm_text(S.static_word(r["name"]) or ""):
            print(f"  {r['name']}: {r['text']!r}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    parser.add_argument("--update", action="store_true", help="ask again even if style.json is valid")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking-level", default=DEFAULT_THINKING, choices=THINKING_LEVELS)
    parser.add_argument("--no-model", action="store_true", help="never call the model: reuse style.json or skip")
    parser.add_argument("--estimate", action="store_true", help="print candidates, tokens and projected cost; no call")
    args = parser.parse_args()
    if args.no_model:
        import os  # noqa: PLC0415
        os.environ["LATEX_JATS_NO_MODEL"] = "1"
    if args.estimate:
        print(json.dumps(estimate(args.paper_id, args.thinking_level), indent=2))
        return 0
    dig = stage_dir(args.paper_id, "latex_digest", create=False) / "latex_digest.json"
    if not dig.exists():
        print(f"FAILED: {rel(dig)} is missing; run latex_digest first", file=sys.stderr)
        return 1
    return run(args.paper_id, args.model, args.thinking_level, args.update)


if __name__ == "__main__":
    sys.exit(main())
