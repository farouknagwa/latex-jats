#!/usr/bin/env python3
"""Prove nothing was lost: compare the source inventory with the final JATS.

Most checks are deterministic. For a paper with a PDF, pdf_heading_recall also
sends every page to the model as an image (8 pages per call by default;
--unsure-pages-only sends only the pages code is unsure about). pipeline.py
--update does not re-ask fidelity: an identical request is replayed; a new
PDF, prompt or mode asks again. --recall-only exits 0 (pass), 1 (hard miss)
or 3 (a model call was refused).

Every check counts something in the LaTeX source and finds it again in the
article XML. Content dropped on purpose (a printed table of contents, layout
commands, front-matter text that is not metadata) is listed with the stage
and reason that dropped it, and only that is excused.

Checks:
    words       every word of the source text appears in the JATS as often
    formulas    every formula is present, its tex-math identical to the source TeX
    citations   every \\cite became a link to an existing reference
    references  every bibliography entry is a <ref> whose text equals the entry
    figures     figures, images and captions
    tables      tables
    footnotes   footnotes
    headings    headings (as sections, appendix, acknowledgements)
    heading_commands  finder vs digest: unlocated calls, used names missing from the table
    pdf_heading_recall  every PDF page (default) listed headings vs page text and XML
    front_dupes custom-meta is in the front-matter source and not a duplicate of a held field
    xref_form  disp-formula xref parentheses vs the PDF (confirmed mismatches only)
    pdf_outline heading levels vs the PDF's outline (informational, never fails)
    pdf_words   stretches of PDF words missing from the XML (advisory, never fails)
    raw         no unconverted LaTeX left
    schema      valid against JATS 1.4 DTD and XSD

Output: 13_fidelity/fidelity.json, 13_fidelity/fidelity_report.html
"""

from __future__ import annotations

import argparse
import html
import os
import re
import shutil
import subprocess
import sys
from collections import Counter
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lxml import etree  # noqa: E402

import front as front_mod  # noqa: E402
import inventory  # noqa: E402
from src.common import DEFAULT_MODEL, THINKING_LEVELS, final_xml_sha256, INPUT_DIR, need, paper_dir, read_json, rel, stage_dir, write_json, write_text  # noqa: E402
from src import digest_forms  # noqa: E402
from src.jats_walk import fold_dotless, label_kinds  # noqa: E402
from src.bibtex import ARXIV_IN_TEXT  # noqa: E402
from src.texutil import (  # noqa: E402
    appendices_end, appendices_last, collect_macros, norm_tex, read_arg, scan_math, split_document, strip_comments, unwrap_tex, words,
)
from src.config import SCHEMA, thinking_for  # noqa: E402
from src import pdf_labels  # noqa: E402
from src import pdf_outline, pdf_words  # noqa: E402
from src import integrity as integrity_mod  # noqa: E402
import links as links_mod  # noqa: E402
from src.integrity import ExcuseReason  # noqa: E402
from body import LEAK_RX  # noqa: E402


MML = "http://www.w3.org/1998/Math/MathML"


# Glyphs a symbol-command mark may print as (the converters differ: \\ast is * or ∗).
_MARK_GLYPHS = {
    "star": {"\u22c6"}, "ast": {"*", "\u2217"}, "dagger": {"\u2020"}, "dag": {"\u2020"},
    "ddagger": {"\u2021"}, "ddag": {"\u2021"}, "S": {"\u00a7"}, "P": {"\u00b6"}, "circ": {"\u2218"},
    "bullet": {"\u2022", "\u2219"}, "prime": {"\u2032"}, "sharp": {"\u266f"}, "flat": {"\u266d"},
    "natural": {"\u266e"}, "diamond": {"\u22c4"}, "|": {"\u2016", "\u2225"},
}


def script_mark_matches(el, tex: str) -> bool:
    """A <sup>/<sub> standing for an inline formula prints what its TeX says, read here and not
    by src/script_marks: ^ for sup and _ for sub, the script's characters once braces, spaces and
    an empty base `{}` are dropped (- as - or the minus sign), a symbol command by its glyph,
    and every Latin letter in <italic> as math mode prints it."""
    t = re.sub(r"\s+", "", tex or "")
    if t.startswith("{}"):
        t = t[2:]
    name = el.tag.rsplit("}", 1)[-1]
    if not t or t[0] != {"sup": "^", "sub": "_"}.get(name):
        return False
    body = t[1:]
    if body.startswith("{") and body.endswith("}"):
        body = body[1:-1]
    got = re.sub(r"\s+", "", "".join(el.itertext()))
    cmd = re.fullmatch(r"\\([A-Za-z]+|.)", body)
    if cmd:
        return got in _MARK_GLYPHS.get(cmd.group(1), set())
    if not body or re.search(r"[\\{}^_]", body) or got.replace("\u2212", "-") != body:
        return False
    for node in el.xpath(".//text()"):
        holder = node.getparent() if not node.is_tail else node.getparent().getparent()
        if re.search(r"[A-Za-z]", node) and (holder is None or holder.tag.rsplit("}", 1)[-1] != "italic"):
            return False
    return True


def title_formula_count(title) -> int:
    """Inline formulas in a section title, a script-mark <sup>/<sub> (CO$_2$) included."""
    from src.script_marks import is_jats_script_mark
    return len(title.findall(".//inline-formula")) + sum(
        1 for el in title.iter("sup", "sub") if is_jats_script_mark(el))


def formula_placement(root, formula_tokens: dict) -> tuple[list, list, list, int]:
    """(absent, changed, duplicated, with MathML) for the source's formula tokens in the JATS.

    A formula is found by its token id on disp-formula / inline-formula, or on a script-mark
    <sup>/<sub> (src/script_marks). A formula's tex-math must equal the token's TeX (a formula that
    lost its tex-math is changed); a script mark must print its TeX (script_mark_matches)."""
    from src.script_marks import is_jats_script_mark
    by_id = {}
    for el in root.iter("{*}disp-formula", "{*}inline-formula", "{*}sup", "{*}sub",
                        "disp-formula", "inline-formula", "sup", "sub"):
        if el.get("id") and not any(a.tag == "ref-list" for a in el.iterancestors()):
            if el.tag.rsplit("}", 1)[-1] in ("sup", "sub") and not is_jats_script_mark(el):
                continue
            tm = el.find(".//tex-math")
            tex_out = unwrap_tex("".join(tm.itertext())) if tm is not None else None
            by_id[el.get("id")] = (tex_out, el.find(f".//{{{MML}}}math") is not None, el)
    absent, changed, duplicated, mathml = [], [], [], 0
    for t, d in formula_tokens.items():
        fid = t[5:-1].lower()
        hits = [v for k, v in by_id.items() if k == fid or k.endswith("-" + fid)]
        if not hits:
            absent.append(t)
            continue
        if len(hits) > 1:
            duplicated.append(t)
        tex_out, has_mml, el = hits[0]
        if is_jats_script_mark(el):
            if not script_mark_matches(el, d["tex"]):
                changed.append(t)
        elif tex_out != d["tex"]:
            changed.append(t)
        mathml += has_mml
    return absent, changed, duplicated, mathml


def _fn_norm(t: str) -> str:
    # Drop pandoc/texmath dump wrappers that can appear inside footnote prose
    # (e.g. 1512: 3$\times$ -> 3\documentclass...\end{document}×).
    t = re.sub(
        r"\\documentclass(?:\[[^\]]*\])?\{minimal\}.*?\\end\{document\}",
        " ",
        t,
        flags=re.S,
    )
    return " ".join(re.findall(r"\w+", t.casefold()))


def _fn_soft_match(src: str, xml: str) -> bool:
    """True when src equals xml, xml contains src, or src words are an in-order subsequence of
    xml words (cite/fig numbers and TeX dumps may insert). An XML note that is only a part of
    the source note is not a match: words were lost (REVIEW 2.8)."""
    if not src or not xml:
        return False
    if src == xml or src in xml:
        return True
    sw, xw = src.split(), xml.split()
    i = 0
    for w in xw:
        if i < len(sw) and w == sw[i]:
            i += 1
    return i == len(sw)


def front_footnote_texts(front: dict) -> set[str]:
    """Normalised texts of footnotes the front stage kept as metadata (other_metadata,
    permissions, author notes, keywords, funding)."""
    front_texts = {_fn_norm(x.get("text", "")) for k in ("other_metadata", "permissions", "unused") for x in front.get(k, [])}
    front_texts |= {_fn_norm(n) for a in front.get("authors", []) for n in a.get("notes", [])}
    if front.get("keywords"):  # \footnote{Keywords: a, b} -> <kwd-group>
        front_texts.add(_fn_norm(" ".join([front.get("keywords_title") or ""] + list(front["keywords"]))))
        front_texts.add(_fn_norm(" ".join(front["keywords"])))
    if (front.get("funding") or {}).get("statement"):
        front_texts.add(_fn_norm(front["funding"]["statement"]))
    front_texts.discard("")
    return front_texts


def xml_words(root) -> Counter:
    texts = root.xpath("//text()[not(ancestor::*[local-name()='tex-math']) and not(ancestor::*[namespace-uri()=$m])"
                       " and not(ancestor::*[local-name()='mixed-citation'])]", m=MML)
    # a reference reads as its printed text: tags inside it do not split words
    # (<year>2018</year>a is "2018a" as printed: 1910.10683)
    cites = ["".join(str(t) for t in c.xpath(".//text()[not(ancestor::*[local-name()='tex-math']) and not(ancestor::*[namespace-uri()=$m])]", m=MML))
             for c in root.xpath("//*[local-name()='mixed-citation']")]
    return words(" ".join([str(t) for t in texts] + cites))


def clean(label: str) -> str:
    return " ".join(label.split()).rstrip(". ")


def compact_label_found(needle: str, compact: str) -> bool:
    """True when whitespace-stripped `needle` occurs in compact PDF text as a whole number.

    `Theorem1` must not match inside `Theorem1.5` or `Theorem11`.
    """
    if not needle:
        return True
    for m in re.finditer(re.escape(needle), compact):
        after = compact[m.end():]
        if after[:1].isdigit():
            continue
        if after.startswith(".") and len(after) > 1 and after[1].isdigit():
            continue
        return True
    return False



_BACK_TITLES = re.compile(
    r"^(?:statements?\s+and\s+declarations?|declarations?|competing\s+interests?|"
    r"conflicts?\s+of\s+interest|data\s+availability(?:\s+statement)?|"
    r"code\s+availability|ethics(?:\s+approval)?|funding|"
    r"acknowledg?ements?)$",
    re.I,
)



def check_footnotes_identity(inv: dict, root, front: dict,
                               flat_tex: str | None = None,
                               pdf_text: str | None = None) -> dict:
    """CHK-08: every source footnote text is present; no unexcused extra XML fn.
    Labels checked against the N-10 document counter when flat_tex is given.
    PDF footnote marks are compared as a warning (never fails the check)."""
    src = [_fn_norm(x) for x in inv.get("footnote_texts", []) if _fn_norm(x)]
    # XML fn texts (all fn elements); strip label-only prefix by taking <p> children when present
    xml_texts = []
    for fn in root.findall(".//fn"):
        ps = fn.findall("p")
        if ps:
            text = " ".join("".join(p.itertext()) for p in ps)
        else:
            # drop <label> text
            parts = []
            for child in fn:
                tag = child.tag.split("}")[-1] if isinstance(child.tag, str) else ""
                if tag == "label":
                    continue
                parts.append("".join(child.itertext()))
            text = " ".join(parts) if parts else "".join(fn.itertext())
        n = _fn_norm(text)
        if n:
            xml_texts.append(n)
    front_texts = front_footnote_texts(front)
    # Source footnotes kept only in front metadata count as placed
    remaining_src = []
    for s in src:
        if s in front_texts:
            continue
        remaining_src.append(s)
    missing = []
    pool = list(xml_texts)
    for s in remaining_src:
        if s in pool:
            pool.remove(s)
            continue
        # soft match: substring or word-subsequence (cite/fig nums, TeX dumps)
        hit = None
        for i, x in enumerate(pool):
            if _fn_soft_match(s, x):
                hit = i
                break
        if hit is not None:
            pool.pop(hit)
        else:
            missing.append(s[:80])
    # extras: allowlist documented rules (\url→fn already in source; \thanks in author-notes)
    extras_full = []
    for x in pool:
        if x in front_texts:
            continue
        extras_full.append(x)
    extras = [x[:80] for x in extras_full]
    # Count path (legacy detail) still reported
    fns_body = [fn for fn in root.findall(".//fn-group/fn")
                if not any((a.tag.split("}")[-1] if "}" in (a.tag or "") else a.tag) == "title-group"
                           for a in fn.iterancestors())]
    in_front = sum(1 for t in inv.get("footnote_texts", []) if _fn_norm(t) in front_texts)
    detail = (f"source: {inv.get('footnotes')}, JATS: {len(fns_body)}"
              + (f" + {in_front} kept in front matter" if in_front else "")
              + (f"; missing {len(missing)}" if missing else "")
              + (f"; extra {len(extras)}" if extras else ""))
    ok = not missing and not extras
    # count-explained pass: extras that might be \\thanks author-notes duplication.
    # A truncated extra (a proper part of a front note) is a lost word (REVIEW 2.8).
    count_ok = len(fns_body) + in_front == inv.get("footnotes")
    if not ok and count_ok and not missing:
        truncated = [x for x in extras_full
                     if any(x != ft and _fn_soft_match(x, ft) for ft in front_texts)]
        if not truncated:
            ok = True
            detail += " (extras excused by count match)"
    data = {"missing": missing[:10], "extra": extras[:10]}
    label_mismatches = []
    pdf_warn = []
    if flat_tex:
        try:
            from src.float_counters import footnote_label_plan
            plan = footnote_label_plan(flat_tex)
        except Exception as e:
            plan = None
            data["label_plan_error"] = str(e)
        if plan is not None:
            def _lab(fn):
                labs = ["".join(lab.itertext()) for lab in fn.findall("label")]
                return labs[0] if labs else ""
            def _fid(fn):
                return fn.get("id") or ""
            # maketitle-scope ids: title-fn*, title-note*, author-notes an*
            title_xml = []
            for fn in root.findall(".//author-notes/fn"):
                lab = _lab(fn)
                if lab:
                    title_xml.append(lab)
            for fn in root.findall(".//fn"):
                fid = _fid(fn)
                if fid.startswith("title-fn") or fid.startswith("title-note"):
                    lab = _lab(fn)
                    if lab:
                        title_xml.append(lab)
            # main: abstract-fn* then body fn* in document order (fn-group)
            main_xml = []
            for fn in root.findall(".//fn-group/fn"):
                fid = _fid(fn)
                if fid.startswith("title-fn") or fid.startswith("title-note"):
                    continue
                if fid.startswith("abstract-fn") or fid.startswith("fn"):
                    main_xml.append(_lab(fn))
            # abstract footnotes often live in back fn-group with id abstract-fn*
            # Prefer ids: abstract-fn* then fn* in numeric order already in tree order
            if title_xml != plan.title_labels:
                # allow plan longer if unused; fail when XML disagrees on shared prefix
                n = min(len(title_xml), len(plan.title_labels))
                if title_xml[:n] != plan.title_labels[:n] or len(title_xml) > len(plan.title_labels):
                    label_mismatches.append(
                        f"title/thanks labels xml={title_xml} plan={plan.title_labels}")
            if main_xml != plan.main_labels:
                n = min(len(main_xml), len(plan.main_labels))
                if main_xml[:n] != plan.main_labels[:n] or len(main_xml) != len(plan.main_labels):
                    label_mismatches.append(
                        f"abstract/body labels xml={main_xml[:12]}{'…' if len(main_xml)>12 else ''} "
                        f"plan={plan.main_labels[:12]}{'…' if len(plan.main_labels)>12 else ''}")
            data["labels_xml_title"] = title_xml
            data["labels_xml_main"] = main_xml
            data["labels_plan_title"] = plan.title_labels
            data["labels_plan_main"] = plan.main_labels
            if label_mismatches:
                # Plan: identity/count = error; N-10 labels + PDF marks = warn (day one).
                # Do not quarantine on label mismatch alone (1406/1409 arabic vs fnsymbol
                # before assemble replay; 1404/36326 non-\thanks author-notes).
                data["label_mismatches"] = label_mismatches
                detail += "; LABEL(warn) " + "; ".join(label_mismatches)
            # PDF marks: warn only
            if pdf_text and plan.uses_fnsymbol and plan.title_labels:
                # crude: look for the first title mark near start of PDF text
                head = pdf_text[:4000]
                expect = plan.title_labels[0]
                if expect == "*" and "*" not in head and "∗" not in head:
                    pdf_warn.append("PDF head has no '*' mark for title fnsymbol")
                elif expect == "*" and ("*" in head or "∗" in head):
                    # informational only — does not raise warn severity
                    data.setdefault("pdf_fn_notes", []).append(
                        "PDF head shows '*' (fnsymbol) as expected")
            for w in plan.warnings:
                pdf_warn.append(w)
    if pdf_warn:
        data["pdf_fn_warn"] = pdf_warn
        detail += "; PDF/fn notes: " + "; ".join(pdf_warn[:3])
    elif data.get("pdf_fn_notes"):
        detail += "; PDF/fn notes: " + "; ".join(data["pdf_fn_notes"][:3])

    # Callout order: body fn xref rid sequence vs source \footnote order (1:1).
    callout_problems = []
    if flat_tex and root is not None:
        body = root.find(".//{*}body")
        if body is None:
            body = root
        xml_rids = []
        for xref in body.findall(".//{*}xref"):
            if xref.get("ref-type") != "fn":
                continue
            rid = (xref.get("rid") or "").strip()
            if rid:
                xml_rids.append(rid.split()[0])
        src = flat_tex
        begin = re.search(r"\\begin\s*\{\s*document\s*\}", src)
        if begin:
            src = src[begin.end():]
        src_marks = list(re.finditer(r"\\(?:footnote|footnotemark)\b", src))
        data["fn_xref_rids"] = xml_rids
        data["fn_source_mark_n"] = len(src_marks)

        def _fn_num(rid: str):
            m = re.search(r"(\d+)$", rid)
            return int(m.group(1)) if m else None

        nums = [_fn_num(r) for r in xml_rids]
        if (
            xml_rids
            and len(src_marks) == len(xml_rids)
            and all(n is not None for n in nums)
            and len(set(xml_rids)) == len(xml_rids)
        ):
            if nums != sorted(nums):
                callout_problems.append(
                    f"body fn xref order {xml_rids} is not source footnote order"
                )
        data["fn_callout_problems"] = callout_problems

    # Label↔id swap detection: digit labels are a permutation of fn-id numbers
    # (same multiset, different order). A uniform offset (fn1→"2", fn2→"3", …)
    # is a document-counter quirk and must NOT fail clean papers (1512).
    label_id_problems = []
    if root is not None:
        pairs = []
        for fn in root.findall(".//{*}fn"):
            fid = fn.get("id") or ""
            lab_el = fn.find("{*}label")
            lab = "".join(lab_el.itertext()).strip() if lab_el is not None else ""
            m = re.match(r"^(?:abstract-)?fn(\d+)$", fid)
            if m and lab.isdigit():
                pairs.append((int(m.group(1)), int(lab), fid, lab))
        if len(pairs) >= 2:
            id_nums = [p[0] for p in pairs]
            lab_nums = [p[1] for p in pairs]
            if sorted(lab_nums) == sorted(id_nums) and lab_nums != id_nums:
                label_id_problems = [f"{fid} label={lab!r}" for _, _, fid, lab in pairs if True]
                # keep only those that disagree
                label_id_problems = [f"{fid} label={lab!r}" for i, l, fid, lab in pairs if i != l]
        if label_id_problems:
            data["label_id_mismatches"] = label_id_problems
            detail += "; LABEL/ID mismatch " + ", ".join(label_id_problems[:5])

    # Mark vs note: the mark printed at a callout (<xref> text) is the label of the note it opens.
    # Two labels swapped, or a note relabelled, leaves the marks in the text behind (REVIEW 2.10).
    mark_problems = []
    if root is not None:
        fn_labels = {}
        for fn in root.iter("{*}fn", "fn"):
            lab_el = fn.find("{*}label")
            if fn.get("id") and lab_el is not None:
                fn_labels[fn.get("id")] = " ".join("".join(lab_el.itertext()).split())
        for xref in root.iter("{*}xref", "xref"):
            if xref.get("ref-type") not in ("fn", "author-notes"):
                continue
            mark = " ".join("".join(xref.itertext()).split())
            rids = (xref.get("rid") or "").split()
            if mark and len(rids) == 1 and rids[0] in fn_labels and fn_labels[rids[0]] != mark:
                mark_problems.append(f"mark {mark!r} opens {rids[0]} labelled {fn_labels[rids[0]]!r}")
    if mark_problems:
        data["mark_label_mismatches"] = mark_problems[:20]
        detail += "; MARK/LABEL mismatch " + ", ".join(mark_problems[:5])

    data["missing"] = missing[:10]
    data["extra"] = extras[:10]
    hard_fn = (not ok) or bool(callout_problems) or bool(label_id_problems) or bool(mark_problems)
    if hard_fn:
        ok = False
        data["level"] = "error"
        if callout_problems:
            detail += "; " + callout_problems[0]
    elif label_mismatches or pdf_warn:
        data["level"] = "warn"
    else:
        data["level"] = "info"
    return check("footnotes", ok, detail, data)


_APPENDIX_DECL = re.compile(r"\\appendix(?![A-Za-z@])|\\begin\s*\{appendices\}")


def _titles_only_after_appendices_end(flat_tex: str) -> set[str]:
    r"""Normalised heading titles that stand in the source only AFTER the `\end{appendices}` of a closed
    `\begin{appendices}` and nowhere else: the appendix region ended there, what follows is body text again (the walker
    keeps those sections in the body, texutil.appendices_end), so a declaration title among them is rightly in `<body>`.
    A paper with a plain `\appendix` (no end) or no closed environment has none."""
    text = strip_comments(flat_tex or "")
    beg = re.search(r"\\begin\s*\{appendices\}", text)
    end = appendices_end(text, beg.start()) if beg else None
    if end is None:
        return set()
    before, after = set(), set()
    for m in inventory.HEADING_RE.finditer(text):
        _opt, i = read_arg(text, m.end(), optional=True)
        arg, _ = read_arg(text, i)
        plain = re.sub(r"\s+", " ", unwrap_tex(arg or "")).strip().casefold()
        (after if m.start() > end else before).add(plain)
    return after - before


def check_placement(flat_tex: str, root) -> dict:
    """CHK-11: post-appendix declaration sections must sit in <back> (FIX-07). The appendix starts at `\\appendix` or at
    `\\begin{appendices}` (the appendix package); sections after the `\\end{appendices}` that closes the latter are body
    text again and are not asked to move."""
    if not _APPENDIX_DECL.search(flat_tex or ""):
        return check("placement", True, "no \\appendix or \\begin{appendices} in source")
    back_again = _titles_only_after_appendices_end(flat_tex)
    body_bad = []
    for sec in root.findall(".//body//sec"):
        title_el = sec.find("title")
        if title_el is None:
            continue
        title = "".join(title_el.itertext()).strip()
        plain = re.sub(r"\s+", " ", title).casefold()
        if _BACK_TITLES.match(plain) and plain not in back_again:
            body_bad.append(title)
    # also: every top-level back sec after app is fine; we only fail body misplacement
    ok = not body_bad
    detail = ("ok" if ok else f"declaration sec(s) still in body: {body_bad}")
    return check("placement", ok, detail, {"level": "info" if ok else "error", "problems": body_bad})



def check(name: str, ok: bool, detail: str, data=None) -> dict:
    return {"check": name, "ok": bool(ok), "detail": detail, **({"data": data} if data is not None else {})}


XREF_WORD_RE = re.compile(
    r"(?:\b(Tables?|Tabs?\.|Figures?|Figs?\.|Eqs?\.|Equations?|Sections?|Secs?\.|Algorithms?|Alg\.|"
    r"Theorems?|Thm\.|Lemmas?|Propositions?|Prop\.|Corollary|Definition)|(§))\s*$"
)
XREF_WORD_MAP = {
    "table": "table", "tables": "table", "tab.": "table", "tabs.": "table",
    "figure": "fig", "figures": "fig", "fig.": "fig", "figs.": "fig",
    "eq.": "disp-formula", "eqs.": "disp-formula", "equation": "disp-formula", "equations": "disp-formula",
    "section": "sec", "sections": "sec", "sec.": "sec", "secs.": "sec", "§": "sec",
    "algorithm": "statement", "algorithms": "statement", "alg.": "statement",
    "theorem": "statement", "theorems": "statement", "thm.": "statement",
    "lemma": "statement", "lemmas": "statement", "proposition": "statement", "propositions": "statement",
    "prop.": "statement", "corollary": "statement", "definition": "statement",
}


def check_label_kind(flat_tex: str, walk_labels: dict | None, root=None, theorem_envs=()) -> dict:
    """Compare each \\label's source environment scope against its registered JATS type in walk_report.
    Fails only when a source-proven table or figure label is registered as another type (e.g. sec).
    Word-before-xref mismatches and equation/statement scope differences are informational notes."""
    if walk_labels is None or not isinstance(walk_labels, dict):
        return check("label_kind", False, "NOT CHECKED: walk_report has no labels",
                     {"level": "error", "mismatches": [], "notes": ["no walk_report labels"]})
    src_kinds = label_kinds(flat_tex, theorem_envs)
    mismatches: list[str] = []
    notes: list[str] = []
    compared = unknown = 0
    for key, info in walk_labels.items():
        got = (info or {}).get("type")
        src = src_kinds.get(key)
        if src is None:
            unknown += 1
            continue
        compared += 1
        if src in ("table", "fig") and got != src:
            mismatches.append(f"\\label{{{key}}} is in a {src} in the source, but registered as {got} ({info.get('id')})")
        elif src != got:
            notes.append(f"\\label{{{key}}}: source env {src}, registered as {got} ({info.get('id')})")
    if root is not None:
        for x in root.iter("xref"):
            rtype = x.get("ref-type") or ""
            if rtype not in ("table", "fig", "disp-formula", "sec", "statement"):
                continue
            prev = x.getprevious()
            before = (prev.tail if prev is not None else (x.getparent().text if x.getparent() is not None else "")) or ""
            m = XREF_WORD_RE.search(before.replace("\u00a0", " "))
            if not m:
                continue
            word = m.group(1) or m.group(2)
            expect = XREF_WORD_MAP.get(word.lower())
            if expect and expect != rtype:
                notes.append(f"{word} before <xref ref-type=\"{rtype}\" rid=\"{x.get('rid')}\">{''.join(x.itertext())}</xref> (expected {expect})")
    ok = not mismatches
    detail = (f"{compared} label(s) compared, {unknown} unknown scope; {len(mismatches)} mismatch(es)"
              + (f": {'; '.join(mismatches[:5])}" if mismatches else "")
              + (f"; {len(notes)} note(s)" if notes else ""))
    return check("label_kind", ok, detail, {"level": "error" if mismatches else "info",
                                            "compared": compared, "unknown": unknown,
                                            "mismatches": mismatches, "notes": notes[:100]})


def _plain_seq(text: str) -> str:
    return " " + " ".join(re.findall(r"\w+", (text or "").casefold())) + " "


def check_front_dupes(root, src_latex: str) -> dict:
    """Fail when a <custom-meta> value is missing from the front-matter source, or equals a
    held author-notes / affiliation / funding-statement without a second source copy."""
    src_seq = _plain_seq(src_latex)
    held = []
    for p in root.xpath("//*[local-name()='author-notes']//*[local-name()='p']"):
        held.append(_plain_seq("".join(p.itertext())))
    for aff in root.xpath("//*[local-name()='aff']"):
        bits = []
        for t in aff.xpath(".//text()"):
            parent = t.getparent()
            if parent is not None and (parent.tag.split("}")[-1] if "}" in parent.tag else parent.tag) == "label":
                continue
            bits.append(str(t))
        held.append(_plain_seq("".join(bits)))
    for fs in root.xpath("//*[local-name()='funding-statement']"):
        held.append(_plain_seq("".join(fs.itertext())))
    held = [h for h in held if h.strip()]

    missing, dupes = [], []
    n = 0
    for meta in root.xpath("//*[local-name()='custom-meta']"):
        vals = meta.xpath("./*[local-name()='meta-value']")
        val = "".join(vals[0].itertext()) if vals else ""
        s = _plain_seq(val)
        if not s.strip():
            continue
        n += 1
        src_n = len(re.findall("(?=" + re.escape(s) + ")", src_seq)) if s.strip() else 0
        if src_n == 0:
            # Brace-split emails / URLs: tokens appear in order even when \texttt splits
            # the source (2106 group email). Still counts as present in the front source.
            looks_contact = bool(
                re.search(r"[\w.+\-]+@[\w.\-]+", val)
                or re.search(r"https?://|\bgithub\.com/", val, re.I)
                or ("@" in val and "{" in val)
            )
            if looks_contact:
                toks = [t for t in re.findall(r"[a-z0-9][a-z0-9._+\-]{1,}", s)
                        if t not in {"com", "org", "edu", "net", "www", "http", "https"}]
                pos = 0
                ok_tok = bool(toks) and len(toks) >= 2
                if ok_tok:
                    for t in toks:
                        j = src_seq.find(t, pos)
                        if j < 0:
                            ok_tok = False
                            break
                        pos = j + len(t)
                if ok_tok:
                    src_n = 1
            if src_n == 0:
                missing.append(val[:80])
                continue
        held_n = sum(1 for h in held if h == s)
        if held_n and src_n <= held_n:
            dupes.append(val[:80])
    ok = not missing and not dupes
    detail = (f"{n} custom-meta value(s); {len(dupes)} duplicate(s) of a held note/affiliation/funding"
              + (f": {'; '.join(dupes[:5])}" if dupes else "")
              + (f"; {len(missing)} not in the front-matter source" if missing else ""))
    return check("front_dupes", ok, detail,
                 {"level": "error" if not ok else "info", "duplicates": dupes, "missing": missing})


_BARE_DOI = re.compile(r"(?:doi:?\s*)?(10\.\d{4,9}/\S+)", re.I)


def _citation_text_outside_ids(cite) -> str:
    """Citation text excluding <pub-id>, <ext-link> and <uri> (those already hold the id)."""
    bits = []
    for t in cite.xpath(".//text()"):
        parent = t.getparent()
        # lxml reports the element a tail belongs to as the text's parent: the text after
        # </pub-id> is outside it, so start from that element's own parent
        if getattr(t, "is_tail", False) and parent is not None:
            parent = parent.getparent()
        skip = False
        while parent is not None and parent is not cite:
            tag = parent.tag.split("}")[-1] if "}" in (parent.tag or "") else parent.tag
            if tag in ("pub-id", "ext-link", "uri"):
                skip = True
                break
            parent = parent.getparent()
        if not skip:
            bits.append(str(t))
    # element-citation fields are separate words (REVIEW 1.9); mixed-citation is printed text
    tag = cite.tag.split("}")[-1] if isinstance(cite.tag, str) else ""
    return (" " if tag == "element-citation" else "").join(bits)


def check_ref_ids(root) -> dict:
    """Fail when an arXiv id or DOI is printed in a <ref> outside <pub-id>/<ext-link>/<uri>
    and that ref has no pub-id of the matching type."""
    leaks = []
    n = 0
    for ref in root.xpath("//*[local-name()='ref-list']/*[local-name()='ref']"):
        rid = ref.get("id") or ""
        cites = [c for c in ref if (c.tag.split("}")[-1] if "}" in (c.tag or "") else c.tag)
                 in ("mixed-citation", "element-citation")]
        if not cites:
            continue
        cite = cites[0]
        n += 1
        has = {el.get("pub-id-type") for el in cite.xpath(".//*[local-name()='pub-id']")}
        text = _citation_text_outside_ids(cite)
        if "arxiv" not in has:
            for m in ARXIV_IN_TEXT.finditer(text):
                leaks.append(f"{rid}: {m.group(2)}")
        if "doi" not in has:
            for m in _BARE_DOI.finditer(text):
                leaks.append(f"{rid}: {m.group(1).rstrip('.,;')}")
    ok = not leaks
    detail = (f"{n} ref(s); {len(leaks)} identifier(s) printed outside pub-id/ext-link/uri"
              + (f": {'; '.join(leaks[:8])}" if leaks else ""))
    return check("ref_ids", ok, detail, {"level": "error" if leaks else "info", "leaks": leaks})


def check_xref_form(root, compact: str) -> dict:
    """Compare each disp-formula xref plus its neighbours with the PDF compact text.

    Fails only on a confirmed mismatch: our form is absent and the form with one
    pair of parentheses added or removed is present. Otherwise info."""
    confirmed, notes = [], []
    n = 0
    for x in root.iter("xref"):
        if x.get("ref-type") != "disp-formula":
            continue
        n += 1
        xref_text = "".join(x.itertext())
        prev = x.getprevious()
        before = (prev.tail if prev is not None else (x.getparent().text if x.getparent() is not None else "")) or ""
        after = x.tail or ""
        before_c = re.sub(r"\s+", "", before)[-12:]
        after_c = re.sub(r"\s+", "", after)[:3]
        xref_c = re.sub(r"\s+", "", xref_text)
        ctx = before_c + xref_c + after_c
        alts = [before_c + "(" + xref_c + ")" + after_c]
        if xref_c.startswith("(") and xref_c.endswith(")") and len(xref_c) > 2:
            alts.append(before_c + xref_c[1:-1] + after_c)
        if ctx in compact:
            continue
        if any(a in compact for a in alts):
            confirmed.append(f"{x.get('rid')}:{xref_text}")
        else:
            notes.append(f"{x.get('rid')}:{xref_text}")
    ok = not confirmed
    detail = (f"{n} disp-formula xref(s); {len(confirmed)} confirmed parenthesis mismatch(es)"
              + (f": {'; '.join(confirmed[:8])}" if confirmed else "")
              + (f"; {len(notes)} ambiguous" if notes else ""))
    return check("xref_form", ok, detail,
                 {"level": "error" if confirmed else "info", "confirmed": confirmed, "notes": notes[:100]})


_STRUCT_STY_REASONS = {
    "structural/front/cite/ref/font name", "counter printer", "name command", "name contains @",
}


def check_sty_macros(root, mac: dict, flat_tex: str) -> dict:
    """Fail when an accepted .sty macro survives unexpanded, or is also defined in the .tex."""
    accepted = mac.get("sty_macros") or {}
    blob = " ".join(str(t) for t in root.xpath("//text()"))
    leftovers, also_tex = [], []
    tex_names = set(collect_macros(flat_tex)[0]) if flat_tex else set()
    for name in accepted:
        if re.search(r"\\" + re.escape(name) + r"(?![A-Za-z])", blob):
            leftovers.append(name)
        if name in tex_names:
            also_tex.append(name)
    info = [f"{u.get('name')}: {u.get('reason')}" for u in (mac.get("sty_report") or {}).get("used", [])
            if u.get("status") == "rejected" and u.get("reason") not in _STRUCT_STY_REASONS]
    ok = not leftovers and not also_tex
    detail = (f"{len(accepted)} accepted .sty macro(s); {len(leftovers)} unexpanded, "
              f"{len(also_tex)} also defined in the .tex"
              + (f"; {len(info)} rejected used (info)" if info else ""))
    return check("sty_macros", ok, detail,
                 {"level": "error" if not ok else "info", "leftovers": leftovers,
                  "also_defined_in_tex": also_tex, "rejected_used": info[:50]})


def _xml_algo_outline(list_el) -> dict:
    """Outline of one top-level <list list-content='algorithm'> tree in JATS XML."""
    def depth_of(el) -> int:
        sub_lists = [c for c in el.xpath("./list-item/list[@list-content='algorithm']")]
        return 1 + max((depth_of(s) for s in sub_lists), default=0)

    all_lists = [list_el] + list(list_el.xpath(".//list[@list-content='algorithm']"))
    all_items = list(list_el.xpath(".//list-item"))
    has_order = any((l.get("list-type") or "") == "order" for l in all_lists)
    labeled = sum(1 for it in all_items if it.find("label") is not None and "".join(it.find("label").itertext()).strip())
    return {"items": len(all_items), "max_depth": depth_of(list_el), "has_order": has_order, "labeled_items": labeled}


def check_algorithm(flat_tex: str, root, drops_data: dict | None = None) -> dict:
    """Compare source algorithmic pseudocode blocks (count, nesting depth, [n] line numbering)
    against XML <list list-content='algorithm'> trees, and fail loud on unsupported algorithm2e."""
    from src.latexfix import _ALGO_ENV, algorithmic_outline, detect_unsupported_pseudocode
    from src.texutil import drop_dead_code, split_document, strip_comments
    clean = drop_dead_code(strip_comments(split_document(flat_tex)[1] if re.search(r"\\begin\s*\{document\}", flat_tex) else flat_tex))
    unsupported = list((drops_data or {}).get("unsupported_pseudocode") or detect_unsupported_pseudocode(flat_tex))
    from src import algo2e
    found = [(m.start(), algorithmic_outline(m.group(3), m.group(2))) for m in _ALGO_ENV.finditer(clean)]
    # the floats written with algorithm2e (src/algo2e.py reads the simple forms): their steps, nesting and numbering too
    found += [(f["start"], f["outline"]) for f in algo2e.floats(clean, algo2e.Setup.from_flat(flat_tex))[0] if not f["problems"]]
    src_algos = [a for _pos, a in sorted(found, key=lambda t: t[0]) if a["items"] > 0]
    top_lists = [
        el for el in root.findall(".//list[@list-content='algorithm']")
        if not any(a.tag == "list" and a.get("list-content") == "algorithm" for a in el.iterancestors())
    ] if root is not None else []
    xml_algos = [_xml_algo_outline(el) for el in top_lists]
    legacy_order = (
        len(root.xpath(".//statement[@content-type='algorithm']//list[@list-type='order']"))
        if root is not None else 0
    )
    problems: list[str] = []
    if unsupported:
        problems.append("unsupported pseudocode: " + ", ".join(unsupported))
    if legacy_order:
        problems.append(f"{legacy_order} algorithm list(s) use list-type=\"order\"")
    if len(src_algos) != len(xml_algos):
        problems.append(f"source has {len(src_algos)} algorithmic block(s), JATS has {len(xml_algos)}")
    for idx, (s, x) in enumerate(zip(src_algos, xml_algos), start=1):
        if s.get("unbalanced"):
            problems.append(f"algorithm {idx}: unbalanced block commands in source")
        if s["items"] != x["items"]:
            problems.append(f"algorithm {idx}: source has {s['items']} steps, JATS has {x['items']}")
        if s["max_depth"] != x["max_depth"]:
            problems.append(f"algorithm {idx}: source nesting depth {s['max_depth']}, JATS {x['max_depth']}")
        if x["has_order"]:
            problems.append(f"algorithm {idx}: uses list-type=\"order\"")
        if bool(s["every"]) != (x["labeled_items"] > 0):
            problems.append(f"algorithm {idx}: source numbering [{s['every'] or 'none'}] vs {x['labeled_items']} labeled JATS items")
        elif s["every"] and s["numbered_items"] != x["labeled_items"]:
            problems.append(f"algorithm {idx}: expected {s['numbered_items']} numbered lines, got {x['labeled_items']}")
    if not src_algos and not xml_algos and not problems:
        return check("algorithm", True, "no algorithms in source", {"level": "info", "problems": []})
    detail = (
        f"{len(src_algos)} algorithm(s) in source, {len(xml_algos)} in JATS"
        + (f" (depths {[x['max_depth'] for x in xml_algos]}, steps {[x['items'] for x in xml_algos]})" if xml_algos else "")
        + (f"; {len(problems)} problem(s): {'; '.join(problems[:5])}" if problems else "; nesting and numbering match")
    )
    return check("algorithm", not problems, detail,
                 {"level": "error" if problems else "info", "problems": problems,
                  "source": src_algos, "xml": xml_algos})


def _label_words(kind: str) -> list[str]:
    """The words the paper's own \\figurename / \\tablename print (03_latex_digest/style.json) and the names of its own float
    environments ("Supplementary Figure"), blanks removed like the PDF text the printed check compares with; none without a
    verified row."""
    from src import style  # noqa: PLC0415
    return [re.sub(r"\s+", "", w) for w in style.label_words(kind) + style.custom_float_words()]


def _pdf_cite_mode(pdf_text: str | None, n_refs: int) -> tuple[str, str]:
    """Detect ('numeric' | 'authoryear' | 'unknown', reason) from the PDF text."""
    if not pdf_text or len(pdf_text.strip()) < 200 or n_refs <= 0:
        return "unknown", "no PDF text"
    from src import style  # noqa: PLC0415  (the heading the paper's \\refname / \\bibname prints, e.g. "Literatur")
    own = style.reference_heading("")
    heading = "References|REFERENCES|Bibliography|BIBLIOGRAPHY" + (f"|{re.escape(own)}|{re.escape(own.upper())}" if own else "")
    matches = list(re.finditer(r"^[ \t]*(?:[0-9IVXLC]+\.?\s+)?(?:" + heading + r")\s*$", pdf_text, re.M))
    ref_sec = pdf_text[matches[-1].end():] if matches else pdf_text[int(len(pdf_text) * 0.65):]
    lines = [ln.strip() for ln in ref_sec.splitlines() if ln.strip()]
    found_nums = 0
    pos = 0
    for k in range(1, n_refs + 1):
        pat = re.compile(rf"^(?:\[\s*{k}\s*\]|{k}\.)(?:\s|$)")
        for j in range(pos, len(lines)):
            if pat.match(lines[j]):
                found_nums += 1
                pos = j + 1
                break
    if n_refs >= 1 and found_nums / n_refs >= 0.8:
        return "numeric", f"{found_nums}/{n_refs} numbered reference lines in PDF"
    if found_nums == 0:
        ay_hits = len(re.findall(
            r"\([A-Z][A-Za-zÀ-ÖØ-öø-ÿ\-]+(?:\s+et\s+al\.?|\s+(?:and|&)\s+[A-Z][A-Za-zÀ-ÖØ-öø-ÿ\-]+)?,\s*(?:19|20)\d{2}[a-z]?",
            pdf_text,
        ))
        if ay_hits >= 3:
            return "authoryear", f"0 numbered reference lines and {ay_hits} parenthetical author-year mentions in PDF"
    return "unknown", f"{found_nums}/{n_refs} numbered reference lines in PDF"


def check_cite_style(refs_data: dict, root, pdf_text: str | None = None) -> dict:
    """Compare detector cite_style (S), PDF reference signal (P), and XML labels/citations (X).
    Fails on a decisive contradiction or structured-ref authoryear mismatch; notes when P is unknown."""
    refs = (refs_data or {}).get("refs") or []
    if not refs:
        return check("cite_style", True, "no references", {"level": "info", "problems": [], "notes": []})
    style = (refs_data or {}).get("cite_style") or {}
    s_mode = style.get("mode", "unknown")
    s_open = style.get("open", "[")
    evidence = style.get("evidence") or []
    p_mode, p_reason = _pdf_cite_mode(pdf_text, len(refs))

    ref_labels = ["".join(el.itertext()).strip() for el in root.findall(".//ref-list/ref/label")] if root is not None else []
    xml_all_digits = bool(ref_labels) and all(l.isdigit() for l in ref_labels)
    bibr_texts = ["".join(x.itertext()).strip() for x in root.findall(".//xref[@ref-type='bibr']")] if root is not None else []
    bibr_all_digits = bool(bibr_texts) and all(t.isdigit() for t in bibr_texts)

    xml_open = None
    if root is not None:
        for x in root.findall(".//xref[@ref-type='bibr']"):
            if x.getprevious() is not None and x.getprevious().tag == "xref":
                continue
            prev = x.getprevious()
            before = (prev.tail if prev is not None else (x.getparent().text if x.getparent() is not None else "")) or ""
            m = re.search(r"([(\[{<])\s*$", before)
            if m:
                xml_open = m.group(1)
                break

    problems: list[str] = []
    notes: list[str] = []
    structured = any(r.get("element") for r in refs)
    if structured and s_mode == "authoryear" and xml_all_digits:
        problems.append("author-year labels unavailable for structured references")
    if s_mode in ("numeric", "authoryear") and p_mode in ("numeric", "authoryear") and s_mode != p_mode:
        problems.append(f"detector mode is {s_mode!r} ({'; '.join(evidence[:2]) or 'no evidence'}), but PDF is {p_mode!r} ({p_reason})")
    if s_mode in ("numeric", "super"):
        if ref_labels and not xml_all_digits:
            problems.append(f"mode is {s_mode!r}, but XML <ref><label>s are not numeric (e.g. {ref_labels[0]!r})")
        if bibr_texts and not bibr_all_digits:
            # \citeauthor / author-form xrefs legitimately carry author_label text in numeric mode
            # (1705.07874v2: Shrikumar et al. / Young / Štrumbelj and Kononenko).
            author_forms: dict[str, set[str]] = {}
            for r in refs:
                rid = r.get("id") or ""
                if not rid:
                    continue
                labels = {str(r.get(k) or "").strip() for k in ("author_label", "full_author_label")}
                labels.discard("")
                if labels:
                    author_forms[rid] = labels
            bad = ""
            if root is not None:
                for x in root.findall(".//xref[@ref-type='bibr']"):
                    t = "".join(x.itertext()).strip()
                    if not t or t.isdigit() or x.get("specific-use") == "cite-alias":
                        continue
                    rid = x.get("rid") or ""
                    allowed = set()
                    for part in rid.split():
                        allowed |= author_forms.get(part, set())
                    if t not in allowed:
                        bad = t
                        break
            else:
                bad = next((t for t in bibr_texts if not t.isdigit()), "")
            if bad:
                problems.append(f"mode is {s_mode!r}, but XML <xref ref-type='bibr'> carries {bad!r}")
    elif s_mode == "authoryear":
        if ref_labels and xml_all_digits and not structured:
            problems.append("mode is 'authoryear', but XML <ref><label>s are numeric")
        if bibr_texts and bibr_all_digits:
            problems.append("mode is 'authoryear', but XML <xref ref-type='bibr'> texts are numeric")
        if s_open and xml_open and s_open != xml_open:
            problems.append(f"style expects {s_open!r} brackets, but XML citations open with {xml_open!r}")
    if s_mode == "unknown":
        notes.append("not compared: citation style mode is unknown")
    if p_mode == "unknown":
        notes.append(f"not compared against PDF ({p_reason})")

    ev_str = f" [{'; '.join(evidence[:2])}]" if evidence else ""
    detail = (
        f"style={s_mode}{ev_str}, PDF={p_mode} ({p_reason}), XML labels={'numeric' if xml_all_digits else 'text'}"
        + (f"; {len(problems)} problem(s): {'; '.join(problems[:4])}" if problems else "")
        + (f"; {'; '.join(notes)}" if notes and not problems else "")
    )
    return check("cite_style", not problems, detail,
                 {"level": "error" if problems else "info", "mode": s_mode, "pdf_mode": p_mode,
                  "evidence": evidence, "problems": problems, "notes": notes})


CITE_IN_MATH_RE = re.compile(r"\\cite[a-zA-Z]*\*?\s*(?:\[[^\]]*\]\s*)*\{([^{}]*)\}")



def mixed_citation_compare_text(mc) -> str:
    """Plain text of mixed-citation for fidelity compare.

    N-14: <tex-math> holds a PMC document wrapper; use unwrap_tex so the
    comparison sees the same TeX fragment that pandoc put in references.json.
    """
    if mc is None:
        return ""
    parts: list[str] = []

    def walk(el):
        tag = el.tag.split("}")[-1] if isinstance(el.tag, str) else ""
        if tag == "tex-math":
            parts.append(unwrap_tex("".join(el.itertext())))
            return
        if isinstance(el.tag, str) and el.tag.startswith("{http://www.w3.org/1998/Math/MathML}"):
            return  # the MathML twin of the tex-math just read: its tokens are not printed text twice
        if el.text:
            parts.append(el.text)
        for child in el:
            walk(child)
            if child.tail:
                parts.append(child.tail)

    walk(mc)
    return "".join(parts)



def cite_keys_in(tex: str) -> list[str]:
    """The \\cite keys written inside one formula's TeX."""
    return [k.strip() for m in CITE_IN_MATH_RE.findall(tex) for k in m.split(",") if k.strip()]


# an author / affiliation mark written as math in the author block (\\name Noam Shazeer$^*$):
# the front stage reads it into the author list; it never becomes a formula token
MARK_TEX_RE = re.compile(r"\^\s*(?:\{\s*)?(?:\*|\\(?:dagger|ddagger|star|ast|S|P|sharp|natural|flat)|[A-Za-z0-9]{1,3}|[,\s])+\s*\}?"
                         r"|\\(?:dagger|ddagger|star|ast)")


def front_mark_formulas(pid: str, inv: dict, formula_tokens: dict, front: dict) -> int:
    """Source formulas that are author marks in the front region (before front's region_end) and
    have no token: counted as read by the front stage, not lost (1910.10683: three $^*$)."""
    end = int(front.get("region_end") or 0)
    if end <= 0:
        return 0
    flat = stage_dir(pid, "sources", create=False) / "main_flat.tex"
    if not flat.exists():
        return 0
    region = split_document(flat.read_text(encoding="utf-8"))[1][:end]
    in_region = Counter(norm_tex(s.inner) for s in scan_math(region))
    source = Counter([d["tex"] for d in inv["display_math"]] + list(inv["inline_math"]))
    placed = Counter(d["tex"] for d in formula_tokens.values())
    n = 0
    for tex, k in (source - placed).items():
        if MARK_TEX_RE.fullmatch(tex.strip()):
            n += min(k, in_region.get(tex, 0))
    return n



def check_unused_excuses(front: dict, flat_tex: str, root) -> dict:
    """CHK-03: every front.unused entry must classify; custom-meta values must not be prose."""
    problems = []
    captions = integrity_mod.source_captions(flat_tex)
    held = []
    for a in front.get("authors") or []:
        held.append(" ".join(filter(None, [a.get("given_names") or a.get("given"), a.get("surname")])))
        held.extend(a.get("notes") or [])
    for aff in front.get("affiliations") or []:
        held.append(aff.get("text") or " ".join(str(v) for v in aff.values() if isinstance(v, str)))
    if (front.get("funding") or {}).get("statement"):
        held.append(front["funding"]["statement"])
    xml_texts = [" ".join(root.itertext())] if root is not None else None
    for u in front.get("unused") or []:
        cls = integrity_mod.classify_unused(
            u.get("text", ""), u.get("reason", ""),
            region=flat_tex, held_texts=held, captions=captions, xml_texts=xml_texts,
        )
        if cls is None:
            problems.append(f"unused not classified: {u.get('text', '')[:60]!r} ({u.get('reason')!r})")
        elif cls == ExcuseReason.FLOAT_CAPTION and xml_texts:
            # Fidelity: caption must also appear in body XML
            bag = " ".join(xml_texts).casefold()
            if u.get("text", "").casefold() not in bag and not all(
                w.casefold() in bag for w in (u.get("text") or "").split()[:8]
            ):
                problems.append(f"float-caption unused not found in body XML: {u.get('text', '')[:60]!r}")
    # custom-meta prose rule (N-11 / CHK-03)
    prose_rx = re.compile(r"[.!?]\s*$")
    verb_rx = re.compile(r"\b(?:is|are|was|were|be|been|being|have|has|had|do|does|did|"
                         r"will|would|shall|should|can|could|may|might|must|"
                         r"thank|propose|present|show|provide|describe)\b", re.I)
    for cm in root.findall(".//{*}custom-meta") if root is not None else []:
        val_el = cm.find("{*}meta-value")
        if val_el is None:
            continue
        val = " ".join(val_el.itertext()).strip()
        toks = re.findall(r"[A-Za-z]+", val)
        if len(toks) >= 8 and (prose_rx.search(val) or verb_rx.search(val)):
            problems.append(f"custom-meta prose value: {val[:80]!r}")
    return check("unused_excuses", not problems,
                 f"{len(front.get('unused') or [])} unused; {len(problems)} CHK-03 problem(s)"
                 + (f": {problems[0]}" if problems else ""),
                 {"level": "error" if problems else "info", "problems": problems})


def check_authors(front: dict, flat_tex: str, root) -> dict:
    """CHK-06: author count + order (thanks/footnote stripped); aff map warn."""
    problems = []
    notes = []
    authors = front.get("authors") or []
    # strip thanks/footnote from a front-ish region of the flat source
    region = re.sub(r"\\(?:thanks|footnote)\s*\{(?:[^{}]|\{[^{}]*\})*\}", " ", flat_tex or "")
    # an e-mail address is not where an author is named (\emailAdd{bengio@..} before \author put "bengio" first)
    region = re.sub(r"[\w.+-]+(?:\\_[\w.+-]*)*@[\w-]+(?:\.[\w-]+)+", " ", region)
    positions = []
    for a in authors:
        given = (a.get("given_names") or a.get("given") or "").strip()
        surname = (a.get("surname") or "").strip()
        full = f"{given} {surname}".strip()
        pos = -1
        if full:
            m = re.search(re.escape(full), region, re.I)
            if m:
                pos = m.start()
        if pos < 0 and surname:
            # word-boundary surname only; still prefer author-block hits later in source
            m = re.search(rf"\b{re.escape(surname)}\b", region, re.I)
            if m:
                pos = m.start()
        if pos < 0:
            notes.append(f"advice: author not located in source: {full or surname}")
        positions.append(pos)
    located = [p for p in positions if p >= 0]
    if located != sorted(located):
        problems.append("author order does not match source appearance")
    # count vs XML contrib authors
    xml_authors = root.findall(".//{*}contrib-group/{*}contrib[@contrib-type='author']") if root is not None else []
    if not xml_authors:
        xml_authors = [c for c in (root.findall(".//{*}contrib") if root is not None else [])
                       if c.get("contrib-type") in (None, "author")]
    if authors and xml_authors and len(authors) != len(xml_authors):
        problems.append(f"author count mismatch: front {len(authors)} vs XML {len(xml_authors)}")
    # CP4: XML contrib order must follow source appearance (catches swap-author mutation)
    if root is not None and xml_authors:
        xml_pos = []
        for c in xml_authors:
            sn = c.find(".//{*}surname")
            if sn is None or not (sn.text or "").strip():
                continue
            surname = sn.text.strip()
            m = re.search(rf"\b{re.escape(surname)}\b", region, re.I)
            xml_pos.append(m.start() if m else -1)
        xml_located = [p for p in xml_pos if p >= 0]
        if len(xml_located) >= 2 and xml_located != sorted(xml_located):
            problems.append("XML author order does not match source appearance")
        # Primary order check: front.json vs XML contrib order. TeX-region surname
        # search misses unicode/macro names (Veličković vs Veli\v{c}kovi\'{c}).
        def _fold_name(s: str) -> str:
            import unicodedata
            s = unicodedata.normalize("NFKD", s or "")
            s = "".join(ch for ch in s if not unicodedata.combining(ch))
            return re.sub(r"[^a-z0-9]+", "", s.casefold())
        front_keys = []
        for a in authors:
            sn = _fold_name(a.get("surname") or "")
            gn = _fold_name(a.get("given_names") or a.get("given") or "")
            if sn:
                front_keys.append((sn, gn))
        xml_keys = []
        for c in xml_authors:
            sn_el = c.find(".//{*}surname")
            gn_el = c.find(".//{*}given-names")
            sn = _fold_name(sn_el.text if sn_el is not None else "")
            gn = _fold_name(gn_el.text if gn_el is not None else "")
            if sn:
                xml_keys.append((sn, gn))
        if front_keys and xml_keys and len(front_keys) == len(xml_keys) and front_keys != xml_keys:
            if sorted(front_keys) == sorted(xml_keys) or (
                sorted(k[0] for k in front_keys) == sorted(k[0] for k in xml_keys)
                and [k[0] for k in front_keys] != [k[0] for k in xml_keys]
            ):
                problems.append("XML author order does not match front/source author list")
    # affiliation mapping: warn only
    aff_warn = []
    xml_affs = root.findall(".//{*}aff") if root is not None else []
    if authors and xml_affs == [] and any(a.get("aff_ids") or a.get("affiliations") for a in authors):
        aff_warn.append("authors have affiliations but XML has no <aff>")
    detail = (f"{len(authors)} authors; {len(problems)} order/count problem(s)"
              + (f": {problems[0]}" if problems else "")
              + (f"; aff warn: {aff_warn[0]}" if aff_warn else ""))
    # CP4: affiliation mapping promoted to error after 0-FP shadow on acceptance set
    aff_err = bool(aff_warn)
    ok = not problems and not aff_err
    level = "error" if (problems or aff_err) else "info"
    return check("authors", ok, detail,
                 {"level": level,
                  "problems": problems, "aff_warnings": aff_warn, "notes": notes})


def check_tex_leaks(root) -> dict:
    """CHK-09: tight TeX-internals leak regex + hidden markup on XML prose."""
    problems = []
    if root is None:
        return check("tex_leaks", True, "no root", {"level": "info"})
    # prose text nodes excluding tex-math / MathML
    for t in root.xpath(
        ".//text()[not(ancestor::*[local-name()='tex-math']) "
        "and not(ancestor::*[namespace-uri()=$m])]",
        m="http://www.w3.org/1998/Math/MathML",
    ):
        s = str(t)
        if LEAK_RX.search(s):
            problems.append(f"leak: {s.strip()[:80]!r}")
    # hidden markup
    for el in root.iter():
        if not isinstance(el.tag, str):
            continue
        style = el.get("style") or ""
        if re.search(r"display\s*:\s*none|visibility\s*:\s*hidden", style, re.I):
            problems.append(f"hidden style on <{etree.QName(el).localname}>: {style[:60]!r}")
        ln = etree.QName(el).localname
        if ln in ("hidden", "template"):
            problems.append(f"hidden element <{ln}>")
    return check("tex_leaks", not problems,
                 f"{len(problems)} leak/hidden problem(s)" + (f": {problems[0]}" if problems else ""),
                 {"level": "error" if problems else "info", "problems": problems[:20]})


def check_author_note_marks(root, pdf_text: str | None) -> dict:
    """REVIEW 1.7: a visible author-note xref mark must sit next to that author's name
    in the PDF. A mark with no neighbour was invented (* or 1 when the class prints none)."""
    if not pdf_text:
        return check("author_note_marks", True, "no PDF text", {"level": "info"})
    head = re.sub(r"\s+", " ", pdf_text[:12000])
    bad = []
    for contrib in root.findall(".//{*}contrib"):
        if (contrib.get("contrib-type") or "author") != "author":
            continue
        surname = " ".join("".join(s.itertext()) for s in contrib.findall(".//{*}surname")).strip()
        marks = ["".join(x.itertext()).strip() for x in contrib.findall("{*}xref")
                 if x.get("ref-type") == "author-notes"]
        marks = [m for m in marks if m]
        if not marks or not surname:
            continue
        for m in marks:
            alts = ("*", "∗") if m in ("*", "∗") else (m,)
            if any(re.search(re.escape(surname) + r".{0,16}" + re.escape(a), head) for a in alts):
                continue
            bad.append(f"{surname} mark {m!r} is not next to the name in the PDF")
    return check("author_note_marks", not bad,
                 f"{len(bad)} invented author-note mark(s)"
                 + (f": {'; '.join(bad[:6])}" if bad else ""),
                 {"level": "error" if bad else "info", "bad": bad})


def check_enumerator_xrefs(root, source_counts: dict | None = None) -> dict:
    """CHK-10: same links.enumerator_rule on disp-formula xrefs of the final XML (warn).

    source_counts (target id → how many \\ref/\\eqref the source writes to it): a target linked no
    more often than the source links it has only source links, which are not hand-typed numbers
    and are never judged (REVIEW 1.8: "(28) and (29) hold trivially" written with \\eqref)."""
    bad = []
    if root is None:
        return check("enumerator_xrefs", True, "no root", {"level": "info"})
    xrefs = root.findall(".//{*}xref[@ref-type='disp-formula']")
    if source_counts is not None:
        per_rid = Counter(x.get("rid") or "" for x in xrefs)
        xrefs = [x for x in xrefs if per_rid[x.get("rid") or ""] > source_counts.get(x.get("rid") or "", 0)]
    for xref in xrefs:
        # the same block text links.py judged when it made (or skipped) the link
        context = links_mod.block_context(xref, "element")
        if context is None:
            continue
        # "(3)" as the xref text, or "(<xref>3</xref>)" with the brackets around it
        m = links_mod.EQ_RE.match(context[0], context[1]) or (
            links_mod.EQ_RE.match(context[0], context[1] - 1) if context[1] else None)
        if m and links_mod.enumerator_rule(context[0], m):
            bad.append(f"{m.group(0)} -> {xref.get('rid') or ''}")
    # Dedup
    bad = sorted(set(bad))
    # warn level (error only after shadow — CP4)
    return check("enumerator_xrefs", True,  # warn: do not fail the paper yet
                 f"{len(bad)} enumerator-like disp-formula xref(s)"
                 + (f": {', '.join(bad[:8])}" if bad else " (none)"),
                 {"level": "warn" if bad else "info", "bad": bad})


def _recall_only(pid: str, args) -> int:
    from src import heading_pages, llm  # noqa: PLC0415
    xml_path = Path(args.xml) if args.xml else paper_dir(pid) / f"{pid}.xml"
    if not xml_path.exists():
        print(f"FAILED: no XML {xml_path}", file=sys.stderr)
        return 1
    root = etree.parse(str(xml_path), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot()
    pdf = INPUT_DIR / f"{pid}.pdf"
    try:
        rec = heading_pages.run_recall(
            pid, root, pdf, unsure_only=args.unsure_pages_only,
            model=args.model, thinking=args.thinking_level, write_marker=False,
        )
    except llm.BudgetStop as err:
        k, n = getattr(err, "recall_at", (1, 1))
        print(f"FAIL   pdf_heading_recall  not compared: stopped at call {k} of {n} (call refused)")
        return 3
    except (llm.ModelFailed, llm.Degenerate) as err:
        print(f"FAIL   pdf_heading_recall  {err}")
        return 1
    print(f"  {'PASS' if rec['ok'] else 'FAIL'}  pdf_heading_recall {rec['detail']}")
    return 0 if rec["ok"] else 1


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking-level", default=thinking_for("heading_pages"), choices=THINKING_LEVELS)
    parser.add_argument("--no-model", action="store_true")
    parser.add_argument("--recall-only", action="store_true")
    parser.add_argument("--xml")
    parser.add_argument("--unsure-pages-only", action="store_true")
    args = parser.parse_args()
    digest_forms.register_for_paper(args.paper_id)  # texutil: the document's own code environments are verbatim
    if args.no_model:
        os.environ["LATEX_JATS_NO_MODEL"] = "1"
    pid = args.paper_id
    if args.recall_only:
        return _recall_only(pid, args)

    final = paper_dir(pid) / f"{pid}.xml"
    if not final.exists():
        final = need(stage_dir(pid, "assemble", create=False) / f"{pid}.xml", "assemble")
    root = etree.parse(str(final), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot()

    inv = inventory.build(pid)  # recomputed: always the current reading of the source
    tokens = read_json(stage_dir(pid, "normalize", create=False) / "tokens.json")
    drops = read_json(stage_dir(pid, "normalize", create=False) / "drops.json")["drops"]
    front = read_json(stage_dir(pid, "front", create=False) / "front.json")
    flat_path = stage_dir(pid, "sources", create=False) / "main_flat.tex"
    flat_tex = flat_path.read_text(encoding="utf-8") if flat_path.exists() else ""
    refs_data = read_json(stage_dir(pid, "references", create=False) / "references.json")
    refs = refs_data["refs"]
    cite_style_dict = refs_data.get("cite_style") or {}
    c_open = cite_style_dict.get("open") or "["
    c_close = cite_style_dict.get("close") or "]"
    walk = read_json(stage_dir(pid, "body", create=False) / "walk_report.json")
    validation_path = stage_dir(pid, "validate", create=False) / "validation.json"
    results = []

    # digest first: words excuses heading short titles; later checks need heading_commands
    _mac_path = stage_dir(pid, "latex_digest", create=False) / "latex_digest.json"
    try:
        _macros = read_json(_mac_path)
    except Exception:
        _macros = None
    if _macros is None:
        results.append(check("latex_digest", False, f"missing or unreadable {_mac_path}"))
        _macros = {}
    from latex_digest import load_heading_commands  # noqa: PLC0415
    heading_commands = load_heading_commands(pid)

    # ---- words
    source = Counter(inv["words"])
    excused = Counter()
    excused_list = []
    _held_for_cls = []
    for _a in front.get("authors") or []:
        _held_for_cls.append(" ".join(filter(None, [_a.get("given_names") or _a.get("given"), _a.get("surname")])))
        _held_for_cls.extend(_a.get("notes") or [])
    for _aff in front.get("affiliations") or []:
        _held_for_cls.append(_aff.get("text") or " ".join(str(v) for v in _aff.values() if isinstance(v, str)))
    if (front.get("funding") or {}).get("statement"):
        _held_for_cls.append(front["funding"]["statement"])
    _caps = integrity_mod.source_captions(flat_tex)
    for u in front.get("unused", []):
        cls = integrity_mod.classify_unused(
            u.get("text", ""), u.get("reason", ""),
            held_texts=_held_for_cls, captions=_caps,
        )
        if cls is None:
            excused_list.append({"stage": "front", "text": u["text"], "reason": u.get("reason"),
                                 "refused": True})
            continue
        excused += words(u["text"])
        excused_list.append({"stage": "front", "text": u["text"], "reason": u["reason"],
                             "class": getattr(cls, "value", str(cls))})
    for d in drops:
        if d.get("excuse") is False:  # the inventory already leaves this out of the source words: excusing it
            continue                  # as well could hide a real loss of the same word elsewhere
        excused += words(d["text"])
        excused_list.append({"stage": "normalize", "text": d["text"][:200], "reason": d["reason"]})
    from src.headings import find_headings as _finder_headings, short_title_excuses  # noqa: PLC0415
    _preamble_w, _body_w, _ = split_document(flat_tex) if flat_tex else ("", "", 0)
    for _item in short_title_excuses(
        _finder_headings(_body_w, _macros if _macros else None, flat=flat_tex or None)
    ):
        excused += words(_item["text"])
        excused_list.append(_item)
    got = xml_words(root)
    missing = source - got - excused
    results.append(check("words", not missing and sum(source.values()) > 0,
                         f"{sum(source.values())} source words; {sum(missing.values())} missing" if missing
                         else "no words read from the source (nothing to compare)" if not source
                         else f"all {sum(source.values())} source words present ({sum(excused.values())} excused, listed)",
                         {"missing": dict(missing.most_common(200))}))

    # ---- words_extras (CHK-01); shadow per config.integrity_shadow
    try:
        _cfg = read_json(Path(__file__).resolve().parent / "config.json")
    except Exception:
        _cfg = {}
    _shadow = bool(_cfg.get("integrity_shadow", True))
    _fund = (_cfg.get("funding_statement") or "keep")
    _extras = integrity_mod.check_words_extras(
        pid, root, inv, flat_tex,
        macros=_macros, refs=refs, config=_cfg, drops=drops,
        shadow=_shadow, funding_mode=_fund,
    )
    results.append(_extras)

    # ---- CHK-02 order / CHK-04 float_units / CHK-07 mathml / CHK-11 membership / CHK-14 funding_ack
    _labels = walk.get("labels") if isinstance(walk, dict) else None
    try:
        _structure = read_json(stage_dir(pid, "structure", create=False) / "structure.json")
    except Exception:
        _structure = None
    if not (isinstance(_structure, dict) and isinstance(_structure.get("headings"), list)):
        _structure = None
    _sty_m, _tex_m = inventory.paper_macros(pid, flat_tex)
    flat_order = appendices_last(flat_tex)   # the XML holds a closed \\begin{appendices} after the body: the source is read in that order
    results.append(integrity_mod.check_order(
        root, flat_order, macros=_macros, shadow=_shadow, labels=_labels, as_error=True,
        structure=_structure or {}, heading_commands=heading_commands, refs=refs,
        user_macros={**_sty_m, **_tex_m},
    ))
    results.append(integrity_mod.check_float_units(
        root, flat_tex, inv, shadow=_shadow, cells_as_error=True, labels=_labels,
    ))
    results.append(integrity_mod.check_mathml_numbers(
        root, shadow=_shadow, ordered_as_error=True,
    ))
    results.append(integrity_mod.check_sec_membership(
        flat_tex, root, structure=_structure, shadow=_shadow,
        heading_commands=heading_commands,
    ))
    results.append(integrity_mod.check_funding_ack(root, flat_tex, shadow=_shadow))

    # ---- formulas (N-14: exclude every formula under ref-list; bib math is tex-math-only)
    formula_tokens = {t: d for t, d in tokens.items() if d["kind"] in ("DISP", "INL")}
    absent, changed, duplicated, mathml = formula_placement(root, formula_tokens)
    toc_formulas = sum(d.get("formulas", 0) for d in drops)
    n_source = len(inv["display_math"]) + len(inv["inline_math"]) + inv.get("preamble_title_math", 0)
    marks = front_mark_formulas(pid, inv, formula_tokens, front)
    count_ok = len(formula_tokens) + toc_formulas + marks == n_source
    results.append(check(
        "formulas", not absent and not changed and not duplicated and count_ok,
        f"{n_source} in source = {len(formula_tokens)} placed + {toc_formulas} in dropped TOC copies"
        + (f" + {marks} author/affiliation marks read by the front stage" if marks else "") + "; "
        f"{len(absent)} absent, {len(changed)} changed, {len(duplicated)} placed twice; {mathml} with MathML, {len(formula_tokens) - mathml} tex-math only",
        {"absent": absent, "changed": changed, "duplicated": duplicated}))
    _formulas_path = stage_dir(pid, "formulas", create=False) / "formulas.json"
    if _formulas_path.exists():
        results.append(integrity_mod.check_formula_mathml(
            root, tokens, read_json(_formulas_path), call_logs_dir=paper_dir(pid) / "00_api_call_logs"))
    else:
        results.append(check("formula_mathml", False, f"NOT CHECKED: no {rel(_formulas_path)}"))
    results.append(integrity_mod.check_disp_labels(root, tokens, flat_tex))

    # ---- citations
    cite_tokens = [d for d in tokens.values() if d["kind"] == "CITE"]
    bib_cites = sum(len(re.findall(r"\[\[ref:", r.get("text", ""))) for r in refs)
    unknown = walk.get("unknown_cites", [])
    # a \\cite inside math (\\text{as in \\cite{a,b}} in an align) stays in the tex-math: no link possible there
    math_cites = sum(len(cite_keys_in(d.get("tex", ""))) for d in tokens.values() if d["kind"] in ("DISP", "INL"))
    xref_bibr = len(root.findall(".//xref[@ref-type='bibr']"))
    ok = (len(cite_tokens) + bib_cites + math_cites == len(inv["cites"]) and not unknown
          and xref_bibr >= len(inv["cites"]) - math_cites)
    results.append(check("citations", ok,
                         f"{len(inv['cites'])} \\cite keys in source = {len(cite_tokens)} in text + {bib_cites} inside references"
                         f" + {math_cites} inside formulas; "
                         f"{xref_bibr} bibr links in JATS; {len(unknown)} keys with no reference",
                         {"unknown": unknown}))
    _xref_check = integrity_mod.check_xref_targets(root, flat_tex, refs, walk.get("labels") or {})
    results.append(_xref_check)
    results.append(integrity_mod.check_xref_numbers(root))  # a typed "Fig. 2.1" link shows its target's number
    results.append(integrity_mod.check_style_words(root, flat_tex))  # the words LaTeX prints (style.json) are the words the XML carries

    # ---- references (CHK-05 / FIX-14h / CHK-13 / N-14)
    ref_els = root.findall(".//ref-list/ref")
    refs_by_id = {r.get("id"): r for r in refs if r.get("id")}
    els_by_id = {el.get("id"): el for el in ref_els if el.get("id")}
    src_entries = integrity_mod.load_structured_entries(pid, refs)
    mismatched = []
    ref_field_problems: dict[str, list[str]] = {}
    unicode_lost = []
    for rid, r in refs_by_id.items():
        el = els_by_id.get(rid)
        if el is None:
            mismatched.append(r.get("key") or rid)
            continue
        if r.get("element"):
            # FIX-14h / CHK-05: independent oracle (texutil.tex_text), not latex_to_text
            entry = src_entries.get(r.get("key"))
            lost = integrity_mod.structured_ref_lost(r, entry, el)
            field_problems = integrity_mod.structured_ref_field_problems(entry, el)
            if lost or field_problems:
                mismatched.append(r["key"])
            if field_problems:
                ref_field_problems[r["key"]] = field_problems
            # CHK-13: non-ASCII letters from source must appear in the XML ref
            if entry is not None:
                from src.texutil import tex_text as _tex_text
                fields = entry.get("fields") or {}
                people = entry.get("people") or {}
                src_chunks = []
                for key in integrity_mod.REF_SOURCE_FIELDS:
                    raw = fields.get(key) or ""
                    if not raw:
                        continue
                    if key in ("author", "editor") and people.get(key):
                        continue
                    src_chunks.append(_tex_text(raw))
                for role in ("author", "editor"):
                    for person in people.get(role) or []:
                        for part in ("given", "surname", "prefix", "suffix", "collab"):
                            if person.get(part):
                                src_chunks.append(person[part])
                src_letters = integrity_mod.non_ascii_letters(
                    integrity_mod.fold_dotless_chars(" ".join(src_chunks))
                )
                xml_letters = integrity_mod.non_ascii_letters(
                    integrity_mod.fold_dotless_chars(
                        " ".join(str(t) for t in el.xpath(".//text()"))
                    )
                )
                if src_letters - xml_letters:
                    unicode_lost.append(r["key"])
            continue
        # thebibliography: exact printed text (N-14: unwrap PMC tex-math document wrapper)
        mc = el.find("mixed-citation")
        text = mixed_citation_compare_text(mc)
        expected = re.sub(r"\[\[ref:([^\]]+)\]\]", lambda m: c_open + next((x["label"] for x in refs if x["key"] == m.group(1)), m.group(1)) + c_close, r.get("text", ""))
        if text != fold_dotless(expected):  # the writer folds ı + accent the same way
            mismatched.append(r["key"])
        # CHK-13 on thebibliography text
        src_letters = integrity_mod.non_ascii_letters(integrity_mod.fold_dotless_chars(expected))
        xml_letters = integrity_mod.non_ascii_letters(integrity_mod.fold_dotless_chars(text))
        if src_letters - xml_letters:
            unicode_lost.append(r["key"])
    tagged = sum(1 for r in refs if not r.get("untagged"))
    expected_refs = len(inv["bibitems"]) if inv["bibitems"] else len(refs)
    id_join_ok = set(refs_by_id) == set(els_by_id) and len(ref_els) == expected_refs
    results.append(check("references", id_join_ok and not mismatched,
                         f"{expected_refs} entries in source, {len(ref_els)} <ref> in JATS, {tagged} tagged into fields; "
                         f"{len(mismatched)} with text differing from the source",
                         {"mismatched": mismatched, "field_problems": ref_field_problems}))
    results.append(check("unicode", not unicode_lost,
                         f"{len(unicode_lost)} references lost non-ASCII letters from the source",
                         {"lost": unicode_lost}))

    results.append(check_ref_ids(root))
    pdf_for_cite = INPUT_DIR / f"{pid}.pdf"
    pdf_txt_for_cite = (
        subprocess.run(["pdftotext", str(pdf_for_cite), "-"], capture_output=True, text=True).stdout
        if pdf_for_cite.exists() and shutil.which("pdftotext") else None
    )
    results.append(check_cite_style(refs_data, root, pdf_txt_for_cite))
    results.append(integrity_mod.check_panel_markers(root, flat_tex, labels=_labels, shadow=_shadow,
                                                     pdf_text=pdf_txt_for_cite))

    # ---- figures / tables / footnotes / headings
    all_figs = root.findall(".//fig")
    groups = root.findall(".//fig-group")
    subs = [f for f in all_figs if f.getparent().tag == "fig-group"]
    figs = [f for f in all_figs if f.getparent().tag != "fig-group"] + groups  # numbered floats
    graphics = root.findall(".//graphic") + root.findall(".//inline-graphic")
    graphics = [g for g in graphics if g.get("specific-use") != "web"]  # web PNG beside its original counts once
    captions = [f for f in all_figs + groups if f.find("caption") is not None and "".join(f.find("caption").itertext()).strip()]
    fig_caps = inv.get("figure_captions", inv["captions"])
    # the document's own float environments (\\DeclareFloatingEnvironment, \\newfloat: digest other_definitions)
    # are <fig> too, but not \\begin{figure}: links.json names the XML floats it matched to a source caption in
    # one, and the source must hold exactly that many such captions (same counter reading as links)
    _links_path = stage_dir(pid, "links", create=False) / "links.json"
    _links = read_json(_links_path) if _links_path.exists() else {}
    custom_links = _links.get("custom_floats") or {}
    custom_figs = sum(1 for v in custom_links.values() if v.get("tag") == "fig")
    custom_src = (_links.get("float_numbering") or {}).get("source_custom_captions", len(custom_links))
    custom_ok = custom_src == len(custom_links)
    results.append(check("figures", len(figs) == inv["figures"] + custom_figs and len(graphics) >= len(inv["graphics"])
                         and len(captions) >= fig_caps and len(subs) >= inv.get("subfigures", 0) and custom_ok,
                         f"source: {inv['figures']} figures"
                         + (f" + {custom_src} in own float environments ({custom_figs} as figures)" if custom_src or custom_links else "")
                         + f", {len(inv['graphics'])} images, {fig_caps} figure captions, "
                         f"{inv.get('subfigures', 0)} sub-figures; "
                         f"JATS: {len(figs)} figures ({len(groups)} fig-group with {len(subs)} sub-figures), {len(graphics)} graphics, "
                         f"{len(captions)} captions; {sum(1 for f in figs if f.find('label') is not None)} numbered"))
    results.append(integrity_mod.check_graphics(root, flat_order))
    tables = root.findall(".//table")
    results.append(check("tables", len(tables) >= inv["tabulars"], f"source: {inv['tabulars']} tabular, JATS: {len(tables)} <table>"))
    # CHK-08 (+N-11): identity of footnote texts; labels vs N-10 plan; PDF marks warn
    _flat_for_fn = stage_dir(pid, "sources", create=False) / "main_flat.tex"
    _flat_tex_fn = _flat_for_fn.read_text(encoding="utf-8") if _flat_for_fn.exists() else ""
    results.append(check_footnotes_identity(
        inv, root, front, flat_tex=_flat_tex_fn, pdf_text=pdf_txt_for_cite))
    results.append(check_author_note_marks(root, pdf_txt_for_cite))
    secs = (len(root.findall(".//body//sec[title]")) + len(root.findall(".//back//app"))
            + len(root.findall(".//back//app//sec[title]")) + sum(1 for a in root.findall(".//back/ack") if a.get("specific-use") != "environment")   # an acknowledgements block (src/ackblocks.py) has no heading to count
            + sum(1 for s in root.findall(".//back//sec[title]") if not s.xpath("ancestor::app")))  # FIX-07 post-appendix <back><sec>
    dropped_heads = sum(1 for d in drops if d["what"] == "heading")
    front_heads = sum(1 for h in read_json(stage_dir(pid, "structure", create=False) / "structure.json").get("headings", [])
                      if h["start"] < front.get("region_end", 0))
    from src.headings import find_headings as finder_headings  # noqa: PLC0415
    _preamble, _body, _ = split_document(flat_tex) if flat_tex else ("", "", 0)
    finder_n = len(finder_headings(_body, _macros if _macros else None, flat=flat_tex or None))
    results.append(check("headings", secs + dropped_heads + front_heads == finder_n,
                         f"finder: {finder_n}; inventory literal: {len(inv['headings'])}; "
                         f"JATS: {secs} titled sections, {dropped_heads} dropped, {front_heads} in front matter"))

    # ---- formulas in headings (a title that lost its "$3$" still has all its words)
    struct = read_json(stage_dir(pid, "structure", create=False) / "structure.json")
    kept = [h for h in struct.get("headings", []) if h.get("role") != "drop" and h["start"] >= front.get("region_end", 0)]
    lost_titles = [h["title"] for h in kept if len(scan_math(h.get("title_latex", ""))) < len(scan_math(h["title"]))]
    src_title_math = sum(len(scan_math(h["title"])) for h in kept)
    jats_title_math = sum(title_formula_count(t) for t in root.iter("title")
                          if t.getparent() is not None and t.getparent().tag in ("sec", "app", "ack"))
    results.append(check("titles", not lost_titles and jats_title_math >= src_title_math,
                         f"{src_title_math} formulas in {len(kept)} source headings, {jats_title_math} in JATS section titles; "
                         f"{len(lost_titles)} headings lost a formula", {"lost": lost_titles}))

    # ---- raw leftovers
    raw_left = root.findall(".//named-content[@content-type='unconverted-latex']")
    results.append(check("raw", not raw_left and not walk.get("problems"),
                         f"{len(raw_left)} unconverted LaTeX nodes; {len(walk.get('problems', []))} walker problems",
                         {"problems": walk.get("problems", [])[:50]}))

    # ---- label scope vs registered JATS type
    flat_path = stage_dir(pid, "sources", create=False) / "main_flat.tex"
    flat_tex = flat_path.read_text(encoding="utf-8") if flat_path.exists() else ""
    mac_path = stage_dir(pid, "latex_digest", create=False) / "latex_digest.json"
    mac_json = _macros if _macros else {}
    results.append(check_sty_macros(root, mac_json, flat_tex))
    thm_envs = [t["env"] for t in (mac_json.get("theorems", []) if mac_json else []) if t.get("env")]
    results.append(check_label_kind(flat_tex, walk.get("labels") if "labels" in walk else None, root, thm_envs))
    drops_full = read_json(stage_dir(pid, "normalize", create=False) / "drops.json")
    results.append(check_algorithm(flat_tex, root, drops_full))
    results.append(check_placement(flat_tex, root))

    structure_json = read_json(stage_dir(pid, "structure", create=False) / "structure.json")
    unlocated_h = structure_json.get("unlocated_heading_commands") or []
    unused_h = structure_json.get("unused_heading_commands") or []
    table_names = {r.get("name") for r in (_macros.get("heading_commands") or []) if r.get("name")}
    used_missing = sorted({h.get("via") for h in structure_json.get("headings") or []
                           if h.get("via") and h.get("via") not in table_names})
    hc_ok = not unlocated_h and not used_missing
    hc_detail = (f"unlocated={unlocated_h or 'none'}; used-missing-from-table={used_missing or 'none'}"
                 + (f"; unused (info): {unused_h}" if unused_h else ""))
    results.append(check("heading_commands", hc_ok, hc_detail,
                         {"level": "error" if not hc_ok else "info",
                          "unlocated": unlocated_h, "unused": unused_h, "used_missing": used_missing}))
    src_front = front_mod.front_source(flat_tex, structure_json)
    results.append(integrity_mod.check_urls(root, flat_tex, src_front["preamble_commands"]))
    results.append(check_front_dupes(root, "\n".join(src_front["preamble_commands"]) + "\n" + src_front["region"]))
    results.append(check_unused_excuses(front, flat_tex, root))
    results.append(check_authors(front, flat_tex, root))
    results.append(integrity_mod.check_front_order(root, front, flat_tex))
    results.append(check_tex_leaks(root))
    results.append(check_enumerator_xrefs(root, _xref_check["data"]["source_counts"]))
    for h in structure_json.get("headings", []):
        if h.get("printed_label") and h.get("label") and clean(h["printed_label"]) != clean(h["label"]):
            excused_list.append({"stage": "structure", "text": f"section number {h['printed_label']} → {h['label']}",
                                 "reason": "renumbered: the author's counter skipped; JATS keeps the sequence unbroken"})

    # ---- printed numbers vs the arXiv PDF
    pdf = INPUT_DIR / f"{pid}.pdf"
    if pdf.exists() and shutil.which("pdftotext"):
        txt = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True).stdout
        compact = re.sub(r"\s+", "", txt)
        not_found = []
        eq_labels = [l.text for l in root.iter("label") if l.getparent().tag == "disp-formula" and l.text]
        for lab in eq_labels:
            for part in lab.split(","):  # an align label lists each row: "(26a), (26b)"
                if re.sub(r"\s+", "", part) not in compact:
                    not_found.append(f"equation {part.strip()}")
        fig_labels = [
            l.text for l in root.iter("label")
            if l.getparent().tag in ("fig", "fig-group") and l.text
            and not (l.getparent().tag == "fig" and l.getparent().getparent() is not None and l.getparent().getparent().tag == "fig-group")
        ]
        for lab in fig_labels:
            num = lab.split()[-1]
            if not any(f"{w}{num}" in compact for w in ("Figure", "Fig.", "FIG.", "Fig", "Рис.", *_label_words("figure"))):
                not_found.append(lab)
        tab_labels = [
            l.text for l in root.iter("label") if l.getparent().tag in ("table-wrap", "table-wrap-group") and l.text
            and not (l.getparent().tag == "table-wrap" and l.getparent().getparent() is not None
                     and l.getparent().getparent().tag == "table-wrap-group")   # a sub-table (a), (b): not a numbered float
        ]
        for lab in tab_labels:
            num = lab.split()[-1]
            if not any(f"{w}{num}" in compact for w in ("Table", "TABLE", "Tab.", "TAB.", "Tab", "Таблица", *_label_words("table"))):
                not_found.append(lab)
        st_labels = ["".join(l.itertext()) for l in root.iter("label") if l.getparent().tag == "statement"]
        for lab in st_labels:
            if re.search(r"\d", lab) and not compact_label_found(re.sub(r"\s+", "", lab), compact):
                not_found.append(f"statement {lab}")
        # sections: the number the PDF prints (structure keeps it beside the corrected one)
        sec_labels = [h.get("printed_label", h.get("label", "")) for h in structure_json.get("headings", [])
                      if h.get("role") in ("section", "appendix") and h.get("printed_label", h.get("label"))]
        for lab in sec_labels:
            if re.sub(r"\s+", "", lab).rstrip(".") not in compact:
                not_found.append(f"section {lab}")
        results.append(check("printed", not not_found,
                             f"{len(eq_labels)} equation, {len(fig_labels)} figure, {len(tab_labels)} table, "
                             f"{len(st_labels)} theorem, {len(sec_labels)} section numbers "
                             f"looked up in the arXiv PDF text; {len(not_found)} not found",
                             {"not_found": not_found[:100]}))
        # table/figure caption labels vs the PDF's caption lines: fails only on a confirmed mismatch
        # (a duplicated float); anything ambiguous is an informational note (src/pdf_labels.py)
        cmp = pdf_labels.compare(txt, pdf_labels.xml_labels(root), pdf_labels.xml_floats(root))
        results.append(check("pdf_labels", cmp["ok"], pdf_labels.detail(cmp),
                             {"level": "error" if cmp["confirmed"] else "info", "confirmed": cmp["confirmed"],
                              "notes": cmp["notes"][:100], "per_type": cmp["per_type"]}))
        results.append(check_xref_form(root, compact))
    else:
        # not checked is not passed: the printed numbers were never compared
        results.append(check("printed", False, "NOT CHECKED: no arXiv PDF in data/input/ or no pdftotext"))
        # the caption-label comparison never stops a paper on its own when there is nothing to compare
        results.append(check("pdf_labels", False, "NOT CHECKED: no arXiv PDF in data/input/ or no pdftotext"))
        results.append(check("xref_form", False, "NOT CHECKED: no arXiv PDF in data/input/ or no pdftotext"))

    # ---- heading levels vs the PDF outline: informational, never fails a paper (src/pdf_outline.py)
    oc = pdf_outline.compare(structure_json.get("headings", []), pdf_outline.read_outline(pdf) if pdf.exists() else None)
    results.append(check("pdf_outline", True, oc["detail"], {"level": "info", **{k: v for k, v in oc.items() if k != "detail"}}))

    # ---- PDF words missing from the XML: advisory, never fails (src/pdf_words.py; REVIEW_2026-12-14 F1)
    from src.layout import generated_list_calls  # noqa: PLC0415  (the PDF prints these lists; the source only calls them)
    wc = pdf_words.compare(root, pdf, generated=generated_list_calls(flat_tex))
    results.append(check("pdf_words", True, wc["detail"],
                         {"level": "warn" if wc["clusters"] else "info", "missing": wc["missing"], "clusters": wc["clusters"][:20],
                          **{k: wc[k] for k in ("generated_list_copies", "generated_lists") if k in wc}}))

    # ---- pdf_heading_recall (model: page images). BudgetStop before ModelBlocked.
    from src import heading_pages, llm  # noqa: PLC0415
    budget_stop = False
    try:
        rec = heading_pages.run_recall(
            pid, root, pdf, unsure_only=args.unsure_pages_only,
            model=args.model, thinking=args.thinking_level, write_marker=True,
        )
        results.append(rec)
    except llm.BudgetStop as err:
        k, n = getattr(err, "recall_at", (1, 1))
        results.append(check("pdf_heading_recall", False,
                             f"not compared: stopped at call {k} of {n} (call refused)"))
        budget_stop = True
    except llm.ModelBlocked:
        n_pages = 0
        try:
            n_pages = len(heading_pages.pdf_pages_text(pdf)) if pdf.exists() else 0
        except Exception:
            n_pages = 0
        n_calls = (n_pages + heading_pages.PAGES_PER_CALL - 1) // heading_pages.PAGES_PER_CALL if n_pages else 0
        results.append(check("pdf_heading_recall", False,
                             f"not compared: model calls off ({n_pages} pages, {n_calls} calls)"))
    except (llm.ModelFailed, llm.Degenerate) as err:
        results.append(check("pdf_heading_recall", False, str(err)))

    # ---- schema
    vjson = read_json(validation_path) if validation_path.exists() else {}
    valid = bool(vjson.get("valid")) and vjson.get("xml_sha256") == final_xml_sha256(pid)
    results.append(check("schema", valid, f"valid against {SCHEMA['name']} DTD + XSD" if valid else "not validated, invalid, or validated a different XML"))

    passed = all(r["ok"] for r in results)
    report = {"paper_id": pid, "passed": passed, "xml_sha256": final_xml_sha256(pid), "checks": results, "excused": excused_list,
              "dropped_layout": walk.get("dropped_layout", [])}
    write_json(stage_dir(pid, "fidelity") / "fidelity.json", report)
    write_text(stage_dir(pid, "fidelity") / "fidelity_report.html", render(report))
    # CHK-15 integrity_report.json
    irep = integrity_mod.build_integrity_report(
        pid, root, flat_tex, results,
        xml_sha256=report["xml_sha256"], shadow=_shadow, excused=excused_list,
    )
    write_json(stage_dir(pid, "fidelity") / "integrity_report.json", irep)
    for r in results:
        print(f"  {'PASS' if r['ok'] else 'FAIL'}  {r['check']:10s} {r['detail']}")
        if r["check"] == "words" and not r["ok"]:
            print(f"        missing: {', '.join(f'{w}×{n}' for w, n in list(r['data']['missing'].items())[:30])}")
    print(f"{'OK: fidelity PASSED' if passed else 'FIDELITY ISSUES'} -> {rel(stage_dir(pid, 'fidelity') / 'fidelity_report.html')}")
    if budget_stop:
        return 3
    return 0 if passed else 1


def render(report: dict) -> str:
    rows = "".join(
        f"<tr class=\"{'ok' if r['ok'] else 'bad'}\"><td>{'✔' if r['ok'] else '✘'}</td><td>{html.escape(r['check'])}</td>"
        f"<td>{html.escape(r['detail'])}"
        + (f"<br><small>missing: {html.escape(', '.join(f'{w}×{n}' for w, n in r['data']['missing'].items()))}</small>"
           if r["check"] == "words" and r["data"]["missing"] else "")
        + "</td></tr>"
        for r in report["checks"]
    )
    excused = "".join(f"<li><b>{html.escape(e['stage'])}</b>: {html.escape(e['text'])} — <i>{html.escape(e['reason'])}</i></li>"
                      for e in report["excused"])
    layout = Counter(report["dropped_layout"])
    layout_rows = "".join(f"<li><code>{html.escape(k[:120])}</code> ×{v}</li>" for k, v in layout.most_common(40))
    return f"""<!doctype html><html><head><meta charset="utf-8"><title>Fidelity {html.escape(report['paper_id'])}</title>
<style>body{{font-family:system-ui,sans-serif;max-width:1000px;margin:2rem auto;padding:0 1rem;color:#222}}
table{{border-collapse:collapse;width:100%}}td{{border-bottom:1px solid #ddd;padding:.5rem;vertical-align:top}}
tr.ok td:first-child{{color:#1a7f37}}tr.bad td:first-child{{color:#c00}}tr.bad{{background:#fff4f4}}
.badge{{display:inline-block;padding:.3rem .8rem;border-radius:4px;color:#fff;background:{'#1a7f37' if report['passed'] else '#c00'}}}</style></head>
<body><h1>Fidelity report — {html.escape(report['paper_id'])}</h1>
<p class="badge">{'PASSED' if report['passed'] else 'ISSUES FOUND'}</p>
<table>{rows}</table>
<h2>Dropped on purpose (and why)</h2><ul>{excused or '<li>nothing</li>'}</ul>
<h2>Layout-only LaTeX dropped (no printed words)</h2><ul>{layout_rows or '<li>nothing</li>'}</ul>
</body></html>"""


if __name__ == "__main__":
    sys.exit(main())
