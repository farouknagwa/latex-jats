#!/usr/bin/env python3
"""Turn the paper's LaTeX into a clean, protected LaTeX that pandoc cannot spoil.

Deterministic. Uses the decisions of `structure` and `front`:

1. Cut the body to start at the first body heading (the front matter before it
   is handled by `front`) and remove `thebibliography` (handled by `references`).
2. Rewrite every heading as \\section / \\subsection / ... at the level
   `structure` decided, its title replaced by the copied `title_latex` and led by
   a heading token (XJATSHEADnnnnX) that carries the printed label and role.
3. Replace every formula by a token (XJATSDISPnnnnX / XJATSINLnnnnX). The exact
   TeX is kept in tokens.json and reaches tex-math untouched; pandoc never sees
   it. \\eqno / \\tag / \\label move out of the TeX into the token's tags/labels.
4. Replace every \\cite by [XJATSCITEnnnnX, ...] (one token per key, the
   optional note kept as text), \\ref/\\eqref by XJATSREFnnnnX and \\label by
   XJATSLABELnnnnX.
5. Expand the author's own macros (\\newcommand, \\def, \\DeclareMathOperator)
   in text and inside each formula, so MathML conversion sees standard TeX.

The title and abstract that `front` copied go through steps 3–5 too.

Output: 07_normalize/body.tex, front_title.tex, front_abstract.tex,
        tokens.json, drops.json
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from src.common import rel, PROJECT_ROOT, need, read_json, stage_dir, write_json, write_text  # noqa: E402
from src.citestyle import CiteStyle, cite_alias_texts, detect as detect_cite_style, render_group, token_form_for  # noqa: E402
from src.frontclean import printed_date_from_pdf, replace_today, strip_wrapping_font  # noqa: E402
from src import digest_forms, facts  # noqa: E402
from src.stymacros import resolve_onedot, sty_macros as load_sty_macros  # noqa: E402
from src.latexfix import after_expansion, box_options, close_stray_groups, detect_unsupported_pseudocode, item_labels, footnote_text, split_table_floats, page_layout, nested_tabulars, starred_tables, stacked_cells, unwrap_boxes, SUBEQ_BEGIN, SUBEQ_END, algorithms, column_types, includesvg, mhchem, subequations, table_notes  # noqa: E402
from src.texutil import multirow  # noqa: E402
from src.texutil import (  # noqa: E402
    CITE_COMMANDS, FRONT_COMMANDS, LOCAL_DEFINING, REF_COMMANDS, Macro, clean_formula, collect_macros, drop_dead_code, drop_gobbled, drop_unprinted_args, expand_delim_macros, expand_macros, find_env,
    mask_verbatim, read_arg, scan_math, skip_ws, split_document, strip_comments, substitute_args, tex_text,
)

LEVEL_COMMANDS = {1: "section", 2: "subsection", 3: "subsubsection", 4: "paragraph", 5: "subparagraph", 6: "subparagraph"}
CITE_RE = re.compile(r"\\(" + "|".join(CITE_COMMANDS) + r")(\*?)(?![A-Za-z])")
REF_RE = re.compile(r"\\(" + "|".join(REF_COMMANDS) + r")\*?\s*\{([^}]*)\}")
CITE_TEMPLATE = r"\\(@NAMES@)(\*?)(?![A-Za-z])"
REF_TEMPLATE = r"\\(@NAMES@)\*?\s*\{([^}]*)\}"
FRONT_ARG_TEMPLATE = r"\\(@NAMES@)(?![A-Za-z@])\*?"


def cite_re():
    """CITE_RE for this paper: the static cite commands plus the verified model ones (src/facts.py)."""
    return facts.compile_names(CITE_TEMPLATE, facts.cite_commands())


def ref_re():
    return facts.compile_names(REF_TEMPLATE, facts.ref_commands())


LABEL_RE = re.compile(r"\\label\s*\{([^}]*)\}")
TOKEN_RE = re.compile(r"XJATS(DISP|INL|CITE|REF|LABEL|HEAD)(\d{4})X")

# Plain substitutions pandoc does not know, applied to text and formulas alike.
PRE_REPLACE = [
    (re.compile(r"\\nobreakdash\s*-"), "-"),
    (re.compile(r"\\nobreakdash\b"), ""),
    # table rules pandoc does not read: a full rule becomes \midrule, partial rules
    # (decoration only, no content) go
    (re.compile(r"\\specialrule\s*\{[^{}]*\}\s*\{[^{}]*\}\s*\{[^{}]*\}"), r"\\midrule "),
    (re.compile(r"\\cmidrule\s*(\([^)]*\))?\s*(\[[^\]]*\])?\s*\{[^{}]*\}"), ""),
    (re.compile(r"\\cline\s*\{[^{}]*\}"), ""),
    (re.compile(r"\\(un)?boldmath\b\s*"), ""),
    # \fontsize{6pt}{1pt}\selectfont: size only; pandoc keeps it raw
    (re.compile(r"\\fontsize\s*\{[^{}]*\}\s*\{[^{}]*\}\s*(\\selectfont\b\s*)?"), ""),
    (re.compile(r"\\selectfont\b\s*"), ""),
    # \begin{centering} is the \centering switch as an environment; pandoc keeps it raw
    (re.compile(r"\\begin\s*\{centering\}"), r"\\centering "),
    (re.compile(r"\\end\s*\{centering\}"), ""),
    # \begin{adjustwidth}{-.8in}{-.8in} (changepage) only widens the margins
    (re.compile(r"\\begin\s*\{adjustwidth\*?\}\s*\{[^{}]*\}\s*\{[^{}]*\}"), ""),
    (re.compile(r"\\end\s*\{adjustwidth\*?\}"), ""),
]




APPENDIX_MARK = re.compile(r"\\appendix(?![A-Za-z@])|\\begin\s*\{appendices\}")
THEEQ_RE = re.compile(r"\\renewcommand\s*\{?\\theequation\}?\s*\{((?:[^{}]|\{[^{}]*\})*)\}")
EQ_TRACK_RE = re.compile(
    r"\x00SUBEQ[<>]\x00|XJATSHEAD\d+X|" + THEEQ_RE.pattern
    + r"|\\(setcounter|addtocounter)\s*\{equation\}\s*\{(-?\d+)\}"
    + r"|\\(refstepcounter|stepcounter)\s*\{equation\}"
    + r"|\\(?:numberwithin|counterwithin)\*?\s*\{equation\}\s*\{(sub)?(?:section|chapter)\}"
    + r"|\\counterwithout\*?\s*\{equation\}\s*\{[A-Za-z@]+\}"
)
_CNT_ONLY_BODY = re.compile(
    r"^\\(?:setcounter|addtocounter)\{(?:equation|footnote)\}\{-?\d+\}$"
    r"|^\\(?:ref)?stepcounter\{(?:equation|footnote)\}$"
    r"|^\\(?:numberwithin|counterwithin)\*?\{equation\}\{[A-Za-z@]+\}$"
    r"|^\\counterwithout\*?\{equation\}\{[A-Za-z@]+\}$"
)
THM_CNT_REWRITE_RE = re.compile(
    r"\\(setcounter|addtocounter)\s*\{([A-Za-z@]+)\}\s*\{(-?\d+)\}"
    r"|\\(refstepcounter|stepcounter)\s*\{([A-Za-z@]+)\}"
    r"|\\(numberwithin|counterwithin|counterwithout)\*?\s*\{([A-Za-z@]+)\}(?:\s*\{([A-Za-z@]+)\})?"
    r"|\\renewcommand\s*\{\\the([A-Za-z@]+)\}\s*\{((?:[^{}]|\{[^{}]*\})*)\}"
)


def theorem_counter_names(theorems: list) -> set[str]:
    """Env and shared-counter names from the digest theorem table."""
    names: set[str] = set()
    for t in theorems or []:
        if not isinstance(t, dict):
            continue
        if t.get("env"):
            names.add(t["env"])
        if t.get("counter"):
            names.add(t["counter"])
    return names


def rewrite_thm_counters(text: str, names: set[str]) -> str:
    """Carry theorem counter commands past LAYOUT drop as \\jatsThmCnt{op}{name}{val}."""
    if not names or not text:
        return text

    def sub(m: re.Match) -> str:
        if m.group(1) and m.group(2) in names:
            return rf"\jatsThmCnt{{{m.group(1)}}}{{{m.group(2)}}}{{{m.group(3)}}}"
        if m.group(4) and m.group(5) in names:
            return rf"\jatsThmCnt{{{m.group(4)}}}{{{m.group(5)}}}{{}}"
        if m.group(6) and m.group(7) in names:
            return rf"\jatsThmCnt{{{m.group(6)}}}{{{m.group(7)}}}{{{m.group(8) or ''}}}"
        if m.group(9) and m.group(9) in names:
            return rf"\jatsThmCnt{{theformat}}{{{m.group(9)}}}{{{m.group(10)}}}"
        return m.group(0)

    return THM_CNT_REWRITE_RE.sub(sub, text)


def thm_counter_commands(text: str, names: set[str]) -> str:
    """Rewritten theorem-counter commands found in a span (typically the paper preamble)."""
    if not names or not text:
        return ""
    rewritten = rewrite_thm_counters(text, names)
    return "".join(re.findall(
        r"\\jatsThmCnt\{[^{}]+\}\{[^{}]+\}\{[^{}]*\}", rewritten,
    ))


class Tokens:
    def __init__(self):
        self.items: dict[str, dict] = {}
        self.count = 0
        self.auto_eq = 0
        self.subeq = None  # [number, next letter] inside subequations
        self.subeq_labels: list[str] = []  # \label keys naming the open subequations group
        self.eq_within = 0   # \numberwithin{equation}{section}: 1 (section) or 2 (subsection)
        self.eq_prefix = ""  # "3" -> equations print (3.1), (3.2), ...
        self.eq_by_section = False  # \\renewcommand{\\theequation}{\\thesection.\\arabic{equation}}: prefix follows sections, reset only by \\setcounter
        self.section_label = ""
        self.section_no = 0      # level-1 numbered headings so far (\arabic{section})
        self.eq_arabic = False   # the prefix is \arabic{section}, not \thesection (II -> 2)
        self.model_eq: dict[str, str] | None = None   # {region: format} of the verified `equation` counter rows (src/counters.py)
        self.in_appendix = False
        self.level_label: dict[int, str] = {}  # heading level -> printed label of the open heading
        # sectioning command -> printed label of the open heading of that command (part, chapter, section, ...); read from
        # the heading tokens' `command`, so \thechapter / \thepart are followed too (book, report). Empty until a heading
        # token carries a command: then `level_label` (heading level) is what \thesection means, as before.
        self.cmd_label: dict[str, str] = {}
        self.eq_reset_cmds: set[str] = set()   # chapter / part: the model's verified row resets equation by it

    def set_format(self, fmt: str) -> None:
        """\\renewcommand{\\theequation}{fmt}: \\arabic{section}. / \\thesection. -> section prefix,
        A. -> a fixed prefix, plain \\arabic{equation} -> none. Other formats are left as they are."""
        fmt = re.sub(r"\s+", "", fmt)
        m = re.fullmatch(r"(?:\\(?:arabic\{section\}|thesection)|([A-Za-z0-9]+))\.\\arabic\{equation\}", fmt)
        if fmt == "\\arabic{equation}":
            self.eq_by_section, self.eq_prefix = False, ""
        elif m and m.group(1):
            self.eq_by_section, self.eq_within, self.eq_prefix = False, 0, m.group(1)
        elif m:
            self.eq_arabic = "arabic{section}" in fmt
            self.eq_by_section, self.eq_prefix = True, self._section_prefix()

    def _section_prefix(self) -> str:
        if self.eq_arabic and not self.section_label.isdigit():
            return str(self.section_no) if self.section_no else self.section_label
        return self.section_label

    def use_counters(self) -> None:
        """Take the model's verified `equation` rows (03_latex_digest/counters.json) as the printed format: it
        refines the regex shapes set_format knows (`S\\arabic{equation}`, `A.\\arabic{equation}` in the appendix,
        any \\the<counter> mix). A row code cannot render keeps today's reading; a disagreement is logged."""
        from src import counters as C  # noqa: PLC0415
        body, app = C.row("equation", "body"), C.row("equation", "appendix")
        if body is None:
            return
        static_sample = "2.3" if (self.eq_by_section or self.eq_within) else self.eq_number(3)   # before the model is on
        self.model_eq = {"body": body["format"], "appendix": (app or body)["format"]}
        sample_model = self._render_model(3, sample=True)
        if sample_model is None:
            self.model_eq = None
            C.log_disagreement("equation format", f"{body['format']} (not renderable here)", "kept as read from the source")
            return
        C.log_disagreement("equation numbers print as", sample_model, static_sample)
        resets = set(body.get("reset_by") or [])
        for head in ("part", "chapter"):      # the tracker follows these by heading command, not by level
            if head in resets:
                if head not in self.eq_reset_cmds:
                    C.log_disagreement("equation resets by", head, "none")
                self.eq_reset_cmds.add(head)
        if not self.eq_within:
            if "section" in resets:
                C.log_disagreement("equation resets by", "section", "none")
                self.eq_within = 1
            elif "subsection" in resets:
                C.log_disagreement("equation resets by", "subsection", "none")
                self.eq_within = 2
        elif not resets:
            C.log_disagreement("equation resets by", "none", "section")

    def _render_model(self, n, sample: bool = False) -> str | None:
        """The model format expanded for equation number n at this point of the document; None when it needs a
        counter this tracker does not follow (the static reading then answers)."""
        from src import counters as C  # noqa: PLC0415
        if not self.model_eq:
            return None
        fmt = self.model_eq["appendix" if self.in_appendix else "body"]
        direct = set(re.findall(r"\\(?:arabic|roman|Roman|alph|Alph|fnsymbol)\{([A-Za-z@]+)\}", fmt))
        needed = set(re.findall(r"\\the([A-Za-z@]+)", fmt)) | direct
        rows: dict[str, str] = {}
        values = {"equation": int(n)}
        if direct & {"part", "chapter"}:
            return None     # the VALUE of a chapter / part counter is not tracked, only its printed label (\thechapter)
        for name in ("part", "chapter"):
            if name in needed:
                label = "2" if sample else self.cmd_label.get(name, "")
                if not label or not re.fullmatch(r"[A-Za-z0-9.]+", label):
                    return None
                rows[name] = label
                values[name] = 1
        for name, level in C.LEVEL_OF.items():
            label = "2" if sample else (self.cmd_label.get(name, "") if self.cmd_label else self.level_label.get(level, ""))
            if name in needed and not label:
                return None
            if label:
                if not re.fullmatch(r"[A-Za-z0-9.]+", label):
                    return None
                rows[name] = label
            values[name] = (self.section_no or 1) if name == "section" else 1
        if sample:
            values["section"] = 2
        if needed - {"equation", "part", "chapter"} - set(C.LEVEL_OF):
            return None
        try:
            return C.expand_format(fmt, values, "appendix" if self.in_appendix else "body", rows)
        except C.Unexpandable:
            return None

    def eq_number(self, n, letter: str = "") -> str:
        """Bare \theequation (no parentheses): '4', '3.1', '5a'."""
        if self.model_eq:
            printed = self._render_model(n)
            if printed is not None:
                return f"{printed}{letter}"
        return f"{self.eq_prefix}.{n}{letter}" if self.eq_prefix else f"{n}{letter}"

    def eq_tag(self, n, letter: str = "") -> str:
        return f"({self.eq_number(n, letter)})"

    def track(self, chunk: str) -> None:
        """Follow subequations markers, headings (numberwithin) and equation counter commands."""
        if self.model_eq and "appendix" in chunk and APPENDIX_MARK.search(chunk):
            self.in_appendix = True
        for m in EQ_TRACK_RE.finditer(chunk):
            mark = m.group(0)
            if mark.startswith("\\renewcommand"):
                self.set_format(m.group(1))
                continue
            if m.group(2):  # \setcounter or \addtocounter
                val = int(m.group(3))
                self.auto_eq = val if m.group(2) == "setcounter" else (self.auto_eq + val)
                continue
            if m.group(4):  # \stepcounter or \refstepcounter
                self.auto_eq += 1
                continue
            if mark.startswith("\\counterwithout"):
                self.eq_within = 0
                self.eq_prefix = ""
                self.eq_by_section = False
                continue
            if mark.startswith(("\\numberwithin", "\\counterwithin")):
                self.eq_within = 2 if m.group(5) else 1
                continue
            if mark.startswith("\x00"):
                self.subeq = [None, 0] if mark == SUBEQ_BEGIN else None
                self.subeq_labels = []
                continue
            h = self.items.get(mark, {})
            cmd = h.get("command")
            from src import counters as C  # noqa: PLC0415
            if self.model_eq is not None and cmd in C.HEADING_COUNTERS and h.get("label"):
                self.cmd_label[cmd] = h["label"]
                rank = C.HEADING_COUNTERS.index(cmd)
                for deeper in C.HEADING_COUNTERS[rank + 1:]:
                    self.cmd_label.pop(deeper, None)
            if cmd in self.eq_reset_cmds and h.get("label"):
                self.auto_eq = 0
            if self.model_eq is not None and h.get("label") and h.get("level"):
                lvl = h["level"]
                self.level_label[lvl] = h["label"]
                for deeper in [k for k in self.level_label if k > lvl]:
                    del self.level_label[deeper]
            if h.get("level") == 1 and h.get("label"):
                self.section_label = h["label"]
                self.section_no += 1
                if self.eq_by_section:
                    self.eq_prefix = self._section_prefix()
            if self.eq_within and h.get("label") and 0 < h.get("level", 99) <= self.eq_within:
                self.eq_prefix = h["label"]
                self.auto_eq = 0

    def group_labels(self, chunk: str) -> str:
        """track() one piece of text between formulas, and take out each \\label that stands in an
        open subequations group before its first formula: it names the whole group ((5), not
        (5a)) and goes on that first formula's token. A group with no numbered formula keeps them."""
        out = []
        for part in re.split(f"({re.escape(SUBEQ_BEGIN)}|{re.escape(SUBEQ_END)})", chunk):
            if part == SUBEQ_END and self.subeq_labels:
                out.append("".join(f"\\label{{{k}}}" for k in self.subeq_labels))
                self.subeq_labels = []
            self.track(part)
            if part not in (SUBEQ_BEGIN, SUBEQ_END) and self.subeq is not None and self.subeq[0] is None:
                part = LABEL_RE.sub(lambda m: self.subeq_labels.append(m.group(1).strip()) or "", part)
            out.append(part)
        return "".join(out)

    def add(self, kind: str, data: dict) -> str:
        self.count += 1
        token = f"XJATS{kind}{self.count:04d}X"
        self.items[token] = {"kind": kind, **data}
        return token




TAG_REF_RE = re.compile(r"\\(?:eqref|ref)\s*\{([^{}]*)\}")


def tag_text(tag: str, tokens: Tokens) -> str:
    """What a \\tag{..} prints: written as is, except LaTeX inside it (\\tag{\\ref{e1}$'$}): a
    \\ref to an earlier equation becomes its number, math its text (' -> ′)."""
    if "\\" not in tag and "$" not in tag:
        return tag
    numbers = {}
    for item in tokens.items.values():
        numbers.update(item.get("label_numbers") or {})
    tag = TAG_REF_RE.sub(lambda m: numbers.get(m.group(1).strip(), m.group(0)), tag)
    tag = re.sub(r"\$([^$]*)\$", lambda m: m.group(1).replace("\\prime", "′").replace("'", "′"), tag)
    return tex_text(tag).strip() if "\\" in tag else tag.replace("{", "").replace("}", "")


def printed_tag(tag: str, tokens: Tokens, starred: bool = False) -> str:
    """amsmath \\tag{A} prints (A); \\tag* stays bare. Nested \\tag{(A)} is not wrapped twice."""
    text = tag_text(tag, tokens)
    if starred:
        return text
    if len(text) >= 2 and text.startswith("(") and text.endswith(")"):
        return text
    return f"({text})"


def expand_counter_macros(text: str, macros) -> str:
    """Expand a macro whose body is only an equation/footnote counter command (\\skipeq)."""
    if not macros:
        return text
    block = {}
    for n, m in macros.items():
        body = re.sub(r"\s+", "", m.body or "")
        if _CNT_ONLY_BODY.match(body):
            block[n] = m
    return expand_macros(text, block) if block else text


FLOAT_MACRO = re.compile(r"\\(?:label|cite[a-zA-Z]*|ref|eqref|autoref|cref|Cref)\s*[\[{]|\\begin\s*\{(?:figure|table|equation|align)")



BIB_ENVS = ("thebibliography", "bibdiv", "bibsection", "biblist")  # amsrefs: bibdiv/bibsection > biblist


def bibliography_span(body: str):
    """find_env span of the printed bibliography (handled by `references`), outermost amsrefs wrapper first."""
    for env in BIB_ENVS:
        span = find_env(body, env)
        if span:
            return span
    return None

def in_dead_code(body: str, pos: int) -> bool:
    """Whether pos lies in text LaTeX never typesets (\\iffalse ... \\fi, a comment environment)."""
    mark = "XJATSDEADPROBEX"
    return mark not in drop_dead_code(body[:pos] + mark + body[pos:])


def expand_float_macros(text: str, macros) -> str:
    """A macro whose body holds a float, \\label, \\cite or \\ref (\\newcommand{\\teaserfig}{\\begin{figure}...})
    is expanded before the math, citation and label scans, or its content would skip them."""
    if not macros:
        return text
    block = {n: m for n, m in macros.items() if FLOAT_MACRO.search(m.body or "")}
    return expand_macros(text, block) if block else text


ALIAS_CMDS = ("citetalias", "citepalias")


def cite_aliases(flat: str) -> dict[str, str]:
    """natbib \\defcitealias{key}{alias}: \\citetalias / \\citepalias print the alias, not the authors."""
    return cite_alias_texts(flat, tex_text, strip_comments)


CITE_ALIASES: dict[str, str] = {}


def protect(text: str, tokens: Tokens, macros, where: str, style: CiteStyle | None = None) -> str:
    """Steps 3-5 on one piece of LaTeX."""
    style = style or CiteStyle()
    # code (verbatim, lstlisting, minted, \verb) is not LaTeX to read: its $, \cite, \ref stay as typed
    text, unmask = mask_verbatim(text)
    for pattern, repl in PRE_REPLACE:
        text = pattern.sub(repl, text)
    # \be ... \ee (\newcommand{\be}{\begin{equation}}): math delimiters must exist before the scan
    text = expand_delim_macros(text, macros)
    text = expand_float_macros(text, macros)
    text = expand_counter_macros(text, macros)
    text = multirow(text, marker=True)
    out = []
    pos = 0
    for span in scan_math(text):
        out.append(text[pos:span.start])
        expanded = span
        inner_exp = expand_macros(span.inner, macros)
        expanded = type(span)(
            span.start, span.end, span.display, span.env, inner_exp,
            span.tags, getattr(span, "tag_starred", None) or [], span.labels, span.numbered,
            getattr(span, "rows", None) or [],
        )
        tex = clean_formula(expanded)
        out[-1] = tokens.group_labels(out[-1])
        tokens.track(inner_exp)
        if span.display:
            stars = list(getattr(span, "tag_starred", None) or [])
            while len(stars) < len(span.tags):
                stars.append(False)
            tags = [printed_tag(t, tokens, star) for t, star in zip(span.tags, stars)]
            label_tags = {}
            label_numbers = {}
            labels = list(span.labels)
            if span.rows:
                tags = []
                for row_labels, explicit in span.rows:
                    if explicit is not None:  # the row's own \tag{..}: amsmath prints (A), \tag* stays bare
                        if isinstance(explicit, tuple):
                            arg, star = explicit
                        else:
                            arg, star = explicit, False
                        tag = printed_tag(arg, tokens, star)
                        tags.append(tag)
                        label_tags.update({k: tag for k in row_labels})
                        number = tag[1:-1] if len(tag) > 2 and tag[0] == "(" and tag[-1] == ")" else tag  # \eqno (1.1)
                        label_numbers.update({k: number for k in row_labels})
                        continue
                    if tokens.subeq is not None:  # inside subequations: 5a, 5b, ...
                        if tokens.subeq[0] is None:
                            tokens.auto_eq += 1
                            tokens.subeq[0] = tokens.auto_eq
                            # a \label before the first formula names the whole group: (5), not (5a)
                            for k in tokens.subeq_labels:
                                labels.append(k)
                                label_tags[k] = tokens.eq_tag(tokens.subeq[0])
                                label_numbers[k] = tokens.eq_number(tokens.subeq[0])
                            tokens.subeq_labels = []
                        letter = chr(97 + tokens.subeq[1] % 26)
                        number = tokens.eq_number(tokens.subeq[0], letter)
                        tag = tokens.eq_tag(tokens.subeq[0], letter)
                        tokens.subeq[1] += 1
                    else:
                        tokens.auto_eq += 1
                        number = tokens.eq_number(tokens.auto_eq)
                        tag = tokens.eq_tag(tokens.auto_eq)
                    tags.append(tag)
                    label_tags.update({k: tag for k in row_labels})
                    label_numbers.update({k: str(number) for k in row_labels})
            token = tokens.add("DISP", {
                "tex": tex, "source": text[span.start:span.end], "env": span.env,
                "tags": tags, "auto_number": span.numbered, "labels": labels, "where": where,
                "label_tags": label_tags, "label_numbers": label_numbers,
            })
            out.append(f" {token} ")
        else:
            token = tokens.add("INL", {"tex": tex, "source": text[span.start:span.end], "env": span.env, "where": where})
            # a control word right before ($\\foo$x...) must not swallow the token's letters
            if out and re.search(r"\\[A-Za-z@]+$", out[-1]):
                out.append("{}")
            out.append(token)
        pos = span.end
    out.append(text[pos:])
    out[-1] = tokens.group_labels(out[-1])
    text = "".join(out).replace(SUBEQ_BEGIN, "").replace(SUBEQ_END, "")

    # citations
    def cite_sub(m: re.Match) -> str:
        cmd = m.group(1)
        eff = facts.cite_equivalent(cmd)  # a model-found cite command renders as the standard one it stands for
        star = bool(m.group(2))
        i = m.end()
        opts = []
        while True:
            opt, j = read_arg(text, i, optional=True)
            if opt is None:
                break
            opts.append(opt)
            i = j
        arg, j = read_arg(text, i)
        if arg is None:
            return m.group(0)
        cite_sub.end = j
        keys = [k.strip() for k in arg.split(",") if k.strip()]
        if eff == "nocite":
            return ""
        pre, post = ("", opts[0]) if len(opts) == 1 else (opts[0], opts[1]) if len(opts) >= 2 else ("", "")
        form = token_form_for(style, eff, star=star)
        toks = []
        for idx, k in enumerate(keys):
            extra_tok = {}
            if form in ("textual", "textual_full"):
                if idx == 0 and pre.strip():
                    extra_tok["pre"] = tex_text(pre).strip()
                if idx == len(keys) - 1 and post.strip():
                    extra_tok["post"] = tex_text(post).strip()
            if cmd in ALIAS_CMDS and k in CITE_ALIASES:
                extra_tok["alias"] = CITE_ALIASES[k]
            toks.append(tokens.add("CITE", {"key": k, "command": cmd + ("*" if star else ""), "form": form, **extra_tok}))
        if cmd in ALIAS_CMDS and all(k in CITE_ALIASES for k in keys):
            joined = ", ".join(toks)
            return f"{style.open}{joined}{style.close}" if cmd == "citepalias" else joined
        return render_group(style, eff, toks, pre, post)

    out = []
    pos = 0
    for m in cite_re().finditer(text):
        if m.start() < pos:
            continue
        cite_sub.end = None
        replacement = cite_sub(m)
        if cite_sub.end is None:
            continue
        out.append(text[pos:m.start()])
        out.append(replacement)
        pos = cite_sub.end
    out.append(text[pos:])
    text = "".join(out)
    text = unwrap_citetext(text, style)

    text = ref_re().sub(lambda m: tokens.add("REF", {"command": facts.ref_equivalent(m.group(1)), "key": m.group(2).strip()}), text)
    text = LABEL_RE.sub(lambda m: tokens.add("LABEL", {"key": m.group(1).strip()}), text)
    text = expand_macros(text, macros)
    text = resolve_onedot(text)
    # \footnote[3]{...}: pandoc does not read the optional mark; keep it in the token table
    text = re.sub(r"\\footnote\s*\[[^\]]*\]", r"\\footnote", text)
    return unmask(text)


def unwrap_citetext(text: str, style: CiteStyle) -> str:
    """natbib \\citetext{X} prints X inside the citation brackets; pandoc cannot read it (it expects keys),
    so it becomes the brackets and X (the citations inside X are already tokens)."""
    out, pos = [], 0
    for m in re.finditer(r"\\citetext(?![A-Za-z@])\s*", text):
        if m.start() < pos:
            continue
        arg, end = read_arg(text, m.end())
        if arg is None:
            continue
        out.append(text[pos:m.start()] + style.open + arg + style.close)
        pos = end
    return "".join(out) + text[pos:]


LT_MARK = re.compile(r"\\(endfirsthead|endhead|endfoot|endlastfoot)(?![A-Za-z])")


def longtable_heads(body: str, drops: list) -> str:
    """Keep one head and the last foot of a longtable; drop the per-page repeats.

    A longtable writes its header twice (\\endfirsthead, \\endhead) and a
    "continued" foot (\\endfoot) that PDF prints on page breaks only."""
    def fix(m: re.Match) -> str:
        inner = m.group(2)
        parts, last = {}, 0
        for mk in LT_MARK.finditer(inner):
            parts[mk.group(1)] = (last, mk.start(), mk.end())
            last = mk.end()
        if not parts:
            return m.group(0)
        first = min(v[0] for v in parts.values())
        seg = {k: inner[a:b] for k, (a, b, _) in parts.items()}
        rest = inner[max(v[2] for v in parts.values()):]
        head = seg.get("endfirsthead", seg.get("endhead", ""))
        for k in ("endhead", "endfoot") if "endfirsthead" in seg else ("endfoot",) if "endlastfoot" in seg else ():
            if k in seg and seg[k].strip():
                drops.append({"what": "longtable-repeat", "text": tex_text(seg[k]), "reason": f"longtable \\{k}: repeated on each page"})
        foot = seg.get("endlastfoot", seg.get("endfoot", ""))
        rest = rest.rstrip()
        if foot.strip() and not rest.endswith("\\\\"):
            rest += " \\\\"
        return m.group(1) + inner[:first] + head + rest + "\n" + foot + m.group(3)

    return re.sub(r"(\\begin\s*\{longtable\*?\}(?:\s*\[[^\]]*\])?\s*\{(?:[^{}]|\{[^{}]*\})*\})(.*?)(\\end\s*\{longtable\*?\})",
                  fix, body, flags=re.S)


def env_is_simple(env: dict) -> bool:
    """Same gate as latex_digest.code_environments: a wrapper with no optional default whose
    begin/end is not defining TeX. Schema-4 digest stores every model environment, including
    description/thebibliography whose begin is \\list...\\let; expanding those leaves raw
    \\list/\\endlist the walker cannot convert (1801.00862v3)."""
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


def apply_edits(body: str, edits: list[tuple[int, int, str]]) -> str:
    """Apply (start, end, replacement) edits; an edit inside another one (e.g. a \\providecommand
    inside an inlined .bbl's thebibliography) is dropped, so the outer region is removed whole."""
    outer: list[tuple[int, int, str]] = []
    for s, e, repl in sorted(edits, key=lambda x: (x[0], -x[1])):
        if outer and s < outer[-1][1]:  # starts inside the previous kept edit
            continue
        outer.append((s, e, repl))
    text = body
    for s, e, repl in reversed(outer):
        text = text[:s] + repl + text[e:]
    return text


FLOAT_BEGIN = re.compile(r"\\begin\s*\{(figure|table|wrapfigure|wraptable)(\*?)\}")


FRONT_ARG_RE = re.compile(r"\\(" + "|".join(FRONT_COMMANDS) + r")(?![A-Za-z@])\*?")


def front_arg_re():
    """FRONT_ARG_RE for this paper: the static front commands plus every command the model gave role front."""
    return facts.compile_names(FRONT_ARG_TEMPLATE, facts.front_commands())


def front_command_args(text: str) -> list[tuple[int, int]]:
    """Spans of the arguments of \\title, \\author, \\thanks, ... (FRONT_COMMANDS): a note inside
    one belongs to the title block (front / assemble), not to the body."""
    spans = []
    for m in front_arg_re().finditer(text):
        i = m.end()
        while True:
            opt, j = read_arg(text, i, optional=True)
            if opt is None:
                break
            i = j
        j = skip_ws(text, i)
        if j < len(text) and text[j] == "{":
            arg, end = read_arg(text, j)
            if arg is not None:
                spans.append((j, end))
    return spans


def front_region_footnotes(front: str, already: str = "") -> str:
    """Rescue orphaned front-region \footnote / \footnotetext into body.tex.

    2106.09685v2: \footnotetext{Compared to V1...} sits after abstract and before
    Introduction (inside front.region_end). front_floats only rescues floats; without
    this helper the note was dropped from body.tex and only leaked via custom-meta.

    Skip notes whose body text already appears in title/abstract/subtitle latex --
    those are handled via front_*.tex and would otherwise duplicate (1910/1512).
    """
    out = []
    i = 0
    inside = front_command_args(front)
    while True:
        m = re.search(r"\\footnote(?:text)?(?![A-Za-z])\s*(?:\[[^\]]*\])?", front[i:])
        if not m:
            break
        abs_start = i + m.start()
        if any(a <= abs_start < b for a, b in inside):  # \author{A\footnote{..}}: the title block's note
            i = abs_start + 1
            continue
        arg, end = read_arg(front, i + m.end())
        if arg is None:
            i = abs_start + 1
            continue
        text_arg = arg.strip()
        if text_arg and text_arg not in already:
            out.append("\\footnote{" + text_arg + "}")
        i = end
    return "\n\n".join(out) + ("\n\n" if out else "")


def front_floats(front: str) -> str:
    """Figures and tables placed in the front-matter region (a teaser figure after
    \\maketitle or the abstract) are printed in the article: they go to the body start."""
    out = []
    i = 0
    while m := FLOAT_BEGIN.search(front, i):
        e = re.compile(r"\\end\s*\{" + re.escape(m[1] + m[2]) + r"\}").search(front, m.end())
        if not e:
            break
        out.append(front[m.start():e.end()])
        i = e.end()
    return "\n\n".join(out) + ("\n\n" if out else "")


def verbatim_re():
    """Code spans (verbatim, lstlisting, minted, comment, \\verb, \\lstinline) plus the document's own
    code environments from the digest (texutil registry, set at the start of main)."""
    from src.texutil import extra_verbatim_envs
    names = "verbatim\\*?|lstlisting|minted|Verbatim|comment" + "".join("|" + re.escape(n) for n in extra_verbatim_envs())
    return re.compile(
        r"\\begin\s*\{(" + names + r")\}.*?\\end\s*\{\1\}"
        r"|\\verb\*?([^A-Za-z\s]).*?\2|\\lstinline\s*\{[^}]*\}",
        re.S,
    )


VERBATIM_RE = verbatim_re()  # the defaults, as before


def leftover_macro_problems(mac: dict, texts: list[str], token_items: dict) -> list[str]:
    """Hard check after expansion: no macro 03_latex_digest admitted for expansion may remain in
    the normalized text or the formula tokens (their "source" keeps the original on purpose), and
    no name it set aside as "name does not occur in the document body" may show up either: that
    claim was then wrong (rerun6: 16 \\vect in 1409, 91 \\Mult in 2610.35037 reached through
    \\vx / \\M and left in tex-math)."""
    not_expanded = {}
    for x in mac.get("not_expanded") or []:
        if isinstance(x, dict) and x.get("name"):
            not_expanded[x["name"]] = x.get("reason", "")
        elif isinstance(x, str):
            not_expanded[x] = ""
    admitted = (set(mac.get("simple_macros") or {}) | {m.get("name") for m in mac.get("model_macros") or []
                                                       if isinstance(m, dict)}) - set(not_expanded) - {None, ""}
    claimed_unused = {n for n, why in not_expanded.items() if why == "name does not occur in the document body"}
    watch = admitted | claimed_unused
    if not watch:
        return []
    vre = verbatim_re()
    parts = [vre.sub(" ", t or "") for t in texts]
    for item in (token_items or {}).values():
        for key, val in item.items():
            if key != "source" and isinstance(val, str):
                parts.append(val)
    blob = "\n".join(parts)
    found = {}
    for name in sorted(watch):
        n = len(re.findall(r"\\" + re.escape(name) + r"(?![A-Za-z@])", blob))
        if n:
            found[name] = n
    problems = []
    for name, n in found.items():
        if name in admitted:
            problems.append(f"\\{name} was admitted for expansion but {n} use(s) remain after normalize")
        else:
            problems.append(f"\\{name}: latex_digest says the body never uses it, but {n} use(s) remain after "
                            f"normalize (reached through another macro?)")
    return problems


def model_macro(row: dict) -> Macro:
    """A 03_latex_digest model_macros row as a Macro. An empty optional default ([] in
    \\newcommand\\x[1][]{..}) stays "" (an optional argument); only a missing one is None."""
    return Macro(row["name"], int(row["nargs"]), row.get("default"), row["body"], row["source"])


def wrap_document(content: str, preamble: str = "") -> str:
    """A pandoc input document around normalized LaTeX. The content is placed, not substituted
    into a template: a "{}" in the preamble (\\newtheorem{x}{}) must not receive it."""
    return "\\documentclass{article}\n" + preamble + "\\begin{document}\n" + content + "\n\\end{document}\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    args = parser.parse_args()
    pid = args.paper_id

    flat = need(stage_dir(pid, "sources", create=False) / "main_flat.tex", "sources").read_text(encoding="utf-8")
    structure = read_json(need(stage_dir(pid, "structure", create=False) / "structure.json", "structure"))
    front = read_json(need(stage_dir(pid, "front", create=False) / "front.json", "front"))

    preamble, body, _ = split_document(flat)
    macros, skipped, def_spans = collect_macros(flat)
    body_defs = [(s, e) for s, e in collect_macros(body)[2]]
    files_dir = stage_dir(pid, "sources", create=False) / "files"
    sty_acc, _sty_report = load_sty_macros(flat, files_dir if files_dir.is_dir() else None)
    for name, sty_mac in sty_acc.items():
        macros.setdefault(name, sty_mac)
    # 03_latex_digest: drop definition-making macros, add the model's standard rewrites
    mac = read_json(need(stage_dir(pid, "latex_digest", create=False) / "latex_digest.json", "latex_digest"))
    digest_forms.register_for_paper(pid)  # texutil: the document's own code environments are verbatim
    for name in mac.get("complex_macros", []):
        macros.pop(name, None)
    for m in mac.get("model_macros", []):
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
        if body_txt and body_txt not in src:
            continue
        macros[name] = Macro(name, int(m.get("nargs") or 0), m.get("default"), body_txt, src)
    for name in not_expanded_names:
        macros.pop(name, None)

    # --- cut regions (positions are offsets in `body`) -------------------------
    edits: list[tuple[int, int, str]] = []
    drops: list[dict] = []
    headings = structure.get("headings", [])
    body_start = front.get("region_end", 0)
    for h in headings:
        if h["start"] < body_start:
            continue
        prefix = h.get("prefix") or ""
        suffix = h.get("suffix") or ""
        if h["role"] == "drop":
            edits.append((h["start"], h["end"], prefix + suffix))
            if in_dead_code(body, h["start"]):
                continue  # \\iffalse ... \\fi: recorded as dead code, the source never printed it
            drops.append({"what": "heading", "text": tex_text(h["title"]), "reason": h.get("reason", "")})
            continue
        level = max(1, min(6, int(h["level"])))
        inner = f"\\{LEVEL_COMMANDS[level]}{{XHEAD{h['id']}X {h['title_latex']}}}"
        edits.append((h["start"], h["end"], prefix + inner + suffix))
    # the printed bibliography is `references`' job: thebibliography, or an amsrefs bibdiv/biblist
    bib = bibliography_span(body)
    if bib:
        edits.append((bib[0], bib[3], ""))
    for s, e in body_defs:
        if s >= body_start:
            edits.append((s, e, ""))
    # \addcontentsline repeats a heading for the PDF's table of contents; JATS
    # has no printed contents, so the copy goes (recorded, with its formulas).
    for m in re.finditer(r"\\addcontentsline(?![A-Za-z])", body):
        if m.start() < body_start:
            continue
        i = m.end()
        args_ok = True
        for _ in range(3):
            arg, i2 = read_arg(body, i)
            if arg is None:
                args_ok = False
                break
            i = i2
        if args_ok:
            edits.append((m.start(), i, ""))
            entry = body[m.start():i]
            drops.append({"what": "toc-entry", "text": tex_text(entry), "reason": "table-of-contents copy of a heading",
                          "formulas": len(scan_math(entry))})
    text = apply_edits(body, edits)
    _already = "\n".join(
        str(front.get(k) or "")
        for k in ("title_latex", "subtitle_latex", "abstract_latex")
    )
    text = (front_floats(text[:body_start])
            + front_region_footnotes(text[:body_start], already=_already)
            + (text[body_start:] if body_start <= len(text) else ""))
    # code (verbatim, lstlisting, minted, \verb) stays as typed through every rewrite below
    text, unmask = mask_verbatim(text)
    text = expand_environments(text, mac.get("environments", []))  # after the offset-based edits
    text = longtable_heads(text, drops)
    # a float kept in a macro body (\newcommand{\fids}{\begin{table}..}) must be expanded before the
    # table/box fixes below, or its adjustbox/parbox wrappers reach pandoc and the caption is lost
    text = expand_float_macros(text, macros)
    text = mhchem(algorithms(includesvg(text)))  # pseudocode -> numbered list; \ce{} -> text
    digest_lists = digest_forms.list_envs(mac)  # enumitem \newlist environments behave as their base list
    text = box_options(item_labels(close_stray_groups(footnote_text(page_layout(table_notes(split_table_floats(starred_tables(nested_tabulars(unwrap_boxes(stacked_cells(subequations(column_types(text, defs_from=flat))))))))))), digest_lists))  # x{42} -> >{\centering}p{42pt}; FIX-06 table_notes
    # body_start precedes every edit, so slicing after editing is safe
    text = drop_gobbled(drop_dead_code(text, drops), macros, drops)  # \eat{...}: its argument is not printed
    # \topicx{adv}{Title}{sec:x} with \newcommand{\topicx}[3]{\section{#2}\label{#3}}: expansion below prints only
    # #2 and keeps the \label key. Record what is never printed (the text stays as written: #3 is a live label)
    drop_unprinted_args(text, macros, drops, keys=True, defs_text=flat)

    tokens = Tokens()
    nw = re.search(r"\\(?:numberwithin|counterwithin)\*?\s*\{equation\}\s*\{(sub)?(?:section|chapter)\}", flat)
    tokens.eq_within = (2 if nw.group(1) else 1) if nw else 0
    pre_doc = flat.split("\\begin{document}", 1)[0] if "\\begin{document}" in flat else ""
    tokens.track(expand_counter_macros(pre_doc, macros))
    tokens.use_counters()   # the model's verified `equation` rows (counters.json), when there are any
    # heading tokens: XHEADh01X -> XJATSHEADnnnnX carrying the decision
    by_id = {h["id"]: h for h in headings}

    def head_sub(m: re.Match) -> str:
        h = by_id[m.group(1)]
        return tokens.add("HEAD", {"heading": h["id"], "label": h.get("label", ""), "role": h["role"], "level": h["level"],
                                   "command": h.get("command", "")})

    text = re.sub(r"XHEAD(h\d+)X", head_sub, text)
    refs_path = stage_dir(pid, "references", create=False) / "references.json"
    refs_json = read_json(refs_path) if refs_path.exists() else {}
    if refs_json.get("cite_style"):
        cite_style = CiteStyle.from_dict(refs_json["cite_style"])
    else:
        files_dir = stage_dir(pid, "sources", create=False) / "files"
        cite_style = detect_cite_style(flat, files_dir if files_dir.is_dir() else None)
        # Persist so body/links do not fall back to CiteStyle() numeric default
        # (which turns authoryear \citet textual forms into [n] and fails CHK-01).
        if refs_path.exists():
            refs_json["cite_style"] = cite_style.to_dict()
            write_json(refs_path, refs_json)
    CITE_ALIASES.clear()
    CITE_ALIASES.update(cite_aliases(flat))
    body_tex = protect(text, tokens, macros, "body", style=cite_style)
    # macro bodies expanded by protect() may carry register set-up (\vskip-\lastskip in a table macro)
    body_tex = unmask(after_expansion(body_tex))  # register set-up / caption blank lines a macro body brought

    title_src = strip_wrapping_font(front.get("title_latex", ""))
    subtitle_src = strip_wrapping_font(front.get("subtitle_latex", ""))
    if re.search(r"\\today(?![A-Za-z])", title_src + subtitle_src + (front.get("date_text") or "")):
        printed, _ = printed_date_from_pdf(pid)
        title_src = replace_today(title_src, printed)
        subtitle_src = replace_today(subtitle_src, printed)
    title_tex = protect(mhchem(title_src), tokens, macros, "title", style=cite_style)
    subtitle_tex = protect(mhchem(subtitle_src), tokens, macros, "subtitle", style=cite_style)
    abstract_tex = protect(mhchem(front.get("abstract_latex", "")), tokens, macros, "abstract", style=cite_style)

    left = leftover_macro_problems(mac, [body_tex, title_tex, subtitle_tex, abstract_tex], tokens.items)
    if left:
        for p in left:
            print(f"FAILED: {p}", file=sys.stderr)
        return 1

    out = stage_dir(pid, "normalize")
    # standard \newtheorem preamble (03_latex_digest) so pandoc reads theorems as theorems
    pre = re.sub(r"\\ref\s*\{[^}]*\}", "", mac.get("preamble", ""))
    thm_names = theorem_counter_names(mac.get("theorems") or [])
    pre = rewrite_thm_counters(pre, thm_names)
    body_tex = rewrite_thm_counters(body_tex, thm_names)
    preamble_cmds = thm_counter_commands(preamble, thm_names)
    if preamble_cmds:
        body_tex = preamble_cmds + "\n" + body_tex
    write_text(out / "body.tex", wrap_document(body_tex, pre))
    write_text(out / "front_title.tex", wrap_document(title_tex))
    write_text(out / "front_subtitle.tex", wrap_document(subtitle_tex))
    write_text(out / "front_abstract.tex", wrap_document(abstract_tex))
    unsupported_alg = detect_unsupported_pseudocode(flat)
    write_json(out / "tokens.json", tokens.items)
    write_json(out / "drops.json", {"drops": drops, "skipped_macros": skipped,
                                    "expanded_macros": {k: v.body for k, v in macros.items()},
                                    **({"unsupported_pseudocode": unsupported_alg} if unsupported_alg else {})})
    kinds = {}
    for t in tokens.items.values():
        kinds[t["kind"]] = kinds.get(t["kind"], 0) + 1
    print(f"OK: {', '.join(f'{v} {k}' for k, v in sorted(kinds.items()))} tokens, "
          f"{len(macros)} macros expanded, {len(skipped)} left to pandoc, {len(drops)} intentional drops "
          f"-> {rel(out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
