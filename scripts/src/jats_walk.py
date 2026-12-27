"""Write JATS from pandoc's AST, node by node.

Every pandoc node type has one branch here; a node type this walker does not
know is recorded as a problem (never silently skipped). Tokens placed by
`normalize` are expanded into JATS elements:

  XJATSDISPnnnnX  -> <disp-formula id><label/><alternatives><tex-math/><mml:math/></alternatives>
  XJATSINLnnnnX   -> <inline-formula id><alternatives>...</alternatives>
  XJATSCITEnnnnX  -> <xref ref-type="bibr" rid="rN">N</xref>
  XJATSREFnnnnX   -> <xref> to the element whose \\label it names (resolved at the end)
  XJATSLABELnnnnX -> sets the id of the enclosing sec / fig / table-wrap / fn
  XJATSHEADnnnnX  -> the label and role of a heading

Raw LaTeX that pandoc kept (RawInline / RawBlock) is replaced by the decision
found in `raw_decisions` (from body.py); undecided raw nodes are collected and
left as a marker so a second pass can fill them in.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Iterable
from xml.sax.saxutils import escape, quoteattr

from lxml import etree

from src.float_counters import format_panel_letter
from src.latexfix import APPENDICES_END_MARK
from src.layout import canonical_panel, is_panel_marker, layout_only, panel_plain
from src.script_marks import script_only_mark
from src.refnames import autoref_name, cref_counter, cref_forms
from src.texutil import MATH_ENVS, drop_dead_code, split_document, strip_comments

TOKEN_RE = re.compile(r"XJATS(DISP|INL|CITE|REF|LABEL|HEAD)(\d{4})X")
RAW_MARK = "\x00RAW:{}\x00"
ACK_RAW_RE = re.compile(r"\\begin\s*\{jatsack\}(.*)\\end\s*\{jatsack\}", re.S)
ACK_BLOCK_CLASS = "jatsack"   # = src/ackblocks.py MARK: the class normalize gives a verified acknowledgements environment
ACK_BLOCK_USE = "environment"   # <ack specific-use=...>: the heading checks know such an <ack> carries no heading


def esc(text: str) -> str:
    # XML 1.0 forbids most control characters
    text = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", text)
    return escape(fold_dotless(text))


def fold_dotless(text: str) -> str:
    """An accent on a dotless i/j (Mart\\'{\\i}n) is the accented letter: ı + U+0301 -> í."""
    if "\u0131" in text or "\u0237" in text:
        text = unicodedata.normalize("NFC", re.sub(r"[\u0131\u0237](?=[\u0300-\u036f])",
                                                   lambda m: "i" if m.group(0) == "\u0131" else "j", text))
    return text


def attr(value: str) -> str:
    return quoteattr(re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f]", "", value))


def _appendices_end_text(block: dict) -> str:
    """The text of a block that is only latexfix's `\\end{appendices}` marker (a raw block, or a paragraph of one raw
    inline), else ""."""
    c = block.get("c")
    if block.get("t") == "RawBlock":
        return (c[1] if isinstance(c, list) and len(c) > 1 and isinstance(c[1], str) else "").strip()
    if isinstance(c, list) and len(c) == 1 and isinstance(c[0], dict) and c[0].get("t") == "RawInline":
        return (c[0].get("c") or ["", ""])[1].strip()
    return ""


def _raw_text_norm(text: str) -> str:
    return re.sub(r"\s+", " ", (text or "").strip())


def raw_key(kind: str, fmt: str, text: str) -> str:
    """Cache key for a raw node. Whitespace is collapsed so a comment-join or indent
    change still hits the stored decision (1801 \\begin{description})."""
    return hashlib.sha1(f"{kind}\x1f{fmt}\x1f{_raw_text_norm(text)}".encode("utf-8")).hexdigest()[:16]


def raw_key_exact(kind: str, fmt: str, text: str) -> str:
    """Pre-normalization key; kept so existing raw_decisions.json still hits."""
    return hashlib.sha1(f"{kind}\x1f{fmt}\x1f{text}".encode("utf-8")).hexdigest()[:16]


ITEM_LABEL_RE = re.compile(r"\\jatsitemlabel\{(.*)\}", re.S)
ALG_LINE_RE = re.compile(r"\\jatsalgline\{([^{}]*)\}")
_DOTS_PLAIN_RE = re.compile(r"^\\(?:l?dots|cdots|ldots|dotsb|dotsc|dotsi|dotsm)\*?$|^\.{2,}$|^…$")
# a block element of the walker's output (what may stand in a list-item without a <p>)
BLOCK_START_RE = re.compile(r"<(?:p|list|def-list|disp-quote|disp-formula|disp-formula-group|table-wrap|fig|fig-group|"
                            r"boxed-text|preformat|statement|code|graphic|media|verse-group|speech|array|alternatives|sec)[\s>/]")



STRAY_CAPTION_RE = re.compile(r"(?:<p>\s*)?<caption>((?:(?!</?caption>).)*)</caption>(?:\s*</p>)?", re.S)


LONE_CAPTION_RE = re.compile(r"\s*(?:<p>\s*)?(<caption>(?:(?!</?caption>).)*</caption>)(?:\s*</p>)?\s*", re.S)
TABLE_WRAP_OPEN_RE = re.compile(r"<table-wrap\b[^>]*>")


def place_stray_captions(pieces: list[str]) -> list[str]:
    """A float's content pieces with its stray captions placed. minipage + tabular +
    \\captionof{figure} (2005.14165 Figure H.2): the caption belongs to the caption-less
    table-wrap right before it, and goes inside it (table-wrap: label?, caption?, table);
    links.py then numbers that table-wrap as a figure of its own. Any other stray caption
    becomes the float's text (stray_caption_text)."""
    out: list[str] = []
    for x in pieces:
        m = LONE_CAPTION_RE.fullmatch(x)
        prev = out[-1] if out else ""
        if m and prev.lstrip().startswith("<table-wrap") and "<caption>" not in prev:
            out[-1] = TABLE_WRAP_OPEN_RE.sub(lambda o: o.group(0) + m.group(1), prev, count=1)
            continue
        out.append(stray_caption_text(x))
    return out


def stray_caption_text(xml: str) -> str:
    """A <caption> among a float's other content (\\captionof{figure} in a minipage beside
    the float's own \\caption, 2005.14165) is not the float's caption: a fig has its
    captions first (JATS: label*, caption*, then content). Its paragraphs stay where they
    are, as the float's text, words unchanged. Only a caption of the piece itself: a
    table-wrap's own caption stays."""
    if not xml.lstrip().startswith(("<caption>", "<p>")):
        return xml
    return STRAY_CAPTION_RE.sub(lambda m: m.group(1).strip(), xml)

@dataclass
class Context:
    """What a walk needs from earlier stages."""
    tokens: dict
    formulas: dict
    ref_ids: dict          # bib key -> {"id": "r3", "label": "3"}
    raw_decisions: dict    # raw_key -> {"action", "value"}
    image_names: dict      # path as written in \includegraphics -> file in the archive
    image_has_alt: dict = field(default_factory=dict)  # target -> True when source has alt=/\svgdesc (N-15)
    converted: dict = field(default_factory=dict)  # archive file (pdf/eps) -> png made by `sources`
    theorems: dict = field(default_factory=dict)   # env -> {printed_name, counter, within, numbered} (03_latex_digest)
    macro_notes: dict = field(default_factory=dict)  # macro name -> the digest's one-line meaning (a hint for body_raw)
    # label token -> True when the \label sits inside a table float in the source (label_scopes);
    # empty = unknown: every label-only paragraph beside a table is taken as the table's
    label_in_table: dict = field(default_factory=dict)
    cite_style: object = None
    # N-10: document-level footnote labels (consumed by Walker Note handler)
    fn_title_labels: list = field(default_factory=list)
    fn_main_labels: list = field(default_factory=list)
    fn_label_warnings: list = field(default_factory=list)
    # counter -> name \autoref prints ("Table", "Section"); None = hyperref's defaults (src/refnames.py)
    autoref_names: dict | None = None
    # counter -> {"cref": (s, p), "Cref": (S, P)} cleveref prints; None = its defaults (src/refnames.py)
    cref_names: dict | None = None
    # alph / Alph / arabic / roman / Roman, or unknown (do not invent panel letters)
    subfig_style: str = "alph"
    # True when the source's \ContinuedFloat floats are read (float_counters.subfloat_continues): a float that holds
    # \ContinuedFloat starts its panel letters where the previous float's panels stopped
    subfig_continue: bool = False
    # the same two for the panels of a table float (subtable): float_counters.subfloat_style / subfloat_continues(.., "table")
    subtab_style: str = "alph"
    subtab_continue: bool = False


_CONTINUED_FLOAT_RE = re.compile(r"\\ContinuedFloat(?![A-Za-z@*])")   # the caption package's plain form

TABLE_SCOPE_RE = re.compile(
    r"\\(begin|end)\s*\{([^{}]+)\}|\\captionof\*?\s*\{(\w+)\}|\\label\s*\{([^{}]*)\}|(XJATSLABEL\d{4}X)"
)
_MATH_BASES = {e.rstrip("*") for e in MATH_ENVS} | {"subequations"}


def _math_bases() -> set[str]:
    """_MATH_BASES plus the model's verified display-math environments (src/facts.py; none without facts)."""
    from src.texutil import math_display_numbering
    extra = math_display_numbering()
    return _MATH_BASES | {e.rstrip("*") for e in extra} if extra else _MATH_BASES


def _scope_kind(stack: list[list], thm_set: set[str]) -> str | None:
    from src import facts  # the model's verified float kind (scheme, suppfigure, ...); none without facts.json
    for env, cap_kind in reversed(stack):
        if cap_kind:
            return cap_kind
        model_kind = facts.walk_kind(env) if env else None
        if model_kind:
            return model_kind
        low = env.lower()
        base = env.rstrip("*")
        # the model's verified role says this environment is not a float (a "figurebox" that is plain text):
        # the name-substring guess must not call it one
        not_a_float = env and (facts.role_of(env, "environment") not in (None, "float", "subfloat"))
        if "table" in low and not not_a_float:
            return "table"
        if "figure" in low and not not_a_float:
            return "fig"
        if base in _math_bases():
            return "disp-formula"
        if env in thm_set or base in thm_set or base == "algorithm":
            return "statement"
    return None


def _scan_label_kinds(tex: str, theorem_envs: Iterable[str] = ()) -> dict[str, str | None]:
    thm_set = set(theorem_envs or ())
    out: dict[str, str | None] = {}
    stack: list[list] = [["", None]]  # [environment, captionof kind seen in this group]
    for m in TABLE_SCOPE_RE.finditer(tex):
        if m.group(1) == "begin":
            stack.append([m.group(2).strip(), None])
        elif m.group(1) == "end":
            name = m.group(2).strip()
            for k in range(len(stack) - 1, 0, -1):
                if stack[k][0] == name:
                    del stack[k:]
                    break
        elif m.group(3):
            ck = m.group(3).lower()
            if "table" in ck:
                stack[-1][1] = "table"
            elif "figure" in ck:
                stack[-1][1] = "fig"
        else:
            key = (m.group(4) if m.group(4) is not None else m.group(5)).strip()
            if key:
                out[key] = _scope_kind(stack, thm_set)
    return out


def label_kinds(tex: str, theorem_envs: Iterable[str] = ()) -> dict[str, str | None]:
    """For each \\label{key} (or XJATSLABEL token) in `tex`: the enclosing float/math/statement
    kind ('table' | 'fig' | 'disp-formula' | 'statement'), or None for section/top-level scope."""
    body = split_document(tex)[1] if re.search(r"\\begin\s*\{document\}", tex) else tex
    clean = drop_dead_code(strip_comments(body))
    return _scan_label_kinds(clean, theorem_envs)


def label_scopes(tex: str) -> dict:
    """For each \\label token of a normalized source: does it name a table?

    In LaTeX a \\label takes the number of the last \\refstepcounter in its group. Inside a
    table float (table, table*, longtable, sidewaystable, ... any environment whose name
    holds "table") that is the table, or after \\captionof{table}; anywhere else it is the
    enclosing section, even when the label stands right before \\begin{longtable} or
    right after \\end{table}. pandoc drops that distinction (the label becomes a paragraph
    beside the Table node), so the walker asks this map before moving a label into a table."""
    return {k: (v == "table") for k, v in _scan_label_kinds(tex).items() if k.startswith("XJATSLABEL")}


# Known post-appendix / declarations titles -> @sec-type (FIX-07).
_SEC_TYPE_BY_TITLE = {
    "statements and declarations": "statements-and-declarations",
    "declarations": "declarations",
    "data availability": "data-availability",
    "data availability statement": "data-availability",
    "conflict of interest": "conflict",
    "conflicts of interest": "conflict",
    "competing interests": "competing-interests",
    "author contributions": "author-contributions",
    "funding": "funding",
    "ethics approval": "ethics",
    "code availability": "code-availability",
}


@dataclass
class WalkResult:
    body: str = ""
    back_ack: list[str] = field(default_factory=list)
    back_app: list[str] = field(default_factory=list)
    back_sec: list[str] = field(default_factory=list)  # post-appendix secs (FIX-07)
    footnotes: list[str] = field(default_factory=list)
    raw: list[dict] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)
    labels: dict = field(default_factory=dict)       # latex label -> {"id", "type", "text"}
    used_tokens: set = field(default_factory=set)
    unknown_cites: list[str] = field(default_factory=list)
    dropped_layout: list[str] = field(default_factory=list)


# a theorem counter "within" one of these restarts at a heading of this level or shallower
THM_WITHIN_LEVEL = {"chapter": 1, "section": 1, "subsection": 2, "subsubsection": 3, "paragraph": 4, "subparagraph": 5}


class Walker:
    def __init__(self, ctx: Context, result: WalkResult | None = None, id_prefix: str = ""):
        self.ctx = ctx
        self.r = result or WalkResult()
        self.prefix = id_prefix
        self.sec_count = 0
        self.fig_count = 0
        self.tab_count = 0
        self.fn_count = 0
        self.container: list[dict] = []   # stack of {"type", "id", "pending_labels"}
        self.thm_count = 0                 # statement ids
        self.panel_run = 0                 # captioned panels the sub-figure counter has stepped since a float reset it
        self.panel_run_tab = 0             # the same for the sub-table counter (a table float's panels)
        self.counters: dict = {}           # theorem counter -> value
        self.top_label = ""                # printed label of the current level-1 section (for [section] numbering)
        self.sec_labels: dict[int, str] = {}  # heading level -> printed label of the section open at that level
        self.thm_last: dict[str, str] = {}    # theorem counter -> number printed last (prefix of [theorem]-numbered ones)
        self._context_text = ""
        self._label_token: dict[str, str] = {}

    # ------------------------------------------------------------------ blocks
    @staticmethod
    def _attach_float_labels(blocks: list, in_table: dict | None = None) -> list:
        """A \\label written after \\caption{...} in a table float becomes a paragraph
        of its own beside the Table node (pandoc). Move it into that table's
        caption so it names the table, not the enclosing section.

        `in_table` (label_scopes of the source) keeps a label that stands outside any
        table float where it is, e.g. \\subsection{..}\\label{s} right before an uncaptioned
        \\begin{longtable}: in LaTeX it names the subsection (2203.02155 A.2.1)."""
        in_table = in_table or {}

        def label_only(b):
            if b.get("t") not in ("Para", "Plain"):
                return False
            # a RawInline is noise when it is layout only (\normalsize, \vspace{-2mm}, \centering ...)
            words = [n for n in b["c"] if n.get("t") not in ("Space", "SoftBreak", "LineBreak")
                     and not (n.get("t") == "RawInline" and layout_only(n["c"][1]))]
            return (bool(words) and all(n.get("t") == "Str" and re.fullmatch(r"XJATSLABEL\d{4}X", n["c"]) for n in words)
                    and not any(in_table.get(n["c"]) is False for n in words))

        def is_layout_block(b):
            return b.get("t") == "RawBlock" and layout_only(b["c"][1])

        def table_in(b):
            """the Table a block is, or a Div (center/minipage) holding only layout and one Table"""
            if b.get("t") == "Table":
                return b
            if b.get("t") == "Div":
                rest = [x for x in b["c"][1] if not is_layout_block(x)]
                if len(rest) == 1:
                    return table_in(rest[0])
            return None

        def near_table(seq, i, step):
            j = i + step
            while 0 <= j < len(seq) and seq[j].get("t") == "RawBlock":  # \vspace, \hfill and the like
                j += step
            return table_in(seq[j]) if 0 <= j < len(seq) else None

        def has_label(tab):
            return any(
                n.get("t") == "Str" and re.fullmatch(r"XJATSLABEL\d{4}X", n["c"])
                for blk in (tab["c"][1][1] if len(tab["c"]) == 6 else [])
                for n in (blk.get("c") or []) if isinstance(n, dict)
            )

        def attach_marks(tab, marks):
            cap_blocks = tab["c"][1][1]
            if cap_blocks and cap_blocks[-1].get("t") in ("Para", "Plain"):
                cap_blocks[-1]["c"] = cap_blocks[-1]["c"] + [{"t": "Space"}] + marks
            else:
                cap_blocks.append({"t": "Plain", "c": marks})

        def label_div_marks(b):
            """Label Str nodes of a Div whose children are only label_only paras and layout RawBlocks,
            and at least one label token is inside a table float in the source (label_scopes)."""
            if b.get("t") != "Div":
                return []
            paras = []
            for x in b["c"][1]:
                if is_layout_block(x):
                    continue
                if label_only(x):
                    paras.append(x)
                else:
                    return []
            marks = [n for p in paras for n in p["c"] if n.get("t") == "Str" and re.fullmatch(r"XJATSLABEL\d{4}X", n["c"])]
            if not marks or not any(in_table.get(m["c"]) is True for m in marks):
                return []
            return marks

        def marker_para(b):
            """a typed panel marker alone in its paragraph: `(a)`, `b)`, `(2)` (+ layout): the paper's own words"""
            if b.get("t") not in ("Para", "Plain"):
                return False
            words = [n for n in b["c"] if n.get("t") not in ("Space", "SoftBreak", "LineBreak")
                     and not (n.get("t") == "RawInline" and layout_only(n["c"][1]))]
            return len(words) == 1 and words[0].get("t") == "Str" and re.fullmatch(r"\(?[A-Za-z0-9]{1,2}\)[.:]?|\([A-Za-z0-9]{1,2}\)?[.:]?", words[0]["c"]) is not None

        def table_in_marked(b):
            """table_in, with typed panel markers beside the Table in its minipage seen through"""
            if b.get("t") == "Table":
                return b
            if b.get("t") == "Div":
                rest = [x for x in b["c"][1] if not is_layout_block(x) and not marker_para(x)]
                if len(rest) == 1:
                    return table_in_marked(rest[0])
            return None

        out = list(blocks)
        for b in out:
            if b.get("t") == "Div":
                b["c"][1] = Walker._attach_float_labels(b["c"][1], in_table)
        out = Walker._merge_shared_captions(out, table_in_marked, marker_para)  # before labels: a \\label after the float names it all
        # Sibling-Div pass (1409.0473v7): a minipage holding only a table \label beside the minipage holding the Table
        i = 0
        while i < len(out):
            marks = label_div_marks(out[i])
            if marks:
                cands = [t for step in (-1, 1)
                         if (t := near_table(out, i, step)) is not None and len(t["c"]) == 6 and t["c"][1][1]]
                unlabelled = [t for t in cands if not has_label(t)]
                tab = (unlabelled or cands or [None])[0]
                if tab is not None:
                    attach_marks(tab, marks)
                    out[i]["c"][1] = [x for x in out[i]["c"][1] if not label_only(x)]
                    if all(is_layout_block(x) for x in out[i]["c"][1]):
                        out.pop(i)
                        continue
            i += 1
        i = 0
        while i < len(out):
            b = out[i]
            if label_only(b):
                # previous first: a \\label after \\caption / \\end{tabular} is a sibling
                # after this Table and before the next (2106.09685: tab:gpt2_ft_results
                # was attached to the following table when both were still unlabelled).
                cands = [t for step in (-1, 1)
                         if (t := near_table(out, i, step)) is not None and len(t["c"]) == 6]
                unlabelled = [t for t in cands if not has_label(t)]
                tab = (unlabelled or cands or [None])[0]
                if tab is not None:
                    marks = [n for n in b["c"] if n.get("t") == "Str"]  # spacing commands are layout
                    attach_marks(tab, marks)
                    out.pop(i)
                    continue
            i += 1
        return out

    @staticmethod
    def _merge_shared_captions(out: list, table_in, marker_para=None) -> list:
        """One table float holding several tabulars and ONE \\caption: pandoc copies that caption
        (and its formulas, citations and \\label) onto every tabular, so the JATS had the same
        caption, formula ids and label 2-5 times (1910.10683: "ID inl1146 already defined",
        2112.10752). The float is one table: one <table-wrap>, one caption, all its <table>s."""
        import json as _json  # noqa: PLC0415
        i = 0
        while i < len(out):
            first = table_in(out[i])
            if first is None or len(first["c"]) != 6 or not first["c"][1][1]:
                i += 1
                continue
            key = _json.dumps(first["c"][1][1], sort_keys=True)
            div_id = out[i]["c"][0][0] if out[i].get("t") == "Div" else None
            hoisted: list = []
            j = i + 1
            while j < len(out):
                k = j
                while k < len(out) and out[k].get("t") == "RawBlock":  # \\vspace and the like
                    k += 1
                nxt = table_in(out[k]) if k < len(out) else None
                same_div = (out[k]["c"][0][0] if k < len(out) and out[k].get("t") == "Div" else None) == div_id
                if nxt is None or len(nxt["c"]) != 6 or not same_div \
                        or _json.dumps(nxt["c"][1][1], sort_keys=True) != key:
                    break
                first.setdefault("_more", []).append(nxt)
                if marker_para and out[k].get("t") == "Div":   # the typed "(b)" beside this tabular stays the paper's text
                    hoisted += [x for x in out[k]["c"][1] if marker_para(x)]
                out.pop(k)  # the layout RawBlocks between stay (dropped as layout)
                j = k
            if hoisted and marker_para and out[i].get("t") == "Div":
                # all the typed markers, the first minipage's too, stand in order before the one float they belong to
                own = [x for x in out[i]["c"][1] if marker_para(x)]
                out[i]["c"][1] = [x for x in out[i]["c"][1] if not marker_para(x)]
                out[i:i] = own + hoisted
                i += len(own) + len(hoisted)
            i += 1
        return out


    @staticmethod
    def _foot_blocks_from(node: dict) -> list | None:
        """Div.jatstablefoot children, or RawBlock \\begin{jatstablefoot}… reparsed (FIX-06)."""
        if node.get("t") == "Div":
            classes = (node["c"][0][1] if node.get("c") else []) or []
            if "jatstablefoot" in classes:
                return node["c"][1]
            return None
        if node.get("t") == "RawBlock":
            c = node.get("c") or ["", ""]
            text = c[1] if isinstance(c, list) and len(c) > 1 else ""
            if not isinstance(text, str):
                return None
            m = re.search(r"\\begin\s*\{jatstablefoot\}(.*?)\\end\s*\{jatstablefoot\}", text, re.S)
            if not m:
                return None
            from src.pandoc_ast import parse_latex
            inner = m.group(1).strip()
            return parse_latex(inner).get("blocks") or [] if inner else []
        return None

    @staticmethod
    def _attach_table_feet(blocks: list) -> list:
        """Merge a following Div/RawBlock jatstablefoot into the preceding Table as _foot (FIX-06)."""
        out = []
        i = 0
        while i < len(blocks):
            b = blocks[i]
            if b.get("t") == "Div":
                b = {**b, "c": [b["c"][0], Walker._attach_table_feet(b["c"][1])]}

            def table_of(node):
                if node.get("t") == "Table":
                    return node
                if node.get("t") == "Div":
                    rest = [x for x in node["c"][1] if not (x.get("t") == "RawBlock")]
                    if len(rest) == 1:
                        return table_of(rest[0])
                return None

            tab = table_of(b)
            attached = False
            if tab is not None and i + 1 < len(blocks):
                j = i + 1
                while j < len(blocks):
                    foot = Walker._foot_blocks_from(blocks[j])
                    if foot is not None:
                        tab["_foot"] = foot
                        out.append(b)
                        i = j + 1
                        attached = True
                        break
                    if blocks[j].get("t") == "RawBlock":
                        j += 1
                        continue
                    break
            if attached:
                continue
            out.append(b)
            i += 1
        return out


    @staticmethod
    def _unwrap_appendices(blocks: list) -> list:
        r"""latexfix.appendices_env turned `\end{appendices}` (the appendix package) into a marker paragraph: here it becomes
        an `_AppendicesEnd` block, the end of the appendix region (what follows is body text again, not the back's
        post-appendix sections). The very same list when the document has no such marker."""
        if not any(Walker._is_appendices_end(b) for b in blocks):
            return blocks
        return [{"t": "_AppendicesEnd"} if Walker._is_appendices_end(b) else b for b in blocks]

    @staticmethod
    def _is_appendices_end(block: dict) -> bool:
        return block.get("t") in ("RawBlock", "Para", "Plain") and _appendices_end_text(block) == APPENDICES_END_MARK

    def body(self, blocks: list) -> str:
        """Top-level blocks with section nesting; ack/appendix go to the back."""
        blocks = self._unwrap_appendices(blocks)
        blocks = self._attach_float_labels(blocks, self.ctx.label_in_table)
        blocks = self._attach_table_feet(blocks)
        out_main: list[str] = []
        stack: list[dict] = []  # open sections: {"level", "parts", "role", "id", "label", "title"}
        seen_appendix = False

        def close_to(level: int):
            while stack and stack[-1]["level"] >= level:
                sec = stack.pop()
                xml = self._sec_xml(sec)
                if stack:
                    stack[-1]["parts"].append(xml)
                elif sec["role"] == "ack":
                    self.r.back_ack.append(xml)
                elif sec["role"] == "appendix":
                    self.r.back_app.append(xml)
                elif sec.get("post_appendix"):
                    self.r.back_sec.append(xml)
                else:
                    out_main.append(xml)

        for block in blocks:
            if block.get("t") == "_AppendicesEnd":   # \end{appendices}: the appendix sections end, the body goes on
                first = min((x["level"] for x in stack if x["role"] == "appendix"), default=None)
                if first is not None:
                    close_to(first)
                seen_appendix = False
                continue
            if block.get("t") == "Header":
                level, attrs, inlines = block["c"]
                info, title_inlines = self._head_info(inlines)
                close_to(level)
                if level == 1:
                    self.top_label = info.get("label", "")
                self.sec_labels = {k: v for k, v in self.sec_labels.items() if k < level}
                self.sec_labels[level] = info.get("label", "")
                for t in self.ctx.theorems.values():  # \newtheorem{x}{X}[section] restarts here, [subsection] one level down
                    if THM_WITHIN_LEVEL.get(t.get("within") or "", 0) >= level:  # 0: not within a heading
                        self.counters[t.get("counter") or t.get("env") or ""] = 0
                self.sec_count += 1
                sec_id = f"{self.prefix}sec{self.sec_count}"
                role = info.get("role", "section")
                if stack and role in ("ack", "appendix") and stack[-1]["role"] == "section":
                    role = "section"  # a nested "appendix" stays where it is
                if stack and stack[-1]["role"] in ("ack", "appendix"):
                    role = stack[-1]["role"]
                if role == "appendix":
                    seen_appendix = True
                post_appendix = (role == "section" and seen_appendix and not stack)
                sec = {"level": level, "parts": [], "role": role, "id": sec_id,
                       "label": info.get("label", ""), "title": "",
                       "post_appendix": post_appendix}
                self.container.append({"type": "sec", "id": sec_id, "labels": []})
                sec["title"] = self.inlines(title_inlines)
                frame = self.container.pop()
                for key in frame["labels"]:
                    self._register(key, "sec", sec_id, sec["label"], level=level, role=role, title=sec["title"])
                sec["latex_labels"] = frame["labels"]
                sec["frame"] = {"type": "sec", "id": sec_id, "labels": []}
                stack.append(sec)
                continue
            inner = self._ack_inner(block)
            if inner is not None:
                if not (stack and stack[-1]["role"] == "ack"):
                    self._ack_block(inner)   # a heading-less acknowledgements environment: its own <ack> in <back>
                    continue
                block = {"t": "Div", "c": [["", [], []], inner]}   # inside an acknowledgements section: its content
            target = stack[-1]["parts"] if stack else out_main
            if stack:
                self.container.append(stack[-1]["frame"])
            xml = self.block(block)
            if stack:
                frame = self.container.pop()
                for key in frame["labels"]:
                    self._register(key, "sec", stack[-1]["id"], stack[-1]["label"],
                                   level=stack[-1]["level"], role=stack[-1]["role"], title=stack[-1]["title"])
                frame["labels"] = []
            if xml:
                target.append(xml)
        close_to(0)
        # JATS: body paragraphs may not follow a sec — wrap stray trailing text
        return self._order_sec_content(out_main)

    @staticmethod
    def _ack_inner(block: dict) -> list | None:
        """The content blocks of a top-level jatsack block, or None when this is not one. normalize wrapped a call
        of a heading-less acknowledgements / funding environment that code verified (src/ackblocks.py) in
        \\begin{jatsack}..\\end{jatsack}: pandoc (with raw_tex) keeps that unknown environment as a RawBlock (its content
        is read again here, as jatstablefoot is); without raw_tex it is a Div of that class."""
        t = block.get("t")
        if t == "Div" and ACK_BLOCK_CLASS in (block["c"][0][1] or []):
            return block["c"][1]
        if t == "RawBlock":
            c = block.get("c") or ["", ""]
            text = c[1] if isinstance(c, list) and len(c) > 1 and isinstance(c[1], str) else ""
            m = ACK_RAW_RE.fullmatch(text.strip())
            if m:
                from src.pandoc_ast import parse_latex  # noqa: PLC0415
                inner = m.group(1).strip()
                return parse_latex(inner).get("blocks") or [] if inner else []
        return None

    def _ack_block(self, inner: list) -> None:
        """The content as an <ack> of its own (no title: the paper printed none) in the back matter, the words
        exactly once: not also in the body."""
        self.sec_count += 1
        sec_id = f"{self.prefix}sec{self.sec_count}"
        frame = {"type": "sec", "id": sec_id, "labels": []}
        self.container.append(frame)
        content = self._order_sec_content([self.blocks(inner)])
        self.container.pop()
        for key in frame["labels"]:
            self._register(key, "sec", sec_id, "", level=1, role="ack", title="")
        if re.sub(r"<[^>]+>", "", content).strip():
            self.r.back_ack.append(f"<ack id={attr(sec_id)} specific-use=\"{ACK_BLOCK_USE}\">{content}</ack>")

    def _sec_xml(self, sec: dict) -> str:
        label = f"<label>{esc(sec['label'])}</label>" if sec["label"] else ""
        title = f"<title>{sec['title']}</title>"
        # only a top-level appendix is <app>; its subsections are <sec> (an <app> may not nest)
        parts = [f"<sec {p[5:-6]}</sec>" if p.startswith("<app ") and p.endswith("</app>") else p
                 for p in sec["parts"]]
        content = self._order_sec_content(parts)
        if sec["role"] == "ack":
            return f"<ack id={attr(sec['id'])}>{label}{title}{content}</ack>"
        if sec["role"] == "appendix":
            return f"<app id={attr(sec['id'])}>{label}{title}{content}</app>"
        plain_title = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", sec["title"])).strip().casefold()
        sec_type = _SEC_TYPE_BY_TITLE.get(plain_title)
        st = f' sec-type="{sec_type}"' if sec_type else ""
        return f"<sec id={attr(sec['id'])}{st}>{label}{title}{content}</sec>"

    @staticmethod
    def _order_sec_content(parts: list[str]) -> str:
        """In JATS a <sec> holds its paragraphs before its sub-<sec>s. Text that
        follows a subsection in LaTeX is wrapped in an untitled <sec> so its
        order and position are kept."""
        out = []
        seen_sec = False
        pending: list[str] = []
        for part in parts:
            is_sec = part.startswith("<sec ") or part.startswith("<app ") or part.startswith("<ack ")
            if is_sec:
                if pending:
                    out.append("<sec>" + "".join(pending) + "</sec>")
                    pending = []
                seen_sec = True
                out.append(part)
            elif seen_sec:
                pending.append(part)
            else:
                out.append(part)
        if pending:
            out.append("<sec>" + "".join(pending) + "</sec>")
        return "".join(out)

    def _head_info(self, inlines: list) -> tuple[dict, list]:
        """Pull the XJATSHEAD token off the front of a heading."""
        for n, node in enumerate(inlines):
            if node.get("t") == "Str":
                m = TOKEN_RE.search(node["c"])
                if m and m.group(1) == "HEAD":
                    token = m.group(0)
                    self.r.used_tokens.add(token)
                    rest = node["c"].replace(token, "", 1)
                    new = list(inlines)
                    if rest:
                        new[n] = {"t": "Str", "c": rest}
                    else:
                        new.pop(n)
                    while new and new[0].get("t") in ("Space", "SoftBreak"):
                        new.pop(0)
                    return self.ctx.tokens.get(token, {}), new
                break
            if node.get("t") not in ("Space", "SoftBreak"):
                break
        return {}, inlines

    def blocks(self, blocks: list) -> str:
        return "".join(self.block(b) for b in blocks)

    def block(self, b: dict) -> str:
        t = b.get("t")
        c = b.get("c")
        if t in ("Para", "Plain"):
            fig = self._legacy_figure(c)
            if fig is not None:
                return fig
            inner = self.inlines(c).strip()
            return f"<p>{inner}</p>" if inner else ""
        if t == "Header":  # only reached inside non-body walks (abstract)
            return f"<p><bold>{self.inlines(c[2])}</bold></p>"
        if t == "Figure":
            return self._figure(c)
        if t == "Table":
            return self._table(c, b.get("_more"), b.get("_foot"))
        if t in ("BulletList", "OrderedList"):
            items = c if t == "BulletList" else c[1]
            extracted = [self._item_label(item, with_alg=True) for item in items]
            labels = [lab for lab, _ in extracted]
            is_alg = any(alg for _, alg in extracted)
            kind = "simple" if is_alg or (labels and all(labels)) else ("bullet" if t == "BulletList" else "order")
            extra = " list-content=\"algorithm\"" if is_alg else ""
            return f"<list list-type=\"{kind}\"{extra}>" + "".join(
                f"<list-item>{lab}{self._item_content(item)}</list-item>" for lab, item in zip(labels, items)) + "</list>"
        if t == "DefinitionList":
            items = []
            for term, defs in c:
                d = "".join(f"<def>{self._def_content(x)}</def>" for x in defs)
                items.append(f"<def-item><term>{self.inlines(term)}</term>{d}</def-item>")
            return "<def-list>" + "".join(items) + "</def-list>"
        if t == "BlockQuote":
            return f"<disp-quote>{self._wrap_p(self.blocks(c))}</disp-quote>"
        if t == "CodeBlock":
            return f"<preformat>{esc(c[1])}</preformat>"
        if t == "LineBlock":
            return "".join(f"<p>{self.inlines(line)}</p>" for line in c)
        if t == "Div":
            attrs, inner = c
            ident = attrs[0]
            classes = attrs[1]
            env = next((k for k in classes if k in self.ctx.theorems), None)
            if env or "proof" in classes:
                return self._statement(env, inner)
            return self.blocks(inner)
        if t == "RawBlock":
            return self._raw("block", c[0], c[1])
        if t == "HorizontalRule":
            self.r.dropped_layout.append("horizontal rule")
            return ""
        if t == "Null":
            return ""
        self.r.problems.append(f"unknown block type {t}")
        return ""

    # ------------------------------------------------------------- statements
    def _thm_prefix(self, env: str, within: str | None) -> str:
        """Number prefix of a theorem counted within another counter (digest theorems[].within): the printed
        label of the open section / subsection / subsubsection, or the number the owning theorem counter
        printed last (0 before its first). "" when it has no prefix (or the heading has no number).
        Any other counter (equation, figure, page, ...) is not tracked here: a loud problem, not a guess."""
        within = (within or "").strip()
        if not within:
            return ""
        if within in THM_WITHIN_LEVEL:
            level = THM_WITHIN_LEVEL[within]
            return self.top_label if level == 1 else self.sec_labels.get(level, "")
        owner = next((x for x in self.ctx.theorems.values()
                      if (x.get("counter") or x.get("env")) == within and x.get("numbered", True)), None)
        if owner is not None:
            return self.thm_last.get(within, "0")
        self.r.problems.append(f"theorem {env} is numbered within counter {within!r}, which the walker does not track: "
                               f"its numbers are not guessed")
        return ""

    def _statement(self, env: str | None, inner: list) -> str:
        """Theorem-like environment (pandoc Div with the env class) -> <statement>.

        pandoc prints the head as Strong "Proposition 1" (its own numbering, which
        ignores [section] and starred envs) and wraps plain-style text in Emph.
        The head is replaced by the number from the theorem table; the Emph
        wrapper (styling only) is removed."""
        self.thm_count += 1
        sid = f"{self.prefix}st{self.thm_count}"
        blocks = [dict(b) for b in inner]
        label_text, title = "", ""
        first = blocks[0] if blocks and blocks[0].get("t") in ("Para", "Plain") else None
        inl = list(first["c"]) if first else []
        if env:
            t = self.ctx.theorems[env]
            # head: Strong (plain/definition style) or Emph (remark style)
            if inl and (inl[0].get("t") == "Strong" or (inl[0].get("t") == "Emph" and t.get("style") == "remark")):
                inl = inl[1:]
            number = ""
            if t.get("numbered", True):
                counter = t.get("counter") or env
                self.counters[counter] = self.counters.get(counter, 0) + 1
                number = str(self.counters[counter])
                from src import counters as C  # noqa: PLC0415
                style = C.theorem_style(counter)   # the verified row's number style (\Roman{theorem}); none: arabic as before
                if style and style != "arabic":
                    printed = C.number_in(style, self.counters[counter])
                    if printed:
                        C.log_disagreement(f"theorem {counter} number style", style, "arabic")
                        number = printed
                # \newtheorem{teo}[definition]{Theorem}: a sharer prints the owner's [section] prefix
                within = t.get("within") or (self.ctx.theorems.get(counter) or {}).get("within")
                prefix = self._thm_prefix(env, within)
                if prefix:
                    number = f"{prefix}.{number}"
                self.thm_last[counter] = number
                for other in self.ctx.theorems.values():  # \newtheorem{lemma}{Lemma}[theorem] restarts when theorem steps
                    if other.get("within") == counter and (other.get("counter") or other.get("env")) != counter:
                        self.counters[other.get("counter") or other.get("env") or ""] = 0
            name = t.get("printed_name", env)
            label_text = esc(name) + (f" {number}" if number else "")
            label_text = re.sub(r"\\ref\s*\{([^}]*)\}", lambda m: f"\x00REF:{m.group(1)}:labelref\x00", label_text)  # <label> takes no <xref>: number only
            # optional note "(Main result)." right after the head
            while inl and inl[0].get("t") in ("Space", "SoftBreak"):
                inl = inl[1:]
            if inl and inl[0].get("t") == "Str" and inl[0]["c"].startswith("("):
                # Balanced scan: title ends at the ) that closes the opening (, so a nested
                # "(AEVB)" inside an algorithm caption is not treated as the end (FIX-04).
                j, depth = None, 0
                for k, n in enumerate(inl):
                    if n.get("t") == "Str":
                        depth += n["c"].count("(") - n["c"].count(")")
                        if depth == 0 and re.search(r"\)\.?$", n["c"]):
                            j = k
                            break
                if j is not None:
                    note = inl[:j + 1]
                    inl = inl[j + 1:]
                    title = self.inlines(note).strip()
                    title = re.sub(r"^\(|\)\.?$", "", title)
            elif inl and inl[0].get("t") == "Str" and inl[0]["c"] == ".":
                inl = inl[1:]
        else:  # proof: Emph "Proof." (or the optional title) first, a QED box last
            if inl and inl[0].get("t") == "Emph":
                label_text = self.inlines(inl[0]["c"]).strip().rstrip(".")
                if label_text == "Proof":   # pandoc reads \begin{proof} as "Proof." whatever the language: the paper's \proofname (style.json)
                    from src import style as style_registry  # noqa: PLC0415
                    if style_registry.has_printed("proofname"):
                        label_text = esc(style_registry.proof_name().rstrip("."))
                # "Proof of Proposition \\ref{p}": <label> takes no <xref>, the number prints as text
                # (2610.27405, 2610.36548 failed validation on it)
                label_text = re.sub(r"\x00REF:([^\x00]*):([A-Za-z]+)\x00",
                                    lambda m: m.group(0) if m.group(2) == "labelref" or m.group(2).startswith("inlabel")
                                    else f"\x00REF:{m.group(1)}:inlabel{m.group(2)}\x00", label_text)
                inl = inl[1:]
            if blocks:
                last = blocks[-1] if blocks[-1] is not first else None
                target = inl if last is None else list(last.get("c") or [])
                if target and target[-1].get("t") == "Str":
                    target[-1] = {"t": "Str", "c": target[-1]["c"].replace("\u00a0\u25fb", "").replace("\u25fb", "")}
                if last is not None and last.get("t") in ("Para", "Plain"):
                    blocks[-1] = {**last, "c": target}
                elif last is None:
                    inl = target
        if first is not None:
            while inl and inl[0].get("t") in ("Space", "SoftBreak"):
                inl = inl[1:]
            blocks[0] = {**first, "c": inl}
        # plain style: the whole paragraph is Emph (styling) -> unwrap
        for k, b in enumerate(blocks):
            if b.get("t") in ("Para", "Plain"):
                real = [n for n in b["c"] if n.get("t") not in ("Space", "SoftBreak")]
                if len(real) == 1 and real[0].get("t") == "Emph":
                    blocks[k] = {**b, "c": real[0]["c"]}
        self.container.append({"type": "statement", "id": sid, "labels": []})
        # <statement> takes only <p>/<statement> after its head: a list, formula, ... goes inside a <p>
        content = "".join(x if re.match(r"<(p|statement)[\s>/]", x) or not x else f"<p>{x}</p>"
                          for x in (self.blocks([blk]) for blk in blocks))
        frame = self.container.pop()
        if env:
            t = self.ctx.theorems[env]
            num = label_text[len(esc(t.get("printed_name", env))):].strip()
            for key in frame["labels"]:
                self._register(key, "statement", sid, num, name=t.get("printed_name", env))
        elif self.container:  # a \label inside a proof belongs to what encloses it
            self.container[-1]["labels"] += frame["labels"]
        kind = env or "proof"
        head = (f"<label>{label_text}</label>" if label_text else "") + (f"<title>{title}</title>" if title else "")
        return f"<statement id={attr(sid)} content-type={attr(kind)}>{head}{content or '<p/>'}</statement>"

    def _item_label(self, item: list, with_alg: bool = False):
        """\\item[ii)] (normalize writes \\jatsitemlabel{ii)}) or \\jatsalgline{n:}: pandoc drops the
        optional label, so it is carried as a raw command at the start of the item; it becomes the
        item's <label> (and is removed from the item, in place). pandoc puts the command where the
        item starts: a RawBlock of its own (the item opens with a display), the first inline of the
        first paragraph, or the first inline inside an emphasis/strong/span that opens it (an item in
        an italic theorem body, 1404.3149)."""
        def ret(xml: str, is_alg: bool = False):
            return (xml, is_alg) if with_alg else xml

        if not item:
            return ret("")
        first_block = item[0]
        if first_block.get("t") == "RawBlock":
            raw_txt = first_block["c"][1].strip()
            m_alg = ALG_LINE_RE.fullmatch(raw_txt)
            m = m_alg or ITEM_LABEL_RE.fullmatch(raw_txt)
            if not m:
                return ret("")
            item.pop(0)
            return ret(self._label_xml(m.group(1)), bool(m_alg))
        if first_block.get("t") not in ("Para", "Plain") or not first_block["c"]:
            return ret("")
        holder = first_block["c"]  # the inline list whose first element may be the label
        chain = [first_block["c"]]
        while holder and holder[0].get("t") in ("Emph", "Strong", "Span", "Underline", "SmallCaps"):
            inner = holder[0]["c"] if holder[0]["t"] != "Span" else holder[0]["c"][1]
            if not inner:
                break
            holder = inner
            chain.append(holder)
        first = holder[0] if holder else {}
        raw_txt = first["c"][1] if first.get("t") == "RawInline" else ""
        m_alg = ALG_LINE_RE.fullmatch(raw_txt) if raw_txt else None
        m = m_alg or (ITEM_LABEL_RE.fullmatch(raw_txt) if raw_txt else None)
        if not m:
            return ret("")
        del holder[0]
        while holder and holder[0].get("t") in ("Space", "SoftBreak"):
            del holder[0]
        # an emphasis left empty by the removal goes too (from the innermost outwards)
        for outer, inner in reversed(list(zip(chain, chain[1:]))):
            if not inner:
                del outer[0]
                while outer and outer[0].get("t") in ("Space", "SoftBreak"):
                    del outer[0]
        if not first_block["c"]:
            item.pop(0)
        return ret(self._label_xml(m.group(1)), bool(m_alg))

    def _label_xml(self, raw: str) -> str:
        text = re.sub(r"\\[A-Za-z]+\*?|[{}]", "", raw).strip()
        return f"<label>{self._text(text)}</label>" if text else ""

    def _item_content(self, blocks: list) -> str:
        """A list item's blocks as <list-item> content. Text that is not in a <p> goes into
        one; a paragraph, list or def-list stays as it is, never inside another <p> (1404.3149:
        an item's raw text wrapped around the next paragraph gave <p> in <p>)."""
        pieces = [x for x in (self.block(b) for b in blocks) if x.strip()]
        if not pieces:
            return "<p></p>"
        loose = [not BLOCK_START_RE.match(x.lstrip()) for x in pieces]
        if not any(loose):
            return "".join(pieces)
        if all(loose):
            return f"<p>{''.join(pieces)}</p>"
        out, run = [], []
        for x, is_loose in zip(pieces, loose):
            if is_loose:
                run.append(x)
                continue
            if run:
                out.append(f"<p>{''.join(run)}</p>")
                run = []
            out.append(x)
        if run:
            out.append(f"<p>{''.join(run)}</p>")
        return "".join(out)

    def _def_content(self, blocks: list) -> str:
        """<def> holds only <p>s (JATS 1.4): a nested list, def-list or other block in a
        description item goes inside a <p> (1910.10683: 15 "def ... got (def-list)" errors)."""
        out, loose = [], []
        for b in blocks:
            xml = self.block(b)
            if not xml.strip():
                continue
            if xml.startswith("<p>") and xml.endswith("</p>"):
                if loose:
                    out.append(f"<p>{''.join(loose)}</p>")
                    loose = []
                out.append(xml)
            else:
                loose.append(xml)
        if loose:
            out.append(f"<p>{''.join(loose)}</p>")
        return "".join(out) or "<p></p>"

    @staticmethod
    def _wrap_p(xml: str) -> str:
        return xml if xml.startswith("<") else f"<p>{xml}</p>"

    # ---------------------------------------------------------- figures/tables
    def _graphic(self, target: str, inline: bool = False) -> str:
        name = self.ctx.image_names.get(target, target)
        tag = "inline-graphic" if inline else "graphic"
        png = self.ctx.converted.get(name)
        if png and not inline:
            # PNG for the web, the author's original (PDF/EPS) kept beside it
            return (f"<alternatives><graphic xlink:href={attr(png)} specific-use=\"web\"/>"
                    f"<graphic xlink:href={attr(name)} specific-use=\"original\"/></alternatives>")
        return f"<{tag} xlink:href={attr(name)}/>"

    def _figure_xml(self, fig_id: str, caption_xml: str, graphics: list[str], labels: list[str]) -> str:
        for key in labels:
            self._register(key, "fig", fig_id, "", title=caption_xml)
        cap = f"<caption><p>{caption_xml}</p></caption>" if caption_xml.strip() else ""
        return f"<fig id={attr(fig_id)}>{cap}{''.join(graphics)}</fig>"

    def _legacy_figure(self, inlines: list):
        """pandoc 2.x: a figure is a paragraph holding one Image titled 'fig:'."""
        real = [n for n in inlines if n.get("t") not in ("Space", "SoftBreak")]
        if len(real) == 1 and real[0].get("t") == "Image":
            attrs, caption, (target, title) = real[0]["c"]
            if title.startswith("fig:"):
                self.fig_count += 1
                fig_id = f"{self.prefix}fig{self.fig_count}"
                self.container.append({"type": "fig", "id": fig_id, "labels": []})
                cap = self.inlines(caption)
                frame = self.container.pop()
                return self._figure_xml(fig_id, cap, [self._graphic(target)], frame["labels"])
        return None

    def _images_in(self, nodes: list) -> tuple[list[str], list]:
        """Images anywhere in inlines (also inside Span: {\\includegraphics..}); returns (targets, other inlines)."""
        targets, rest = [], []
        for n in nodes:
            if n.get("t") == "Image":
                targets.append(n["c"][2][0])
            elif n.get("t") == "Span":
                t2, r2 = self._images_in(n["c"][1])
                targets += t2
                if any(x.get("t") not in ("Space", "SoftBreak", "LineBreak") for x in r2):
                    rest.append({"t": "Span", "c": [n["c"][0], r2]})
            else:
                rest.append(n)
        return targets, rest

    def _has_image(self, blocks: list) -> bool:
        for b in blocks:
            t = b.get("t")
            if t in ("Para", "Plain") and self._images_in(b["c"])[0]:
                return True
            if t == "Div" and self._has_image(b["c"][1]):
                return True
            if t == "Figure":
                return True
        return False

    def _panel_label_div(self, b: dict) -> str | None:
        """If `b` is a text-only Div whose content is a single panel marker like '(a)' or 'a)',
        return that marker string; else None."""
        if b.get("t") != "Div" or self._has_image(b["c"][1]):
            return None
        rest = [x for x in b["c"][1] if not (x.get("t") == "RawBlock" and layout_only(x["c"][1]))]
        if len(rest) != 1 or rest[0].get("t") not in ("Para", "Plain"):
            return None
        inls = [n for n in rest[0]["c"] if not (n.get("t") == "RawInline" and layout_only(n["c"][1]))]
        if any(n.get("t") == "RawInline" for n in inls):
            return None
        txt = self.inlines(inls).strip()
        if is_panel_marker(txt):
            return txt
        return None

    def _captioned_subfigure(self, b: dict) -> bool:
        """True for a nested subcaption Figure with a caption: LaTeX steps the subfigure counter
        and prints its letter. An uncaptioned panel prints nothing and steps nothing; a Div
        (pandoc's subtable, or no caption structure) is left unlabeled rather than guessed."""
        if b.get("t") != "Figure":
            return False
        cap = b["c"][1][1]
        return bool(cap) and any(x.get("t") in ("Para", "Plain") and x["c"] for x in cap)

    @staticmethod
    def _holds_continued_float(blocks: list) -> bool:
        """True when a float's own content (not its nested panels) holds the raw \\ContinuedFloat."""
        for b in blocks:
            t = b.get("t")
            if t in ("Para", "Plain"):
                if any(n.get("t") == "RawInline" and _CONTINUED_FLOAT_RE.search(n["c"][1]) for n in b["c"]):
                    return True
            elif t == "RawBlock":
                if _CONTINUED_FLOAT_RE.search(b["c"][1]):
                    return True
            elif t == "Div" and Walker._holds_continued_float(b["c"][1]):
                return True
        return False

    def _auto_panel_label(self, n: int) -> str:
        """Source-order sub-float letter, e.g. '(a)'. Empty when \\thesubfigure is unknown."""
        return format_panel_letter(n, self.ctx.subfig_style or "unknown")

    def _panel(self, content: list, sub_id: str, caption_xml: str = "", label_text: str = "") -> str:
        """One sub-figure: its images; text beside the image in a minipage is its caption."""
        graphics, texts = [], []

        def collect(blocks):
            for b in blocks:
                if b.get("t") in ("Para", "Plain"):
                    targets, rest = self._images_in(b["c"])
                    graphics.extend(self._graphic(t) for t in targets)
                    text = self.inlines(rest).strip()
                    if text:
                        texts.append(text)
                elif b.get("t") == "Div":
                    collect(b["c"][1])
                else:
                    xml = self.block(b)
                    if xml:
                        texts.append(re.sub(r"^<p>|</p>$", "", xml))
        collect(content)
        cap = caption_xml.strip() or " ".join(texts)
        lab_xml = f"<label>{esc(label_text.strip())}</label>" if label_text.strip() else ""
        cap_xml = f"<caption><p>{cap}</p></caption>" if cap else ""
        return f"<fig id={attr(sub_id)} fig-type=\"subfigure\">{lab_xml}{cap_xml}{''.join(graphics)}</fig>"

    def _find_tables(self, blocks: list) -> list:
        found = []
        for b in blocks:
            if b.get("t") == "Table":
                found.append(b)
            elif b.get("t") == "Div":
                found.extend(self._find_tables(b["c"][1]))
        return found

    def _content_has_outside_images(self, blocks: list, skip) -> bool:
        for b in blocks:
            if b is skip or b.get("t") == "Table":
                continue
            if b.get("t") in ("Para", "Plain") and self._images_in(b["c"])[0]:
                return True
            if b.get("t") == "Div" and self._content_has_outside_images(b["c"][1], skip):
                return True
            if b.get("t") == "Figure":
                return True
        return False

    def _blocks_images(self, blocks: list) -> list[str]:
        targets: list[str] = []
        for b in blocks or []:
            t = b.get("t")
            if t in ("Para", "Plain"):
                targets.extend(self._images_in(b["c"])[0])
            elif t == "Div":
                targets.extend(self._blocks_images(b["c"][1]))
            elif t == "Figure":
                targets.append("\x00figure")
            elif t == "Table":
                targets.append("\x00table")
        return targets

    def _cell_panel_kind(self, blocks: list) -> tuple[str, str | None, str]:
        """('image', target, marker) | ('marker', None, text) | ('dots'|'empty'|'other', None, '')."""
        from src.pandoc_ast import stringify
        targets = self._blocks_images(blocks)
        if any(t.startswith("\x00") for t in targets):
            return ("other", None, "")
        leftover = panel_plain(stringify(blocks))
        if targets:
            for t in targets:
                leftover = leftover.replace(t, " ")
            leftover = re.sub(r"(?i)\bimage\b", " ", leftover)
            leftover = panel_plain(leftover)
            mark = canonical_panel(leftover)
            marker = leftover if is_panel_marker(leftover) else (mark if is_panel_marker(mark) else "")
            if leftover and not marker and re.search(r"[A-Za-z]{3,}", leftover) and not _DOTS_PLAIN_RE.fullmatch(leftover):
                return ("other", None, leftover)
            return ("image", targets[0], marker)
        compact = canonical_panel(leftover)
        if is_panel_marker(leftover) or is_panel_marker(compact):
            return ("marker", None, leftover if is_panel_marker(leftover) else compact)
        if not leftover or _DOTS_PLAIN_RE.fullmatch(leftover):
            return ("dots" if leftover else "empty", None, "")
        if not re.search(r"[A-Za-z0-9]", leftover):
            return ("empty", None, "")
        return ("other", None, leftover)

    def _table_cell_grid(self, c) -> list[list[tuple[str, str | None, str]]] | None:
        """Row-major panel kinds for a pandoc 3 table, or None when it is not a panel grid."""
        if len(c) != 6:
            return None
        _attrs, _cap, _colspecs, head, bodies, foot = c
        row_lists = [head[1]] + [r for b in bodies for r in (b[2], b[3])] + [foot[1]]
        grid: list[list[tuple[str, str | None, str]]] = []
        for row_list in row_lists:
            for row in row_list or []:
                line: list[tuple[str, str | None, str]] = []
                for cell in row[1]:
                    _a, _align, _rs, colspan, blocks = cell
                    kind = self._cell_panel_kind(blocks)
                    if kind[0] == "other":
                        return None
                    line.append(kind)
                    for _ in range(max(int(colspan or 1), 1) - 1):
                        line.append(("empty", None, ""))
                if line:
                    grid.append(line)
        return grid

    def _panel_grid_specs(self, c) -> list[dict] | None:
        """Image cells of a figure tabular, paired with a same-column/same-cell marker. No invented letters."""
        grid = self._table_cell_grid(c)
        if not grid:
            return None
        images: list[tuple[int, int, str, str]] = []
        markers: dict[tuple[int, int], str] = {}
        for r, row in enumerate(grid):
            for col, (kind, target, mark) in enumerate(row):
                if kind == "image" and target:
                    images.append((r, col, target, mark))
                elif kind == "marker" and mark:
                    markers[(r, col)] = mark
        if len(images) < 2:
            return None
        used: set[tuple[int, int]] = set()
        specs = []
        for r, col, target, mark in images:
            lab = mark
            if not lab:
                cands = [(rr, cc) for (rr, cc), _txt in markers.items()
                         if cc == col and (rr, cc) not in used and rr != r]
                cands.sort(key=lambda x: (0 if x[0] > r else 1, abs(x[0] - r)))
                if cands:
                    lab = markers[cands[0]]
                    used.add(cands[0])
            specs.append({"target": target, "label": lab or ""})
        return specs

    def _fig_group_from_grid(self, fig_id: str, cap: str, specs: list[dict], attrs) -> str:
        subs = []
        for k, spec in enumerate(specs):
            sub_id = f"{fig_id}-{chr(97 + k)}" if k < 26 else f"{fig_id}-{k + 1}"
            content = [{"t": "Para", "c": [
                {"t": "Image", "c": [["", [], []], [], [spec["target"], ""]]},
            ]}]
            subs.append(self._panel(content, sub_id, label_text=spec.get("label") or ""))
        frame = self.container.pop()
        for key in frame["labels"] + ([attrs[0]] if attrs[0] else []):
            self._register(key, "fig", fig_id, "", title=cap)
        cap_xml = f"<caption><p>{cap}</p></caption>" if cap.strip() else ""
        return f"<fig-group id={attr(fig_id)}>{cap_xml}{''.join(subs)}</fig-group>"

    def _figure(self, c) -> str:
        attrs, (short, cap_blocks), content = c
        if self._is_table_group(attrs):
            return self._table_group(c)
        self.fig_count += 1
        fig_id = f"{self.prefix}fig{self.fig_count}"
        self.container.append({"type": "fig", "id": fig_id, "labels": []})
        cap = " ".join(self.inlines(b["c"]) for b in cap_blocks if b.get("t") in ("Para", "Plain"))

        # sub-figures: nested Figures (subcaption/subfig) or 2+ minipage/Div panels holding images
        flat = []
        for b in content:  # a centering Div around the panels is layout
            if b.get("t") == "Div" and not any(k in ("minipage", "subfigure") for k in b["c"][0][1]) \
                    and sum(1 for x in b["c"][1] if x.get("t") in ("Figure", "Div")) >= 2:
                flat.extend(b["c"][1])
            else:
                flat.append(b)
        panels = [b for b in flat if (b.get("t") == "Figure") or (b.get("t") == "Div" and self._has_image(b["c"][1]))]
        # a new float restarts the sub-figure counter; a \ContinuedFloat float (read: ctx.subfig_continue) keeps it running
        if not (self.ctx.subfig_continue and self._holds_continued_float(content)):
            self.panel_run = 0
        if len(panels) >= 2 or any(b.get("t") == "Figure" for b in panels):
            label_divs = []
            for b in flat:
                if b not in panels:
                    lbl = self._panel_label_div(b)
                    if lbl:
                        label_divs.append((b, lbl))
            paired_labels = [lbl for _, lbl in label_divs] if len(label_divs) == len(panels) else [""] * len(panels)
            paired_div_set = {id(b) for b, _ in label_divs} if len(label_divs) == len(panels) else set()
            subs, extra = [], []
            for k, (b, p_lbl) in enumerate(zip(panels, paired_labels)):
                sub_id = f"{fig_id}-{chr(97 + k)}"
                label = p_lbl
                if not (label or "").strip() and self._captioned_subfigure(b):
                    self.panel_run += 1
                    label = self._auto_panel_label(self.panel_run)
                if b.get("t") == "Figure":
                    s_attrs, (_s, s_cap), s_content = b["c"]
                    self.container.append({"type": "fig", "id": sub_id, "labels": []})
                    s_xml = " ".join(self.inlines(x["c"]) for x in s_cap if x.get("t") in ("Para", "Plain"))
                    subs.append(self._panel(s_content, sub_id, s_xml, label))
                    frame = self.container.pop()
                    for key in frame["labels"] + ([s_attrs[0]] if s_attrs[0] else []):
                        self._register(key, "fig", sub_id, "", title=s_xml)
                else:
                    subs.append(self._panel(b["c"][1], sub_id, label_text=label))
            for b in flat:  # text outside the panels (rare): keep it in the group caption
                if b in panels or id(b) in paired_div_set:
                    continue
                xml = self.block(b)
                if xml.strip():
                    extra.append(xml if xml.startswith("<p>") else f"<p>{xml}</p>")
            frame = self.container.pop()
            for key in frame["labels"] + ([attrs[0]] if attrs[0] else []):
                self._register(key, "fig", fig_id, "", title=cap)
            cap_xml = f"<caption>{f'<p>{cap}</p>' if cap.strip() else ''}{''.join(extra)}</caption>" if cap.strip() or extra else ""
            return f"<fig-group id={attr(fig_id)}>{cap_xml}{''.join(subs)}</fig-group>"

        tables = self._find_tables(content)
        if len(tables) == 1 and not self._content_has_outside_images(content, tables[0]):
            specs = self._panel_grid_specs(tables[0]["c"])
            if specs:
                extra = []

                def leftover(blocks):
                    for b in blocks:
                        if b is tables[0] or b.get("t") == "Table":
                            continue
                        if b.get("t") == "Div":
                            leftover(b["c"][1])
                            continue
                        xml = self.block(b)
                        if xml.strip():
                            extra.append(xml if xml.startswith("<p>") else f"<p>{xml}</p>")

                leftover(content)
                xml = self._fig_group_from_grid(fig_id, cap, specs, attrs)
                if extra:
                    extra_xml = "".join(place_stray_captions(extra))
                    if "<caption>" in xml:
                        xml = xml.replace("</caption>", extra_xml + "</caption>", 1)
                    else:
                        xml = xml.replace(">", f"><caption>{extra_xml}</caption>", 1)
                return xml

        graphics, extra = [], []

        def collect(blocks):
            for b in blocks:
                if b.get("t") in ("Para", "Plain"):
                    targets, rest = self._images_in(b["c"])
                    graphics.extend(self._graphic(t) for t in targets)
                    text = self.inlines(rest).strip()
                    if text:
                        extra.append(f"<p>{text}</p>")
                elif b.get("t") == "Div":
                    collect(b["c"][1])
                else:
                    extra.append(self.block(b))

        collect(content)
        frame = self.container.pop()
        labels = frame["labels"] + ([attrs[0]] if attrs[0] else [])
        fig = self._figure_xml(fig_id, cap, graphics, labels)
        if extra:  # text inside the float: keep it, in order, after the image(s)
            fig = fig.replace("</fig>", "".join(place_stray_captions(extra)) + "</fig>")
        return fig

    def _cell_blocks(self, blocks) -> str:
        """A cell's blocks as cell content. Paragraphs (a blank line in a p{} cell) are
        separate lines: <break/> between them, so their words do not run together."""
        parts = [self.inlines(b["c"]) if b.get("t") in ("Para", "Plain")
                 else self._cell_table(b["c"]) if b.get("t") == "Table" else self.block(b) for b in blocks]
        out = ""
        for prev, (blk, part) in zip([None] + list(blocks), zip(blocks, parts)):
            if prev is not None and prev.get("t") in ("Para", "Plain") and blk.get("t") in ("Para", "Plain") \
                    and out.strip() and part.strip():
                out += "<break/>"
            out += part
        return out

    def _cell_table(self, c) -> str:
        """A tabular inside a table cell (LaTeX's way to break a cell's lines) is cell text:
        its rows become lines (<break/>), its cells are joined by a space. Not a table of its own."""
        if len(c) != 6:
            return self._raw("block", "pandoc-table", str(c))
        _, _, _, head, bodies, foot = c
        row_lists = [head[1]] + [r for b in bodies for r in (b[2], b[3])] + [foot[1]]
        lines = []
        for row_list in row_lists:
            for row in row_list:
                parts = []
                for cell in row[1]:
                    t = self._cell_blocks(cell[4]).strip()
                    if t:
                        parts.append(t)
                if parts:
                    lines.append(" ".join(parts))
        return "<break/>".join(lines)

    def _table(self, c, more: list | None = None, foot_blocks: list | None = None, *, panel: dict | None = None) -> str:
        """One <table-wrap>. `panel` (a sub-table of a table float, `_table_group`): {"id", "label", "caption" (the
        sub-environment's caption blocks), "rest" (its other blocks: labels, text)}: the panel's id and printed letter,
        the caption and \\label of the sub-environment rather than the (empty) ones of the table inside it."""
        if len(c) != 6:
            self.r.problems.append("table in an old pandoc AST layout; upgrade pandoc to 3.x")
            return self._raw("block", "pandoc-table", str(c))
        attrs, (short, cap_blocks), colspecs, head, bodies, foot = c
        if panel:
            tab_id, cap_blocks = panel["id"], panel["caption"]
        else:
            self.tab_count += 1
            tab_id = f"{self.prefix}tab{self.tab_count}"
        self.container.append({"type": "table-wrap", "id": tab_id, "labels": []})
        cap = " ".join(self.inlines(b["c"]) for b in cap_blocks if b.get("t") in ("Para", "Plain"))
        rest_xml = self.blocks(panel["rest"]) if panel and panel.get("rest") else ""   # \label paragraphs register here

        def cell_empty(cell) -> bool:
            from src.pandoc_ast import stringify
            return not stringify(cell[4]).strip()

        def rows(row_list, cell_tag):
            """Cells to <tr>. A \\multirow (marked XJATSRSnnX by normalize) becomes
            rowspan, and the empty cells LaTeX needs below it are removed."""
            out = []
            pending: dict[int, int] = {}  # column -> rows still covered by a rowspan above
            for row in row_list:
                cells = []
                col = 0
                queue = list(row[1])
                while queue:
                    if pending.get(col, 0) > 0:
                        pending[col] -= 1
                        if cell_empty(queue[0]):
                            queue.pop(0)
                        col += 1
                        continue
                    cell = queue.pop(0)
                    _, align, rowspan, colspan, blocks = cell
                    content = self._cell_blocks(blocks)
                    m = re.search(r"XJATSRS(\d{2})X\s*", content)
                    if m:
                        rowspan = max(rowspan, int(m.group(1)))
                        content = content[:m.start()] + content[m.end():]
                    if rowspan > 1:
                        for k in range(col, col + max(colspan, 1)):
                            pending[k] = rowspan - 1
                    a = ""
                    if rowspan > 1:
                        a += f" rowspan=\"{rowspan}\""
                    if colspan > 1:
                        a += f" colspan=\"{colspan}\""
                    al = {"AlignLeft": "left", "AlignRight": "right", "AlignCenter": "center"}.get(align.get("t") if isinstance(align, dict) else "", "")
                    if al:
                        a += f" align=\"{al}\""
                    cells.append(f"<{cell_tag}{a}>{content.strip()}</{cell_tag}>")
                    col += max(colspan, 1)
                out.append("<tr>" + "".join(cells) + "</tr>")
            return "".join(out)

        def table_xml(head, bodies, foot) -> str:
            thead = rows(head[1], "th")
            tbody = "".join(rows(b[2], "th") + rows(b[3], "td") for b in bodies)
            tfoot = rows(foot[1], "td")
            # <tbody> needs a row (JATS: (tr)+). pandoc reads a tabular whose rows all come
            # before its first \\midrule-less line, or a one-row tabular of images, as a header
            # only (2005.14165: 6 empty bodies): those rows are the body, header cells kept as th
            if not tbody:
                if thead:
                    tbody, thead = thead, ""
                elif tfoot:
                    tbody, tfoot = tfoot, ""
                else:
                    tbody = "<tr><td></td></tr>"
            return "<table frame=\"hsides\" rules=\"groups\">" + (f"<thead>{thead}</thead>" if thead else "") \
                + f"<tbody>{tbody}</tbody>" + (f"<tfoot>{tfoot}</tfoot>" if tfoot else "") + "</table>"

        table = table_xml(head, bodies, foot)
        ids = [attrs[0]] if attrs[0] else []
        for extra in more or []:  # further tabulars of the same float (one shared caption)
            e_attrs, _cap, _cols, e_head, e_bodies, e_foot = extra["c"]
            table += table_xml(e_head, e_bodies, e_foot)
            if e_attrs[0] and e_attrs[0] not in ids:
                ids.append(e_attrs[0])
        frame = self.container.pop()
        for key in frame["labels"] + ids:
            self._register(key, "table", tab_id, "", title=cap)
        cap_xml = f"<caption><p>{cap}</p></caption>" if cap.strip() else ""
        lab_xml = f"<label>{esc(panel['label'])}</label>" if panel and (panel.get("label") or "").strip() else ""
        foot_xml = ""
        if foot_blocks:
            # Div.jatstablefoot children -> <table-wrap-foot><p>…</p>…
            inner = self.blocks(foot_blocks)
            if inner.strip():
                foot_xml = (
                    "<table-wrap-foot>"
                    + (self._wrap_p(inner) if not inner.lstrip().startswith("<") else inner)
                    + "</table-wrap-foot>"
                )
                # Prefer leaving already-wrapped <p> as-is
                if "<p>" in inner:
                    foot_xml = f"<table-wrap-foot>{inner}</table-wrap-foot>"
        if rest_xml.strip():   # text of a sub-table beside its tabular: kept, as the table's note
            foot_xml = foot_xml.replace("</table-wrap-foot>", self._wrap_p(rest_xml) + "</table-wrap-foot>") if foot_xml \
                else f"<table-wrap-foot>{self._wrap_p(rest_xml)}</table-wrap-foot>"
        return f"<table-wrap id={attr(tab_id)}>{lab_xml}{cap_xml}{table}{foot_xml}</table-wrap>"

    # ----------------------------------------------------- table floats with panels
    @staticmethod
    def _is_table_group(attrs) -> bool:
        """pandoc's Figure of a table float that holds subtables: latexfix.table_panels wrote it as
        \\begin{figure}[jatstable], which pandoc keeps as the Figure's latex-placement."""
        return any(k == "latex-placement" and v == "jatstable" for k, v in (attrs[2] if len(attrs) > 2 else []))

    @staticmethod
    def _panel_parts(body: str) -> tuple[str, str]:
        """The XML of a table panel that holds no tabular, split for a <table-wrap>: (its graphics, the rest). A paragraph that
        only shows pictures (`<p><inline-graphic/></p>`) gives <graphic> children (an <inline-graphic> is not a table's
        content, and a <table-wrap> takes no <p>); every other block stays as the words of the panel's <table-wrap-foot>."""
        if not body.strip():
            return "", ""
        try:
            root = etree.fromstring(f'<r xmlns:xlink="http://www.w3.org/1999/xlink">{body}</r>')
        except etree.XMLSyntaxError:
            return "", body
        graphics, rest = [], []
        for el in root:
            kids = [k for k in el if isinstance(k.tag, str)]
            if el.tag == "p" and kids and not (el.text or "").strip() and all(k.tag == "inline-graphic" and not (k.tail or "").strip()
                                                                          for k in kids):
                graphics.extend(kids)
            elif el.tag in ("graphic", "alternatives"):
                graphics.append(el)
            else:
                rest.append(el)

        def xml(el) -> str:
            return etree.tostring(el, encoding="unicode", with_tail=False).replace(' xmlns:xlink="http://www.w3.org/1999/xlink"', "")
        out = []
        for g in graphics:
            if g.tag == "inline-graphic":
                g.tag = "graphic"
            out.append(xml(g))
        return "".join(out), "".join(xml(e) for e in rest)

    def _table_group(self, c) -> str:
        """A table float whose panels are `subtable` environments: <table-wrap-group> (label?, caption?, table-wrap+),
        every captioned panel a nested <table-wrap> with the letter the caption package prints in front of its caption
        (`(a)`, from the verified style: ctx.subtab_style; a style code does not know leaves the letter out). The panel
        counter of tables restarts with each float, and goes on across a \\ContinuedFloat float when the continuation is
        read (ctx.subtab_continue), as the sub-figure counter does for figures (`_figure`)."""
        attrs, (_short, cap_blocks), content = c
        self.tab_count += 1
        group_id = f"{self.prefix}tab{self.tab_count}"
        self.container.append({"type": "table-wrap", "id": group_id, "labels": []})
        cap = " ".join(self.inlines(b["c"]) for b in cap_blocks if b.get("t") in ("Para", "Plain"))
        flat = []
        for b in content:   # a centering Div around the panels is layout
            if b.get("t") == "Div" and not any(k in ("minipage", "subfigure") for k in b["c"][0][1]) \
                    and sum(1 for x in b["c"][1] if x.get("t") in ("Figure", "Div")) >= 2:
                flat.extend(b["c"][1])
            else:
                flat.append(b)
        if not (self.ctx.subtab_continue and self._holds_continued_float(content)):
            self.panel_run_tab = 0
        subs, extra = [], []
        k = 0
        for b in flat:
            if b.get("t") != "Figure":
                xml = self.block(b)     # the float's own \label paragraph registers on the group's frame
                if xml.strip():
                    extra.append(xml if xml.startswith("<p>") else f"<p>{xml}</p>")
                continue
            s_attrs, (_s, s_cap), s_content = b["c"]
            sub_id = f"{group_id}-{chr(97 + k)}" if k < 26 else f"{group_id}-{k + 1}"
            k += 1
            tabs = self._find_tables(s_content)
            label = ""
            if self._captioned_subfigure(b):
                self.panel_run_tab += 1
                label = format_panel_letter(self.panel_run_tab, self.ctx.subtab_style or "unknown")
            rest = [x for x in s_content if x not in tabs and not (x.get("t") == "Div" and self._find_tables([x]))]
            if not tabs:   # a subtable without a tabular (an image, text): the panel is its graphics and words
                self.container.append({"type": "table-wrap", "id": sub_id, "labels": []})
                s_xml = " ".join(self.inlines(x["c"]) for x in s_cap if x.get("t") in ("Para", "Plain"))
                graphics, foot = self._panel_parts(self.blocks(rest))
                frame = self.container.pop()
                lab = f"<label>{esc(label)}</label>" if label else ""
                capx = f"<caption><p>{s_xml}</p></caption>" if s_xml.strip() else ""
                keys = frame["labels"] + ([s_attrs[0]] if s_attrs[0] else [])
                if not (lab or capx or graphics or foot.strip()):
                    # nothing to show (no letter, no caption, no content): no empty <table-wrap> (PMC: "cannot be empty");
                    # its labels name the group
                    for key in keys:
                        self._register(key, "table", group_id, "", title=cap)
                    k -= 1   # the id letters stay a, b, c ...
                    continue
                for key in keys:
                    self._register(key, "table", sub_id, "", title=s_xml)
                # JATS: a <table-wrap> holds a table, graphics or alternatives, and notes only in <table-wrap-foot>
                subs.append(f"<table-wrap id={attr(sub_id)}>{lab}{capx}{graphics}"
                            + (f"<table-wrap-foot>{self._wrap_p(foot)}</table-wrap-foot>" if foot.strip() else "") + "</table-wrap>")
                continue
            first = tabs[0]   # a panel with several tabulars is one <table-wrap> with several <table>s (shared caption)
            subs.append(self._table(first["c"], (first.get("_more") or []) + tabs[1:], first.get("_foot"),
                                    panel={"id": sub_id, "label": label, "caption": s_cap, "rest": rest}))
        frame = self.container.pop()
        for key in frame["labels"] + ([attrs[0]] if attrs[0] else []):
            self._register(key, "table", group_id, "", title=cap)
        cap_xml = f"<caption>{f'<p>{cap}</p>' if cap.strip() else ''}{''.join(extra)}</caption>" if cap.strip() or extra else ""
        return f"<table-wrap-group id={attr(group_id)}>{cap_xml}{''.join(subs)}</table-wrap-group>"

    # ----------------------------------------------------------------- inlines
    def inlines(self, nodes: list) -> str:
        return "".join(self.inline(n) for n in nodes)

    def inline(self, n: dict) -> str:
        t = n.get("t")
        c = n.get("c")
        if t == "Str":
            return self._text(c)
        if t in ("Space", "SoftBreak", "LineBreak"):
            return " "
        if t == "Emph":
            return f"<italic>{self.inlines(c)}</italic>"
        if t == "Strong":
            return f"<bold>{self.inlines(c)}</bold>"
        if t == "Underline":
            return f"<underline>{self.inlines(c)}</underline>"
        if t == "Strikeout":
            return f"<strike>{self.inlines(c)}</strike>"
        if t == "Superscript":
            return f"<sup>{self.inlines(c)}</sup>"
        if t == "Subscript":
            return f"<sub>{self.inlines(c)}</sub>"
        if t == "SmallCaps":
            return f"<sc>{self.inlines(c)}</sc>"
        if t == "Quoted":
            q = ("“", "”") if c[0]["t"] == "DoubleQuote" else ("‘", "’")
            return q[0] + self.inlines(c[1]) + q[1]
        if t == "Code":
            return f"<monospace>{self._text(c[1])}</monospace>"  # tokens inside \\tt text are still content
        if t == "Math":
            # should not happen (normalize tokenizes all math); keep it anyway
            self.r.problems.append(f"untokenized formula kept as tex-math: {c[1][:80]}")
            tag = "disp-formula" if c[0]["t"] == "DisplayMath" else "inline-formula"
            return f"<{tag}><tex-math>{esc(c[1])}</tex-math></{tag}>"
        if t == "RawInline":
            return self._raw("inline", c[0], c[1])
        if t == "Link":
            attrs, text, (url, title) = c
            inner = self.inlines(text)
            if url.startswith("#"):
                return f"<xref rid={attr(url[1:])}>{inner}</xref>"
            return f"<ext-link ext-link-type=\"uri\" xlink:href={attr(url)}>{inner or esc(url)}</ext-link>"
        if t == "Image":
            attrs, caption, (target, title) = c
            if title.startswith("fig:"):  # pandoc 2.x figure sharing a paragraph with layout nodes
                self.panel_run = 0   # a float of its own: the sub-figure counter restarts
                self.fig_count += 1
                fig_id = f"{self.prefix}fig{self.fig_count}"
                self.container.append({"type": "fig", "id": fig_id, "labels": []})
                cap = self.inlines(caption)
                frame = self.container.pop()
                return self._figure_xml(fig_id, cap, [self._graphic(target)], frame["labels"])
            # N-15: omit placeholder alt "image" when the source has no alt=/\svgdesc.
            # A non-"image" caption/title is kept even without a source alt key.
            alt = self.inlines(caption).strip()
            if not alt and title and not title.startswith("fig:"):
                alt = title.strip()
            name = self.ctx.image_names.get(target, target)
            has_src_alt = bool(self.ctx.image_has_alt.get(target) or self.ctx.image_has_alt.get(name))
            if not has_src_alt:
                from pathlib import Path as _P
                for key in (target, name, _P(target).name, _P(target).stem, _P(name).name, _P(name).stem):
                    if self.ctx.image_has_alt.get(key):
                        has_src_alt = True
                        break
            if alt == "image" and not has_src_alt:
                alt = ""
            if alt:
                return f"<inline-graphic xlink:href={attr(name)}><alt-text>{alt}</alt-text></inline-graphic>"
            return self._graphic(target, inline=True)
        if t == "Note":
            self.fn_count += 1
            fn_id = f"{self.prefix}fn{self.fn_count}"
            # N-10: printed label from document plan (ids stay prefix+fnN)
            if self.prefix.startswith(("title", "subtitle")):
                queue = self.ctx.fn_title_labels
            else:
                queue = self.ctx.fn_main_labels
            if queue:
                fn_label = str(queue.pop(0))
            else:
                fn_label = str(self.fn_count)
            self.container.append({"type": "fn", "id": fn_id, "labels": []})
            content = self.blocks(c)
            frame = self.container.pop()
            for key in frame["labels"]:
                self._register(key, "fn", fn_id, fn_label)
            self.r.footnotes.append(
                f"<fn id={attr(fn_id)}><label>{esc(fn_label)}</label>{self._wrap_p(content)}</fn>")
            return f"<xref ref-type=\"fn\" rid={attr(fn_id)}>{esc(fn_label)}</xref>"
        if t == "Span":
            return self.inlines(c[1])
        if t == "Cite":
            # pandoc-native citation (only if a \cite escaped normalize)
            out = []
            for cit in c[0]:
                out.append(self._cite_xref(cit["citationId"]))
            return "[" + ", ".join(out) + "]"
        self.r.problems.append(f"unknown inline type {t}")
        return ""

    def _text(self, s: str) -> str:
        out = []
        pos = 0
        for m in TOKEN_RE.finditer(s):
            out.append(esc(s[pos:m.start()]))
            out.append(self._token(m.group(0), m.group(1)))
            pos = m.end()
        out.append(esc(s[pos:]))
        return "".join(out)

    def _token(self, token: str, kind: str) -> str:
        data = self.ctx.tokens.get(token)
        if data is None:
            self.r.problems.append(f"unknown token {token}")
            return esc(token)
        self.r.used_tokens.add(token)
        if kind in ("DISP", "INL"):
            mathml = (self.ctx.formulas.get(token) or {}).get("mathml")
            fid = f"{self.prefix}{token[5:-1].lower()}"
            if kind == "INL":
                mark = script_only_mark(data.get("tex") or "", mathml)
                if mark:
                    tag, inner_xml = mark  # already escaped; letters in <italic>
                    return f"<{tag} id={attr(fid)}>{inner_xml}</{tag}>"
            alt = f"<tex-math><![CDATA[{data['tex'].replace(']]>', ']]]]><![CDATA[>')}]]></tex-math>" + (mathml or "")
            body = f"<alternatives>{alt}</alternatives>" if mathml else alt
            if kind == "INL":
                return f"<inline-formula id={attr(fid)}>{body}</inline-formula>"
            tags = data.get("tags", [])
            label = f"<label>{esc(', '.join(tags))}</label>" if tags else ""
            for key in data.get("labels", []):
                tag = data.get("label_tags", {}).get(key) or (tags or [""])[0]
                number = data.get("label_numbers", {}).get(key) or bare_eq_number(tag)
                self._register(key, "disp-formula", fid, number, tag=tag)
            return f"<disp-formula id={attr(fid)}>{label}{body}</disp-formula>"
        if kind == "CITE":
            return self._cite_xref(
                data["key"],
                form=data.get("form", ""),
                pre=data.get("pre", ""),
                post=data.get("post", ""),
                alias=data.get("alias", ""),
            )
        if kind == "REF":
            return f"\x00REF:{data['key']}:{data['command']}\x00"
        if kind == "LABEL":
            self._label_token[data["key"]] = token
            if self.container:
                self.container[-1]["labels"].append(data["key"])
            else:
                self.r.problems.append(f"\\label{{{data['key']}}} outside any section, figure, table or statement")
            return ""
        if kind == "HEAD":
            return ""
        return esc(token)

    def _cite_xref(self, key: str, form: str = "", pre: str = "", post: str = "", alias: str = "") -> str:
        ref = self.ctx.ref_ids.get(key)
        if not ref:
            self.r.unknown_cites.append(key)
            return esc(f"{key}?")
        if alias:  # \\citetalias: the text \\defcitealias gave the key
            return f"<xref ref-type=\"bibr\" rid={attr(ref['id'])} specific-use=\"cite-alias\">{esc(alias)}</xref>"
        if not form or self.ctx.cite_style is None:
            return f"<xref ref-type=\"bibr\" rid={attr(ref['id'])}>{esc(ref['label'])}</xref>"
        from src.citestyle import render_cite_xref
        return render_cite_xref(self.ctx.cite_style, ref, form, pre=pre, post=post, attr_fn=attr, esc_fn=esc)

    def _register(self, key: str, kind: str, ident: str, text: str, tag: str = "",
                  level: int | None = None, role: str = "", title: str = "", name: str = "") -> None:
        tok = self._label_token.get(key)
        if kind == "sec" and tok and self.ctx.label_in_table.get(tok):
            self.r.problems.append(f"table label {key} fell through to section {ident}: not attached to its table")
        self.r.labels[key] = {"id": ident, "type": kind, "text": text, **({"tag": tag} if tag else {})}
        if name:
            self.r.labels[key]["name"] = name  # a statement's printed name ("Theorem")
        autoref = autoref_name(kind, self.ctx.autoref_names, level=level, role=role)
        if autoref:
            self.r.labels[key]["autoref"] = autoref  # \autoref prints "<name> <number>" (hyperref)
        forms = cref_forms(cref_counter(kind, self.ctx.cref_names, level=level, role=role, name=name),
                           self.ctx.cref_names, name)
        if forms:
            self.r.labels[key]["cref"] = [*forms["cref"], *forms["Cref"]]  # \cref: "fig. 2", "figs. 2 and 3"
        if title.strip():
            self.r.labels[key]["title"] = title.strip()  # \nameref prints it

    # --------------------------------------------------------------------- raw
    def _thm_set_within(self, name: str, within: str) -> None:
        """Apply \\numberwithin/\\counterwithin/\\counterwithout to every theorem on this counter."""
        within = (within or "").strip()
        for t in self.ctx.theorems.values():
            if t.get("env") == name or t.get("counter") == name:
                t["within"] = within

    def _thm_set_theformat(self, name: str, fmt: str) -> None:
        """Simple \\renewcommand{\\theNAME}{...} only; anything else is a loud problem."""
        fmt = re.sub(r"\s+", "", fmt or "")
        if re.fullmatch(r"\\arabic\{" + re.escape(name) + r"\}", fmt):
            self._thm_set_within(name, "")
            return
        m = re.fullmatch(r"(?:\\arabic\{(\w+)\}|\\the(\w+))\.\\arabic\{" + re.escape(name) + r"\}", fmt)
        if m and (m.group(1) or m.group(2)) in THM_WITHIN_LEVEL:  # \arabic{subsection}.\arabic{thm}, \thesection.\arabic{thm}
            self._thm_set_within(name, m.group(1) or m.group(2))
            return
        from src import counters as C  # noqa: PLC0415  (a format the model verified for this counter: counters.json)
        within = C.theorem_within(name, fmt)
        if within is not None:
            C.log_disagreement(f"theorem {name} format {fmt}", f"within {within or 'nothing'}", "not read")
            self._thm_set_within(name, within)
            return
        self.r.problems.append(
            f"unknown \\the{name} format {fmt!r}: theorem numbers are not guessed"
        )

    def _apply_thm_cnt(self, op: str, name: str, val: str) -> None:
        if op == "setcounter":
            self.counters[name] = int(val)
        elif op == "addtocounter":
            self.counters[name] = self.counters.get(name, 0) + int(val)
        elif op in ("stepcounter", "refstepcounter"):
            self.counters[name] = self.counters.get(name, 0) + 1
        elif op in ("numberwithin", "counterwithin"):
            self._thm_set_within(name, val)
        elif op == "counterwithout":
            self._thm_set_within(name, "")
        elif op == "theformat":
            self._thm_set_theformat(name, val)

    def _consume_thm_cnt(self, text: str) -> bool:
        """True when this raw node is only \\jatsThmCnt commands (applied here, not sent to the model)."""
        from src.texutil import read_arg
        s = (text or "").strip()
        if "\\jatsThmCnt" not in s:
            return False
        i, n = 0, 0
        while i < len(s):
            while i < len(s) and s[i].isspace():
                i += 1
            m = re.match(r"\\jatsThmCnt\s*", s[i:])
            if not m:
                break
            j = i + m.end()
            op, j = read_arg(s, j)
            name, j = read_arg(s, j)
            val, j = read_arg(s, j)
            if op is None or name is None or val is None:
                return False
            self._apply_thm_cnt(op, name, val)
            n += 1
            i = j
        rest = re.sub(r"\\relax", "", s[i:]).strip()
        if n and rest:
            self.r.problems.append(f"jatsThmCnt mixed with other raw: {s[:120]!r}")
            return False
        return n > 0

    def _raw(self, kind: str, fmt: str, text: str) -> str:
        if self._consume_thm_cnt(text) or text.strip() == APPENDICES_END_MARK:   # the marker is no content, no model decision
            return ""
        # a verified environment's non-printing set-up arguments (`\begin{tasks}(2)`, src/facts.py setup_args) are no text
        # a reader sees: the node is read, asked about and checked without them. A decision stored for the node as it was
        # written (before the facts knew the arguments) is still found, and today's checks decide whether it stays.
        from src import facts  # noqa: PLC0415
        written = text
        text, _removed = facts.strip_setup_args(written) if fmt == "latex" else (written, [])
        key = raw_key(kind, fmt, text)
        decision = self.ctx.raw_decisions.get(key)
        if decision is None:
            for old in ((raw_key_exact(kind, fmt, text),) + ((raw_key(kind, fmt, written), raw_key_exact(kind, fmt, written))
                                                             if text != written else ())):
                decision = self.ctx.raw_decisions.get(old)
                if decision is not None:
                    break
            if decision is not None:
                self.ctx.raw_decisions[key] = decision
        if decision is None:
            self.r.raw.append({"key": key, "kind": kind, "format": fmt, "text": text})
            return RAW_MARK.format(key)
        action = decision["action"]
        if action == "drop":
            self.r.dropped_layout.append(text)
            return ""
        if action == "text":
            return self._text(decision["value"])
        if action == "latex":
            # the model rewrote it as standard LaTeX: walk it here (not the xml body.py cached
            # while checking), so its \\label's and tokens count in this walk's result
            try:
                from src.pandoc_ast import parse_latex
                ast = parse_latex("\\documentclass{article}\\begin{document}\n" + decision["value"] + "\n\\end{document}")
            except RuntimeError:
                ast = None
            if ast is not None:
                sub = Walker(self.ctx, self.r, id_prefix=f"raw{key[:6]}-")
                sub.container = self.container  # its \\label's belong to what encloses the node
                if kind == "block":
                    return sub.blocks(self._attach_float_labels(ast["blocks"], self.ctx.label_in_table))
                return " ".join(sub.inlines(b["c"]) for b in ast["blocks"] if b.get("t") in ("Para", "Plain"))
            value = decision.get("xml", "")
        else:
            value = decision["value"]  # "xml": a checked JATS fragment
        return TOKEN_RE.sub(lambda m: self._token(m.group(0), m.group(1)), value)


_EQREF_CMDS = {"eqref", "inlabeleqref"}
_EQ_TAG_CMDS = {"eqref", "cref", "Cref", "labelcref"}


def bare_eq_number(tag: str) -> str:
    """Strip one outer pair of parentheses from a printed equation tag."""
    t = (tag or "").strip()
    if len(t) >= 2 and t[0] == "(" and t[-1] == ")":
        return t[1:-1]
    return t


def _eq_forms(target: dict) -> tuple[str, str]:
    """(bare number, printed tag) for a disp-formula label, including legacy text='(n)'."""
    text = target.get("text") or "?"
    tag = target.get("tag") or ""
    if not tag and text.startswith("(") and text.endswith(")") and len(text) > 2:
        tag, text = text, text[1:-1]
    if not tag:
        tag = f"({text})" if not text.startswith("(") else text
    return text, tag


_CREF_CMDS = {"cref", "Cref", "labelcref"}
# what an <xref> may hold besides text (JATS: emphasis, phrase and sub/sup elements; no formula, no xref)
_XREF_INLINE_TAG_RE = re.compile(r"<(?!/?(?:italic|bold|sup|sub|sc|monospace|underline|overline|roman|sans-serif)>)")


def _cref_forms(target: dict) -> list[str]:
    """[singular, plural, Singular, Plural] cleveref prints for a target (its defaults when the
    walker recorded none)."""
    if target.get("cref"):
        return list(target["cref"])
    name = target.get("name", "")
    forms = cref_forms(cref_counter(target.get("type", ""), None, name=name), None, name)
    return [*forms["cref"], *forms["Cref"]] if forms else []


def _number_key(text: str):
    """(prefix, n) of a printed number ("3", "A.2", "4a" -> ("", 4, "a")) for sorting and ranges; None if none."""
    m = re.fullmatch(r"(.*?)(\d+)([a-z]?)", bare_eq_number(text))
    return (m.group(1), int(m.group(2)), m.group(3)) if m else None


def _conjoin(parts: list[str]) -> str:
    """cleveref's conjunctions: "a and b", "a, b and c"."""
    if len(parts) <= 2:
        return " and ".join(parts)
    return ", ".join(parts[:-1]) + " and " + parts[-1]


def nameref_title(target: dict) -> str | None:
    """The title \\nameref prints (a section heading, a caption) as xref content, or None when the
    target has none or it holds what an <xref> cannot (a formula, a citation)."""
    title = (target.get("title") or "").strip()
    if not title or _XREF_INLINE_TAG_RE.search(title) or "\x00" in title:  # \x00: an undecided raw node, a \ref
        return None
    return title


def resolve_refs(xml: str, labels: dict, problems: list[str]) -> str:
    def rest_command(command: str, key: str) -> str:
        if command == "eqref":
            return "eqref"
        target = labels.get(key) or {}
        if command in _CREF_CMDS and target.get("type") == "disp-formula":
            return "labelcref"  # an equation keeps its "(4)", the name stays on the first only
        return "ref"

    def sub(m: re.Match) -> str:
        key, command = m.group(1), m.group(2)
        if "," in key and key not in labels:  # \cref{a,b,c}: one link per key; a label may hold commas itself
            keys = [k.strip() for k in key.split(",") if k.strip()]
            base = command[7:] if command.startswith("inlabel") else command
            if base in _CREF_CMDS and all(k in labels for k in keys):
                return cref_list(keys, command)
            return ", ".join(one(k, command if i == 0 else rest_command(command, k)) for i, k in enumerate(keys))
        return one(key, command)

    def number_text(target: dict, command: str, base: str) -> str:
        text = target["text"] or "?"
        if target.get("type") == "disp-formula":
            number, tag = _eq_forms(target)
            if base in _EQ_TAG_CMDS or command in _EQREF_CMDS:
                return tag if tag.startswith("(") else f"({tag})"  # cleveref prints equations as "(4)"
            return number
        if command in _EQREF_CMDS and not text.startswith("("):
            return f"({text})"
        return text

    def link(target: dict, text_xml: str, inside_label: bool) -> str:
        if inside_label:  # inside a <label> (no <xref> allowed): the printed text only
            return text_xml
        ref_type = {"disp-formula": "disp-formula", "fig": "fig", "table": "table", "sec": "sec", "fn": "fn",
                    "statement": "statement"}.get(target["type"], "other")
        return f"<xref ref-type=\"{ref_type}\" rid={attr(target['id'])}>{text_xml}</xref>"

    def cref_list(keys: list[str], command: str) -> str:
        """\\cref{a,b,c}: grouped by type in order of first use, sorted, runs of three or more as a
        range ("eqs. (1) to (3) and (5)"), the name once per group in its first link (cleveref)."""
        inside_label = command.startswith("inlabel")
        base = command[7:] if inside_label else command
        groups: dict = {}
        for k in dict.fromkeys(keys):
            t = labels[k]
            groups.setdefault((t.get("type"), tuple(_cref_forms(t))), []).append(k)
        out = []
        for g, (gkey, members) in enumerate(groups.items()):
            numbers = {k: number_text(labels[k], command, base) for k in members}
            nkeys = {k: _number_key(labels[k]["text"] or "") for k in members}
            if all(nkeys.values()):
                members = sorted(members, key=lambda k: nkeys[k])
            units, i = [], 0
            while i < len(members):  # a run of consecutive numbers: [first, last]
                j = i
                while (j + 1 < len(members) and nkeys[members[j]] and nkeys[members[j + 1]]
                       and nkeys[members[j + 1]][0] == nkeys[members[j]][0]
                       and nkeys[members[j + 1]][2] == nkeys[members[j]][2] == ""
                       and nkeys[members[j + 1]][1] == nkeys[members[j]][1] + 1):
                    j += 1
                units.append([members[i], members[j]] if j - i >= 2 else [members[i]])
                if 0 < j - i < 2:
                    units.append([members[j]])
                i = j + 1
            forms = list(gkey[1])
            name = ""
            if base != "labelcref" and forms:
                plural = len(members) > 1
                name = forms[(2 if base == "Cref" and g == 0 else 0) + (1 if plural else 0)]
            parts = []
            for u, unit in enumerate(units):
                first = esc(numbers[unit[0]])
                if u == 0 and name:
                    first = esc(name) + " " + first
                xml_unit = link(labels[unit[0]], first, inside_label)
                if len(unit) == 2:
                    xml_unit += " to " + link(labels[unit[1]], esc(numbers[unit[1]]), inside_label)
                parts.append(xml_unit)
            out.append(_conjoin(parts))
        return _conjoin(out)

    def one(key: str, command: str) -> str:
        target = labels.get(key)
        if not target:
            problems.append(f"\\{command}{{{key}}} points to no \\label")
            return esc(f"[{key}?]")
        inside_label = command == "labelref" or command.startswith("inlabel")
        base = command[7:] if command.startswith("inlabel") else command
        if base == "nameref":
            title = nameref_title(target)
            if title is not None:  # \nameref prints the heading / caption title, not a number
                return link(target, re.sub(r"<[^>]+>", "", title) if inside_label else title, inside_label)
            problems.append(f"note: \\nameref{{{key}}}: the target has no title an xref can hold; its number is printed")
        if base == "pageref":
            problems.append(f"note: \\pageref{{{key}}} prints a page number; JATS has no pages, so it links to "
                            f"the target and prints the target's number")
        text = number_text(target, command, base)
        if base in ("cref", "Cref"):
            forms = _cref_forms(target)
            name = forms[0 if base == "cref" else 2] if forms else ""
        else:
            name = target.get("name") or (target.get("autoref") if base.lower() == "autoref" else "")
            if base.lower() != "autoref":
                name = ""
        if name and not text.lower().startswith(name.lower()):
            text = f"{name} {text}".strip()  # \autoref "Table 5", \cref "fig. 2", \Cref "Eq. (4)"
        return link(target, esc(text), inside_label)

    # the key may itself contain ':' (sec:intro); the command is the last part
    return re.sub(r"\x00REF:([^\x00]*):([A-Za-z]+)\x00", sub, xml)
