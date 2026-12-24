#!/usr/bin/env python3
"""Number the figures and turn hand-typed references into links.

Many arXiv authors type "(1.3)", "Fig. 5.1" or "[10, §16.1]" instead of using
\\ref and \\cite. This stage finds those in the text and links them:

* equation mentions "(1.3)" -> <xref ref-type="disp-formula"> when exactly one
  formula carries that number in the same top-level section (or in the paper);
* figure mentions "Fig. 5.1", "Figures 5.2 and 5.3" -> <xref ref-type="fig">;
* bracketed numbers "[10]", "[10, §16.1]" -> <xref ref-type="bibr"> to entry 10.

The model is used for two things only:
1. the printed number of each figure (LaTeX counters restyled and reset by
   hand cannot be computed reliably), checked for completeness and uniqueness;
2. equation mentions that could point to more than one formula, or that sit
   next to a citation ("relation (9.2) from [3]" means the cited work), where
   it picks the target or says the mention is not a link.

Output: 10_links/body.xml, front_parts.json, back_parts.json, links.json
"""

from __future__ import annotations

import argparse
import copy
import hashlib
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lxml import etree  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from src.common import rel, DEFAULT_MODEL, PROJECT_ROOT, THINKING_LEVELS, need, read_json, stage_dir, write_json, write_text  # noqa: E402
from src import digest_forms  # noqa: E402
from src import style as style_registry  # noqa: E402  (the words the paper prints: \figurename, \tablename)

from src.config import thinking_for  # noqa: E402
from src.float_counters import (Counters, align_custom_captions, custom_float_plan, match_caption, source_counters,  # noqa: E402
                                thefloat_plan, thefloat_plans, xml_order)
from src.xmlpretty import pretty_fragment  # noqa: E402
STEP = "links"
DEFAULT_THINKING = thinking_for(STEP)  # scripts/config.json
XLINK = "http://www.w3.org/1999/xlink"
MML = "http://www.w3.org/1998/Math/MathML"
NS = f'xmlns:xlink="{XLINK}" xmlns:mml="{MML}"'
SKIP = {"xref", "tex-math", "label", "ext-link", "graphic", "inline-graphic", "mixed-citation"}


# Cue words that make "(n)" an equation reference, not an enumerator (FIX-09 / CHK-10).
_EQ_CUE = re.compile(
    r"(?:\b(?:eqs?|equations?|eqns?|formulas?|relations?|identity|inequalit(?:y|ies)|"
    r"expressions?|definitions?|systems?|problems?|conditions?|constraints?|bounds?|"
    r"estimates?|objectives?|losses?)\.?|\()\s*$",
    re.I,
)
_NONEQ_NOUN = re.compile(
    r"\b(?:part|parts|step|steps|stage|phase|question|case|cases|item|items|point|"
    r"claim|assumption|option|type|level)\s*$",
    re.I,
)


def enumerator_rule(paragraph_text: str, match: re.Match) -> bool:
    """True when a parenthesised number is an inline enumerator, not an equation xref.

    Shared by FIX-09 (skip auto-link) and CHK-10 (warn on a remaining bad xref).
    Evidence: a non-equation noun right before the mark, or a (1),(2),… run that
    begins a clause and is followed by a word, with no Eq./Equation cue.
    """
    before = paragraph_text[: match.start()]
    after = paragraph_text[match.end() :]
    before40 = before[-40:]
    if _NONEQ_NOUN.search(before40):
        return True
    mnum = re.fullmatch(r"\d+", match.group(1) or "")
    if not mnum:
        return False
    if _EQ_CUE.search(before40.rstrip()):
        return False
    # a cue before the first member covers the run: "formulas (26) and (27) below"
    run_start = re.sub(r"(?:\(\d+[a-z]?\)\s*(?:,|and|or|&)?\s*)+$", "", before.rstrip() + " ")
    if run_start != before.rstrip() + " " and _EQ_CUE.search(run_start[-40:].rstrip()):
        return False
    n = int(mnum.group(0))
    has_sib = bool(re.search(rf"\({n + 1}\)", paragraph_text)) or (
        n > 1 and bool(re.search(rf"\({n - 1}\)", paragraph_text))
    )
    starts = re.search(r"(?:^|[:;.]|\b(?:and|or|either|both|namely)|,)\s*$", before40) is not None
    follows_word = bool(re.match(r"\s*[A-Za-z]", after))
    return bool(has_sib and starts and follows_word)


# an equation number as typed: (3), (3.2), (3a), and an appendix / supplement number with a letter prefix: (A.1), (S1).
# It is linked only when a displayed formula carries exactly that label.
EQ_RE = re.compile(r"\(((?:[A-Z]\.?)?\d+(?:\.\d+)*[a-z]?)\)")
NUM = r"(?:[A-Z]\.?)?\d+(?:\.\d+)*[a-z]?"
TAB_RE = re.compile(rf"\b(Tables?|Tabs?\.)(\s*)({NUM})((?:\s*(?:,|and|&|–|--|-)\s*{NUM})*)")
FIG_RE = re.compile(rf"\b(Figs?\.|Figures?)(\s*)({NUM})((?:\s*(?:,|and|&|–|--|-)\s*{NUM})*)")
BIB_RE = re.compile(r"\[(\d+)((?:\s*[,–-]\s*\d+)*)((?:,\s*[^\[\]]*?)?)\]")


# The text a reader sees as one run: enumerator_rule judges "(n)" against the whole block, not
# against the piece of text between two formulas ("either (1) $x$, (2) $y$, or (3) a random
# matrix" is three pieces; 2106.09685v2 linked all three to equations before 2 Dec 2026).
CONTEXT_BLOCKS = {"p", "td", "th", "title", "caption", "label", "list-item", "def", "term", "kwd", "attrib"}
MATH_ELEMENTS = {"inline-formula", "disp-formula", "tex-math", "math", "inline-graphic", "chem-struct"}
MATH_PLACEHOLDER = "X"  # a formula reads as a word: "(1) $W_q$," is an enumerator followed by a word


def block_context(el, where: str) -> tuple[str, int] | None:
    """(plain text of the block holding a slot, offset of the slot in it).

    `where` is "text" or "tail" (a text slot of `el`) or "element" (the start of `el` itself).
    Formulas count as one placeholder word; every other element's text is kept. None when
    the slot is in no paragraph-like block."""
    holder = el.getparent() if where == "tail" else el
    block = holder
    while block is not None and (not isinstance(block.tag, str) or local(block) not in CONTEXT_BLOCKS):
        block = block.getparent()
    if block is None:
        return None
    parts: list[str] = []
    found: list[int] = []

    def size() -> int:
        return sum(len(x) for x in parts)

    def walk(node) -> None:
        if node is el and where == "element":
            found.append(size())
        if node is not block and isinstance(node.tag, str) and local(node) in MATH_ELEMENTS:
            parts.append(MATH_PLACEHOLDER)
        else:
            if node is el and where == "text":
                found.append(size())
            parts.append(node.text or "")
            for child in node:
                if isinstance(child.tag, str):
                    walk(child)
                if child is el and where == "tail":
                    found.append(size())
                parts.append(child.tail or "")

    walk(block)
    return ("".join(parts), found[0]) if found else None


def mention_summary(mentions: list, missing: list, asked_mentions: bool) -> str:
    """D5: key the ambiguous-mention clause on mention state only, not need_model."""
    if not mentions:
        return "no ambiguous mentions"
    n = len(mentions)
    if asked_mentions:
        return f"{n} ambiguous: decided by the model now"
    if not missing:
        return f"{n} ambiguous: decisions reused from model_decisions.json"
    return f"{n} ambiguous: {len(missing)} not decided (--no-model), left unlinked"


class FigLabel(BaseModel):
    fig_id: str
    number: str = Field(description="the figure number as printed, e.g. '1.1' or '5'")


class MentionDecision(BaseModel):
    mention_id: str
    target_id: str = Field(description="the chosen formula id, or empty when the mention is not a link to this paper's formula")
    reason: str = ""


class TabLabel(BaseModel):
    table_id: str
    number: str = Field(description="the table number as printed, e.g. '2' or '3.1'")


class LinksReply(BaseModel):
    figures: list[FigLabel]
    tables: list[TabLabel] = Field(default_factory=list)
    mentions: list[MentionDecision] = Field(default_factory=list)


def parse(fragment: str):
    return etree.fromstring(f"<root {NS}>{fragment}</root>")


def unparse(root) -> str:
    out = (root.text and etree_escape(root.text)) or ""
    for child in root:
        out += etree.tostring(child, encoding="unicode")
    return re.sub(r' xmlns:(xlink|mml)="[^"]*"', "", out)


def etree_escape(text: str) -> str:
    return text.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def local(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def skipped(el) -> bool:
    while el is not None:
        if local(el) in SKIP or etree.QName(el).namespace == MML:
            return True
        el = el.getparent()
    return False


def top_level_command(pid: str) -> str | None:
    """The sectioning command of the paper's top-level numbered headings ("chapter", "section", ...) from the
    structure stage's decisions, or None when structure.json is missing, empty or mixes commands at the top
    level. The outermost <sec> label of a float is `\\thechapter` only when this says chapter."""
    path = stage_dir(pid, "structure", create=False) / "structure.json"
    if not path.exists():
        return None
    try:
        heads = [h for h in read_json(path).get("headings") or [] if isinstance(h, dict) and h.get("label")
                 and h.get("level") and h.get("command")]
    except (OSError, ValueError):
        return None
    if not heads:
        return None
    top = min(h["level"] for h in heads)
    commands = {h["command"] for h in heads if h["level"] == top}
    return commands.pop() if len(commands) == 1 else None


def top_sec(el) -> str:
    last = ""
    while el is not None:
        if local(el) in ("sec", "app", "ack") and el.get("id"):
            last = el.get("id")
        el = el.getparent()
    return last


def within_section_numbers(items, kind: str, flat: str, sc_numbers: list[str] | None = None, plan=None,
                           top_command: str | None = None, continued: list[bool] | None = None) -> dict | None:
    """Section-prefixed float numbers from \\numberwithin or a simple \\thefigure/\\thetable.

    Uses the enclosing section's printed label (structure/PDF), not a section counter we compute.
    \\arabic{section}.\\arabic{figure} only when that label is already digits. With a reset at
    each \\section the float part counts within the section; without one LaTeX keeps a single
    running counter (1.1, 3.2, 3.3), taken from the source counter `sc_numbers` and only when it
    matches the floats one to one. None when code cannot be sure: the caller asks the model.

    `plan` is the plan to apply (the caller's region plan); None reads it from thefloat_plan. A ('chapter', ..)
    plan (book/report classes: \\thechapter.\\arabic{figure}) uses the outermost heading's label, and only when
    structure says the paper's top-level headings are \\chapter (`top_command`); a ('section', ..) plan is not applied
    to a paper whose top-level headings are chapters (its \\thesection is chapter.section: the outermost label is
    the wrong prefix), the model decides. `continued[n]` marks a \\ContinuedFloat float: the previous float's number
    again (with a reset at each section only when it sits in the same section, else the model decides).
    """
    plan = plan if plan is not None else thefloat_plan(flat, kind)
    if not (isinstance(plan, tuple) and plan[0] in ("section", "chapter")):
        return None
    if plan[0] == "chapter" and top_command != "chapter":
        return None
    if plan[0] == "section" and top_command == "chapter":
        return None
    reset = plan[2]
    if not reset and (sc_numbers is None or len(sc_numbers) != len(items)):
        return None
    if reset and re.search(
        r"\\(?:setcounter|addtocounter|stepcounter|refstepcounter)\s*\{" + kind + r"\}",
        flat,
    ):
        return None
    if reset and continued and any(continued) and len(continued) != len(items):
        return None    # the source's continued floats are not one to one with the XML floats
    arabic = plan[1] == "arabic"
    out, seen = {}, {}
    prev: tuple[str, str] | None = None     # (section label, printed number) of the previous float
    for n, it in enumerate(items):
        top, el = None, it.getparent()
        while el is not None:
            if local(el) in ("sec", "app") and el.find("label") is not None:
                top = el
            el = el.getparent()
        lab = (top.find("label").text or "").strip().rstrip(".") if top is not None else ""
        if arabic and lab and not lab.isdigit():
            return None  # section numbers stay the model's printed labels; do not roman→arabic here
        if not lab:
            return None  # a float outside a numbered section: leave it to the model
        if continued and n < len(continued) and continued[n] and reset:
            if prev is None or prev[0] != lab:
                return None
            out[it.get("id")] = prev[1]
            continue
        seen[lab] = seen.get(lab, 0) + 1
        out[it.get("id")] = f"{lab}.{seen[lab] if reset else sc_numbers[n]}"
        prev = (lab, out[it.get("id")])
    return out


def prefix_float_numbers(items, prefix: str, sc_numbers: list[str], sep: str = ".") -> dict[str, str] | None:
    """B.\\arabic{figure} (sep ".": B.1) or S\\arabic{figure} (sep "": S1): prefix plus the source counter;
    None when the counts disagree."""
    if len(items) != len(sc_numbers):
        return None
    return {it.get("id"): f"{prefix}{sep}{n}" for it, n in zip(items, sc_numbers)}


def plan_float_numbers(items, kind: str, flat: str, plan, sc_numbers: list[str], top_command: str | None = None,
                       continued: list[bool] | None = None) -> dict | None:
    """Numbers for these floats under ONE plan (the whole document's, or one region's): the source counter
    alone (`arabic` / `default`), a prefix, or the enclosing heading's label; None when code cannot be sure
    ('unknown', counts that disagree, a label it cannot read): the caller asks the model."""
    if plan in ("arabic", "default"):
        return {it.get("id"): n for it, n in zip(items, sc_numbers)} if len(items) == len(sc_numbers) else None
    if isinstance(plan, tuple) and plan[0] == "prefix":
        return prefix_float_numbers(items, plan[1], sc_numbers, *plan[2:])
    return within_section_numbers(items, kind, flat, sc_numbers, plan, top_command, continued)


def in_appendix(el) -> bool:
    return any(local(a) in ("app", "app-group") for a in el.iterancestors())


def region_float_numbers(items, kind: str, flat: str, plans: dict, sc_numbers: list[str], sc_regions: list[str],
                         top_command: str | None = None, report: dict | None = None,
                         sc_continued: list[bool] | None = None) -> dict | None:
    """Numbers when the body and the appendix print the counter differently (the model's verified `appendix` row):
    each float takes the plan of the region it sits in, the region read from the source (after \\appendix), the
    number from the source counter. Needs the XML floats and the source captions one to one; when the XML puts
    floats in an <app> the two readings of the region must agree. None (the links model decides) when any region
    that has floats has a plan code cannot link."""
    why = ""
    if len(sc_numbers) != len(items) or len(sc_regions) != len(items):
        why = f"{len(items)} XML float(s) against {len(sc_numbers)} source caption(s)"
    elif any(in_appendix(it) for it in items) and [("appendix" if in_appendix(it) else "body") for it in items] != list(sc_regions):
        why = "the XML and the source disagree on which floats sit in the appendix"
    out: dict[str, str] = {}
    if not why:
        for region in ("body", "appendix"):
            idx = [i for i, r in enumerate(sc_regions) if r == region]
            if not idx:
                continue
            nums = plan_float_numbers([items[i] for i in idx], kind, flat, plans[region], [sc_numbers[i] for i in idx], top_command,
                                      [sc_continued[i] for i in idx] if sc_continued and len(sc_continued) == len(items) else None)
            if nums is None:
                why = f"code cannot link the {region} plan {plans[region]!r}"
                break
            out.update(nums)
    if report is not None:
        report[kind] = {"plans": {r: str(p) for r, p in plans.items()}, "decided_by": "code" if not why else f"links model ({why})"}
    return None if why else out


def code_float_numbers(items, kind: str, flat: str, sc_numbers: list[str], sc_regions: list[str] | None = None,
                       top_command: str | None = None, report: dict | None = None,
                       sc_continued: list[bool] | None = None) -> dict | None:
    """Numbers code is sure of for a section / chapter / prefix \\thefigure/\\thetable plan (region-aware when the
    verified rows print the appendix differently), else None."""
    plans = thefloat_plans(flat, kind)
    if plans is not None:
        return region_float_numbers(items, kind, flat, plans, sc_numbers, sc_regions or [], top_command, report, sc_continued)
    plan = thefloat_plan(flat, kind)
    if isinstance(plan, tuple) and plan[0] == "prefix":
        return prefix_float_numbers(items, plan[1], sc_numbers, *plan[2:])
    return within_section_numbers(items, kind, flat, sc_numbers, plan, top_command, sc_continued)


def in_figure(el) -> bool:
    return any(local(a) in ("fig", "fig-group") for a in el.iterancestors())


def caption_text(el) -> str:
    cap = el.find("caption")
    return "".join(cap.itertext()) if cap is not None else ""


def _abbreviates(token: str, word: str, plural: bool = False) -> bool:
    """True when the typed `token` is the declared `word` itself or a period-ended abbreviation of it that the word
    itself gives: "Suppl." / "Supp." for "Supplementary", "Fig." for "Figure". With `plural` (the last word of a name)
    "Figures" and "Figs." count too. Nothing is guessed from outside the word: no period, no abbreviation."""
    t, w = token.casefold().strip("([{\u201c\"'"), word.casefold()
    dotted = t.endswith(".")
    core = t.rstrip(".")
    forms = [core] + ([core[:-1]] if plural and core.endswith("s") and len(core) > 1 else [])
    for f in forms:
        if f == w:
            return True
        if dotted and w.isalpha() and 3 <= len(f) < len(w) and w.startswith(f):
            return True
    return False


def label_tokens_before(text: str, end: int, label: str) -> bool:
    """True when the words standing right before `end` in `text` are the printed name `label` ("Supplementary
    Figure"), each typed in full or as the period-ended abbreviation of that word (_abbreviates), the last one
    also in the plural. `end` is where the number starts (or the label's last word ends)."""
    words = label.split()
    head = text[:end].rstrip()
    m = re.search(r"((?:[^\s]+\s+){%d}[^\s]+)$" % (len(words) - 1), head)
    if not m:
        return False
    toks = m.group(1).split()
    return len(toks) == len(words) and all(
        _abbreviates(t, w, plural=(i == len(words) - 1)) for i, (t, w) in enumerate(zip(toks, words)))


def custom_label_before(text: str, start: int, word: str, by_label: dict) -> dict | None:
    """{number: xml id} of the custom float whose printed name ("Supplementary Figure") ends with `word`
    (the "Figure" / "Fig." a mention starts with) and whose first words stand right before it, each in full or
    as its period-ended abbreviation ("Supplementary Fig.", "Suppl. Fig."); None when the mention is not of a
    custom float."""
    end = start + len(word)
    for label, numbers in by_label.items():
        if len(label.split()) > 1 and label_tokens_before(text, end, label):
            return numbers
    return None


BARE_LABELS = {"figure", "table", "fig", "tab"}   # a custom float named like a built-in one is never linked by its name
RUN_RE = re.compile(rf"(?<![A-Za-z0-9])({NUM})((?:\s*(?:,|and|&|\u2013|--|-)\s*{NUM})*)")


def custom_mentions(text: str, by_label: dict) -> list[tuple[int, int, dict[str, str], list[tuple[int, int, str]]]]:
    """Hand-typed mentions of the document's own float types in one text: [(start, end, {number: xml id}, [(s, e,
    number)])]. A mention is the printed name of a custom float ("Supplementary Figure", "Supplementary Fig.",
    "Suppl. Fig.", "Scheme") followed by a number or a list of numbers; the span covers the name and the numbers, so
    the built-in "Figure 2" / "Table 2" scan skips it (a "Suppl. Fig. 2" is never Figure 2). Only the numbers an
    existing float of that type has are returned in the list; the others stay text. The name's words must be the
    declared ones (_abbreviates)."""
    out = []
    labels = {k: v for k, v in by_label.items() if k not in BARE_LABELS}
    if not labels:
        return out
    for m in RUN_RE.finditer(text):
        head = text[:m.start()]
        for label, numbers in labels.items():
            if not label_tokens_before(head, len(head), label):
                continue
            first = re.search(r"((?:[^\s]+\s+){%d}[^\s]+)\s*$" % (len(label.split()) - 1), head.rstrip())
            nums = [(m.start(1), m.end(1), m.group(1))]
            for n in re.finditer(NUM, m.group(2)):
                nums.append((m.start(2) + n.start(), m.start(2) + n.end(), n.group(0)))
            out.append((first.start(1), m.end(), numbers, [x for x in nums if x[2] in numbers]))
            break
    return out


def custom_float_numbers(found: dict, items: list, custom: dict, counters: Counters, flat: str,
                         top_command: str | None, report: dict) -> dict[str, str]:
    """{xml id: printed number} for the custom floats whose counter code can number: per counter, the plan from
    float_counters.custom_float_plan (a running counter, `\\thesection.\\arabic{c}` reset by section / chapter, a
    verified prefix row) applied the way the figure plan is: the enclosing heading's printed label for a section /
    chapter plan, the source counter for the others. Needs the XML floats of the counter and its counted source
    captions one to one; anything else is left out (no number: the model-free path never guesses). `items` is the
    list of XML elements by id order of `found`."""
    by_id = {el.get("id"): el for el in items}
    order = {id(el): n for n, el in enumerate(items[0].getroottree().getroot().iter())} if items else {}
    out: dict[str, str] = {}
    counters_of: dict[str, list[str]] = {}
    for fid, info in found.items():
        env = custom.get(info["env"]) or {}
        counters_of.setdefault(env.get("counter") or info["env"], []).append(fid)
    for counter, fids in counters_of.items():
        envs = {found[f]["env"] for f in fids}
        within = next((custom[e].get("within") for e in envs if custom.get(e, {}).get("within")), "")
        plan = custom_float_plan(counter, within)
        report[counter] = str(plan)
        fids.sort(key=lambda f: order.get(id(by_id[f]), 0))
        src_caps = [c for c in counters.captions if c.kind == "custom" and c.counted
                    and (custom.get(c.env) or {}).get("counter", c.env) == counter]
        if plan == "arabic":   # the source counter's own number for each matched caption: needs no count to agree
            nums = {f: found[f]["number"] for f in fids if found[f]["number"]}
            out.update(nums)
            continue
        if len(src_caps) != len(fids):
            report[counter] += f" (not numbered: {len(fids)} XML float(s) against {len(src_caps)} source caption(s))"
            continue
        els = [by_id[f] for f in fids]
        if isinstance(plan, tuple) and plan[0] == "prefix":
            own = [found[f]["number"] for f in fids]
            nums = prefix_float_numbers(els, plan[1], own, *plan[2:]) if all(own) else None   # the source counter, \\setcounter shifts included
        elif isinstance(plan, tuple) and plan[0] in ("section", "chapter"):
            nums = within_section_numbers(els, counter, flat, None, plan, top_command)
        else:
            nums = None
        if not nums:
            report[counter] += " (not numbered: code cannot work the numbers out)"
            continue
        out.update({f: n for f, n in nums.items() if n})
    return out


def unnumbered_custom_floats(custom_floats: dict, custom_envs: dict, custom_plans: dict) -> dict[str, dict]:
    """{float environment: {label, counter, floats: [xml ids], why}} for the custom floats that got no number (no
    label, no link): their XML floats and counted source captions disagree, or code cannot work the numbers of
    their counter out. `why` is the sentence links.json float_numbering.custom_plans holds for the counter."""
    out: dict[str, dict] = {}
    for fid, v in custom_floats.items():
        if v.get("number"):
            continue
        env = v.get("env") or ""
        counter = (custom_envs.get(env) or {}).get("counter") or env
        why = custom_plans.get(counter) or ""
        why = why[why.index("(not numbered"):] if "(not numbered" in why else "(not numbered: code could not work the number out)"
        entry = out.setdefault(env, {"label": v.get("label", ""), "counter": counter, "floats": [], "why": why})
        entry["floats"].append(fid)
    return out


def float_label(env: str, info: dict | None) -> str:
    """The word a custom float's label starts with: the verified `<env>name` style row (what the PDF prints: "Supplementary
    Figure" for a float the paper declared as `suppfigure`), else the label of the registered float environment (the
    declared `name=`, `\\floatname`, or the capitalised environment name)."""
    return style_registry.float_name_rows().get(env) or (info or {}).get("label", "")


def split_custom_floats(figs: list, tables: list, counters: Counters, custom: dict, flat: str = "",
                        top_command: str | None = None, report: dict | None = None) -> tuple[list, list, dict]:
    """(figs, tables) without the floats of the document's own float environments, and {xml id:
    {env, label, number, tag}} for those. A custom float (\\DeclareFloatingEnvironment, \\newfloat,
    \\DeclareCaptionType) has its own counter and printed name ("Supplementary Figure 1"): it must not
    take a figure / table number. The XML float is found by its caption (float_counters.match_caption: the
    first words, 3 or more); a caption too short for that ("Overview.") is found by its place instead
    (float_counters.align_custom_captions: the XML and source float captions one to one, in order, agreeing
    wherever words can check it), never dropped. The number is the one source_counters worked out for that
    caption when the counter runs plainly, else the plan of custom_float_numbers (`within=section`: "2.1");
    a float whose number code cannot work out gets none."""
    if not custom:
        return figs, tables, {}
    found: dict[str, dict] = {}
    used: set[int] = set()
    matched: set[int] = set()
    only_custom = Counters(captions=[c for c in counters.captions if c.kind == "custom"])
    els = [*figs, *tables]
    for el in els:
        cap = match_caption(only_custom, caption_text(el), used)
        if cap is None:
            continue
        matched.add(id(cap))
        info = custom.get(cap.env) or {}
        found[el.get("id")] = {"env": cap.env, "label": float_label(cap.env, info), "number": cap.number or "",
                               "tag": local(el)}
    if len(found) < sum(1 for c in counters.captions if c.kind == "custom") and els:
        root = els[0].getroottree().getroot()
        order = {id(e): n for n, e in enumerate(root.iter())}
        cands = sorted([e for e in figs if e.find("caption") is not None]
                       + [t for t in tables if t.find("caption") is not None and not in_figure(t)], key=lambda e: order.get(id(e), 0))
        by_id = {e.get("id"): e for e in cands}
        aligned = align_custom_captions(counters, [(e.get("id"), caption_text(e)) for e in cands])
        for fid, cap in aligned.items():
            if fid in found or id(cap) in matched:
                continue
            info = custom.get(cap.env) or {}
            found[fid] = {"env": cap.env, "label": float_label(cap.env, info), "number": cap.number or "",
                          "tag": local(by_id[fid]), "matched_by": "position"}
    if found:
        sub = {e.get("id"): e for e in els}
        nums = custom_float_numbers(found, [sub[f] for f in found if f in sub], custom, counters, flat, top_command,
                                    report if report is not None else {})
        for fid, v in found.items():
            v["number"] = nums.get(fid, "")
    return ([f for f in figs if f.get("id") not in found], [t for t in tables if t.get("id") not in found], found)


def mention_fingerprint(m: dict) -> str:
    return f"{m['before'][-60:]}<<{m['text']}>>{m['after'][:60]}"


def mention_key(m: dict) -> str:
    """Stable id for an ambiguous equation mention: span + neighbourhood, not list position."""
    blob = f"{m['text']}\n{m['before']}\n{m['after']}\n{m.get('section') or ''}"
    return "m" + hashlib.sha256(blob.encode("utf-8")).hexdigest()[:12]


def unique_numbers(numbers: dict[str, str], kind: str) -> dict[str, str]:
    """number -> id for the numbers given to one float only. A number two floats share (review 5.8)
    is reported and links nothing: "Table 2" would otherwise point at whichever float came first."""
    seen: dict[str, list[str]] = {}
    for fid, num in numbers.items():
        if num:
            seen.setdefault(num, []).append(fid)
    for n, ids in sorted(seen.items()):
        if len(ids) > 1:
            print(f"WARNING: {kind} number {n} is given to {len(ids)} floats ({', '.join(ids)}); "
                  f"hand-typed \"{kind.title()} {n}\" mentions are not linked")
    return {n: ids[0] for n, ids in seen.items() if len(ids) == 1}


def reused_numbers(cached: dict, captions: dict, items: list) -> dict[str, str]:
    """Cached float numbers kept only for today's floats (same id and, when recorded, same caption)."""
    out = {}
    for el in items:
        fid = el.get("id")
        if fid in cached and (fid not in captions or captions[fid] == caption_text(el)[:80]):
            out[fid] = cached[fid]
    return out


def duplicate_number_values(values: list[str]) -> list[str]:
    nums = [n.strip() for n in values if str(n).strip()]
    return sorted({n for n in nums if nums.count(n) > 1})


def resolve_mention_decisions(mentions: list[dict], cache: dict) -> dict:
    """Cached targets keyed by mention_id; old m1/m2 keys match via mention_texts."""
    stored = dict(cache.get("mentions") or {})
    fp_to_target = {}
    for old_id, fp in (cache.get("mention_texts") or {}).items():
        if old_id in stored:
            fp_to_target[fp] = stored[old_id]
    out = {}
    for m in mentions:
        mid = m["mention_id"]
        target = stored[mid] if mid in stored else fp_to_target.get(mention_fingerprint(m))
        if mid not in stored and mention_fingerprint(m) not in fp_to_target:
            continue
        # a reused target must still be one of this mention's candidates (review 5.2)
        if target and "candidates" in m and target not in m["candidates"]:
            continue
        out[mid] = target
    return out


def counted_floats(figs: list, tables: list, counters: Counters) -> tuple[list, list, dict]:
    """The XML floats that take a figure / table number, in document order, the way LaTeX
    steps its counters (src/float_counters.py): a <table-wrap> inside a <fig> is a tabular
    placed in a figure environment and takes no table number; one outside a figure without
    a caption is a bare tabular, unless the source has as many numbered tables as there are
    table-wraps outside figures (\\caption{} or a longtable without a caption still count).
    A captioned table-wrap inside a fig whose caption the source gives with
    \\captionof{figure} is a figure of its own (2005.14165 Figure H.2); with
    \\captionof{table}, a table. When the XML and source counts disagree, every float is
    numbered as before (the source is not understood well enough to drop any)."""
    report = {"source_table_steps": counters.table_steps, "source_figure_steps": counters.figure_steps}
    fig_set = set(figs)
    inner_tab, inner_fig = [], []
    for t, text in inner_captions(figs, tables):
        m = match_caption(counters, text)
        if not (m and m.counted):
            continue
        host = next((a for a in t.iterancestors() if a in fig_set), None)
        if host is not None and match_caption(counters, caption_text(host)) is m:
            continue  # the figure's own caption, repeated on the tabular
        (inner_tab if m.kind == "table" else inner_fig).append((t, m, host))
    outside = [t for t in tables if not in_figure(t)]
    captioned = [t for t in outside if t.find("caption") is not None]
    steps = counters.table_steps
    inner_t = [x[0] for x in inner_tab]
    if len(captioned) + len(inner_t) == steps:
        chosen, report["tables"] = set(captioned + inner_t), "captioned tables outside figures"
    elif len(outside) + len(inner_t) == steps:
        chosen, report["tables"] = set(outside + inner_t), "every table outside figures"
    else:
        chosen, report["tables"] = set(tables), f"fallback: every table-wrap (source {steps} numbered, XML {len(tables)})"
    tab_items = [t for t in tables if t in chosen]
    fig_items = list(figs)
    if inner_fig and host_ok(inner_fig) and len(figs) + len(inner_fig) == counters.figure_steps:
        fig_items = []
        for f in figs:
            seq = [(match_caption(counters, caption_text(f)), f)] + [(m, t) for t, m, h in inner_fig if h is f]
            if len(seq) > 1 and all(m is not None for m, _ in seq):
                seq.sort(key=lambda x: x[0].pos)  # source order of the captions
            fig_items.extend(el for _, el in seq)
        report["figures"] = f"{len(inner_fig)} figure caption(s) on a tabular inside a figure numbered"
    else:
        report["figures"] = "every figure float"
    report["unnumbered_tables"] = [t.get("id") for t in tables if t not in chosen]
    return fig_items, tab_items, report


def inner_captions(figs: list, tables: list) -> list:
    """(table-wrap inside a figure, caption text) for each caption a tabular in a figure carries:
    its own <caption>, or a second <caption> of the figure right after a caption-less
    table-wrap (the converter's rendering of minipage + \\captionof; validate later moves
    it into that table-wrap)."""
    out = [(t, caption_text(t)) for t in tables if in_figure(t) and t.find("caption") is not None]
    for top in figs:
        for f in top.iter("fig"):
            caps = [k for k in f if isinstance(k.tag, str) and local(k) == "caption"]
            for cap in caps[1:]:
                prev = cap.getprevious()
                while prev is not None and not isinstance(prev.tag, str):
                    prev = prev.getprevious()
                if prev is not None and local(prev) == "table-wrap" and prev.find("caption") is None:
                    out.append((prev, "".join(cap.itertext())))
    order = {id(t): n for n, t in enumerate(tables)}
    return sorted(out, key=lambda x: order.get(id(x[0]), 0))


def host_ok(inner_fig) -> bool:
    return all(h is not None for _, _, h in inner_fig)


def strip_kind_prefix(el) -> None:
    """'<bold>Figure:</bold> Results ...' -> 'Results ...' once the float has its own label."""
    cap = el.find("caption")
    p = cap.find("p") if cap is not None else None
    if p is None:
        return
    first = p[0] if len(p) and not (p.text or "").strip() else None
    if first is not None and local(first) == "bold" and re.fullmatch(r"\s*(Figure|Table)\s*:?\s*", "".join(first.itertext())):
        p.text = (p.text or "") + (first.tail or "").lstrip()
        p.remove(first)
    elif p.text and re.match(r"\s*(Figure|Table)\s*:\s*", p.text):
        p.text = re.sub(r"^\s*(Figure|Table)\s*:\s*", "", p.text)


def text_slots(root):
    """(element, 'text'|'tail') places holding reader text, in document order."""
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        if el.text and not skipped(el):
            yield el, "text"
        if el.tail and el is not root and not skipped(el.getparent()):
            yield el, "tail"


def split_slot(el, where: str, matches: list[tuple[int, int, etree._Element]]) -> None:
    """Replace spans of el.text / el.tail with the given new elements."""
    text = el.text if where == "text" else el.tail
    pieces = []
    pos = 0
    for s, e, new in sorted(matches, key=lambda x: x[0]):
        pieces.append((text[pos:s], new))
        pos = e
    rest = text[pos:]
    if where == "text":
        el.text = pieces[0][0] if pieces else text
        insert_at = 0
        for n, (_, new) in enumerate(pieces):
            new.tail = pieces[n + 1][0] if n + 1 < len(pieces) else rest
            el.insert(insert_at, new)
            insert_at += 1
    else:
        parent = el.getparent()
        el.tail = pieces[0][0] if pieces else text
        idx = parent.index(el) + 1
        for n, (_, new) in enumerate(pieces):
            new.tail = pieces[n + 1][0] if n + 1 < len(pieces) else rest
            parent.insert(idx, new)
            idx += 1


def pending_number_prefix(x) -> str | None:
    """None when the xref already shows its number; else the text before the missing number:
    "" for a bare \\ref ("?" or empty), "Table" for an \\autoref written by body as "Table ?"."""
    text = (x.text or "").strip()
    if text in ("", "?"):
        return ""
    if len(x) == 0:
        m = re.fullmatch(r"(.*\S)\s+\?", text)
        if m:
            return m.group(1)
    return None


def xref(ref_type: str, rid: str, text: str):
    el = etree.Element("xref")
    el.set("ref-type", ref_type)
    el.set("rid", rid)
    el.text = text
    return el


def panel_letter(label: str | None, fallback: str) -> str:
    """The letter a sub-float panel prints: its label `(c)` / `c)` / `c` as the XML holds it; `fallback` (the id's
    suffix, the panel's place in its group) when the label is not one letter."""
    m = re.fullmatch(r"\s*\(?([a-z])\)?\.?\s*", label or "")
    return m.group(1) if m else fallback


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    parser.add_argument("--update", action="store_true", help="ask the model again")
    parser.add_argument("--no-model", action="store_true")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking-level", default=DEFAULT_THINKING, choices=THINKING_LEVELS)
    args = parser.parse_args()
    digest = digest_forms.register_for_paper(args.paper_id)  # texutil: the document's own code environments are verbatim
    pid = args.paper_id

    bdir = stage_dir(pid, "body", create=False)
    body_xml = need(bdir / "body.xml", "body").read_text(encoding="utf-8")
    front_parts = read_json(bdir / "front_parts.json")
    back_parts = read_json(bdir / "back_parts.json")
    tokens = read_json(stage_dir(pid, "normalize", create=False) / "tokens.json")
    refs_data = read_json(stage_dir(pid, "references", create=False) / "references.json")
    refs = refs_data["refs"]
    flat = (stage_dir(pid, "sources", create=False) / "main_flat.tex").read_text(encoding="utf-8")
    if not refs_data.get("cite_style"):
        from src.citestyle import detect as detect_cite_style
        files_dir = stage_dir(pid, "sources", create=False) / "files"
        style = detect_cite_style(flat, files_dir if files_dir.is_dir() else None)
        refs_data["cite_style"] = style.to_dict()
        write_json(stage_dir(pid, "references", create=False) / "references.json", refs_data)
    cite_mode = (refs_data.get("cite_style") or {}).get("mode", "numeric")
    out = stage_dir(pid, "links")
    cache_path = out / "model_decisions.json"

    # one tree holding everything, so ids and order are global
    whole = parse(
        f"<part name=\"body\">{body_xml}</part>"
        + "".join(f"<part name=\"back-{k}\">{''.join(v)}</part>" for k, v in back_parts.items())
        + "".join(f"<part name=\"front-{k}\">{v}</part>" for k, v in front_parts.items())
    )

    # ---------------- equations: tag -> [(id, top section)]
    eq_targets: dict[str, list[tuple[str, str]]] = {}
    for f in whole.iter("disp-formula"):
        lab = f.find("label")
        if lab is not None and lab.text:
            eq_targets.setdefault(lab.text.strip(), []).append((f.get("id"), top_sec(f)))
    # numbered figure floats: a <fig> alone, or a <fig-group> (its sub-figures are not numbered)
    figs = [f for f in whole.iter("fig", "fig-group") if not (f.tag == "fig" and f.getparent() is not None
                                                             and f.getparent().tag == "fig-group")]
    # a <table-wrap-group> is one numbered table; its sub-table panels are not numbered (like the sub-figures of a fig-group)
    tables = [t for t in whole.iter("table-wrap", "table-wrap-group")
              if not (t.tag == "table-wrap" and t.getparent() is not None and t.getparent().tag == "table-wrap-group")]

    custom_envs = digest_forms.float_envs(digest or {})
    sc = xml_order(source_counters(flat, custom_envs))   # the XML holds the appendix after the body (\end{appendices}: see xml_order)
    figs_all, tables_all = figs, tables
    top_command = top_level_command(pid)
    custom_plans: dict[str, str] = {}
    figs, tables, custom_floats = split_custom_floats(figs, tables, sc, custom_envs, flat, top_command, custom_plans)  # own counter, own name
    fig_items, tab_items, numbering = counted_floats(figs, tables, sc)
    numbering["custom_floats"] = custom_floats
    numbering["source_custom_captions"] = sum(1 for c in sc.captions if c.kind == "custom")
    if custom_plans:
        numbering["custom_plans"] = custom_plans
        for counter_, how_ in custom_plans.items():
            if "not numbered" in how_:
                print(f"  links: custom float counter {counter_}: {how_}")
    unnumbered = unnumbered_custom_floats(custom_floats, custom_envs, custom_plans)
    if unnumbered:   # status.json says so (a NOTE, never a verdict): a person sees which float environment has no number
        numbering["unnumbered_custom_floats"] = unnumbered
    region_report: dict = {}
    code_fig = code_float_numbers(fig_items, "figure", flat, sc.figure_numbers, sc.figure_regions, top_command, region_report,
                                  sc.figure_continued)
    code_tab = code_float_numbers(tab_items, "table", flat, sc.table_numbers, sc.table_regions, top_command, region_report,
                                  sc.table_continued)
    if region_report:
        numbering["appendix_prints_differently"] = region_report   # the model's verified body/appendix rows, per kind
    for kind_, code_ in (("figure", code_fig), ("table", code_tab)):   # a heading-prefix plan code could not apply: say why
        plan_ = thefloat_plan(flat, kind_) if kind_ not in region_report else None
        if isinstance(plan_, tuple) and plan_[0] in ("section", "chapter") and code_ is None:
            numbering.setdefault("plan_deferred", {})[kind_] = (
                f"{plan_} could not be applied (top-level headings: {top_command or 'not known'}); the links model decides")

    def custom_format(kind: str) -> bool:
        """True for a \\thefigure/\\thetable code cannot print with certainty: an unknown plan, or a
        section / prefix plan whose numbers code could not work out (the model decides, never 1..n)."""
        if thefloat_plans(flat, kind) is not None:     # body and appendix print differently: numbered per region or not at all
            return (code_fig if kind == "figure" else code_tab) is None
        plan = thefloat_plan(flat, kind)
        if plan == "unknown":
            return True
        return isinstance(plan, tuple) and (code_fig if kind == "figure" else code_tab) is None

    def custom_counter(kind: str) -> bool:
        if custom_format(kind):
            return True
        has_shift = bool(re.search(r"\\(?:setcounter|addtocounter|stepcounter|refstepcounter)\s*\{" + kind + r"\}", flat))
        if not has_shift:
            return False
        # When source_counters matches the counted XML floats 1-to-1, the exact numbers are known deterministically
        items_k = fig_items if kind == "figure" else tab_items
        nums_k = sc.figure_numbers if kind == "figure" else sc.table_numbers
        return len(items_k) != len(nums_k)

    fig_custom, tab_custom = custom_counter("figure"), custom_counter("table")
    bib_by_label = (
        {str(r.get("num") or r["label"]): r["id"] for r in refs}
        if cite_mode in ("numeric", "super") else {}
    )

    mentions = []  # ambiguous equation mentions for the model
    planned: dict[tuple, list] = {}
    stats = {"equation_links": 0, "figure_mentions": 0, "bib_links": 0, "ambiguous_equations": 0}

    slots_list = list(text_slots(whole))  # fixed once: lxml proxies are not stable otherwise
    id2sec = {fid: sec for lst in eq_targets.values() for fid, sec in lst}
    for idx, (el, where) in enumerate(slots_list):
        text = el.text if where == "text" else el.tail
        sec = top_sec(el if where == "text" else el.getparent())
        context = block_context(el, where)
        for m in EQ_RE.finditer(text):
            tag = f"({m.group(1)})"
            cands = eq_targets.get(tag) or eq_targets.get(m.group(1))
            if not cands:
                continue
            in_block = EQ_RE.match(context[0], context[1] + m.start()) if context else None
            if enumerator_rule(*(context[0], in_block) if in_block else (text, m)):
                continue
            after = text[m.end():m.end() + 40]
            nxt = el.getnext() if where == "tail" else (el[0] if len(el) else None)
            near_cite = bool(re.match(r"\s*(?:in|from|of|see)?\s*\[", after)) or bool(
                re.match(r"\s*(?:in|from|of)\s*$", after) and nxt is not None and local(nxt) == "xref" and nxt.get("ref-type") == "bibr")
            local_cands = [c for c in cands if c[1] == sec]
            if len(cands) == 1 and not near_cite:
                planned.setdefault(idx, []).append((m.start(), m.end(), ("disp-formula", cands[0][0], m.group(0))))
            elif len(local_cands) == 1 and not near_cite:
                planned.setdefault(idx, []).append((m.start(), m.end(), ("disp-formula", local_cands[0][0], m.group(0))))
            else:
                rec = {"text": m.group(0), "slot": idx, "span": (m.start(), m.end()),
                       "before": text[max(0, m.start() - 160):m.start()], "after": text[m.end():m.end() + 160],
                       "candidates": [c[0] for c in cands], "section": sec}
                rec["mention_id"] = mention_key(rec)
                mentions.append(rec)
        for m in BIB_RE.finditer(text):
            nums = [m.group(1)] + re.findall(r"\d+", m.group(2))
            if not all(n in bib_by_label for n in nums):
                continue
            planned.setdefault(idx, []).append((m.start(), m.end(), ("bib", nums, m.group(0))))
        for m in FIG_RE.finditer(text):
            stats["figure_mentions"] += 1

    # ---------------- the model: figure numbers + ambiguous mentions
    cache = {} if args.update or not cache_path.exists() else read_json(cache_path)
    captions = cache.get("captions") or {}
    fig_numbers: dict[str, str] = reused_numbers(cache.get("figures", {}), captions, figs)
    tab_numbers: dict[str, str] = reused_numbers(cache.get("tables", {}), captions, tab_items)
    decisions: dict[str, str] = resolve_mention_decisions(mentions, cache)
    # LaTeX's own counters (with any \setcounter/\addtocounter/\stepcounter shifts from source_counters)
    if not fig_custom:
        if len(fig_items) == len(sc.figure_numbers):
            fig_numbers = {f.get("id"): num for f, num in zip(fig_items, sc.figure_numbers)}
        else:
            fig_numbers = {f.get("id"): str(n) for n, f in enumerate(fig_items, start=1)}
    if not tab_custom:
        if len(tab_items) == len(sc.table_numbers):
            tab_numbers = {t.get("id"): num for t, num in zip(tab_items, sc.table_numbers)}
        else:
            tab_numbers = {t.get("id"): str(n) for n, t in enumerate(tab_items, start=1)}
    if code_fig and not fig_custom:
        fig_numbers = code_fig
    if fig_custom:
        fig_items = list(figs)  # numbered by the model, which sees the figure floats only
    if code_tab and not tab_custom:
        tab_numbers = code_tab
    need_model = (figs and any(f.get("id") not in fig_numbers for f in fig_items)) or (
        tab_items and any(t.get("id") not in tab_numbers for t in tab_items)) or any(
        m["mention_id"] not in decisions for m in mentions)
    missing = [m for m in mentions if m["mention_id"] not in decisions]
    asked_mentions = False
    if need_model and not args.no_model:
        from src.llm import Degenerate, ModelFailed, ask

        counters = [line.strip() for line in flat.splitlines() if re.search(
            r"\\(renewcommand\s*\{?\\the(figure|table)\b|(?:setcounter|addtocounter|stepcounter|refstepcounter)\s*\{(figure|table|section|chapter)\}|(?:numberwithin|counterwithin)\*?\s*\{(figure|table)\})"
            r"|\\(?:def\s*\\the(?:figure|table)\b|(?:numberwithin|counterwithin|counterwithout)\*?\s*\[|counterwithout\*?\s*\{(?:figure|table)\}|@addtoreset\s*\{(?:figure|table)\}|appendix(?![A-Za-z@]))",
            line)]
        fig_lines = []
        for f in figs:
            cap = "".join(f.find("caption").itertext())[:160] if f.find("caption") is not None else ""
            sec_labels = []
            p = f.getparent()
            while p is not None:
                if local(p) in ("sec", "app") and p.find("label") is not None:
                    sec_labels.insert(0, p.find("label").text or "")
                p = p.getparent()
            fig_lines.append(f"[{f.get('id')}] in section {' > '.join(sec_labels) or '-'}: {cap}")
        tab_lines = []
        for t in tab_items:
            cap = "".join(t.find("caption").itertext())[:160] if t.find("caption") is not None else ""
            sec_labels = []
            p = t.getparent()
            while p is not None:
                if local(p) in ("sec", "app") and p.find("label") is not None:
                    sec_labels.insert(0, p.find("label").text or "")
                p = p.getparent()
            tab_lines.append(f"[{t.get('id')}] in section {' > '.join(sec_labels) or '-'}: {cap}")
        fig_mentions = []
        for el, where in slots_list:
            text = el.text if where == "text" else el.tail
            for m in FIG_RE.finditer(text):
                fig_mentions.append(f"…{text[max(0, m.start() - 80):m.end() + 40]}…")
        payload = (
            "LaTeX lines that set figure/section counters, in document order:\n" + ("\n".join(counters) or "(none)")
            + "\n\nFIGURES IN DOCUMENT ORDER (id, enclosing section labels, caption start):\n" + "\n".join(fig_lines)
            + "\n\nHOW THE TEXT MENTIONS FIGURES:\n" + ("\n".join(fig_mentions[:120]) or "(no mentions)")
            + "\n\nTABLES IN DOCUMENT ORDER (id, enclosing section labels, caption start)"
            + (" — number them too:\n" + "\n".join(tab_lines) if tab_custom and tab_lines else ": (numbered automatically; leave `tables` empty)")
            + "\n\nEQUATION MENTIONS TO DECIDE (mention id, text around it, candidate formula ids with the top-level section each sits in):\n"
            + ("\n".join(
                f"[{m['mention_id']}] in section {m['section']}: …{m['before'][-120:]}<<{m['text']}>>{m['after'][:120]}… "
                f"candidates: {', '.join(f'{c} (section {id2sec.get(c)})' for c in m['candidates'])}"
                for m in mentions) or "(none)")
        )
        fig_ids = [f.get("id") for f in figs]
        mention_ids = {m["mention_id"]: m for m in mentions}

        def check(reply: LinksReply) -> list[str]:
            problems = []
            got = [f.fig_id for f in reply.figures]
            for fid in (fig_ids if fig_custom else []):
                if got.count(fid) != 1:
                    problems.append(f"figure {fid} must get exactly one number")
            got_t = [t.table_id for t in reply.tables]
            for tid in ([t.get("id") for t in tab_items] if tab_custom else []):
                if got_t.count(tid) != 1:
                    problems.append(f"table {tid} must get exactly one number")
            dup = duplicate_number_values([f.number for f in reply.figures])
            if dup:
                problems.append(f"figure numbers used twice: {dup}")
            tdup = duplicate_number_values([t.number for t in reply.tables])
            if tdup:
                problems.append(f"table numbers used twice: {tdup}")
            for d in reply.mentions:
                m = mention_ids.get(d.mention_id)
                if not m:
                    problems.append(f"unknown mention {d.mention_id}")
                elif d.target_id and d.target_id not in m["candidates"]:
                    problems.append(f"{d.mention_id}: target {d.target_id} is not one of its candidates")
            for mid in mention_ids:
                if mid not in {d.mention_id for d in reply.mentions}:
                    problems.append(f"mention {mid} not answered")
            return problems

        try:
            if missing:
                asked_mentions = True
            reply = ask(pid, item="paper", step=STEP, prompt_stage="links", payload=payload, schema=LinksReply,
                        check=check, model=args.model, thinking=args.thinking_level)
            if fig_custom:
                fig_numbers = {f.fig_id: f.number.strip() for f in reply.figures}
            if tab_custom:
                tab_numbers = {t.table_id: t.number.strip() for t in reply.tables}
            decisions = {d.mention_id: d.target_id for d in reply.mentions}
            write_json(cache_path, {"figures": fig_numbers, "tables": tab_numbers, "mentions": decisions,
                                    "mention_texts": {m["mention_id"]: mention_fingerprint(m) for m in mentions},
                                    "captions": {el.get("id"): caption_text(el)[:80] for el in [*figs, *tab_items]}})
        except Degenerate as error:
            print(f"FAILED: reply degenerated twice in {error.section}.{error.field} (call {error.call_id})", file=sys.stderr)
            return 1
        except ModelFailed as error:
            print(f"  links: model failed ({error}); figures stay unnumbered, ambiguous mentions unlinked")

    for m in mentions:
        target = decisions.get(m["mention_id"])
        stats["ambiguous_equations"] += 1
        if target:
            planned.setdefault(m["slot"], []).append((*m["span"], ("disp-formula", target, m["text"])))

    # ---------------- figure mentions
    by_number = unique_numbers({f.get("id"): fig_numbers.get(f.get("id")) for f in fig_items}, "figure")
    tab_by_number = unique_numbers({t.get("id"): tab_numbers.get(t.get("id")) for t in tab_items}, "table")
    custom_els = {el.get("id"): el for el in [*figs_all, *tables_all]}
    custom_numbers = {fid: v["number"] for fid, v in custom_floats.items() if v["number"] and v["label"]}
    custom_by_label: dict[str, dict[str, str]] = {}  # lower-case printed name -> {number: xml id}
    for fid, v in custom_floats.items():   # every declared float claims its name, numbered or not: "Suppl. Fig. 2" is never Figure 2
        if v["label"]:
            custom_by_label.setdefault(v["label"].casefold(), {})
    for fid, num in custom_numbers.items():
        custom_by_label[custom_floats[fid]["label"].casefold()][num] = fid
    for idx, (el, where) in enumerate(slots_list):
        text = el.text if where == "text" else el.tail
        claimed = []   # spans of hand-typed mentions of the document's own float types: never Figure N / Table N
        for s0, e0, own_numbers, nums in custom_mentions(text, custom_by_label):
            claimed.append((s0, e0))
            for s, e, num in nums:
                kind = "table" if custom_floats[own_numbers[num]]["tag"] == "table-wrap" else "fig"
                planned.setdefault(idx, []).append((s, e, (kind, own_numbers[num], num)))
        for m in FIG_RE.finditer(text):
            if any(a <= m.start() < b for a, b in claimed):
                continue
            # first number
            items = [(m.start(3), m.end(3), m.group(3))]
            base = m.end(3)
            for n in re.finditer(NUM, m.group(4)):
                items.append((base + n.start(), base + n.end(), n.group(0)))
            for s, e, num in items:
                if num in by_number:
                    planned.setdefault(idx, []).append((s, e, ("fig", by_number[num], num)))
        for m in TAB_RE.finditer(text):
            if any(a <= m.start() < b for a, b in claimed):
                continue  # "Supplementary Table 2": not Table 2
            items = [(m.start(3), m.end(3), m.group(3))]
            base = m.end(3)
            for n in re.finditer(NUM, m.group(4)):
                items.append((base + n.start(), base + n.end(), n.group(0)))
            for s, e, num in items:
                if num in tab_by_number:
                    planned.setdefault(idx, []).append((s, e, ("table", tab_by_number[num], num)))

    # ---------------- apply all planned links, slot by slot
    for key, items in planned.items():
        el, where = slots_list[key]
        items = sorted(items, key=lambda x: x[0])
        clean = []
        last = -1
        for s, e, info in items:
            if s < last:
                continue
            clean.append((s, e, info))
            last = e
        new = []
        for s, e, info in clean:
            if info[0] == "disp-formula":
                new.append((s, e, xref("disp-formula", info[1], info[2])))
                stats["equation_links"] += 1
            elif info[0] == "fig":
                new.append((s, e, xref("fig", info[1], info[2])))
            elif info[0] == "table":
                new.append((s, e, xref("table", info[1], info[2])))
            elif info[0] == "bib":
                # keep the bracket text, link each number inside it
                text = el.text if where == "text" else el.tail
                inner = text[s:e]
                for n in re.finditer(r"\d+", inner[:len(inner) - len(re.search(r"((?:,\s*[^\[\]]*?)?)\]$", inner).group(1)) - 1]):
                    num = n.group(0)
                    if num in bib_by_label:
                        new.append((s + n.start(), s + n.end(), xref("bibr", bib_by_label[num], num)))
                        stats["bib_links"] += 1
        if new:
            split_slot(el, where, new)

    # figure labels (after linking, so text slots stayed fixed)
    for f in fig_items:
        num = fig_numbers.get(f.get("id"))
        if num and f.find("label") is None:
            lab = etree.Element("label")
            lab.text = f"{style_registry.label_word('figure', 'Figure')} {num}"   # \figurename as the paper prints it (style.json)
            f.insert(0, lab)
            if local(f) == "table-wrap":  # a figure caption on a tabular inside a figure
                strip_kind_prefix(f)

    for fid, num in custom_numbers.items():  # own name and counter: "Supplementary Figure 1"
        el = custom_els[fid]
        if el.find("label") is None:
            lab = etree.Element("label")
            lab.text = f"{custom_floats[fid]['label']} {num}"
            el.insert(0, lab)

    for t in tab_items:
        num = tab_numbers.get(t.get("id"))
        if num and t.find("label") is None:
            # Captionless longtable still steps LaTeX's table counter (so later
            # captions become Table 6 after two bare longtables) but prints no
            # "Table N" in the PDF — do not emit a <label> the printed check
            # would look up (2203.02155).
            if t.find("caption") is None:
                continue
            lab = etree.Element("label")
            lab.text = f"{style_registry.label_word('table', 'Table')} {num}"
            t.insert(0, lab)

    # xrefs to figures and tables made by \ref get the number now; an \autoref keeps its name ("Table ?")
    # a panel prints its own letter: a \ContinuedFloat float continues the letters ((c), (d)), so the letter is the
    # panel's label, not its place in the group (the id suffix)
    panel_labels = {el.get("id"): "".join(el.find("label").itertext()) for el in whole.iter("fig", "table-wrap")
                    if el.get("id") and el.find("label") is not None
                    and el.getparent() is not None and el.getparent().tag in ("fig-group", "table-wrap-group")}
    for x in whole.iter("xref"):
        prefix = pending_number_prefix(x)
        if x.get("ref-type") in ("fig", "table") and prefix is not None:
            num = custom_numbers.get(x.get("rid")) or (fig_numbers if x.get("ref-type") == "fig" else tab_numbers).get(x.get("rid")) or (
                fig_numbers.get(x.get("rid")) if x.get("rid") in {f.get("id") for f in fig_items if local(f) == "table-wrap"} else None)
            sub = re.fullmatch(r"(.+)-([a-z])", x.get("rid") or "")
            if not num and sub and x.get("ref-type") == "fig" and fig_numbers.get(sub.group(1)):
                num = fig_numbers[sub.group(1)] + panel_letter(panel_labels.get(x.get("rid")), sub.group(2))  # sub-figure: "2a"
            elif not num and sub and x.get("ref-type") == "table" and tab_numbers.get(sub.group(1)):
                num = tab_numbers[sub.group(1)] + panel_letter(panel_labels.get(x.get("rid")), sub.group(2))  # sub-table: "2a"
            if num:
                x.text = f"{prefix} {num}" if prefix else num

    parts = {p.get("name"): unparse(p) for p in whole.findall("part")}
    write_text(out / "body.xml", pretty_fragment(parts.pop("body")))  # indented for people; text unchanged
    write_json(out / "front_parts.json", {k[len("front-"):]: v for k, v in parts.items() if k.startswith("front-")})
    back = {}
    for k, v in parts.items():
        if k.startswith("back-"):
            frag = parse(v)
            back[k[len("back-"):]] = [etree.tostring(c, encoding="unicode").replace(f' xmlns:xlink="{XLINK}"', "").replace(f' xmlns:mml="{MML}"', "") for c in frag]
    write_json(out / "back_parts.json", back)
    write_json(out / "links.json", {**stats, "figure_numbers": fig_numbers, "table_numbers": tab_numbers, "decisions": decisions,
                                    "custom_floats": custom_floats, "float_numbering": numbering})
    print(f"OK: {stats['equation_links']} equation links ({mention_summary(mentions, missing, asked_mentions)}), "
          f"{len(fig_numbers)}/{len(fig_items)} figures and {len(tab_numbers)}/{len(tab_items)} tables numbered "
          f"({len(tables) - len(tab_items)} tabular(s) take no table number), "
          f"{stats['figure_mentions']} figure mentions, "
          f"{stats['bib_links']} hand-typed citations linked -> {rel(out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
