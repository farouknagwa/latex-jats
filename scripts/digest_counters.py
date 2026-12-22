#!/usr/bin/env python3
"""03_latex_digest/counters.json: the model decides how the paper's COUNTERS print and what its CONDITIONALS
are at \\begin{document}; code measures the same things from the source and verifies every answer
(DIGEST_V5_DESIGN.md, Phase 4).

    python3 -B scripts/digest_counters.py 1406.2661v1            # ask (paid) unless counters.json is valid
    python3 -B scripts/digest_counters.py 1406.2661v1 --update   # ask again
    python3 -B scripts/digest_counters.py 1406.2661v1 --estimate # candidates, tokens and projected cost; no call
    python3 -B scripts/digest_counters.py 1406.2661v1 --no-model # reuse counters.json, else skip (LATEX_JATS_NO_MODEL=1 too)
    python3 -B scripts/pipeline.py 1406.2661v1 --only counters   # the same, as a pipeline stage

Runs right after latex_digest and facts (pipeline stage `counters`, same output folder). One model call per 80
candidates (`item = "counters"`), through the same `llm.ask` as latex_digest: thinking level from config.json
(`thinking.per_call.counters`), cost ledger (no cap), replay of an identical earlier request at $0,
fix rounds (a rejected reply goes back with its problems, at most 3 attempts).

CODE decides what is asked (completeness):

  counters      equation, figure, table, footnote (when the paper uses them), subfigure / subtable (when it has
                sub-floats), every theorem counter of the digest, every custom float counter, and every counter a
                \\newcounter, \\renewcommand{\\the<c>}, \\numberwithin, \\counterwithin, \\counterwithout,
                \\@addtoreset or \\newtheorem[..] mentions. Each gets a `body` row; an `appendix` row only when the
                paper has \\appendix and prints it differently; a `title` row only for footnotes.
  conditionals  every \\newif / class-option switch / `\\ifX` that is not a TeX or LaTeX primitive, every
                `\\iftoggle{X}`, every comment environment (\\excludecomment, \\includecomment, \\specialcomment) and
                every `\\ifdefined\\X` the paper uses; each exactly once.

and CHECKS every row against the paper:

  * every candidate once, no other name, no duplicate (counter, region);
  * `source` lines are verbatim in main_flat.tex, a local file or another archive .tex file;
  * a counter `format` is probe-expanded with sample values (\\arabic \\roman \\Roman \\alph \\Alph \\fnsymbol
    \\the<counter>, literal text) and must give a well-formed label that changes when the counter steps;
    where the paper's own \\renewcommand / \\numberwithin / \\newtheorem settles the format, the row must say the
    same; where it does not, a different format needs origin class-knowledge or package (+ reason) or a
    verbatim source in a local file; `reset_by` names existing counters and includes every reset the source
    makes;
  * a conditional's `value` must agree with code's own reading (last \\Xtrue / \\Xfalse before \\begin{document},
    `\\newif` default false, the option really in the \\documentclass line, \\excludecomment, a macro defined
    in the paper); where code cannot read it a true/false needs a verbatim source site, else it must be
    `unknown`; a switch changed after \\begin{document} must be `unknown` (per-site values are not read yet).

A row that fails goes back in a fix round. A row still failing after the rounds is DROPPED from use (listed under
`dropped`); its consumer keeps its own reading and status.json carries a note.

Output: 03_latex_digest/counters.json {schema_version 1, digest_sha256, main_flat_sha256, counters, conditionals,
dropped, ...}. A changed latex_digest.json (its decisions, not its timestamp) or main_flat.tex invalidates the
file. Consumers read it only through src/counters.py; a paper without a valid counters.json behaves exactly as before.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from pydantic import BaseModel, Field  # noqa: E402

from src import counters as C  # noqa: E402
from src.common import DEFAULT_MODEL, THINKING_LEVELS, need, read_json, rel, stage_dir, write_json  # noqa: E402
from src.config import thinking_for  # noqa: E402
from src.float_counters import class_maketitle_reading, documentclass_of, title_scope_positions  # noqa: E402
from src.texutil import ARG_CONDITIONALS, appendices_end, drop_dead_code, match_brace, read_arg, split_document  # noqa: E402

STEP = "counters"
PROMPT_STAGE = "latex_digest/counters"
DEFAULT_THINKING = thinking_for(STEP)
THINK_ALLOWANCE = {"minimal": 8000, "low": 12000, "medium": 24000, "high": 65536}
CANDIDATES_PER_CALL = 80
MAX_ATTEMPTS = 3
TOKENS_PER_ROW = 90
SOURCE_CHARS = 400

# a plain string, not a Literal: Gemini's response schema refuses an enum with an empty member ("enum[0]: cannot be
# empty"), and "" (no origin: the source states it) must stay valid. verify() checks the values.
CounterOrigin = str
ORIGINS = ("", "class-knowledge", "package")


class CounterRow(BaseModel):
    counter: str = Field(max_length=60, description="the counter name as LaTeX writes it (equation, figure, footnote, a theorem name)")
    region: Literal["body", "appendix", "title"] = Field(default="body", description=(
        "body: the main text; appendix: only when the appendix prints this counter differently; title: footnotes of "
        "the title block only"))
    format: str = Field(max_length=200, description=(
        "LaTeX text of \\the<counter> in this region, e.g. \\arabic{equation}, S\\arabic{equation}, "
        "\\thesection.\\arabic{figure}, \\fnsymbol{footnote}; for subfigure/subtable the label as printed "
        "on the panel, e.g. (\\alph{subfigure})"))
    reset_by: list[str] = Field(default_factory=list, max_length=6, description=(
        "counters whose step sets this one back to zero (\\numberwithin{equation}{section}: [section]); empty when none"))
    source: str = Field(default="", max_length=600, description=(
        "verbatim text of the paper (or a local file) that sets the format or the reset; one site per line; empty "
        "when nothing in the archive sets it"))
    origin: CounterOrigin = Field(default="", description=(
        "empty when the paper itself (or the LaTeX kernel default) decides; class-knowledge or package when the "
        "document class or a package decides and the archive does not show it"))
    package: str = Field(default="", max_length=80, description="origin package: the package as the document loads it")
    reason: str = Field(default="", max_length=240, description="origin class-knowledge or package: one line why")


class ConditionalRow(BaseModel):
    name: str = Field(max_length=80, description=(
        "ifanon, ifCLASSOPTIONcompsoc (with the if); a toggle or comment environment name; the macro of "
        "\\ifdefined\\foo (foo); exactly as listed"))
    kind: Literal["newif", "class_option", "toggle", "comment_env", "ifdefined", "other"]
    value: Literal["true", "false", "unknown"] = Field(description=(
        "at \\begin{document}; comment_env: true = its text is typeset; unknown when code cannot read it and the "
        "paper does not show it"))
    option: str = Field(default="", max_length=60, description="class_option: the \\documentclass option that switches it on")
    source: str = Field(default="", max_length=600, description=(
        "verbatim setting site(s), one per line: \\simlongfalse, \\newif\\ifanon, the \\documentclass line, "
        "\\excludecomment{x}; empty only for unknown"))
    reason: str = Field(default="", max_length=240, description="class_option or other: one line why (class knowledge)")


class DigestCounters(BaseModel):
    counters: list[CounterRow] = Field(default_factory=list)
    conditionals: list[ConditionalRow] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# What the paper contains (code's measurement)
# ---------------------------------------------------------------------------

PRIMITIVE_IFS = frozenset({
    "if", "ifcat", "ifx", "ifnum", "ifdim", "ifodd", "ifvmode", "ifhmode", "ifmmode", "ifinner", "ifvoid", "ifhbox",
    "ifvbox", "ifeof", "iftrue", "iffalse", "ifcase", "ifdefined", "ifcsname", "iffontchar", "ifincsname",
    "ifpdfprimitive", "ifpdfabsnum", "ifpdfabsdim", "iftex", "ifdimexpr", "ifnumexpr",
})
ARG_IF_NAMES = frozenset("if" + n for n in ARG_CONDITIONALS)
COUNTER_NAME = r"[A-Za-z@][A-Za-z0-9@]*"

THE_RE = re.compile(r"\\(renewcommand|newcommand|def|gdef|xdef|edef)(\*?)\s*(\{?)\\the(" + COUNTER_NAME + r")\}?")
NUMWITHIN_RE = re.compile(r"\\(numberwithin|counterwithin|counterwithout)(\*?)\s*(\[[^\]]*\])?\s*\{(" + COUNTER_NAME
                          + r")\}(?:\s*\{(" + COUNTER_NAME + r")\})?")
ADDRESET_RE = re.compile(r"\\@(addtoreset|removefromreset)\s*\{(" + COUNTER_NAME + r")\}\s*\{(" + COUNTER_NAME + r")\}")
NEWCOUNTER_RE = re.compile(r"\\newcounter\s*\{(" + COUNTER_NAME + r")\}(?:\s*\[(" + COUNTER_NAME + r")\])?")
NEWTHEOREM_RE = re.compile(r"\\newtheorem(\*?)\s*\{(" + COUNTER_NAME + r")\}")
APPENDIX_RE = re.compile(r"\\appendix(?![A-Za-z@])|\\begin\s*\{appendices\}")
MAKETITLE_RE = re.compile(r"\\maketitle(?![A-Za-z@])")
DOCCLASS_RE = re.compile(r"\\documentclass\s*(\[[^\]]*\])?\s*\{([^}]*)\}")
NEWIF_RE = re.compile(r"\\newif\s*\\(if[A-Za-z@]+)")
IFUSE_RE = re.compile(r"\\(if[A-Za-z]+)(?![A-Za-z@])")
IFTOGGLE_RE = re.compile(r"\\(?:iftoggle|nottoggle)\s*\{([^{}]*)\}")
TOGGLE_SET_RE = re.compile(r"\\(newtoggle|toggletrue|togglefalse)\s*\{([^{}]*)\}|\\settoggle\s*\{([^{}]*)\}\s*\{(true|false)\}")
COMMENTENV_RE = re.compile(r"\\(excludecomment|includecomment|specialcomment)\s*\{([A-Za-z@]+)\}")
IFDEFINED_RE = re.compile(r"\\ifdefined\s*\\([A-Za-z@]+)")
LABELFORMAT_RE = re.compile(r"labelformat\s*=\s*([A-Za-z]+)")
STD_FLOATS = {"equation": r"\\begin\s*\{(?:equation|align|gather|multline|eqnarray|flalign|alignat|dmath)\}",
              "figure": r"\\begin\s*\{(?:figure|wrapfigure|sidewaysfigure|SCfigure)\*?\}",
              "table": r"\\begin\s*\{(?:table|wraptable|sidewaystable|longtable)\*?\}",
              "footnote": r"\\footnote(?:text|mark)?(?![A-Za-z@])|\\thanks(?![A-Za-z@])"}
SUB_USE = {"subfigure": r"\\begin\s*\{subfigure\}|\\subfloat(?![A-Za-z@])|\\subcaptionbox(?![A-Za-z@])",
           "subtable": r"\\begin\s*\{subtable\}"}


@dataclass
class Event:
    pos: int
    op: str                    # the | within | without | addreset | removereset | newcounter | newtheorem | cap
    counter: str
    text: str                  # the verbatim site
    fmt: str | None = None     # op the: the body
    other: str = ""            # within / reset counter
    star: bool = False
    nested: bool = False       # inside a group or a definition: not a statement of the document's own flow
    unparsed: bool = False


@dataclass
class Measured:
    fmt: str
    resets: set[str] = field(default_factory=set)
    status: str = "default"    # default | source | unmeasurable
    sites: list[str] = field(default_factory=list)
    why: str = ""


@dataclass
class CondCand:
    group: str                 # if | toggle | env | defined
    name: str
    declared_in: str = ""      # file that declares it (\newif), "" when none we can see
    uses: int = 0
    example: str = ""
    sites: list[str] = field(default_factory=list)   # setting sites code found, verbatim
    value: bool | None = None  # code's own reading (None: cannot read)
    changes_in_body: bool = False
    why: str = ""
    option: str = ""           # class_option: the documentclass option the name suggests


@dataclass
class Paper:
    flat: str
    text: str                                  # comment-free, verbatim-free text the scans read
    body_at: int                               # offset of \begin{document} in `text`
    events: list[Event]
    app_pos: int | None
    title_pos: int | None
    counters: dict[str, dict]                  # candidate counter -> {"uses": n, "why": str}
    conds: dict[tuple[str, str], CondCand]
    corpus: list[str]                          # whitespace-collapsed texts a `source` may be found in
    load_names: dict[str, str]
    doc_class_line: str
    doc_options: set[str]
    theorem_init: dict[str, tuple[str, set[str]]]   # counter -> (format, resets) from the digest's theorem table
    known_counters: set[str]
    has_appendix: bool
    labelformat: list[str]
    title_notes: int = 0                       # \thanks / \footnote in \title, \author before \maketitle (code measured)
    app_end: int | None = None                 # `\end{appendices}` of a `\begin{appendices}` appendix: body text again after it


def collapse(text: str) -> str:
    return " ".join((text or "").split())


def _depths(text: str, positions: list[int]) -> dict[int, int]:
    """Brace depth of the text at each position (a backslash-escaped brace does not count)."""
    out: dict[int, int] = {}
    want = sorted(set(positions))
    depth, i, k = 0, 0, 0
    n = len(text)
    while k < len(want):
        while i < want[k] and i < n:
            ch = text[i]
            if ch == "\\":
                i += 2
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth = max(0, depth - 1)
            i += 1
        out[want[k]] = depth
        k += 1
    return out


def scan_events(text: str) -> list[Event]:
    """Every statement that sets how a counter prints or what resets it, in document order."""
    found: list[Event] = []
    declared = {m.group(1) for m in NEWCOUNTER_RE.finditer(text)} | {m.group(2) for m in NEWTHEOREM_RE.finditer(text)}
    for m in THE_RE.finditer(text):
        kind, counter = m.group(1), m.group(4)
        if is_anchor_name(counter) and counter not in declared:
            # hyperref's \theH<counter>: the anchor NAME of a counter (links, PDF destinations), never printed. Kept as an
            # event of its own (op "theH") so nothing reads it as a format. A counter the paper really declares with
            # such a name (\newcounter{Hypothesis}) is a counter: \theHypothesis is its format.
            found.append(Event(m.start(), "theH", counter, text[m.start():m.end()]))
            continue
        j = m.end()
        # \newcommand{\thefoo}[1]{..} takes arguments: not a plain format
        k = j
        while k < len(text) and text[k] in " \t\n":
            k += 1
        if k < len(text) and text[k] == "[" or (kind in ("def", "gdef", "xdef", "edef") and k < len(text) and text[k] == "#"):
            found.append(Event(m.start(), "the", counter, text[m.start():j], None, unparsed=True))
            continue
        body, end = read_arg(text, j)
        if body is None:
            found.append(Event(m.start(), "the", counter, text[m.start():j], None, unparsed=True))
            continue
        found.append(Event(m.start(), "the", counter, text[m.start():end], body))
    for m in NUMWITHIN_RE.finditer(text):
        op = {"numberwithin": "within", "counterwithin": "within", "counterwithout": "without"}[m.group(1)]
        found.append(Event(m.start(), op, m.group(4), m.group(0), other=m.group(5) or "", star=bool(m.group(2)),
                           unparsed=bool(m.group(3)) or not m.group(5)))
    for m in ADDRESET_RE.finditer(text):
        op = "addreset" if m.group(1) == "addtoreset" else "removereset"
        found.append(Event(m.start(), op, m.group(2), m.group(0), other=m.group(3)))
    for m in NEWCOUNTER_RE.finditer(text):
        found.append(Event(m.start(), "newcounter", m.group(1), m.group(0), other=m.group(2) or ""))
    for m in NEWTHEOREM_RE.finditer(text):
        env, star = m.group(2), bool(m.group(1))
        i = m.end()
        shared, i2 = read_arg(text, i, optional=True)
        name, i3 = read_arg(text, i2)
        within, i4 = read_arg(text, i3, optional=True)
        end = i4 if name is not None else m.end()
        if star or name is None:
            continue
        counter = (shared or "").strip() or env
        found.append(Event(m.start(), "newtheorem", env, text[m.start():end], other=(within or "").strip(),
                           star=bool(shared)))
        if shared:  # env prints the shared counter: nothing to say about env itself
            found[-1].counter = counter
            found[-1].op = "newtheorem_shared"
    for m in LABELFORMAT_RE.finditer(text):
        found.append(Event(m.start(), "cap", "labelformat", m.group(0), other=m.group(1)))
    found.sort(key=lambda e: e.pos)
    depths = _depths(text, [e.pos for e in found])
    for e in found:
        e.nested = depths.get(e.pos, 0) > 0
    return found


def is_anchor_name(counter: str) -> bool:
    """`Hfigure` (of \\theHfigure): an H followed by a lower-case letter. Whether it is hyperref's anchor or a counter
    really named so depends on the paper's declarations (scan_events, counter_problems)."""
    return counter.startswith("H") and counter[1:2].islower()


def apply_events(counter: str, region: str, events: list[Event], app_pos: int | None, title_pos: int | None,
                 init: tuple[str, set[str]] | None = None, labelformats: list[str] | None = None,
                 app_end: int | None = None) -> Measured:
    """What the paper's own text says `\\the<counter>` prints in this region and what resets it."""
    fmt = C.default_format(counter, region)
    resets: set[str] = set(init[1]) if init else set()
    status, sites, why = "default", [], ""
    if init:
        fmt, status = init[0], "source"
    for e in events:
        if e.op == "cap":
            continue
        if region == "body" and app_pos is not None and e.pos > app_pos and (app_end is None or e.pos < app_end):
            continue    # an appendix setting is the appendix row's (after \end{appendices} the body text is back)
        if region == "appendix" and app_end is not None and e.pos >= app_end:
            continue
        if region == "title" and title_pos is not None and e.pos > title_pos:
            continue
        if e.counter != counter:
            continue
        if e.op == "newtheorem_shared":
            continue
        if e.nested:
            status, why = "unmeasurable", f"{e.text.strip()[:60]} stands inside a group or a definition"
            sites.append(e.text)
            continue
        if e.unparsed:
            status, why = "unmeasurable", f"{e.text.strip()[:60]} is not a plain format code reads"
            sites.append(e.text)
            continue
        sites.append(e.text)
        if e.op == "the":
            fmt, status = e.fmt or "", ("source" if status != "unmeasurable" else status)
        elif e.op == "within":
            resets.add(e.other)
            if not e.star:
                fmt, status = r"\the" + e.other + r".\arabic{" + counter + "}", ("source" if status != "unmeasurable" else status)
            elif status == "default":
                status = "source"
        elif e.op == "without":
            resets.discard(e.other)
            if not e.star:
                fmt, status = r"\arabic{" + counter + "}", ("source" if status != "unmeasurable" else status)
        elif e.op == "addreset":
            resets.add(e.other)
            status = "source" if status == "default" else status
        elif e.op == "removereset":
            resets.discard(e.other)
        elif e.op == "newcounter":
            if e.other:
                resets.add(e.other)
                status = "source" if status == "default" else status
        elif e.op == "newtheorem":
            if e.other:
                fmt, resets = r"\the" + e.other + r".\arabic{" + counter + "}", {e.other}
            else:
                fmt, resets = r"\arabic{" + counter + "}", set()
            status = "source" if status != "unmeasurable" else status
    if counter in ("subfigure", "subtable"):
        simple, other = False, False
        for lf in labelformats or ():
            if lf == "simple":
                simple = True
            elif lf != "parens":
                other = True
        if other:
            status, why = "unmeasurable", "a \\captionsetup labelformat other than simple or parens"
        else:
            base = fmt[1:-1] if fmt.startswith("(") and fmt.endswith(")") else fmt
            if simple:
                fmt = base
                status = "source" if status == "default" else status
                sites.append("labelformat=simple")
            else:
                fmt = "(" + base + ")"
    return Measured(fmt, resets, status, sites, why)


def _strip_for_scan(flat: str) -> str:
    import latex_digest as D  # noqa: PLC0415
    return D._strip_verbatim(flat)


def build_paper(pid: str) -> tuple[Paper, dict, str, Path | None, dict[str, str]]:
    """(measured paper, digest, flat text, files_dir, local_texts) for the stored digest."""
    import latex_digest as D  # noqa: PLC0415
    from src import digest_forms  # noqa: PLC0415
    C.clear()  # code reads the raw source here, not through an earlier answer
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
    events = scan_events(text)
    app = APPENDIX_RE.search(text, body_at)
    mt = MAKETITLE_RE.search(text, body_at)
    others = D.other_tex_not_inlined(files_dir)
    corpus = [collapse(flat)] + [collapse(t) for t in local_texts.values()] + [collapse(t) for _n, t in others]
    dm = DOCCLASS_RE.search(text)
    options: set[str] = set()
    if dm and dm.group(1):
        for tok in dm.group(1)[1:-1].split(","):
            tok = tok.strip()
            if tok:
                options.add(tok.split("=")[0].strip())
    theorem_init: dict[str, tuple[str, set[str]]] = {}
    for t in digest.get("theorems") or []:
        if not isinstance(t, dict) or t.get("numbered") is False:
            continue
        counter = t.get("counter") or t.get("env")
        if not counter or not C.COUNTER_RE.fullmatch(counter):
            continue
        within = (t.get("within") or "").strip()
        if (t.get("counter") or t.get("env")) != t.get("env") and not within:
            within = ""  # a sharer: the owner row carries the format
        theorem_init.setdefault(counter, (r"\the" + within + r".\arabic{" + counter + "}" if within else r"\arabic{" + counter + "}",
                                          {within} if within else set()))
    for env, info in digest_forms.float_envs(digest).items():
        counter = info.get("counter") or env
        within = info.get("within") or ""
        theorem_init.setdefault(counter, (r"\the" + within + r".\arabic{" + counter + "}" if within else r"\arabic{" + counter + "}",
                                          {within} if within else set()))
    paper = Paper(flat=flat, text=text, body_at=body_at, events=events, app_pos=app.start() if app else None,
                  app_end=appendices_end(text, app.start()) if app else None,
                  title_pos=mt.start() if mt else None, counters={}, conds={}, corpus=corpus, load_names=load_names,
                  doc_class_line=collapse(dm.group(0)) if dm else "", doc_options=options,
                  theorem_init=theorem_init, known_counters=set(), has_appendix=app is not None,
                  labelformat=[e.other for e in events if e.op == "cap"])
    find_counter_candidates(paper)
    find_conditional_candidates(paper, local_texts)
    return paper, digest, flat, files_dir, local_texts


def find_counter_candidates(paper: Paper) -> None:
    text = paper.text
    body = text[paper.body_at:]
    cands: dict[str, dict] = {}
    for counter, rx in STD_FLOATS.items():
        n = len(re.findall(rx, body))
        if n:
            cands[counter] = {"uses": n}
    # a \thanks / \footnote in \title, \author, \date before \maketitle is a title note: its mark is the class's, so
    # the footnote counter is asked even when the body has no footnote (the same positions footnote_label_plan numbers)
    # (read through the typeset view of the title block: a footnote a paper macro prints inside \title{\mytitle} is one)
    if paper.title_pos is not None:
        from src import typeset  # noqa: PLC0415
        view = typeset.printed_title_block(text)
        paper.title_notes = len(title_scope_positions(view, paper.title_pos + len(view) - len(text)))
    else:
        paper.title_notes = 0
    if paper.title_notes:
        cands.setdefault("footnote", {"uses": 0})
    for counter, rx in SUB_USE.items():
        n = len(re.findall(rx, body))
        if n:
            cands[counter] = {"uses": n}
    for e in paper.events:
        if e.op in ("cap", "newtheorem_shared", "theH"):   # theH: hyperref's anchor name, not a counter to ask about
            continue
        if e.op == "newtheorem" or e.op == "newcounter" or e.counter in cands or e.op in ("the", "within", "without", "addreset", "removereset"):
            cands.setdefault(e.counter, {"uses": 0})
    for counter in paper.theorem_init:
        cands.setdefault(counter, {"uses": 0})
    paper.counters = cands
    known = set(C.KERNEL_COUNTERS) | set(cands)
    known |= {e.counter for e in paper.events if e.op in ("newcounter", "newtheorem", "newtheorem_shared")}
    known |= {e.other for e in paper.events if e.op == "newtheorem_shared"}
    paper.known_counters = known


def _use_site(text: str, pos: int, width: int = 110) -> str:
    return collapse(text[max(0, pos - 30):pos + width])


def find_conditional_candidates(paper: Paper, local_texts: dict[str, str]) -> None:
    text, at = paper.text, paper.body_at
    conds: dict[tuple[str, str], CondCand] = {}
    declared: dict[str, str] = {}
    for m in NEWIF_RE.finditer(text):
        declared.setdefault(m.group(1), "main_flat.tex")
    for fname, t in local_texts.items():
        for m in NEWIF_RE.finditer(t):
            declared.setdefault(m.group(1), fname)
    for m in IFUSE_RE.finditer(text):
        name = m.group(1)
        if name in PRIMITIVE_IFS or name in ARG_IF_NAMES or name in ("ifthenelse",):
            continue
        before = text[max(0, m.start() - 24):m.start()]
        if re.search(r"\\(?:newif|let|def|gdef|edef|xdef|expandafter|ifx|ifcat)\s*$", before):
            continue
        cand = conds.setdefault(("if", name), CondCand("if", name, declared_in=declared.get(name, "")))
        cand.uses += 1
        if not cand.example:
            cand.example = _use_site(text, m.start())
    for m in IFTOGGLE_RE.finditer(text):
        name = m.group(1).strip()
        if not NAME_OK.fullmatch(name):
            continue
        cand = conds.setdefault(("toggle", name), CondCand("toggle", name))
        cand.uses += 1
        if not cand.example:
            cand.example = _use_site(text, m.start())
    envs_used = set(re.findall(r"\\begin\s*\{([A-Za-z@]+)\}", text[at:]))
    for src_text in [text] + list(local_texts.values()):
        for m in COMMENTENV_RE.finditer(src_text):
            name = m.group(2)
            if name in envs_used or src_text is text:
                cand = conds.setdefault(("env", name), CondCand("env", name))
                cand.uses = len(re.findall(r"\\begin\s*\{" + re.escape(name) + r"\}", text[at:]))
                if not cand.example:
                    cand.example = collapse(m.group(0))
    for m in IFDEFINED_RE.finditer(text):
        name = m.group(1)
        cand = conds.setdefault(("defined", name), CondCand("defined", name))
        cand.uses += 1
        if not cand.example:
            cand.example = _use_site(text, m.start())
    # the envs entry only counts when the environment is used in the body
    for k in [k for k, v in conds.items() if v.group == "env" and v.uses == 0]:
        del conds[k]
    for cand in conds.values():
        measure_conditional(paper, cand, local_texts)
    paper.conds = conds


NAME_OK = re.compile(r"[A-Za-z@][A-Za-z0-9@_.:-]*")


def measure_conditional(paper: Paper, cand: CondCand, local_texts: dict[str, str]) -> None:
    """Code's own reading of one conditional: value (True/False/None), the verbatim sites, whether it changes in the body."""
    text, at = paper.text, paper.body_at
    sites: list[str] = []
    if cand.group == "if":
        x = cand.name[2:]
        rx = re.compile(r"\\" + re.escape(x) + r"(true|false)(?![A-Za-z@])")
        hits = [(m.start(), m.group(1) == "true", m.group(0)) for m in rx.finditer(text)]
        local_hits = [(fname, m.group(0)) for fname, t in local_texts.items() for m in rx.finditer(t)]
        if cand.name.startswith("ifCLASSOPTION"):
            cand.option = cand.name[len("ifCLASSOPTION"):]
        if any(p > at for p, _v, _s in hits):
            cand.changes_in_body = True
        pre = [h for h in hits if h[0] <= at]
        depths = _depths(text, [h[0] for h in pre])
        if any(depths.get(h[0], 0) > 0 for h in pre):
            cand.why = "set inside a group or a macro definition"
        elif pre:
            cand.value, sites = pre[-1][1], [h[2] for h in pre]
        elif local_hits:
            cand.why = f"set in the local file {local_hits[0][0]}: {local_hits[0][1]}"
            sites = [local_hits[0][1]]
        elif cand.declared_in:
            cand.value = False
            sites = [f"\\newif\\{cand.name}"]
        if cand.changes_in_body:
            cand.value, cand.why = None, "changes after \\begin{document}"
            sites = [h[2] for h in hits]
        if cand.option and cand.value is None and not cand.changes_in_body and not cand.declared_in:
            if cand.option in paper.doc_options:
                cand.value, sites = True, [paper.doc_class_line]
    elif cand.group == "toggle":
        state, sites_all, nested = None, [], False
        positions = [m.start() for m in TOGGLE_SET_RE.finditer(text)]
        depths = _depths(text, positions)
        for m in TOGGLE_SET_RE.finditer(text):
            if m.group(2) != cand.name and m.group(3) != cand.name:
                continue
            if m.start() > at:
                cand.changes_in_body = True
            if depths.get(m.start(), 0) > 0:
                nested = True
            sites_all.append(m.group(0))
            if m.start() <= at:
                if m.group(1) == "newtoggle":
                    state = False if state is None else state
                elif m.group(1) in ("toggletrue", "togglefalse"):
                    state = m.group(1) == "toggletrue"
                else:
                    state = m.group(4) == "true"
        sites = sites_all
        if cand.changes_in_body:
            cand.why = "changes after \\begin{document}"
        elif nested:
            cand.why = "set inside a group or a macro definition"
        elif state is not None:
            cand.value = state
    elif cand.group == "env":
        for src_text in [text] + list(local_texts.values()):
            for m in COMMENTENV_RE.finditer(src_text):
                if m.group(2) == cand.name:
                    sites.append(m.group(0))
                    if m.group(1) == "excludecomment":
                        cand.value = False
                    elif m.group(1) == "includecomment":
                        cand.value = True
                    else:
                        cand.value, cand.why = None, "\\specialcomment: code cannot tell what it prints"
                        break
    elif cand.group == "defined":
        rx = re.compile(r"\\(?:newcommand|renewcommand|providecommand|DeclareRobustCommand|def|gdef|edef|xdef|let|"
                        r"DeclareMathOperator|newcounter)\*?\s*\{?\\" + re.escape(cand.name) + r"(?![A-Za-z@])")
        for src_text in [text] + list(local_texts.values()):
            m = rx.search(src_text)
            if m:
                cand.value, sites = True, [m.group(0)]
                break
    cand.sites = sites


# ---------------------------------------------------------------------------
# Verification
# ---------------------------------------------------------------------------

def verbatim(line: str, paper: Paper) -> bool:
    line = collapse(line)
    return bool(line) and any(line in blob for blob in paper.corpus)


def source_lines(source: str) -> list[str]:
    return [ln.strip() for ln in (source or "").splitlines() if ln.strip()]


def counter_key(r: CounterRow) -> tuple[str, str]:
    return (r.counter.strip(), r.region)


def cond_group(r: ConditionalRow) -> tuple[str, str]:
    return (C.KIND_GROUP[r.kind], r.name.strip().lstrip("\\"))


def candidate_keys(paper: Paper) -> list[tuple]:
    out: list[tuple] = [("counter", c) for c in sorted(paper.counters, key=_counter_order)]
    out += [("cond", g, n) for (g, n) in sorted(paper.conds)]
    return out


def _counter_order(c: str) -> tuple:
    order = ["equation", "figure", "table", "footnote", "subfigure", "subtable"]
    return (order.index(c), c) if c in order else (len(order), c)


def region_allowed(paper: Paper, counter: str, region: str) -> str:
    """"" when the paper can have a row for this region, else why not."""
    if region == "body":
        return ""
    if region == "appendix":
        return "" if paper.has_appendix else "the paper has no \\appendix"
    if region == "title":
        if counter != "footnote":
            return "only footnotes have a title region"
        return "" if paper.title_pos is not None else "the paper has no \\maketitle"
    return f"unknown region {region!r}"


def measured_for(paper: Paper, counter: str, region: str) -> Measured:
    m = apply_events(counter, region, paper.events, paper.app_pos, paper.title_pos,
                     paper.theorem_init.get(counter), paper.labelformat, app_end=paper.app_end)
    if counter == "footnote" and region == "title" and m.status == "default":
        # what \maketitle prints is the CLASS's: read from the compiled branch of its \maketitle (report and book
        # print 1, article prints *), never the kernel's \fnsymbol default; unreadable -> the row needs its own witness
        reading = class_maketitle_reading(*documentclass_of(paper.text))
        if reading.value is None:
            return Measured(fmt=m.fmt, status="unmeasurable", why=reading.why)
        return Measured(fmt=r"\fnsymbol{footnote}" if reading.value else r"\arabic{footnote}", resets=m.resets,
                        status="default", sites=m.sites, why=m.why)
    return m


def anchor_in(text: str, paper: Paper) -> str:
    """The first `theH<name>` in this text (of \\theH<name>) that is hyperref's anchor name: `H<name>` starts with H +
    a lower-case letter and the paper declares no counter of that name. "" when there is none."""
    for m in re.finditer(r"\\(theH[a-z][A-Za-z@]*)", text or ""):
        name = m.group(1)[3:]
        if name not in paper.known_counters:
            return m.group(1)
    return ""


def counter_problems(r: CounterRow, paper: Paper, rows_by_region: dict[str, dict[str, str]]) -> tuple[list[str], str, str]:
    """(problems, witness, warning) for one counter row of a candidate counter."""
    lab = f"counter {r.counter} ({r.region})"
    probs: list[str] = []
    why_not = region_allowed(paper, r.counter, r.region)
    if why_not:
        return [f"{lab}: no {r.region} row: {why_not}"], "", ""
    fmt = r.format
    label, reason = C.probe(fmt, r.counter, r.region, rows_by_region.get(r.region), extra={})
    if label is None:
        probs.append(f"{lab}: format {fmt!r} fails the probe expansion: {reason}")
    for name in r.reset_by:
        if name not in paper.known_counters:
            probs.append(f"{lab}: reset_by {name!r} is not a counter of this paper (LaTeX counters, \\newcounter "
                         f"names and theorem/float counters are known: {', '.join(sorted(paper.known_counters)[:30])})")
    if r.source.strip():
        bad = [ln for ln in source_lines(r.source) if not verbatim(ln, paper)]
        if bad:
            probs.append(f"{lab}: source is not verbatim in main_flat.tex or an archive file: {bad[0][:80]!r}")
        anchors = [ln for ln in source_lines(r.source) if anchor_in(ln, paper)]
        if anchors:
            probs.append(f"{lab}: source line {anchors[0][:80]!r} sets hyperref's anchor name (\\theH<counter>), which is "
                         f"never printed; give the line that sets \\the{r.counter} itself, or leave source empty")
    anchor = anchor_in(fmt, paper)
    if anchor:
        probs.append(f"{lab}: format uses \\{anchor}, hyperref's anchor name (a link target, never printed); write "
                     f"the printed \\the<counter> it stands next to, e.g. \\the{anchor[4:]}")
    if r.origin not in ORIGINS:
        probs.append(f"{lab}: origin must be empty (the source states it), class-knowledge or package, not {r.origin!r}")
    if r.origin == "package":
        pkg = (r.package or "").strip()
        if not pkg:
            probs.append(f"{lab}: origin package needs the package name")
        elif pkg not in paper.load_names:
            probs.append(f"{lab}: package {pkg!r} is not loaded by \\documentclass, \\usepackage or \\RequirePackage")
    if r.origin in ("class-knowledge", "package") and not r.reason.strip():
        probs.append(f"{lab}: origin {r.origin} needs a one-line reason")
    m = measured_for(paper, r.counter, r.region)
    witness, warning = "", ""
    if label is not None:
        if m.status == "source":
            if C.canon(fmt) != C.canon(m.fmt):
                probs.append(f"{lab}: the paper's own text makes \\the{r.counter} print {m.fmt!r} "
                             f"({'; '.join(collapse(s)[:70] for s in m.sites[:3])}); the format must say so")
            else:
                witness = f"format as the paper writes it: {collapse(m.sites[0])[:80] if m.sites else m.fmt}"
            missing = m.resets - set(r.reset_by)
            if missing:
                probs.append(f"{lab}: the source resets it by {', '.join(sorted(missing))} "
                             f"({'; '.join(collapse(s)[:70] for s in m.sites[:3])}); reset_by must include it")
            extra = set(r.reset_by) - m.resets
            if extra and r.origin == "":
                probs.append(f"{lab}: reset_by {', '.join(sorted(extra))} is not in the source; if a class or package "
                             f"does it, say origin class-knowledge or package with a reason")
        elif m.status == "default":
            if C.canon(fmt) == C.canon(m.fmt) and not r.reset_by:
                witness = "kernel default; nothing in the paper changes it"
            elif C.canon(fmt) == C.canon(m.fmt):
                if r.origin == "":
                    probs.append(f"{lab}: reset_by {', '.join(r.reset_by)} is not in the source; if a class or package "
                                 f"does it, say origin class-knowledge or package with a reason")
                else:
                    warning = f"reset by {', '.join(r.reset_by)} from {r.origin} knowledge, not in the archive"
            elif r.origin in ("class-knowledge", "package"):
                warning = f"format from {r.origin} knowledge, not in the archive ({r.reason.strip()[:100]}); the PDF is the evidence"
            elif r.source.strip():
                witness = "format from a verbatim source site: " + collapse(source_lines(r.source)[0])[:80]
            else:
                probs.append(f"{lab}: nothing in the paper changes \\the{r.counter} from {m.fmt!r}; a different format "
                             f"needs a verbatim source or origin class-knowledge / package with a reason")
        else:  # unmeasurable
            if not (r.source.strip() or r.origin):
                probs.append(f"{lab}: code cannot read the setting ({m.why}); give a verbatim source or origin "
                             f"class-knowledge / package with a reason")
            else:
                witness = f"unmeasured by code ({m.why}); probe expansion only"
    return probs, witness, warning


def show_name(group: str, name: str) -> str:
    """How the text writes a conditional: \\ifX for a switch, the bare name otherwise."""
    return ("\\" + name) if group == "if" else name


def cond_problems(r: ConditionalRow, cand: CondCand, paper: Paper) -> tuple[list[str], str]:
    lab = "conditional " + show_name(cand.group, cand.name)
    probs: list[str] = []
    witness = ""
    group = C.KIND_GROUP[r.kind]
    if group != cand.group:
        probs.append(f"{lab}: kind {r.kind} does not fit how the paper writes it "
                     f"(group {cand.group}: if -> newif|class_option|other, toggle, env -> comment_env, defined -> ifdefined)")
        return probs, witness
    if cand.group == "if" and cand.declared_in and r.kind != "newif":
        probs.append(f"{lab}: it is declared with \\newif in {cand.declared_in}; kind is newif")
    if r.kind == "class_option" and not (r.option.strip() or cand.option):
        probs.append(f"{lab}: kind class_option needs option (the \\documentclass option that switches it on)")
    lines = source_lines(r.source)
    bad = [ln for ln in lines if not verbatim(ln, paper)]
    if bad:
        probs.append(f"{lab}: source is not verbatim in main_flat.tex or an archive file: {bad[0][:80]!r}")
    if r.value == "unknown":
        return probs, witness
    want = r.value == "true"
    if cand.changes_in_body:
        probs.append(f"{lab}: it changes after \\begin{{document}} ({'; '.join(cand.sites[:3])}); per-site values are not "
                     f"read yet, answer unknown")
        return probs, witness
    if cand.value is not None:
        if want != cand.value:
            probs.append(f"{lab}: value {r.value}, but the source says {'true' if cand.value else 'false'} at "
                         f"\\begin{{document}} ({'; '.join(collapse(s)[:70] for s in cand.sites[:3])})")
        else:
            witness = "as the source reads at \\begin{document}: " + "; ".join(collapse(s)[:70] for s in cand.sites[:3])
        return probs, witness
    option = (r.option.strip() or cand.option)
    if r.kind == "class_option" and option:
        if option in paper.doc_options:
            if not want:
                probs.append(f"{lab}: option {option} is in the \\documentclass line ({paper.doc_class_line[:80]}); value must be true")
            else:
                witness = f"option {option} is in {paper.doc_class_line[:80]}"
        else:
            if not lines:
                probs.append(f"{lab}: option {option} is not in the \\documentclass line; give that line as source for a "
                             f"value, or answer unknown")
            elif want and not r.reason.strip():
                probs.append(f"{lab}: option {option} is absent, so true is a class default; say why in reason")
            else:
                witness = f"option {option} is absent from {paper.doc_class_line[:80]}" + (" (class default, model knowledge)" if want else "")
        return probs, witness
    # code cannot read it: a true/false needs a verbatim site that names it
    if not lines:
        probs.append(f"{lab}: code cannot read its value ({cand.why or 'no setting in the paper'}); true/false needs a "
                     f"verbatim source site, else answer unknown")
    elif not any(cand.name in ln or cand.name[2:] in ln for ln in lines):
        probs.append(f"{lab}: source does not mention {cand.name}; give the setting site or answer unknown")
    else:
        witness = "model value on a verbatim site; code could not read it: " + "; ".join(collapse(s)[:70] for s in lines[:2])
    return probs, witness


def verify(counter_rows: list[CounterRow], cond_rows: list[ConditionalRow], asked: list[tuple], paper: Paper):
    """(problems per row key, problems about the reply as a whole, witness per row key, warnings per key)."""
    per: dict[str, list[str]] = {}
    whole: list[str] = []
    wit: dict[str, str] = {}
    warn: dict[str, str] = {}
    want_c = {a[1] for a in asked if a[0] == "counter"}
    want_k = {(a[1], a[2]) for a in asked if a[0] == "cond"}
    seen_c: dict[tuple[str, str], int] = {}
    for r in counter_rows:
        k = counter_key(r)
        seen_c[k] = seen_c.get(k, 0) + 1
    seen_k: dict[tuple[str, str], int] = {}
    for r in conditional_keys(cond_rows):
        seen_k[r] = seen_k.get(r, 0) + 1
    for (c, region), n in seen_c.items():
        if c not in want_c:
            whole.append(f"counter {c}: not in the list asked; return counter rows only for the counters listed")
        elif n > 1:
            whole.append(f"counter {c} ({region}): {n} rows; one row per counter and region")
    for k, n in seen_k.items():
        if k not in want_k:
            whole.append(f"conditional {k[1]}: not in the list asked; return rows only for the conditionals listed")
        elif n > 1:
            whole.append(f"conditional {k[1]}: {n} rows; every conditional gets exactly one row")
    missing = [c for c in sorted(want_c, key=_counter_order) if (c, "body") not in seen_c]
    if missing:
        whole.append(f"missing body row(s) for counter(s): {', '.join(missing[:40])}")
    missing_k = [k for k in sorted(want_k) if k not in seen_k]
    if missing_k:
        whole.append("missing row(s) for conditional(s): " + ", ".join(show_name(g, n) for g, n in missing_k[:40]))
    rows_by_region: dict[str, dict[str, str]] = {}
    for r in counter_rows:
        rows_by_region.setdefault(r.region, {})[r.counter.strip()] = r.format
    for r in counter_rows:
        k = counter_key(r)
        if k[0] not in want_c or seen_c[k] > 1:
            continue
        probs, w, wa = counter_problems(r.model_copy(update={"counter": k[0]}), paper, rows_by_region)
        if probs:
            per[ckey(*k)] = probs
        if w:
            wit[ckey(*k)] = w
        if wa:
            warn[ckey(*k)] = wa
    for r in cond_rows:
        g, n = cond_group(r)
        if (g, n) not in want_k or seen_k[(g, n)] > 1:
            continue
        probs, w = cond_problems(r.model_copy(update={"name": n}), paper.conds[(g, n)], paper)
        if probs:
            per[kkey(g, n)] = probs
        if w:
            wit[kkey(g, n)] = w
    return per, whole, wit, warn


def conditional_keys(rows: list[ConditionalRow]) -> list[tuple[str, str]]:
    return [cond_group(r) for r in rows]


def ckey(counter: str, region: str) -> str:
    return f"counter:{counter}:{region}"


def kkey(group: str, name: str) -> str:
    return f"cond:{group}:{name}"


def problems_of(counter_rows, cond_rows, asked, paper) -> list[str]:
    per, whole, _, _ = verify(counter_rows, cond_rows, asked, paper)
    return whole + [p for ps in per.values() for p in ps]


def accepted_rows(counter_rows: list[CounterRow], cond_rows: list[ConditionalRow], asked: list[tuple], paper: Paper):
    """(good counters, good conditionals, dropped): verified rows as dicts with their witness; a row that fails, is
    duplicated or was not asked is dropped; a candidate without a usable row is dropped with its reason."""
    per, whole, wit, warn = verify(counter_rows, cond_rows, asked, paper)
    want_c = {a[1] for a in asked if a[0] == "counter"}
    want_k = {(a[1], a[2]) for a in asked if a[0] == "cond"}
    good_c: list[dict] = []
    good_k: list[dict] = []
    dropped: list[dict] = []
    seen_c: dict[tuple[str, str], int] = {}
    for r in counter_rows:
        seen_c[counter_key(r)] = seen_c.get(counter_key(r), 0) + 1
    seen_k: dict[tuple[str, str], int] = {}
    for k in conditional_keys(cond_rows):
        seen_k[k] = seen_k.get(k, 0) + 1
    done: set = set()
    for r in counter_rows:
        k = counter_key(r)
        if k in done or k[0] not in want_c:
            continue
        done.add(k)
        hard = per.get(ckey(*k), [])
        if seen_c[k] > 1 or hard:
            dropped.append({"kind": "counter", "counter": k[0], "region": k[1], "problems": hard or [f"{seen_c[k]} rows"]})
            continue
        row = r.model_copy(update={"counter": k[0]}).model_dump(exclude_none=True)
        row = {f: v for f, v in row.items() if v not in ("", [])}
        row.setdefault("reset_by", [])
        row.setdefault("region", "body")
        if ckey(*k) in wit:
            row["witness"] = wit[ckey(*k)]
        if ckey(*k) in warn:
            row["warning"] = warn[ckey(*k)]
        good_c.append(row)
    for c in sorted(want_c, key=_counter_order):
        if (c, "body") not in seen_c:
            dropped.append({"kind": "counter", "counter": c, "region": "body", "problems": ["no row"]})
    done = set()
    for r in cond_rows:
        k = cond_group(r)
        if k in done or k not in want_k:
            continue
        done.add(k)
        hard = per.get(kkey(*k), [])
        if seen_k[k] > 1 or hard:
            dropped.append({"kind": "conditional", "group": k[0], "name": k[1], "problems": hard or [f"{seen_k[k]} rows"]})
            continue
        row = r.model_copy(update={"name": k[1]}).model_dump(exclude_none=True)
        row = {f: v for f, v in row.items() if v != ""}
        if kkey(*k) in wit:
            row["witness"] = wit[kkey(*k)]
        good_k.append(row)
    for k in sorted(want_k):
        if k not in seen_k:
            dropped.append({"kind": "conditional", "group": k[0], "name": k[1], "problems": ["no row"]})
    return good_c, good_k, dropped


def merge_kept(good_c, good_k, dropped, kept_c: dict, kept_k: dict):
    """Rows that verified in an earlier attempt win over a later attempt that dropped or changed them."""
    have_c = {(r["counter"], r.get("region", "body")) for r in good_c}
    out_c = [kept_c.get((r["counter"], r.get("region", "body")), r) for r in good_c]
    out_c += [row for k, row in kept_c.items() if k not in have_c]
    have_k = {(C.KIND_GROUP[r["kind"]], r["name"]) for r in good_k}
    out_k = [kept_k.get((C.KIND_GROUP[r["kind"]], r["name"]), r) for r in good_k]
    out_k += [row for k, row in kept_k.items() if k not in have_k]
    keep = []
    for d in dropped:
        if d["kind"] == "counter" and (d["counter"], d["region"]) in kept_c:
            continue
        if d["kind"] == "conditional" and (d["group"], d["name"]) in kept_k:
            continue
        keep.append(d)
    return out_c, out_k, keep


# ---------------------------------------------------------------------------
# Payload
# ---------------------------------------------------------------------------

def build_payload(flat: str, files_dir: Path | None, local_texts: dict[str, str], loaded: set[str],
                  paper: Paper, asked: list[tuple], slice_note: str = "") -> str:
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
    parts.append("\nLOADED CLASSES AND PACKAGES (as the document or a loaded local file loads it; code measured):")
    classes = sorted(n for n, k in paper.load_names.items() if k == "class")
    pkgs = sorted(n for n, k in paper.load_names.items() if k == "package")
    parts.append("  class: " + (", ".join(classes) or "(none)"))
    parts.append("  packages: " + (", ".join(pkgs) or "(none)"))
    parts.append(f"\nDOCUMENT CLASS LINE (code measured): {paper.doc_class_line or '(none)'}")
    appendix = "the paper has \\appendix" if paper.has_appendix else "the paper has no \\appendix: answer region body only"
    title = "the paper calls \\maketitle" if paper.title_pos is not None else "no \\maketitle"
    parts.append(f"APPENDIX (code measured): {appendix}")
    parts.append(f"TITLE BLOCK (code measured): {title}")
    want_c = [a[1] for a in asked if a[0] == "counter"]
    parts.append("\nCOUNTERS TO ANSWER (one `body` row each; an `appendix` row only when the appendix prints it differently; "
                 "a `title` row only for footnote; no other counter):")
    if not want_c:
        parts.append("(none)")
    for c in want_c:
        info = paper.counters[c]
        line = f"- {c}  (used {info['uses']} time(s) in the body)" if info["uses"] else f"- {c}  (declared or set by the paper)"
        parts.append(line)
        if c == "footnote" and paper.title_notes and not info["uses"]:
            # only asked because of the title notes: say so (a paper that already asks about body footnotes keeps its
            # request text, so a stored reply still replays)
            parts.append(f"    {paper.title_notes} title note(s) (\\thanks or \\footnote in \\title / \\author before \\maketitle, code "
                         f"measured): also answer the `title` row, the mark the class prints for them (the PDF is the evidence)")
        anchors = sorted({e.counter for e in paper.events if e.op == "theH" and e.counter[1:] == c})
        if anchors:
            parts.append(f"    hyperref sets \\the{anchors[0]}: the anchor NAME of this counter (never printed); it is not a format, ignore it")
        shown_before: list[str] = []
        for region in ("body", "appendix", "title"):
            if region_allowed(paper, c, region):
                continue
            m = measured_for(paper, c, region)
            if m.sites and m.sites != shown_before:
                shown_before = m.sites
                shown = "; ".join(collapse(s)[:160] for s in m.sites[:4])
                parts.append(f"    settings code found for {region} (verbatim, in order): {shown}")
    want_k = [(a[1], a[2]) for a in asked if a[0] == "cond"]
    parts.append("\nCONDITIONALS TO ANSWER (exactly one row each, no other name; `name` exactly as listed):")
    if not want_k:
        parts.append("(none)")
    for k in want_k:
        cand = paper.conds[k]
        shown = show_name(cand.group, cand.name)
        head = {"if": "switch", "toggle": "etoolbox toggle", "env": "comment environment", "defined": "\\ifdefined test of the macro"}[cand.group]
        decl = f"; declared by \\newif in {cand.declared_in}" if cand.declared_in else (
            "; no \\newif in the archive (the class or a package defines it, or the test is not a \\newif switch)" if cand.group == "if" else "")
        parts.append(f"- {shown}  ({head}; used {cand.uses} time(s){decl})")
        if cand.example:
            parts.append(f"    use: {cand.example}")
        if cand.sites:
            parts.append("    setting sites code found (verbatim): " + "; ".join(collapse(s)[:160] for s in cand.sites[:4]))
        if cand.changes_in_body:
            parts.append("    it changes after \\begin{document}: answer unknown")
        elif cand.value is None and cand.why:
            parts.append(f"    code could not read it: {cand.why}")
        if cand.option:
            parts.append(f"    suggested class option: {cand.option}")
    if slice_note:
        parts.append("\n" + slice_note)
    return "\n".join(parts)


def output_ceiling(level: str, n_rows: int) -> int:
    return min(65536, THINK_ALLOWANCE.get(level, 65536) + TOKENS_PER_ROW * max(0, n_rows) + 2000)


def chunks(items: list, n: int | None = None) -> list[list]:
    n = n or CANDIDATES_PER_CALL
    out = [items[i:i + n] for i in range(0, len(items), n)] if items else []
    if len(out) >= 2 and len(out[-1]) < 10:
        last = out.pop()
        out[-1] = out[-1] + last
    return out


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# Stage
# ---------------------------------------------------------------------------

def counters_file(pid: str) -> Path:
    return stage_dir(pid, "latex_digest") / C.COUNTERS_FILE


def refresh_inventory(pid: str) -> None:
    """02_inventory counts what the typeset text holds; a conditional with a known value changes which branch
    that is. When the values differ from the ones the inventory was built with, it is rebuilt ($0, deterministic)
    so every later stage compares against the same count."""
    inv_path = stage_dir(pid, "inventory", create=False) / "source_inventory.json"
    if not inv_path.exists():
        return
    sig = signature()
    try:
        have = read_json(inv_path).get("counters_conditionals")
    except (OSError, ValueError):
        have = None
    if (have or []) == sig:
        return
    print(f"counters: conditional values {sig or '(none)'} differ from the inventory's; rebuilding 02_inventory ($0)")
    subprocess.call([sys.executable, "-B", str(SCRIPT_DIR / "inventory.py"), pid])


def signature() -> list[str]:
    """The known conditional values as the inventory records them (sorted `group:name=value`)."""
    return sorted(f"{g}:{n}={'true' if v else 'false'}" for g, d in C.conditional_values().items() for n, v in d.items())


def write_counters(pid: str, digest: dict, flat: str, model: str, thinking: str, asked: list, good_c: list[dict],
                   good_k: list[dict], dropped: list[dict], calls_log: list[dict], now: str) -> Path:
    out = counters_file(pid)
    write_json(out, {
        "schema_version": C.SCHEMA_VERSION,
        "paper_id": pid,
        "model": model,
        "thinking": thinking,
        "digest_sha256": C.digest_hash(digest),
        "main_flat_sha256": sha256_text(flat),
        "asked": [list(a) for a in asked],
        "counters": good_c,
        "conditionals": good_k,
        "dropped": dropped,
        "written_at": now,
        "calls": calls_log,
    })
    return out


def estimate(pid: str, thinking: str) -> dict:
    """Candidates, estimated input/output tokens and projected cost of the counters call(s). No call."""
    from src.llm import ask  # noqa: F401, PLC0415  (import check only)
    from src import ledger  # noqa: PLC0415
    from src.prompting import assemble  # noqa: PLC0415
    import latex_digest as D  # noqa: PLC0415
    paper, digest, flat, files_dir, local_texts = build_paper(pid)
    asked = candidate_keys(paper)
    loaded = set(D.scan_loaded_files(flat, files_dir))
    prompt = assemble(PROMPT_STAGE).text
    total_in = total_out = 0
    usd = 0.0
    sl = chunks(asked) or [[]]
    for items in sl:
        payload = build_payload(flat, files_dir, local_texts, loaded, paper, items)
        est_in = (len(prompt) + len(payload)) // 3
        ceiling = output_ceiling(thinking, len(items))
        total_in += est_in
        total_out += ceiling
        usd += ledger.project_call_usd(DEFAULT_MODEL, est_in, ceiling)
    return {"paper_id": pid, "candidates": len(asked), "counters": sum(1 for a in asked if a[0] == "counter"),
            "conditionals": sum(1 for a in asked if a[0] == "cond"), "calls": len(sl),
            "est_input_tokens": total_in, "output_tokens_cap": total_out,
            "est_answer_tokens": TOKENS_PER_ROW * len(asked), "projected_usd": round(usd, 4)}


def label_of(a: tuple) -> str:
    return a[1] if a[0] == "counter" else show_name(a[1], a[2])


def run(pid: str, model: str, thinking: str, update: bool) -> int:
    from src.llm import Degenerate, ModelBlocked, ModelFailed, BudgetStop, ask, logger_for  # noqa: PLC0415
    import latex_digest as D  # noqa: PLC0415

    paper, digest, flat, files_dir, local_texts = build_paper(pid)
    asked = candidate_keys(paper)
    loaded = set(D.scan_loaded_files(flat, files_dir))
    out = counters_file(pid)
    flat_sha = sha256_text(flat)

    if out.exists() and not update:
        stored, why = C.load_valid(pid, digest, flat_sha)
        if stored is not None:
            return reuse(pid, stored, digest, flat, asked, paper, model, thinking)
        print(f"counters: stored counters.json is not usable ({why}); asking again")

    if not asked:
        write_counters(pid, digest, flat, model, thinking, asked, [], [], [], [], logger_for(pid).utc_now().isoformat())
        print(f"OK: nothing to ask about -> {rel(out)}")
        return 0

    good_c: list[dict] = []
    good_k: list[dict] = []
    dropped: list[dict] = []
    calls_log: list[dict] = []
    slices = chunks(asked)
    for idx, items in enumerate(slices, 1):
        item = "counters" if len(slices) == 1 else f"counters_{idx:02d}"
        note = ("ANSWER ONLY FOR THE COUNTERS AND CONDITIONALS LISTED ABOVE: one row each." if len(slices) > 1 else "")
        payload = build_payload(flat, files_dir, local_texts, loaded, paper, items, note)
        kept_c: dict[tuple[str, str], dict] = {}
        kept_k: dict[tuple[str, str], dict] = {}

        def check(reply: DigestCounters, items=items, kept_c=kept_c, kept_k=kept_k) -> list[str]:
            gc, gk, _d = accepted_rows(reply.counters, reply.conditionals, items, paper)
            for row in gc:
                kept_c.setdefault((row["counter"], row.get("region", "body")), row)
            for row in gk:
                kept_k.setdefault((C.KIND_GROUP[row["kind"]], row["name"]), row)
            return problems_of(reply.counters, reply.conditionals, items, paper)

        try:
            reply = ask(
                pid, item=item, step=STEP, prompt_stage=PROMPT_STAGE, payload=payload, schema=DigestCounters,
                check=check, model=model, thinking=thinking, max_attempts=MAX_ATTEMPTS,
                max_output_tokens=output_ceiling(thinking, len(items)),
            )
            gc, gk, d = accepted_rows(reply.counters, reply.conditionals, items, paper)
            gc, gk, d = merge_kept(gc, gk, d, kept_c, kept_k)
            calls_log.append({"item": item, "outcome": "accepted", "candidates": len(items)})
        except BudgetStop:
            raise
        except ModelBlocked as error:
            print(f"counters: skipped, no model call ({error}); the stages keep their own reading")
            return 0
        except Degenerate as error:
            print(f"FAILED: counters reply degenerated twice in {error.section}.{error.field} (call {error.call_id})", file=sys.stderr)
            return 1
        except ModelFailed as error:
            if getattr(error, "no_response", False):
                print(f"FAILED: API error, counters stopped: {error}", file=sys.stderr)
                return 1
            if error.reply is None:
                gc, gk = [], []
                d = [({"kind": "counter", "counter": a[1], "region": "body", "problems": ["no usable reply"]} if a[0] == "counter"
                      else {"kind": "conditional", "group": a[1], "name": a[2], "problems": ["no usable reply"]}) for a in items]
            else:  # rows that passed are kept; the ones that did not are dropped from use
                gc, gk, d = accepted_rows(error.reply.counters, error.reply.conditionals, items, paper)
                gc, gk, d = merge_kept(gc, gk, d, kept_c, kept_k)
            calls_log.append({"item": item, "outcome": "partial", "call_id": getattr(error, "call_id", None),
                              "candidates": len(items), "kept": len(gc) + len(gk), "dropped": len(d)})
            print(f"counters: {item}: {len(d)} of {len(items)} candidate(s) unresolved after {MAX_ATTEMPTS} attempts, "
                  f"dropped from use (their consumers keep their own reading): "
                  + ", ".join(str(x.get("counter") or x.get("name")) for x in d[:12]), file=sys.stderr)
        good_c.extend(gc)
        good_k.extend(gk)
        dropped.extend(d)

    path = write_counters(pid, digest, flat, model, thinking, asked, good_c, good_k, dropped, calls_log,
                          logger_for(pid).utc_now().isoformat())
    summarize(good_c, good_k, dropped, path)
    C.register_for_paper(pid, digest)
    refresh_inventory(pid)
    return 0


def reuse(pid: str, stored: dict, digest: dict, flat: str, asked: list, paper: Paper, model: str, thinking: str) -> int:
    """A valid counters.json: its rows go through today's checks again ($0). Rows that fail now are dropped and the
    file is rewritten; nothing else changes."""
    from src.llm import logger_for  # noqa: PLC0415
    crows: list[CounterRow] = []
    for r in stored.get("counters") or []:
        try:
            crows.append(CounterRow.model_validate({k: v for k, v in r.items() if k not in ("witness", "warning")}))
        except Exception:  # noqa: BLE001 - a row that no longer fits the schema is dropped below
            continue
    krows: list[ConditionalRow] = []
    for r in stored.get("conditionals") or []:
        try:
            krows.append(ConditionalRow.model_validate({k: v for k, v in r.items() if k != "witness"}))
        except Exception:  # noqa: BLE001
            continue
    want = {tuple(a) for a in stored.get("asked") or []}
    known = [a for a in asked if a in want]
    good_c, good_k, dropped = accepted_rows(crows, krows, known, paper)
    new = [a for a in asked if a not in want]   # candidates the census has now and the stored call never saw
    dropped += [({"kind": "counter", "counter": a[1], "region": "body", "problems": ["not asked: the candidates changed since the call; use --update"]}
                 if a[0] == "counter" else
                 {"kind": "conditional", "group": a[1], "name": a[2], "problems": ["not asked: the candidates changed since the call; use --update"]})
                for a in new]
    out = counters_file(pid)
    canon = lambda rows_: sorted(json.dumps(r, sort_keys=True) for r in rows_)  # noqa: E731
    unchanged = (canon(good_c) == canon(stored.get("counters") or []) and canon(good_k) == canon(stored.get("conditionals") or [])
                 and canon(dropped) == canon(stored.get("dropped") or []) and want == {tuple(a) for a in known})
    if new:
        print(f"counters: {len(new)} candidate(s) were not in the stored call: " + ", ".join(label_of(a) for a in new[:10])
              + ("" if len(new) <= 10 else " ...") + "; the stages keep their own reading (--update asks again)")
    if unchanged:
        print(f"OK: {rel(out)} exists, re-verified with current code ({len(good_c)} counter row(s), {len(good_k)} conditional(s), "
              f"{len(stored.get('dropped') or [])} dropped; use --update to ask again)")
    else:
        write_counters(pid, digest, flat, stored.get("model", model), stored.get("thinking", thinking), known, good_c, good_k,
                       dropped, stored.get("calls") or [], logger_for(pid).utc_now().isoformat())
        print(f"OK: {rel(out)} re-verified with current code and rewritten ({len(good_c)} counter row(s), "
              f"{len(good_k)} conditional(s), {len(dropped)} dropped)")
    C.register_for_paper(pid, digest)
    refresh_inventory(pid)
    return 0


def summarize(good_c: list[dict], good_k: list[dict], dropped: list[dict], path: Path) -> None:
    print(f"OK: {len(good_c)} counter row(s), {len(good_k)} conditional(s), {len(dropped)} dropped -> {rel(path)}")
    for r in good_c:
        if r.get("region", "body") != "body" or C.canon(r["format"]) != C.canon(C.default_format(r["counter"])):
            print(f"  {r['counter']} ({r.get('region', 'body')}): {r['format']}" + (f"  reset by {', '.join(r['reset_by'])}" if r.get("reset_by") else ""))
    for r in good_k:
        print(f"  {show_name(C.KIND_GROUP[r['kind']], r['name'])}: {r['value']} ({r['kind']})")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    parser.add_argument("--update", action="store_true", help="ask again even if counters.json is valid")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking-level", default=DEFAULT_THINKING, choices=THINKING_LEVELS)
    parser.add_argument("--no-model", action="store_true", help="never call the model: reuse counters.json or skip")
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
