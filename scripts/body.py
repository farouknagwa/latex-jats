#!/usr/bin/env python3
"""Convert the normalized LaTeX to JATS: pandoc parses, our walker writes.

1. pandoc (latex+raw_tex) parses body.tex, the title and the abstract into its
   AST; nothing it does not understand is dropped — it becomes a raw node.
2. jats_walk.py writes every element (sections, paragraphs, figures, tables,
   lists, footnotes, formulas, citations).
3. Raw nodes that are pure layout (\\vspace, \\clearpage, \\centering, spacing such as
   \\quad or \\;, \\begingroup, \\setlength{..}{..}, \\hbadness=10000, ... and no words) are
   dropped deterministically and listed; a node that is readable LaTeX wrapped in
   spacing or a bare brace group (\\quad {text}) is read by pandoc without it. Every other raw node is a
   body_raw model decision. The paid re-ask is open by default (`paid_regate_allowed()`: config
   `body_raw_regate_paid` true and the run caps set); close it with `"body_raw_regate_paid": false` in
   config.json, or run with --no-model. With it closed the nodes are quarantined
   (`paid_lock_quarantine.json`); body exits 1 only when it is closed **and** --no-model is not set. With --no-model the node stays an
   `unconverted-latex` marker that fidelity fails (`:804-806`), and body exits 0. When the lock is open the
   model answers per node with one of:
     drop  — only allowed when the node has no reader-visible words,
     text  — the words it prints,
     latex — standard LaTeX that pandoc can read (converted and checked here),
     xml   — a small JATS fragment (checked: well-formed, allowed elements).
   The answer must keep every word and every formula token of the node.
   Decisions are cached in raw_decisions.json and reused on the next run.
4. The walk runs again with the decisions; \\ref's are resolved last.

Output: 09_body/body.xml, front_parts.json, back_parts.json, walk_report.json
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Literal

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lxml import etree  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from src.common import rel, DEFAULT_MODEL, PROJECT_ROOT, THINKING_LEVELS, need, read_json, stage_dir, write_json, write_text  # noqa: E402
from src import digest_forms  # noqa: E402
from src.refnames import autoref_names, cleveref_names  # noqa: E402
from src.jats_walk import RAW_MARK, TOKEN_RE, Context, WalkResult, Walker, esc, label_scopes, resolve_refs  # noqa: E402
from src.float_counters import footnote_label_plan, subfloat_continues, subfloat_style  # noqa: E402
from src.layout import LAYOUT, LAYOUT_ARGS, REGISTER_RE, SPACING_SYMBOL_RE, layout_only, strip_layout_args  # noqa: E402
from src.latexfix import table_panels  # noqa: E402
from src.pandoc_ast import parse_latex  # noqa: E402
from src.texutil import read_arg, tex_text, tex_words, words  # noqa: E402

from src.config import thinking_for, batch_size  # noqa: E402
from src.xmlpretty import pretty_fragment  # noqa: E402
STEP = "body_raw"
DEFAULT_THINKING = thinking_for(STEP)  # scripts/config.json
BATCH = batch_size("body")  # items per model call (config.json concurrency.batch_size, default 1); all calls run concurrently under the global cap, so a rejected item is retried alone

# spacing a raw node may start or end with; what remains may be readable by pandoc
EDGE_SPACING = {"quad", "qquad", "enspace", "enskip", "thinspace", "negthinspace", "medspace", "thickspace",
                "hspace", "hfill", "hfil", "begingroup", "endgroup", "bgroup", "egroup", "noindent", "relax",
                "lsstyle"}
EDGE_RE = re.compile(r"\\([A-Za-z@]+)\*?(?![A-Za-z@])|\\[,;:!> ]|~")
ALLOWED_INLINE = {"italic", "bold", "sup", "sub", "sc", "monospace", "underline", "overline",
                  "ext-link", "named-content", "styled-content", "xref", "inline-graphic", "break",
                  "roman", "sans-serif", "strike", "uri", "email", "abbrev", "inline-formula",
                  "tex-math", "alternatives", "inline-supplementary-material"}
ALLOWED_BLOCK = ALLOWED_INLINE | {"p", "list", "list-item", "disp-quote", "preformat", "def-list",
                                  "def-item", "term", "def", "table-wrap", "table", "thead", "tbody",
                                  "tr", "th", "td", "caption", "title", "label", "fig", "graphic",
                                  "statement", "boxed-text", "attrib", "verse-group", "verse-line",
                                  "disp-formula", "code", "array", "col", "colgroup"}




_HIDDEN_STYLED_RE = re.compile(
    r"""<styled-content\s+style\s*=\s*['"][^'"]*(?:display\s*:\s*none|visibility\s*:\s*hidden)[^'"]*['"]\s*>[^<]*</styled-content>""",
    re.I,
)



def _flat_source(pid: str) -> str:
    """The flattened LaTeX source (01_sources/main_flat.tex), or "" when it is missing."""
    path = stage_dir(pid, "sources", create=False) / "main_flat.tex"
    return path.read_text(encoding="utf-8") if path.exists() else ""


def sanitize_hidden_markup(value: str) -> str:
    """Strip display:none / visibility:hidden styled-content (N-07 layout residue).

    Does not relax the gate: DN never reaches final XML. When the hidden span only
    wrapped layout column-spec junk (2203: "2 p 0.95"), the remainder can pass
    decision_problems at $0 without Paid FIX-14d re-ask.
    """
    return _HIDDEN_STYLED_RE.sub("", value or "")


def recheck_cache(cache: dict) -> dict:
    """Cached raw decisions that today's rules reject are dropped (FIX-14d quarantine).

    N-07 $0 recovery: if a decision fails only because of hidden styled-content and
    stripping those spans leaves a clean value, keep the sanitized decision.
    """
    keep = {}
    sanitized_n = 0
    for k, d in cache.items():
        probs = decision_problems(d.get("source", ""), d.get("value", ""), d.get("action"))
        if not probs:
            keep[k] = d
            continue
        if (d.get("action") or "xml").lower() == "xml" and any("hidden markup" in p for p in probs):
            cleaned = sanitize_hidden_markup(d.get("value", ""))
            # require non-empty remainder (pure-DN replies stay quarantined)
            if (cleaned.strip() and cleaned != (d.get("value") or "")
                    and not decision_problems(d.get("source", ""), cleaned, d.get("action"))):
                new_d = dict(d)
                new_d["value"] = cleaned
                new_d["sanitized"] = "stripped-hidden-styled-content"
                keep[k] = new_d
                sanitized_n += 1
                continue
        # else: quarantine / drop
    dropped = len(cache) - len(keep)
    if sanitized_n:
        print(f"  {sanitized_n} cached raw decision(s) recovered by stripping hidden styled-content")
    if dropped:
        print(f"  {dropped} cached raw decision(s) fail the current checks; "
              f"quarantined (no re-ask while the paid re-ask is closed)")
    return keep

def repeated_tokens(source: str, value: str) -> list[str]:
    """Tokens a reply places more times than the source holds them (each token becomes one XML id)."""
    from collections import Counter
    have, got = (Counter(m.group(0) for m in TOKEN_RE.finditer(x)) for x in (source, value))
    return sorted(t for t, n in got.items() if n > have.get(t, 0) and t in have)


def strip_edges(text: str) -> str:
    """The node without leading/trailing spacing (\\quad, \\;, \\hspace{1em}, \\begingroup ...) and
    without a bare brace group around everything: 1406's algorithm steps `\\quad {TOKEN text ...}`
    are raw only because of the \\quad."""
    core = text.strip()
    for _ in range(20):
        before = core
        m = EDGE_RE.match(core)
        if m and (m.group(1) is None or m.group(1) in EDGE_SPACING):
            j = m.end()
            if m.group(1) in LAYOUT_ARGS:
                arg, j = read_arg(core, j)
                if arg is None:
                    break
            core = core[j:].strip()
        else:
            m = re.search(r"(?:\\([A-Za-z@]+)\*?|\\[,;:!> ]|~)\s*$", core)
            if m and (m.group(1) is None or m.group(1) in EDGE_SPACING) and (m.group(1) or not core[:m.start()].endswith("\\")):
                core = core[:m.start()].strip()
        if core.startswith("{") and core.endswith("}"):
            arg, j = read_arg(core, 0)
            if arg is not None and j == len(core):
                core = arg.strip()
        if core == before:
            break
    return core


def convert_latex(value: str, kind: str, ctx: Context, key: str, source: str) -> tuple[str, list[str]]:
    """Standard LaTeX for a raw node, walked as the final walk will: (xml, problems). It must read
    without raw parts and keep every word and token of the node's source."""
    try:
        ast = parse_latex("\\documentclass{article}\\begin{document}\n" + value + "\n\\end{document}")
    except RuntimeError as error:
        return "", [f"{key}: pandoc could not read the LaTeX: {error}"]
    sub_result = WalkResult()
    w = Walker(ctx, sub_result, id_prefix=f"raw{key[:6]}-")
    # the final walk gives the node's \label's to what encloses it (jats_walk._raw): stand in for it
    w.container = [{"type": "raw", "id": "", "labels": []}]
    xml = w.blocks(ast["blocks"]) if kind == "block" else " ".join(
        w.inlines(b["c"]) for b in ast["blocks"] if b.get("t") in ("Para", "Plain"))
    if sub_result.raw:
        return "", [f"{key}: pandoc still cannot read part of the LaTeX: {sub_result.raw[0]['text'][:120]!r}"]
    problems = [f"{key}: {p}" for p in sub_result.problems if "label" in p]  # a \label it cannot place
    lost_tokens = token_set(source) - set(sub_result.used_tokens)
    if lost_tokens:
        problems.append(f"{key}: formula/citation tokens lost: {sorted(lost_tokens)}")
    for p in decision_problems(source, xml, "xml"):
        problems.append(f"{key}: {p}")
    return xml, problems


def rule_decision(node: dict, ctx: Context) -> dict | None:
    """A decision without the model, or None: pure layout is dropped, a box around text keeps the
    text, and a node that is only wrapped in spacing/a brace group is read by pandoc without them."""
    text = node["text"]
    for candidate in dict.fromkeys([text.strip(), strip_edges(text)]):
        if not candidate or layout_only(candidate):
            return {"action": "drop", "value": "", "reason": "layout only", "source": text, "by": "rule"}
        if box_content(candidate) is not None:
            return {"action": "xml", "value": esc(box_content(candidate)),
                    "reason": "box or letter-spacing around text is layout: its content kept",
                    "source": text, "by": "rule"}
        if candidate != text.strip():
            xml, problems = convert_latex(candidate, node["kind"], ctx, node["key"], text)
            if not problems and not repeated_tokens(text, candidate):
                return {"action": "latex", "value": candidate, "xml": xml, "by": "rule", "source": text,
                        "reason": "spacing/brace group around readable LaTeX: read without them"}
    return None


GRAPHIC_CMD = re.compile(r"\\(includegraphics|includesvg|includepdf)(?![A-Za-z])")
BOX_CMD = re.compile(r"\\(makebox|mbox|raisebox|framebox|fbox|textls)\*?(?![A-Za-z])\s*")


def box_content(text: str) -> str | None:
    """\\makebox[0pt][l]{TOKEN}, \\makebox[0pt][r]{\\raisebox{0.05em}{TOKEN}}, \\mbox{text},
    \\textls[200]{SPACED WORDS}: a box or letter-spacing wrapper around plain text or formula
    tokens is layout; its content is what the reader sees. None if the content holds any other
    command (that stays a model decision). 1910.10683: 53 such nodes in its tables were left
    undecided after the model's replies were rejected."""
    inner = text.strip()
    for _ in range(4):
        m = BOX_CMD.match(inner)
        if not m:
            break
        i = m.end()
        if m.group(1) == "raisebox":
            lift, i = read_arg(inner, i)
            if lift is None:
                return None
        for _ in range(2):  # [width][pos] / [height][depth]
            opt, j = read_arg(inner, i, optional=True)
            if opt is None:
                break
            i = j
        arg, j = read_arg(inner, i)
        if arg is None or inner[j:].strip():
            return None
        inner = arg.strip()
    else:
        return None
    if inner == text.strip() or re.search(r"[\\{}$&%#^_~]", inner):
        return None
    return inner


class RawDecision(BaseModel):
    key: str
    action: Literal["drop", "text", "latex", "xml"]
    value: str = Field(default="", description="the text, LaTeX or JATS fragment; empty for drop")
    reason: str = ""


class RawReply(BaseModel):
    decisions: list[RawDecision]


def token_set(text: str) -> set[str]:
    return {m.group(0) for m in TOKEN_RE.finditer(text)}


def content_words(text: str):
    """Words a reader sees, tokens excluded (they are checked separately)."""
    # XJATSRSnnX (a \multirow marker) is no word either
    return tex_words(re.sub(r"XJATSRS\d{2}X", " ", TOKEN_RE.sub(" ", text)))




# FIX-14d: words a reader actually sees (layout args / glue / options stripped).
_MULTICOLUMN_RE = re.compile(
    r"\\(?:multicolumn|multirow)\s*\{[^{}]*\}\s*\{[^{}]*\}\s*\{((?:[^{}]|\{[^{}]*\})*)\}"
)
_GLUE_RE = re.compile(
    r"\\(?:hskip|vskip|hspace\*?|vspace\*?|kern|mkern|mskip)\s*"
    r"(?:\{[^{}]*\}|"
    r"-?[\d.]+\s*(?:em|ex|pt|in|cm|mm|mu|sp)?"
    r"(?:\s*(?:plus|minus)\s*-?[\d.]+\s*(?:em|ex|pt|in|cm|mm|mu|sp)?)*)?"
)
_WRAP_OPTS_RE = re.compile(
    r"\\begin\s*\{(?:wrapfigure|wraptable)\}\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}\s*\{[^{}]*\}"
)
_INCLUDEGRAPHICS_OPTS_RE = re.compile(
    r"\\includegraphics\*?\s*\[[^\]]*\]"
)
_TABULAR_OPTS_RE = re.compile(
    r"\\begin\s*\{tabular\*?\}\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}"
)
_RESIZEBOX_DIMS_RE = re.compile(
    r"\\resizebox\*?\s*\{[^{}]*\}\s*\{[^{}]*\}"
)
# Label-word allowlist for symmetric bag extras (algorithmic + float labels).
LABEL_WORDS = {
    "for", "do", "repeat", "until", "return", "if", "then", "else", "end",
    "while", "procedure", "function", "require", "ensure", "input", "output",
    "figure", "fig", "table", "tab", "algorithm", "alg", "listing", "scheme",
    "and", "or", "to", "of", "in", "by", "step",
    # generated float/section headings the model may insert when rewriting
    "acknowledgments", "acknowledgements", "acknowledgment", "acknowledgement",
    "abstract", "references", "appendix", "appendices",
}
# Single control sequence (optional empty braces): abbrev / Greek → unicode expansions.
_SINGLE_CS_RE = re.compile(r"^\\[A-Za-z]+(?:\s*\{\s*\})?$")


def printed_words(text: str):
    """Content words after stripping layout arguments (FIX-14d need_words)."""
    t = TOKEN_RE.sub(" ", text or "")
    t = re.sub(r"XJATSRS\d{2}X", " ", t)
    t = _MULTICOLUMN_RE.sub(r"\1", t)
    t = _GLUE_RE.sub(" ", t)
    t = _WRAP_OPTS_RE.sub(r"\\begin{wrapfigure}", t)
    t = _INCLUDEGRAPHICS_OPTS_RE.sub(r"\\includegraphics", t)
    t = _TABULAR_OPTS_RE.sub(r"\\begin{tabular}", t)
    t = _RESIZEBOX_DIMS_RE.sub(r"\\resizebox", t)
    # bare wrapfigure placement letter left as a single-letter arg: drop lone "r"/"l" after begin
    return tex_words(t)


def _order_seq(text: str) -> list[str]:
    return [w.casefold() for w in re.findall(r"[^\W_]+", text or "", flags=re.UNICODE)]


def _segment_parts(source: str, value: str) -> tuple[str, str, str, str]:
    """Split source/value into caption-ish prefix and the rest (segment-aware order)."""
    # Heuristic: caption is the first <caption>...</caption> or \caption{...}
    cap_src = ""
    rest_src = source or ""
    m = re.search(r"\\caption\s*(?:\[[^\]]*\])?\s*\{((?:[^{}]|\{[^{}]*\})*)\}", source or "")
    if m:
        cap_src = m.group(1)
        rest_src = (source or "")[:m.start()] + (source or "")[m.end():]
    cap_val = ""
    rest_val = value or ""
    m = re.search(r"<caption\b[^>]*>(.*?)</caption>", value or "", re.I | re.S)
    if m:
        cap_val = re.sub(r"<[^>]+>", " ", m.group(1))
        rest_val = (value or "")[:m.start()] + (value or "")[m.end():]
    return cap_src, rest_src, cap_val, rest_val



# Formula/MathML content is the expansion of XJATS* tokens already counted via
# token_set; strip it before prose word-bag compares so expansions are not "extras".
_MATH_BLOCK_RE = re.compile(
    r"<(?:inline-formula|disp-formula|tex-math|mml:math|math)\b[^>]*>.*?</(?:inline-formula|disp-formula|tex-math|mml:math|math)>",
    re.I | re.S,
)


def _prose_from_xml(val: str) -> str:
    """XML value with formula/MathML bodies removed, tags stripped, tokens blanked."""
    t = _MATH_BLOCK_RE.sub(" ", val or "")
    t = TOKEN_RE.sub(" ", t)
    return re.sub(r"<[^>]+>", " ", t)


def _nfkc_bag(bag):
    """Casefold + NFKC so math-alnum / Greek glyph variants compare equal."""
    from collections import Counter
    import unicodedata
    out = Counter()
    for w, n in bag.items():
        out[unicodedata.normalize("NFKC", w).casefold()] += n
    return out


def _got_words(val: str, act: str):
    """Reader-visible words of a reply, action-aware (FIX-14d symmetric bag)."""
    if act == "text":
        return words(TOKEN_RE.sub(" ", val))
    if act == "latex":
        # Compare latex→latex with the same printed-word extractor as need_words.
        return printed_words(val)
    # xml: latex kept inside <preformat> uses printed_words; else prose minus formulas.
    m = re.search(r"<preformat\b[^>]*>(.*?)</preformat>", val or "", re.I | re.S)
    if m and "\\" in m.group(1):
        return printed_words(m.group(1))
    plain = _prose_from_xml(val)
    plain = re.sub(r"&(?:gt|lt|amp|quot|apos);", " ", plain)
    return words(plain)


def decision_problems(source: str, value: str, action: str | None = None) -> list[str]:
    """FIX-14d gates on one cached/model raw decision. Non-empty = reject/quarantine."""
    problems: list[str] = []
    src = source or ""
    val = value or ""
    act = (action or "xml").lower()
    if act == "drop":
        need = printed_words(src)
        need_tokens = token_set(src)
        if need or need_tokens:
            problems.append("cannot drop a node that prints words or formulas")
        return problems
    # display:none / visibility:hidden
    if re.search(r"""style\s*=\s*['"][^'"]*(?:display\s*:\s*none|visibility\s*:\s*hidden)""", val, re.I):
        problems.append("hidden markup (display:none/visibility:hidden) is not allowed")
    if re.search(r"<(?:hidden|template)\b", val, re.I):
        problems.append("hidden element is not allowed")
    # word bags (formula/MathML expansions of tokens are not prose extras)
    need = _nfkc_bag(printed_words(src))
    got = _nfkc_bag(_got_words(val, act))
    lost = need - got
    if lost:
        problems.append(f"words lost: {sorted(lost.elements())[:20]}")
    extra = got - need
    for w in list(extra):
        if w in LABEL_WORDS:
            del extra[w]
    # HTML entity artefacts (&gt; → gt) are not reader words
    for w in ("gt", "lt", "amp", "quot", "apos"):
        if w in extra:
            del extra[w]
    # Single control-seq source (\eg, \Phi{}): allow abbrev / glyph expansions
    if extra and _SINGLE_CS_RE.match(src.strip()):
        extra.clear()
    if extra:
        problems.append(f"extra words not in source/label-allowlist: {sorted(extra.elements())[:20]}")
    # segment-aware order: only for longer runs (>4 content words).
    # Skip when the reply is latex preserved in <preformat> (tikz etc.): path
    # option order is not reader order and bag check already covers content.
    preformat_latex = bool(
        re.fullmatch(r"\s*<preformat\b[^>]*>.*</preformat>\s*", val or "", re.I | re.S)
    ) and ("\\" in (val or ""))
    if sum(need.values()) > 4 and act in ("text", "xml", "latex") and not preformat_latex:
        cap_s, rest_s, cap_v, rest_v = _segment_parts(src, val if act != "latex" else val)
        for label, s_part, v_part in (("caption", cap_s, cap_v), ("body", rest_s, rest_v if act != "latex" else rest_s)):
            if not s_part.strip():
                continue
            if label == "body" and act == "latex":
                continue  # order of latex rewrite checked loosely via bag only
            s_seq = [w for w in _order_seq(tex_text(s_part) if "\\" in s_part else s_part) if w not in LABEL_WORDS]
            v_for_order = _prose_from_xml(v_part) if act == "xml" and "<" in (v_part or "") else v_part
            v_seq = [w for w in _order_seq(v_for_order) if w not in LABEL_WORDS]
            # source deletions only: v_seq should be s_seq with some deletions, same relative order
            if not s_seq or not v_seq:
                continue
            it = iter(s_seq)
            if not all(any(sw == vw for sw in it) for vw in v_seq if vw in set(s_seq)):
                # stricter: check that common words keep order
                common = [w for w in s_seq if w in set(v_seq)]
                got_common = [w for w in v_seq if w in set(s_seq)]
                # collapse duplicates for comparison of first-occurrence order
                def firsts(seq):
                    seen, out = set(), []
                    for w in seq:
                        if w not in seen:
                            seen.add(w); out.append(w)
                    return out
                if firsts(common) != firsts(got_common) and len(common) >= 3:
                    problems.append(f"{label} word order changed")
    extra_tok = repeated_tokens(src, val)
    if extra_tok:
        problems.append(f"tokens written more often than in the LaTeX: {extra_tok}")
    return problems


# CHK-09 / N-03 leak regex (tight; no bare @ for emails).
LEAK_RX = re.compile(
    r"xdefthefnmark|@thefnmark|protected@xdef|(?<![A-Za-z])footnotemark(?![A-Za-z])|makeatletter"
)


class CodeError(RuntimeError):
    """Deterministic body pre-check failure (N-03); never sent to the model."""


def n03_precheck(nodes: list[dict]) -> None:
    """Raise CodeError when a raw node is a split @-internal or leak context (N-03)."""
    for r in nodes:
        text = (r.get("text") or "").strip()
        before = r.get("before") or ""
        after = r.get("after") or ""
        # bare control word whose AFTER begins with @
        if re.fullmatch(r"\\[A-Za-z]+", text) and after.lstrip().startswith("@"):
            raise CodeError(
                f"N-03: raw node {r.get('key')} is a split TeX internal "
                f"({text!r} + AFTER starts with @); code error, not a model drop"
            )
        if LEAK_RX.search(before) or LEAK_RX.search(after) or LEAK_RX.search(text):
            raise CodeError(
                f"N-03: raw node {r.get('key')} has TeX-internal leak context; "
                f"quarantine (FIX-02/CHK-09)"
            )


def paid_regate_allowed() -> bool:
    """Paid FIX-14d re-ask of undecided raw nodes: open by default.

    Needs config `body_raw_regate_paid` (default true) and both run caps set
    (budget.max_usd_per_paper_run, budget.max_usd_run). Spend stays bounded by those caps and by
    max_usd_per_paper. Close it with `"body_raw_regate_paid": false` or --no-model.
    `--approve-paid-regate` and LATEX_JATS_APPROVE_PAID_REGATE were the old second key; they are
    accepted and ignored."""
    from src.config import CONFIG
    cfg_ok = bool(CONFIG.get("body_raw_regate_paid", True))
    from src import ledger
    caps_ok = ledger.run_cap_usd() is not None and ledger.paper_run_cap_usd() is not None
    return cfg_ok and caps_ok


def image_map(pid: str) -> dict[str, str]:
    sources = read_json(stage_dir(pid, "sources", create=False) / "sources.json")
    assets = sources.get("assets", [])
    out = {}
    for a in assets:
        p = Path(a)
        for key in (a, str(p.with_suffix("")), p.name, p.stem):
            out.setdefault(key, a)
    return out



def image_alt_flags(tex: str) -> dict[str, bool]:
    """Targets whose source \\includegraphics has alt= or a nearby \\svgdesc (N-15)."""
    flags: dict[str, bool] = {}
    from pathlib import Path as _P
    from src.texutil import read_arg

    def mark(target: str) -> None:
        target = (target or "").strip()
        if not target:
            return
        flags[target] = True
        flags[_P(target).name] = True
        flags[_P(target).stem] = True

    for m in re.finditer(r"\\includegraphics\*?\s*(?:\[([^\]]*)\])?\s*\{([^{}]+)\}", tex):
        opts, target = m.group(1) or "", m.group(2)
        if re.search(r"(?:^|,)\s*alt\s*=", opts):
            mark(target)
    for m in re.finditer(r"\\svgdesc\s*\{", tex):
        # next graphic within a short window after this svgdesc
        window = tex[m.start(): m.start() + 1200]
        nxt = re.search(r"\\(?:includegraphics|includesvg)\*?\s*(?:\[[^\]]*\])?\s*\{([^{}]+)\}", window)
        if nxt:
            mark(nxt.group(1))
    return flags



def walk_all(pid: str, ctx: Context) -> tuple[dict, WalkResult, list[str]]:
    norm = stage_dir(pid, "normalize", create=False)
    result = WalkResult()
    warnings = []
    pieces = {}
    source = (norm / "body.tex").read_text(encoding="utf-8")
    if not ctx.label_in_table:
        ctx.label_in_table = label_scopes(source)  # which \label's name a table (LaTeX scope)
    # N-10: walk front fragments before body so shared main_labels run abstract→body
    for name in ("title", "subtitle", "abstract"):
        path = norm / f"front_{name}.tex"
        if not path.exists():
            pieces[name] = ""
            continue
        sub = Walker(ctx, result, id_prefix=f"{name}-")
        sub.container.append({"type": "front", "id": name, "labels": []})
        ast = parse_latex(path.read_text(encoding="utf-8"))
        warnings += ast["_warnings"]
        if name == "abstract":
            pieces[name] = sub.blocks(ast["blocks"])
        else:
            pieces[name] = " ".join(sub.inlines(b["c"]) for b in ast["blocks"] if b.get("t") in ("Para", "Plain")).strip()
    walker = Walker(ctx, result)
    ast = parse_latex(table_panels(source))   # a table float with subtables, written so pandoc reads the panels
    warnings += ast["_warnings"]
    pieces["body"] = walker.body(ast["blocks"])
    return pieces, result, warnings


def check_fragment(value: str, block: bool) -> list[str]:
    if re.search(r"""style\s*=\s*['"][^'"]*(?:display\s*:\s*none|visibility\s*:\s*hidden)""", value or "", re.I):
        return ["hidden markup (display:none/visibility:hidden) is not allowed"]
    if re.search(r"<(?:hidden|template)\b", value or "", re.I):
        return ["hidden element is not allowed"]
    try:
        root = etree.fromstring(f"<wrap xmlns:xlink=\"http://www.w3.org/1999/xlink\" xmlns:mml=\"http://www.w3.org/1998/Math/MathML\">{value}</wrap>")
    except etree.XMLSyntaxError as error:
        return [f"not well-formed XML: {error}"]
    allowed = ALLOWED_BLOCK if block else ALLOWED_INLINE
    bad = sorted({etree.QName(e).localname for e in root.iter() if isinstance(e.tag, str) and e is not root
                  and etree.QName(e).namespace is None and etree.QName(e).localname not in allowed})
    return [f"elements not allowed here: {', '.join(bad)}"] if bad else []


_LONE_MARK = re.compile(r'<p>\s*((?:<xref ref-type="fn" rid="[^"]*">[^<]*</xref>\s*)+)</p>')
_SCAN = re.compile(r"<(/?)(caption|fn|table-wrap|table-wrap-group|fig|fig-group|boxed-text|list|abstract|app|ref-list)\b[^>]*?(/?)>|<p(?=[\s>])[^>]*>")


def attach_lone_footnote_marks(xml: str) -> str:
    """A paragraph that holds nothing but a footnote mark becomes a lone number in the text.

    Source: a \\footnotetext with no \\footnotemark (2106.09685v2: after the abstract) leaves a
    note whose mark is printed nowhere. The note and its <xref> stay, but the mark moves to the
    start of the next ordinary paragraph (not one inside a caption, a note, a list or a table),
    so no <p> is empty. With no such paragraph the lone mark stays where it is."""
    out, pos = [], 0
    for m in list(_LONE_MARK.finditer(xml)):
        if m.start() < pos:
            continue
        depth, target = 0, None
        for t in _SCAN.finditer(xml, m.end()):
            if t.group(2):
                if t.group(3):
                    continue  # self-closing
                depth += -1 if t.group(1) else 1
                depth = max(depth, 0)
            elif depth == 0:
                target = t
                break
        if target is None:
            continue
        marks = m.group(1).strip()
        out.append(xml[pos:m.start()] + xml[m.end():target.end()] + marks)
        pos = target.end()
    out.append(xml[pos:])
    return "".join(out)


def macro_note_lines(text: str, notes: dict[str, str], limit: int = 4) -> str:
    """One line per author macro the node uses and the digest described ("MACRO \\fix: Places a FIX margin note"):
    a hint for the reader of the node, from digest macro_table[].meaning (src/digest_forms.macro_meanings). The
    node's own LaTeX stays the evidence; "" when the node uses none of them."""
    lines = []
    for name, meaning in (notes or {}).items():
        if re.search(r"\\" + re.escape(name) + r"(?![A-Za-z@])", text or ""):
            lines.append(f"MACRO \\{name} (digest's note, a hint only): {meaning}\n")
            if len(lines) >= limit:
                break
    return "".join(lines)


def decide_raw(pid: str, raw: list[dict], ctx: Context, model: str, thinking: str) -> dict:
    from src.config import workers_for
    from src.llm import ModelFailed, ask
    from src.parallel import ordered_map

    decisions = {}
    batches = [raw[i:i + BATCH] for i in range(0, len(raw), BATCH)]
    def one(job):
        n, batch = job
        by_key = {r["key"]: r for r in batch}
        converted: dict[str, str] = {}  # this batch only: threads never share it

        def check(reply: RawReply, by_key=by_key) -> list[str]:
            problems = []
            seen = {d.key for d in reply.decisions}
            for k in by_key:
                if k not in seen:
                    problems.append(f"node {k} not answered")
            converted.clear()
            for d in reply.decisions:
                node = by_key.get(d.key)
                if not node:
                    problems.append(f"unknown node {d.key}")
                    continue
                need_tokens = token_set(node["text"])
                # \label / \ref tokens are never optional: a lost one breaks a link
                link_tokens = {t for t in need_tokens if t.startswith(("XJATSLABEL", "XJATSREF"))}
                if link_tokens - token_set(d.value):
                    problems.append(f"{d.key}: \\label/\\ref tokens dropped: {sorted(link_tokens - token_set(d.value))}; "
                                    "keep every XJATSLABEL/XJATSREF token exactly where it was")
                if d.action == "text" and any(t.startswith("XJATSLABEL") for t in need_tokens):
                    problems.append(f"{d.key}: the node holds a \\label, so it must stay a numbered environment; "
                                    "answer with action latex (a standard environment such as \\begin{theorem}) or xml, not text")
                if d.action == "drop":
                    if GRAPHIC_CMD.search(node["text"]):
                        problems.append(f"{d.key}: cannot drop a node that holds an image (\\includegraphics); "
                                        "answer xml with a <graphic xlink:href=...> or latex keeping the \\includegraphics")
                # FIX-14d printed-word / bag / order / hidden; also covers drop need_words
                for p in decision_problems(node["text"], d.value, d.action):
                    problems.append(f"{d.key}: {p}")
                if d.action == "drop":
                    continue
                if d.action == "latex":
                    xml, more = convert_latex(d.value, node["kind"], ctx, d.key, node["text"])
                    problems += more
                    if xml and not more:
                        converted[d.key] = xml
                    continue
                if d.action == "xml":
                    problems += [f"{d.key}: {p}" for p in check_fragment(d.value, node["kind"] == "block")]
                if need_tokens - token_set(d.value):
                    problems.append(f"{d.key}: keep the tokens {sorted(need_tokens - token_set(d.value))} in the value")
            return problems

        payload = "Raw LaTeX nodes pandoc could not read (key, block/inline, LaTeX, surrounding text):\n\n" + "\n\n".join(
            f"[{r['key']}] {r['kind']}\nLATEX: {r['text']}\n"
            + macro_note_lines(r["text"], getattr(ctx, "macro_notes", None))
            + f"BEFORE: …{r.get('before', '')}\nAFTER: {r.get('after', '')}…"
            for r in batch
        )
        try:
            reply = ask(pid, item=f"raw_{n:02d}", step=STEP, prompt_stage="body_raw", payload=payload,
                        schema=RawReply, check=check, model=model, thinking=thinking)
        except ModelFailed as error:
            print(f"  raw_{n:02d}: FAILED {error}")
            return {}
        out = {}
        for d in reply.decisions:
            entry = {"action": d.action, "value": d.value, "reason": d.reason, "source": by_key[d.key]["text"], "by": "model"}
            if d.action == "latex":
                entry["xml"] = converted.get(d.key, "")
            out[d.key] = entry
        return out

    # batches in parallel; merged in batch order, so the result equals a sequential run
    for part in ordered_map(one, list(enumerate(batches, start=1)), workers=workers_for("body")):
        decisions.update(part)
    return decisions


def add_context(raw: list[dict], pieces: dict) -> None:
    joined = "".join(pieces.values())
    plain = re.sub(r"<[^>]+>", "", joined)
    for r in raw:
        mark = RAW_MARK.format(r["key"])
        i = plain.find(mark)
        if i >= 0:
            r["before"] = re.sub(r"\x00RAW:\w+\x00", "", plain[max(0, i - 160):i])
            r["after"] = re.sub(r"\x00RAW:\w+\x00", "", plain[i + len(mark):i + len(mark) + 160])


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    parser.add_argument("--update", action="store_true", help="ask again about raw nodes already decided")
    parser.add_argument("--no-model", action="store_true", help="leave undecided raw nodes as markers")
    parser.add_argument("--approve-paid-regate", action="store_true",
                        help="no longer needed, accepted so old commands work (the paid re-ask is open by "
                             "default; close it with body_raw_regate_paid=false in config.json or --no-model)")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking-level", default=DEFAULT_THINKING, choices=THINKING_LEVELS)
    args = parser.parse_args()
    digest = digest_forms.register_for_paper(args.paper_id)  # texutil: the document's own code environments are verbatim
    if args.approve_paid_regate:
        print("  note: --approve-paid-regate is no longer needed (the paid re-ask is open by default; "
              "close it with body_raw_regate_paid=false in config.json, or use --no-model)")
    pid = args.paper_id

    norm = stage_dir(pid, "normalize", create=False)
    tokens = read_json(need(norm / "tokens.json", "normalize"))
    formulas = read_json(need(stage_dir(pid, "formulas", create=False) / "formulas.json", "formulas"))
    refs_data = read_json(need(stage_dir(pid, "references", create=False) / "references.json", "references"))
    refs = refs_data["refs"]
    from src.citestyle import CiteStyle, detect as detect_cite_style
    if refs_data.get("cite_style"):
        cite_style = CiteStyle.from_dict(refs_data["cite_style"])
    else:
        # Match normalize: detect from flat rather than numeric default (breaks authoryear \citet).
        flat_path = stage_dir(pid, "sources", create=False) / "main_flat.tex"
        files_dir = stage_dir(pid, "sources", create=False) / "files"
        flat = flat_path.read_text(encoding="utf-8") if flat_path.exists() else ""
        cite_style = detect_cite_style(flat, files_dir if files_dir.is_dir() else None)
        refs_data["cite_style"] = cite_style.to_dict()
        write_json(stage_dir(pid, "references", create=False) / "references.json", refs_data)
    out = stage_dir(pid, "body")
    cache_path = out / "raw_decisions.json"
    cache = {} if args.update or not cache_path.exists() else read_json(cache_path)
    cache = recheck_cache(cache)

    norm_tex = ""
    try:
        norm_tex = (stage_dir(pid, "normalize", create=False) / "body.tex").read_text(encoding="utf-8")
        for name in ("front_title.tex", "front_abstract.tex", "front_subtitle.tex"):
            p = stage_dir(pid, "normalize", create=False) / name
            if p.exists():
                norm_tex += "\n" + p.read_text(encoding="utf-8")
    except Exception as error:  # alt-text flags then come from no source: say so
        print(f"  warning: could not read the normalized LaTeX for image alt flags: {error}")
    # N-10 document footnote labels (walker pops; assemble reads title_labels for \thanks)
    fn_title, fn_main, fn_warn = [], [], []
    try:
        flat_path = stage_dir(pid, "sources", create=False) / "main_flat.tex"
        if flat_path.exists():
            plan = footnote_label_plan(flat_path.read_text(encoding="utf-8"))
            # Walker only sees footnotes that survived into normalize fragments.
            # Align queues with fragment order: title/subtitle Notes use title_labels;
            # abstract+body Notes share main_labels. Truncate to fragment footnote counts
            # so dead/held source footnotes do not shift printed labels.
            def _nfc(tex: str) -> int:
                return len(re.findall(r"\\footnote(?:text)?(?![A-Za-z])", tex))
            n_title = 0
            for _name in ("front_title.tex", "front_subtitle.tex"):
                _fp = stage_dir(pid, "normalize", create=False) / _name
                if _fp.exists():
                    n_title += _nfc(_fp.read_text(encoding="utf-8"))
            n_main = 0
            for _name in ("front_abstract.tex", "body.tex"):
                _fp = stage_dir(pid, "normalize", create=False) / _name
                if _fp.exists():
                    n_main += _nfc(_fp.read_text(encoding="utf-8"))
            fn_title = list(plan.title_labels[: max(n_title, 0)])
            # If title fragment has a footnote but plan.title_labels is empty (\footnote
            # outside \title brace detection), fall back to fnsymbol/arabic from uses flag.
            if n_title and not fn_title and plan.uses_fnsymbol:
                from src.float_counters import _format_fn
                fn_title = [_format_fn(i, "fnsymbol") for i in range(1, n_title + 1)]
            elif n_title and not fn_title:
                fn_title = [str(i) for i in range(1, n_title + 1)]
            fn_main = list(plan.main_labels[:n_main] if n_main else plan.main_labels)
            fn_warn = list(plan.warnings)
            # expose full plan for assemble via a side json? store on a module-level is bad.
            # Write plan next to body output later; for now stash on ctx after construction.
    except Exception as e:
        fn_warn = [f"N-10: footnote plan failed: {e}"]
    for w in fn_warn:  # labels then fall back to 1, 2, 3 in the walker: never silently
        print(f"  warning: {w}")

    ctx = Context(tokens=tokens, formulas=formulas,
                  ref_ids={r["key"]: {"id": r["id"], "label": r["label"], "num": r.get("num") or str(n),
                                      "author_label": r.get("author_label", ""), "year_label": r.get("year_label", ""),
                                      "full_author_label": r.get("full_author_label", "")}
                           for n, r in enumerate(refs, start=1)},
                  raw_decisions=dict(cache), image_names=image_map(pid),
                  image_has_alt=image_alt_flags(norm_tex),
                  converted=read_json(stage_dir(pid, "sources", create=False) / "sources.json").get("converted_figures", {}),
                  theorems={t["env"]: t for t in read_json(need(stage_dir(pid, "latex_digest", create=False) / "latex_digest.json",
                                                                "latex_digest")).get("theorems", [])},
                  macro_notes=digest_forms.macro_meanings(digest or {}),
                  cite_style=cite_style,
                  fn_title_labels=list(fn_title),
                  fn_main_labels=list(fn_main),
                  fn_label_warnings=list(fn_warn),
                  autoref_names=autoref_names(_flat_source(pid)),
                  cref_names=cleveref_names(_flat_source(pid)),
                  subfig_style=subfloat_style(_flat_source(pid)),
                  subfig_continue=subfloat_continues(_flat_source(pid)),
                  subtab_style=subfloat_style(_flat_source(pid), "table"),
                  subtab_continue=subfloat_continues(_flat_source(pid), "table"))

    fn_title_master, fn_main_master = list(fn_title), list(fn_main)
    ctx.fn_title_labels = list(fn_title_master)
    ctx.fn_main_labels = list(fn_main_master)
    pieces, result, warnings = walk_all(pid, ctx)
    raw_keys = sorted({r["key"] for r in result.raw})  # every raw node of this input (status: obsolete calls)
    undecided = []
    for marker in ("paid_lock_quarantine.json", "n03_quarantine.json"):
        (out / marker).unlink(missing_ok=True)  # this run's own markers: an earlier run's must not outlive it
    for r in result.raw:
        if r["key"] in ctx.raw_decisions:
            continue
        decision = rule_decision(r, ctx)
        if decision is not None:
            ctx.raw_decisions[r["key"]] = decision
        elif r["key"] not in {u["key"] for u in undecided}:
            undecided.append(r)
    if undecided:
        add_context(undecided, pieces)
        try:
            n03_precheck(undecided)
        except CodeError as err:
            print(f"  QUARANTINE (N-03): {err}")
            write_json(out / "n03_quarantine.json", {"error": str(err),
                                                     "keys": [r["key"] for r in undecided]})
            args.no_model = True  # never send leak/split nodes to the model
    if undecided and args.no_model:
        print(f"  {len(undecided)} raw node(s) left undecided (--no-model)")
    elif undecided:
        # Paid re-ask (FIX-14d): open by default; closed by config or missing run caps: no call.
        if not paid_regate_allowed():
            print(f"  {len(undecided)} raw node(s) quarantined (paid re-ask closed: "
                  f"set body_raw_regate_paid to true and keep budget.max_usd_per_paper_run + max_usd_run)")
            write_json(out / "paid_lock_quarantine.json", {
                "keys": [r["key"] for r in undecided],
                "reason": "paid lock closed",
            })
        else:
            from src.llm import Degenerate  # noqa: PLC0415
            print(f"  {len(undecided)} raw node(s) need a decision: asking the model")
            try:
                ctx.raw_decisions.update(decide_raw(pid, undecided, ctx, args.model, args.thinking_level))
            except Degenerate as error:
                print(f"FAILED: reply degenerated twice in {error.section}.{error.field} (call {error.call_id})", file=sys.stderr)
                return 1
    write_json(cache_path, ctx.raw_decisions)

    # second, final walk
    ctx.fn_title_labels = list(fn_title_master)
    ctx.fn_main_labels = list(fn_main_master)
    pieces, result, warnings = walk_all(pid, ctx)
    problems = list(result.problems)
    for name in pieces:
        pieces[name] = resolve_refs(pieces[name], result.labels, problems)
    pieces["body"] = attach_lone_footnote_marks(pieces["body"])
    back = {"ack": [resolve_refs(x, result.labels, problems) for x in result.back_ack],
            "app": [resolve_refs(x, result.labels, problems) for x in result.back_app],
            "sec": [resolve_refs(x, result.labels, problems) for x in result.back_sec],
            "footnotes": [resolve_refs(x, result.labels, problems) for x in result.footnotes]}
    left_raw = [r for r in result.raw]
    raw_text = {r["key"]: r["text"] for r in result.raw}

    def finish(xml: str) -> str:
        """Undecided raw LaTeX stays visible (marked), and no internal marker may survive."""
        xml = re.sub(r"\x00RAW:(\w+)\x00",
                     lambda m: "<named-content content-type=\"unconverted-latex\">"
                               + esc(raw_text.get(m.group(1), m.group(1))) + "</named-content>", xml)
        if "\x00" in xml:
            problems.append(f"internal marker left in the output: {xml[xml.index(chr(0)):][:80]!r}")
            xml = xml.replace("\x00", "")
        return xml

    for name, xml in list(pieces.items()):
        pieces[name] = finish(xml)
    back = {k: [finish(x) for x in v] for k, v in back.items()}
    write_text(out / "body.xml", pretty_fragment(f"<body>{pieces.pop('body')}</body>"))  # indented for people; text unchanged
    write_json(out / "front_parts.json", pieces)
    write_json(out / "back_parts.json", back)
    write_json(out / "walk_report.json", {
        "problems": problems,
        "unresolved_raw": left_raw,
        "raw_keys": raw_keys,
        "unknown_cites": sorted(set(result.unknown_cites)),
        "labels": result.labels,
        "used_tokens": sorted(result.used_tokens),
        "dropped_layout": result.dropped_layout,
        "pandoc_warnings": warnings,
    })
    unused = sorted(set(tokens) - result.used_tokens)
    print(f"{'OK' if not (problems or left_raw or unused) else 'DONE WITH ISSUES'}: "
          f"{len(result.used_tokens)}/{len(tokens)} tokens placed, {len(result.footnotes)} footnotes, "
          f"{len(result.dropped_layout)} layout nodes dropped, {len(left_raw)} raw left, "
          f"{len(problems)} problems -> {rel(out)}")
    for p in problems[:10]:
        print(f"  problem: {p}")
    if unused:
        print(f"  tokens never placed: {', '.join(unused[:20])}")
    return 1 if (left_raw and not args.no_model) else 0


if __name__ == "__main__":
    sys.exit(main())
