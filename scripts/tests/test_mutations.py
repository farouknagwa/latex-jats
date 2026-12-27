"""CP4 release mutation harness (§12).

Runs fidelity.main in-process on mutated copies of the papers' final XMLs.
PDF text is cached once per paper (no pdftotext per case). Catch rate target: 100%.

Self-contained: the papers are discovered in this project's data/output (every paper
with a final <id>.xml and its PDF in data/input), copied once into a temporary folder,
and only that copy is mutated; data/output is never written. Set
LATEX_JATS_MUTATION_SOURCE to score another output tree (it is copied the same way).
A paper that already fails some checks (e.g. a QUARANTINED one) still counts: its own
base failures are subtracted, and a mutation counts there only when a check now fails with a
different finding (its detail changed).

Run modes (REVIEW_2026-12-14 d5). The full matrix (every paper x every mutation kind x every seed, about 1700 fidelity runs,
~30 minutes) is the RELEASE GATE: set LATEX_JATS_MUTATIONS_FULL=1. The default is a quick mode of a few minutes for
everyday runs: every mutation kind on ONE seed (QUICK_SEED) and on a subset of the papers chosen by `quick_papers` (the
best real arXiv paper first, then the papers that add the most kinds not yet covered) so that EVERY kind that has an
applicable case anywhere in the full matrix still has at least one case; a kind whose only applicable cases are on other
seeds / papers is topped up with its first applicable case. `QuickPlanTest` asserts that coverage on the real data.

Honest counting (REVIEW 2.10): a mutation is caught only when a fidelity check FAILS because of
it. Passing checks, warn levels and the harness's own fingerprints never count; a mutation that
finds nothing to change returns False and is not scored.
"""
from __future__ import annotations

import copy
import hashlib
import contextlib
import io
import json
import os
import random
import re
import subprocess
import sys
import shutil
import tempfile
import unittest
from pathlib import Path

from lxml import etree

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

PROJECT = SCRIPTS.parent
DATA_OUTPUT = PROJECT / "data" / "output"
DATA_INPUT = PROJECT / "data" / "input"
SOURCE_OUTPUT = Path(os.environ.get("LATEX_JATS_MUTATION_SOURCE") or DATA_OUTPUT)


def _discover() -> list[str]:
    """Papers present in the project: final XML in the output tree and PDF in data/input."""
    if not SOURCE_OUTPUT.is_dir():
        return []
    return sorted(d.name for d in SOURCE_OUTPUT.iterdir()
                  if d.is_dir() and (d / f"{d.name}.xml").is_file() and (DATA_INPUT / f"{d.name}.pdf").is_file())


ACC = _discover()
SEEDS = 3
FULL = os.environ.get("LATEX_JATS_MUTATIONS_FULL") == "1"   # the release gate: every paper x kind x seed
QUICK_SEED = 0                                              # quick mode: this one seed per (paper, kind)
_REAL_ID = re.compile(r"\d{4}\.\d{4,5}v\d+")                    # an arXiv id (the simulation papers have a suffix)


def quick_papers(cover: dict[str, set[str]], pids: list[str]) -> list[str]:
    """The papers of the quick subset. `cover` maps each mutation kind to the papers where it applies on the quick seed
    (kinds with no paper are not in it). The best real arXiv paper comes first (a real source is the realistic case), then
    the paper that adds the most uncovered kinds, ties by id, until every kind is covered."""
    pids = sorted(pids)
    need = {k for k, v in cover.items() if v}
    gain = lambda p, left: len({k for k in left if p in cover[k]})  # noqa: E731
    chosen: list[str] = []
    left = set(need)
    real = [p for p in pids if _REAL_ID.fullmatch(p)]
    if real and need:
        first = max(real, key=lambda p: gain(p, left))
        chosen.append(first)
        left -= {k for k in left if first in cover[k]}
    while left:
        best = max(pids, key=lambda p: gain(p, left))
        chosen.append(best)
        left -= {k for k in left if best in cover[k]}
    return chosen


def quick_plan(applies, pids: list[str], kinds: list[str], seeds_for) -> dict[str, list[tuple[str, int]]]:
    """{paper: [(kind, seed), ...]} of the quick mode. `applies(pid, kind, seed)` says whether the mutation finds something to
    change. Seed QUICK_SEED on the chosen papers; a kind that applies nowhere on that seed in those papers gets its first
    applicable (paper, seed) of the full matrix, so no kind that applies anywhere is dropped."""
    cover = {k: {p for p in pids if applies(p, k, QUICK_SEED)} for k in kinds}
    chosen = quick_papers(cover, pids)
    plan: dict[str, list[tuple[str, int]]] = {p: [] for p in chosen}
    for k in kinds:
        for p in chosen:
            if p in cover[k]:
                plan[p].append((k, QUICK_SEED))
        if any(p in cover[k] for p in chosen):
            continue
        extra = next(((p, sd) for p in pids for sd in range(seeds_for(k)) if applies(p, k, sd)), None)
        if extra:
            plan.setdefault(extra[0], []).append((k, extra[1]))
    return plan

def _stable_seed(pid: str, name: str, seed: int) -> int:
    """Deterministic seed (hash() is PYTHONHASHSEED-randomized across processes)."""
    digest = hashlib.sha256(f"{pid}\0{name}\0{seed}".encode()).digest()
    return int.from_bytes(digest[:8], "big")


def _author_seq(root):
    """Folded (surname, given) sequence of author contribs — swap-author oracle."""
    import unicodedata
    def fold(s: str) -> str:
        s = unicodedata.normalize("NFKD", s or "")
        s = "".join(ch for ch in s if not unicodedata.combining(ch))
        return re.sub(r"[^a-z0-9]+", "", s.casefold())
    out = []
    cs = root.findall(".//{*}contrib-group/{*}contrib[@contrib-type='author']")
    if not cs:
        cs = [c for c in root.findall(".//{*}contrib")
              if c.get("contrib-type") in (None, "author") and c.find(".//{*}surname") is not None]
    for c in cs:
        sn_el = c.find(".//{*}surname")
        gn_el = c.find(".//{*}given-names")
        sn = fold(sn_el.text if sn_el is not None else "")
        gn = fold(gn_el.text if gn_el is not None else "")
        if sn:
            out.append((sn, gn))
    return out


IGNORE = {"printed", "pdf_labels", "xref_form", "schema", "pdf_outline", "cite_style"}
SENT = re.compile(r"(?<=[a-z]\.)\s+(?=[A-Z])")
MML = "http://www.w3.org/1998/Math/MathML"


_TMP: dict = {}  # the one temporary copy for this process: {"dir": Path, "saved": (...)}


def _ensure_env():
    """Copy the papers once into a temp folder and point LATEX_JATS_OUTPUT / common.OUTPUT_DIR at it.

    fidelity/integrity read src.common.OUTPUT_DIR, so the harness and fidelity always use
    the same tree (a past bug scored one tree while mutating another), and the real
    data/output is never touched. tearDownModule restores the settings and removes the copy.
    """
    import src.common as common
    if "dir" not in _TMP:
        tmp = Path(tempfile.mkdtemp(prefix="latex-jats-mutations-"))
        for pid in ACC:
            shutil.copytree(SOURCE_OUTPUT / pid, tmp / pid, ignore=shutil.ignore_patterns("18_preview", "19_preview", "*.zip"))
        _TMP["dir"] = tmp
        _TMP["saved"] = (os.environ.get("LATEX_JATS_OUTPUT"), os.environ.get("LATEX_JATS_INPUT"),
                         common.OUTPUT_DIR, common.INPUT_DIR)
        # restored by tearDownModule: left set, it refused the mocked model calls of later
        # modules (test_parallel / test_scale_resilience / test_truncated_reply, rerun6 review)
        _TMP["saved_no_model"] = os.environ.get("LATEX_JATS_NO_MODEL")
    os.environ["LATEX_JATS_OUTPUT"] = str(_TMP["dir"])
    os.environ["LATEX_JATS_INPUT"] = str(DATA_INPUT)
    os.environ["LATEX_JATS_NO_MODEL"] = "1"
    common.OUTPUT_DIR = _TMP["dir"]
    common.INPUT_DIR = DATA_INPUT


def tearDownModule():
    if "dir" not in _TMP:
        return
    import src.common as common
    env_out, env_in, common.OUTPUT_DIR, common.INPUT_DIR = _TMP.pop("saved")
    env_no_model = _TMP.pop("saved_no_model", None)
    for key, val in (("LATEX_JATS_OUTPUT", env_out), ("LATEX_JATS_INPUT", env_in),
                     ("LATEX_JATS_NO_MODEL", env_no_model)):
        if val is None:
            os.environ.pop(key, None)
        else:
            os.environ[key] = val
    shutil.rmtree(_TMP.pop("dir"), ignore_errors=True)
    _clear_registries()


def _clear_registries():
    """The harness runs the checks on whole papers, and each run sets the process registries from that paper's
    digest / facts / counters / style (the verified rows). Leaving them set let the rows of the last paper reach later
    modules (test_qfix_integrity saw a numeric cite row from a stored style.json). Back to the defaults."""
    from src import counters, digest_forms, facts, style, typeset  # noqa: PLC0415
    style.clear()
    facts.clear()
    counters.clear()
    digest_forms.register_registries(None)
    typeset.register_digest(None)


def _out() -> Path:
    """Same directory fidelity/integrity use (src.common.OUTPUT_DIR)."""
    import src.common as common
    return Path(common.OUTPUT_DIR)


def local(el):
    if not isinstance(el.tag, str):
        return ""
    return el.tag.split("}")[-1]


def body_ps(root, plain=True):
    out = []
    for p in root.findall(".//{*}body//{*}p"):
        if any(local(a) in ("fig", "table-wrap", "fn", "list", "statement",
                            "disp-quote", "boxed-text", "caption")
               for a in p.iterancestors()):
            continue
        if plain and len(p) == 0 and p.text and len(p.text.split()) >= 12:
            out.append(p)
    return out


def m_swap_sentences(root, rnd):
    ps = body_ps(root)
    if not ps:
        return False
    for p in rnd.sample(ps, min(40, len(ps))):
        parts = SENT.split(p.text.strip())
        if len(parts) >= 2 and all(len(x.split()) >= 4 for x in parts[:2]) and parts[0] != parts[1]:
            parts[0], parts[1] = parts[1], parts[0]
            p.text = " ".join(parts)
            return "swapped two sentences in a paragraph"
    return False


def m_move_paragraph(root, rnd):
    ps = body_ps(root)
    secs = [s for s in root.findall(".//{*}body/{*}sec")]
    if len(ps) < 2 or len(secs) < 2:
        return False
    p = rnd.choice(ps)
    home = next((a for a in p.iterancestors()
                 if local(a) == "sec" and a.getparent() is not None
                 and local(a.getparent()) == "body"), None)
    others = [s for s in secs if s is not home]
    if not others:
        return False
    tgt = rnd.choice(others)
    p.getparent().remove(p)
    tgt.append(p)
    return f"moved paragraph to section {tgt.get('id') or '?'}"


def m_insert_sentence(root, rnd):
    ps = body_ps(root)
    if not ps:
        return False
    p = rnd.choice(ps)
    p.text = (p.text or "").rstrip() + " These findings were later confirmed in an independent replication study."
    return "inserted a sentence"


def m_drop_word(root, rnd):
    ps = body_ps(root)
    if not ps:
        return False
    p = rnd.choice(ps)
    w = p.text.split()
    if len(w) < 3:
        return False
    i = rnd.randrange(1, len(w) - 1)
    del w[i]
    p.text = " ".join(w)
    return "dropped one word from a paragraph"


def m_duplicate_paragraph(root, rnd):
    ps = body_ps(root)
    if not ps:
        return False
    p = rnd.choice(ps)
    p.addnext(copy.deepcopy(p))
    return "duplicated a paragraph"


def _mn_in_overlay(mn) -> bool:
    """True when mn sits in a mover/munder/munderover accent (not the base)."""
    for x in mn.iterancestors():
        tag = local(x)
        if tag not in ("mover", "munder", "munderover"):
            continue
        kids = [c for c in x if isinstance(c.tag, str)]
        if not kids:
            return True
        base = kids[0]
        if mn is base:
            continue
        if mn in base.iter():
            continue
        return True
    return False


def _mns(root, *, counted_only: bool = False):
    out = []
    for f in root.iter("{*}disp-formula"):
        # Prefer formulas that CHK-07 actually compares (alternatives with tex+math)
        alts = f.findall(".//{*}alternatives")
        scopes = alts if alts else [f]
        for scope in scopes:
            for mn in scope.iter(f"{{{MML}}}mn"):
                if not (mn.text and re.search(r"\d", mn.text)):
                    continue
                if counted_only and _mn_in_overlay(mn):
                    continue
                out.append(mn)
    return out


def _bump(s):
    m = re.search(r"\d", s)
    d = m.group(0)
    return s[:m.start()] + str((int(d) + 1) % 10) + s[m.end():]


def m_formula_number_mathml(root, rnd):
    """Bump a counted (non-overlay) mn to a distinctive value → CHK-07 Counter extra."""
    mns = _mns(root, counted_only=True)
    if not mns:
        return False
    rnd.shuffle(mns)
    for mn in mns:
        old = mn.text or ""
        # Distinctive token almost never present in TeX number multiset
        new = "735019"
        if new == old:
            new = "735018"
        mn.text = new
        return f"MathML mn bumped to {new}"
    return False


def m_formula_number_both(root, rnd):
    mns = _mns(root)
    if not mns:
        return False
    mn = rnd.choice(mns)
    old, new = mn.text, _bump(mn.text)
    mn.text = new
    f = next(a for a in mn.iterancestors() if local(a) == "disp-formula")
    tm = f.find(".//{*}tex-math")
    if tm is not None and old and old in (tm.text or ""):
        tm.text = (tm.text or "").replace(old, new, 1)
    return f"TeX+MathML number {old!r} -> {new!r}"


def m_reorder_cells(root, rnd):
    rows = [tr for tr in root.iter("{*}tr")
            if len([c for c in tr if "".join(c.itertext()).strip()]) >= 2]
    rnd.shuffle(rows)
    for tr in rows:
        cells = [c for c in tr if "".join(c.itertext()).strip()]
        # try several pairs so signature-visible swaps are preferred
        idxs = list(range(len(cells)))
        rnd.shuffle(idxs)
        for i in range(len(idxs) - 1):
            a, b = cells[idxs[i]], cells[idxs[i + 1]]
            ta = " ".join("".join(a.itertext()).split())
            tb = " ".join("".join(b.itertext()).split())
            if not ta or not tb or ta == tb:
                continue
            # a punctuation-only cell ('-') is invisible in the word stream; swap two
            # cells that each have a letter or digit (REVIEW 2.3).
            if not re.search(r"[A-Za-z0-9]", ta) or not re.search(r"[A-Za-z0-9]", tb):
                continue
            ca, cb = copy.deepcopy(a), copy.deepcopy(b)
            a.getparent().replace(a, cb)
            b.getparent().replace(b, ca)
            return f"swapped table cells {ta[:40]!r} and {tb[:40]!r}"
    return False


def m_swap_refs(root, rnd):
    refs = root.findall(".//{*}ref-list/{*}ref")
    if len(refs) < 2:
        return False
    i = rnd.randrange(len(refs) - 1)
    a, b = refs[i], refs[i + 1]
    ca = [copy.deepcopy(x) for x in a if local(x) != "label"]
    cb = [copy.deepcopy(x) for x in b if local(x) != "label"]
    for x in [x for x in a if local(x) != "label"]:
        a.remove(x)
    for x in [x for x in b if local(x) != "label"]:
        b.remove(x)
    for x in cb:
        a.append(x)
    for x in ca:
        b.append(x)
    return f"swapped refs {a.get('id')} and {b.get('id')}"


def m_swap_authors(root, rnd):
    cs = [c for c in root.findall(".//{*}contrib-group/{*}contrib")
          if c.find(".//{*}surname") is not None]
    if len(cs) < 2:
        return False
    a, b = cs[0], cs[1]
    ca, cb = copy.deepcopy(a), copy.deepcopy(b)
    a.getparent().replace(a, cb)
    b.getparent().replace(b, ca)
    return "swapped first two authors"


def m_move_footnote(root, rnd):
    xs = [x for x in root.findall(".//{*}body//{*}xref[@ref-type='fn']")]
    ps = body_ps(root)
    if not xs or len(ps) < 2:
        return False
    x = rnd.choice(xs)
    tail = x.tail or ""
    prev, par = x.getprevious(), x.getparent()
    if prev is not None:
        prev.tail = (prev.tail or "") + tail
    else:
        par.text = (par.text or "") + tail
    par.remove(x)
    x.tail = ""
    tgt = rnd.choice([p for p in ps if p is not par] or ps)
    tgt.append(x)
    return f"moved footnote xref {x.get('rid')}"


def m_reorder_caption_words(root, rnd):
    """Swap two words inside one caption; CHK-02 sequence (not the bag) must catch it.

    First/last after split can be `The`/`the`: CHK-02 folds case, so that swap is a
    no-op. Pick two tokens whose swap changes the caption's word sequence: a
    punctuation-only token ("—", ":") moved past a word changes no word a reader
    reads, so it is no mutation to catch (review 2026-12-14 R12).
    """
    from src.integrity import word_list  # noqa: PLC0415

    def visible_pairs(w):
        def swapped(i, j):
            v = list(w)
            v[i], v[j] = v[j], v[i]
            return v
        return [(i, j) for i in range(len(w)) for j in range(i + 1, len(w))
                if word_list(" ".join(swapped(i, j))) != word_list(" ".join(w))]

    nodes = []
    for c in root.findall(".//{*}caption"):
        for el in [c] + list(c.iter()):
            if el.text and len(el.text.split()) >= 3 and visible_pairs(el.text.split()):
                nodes.append(el)
    if not nodes:
        return False
    el = rnd.choice(nodes)
    w = el.text.split()
    pairs = visible_pairs(w)
    i, j = rnd.choice(pairs)
    w[i], w[j] = w[j], w[i]
    el.text = " ".join(w)
    return "reordered caption words"


def m_drop_caption_word(root, rnd):
    caps = [c for c in root.findall(".//{*}caption")
            if "".join(c.itertext()).split()]
    if not caps:
        return False
    c = rnd.choice(caps)
    # mutate first text node with enough words
    for el in [c] + list(c.iter()):
        if el.text and len(el.text.split()) >= 3:
            w = el.text.split()
            del w[rnd.randrange(len(w))]
            el.text = " ".join(w)
            return "dropped a caption word"
    return False


def m_drop_panel_label(root, rnd):
    labs = []
    for fig in root.findall(".//{*}fig-group/{*}fig"):
        lab = fig.find("{*}label")
        if lab is not None and (lab.text or "").strip():
            labs.append(lab)
    if not labs:
        return False
    lab = rnd.choice(labs)
    old = (lab.text or "").strip()
    fid = lab.getparent().get("id") or "?"
    lab.text = ""
    return f"{fid} label {old!r} emptied"


def m_alter_page(root, rnd):
    pages = root.findall(".//{*}fpage") + root.findall(".//{*}lpage")
    pages = [p for p in pages if (p.text or "").strip().isdigit()]
    if not pages:
        return False
    p = rnd.choice(pages)
    p.text = str(int(p.text) + 1 + rnd.randrange(3))
    return f"altered page number to {p.text}"


def m_swap_footnote_label(root, rnd):
    labs = [l for l in root.findall(".//{*}fn/{*}label") if (l.text or "").strip()]
    # Prefer pairs with unequal label text so the mutation is not a silent no-op
    # (papers often reuse "1"/"2" across front+body footnotes).
    pairs = [(a, b) for i, a in enumerate(labs) for b in labs[i + 1:]
             if (a.text or "").strip() != (b.text or "").strip()]
    if not pairs:
        return False
    a, b = pairs[rnd.randrange(len(pairs))]
    a.text, b.text = b.text, a.text
    return f"swapped footnote labels {b.text!r} and {a.text!r}"


def m_custom_meta_prose(root, rnd):
    # inject a custom-meta with free prose (N-11 / FIX-14c guard)
    fm = root.find(".//{*}front")
    if fm is None:
        return False
    cg = fm.find("{*}custom-meta-group")
    if cg is None:
        cg = etree.SubElement(fm, "custom-meta-group")
    cm = etree.SubElement(cg, "custom-meta")
    etree.SubElement(cm, "meta-name").text = "title-note"
    etree.SubElement(cm, "meta-value").text = (
        "This invented prose must be rejected by the custom-meta vocabulary gate."
    )
    return "injected custom-meta prose"


def m_drop_heading(root, rnd):
    secs = [s for s in root.findall(".//{*}body//{*}sec")
            if s.find("{*}title") is not None
            and "".join(s.find("{*}title").itertext()).strip()]
    if not secs:
        return False
    sec = rnd.choice(secs)
    title = sec.find("{*}title")
    title.clear()
    title.text = ""
    return f"dropped title of {sec.get('id') or '?'}"


def m_rename_heading(root, rnd):
    secs = [s for s in root.findall(".//{*}body//{*}sec")
            if s.find("{*}title") is not None
            and "".join(s.find("{*}title").itertext()).strip()]
    if not secs:
        return False
    sec = rnd.choice(secs)
    title = sec.find("{*}title")
    kids = list(title)
    if kids:
        last = kids[-1]
        last.tail = (last.tail or "") + " ZXQMHEAD"
    else:
        title.text = (title.text or "") + " ZXQMHEAD"
    return f"renamed title of {sec.get('id') or '?'}"


def m_swap_sections(root, rnd):
    body = root.find(".//{*}body")
    if body is None:
        return False
    secs = [s for s in list(body) if local(s) == "sec"]
    if len(secs) < 2:
        return False
    i = rnd.randrange(len(secs) - 1)
    a, b = secs[i], secs[i + 1]
    idx = list(body).index(a)
    body.remove(b)
    body.insert(idx, b)
    return f"swapped sections {a.get('id')} and {b.get('id')}"


def m_move_section_body_back(root, rnd):
    body = root.find(".//{*}body")
    back = root.find(".//{*}back")
    if body is None or back is None:
        return False
    secs = [s for s in list(body) if local(s) == "sec"]
    if not secs:
        return False
    last = secs[-1]
    body.remove(last)
    back.append(last)
    return f"moved {last.get('id')} to back"


# ---- REVIEW 2.10: the mutation kinds the 2 Dec 2026 review found passing ----------------------

XL = "{http://www.w3.org/1999/xlink}href"


def _text(el) -> str:
    return " ".join("".join(el.itertext()).split())


def _body_formulas(root, tag):
    return [f for f in root.iter(f"{{*}}{tag}")
            if not any(local(a) in ("ref-list", "title-group") for a in f.iterancestors())]


def m_mathml_sign(root, rnd):
    """A + becomes − in one formula's MathML (tex-math untouched)."""
    mos = [mo for f in _body_formulas(root, "disp-formula") + _body_formulas(root, "inline-formula")
           for mo in f.iter(f"{{{MML}}}mo") if (mo.text or "").strip() == "+"]
    if not mos:
        return False
    mo = rnd.choice(mos)
    mo.text = "−"
    return "MathML + -> -"


def m_mathml_identifier(root, rnd):
    """One single-letter <mi> becomes another letter."""
    mis = [mi for f in _body_formulas(root, "disp-formula") + _body_formulas(root, "inline-formula")
           for mi in f.iter(f"{{{MML}}}mi") if re.fullmatch(r"[A-Za-z]", (mi.text or "").strip())]
    if not mis:
        return False
    mi = rnd.choice(mis)
    old = mi.text.strip()
    mi.text = "q" if old != "q" else "w"
    return f"MathML mi {old!r} -> {mi.text!r}"


def m_mathml_swap_identifiers(root, rnd):
    """Two different <mi> of one formula swap places (same letters, other formula)."""
    fs = _body_formulas(root, "disp-formula") + _body_formulas(root, "inline-formula")
    rnd.shuffle(fs)
    for f in fs:
        mis = [m for m in f.iter(f"{{{MML}}}mi") if (m.text or "").strip()]
        pairs = [(a, b) for i, a in enumerate(mis) for b in mis[i + 1:] if a.text.strip() != b.text.strip()]
        if pairs:
            a, b = rnd.choice(pairs)
            a.text, b.text = b.text, a.text
            return f"{f.get('id')}: swapped mi {a.text!r} <-> {b.text!r}"
    return False


def m_drop_mn(root, rnd):
    """One <mn> deleted from a formula's MathML."""
    mns = [mn for f in _body_formulas(root, "disp-formula") + _body_formulas(root, "inline-formula")
           for mn in f.iter(f"{{{MML}}}mn") if re.search(r"\d", mn.text or "")]
    if not mns:
        return False
    mn = rnd.choice(mns)
    old = mn.text
    mn.getparent().remove(mn) if local(mn.getparent()) in ("mrow", "math") else setattr(mn, "text", "")
    return f"removed MathML number {old!r}"


def m_drop_mathml(root, rnd):
    """One formula keeps only its tex-math."""
    alts = [a for a in root.iter("{*}alternatives") if any(local(c) == "math" for c in a)
            and not any(local(x) == "ref-list" for x in a.iterancestors())]
    if not alts:
        return False
    alt = rnd.choice(alts)
    for m in [c for c in alt if local(c) == "math"]:
        alt.remove(m)
    return "removed one formula's MathML"


def m_drop_all_mathml(root, rnd):
    k = 0
    for alt in list(root.iter("{*}alternatives")):
        for m in [c for c in alt if local(c) == "math"]:
            alt.remove(m)
            k += 1
    return f"removed MathML from {k} formulas" if k else False


def _retarget(root, rnd, rtypes, keep_text=False):
    xs = [x for x in root.iter("{*}xref") if x.get("ref-type") in rtypes and len((x.get("rid") or "").split()) == 1
          and not any(local(a) == "ref-list" for a in x.iterancestors())]
    if not xs:
        return False
    x = rnd.choice(xs)
    targets, kinds = {}, {}
    for el in root.iter():
        if isinstance(el.tag, str) and el.get("id") and el.find("{*}label") is not None and local(el) in (
                "ref", "fig", "fig-group", "table-wrap", "disp-formula", "sec", "app", "statement"):
            targets[el.get("id")] = _text(el.find("{*}label"))
            kinds[el.get("id")] = local(el)
    kind = kinds.get(x.get("rid"))
    same = [t for t in targets if t != x.get("rid") and kinds[t] == kind]
    if not same:
        return False
    new = rnd.choice(same)
    old, oldt = x.get("rid"), _text(x)
    x.set("rid", new)
    if not keep_text:
        num = re.search(r"[\dA-Z][\w.]*", targets[new])
        m = re.search(r"[\dA-Z][\w.]*", oldt)
        if num and m:
            for c in list(x):
                x.remove(c)
            x.text = oldt[:m.start()] + num.group(0) + oldt[m.end():]
    return f"{kind} xref {oldt!r} {old} -> {_text(x)!r} {new}"


def m_retarget_cite(root, rnd):
    return _retarget(root, rnd, ("bibr",))


def m_retarget_cite_rid_only(root, rnd):
    return _retarget(root, rnd, ("bibr",), keep_text=True)


def m_retarget_fig(root, rnd):
    return _retarget(root, rnd, ("fig", "table"))


def m_retarget_eq(root, rnd):
    return _retarget(root, rnd, ("disp-formula",))


def m_retarget_sec(root, rnd):
    return _retarget(root, rnd, ("sec", "app", "statement"))


def m_swap_numeric_cells(root, rnd):
    num = re.compile(r"[\d.]+")
    for tr in root.iter("{*}tr"):
        cells = [c for c in tr if local(c) in ("td", "th") and num.fullmatch(_text(c))]
        pairs = [(a, b) for i, a in enumerate(cells) for b in cells[i + 1:] if _text(a) != _text(b)]
        if pairs:
            a, b = rnd.choice(pairs)
            ta, tb = _text(a), _text(b)
            ca, cb = copy.deepcopy(a), copy.deepcopy(b)
            a.getparent().replace(a, cb)
            b.getparent().replace(b, ca)
            return f"swapped numeric cells {ta} <-> {tb}"
    return False


def m_swap_table_rows(root, rnd):
    tbs = list(root.iter("{*}tbody"))
    rnd.shuffle(tbs)
    for tb in tbs:
        rows = [r for r in tb if local(r) == "tr"]
        for i in range(len(rows) - 1):
            if _text(rows[i]) != _text(rows[i + 1]):
                tb.remove(rows[i + 1])
                tb.insert(tb.index(rows[i]), rows[i + 1])
                return "swapped two table rows"
    return False


def _abstract_texts(root):
    ab = root.find(".//{*}front//{*}abstract")
    if ab is None:
        return []
    out = []
    for el in ab.iter():
        if not isinstance(el.tag, str) or local(el) in ("tex-math", "label") or el.tag.startswith("{" + MML):
            continue
        out += [(el, "text")] if el.text and el.text.strip() else []
        out += [(el, "tail")] if el is not ab and el.tail and el.tail.strip() else []
    return out


def m_replace_abstract_word(root, rnd):
    """A common word of the abstract becomes another common word (both occur all over the paper)."""
    swaps = {"a": "no", "the": "a", "is": "was", "of": "for", "and": "or", "to": "of", "in": "on", "we": "they"}
    cands = [(el, attr, m) for el, attr in _abstract_texts(root)
             for m in re.finditer(r"\b(" + "|".join(swaps) + r")\b", getattr(el, attr))]
    if not cands:
        return False
    el, attr, m = rnd.choice(cands)
    t = getattr(el, attr)
    setattr(el, attr, t[:m.start()] + swaps[m.group(1)] + t[m.end():])
    return f"abstract {m.group(1)!r} -> {swaps[m.group(1)]!r}"


def m_drop_abstract_word(root, rnd):
    cands = [(el, attr, m) for el, attr in _abstract_texts(root)
             for m in re.finditer(r"\b(?:the|a|of|and|not|to|in)\b\s*", getattr(el, attr))]
    if not cands:
        return False
    el, attr, m = rnd.choice(cands)
    t = getattr(el, attr)
    setattr(el, attr, t[:m.start()] + t[m.end():])
    return f"dropped {m.group(0).strip()!r} from the abstract"


def m_swap_abstract_sentences(root, rnd):
    for el, attr in _abstract_texts(root):
        parts = SENT.split(getattr(el, attr).strip())
        if len(parts) >= 2 and parts[0] != parts[1]:
            parts[0], parts[1] = parts[1], parts[0]
            setattr(el, attr, " ".join(parts))
            return "swapped two abstract sentences"
    return False


def m_drop_title_word(root, rnd):
    t = root.find(".//{*}title-group/{*}article-title")
    if t is None or not (t.text or "").split():
        return False
    w = t.text.split()
    del w[rnd.randrange(len(w))]
    t.text = " ".join(w) + (" " if t.text.endswith(" ") else "")
    return "dropped a word of the article title"


def m_swap_inline_formulas(root, rnd):
    fs = [f for f in root.findall(".//{*}body//{*}p/{*}inline-formula")]
    seen, pick = set(), []
    for f in fs:
        tm = f.find(".//{*}tex-math")
        t = "".join(tm.itertext()) if tm is not None else ""
        if t not in seen:
            seen.add(t)
            pick.append(f)
    if len(pick) < 2:
        return False
    i = rnd.randrange(len(pick) - 1)
    x, y = pick[i], pick[i + 1]
    cx, cy = copy.deepcopy(x), copy.deepcopy(y)
    cx.tail, cy.tail = y.tail, x.tail
    x.getparent().replace(x, cy)
    y.getparent().replace(y, cx)
    return f"swapped inline formulas {x.get('id')} <-> {y.get('id')}"


def m_swap_display_formulas(root, rnd):
    ds = [d for d in root.findall(".//{*}body//{*}disp-formula") if d.find("{*}label") is None]
    if len(ds) < 2:
        return False
    i = rnd.randrange(len(ds) - 1)
    a, b = ds[i], ds[i + 1]
    ca, cb = copy.deepcopy(a), copy.deepcopy(b)
    ca.tail, cb.tail = b.tail, a.tail
    a.getparent().replace(a, cb)
    b.getparent().replace(b, ca)
    return f"swapped display formulas {a.get('id')} <-> {b.get('id')}"


def m_swap_disp_labels(root, rnd):
    labs = [d.find("{*}label") for d in root.iter("{*}disp-formula") if d.find("{*}label") is not None]
    pairs = [(labs[i], labs[i + 1]) for i in range(len(labs) - 1) if _text(labs[i]) != _text(labs[i + 1])]
    if not pairs:
        return False
    a, b = rnd.choice(pairs)
    a.text, b.text = b.text, a.text
    return f"swapped equation labels {a.text} <-> {b.text}"


def m_swap_algo_steps(root, rnd):
    for lst in root.iter("{*}list"):
        if lst.get("list-content") != "algorithm":
            continue
        items = [c for c in lst if local(c) == "list-item"]
        for i in range(len(items) - 1):
            a, b = items[i], items[i + 1]
            if _text(a) != _text(b) and a.find("{*}list") is None and b.find("{*}list") is None:
                lst.remove(b)
                lst.insert(lst.index(a), b)
                return "swapped two algorithm steps"
    return False


def m_swap_algo_sentences(root, rnd):
    for st in root.iter("{*}statement"):
        if st.get("content-type") != "algorithm":
            continue
        for p in st.iter("{*}p"):
            if len(p) == 0 and p.text:
                parts = SENT.split(p.text.strip())
                if len(parts) >= 2 and parts[0] != parts[1]:
                    parts[0], parts[1] = parts[1], parts[0]
                    p.text = " ".join(parts)
                    return "swapped two sentences inside an algorithm"
    return False


def m_swap_ref_authors(root, rnd):
    refs = [r for r in root.iter("{*}ref") if len([n for n in r.iter("{*}name")]) >= 2]
    if not refs:
        return False
    r = rnd.choice(refs)
    names = list(r.iter("{*}name"))
    a, b = names[0].find("{*}surname"), names[1].find("{*}surname")
    if a is None or b is None or a.text == b.text:
        return False
    a.text, b.text = b.text, a.text
    return f"{r.get('id')}: swapped author surnames"


def m_swap_ref_fields(root, rnd):
    cands = []
    for r in root.iter("{*}ref"):
        y = r.find(".//{*}year")
        v = r.find(".//{*}volume")
        if v is None:
            v = r.find(".//{*}fpage")
        if y is not None and v is not None and y.text != v.text:
            cands.append((r, y, v))
    if not cands:
        return False
    r, y, v = rnd.choice(cands)
    y.text, v.text = v.text, y.text
    return f"{r.get('id')}: swapped <year> and <{local(v)}>"


def _text_links(root):
    return [e for e in root.iter("{*}ext-link") if not any(local(a) == "ref" for a in e.iterancestors())]


def m_drop_extlink(root, rnd):
    els = _text_links(root)
    if not els:
        return False
    e = rnd.choice(els)
    par, prev, tail = e.getparent(), e.getprevious(), e.tail or ""
    if prev is not None:
        prev.tail = (prev.tail or "") + tail
    else:
        par.text = (par.text or "") + tail
    par.remove(e)
    return "removed a text ext-link"


def m_change_href(root, rnd):
    els = _text_links(root)
    if not els:
        return False
    e = rnd.choice(els)
    e.set(XL, "http://example.invalid/other")
    return "ext-link href changed (text kept)"


def m_swap_graphics(root, rnd):
    gs = [g for g in root.iter("{*}graphic") if g.get(XL)]
    pairs = [(a, b) for i, a in enumerate(gs) for b in gs[i + 1:] if a.get(XL) != b.get(XL)]
    if not pairs:
        return False
    a, b = rnd.choice(pairs)
    ha, hb = a.get(XL), b.get(XL)
    a.set(XL, hb)
    b.set(XL, ha)
    return f"swapped graphics {ha} <-> {hb}"


def m_swap_fig_captions(root, rnd):
    floats = [f for f in root.iter("{*}fig", "{*}table-wrap") if f.find("{*}caption") is not None]
    from src.integrity import word_list  # noqa: PLC0415
    # captions that differ only in punctuation swap invisibly: not a mutation (R12)
    pairs = [(floats[i], floats[i + 1]) for i in range(len(floats) - 1)
             if word_list(_text(floats[i].find("{*}caption"))) != word_list(_text(floats[i + 1].find("{*}caption")))]
    if not pairs:
        return False
    a, b = rnd.choice(pairs)
    ca, cb = a.find("{*}caption"), b.find("{*}caption")
    a.replace(ca, copy.deepcopy(cb))
    b.replace(cb, copy.deepcopy(ca))
    return f"swapped captions of {a.get('id')} and {b.get('id')}"


def _source_panel_caption(fig) -> bool:
    """A panel caption that carries words of the source. The "(a)" / "(b)" a minipage figure gets is a marker
    the converter wrote (the source has no such text); swapping those is the panel-label checks' business."""
    from src.layout import canonical_panel, is_panel_marker  # noqa: PLC0415
    cap = fig.find("{*}caption")
    return cap is not None and bool(_text(cap)) and not is_panel_marker(canonical_panel(_text(cap)))


def _captioned_groups(root):
    """(fig-group, its caption, [panel <fig> with a caption of source words]) for each group that has both."""
    out = []
    for g in root.iter("{*}fig-group"):
        figs = [f for f in g.findall("{*}fig") if _source_panel_caption(f)]
        cap = g.find("{*}caption")
        if figs and cap is not None:
            out.append((g, cap, figs))
    return out


def m_swap_panel_captions(root, rnd):
    """Two panels of one figure swap their captions: a set of caption segments would not see it."""
    from src.integrity import word_list  # noqa: PLC0415
    pairs = [(a, b) for _, _, figs in _captioned_groups(root) for i, a in enumerate(figs) for b in figs[i + 1:]
             if word_list(_text(a.find("{*}caption"))) != word_list(_text(b.find("{*}caption")))]
    if not pairs:
        return False
    a, b = rnd.choice(pairs)
    ca, cb = a.find("{*}caption"), b.find("{*}caption")
    a.replace(ca, copy.deepcopy(cb))
    b.replace(cb, copy.deepcopy(ca))
    return f"swapped the captions of panels {a.get('id')} and {b.get('id')}"


def m_swap_outer_and_panel_caption(root, rnd):
    """A figure's own caption and one panel's caption trade places (a word moved between caption segments)."""
    from src.integrity import word_list  # noqa: PLC0415
    cands = [(g, cap, f) for g, cap, figs in _captioned_groups(root) for f in figs
             if word_list(_text(cap)) != word_list(_text(f.find("{*}caption")))]
    if not cands:
        return False
    g, cap, f = rnd.choice(cands)
    pc = f.find("{*}caption")
    g.replace(cap, copy.deepcopy(pc))
    f.replace(pc, copy.deepcopy(cap))
    return f"swapped the outer caption of {g.get('id')} with the caption of panel {f.get('id')}"


def m_drop_panel_caption(root, rnd):
    cands = [f for _, _, figs in _captioned_groups(root) for f in figs if _text(f.find("{*}caption")).split()]
    if not cands:
        return False
    f = rnd.choice(cands)
    f.remove(f.find("{*}caption"))
    return f"removed the caption of panel {f.get('id')}"


def _panel_marker_slots(root) -> list[tuple]:
    """(fig-group, panel <fig>, element holding the marker text, kind) for each panel marker of each fig-group: a
    <label> that is a marker, or a caption paragraph that is a whole marker (a minipage panel's "(a)")."""
    from src.integrity import _xml_panel_markers  # noqa: PLC0415
    out = []
    for g in root.iter("{*}fig-group"):
        figs = g.findall("{*}fig")
        for m in _xml_panel_markers(g):
            if m["panel"] is None:
                continue
            f = figs[m["panel"]]
            if m["where"] == "label":
                out.append((g, f, f.find("{*}label"), "label"))
            else:
                cap = f.find("{*}caption")
                p = next(x for x in cap.findall("{*}p") if "".join(x.itertext()).strip().replace(" ", "") == m["text"])
                out.append((g, f, p, "caption"))
    return out


def _set_marker(el, text: str) -> None:
    for c in list(el):
        el.remove(c)
    el.text = text


def m_swap_panel_markers(root, rnd):
    """Two panels of one figure swap their markers ((a) <-> (b)): the figure then reads wrongly."""
    slots = _panel_marker_slots(root)
    pairs = [(a, b) for i, a in enumerate(slots) for b in slots[i + 1:]
             if a[0] is b[0] and a[1] is not b[1] and "".join(a[2].itertext()).strip() != "".join(b[2].itertext()).strip()]
    if not pairs:
        return False
    a, b = rnd.choice(pairs)
    ta, tb = "".join(a[2].itertext()), "".join(b[2].itertext())
    _set_marker(a[2], tb)
    _set_marker(b[2], ta)
    return f"swapped the markers {ta.strip()!r} and {tb.strip()!r} of panels {a[1].get('id')} and {b[1].get('id')}"


def m_drop_panel_marker(root, rnd):
    """One panel loses its marker (the label element, or the marker paragraph of its caption)."""
    slots = _panel_marker_slots(root)
    if not slots:
        return False
    g, f, el, kind = rnd.choice(slots)
    old = "".join(el.itertext()).strip()
    el.getparent().remove(el)
    cap = f.find("{*}caption")
    if cap is not None and not len(cap) and not (cap.text or "").strip():
        f.remove(cap)
    return f"removed the {kind} marker {old!r} of panel {f.get('id')}"


def _style_words() -> dict:
    """The verified printed words of the paper the loop is on (03_latex_digest/style.json): name -> text, only the
    ones that differ from the English default; {} for a paper without a style.json."""
    from src import style as style_registry  # noqa: PLC0415
    pid = _CURRENT["pid"]
    path = _out() / pid / "03_latex_digest" / "style.json" if pid else None
    if path is None or not path.is_file():
        return {}
    rows = json.loads(path.read_text(encoding="utf-8")).get("printed_text") or []
    return {r["name"]: " ".join(r["text"].split()) for r in rows
            if r.get("text") and " ".join(r["text"].split()) != style_registry.STATIC_PRINTED.get(r["name"])}


def m_revert_algorithm_keyword(root, rnd):
    """An algorithm keyword the paper renames ("Input:" for \\algorithmicrequire) shows the default word again."""
    from src import style as style_registry  # noqa: PLC0415
    words = {n: t for n, t in _style_words().items() if n.startswith("algorithmic")}
    slots = []
    for b in root.iter("bold"):
        text = " ".join("".join(b.itertext()).split())
        slots += [(b, n) for n, t in words.items() if text == t]
    if not slots:
        return False
    b, name = rnd.choice(slots)
    old = " ".join("".join(b.itertext()).split())
    for child in list(b):
        b.remove(child)
    b.text = style_registry.STATIC_PRINTED[name]
    return f"keyword {old!r} (\\{name}) became the default {b.text!r}"


def m_revert_label_word(root, rnd):
    """A caption word the paper renames ("Fig." for \\figurename) shows the default word again."""
    from src import style as style_registry  # noqa: PLC0415
    words = _style_words()
    slots = []
    for tag, name in (("fig", "figurename"), ("fig-group", "figurename"), ("table-wrap", "tablename")):
        if name not in words:
            continue
        for el in root.iter(tag):
            lab = el.find("label")
            if lab is not None and not len(lab) and (lab.text or "").startswith(words[name] + " "):
                slots.append((lab, name))
    if not slots:
        return False
    lab, name = rnd.choice(slots)
    old = lab.text
    lab.text = style_registry.STATIC_PRINTED[name] + lab.text[len(_style_words()[name]):]
    return f"label {old!r} became {lab.text!r}"


def m_revert_reference_heading(root, rnd):
    """The reference-list title the paper renames (\\refname "Literature") shows "References" again."""
    words = _style_words()
    want = words.get("refname") or words.get("bibname")
    titles = [t for t in root.iterfind(".//ref-list/title") if want and " ".join("".join(t.itertext()).split()) == want]
    if not titles:
        return False
    t = rnd.choice(titles)
    for child in list(t):
        t.remove(child)
    t.text = "References"
    return f"reference-list title {want!r} became 'References'"


def m_duplicate_panel_marker(root, rnd):
    """One panel prints the marker of another panel of the same figure."""
    slots = _panel_marker_slots(root)
    pairs = [(a, b) for a in slots for b in slots
             if a[0] is b[0] and a[1] is not b[1] and "".join(a[2].itertext()).strip() != "".join(b[2].itertext()).strip()]
    if not pairs:
        return False
    a, b = rnd.choice(pairs)
    old = "".join(a[2].itertext()).strip()
    _set_marker(a[2], "".join(b[2].itertext()))
    return f"panel {a[1].get('id')} marker {old!r} became {''.join(b[2].itertext()).strip()!r}"


def m_truncate_footnote(root, rnd):
    fns = [fn for fn in root.iter("{*}fn") if fn.findall("{*}p")]
    rnd.shuffle(fns)
    for fn in fns:
        p = fn.findall("{*}p")[-1]
        nodes = [(p, "text")] + [(c, "tail") for c in p.iter() if c is not p]
        for el, attr in reversed(nodes):
            t = getattr(el, attr)
            if t and len(t.split()) > 1:
                words = t.split()
                # a trailing cite cluster is extra vs the source TeX; drop a source word
                for k in range(len(words) - 1, -1, -1):
                    if re.search(r"[A-Za-z]{3,}", words[k]):
                        del words[k]
                        setattr(el, attr, " ".join(words))
                        return f"{fn.get('id')}: dropped the last word"
                continue
    return False


_CURRENT = {"pid": None}  # the paper the loop is on: the two mutations below read its source for the macros it defines


def _paper_flat() -> str:
    pid = _CURRENT["pid"]
    path = _out() / pid / "01_sources" / "main_flat.tex" if pid else None
    return path.read_text(encoding="utf-8") if path is not None and path.is_file() else ""


def m_drop_environment_text(root, rnd):
    """A word the paper's own \\newenvironment prints (its begin code: "Proof sketch.") removed from the XML.
    The call sites do not hold that word, only the definition does: the source reader must expand the
    environment to know the XML lost it."""
    from src import typeset  # noqa: PLC0415
    from src.integrity import word_list  # noqa: PLC0415
    from src.texutil import split_document, tex_words  # noqa: PLC0415
    flat = _paper_flat()
    if not flat:
        return False
    _macros, envs = typeset.paper_table(flat)
    body = split_document(flat)[1]
    cands = []
    for e in envs:
        if re.search(r"\\begin\s*\{" + re.escape(e["name"]) + r"\}", body):
            ws = [w for w in word_list(" ".join(tex_words(typeset._clean(e.get("begin") or "")))) if len(w) > 2]
            if ws:
                cands.append((e["name"], ws))
    if not cands:
        return False
    rnd.shuffle(cands)
    for name, ws in cands:
        target = ws[-1]
        # A word the XML holds more often than the expanded source (a funding statement that repeats a sentence of the
        # acknowledgements, an excused duplicate) can lose one copy and still show every source occurrence: no loss to find.
        xml_n = sum(len(re.findall(r"(?<![A-Za-z])" + re.escape(target) + r"(?![A-Za-z])", t or "", re.I))
                    for el in root.iter() if isinstance(el.tag, str) for t in (el.text, el.tail))
        src_n = len(re.findall(r"(?<![A-Za-z])" + re.escape(target) + r"(?![A-Za-z])",
                               split_document(typeset.printed_flat(flat))[1], re.I))
        if xml_n > src_n:
            continue
        nodes = [(el, attr) for el in root.iter() if isinstance(el.tag, str) for attr in ("text", "tail")
                 if getattr(el, attr) and re.search(r"(?<![A-Za-z])" + re.escape(target) + r"(?![A-Za-z])", getattr(el, attr), re.I)]
        if nodes:
            el, attr = rnd.choice(nodes)
            setattr(el, attr, re.sub(r"(?<![A-Za-z])" + re.escape(target) + r"(?![A-Za-z])", "", getattr(el, attr), count=1, flags=re.I))
            return f"removed '{target}', printed by the definition of environment {name}"
    return False


def m_drop_macro_graphic(root, rnd):
    """An image that only a paper-defined macro's definition holds (\\myfig -> \\includegraphics) removed from the XML."""
    from src import typeset  # noqa: PLC0415
    from src.integrity import _GRAPHIC_CMD_RE, _stem_ext  # noqa: PLC0415
    from src.texutil import split_document  # noqa: PLC0415
    flat = _paper_flat()
    if not flat:
        return False
    plain = [_stem_ext(m.group(2))[0] for m in _GRAPHIC_CMD_RE.finditer(split_document(flat)[1])]
    full = [_stem_ext(m.group(2))[0] for m in _GRAPHIC_CMD_RE.finditer(split_document(typeset.printed_flat(flat))[1])]
    from collections import Counter  # noqa: PLC0415
    hidden = list((Counter(full) - Counter(plain)).elements())
    if not hidden:
        return False
    XL_ = "{http://www.w3.org/1999/xlink}href"
    stem = rnd.choice(hidden)
    gs = [g for g in root.iter("{*}graphic") if g.get("specific-use") != "web" and _stem_ext(g.get(XL_) or "")[0] == stem]
    if not gs:
        return False
    g = gs[0]
    g.getparent().remove(g)
    return f"removed the graphic {stem}, written only in a macro definition"


CATCH_REPORT = ""
EXPECTED_CATCHER = {
    "swap two sentences": "CHK-02 order / words",
    "move paragraph to another section": "CHK-02 order",
    "drop a heading": "CHK-11 sec_membership",
    "rename a heading": "CHK-11 sec_membership",
    "swap two sections": "CHK-11 sec_membership",
    "move a section between body and back": "CHK-11 sec_membership",
    "insert a sentence": "CHK-01 words_extras",
    "drop one word": "CHK-00 words",
    "duplicate a paragraph": "CHK-01 words_extras",
    "alter number in formula (MathML only)": "CHK-07 mathml_numbers",
    "alter number in formula (TeX+MathML)": "CHK-07 mathml_numbers",
    "reorder two table cells": "CHK-04 float_units (cells)",
    "swap two references": "references / order",
    "swap author order": "authors",
    "move a footnote marker": "footnotes",
    "drop-caption-word": "CHK-04 float_units (caption)",
    "reorder-caption-words": "CHK-02 order (caption sequence)",
    "drop-panel-label": "CHK-04 float_units (panel labels)",
    "alter-page": "printed / pdf_labels",
    "swap-footnote-label": "footnotes",
    "custom-meta prose": "front_dupes / unused_excuses",
    "MathML sign flip": "formula_mathml",
    "MathML identifier changed": "formula_mathml",
    "MathML identifiers swapped": "formula_mathml",
    "MathML number deleted": "formula_mathml",
    "MathML removed (one formula)": "formula_mathml",
    "MathML removed (all formulas)": "formula_mathml",
    "citation retargeted (text + rid)": "xref_targets / order",
    "citation retargeted (rid only)": "xref_targets / order",
    "figure/table xref retargeted": "xref_targets / xref_numbers / order",
    "equation xref retargeted": "xref_targets / xref_numbers / order",
    "section/statement xref retargeted": "xref_targets / xref_numbers / order",
    "numeric table cells swapped": "float_units (cell order)",
    "table rows swapped": "float_units (cell order)",
    "abstract word changed": "front_order",
    "abstract word dropped": "front_order",
    "abstract sentences swapped": "front_order",
    "title word dropped": "front_order",
    "inline formulas swapped": "order (formula_order)",
    "display formulas swapped": "order (formula_order)",
    "equation labels swapped": "disp_labels",
    "algorithm steps swapped": "order (algorithm)",
    "algorithm sentences swapped": "order (algorithm)",
    "reference author surnames swapped": "references (fields)",
    "reference year/volume swapped": "references",
    "text ext-link removed": "urls",
    "text ext-link href changed": "urls",
    "graphic hrefs swapped": "graphics",
    "float captions swapped": "order / float_units (captions)",
    "panel captions swapped": "order (caption segments)",
    "outer and panel caption swapped": "order (caption segments)",
    "panel caption removed": "words / order / float_units",
    "footnote truncated": "footnotes / words",
    "environment-printed word removed": "words",
    "macro-only graphic removed": "graphics / figures",
    "panel markers swapped": "panel_markers",
    "panel marker removed": "panel_markers",
    "panel marker duplicated": "panel_markers",
    "algorithm keyword reverted to the default": "style_words",
    "caption word reverted to the default": "style_words",
    "reference heading reverted to the default": "style_words",
}
# mutations whose own check must be the one that fails (the others count when any check fails)
REQUIRED_CATCHER = {"panel markers swapped": "panel_markers", "panel marker removed": "panel_markers",
                    "panel marker duplicated": "panel_markers",
                    "algorithm keyword reverted to the default": "style_words",
                    "caption word reverted to the default": "style_words",
                    "reference heading reverted to the default": "style_words"}

MUTS = [
    ("swap two sentences", m_swap_sentences),
    ("move paragraph to another section", m_move_paragraph),
    ("insert a sentence", m_insert_sentence),
    ("drop one word", m_drop_word),
    ("duplicate a paragraph", m_duplicate_paragraph),
    ("alter number in formula (MathML only)", m_formula_number_mathml),
    ("alter number in formula (TeX+MathML)", m_formula_number_both),
    ("reorder two table cells", m_reorder_cells),
    ("swap two references", m_swap_refs),
    ("swap author order", m_swap_authors),
    ("move a footnote marker", m_move_footnote),
    ("drop-caption-word", m_drop_caption_word),
    ("reorder-caption-words", m_reorder_caption_words),
    ("drop-panel-label", m_drop_panel_label),
    ("alter-page", m_alter_page),
    ("swap-footnote-label", m_swap_footnote_label),
    ("custom-meta prose", m_custom_meta_prose),
    ("drop a heading", m_drop_heading),
    ("rename a heading", m_rename_heading),
    ("swap two sections", m_swap_sections),
    ("move a section between body and back", m_move_section_body_back),
    ("MathML sign flip", m_mathml_sign),
    ("MathML identifier changed", m_mathml_identifier),
    ("MathML identifiers swapped", m_mathml_swap_identifiers),
    ("MathML number deleted", m_drop_mn),
    ("MathML removed (one formula)", m_drop_mathml),
    ("MathML removed (all formulas)", m_drop_all_mathml),
    ("citation retargeted (text + rid)", m_retarget_cite),
    ("citation retargeted (rid only)", m_retarget_cite_rid_only),
    ("figure/table xref retargeted", m_retarget_fig),
    ("equation xref retargeted", m_retarget_eq),
    ("section/statement xref retargeted", m_retarget_sec),
    ("numeric table cells swapped", m_swap_numeric_cells),
    ("table rows swapped", m_swap_table_rows),
    ("abstract word changed", m_replace_abstract_word),
    ("abstract word dropped", m_drop_abstract_word),
    ("abstract sentences swapped", m_swap_abstract_sentences),
    ("title word dropped", m_drop_title_word),
    ("inline formulas swapped", m_swap_inline_formulas),
    ("display formulas swapped", m_swap_display_formulas),
    ("equation labels swapped", m_swap_disp_labels),
    ("algorithm steps swapped", m_swap_algo_steps),
    ("algorithm sentences swapped", m_swap_algo_sentences),
    ("reference author surnames swapped", m_swap_ref_authors),
    ("reference year/volume swapped", m_swap_ref_fields),
    ("text ext-link removed", m_drop_extlink),
    ("text ext-link href changed", m_change_href),
    ("graphic hrefs swapped", m_swap_graphics),
    ("float captions swapped", m_swap_fig_captions),
    ("footnote truncated", m_truncate_footnote),
    ("panel captions swapped", m_swap_panel_captions),
    ("outer and panel caption swapped", m_swap_outer_and_panel_caption),
    ("panel caption removed", m_drop_panel_caption),
    ("environment-printed word removed", m_drop_environment_text),
    ("macro-only graphic removed", m_drop_macro_graphic),
    ("panel markers swapped", m_swap_panel_markers),
    ("panel marker removed", m_drop_panel_marker),
    ("panel marker duplicated", m_duplicate_panel_marker),
    ("algorithm keyword reverted to the default", m_revert_algorithm_keyword),
    ("caption word reverted to the default", m_revert_label_word),
    ("reference heading reverted to the default", m_revert_reference_heading),
]
# the review-2.10 kinds pick their target at random among the candidates: 2 seeds each
SEEDS_FOR = {name: 2 for name, _ in MUTS[20:]}

CHK11_MUTS = {
    "drop a heading", "rename a heading", "swap two sections",
    "move a section between body and back",
}


class _PdfCache:
    def __init__(self):
        self.cache = {}
        self._real = subprocess.run

    def run(self, cmd, *a, **kw):
        if isinstance(cmd, (list, tuple)) and cmd and str(cmd[0]).endswith("pdftotext"):
            key = tuple(cmd)
            if key not in self.cache:
                self.cache[key] = self._real(cmd, *a, **kw)
            return self.cache[key]
        return self._real(cmd, *a, **kw)


class MutationReleaseTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not ACC:
            raise unittest.SkipTest(f"no paper with a final XML in {SOURCE_OUTPUT}")
        _ensure_env()
        out = _out()
        cls.pdf = _PdfCache()
        cls.orig_xml = {}
        for pid in ACC:
            cls.orig_xml[pid] = (out / pid / f"{pid}.xml").read_bytes()

    def _run_fidelity(self, pid, root) -> set[str]:
        import fidelity as F
        out = _out()
        xml_path = out / pid / f"{pid}.xml"
        # write mutated, restore after
        xml_path.write_bytes(
            etree.tostring(root, xml_declaration=True, encoding="UTF-8")
        )
        captured = {}
        real_wj, real_wt = F.write_json, F.write_text
        F.write_json = lambda path, data: captured.__setitem__(
            str(path), data) or (path.write_text(json.dumps(data), encoding="utf-8")
                                 if False else None)
        # still write fidelity.json so status tooling ok, but capture
        def wj(path, data):
            captured[Path(path).name] = data
            return real_wj(path, data)
        F.write_json = wj
        F.write_text = lambda *a, **k: None
        old_run = subprocess.run
        subprocess.run = self.pdf.run  # type: ignore
        sys.argv = ["fidelity.py", pid]
        try:
            with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(io.StringIO()):
                try:
                    F.main()
                except SystemExit:
                    pass
        finally:
            subprocess.run = old_run
            F.write_json = real_wj
            F.write_text = real_wt
            xml_path.write_bytes(self.orig_xml[pid])
        rep = captured.get("fidelity.json")
        if rep is None:
            # fallback read
            fp = out / pid / "13_fidelity" / "fidelity.json"
            if fp.exists():
                rep = json.loads(fp.read_text())
        if not rep:
            return set(), set()
        fails = {c["check"] for c in rep.get("checks", [])
                 if not c.get("ok") and c.get("check") not in IGNORE}
        # REVIEW 2.10: only a FAILING fidelity check counts. `soft` holds "check: detail" of each
        # failing check, so on a paper whose base already fails a check, the mutation counts only
        # when that check now fails with a different finding. Passing checks, warn levels and the
        # harness's own oracles never count.
        soft = {f"{c['check']}: {c.get('detail')}" for c in rep.get("checks", [])
                if not c.get("ok") and c.get("check") not in IGNORE}
        return fails, soft

    def _base(self, pid):
        return etree.parse(
            str(_out() / pid / f"{pid}.xml"),
            etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True),
        ).getroot()

    def test_mutations_caught(self):
        """Every applicable mutation x seed must be caught (100%): the full matrix with LATEX_JATS_MUTATIONS_FULL=1 (the
        release gate), else the quick subset (see the module text)."""
        summary = {name: {"n": 0, "caught": 0, "miss": []} for name, _ in MUTS}
        papers = list(ACC)
        wanted = None                                   # {pid: {(kind, seed)}}: None = everything (full mode)
        if not FULL:
            bases = {pid: self._base(pid) for pid in ACC}
            fns = dict(MUTS)

            def applies(pid, kind, seed):
                _CURRENT["pid"] = pid
                return bool(fns[kind](copy.deepcopy(bases[pid]), random.Random(_stable_seed(pid, kind, seed))))
            plan = quick_plan(applies, list(ACC), [n for n, _ in MUTS], lambda k: SEEDS_FOR.get(k, SEEDS))
            wanted = {pid: set(cases) for pid, cases in plan.items()}
            papers = [pid for pid in ACC if pid in wanted]
        for pid in papers:
            _CURRENT["pid"] = pid
            base = self._base(pid)
            base_fails, base_soft = self._run_fidelity(pid, base)
            for name, fn in MUTS:
                for seed in range(SEEDS_FOR.get(name, SEEDS)):
                    if wanted is not None and (name, seed) not in wanted[pid]:
                        continue
                    root = copy.deepcopy(base)
                    rnd = random.Random(_stable_seed(pid, name, seed))
                    desc = fn(root, rnd)
                    if not desc:
                        continue
                    summary[name]["n"] += 1
                    fails_set, soft_set = self._run_fidelity(pid, root)
                    fails = fails_set - base_fails
                    soft = soft_set - base_soft
                    caught = bool(fails) or bool(soft)
                    if name in CHK11_MUTS:
                        caught = "sec_membership" in fails or any(x.startswith("sec_membership:") for x in soft)
                    if name in REQUIRED_CATCHER:
                        own = REQUIRED_CATCHER[name]
                        caught = own in fails or any(x.startswith(own + ":") for x in soft)
                    if caught:
                        summary[name]["caught"] += 1
                    else:
                        catcher = EXPECTED_CATCHER.get(name, "?")
                        summary[name]["miss"].append(
                            f"{pid} s{seed}: {desc} - expected catcher: {catcher}"
                        )

        lines = []
        hard_fail = False
        for name, s in summary.items():
            if s["n"] == 0:
                lines.append(f"SKIP {name}: no applicable cases")
                continue
            rate = s["caught"] / s["n"]
            ok = rate >= 1.0
            if ok:
                lines.append(f"OK {name}: {s['caught']}/{s['n']} ({rate:.0%})")
            else:
                miss = "; ".join(s["miss"][:5])
                lines.append(f"MISS {name} {miss}")
            if not ok:
                hard_fail = True
        report = "\n".join(lines)
        global CATCH_REPORT
        mode = ("FULL matrix (release gate)" if FULL else
                f"QUICK mode (seed {QUICK_SEED}, subset of the papers; LATEX_JATS_MUTATIONS_FULL=1 runs the release gate)")
        CATCH_REPORT = f"mutation catch, {mode}, on {', '.join(papers)}:\n{report}"
        print(f"\n{CATCH_REPORT}")
        # always assert
        if hard_fail:
            self.fail("mutation catch rate < 100%:\n" + report)
        # ensure at least some mutations ran
        self.assertTrue(any(s["n"] > 0 for s in summary.values()), report)


def _smoke_paper() -> str:
    if not ACC:
        raise unittest.SkipTest(f"no paper with a final XML in {SOURCE_OUTPUT}")
    return "1406.2661v1" if "1406.2661v1" in ACC else ACC[0]


class CaptionReorderMutation(unittest.TestCase):
    def test_does_not_swap_case_only_first_last(self):
        """1409 s2: a text node `The … the` before <sup> used to swap The/the, a CHK-02 no-op."""
        xml = etree.fromstring(
            b"<article><body><fig id='fig1'><caption><p>The cat sat the</p></caption></fig></body></article>"
        )
        self.assertTrue(m_reorder_caption_words(xml, random.Random(0)))
        words = (xml.find(".//{*}p").text or "").split()
        from src.integrity import normalize_word, word_list
        self.assertEqual(sorted(normalize_word(w) for w in words),
                         sorted(normalize_word(w) for w in "The cat sat the".split()))
        self.assertNotEqual(word_list(" ".join(words)), word_list("The cat sat the"))


    def test_punctuation_only_swap_is_not_a_mutation(self):
        xml = etree.fromstring(
            "<article><body><fig id='fig1'><caption><p>Loss \u2014 :</p></caption></fig></body></article>".encode()
        )
        self.assertFalse(m_reorder_caption_words(xml, random.Random(0)))
        self.assertEqual(xml.find(".//{*}p").text, "Loss \u2014 :")

    def test_swapped_captions_must_differ_in_words(self):
        xml = etree.fromstring(
            b"<article><body><fig id='f1'><caption><p>Training loss.</p></caption></fig>"
            b"<fig id='f2'><caption><p>Training loss</p></caption></fig></body></article>"
        )
        self.assertFalse(m_swap_fig_captions(xml, random.Random(0)))


class QuickPlanTest(unittest.TestCase):
    """d5: the quick mode keeps every kind that applies anywhere (the subset is justified here, on the real data)."""

    def test_the_subset_picks_a_real_paper_first_then_covers_the_rest(self):
        cover = {"a": {"1111.11111v1", "x_sim"}, "b": {"x_sim"}, "c": {"y_sim"}, "d": {"1111.11111v1"}, "e": set()}
        self.assertEqual(quick_papers(cover, ["x_sim", "y_sim", "1111.11111v1"]), ["1111.11111v1", "x_sim", "y_sim"])
        self.assertEqual(quick_papers({"a": {"x_sim"}, "b": {"y_sim"}, "c": {"x_sim", "y_sim"}}, ["y_sim", "x_sim"]), ["x_sim", "y_sim"])
        self.assertEqual(quick_papers({}, ["p"]), [])

    def test_a_kind_that_only_applies_on_another_seed_is_topped_up(self):
        table = {("p", "k1", 0), ("p", "k2", 1), ("q", "k3", 2)}
        applies = lambda pid, kind, seed: (pid, kind, seed) in table  # noqa: E731
        plan = quick_plan(applies, ["p", "q"], ["k1", "k2", "k3", "k4"], lambda k: 3)
        got = sorted((pid, k, sd) for pid, cases in plan.items() for k, sd in cases)
        self.assertEqual(got, [("p", "k1", 0), ("p", "k2", 1), ("q", "k3", 2)])      # k4 applies nowhere: no case

    def test_every_kind_that_applies_anywhere_has_a_quick_case_on_the_real_data(self):
        _smoke_paper()
        _ensure_env()
        bases = {pid: etree.parse(str(_out() / pid / f"{pid}.xml"),
                                  etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot() for pid in ACC}
        fns = dict(MUTS)
        memo: dict = {}

        def applies(pid, kind, seed):
            key = (pid, kind, seed)
            if key not in memo:
                _CURRENT["pid"] = pid
                memo[key] = bool(fns[kind](copy.deepcopy(bases[pid]), random.Random(_stable_seed(pid, kind, seed))))
            return memo[key]
        seeds_for = lambda k: SEEDS_FOR.get(k, SEEDS)  # noqa: E731
        plan = quick_plan(applies, list(ACC), list(fns), seeds_for)
        quick_kinds = {k for cases in plan.values() for k, _ in cases}
        everywhere = {k for k in fns for p in ACC for sd in range(seeds_for(k)) if applies(p, k, sd)}
        self.assertEqual(everywhere - quick_kinds, set(), "a kind with an applicable case has no quick case")
        for pid, cases in plan.items():                       # the plan holds applicable cases only
            for k, sd in cases:
                self.assertTrue(applies(pid, k, sd), (pid, k, sd))
        self.assertTrue(any(_REAL_ID.fullmatch(p) for p in plan) or not any(_REAL_ID.fullmatch(p) for p in ACC))
        self.assertLessEqual(len(plan), max(1, len(ACC) // 2))   # a subset, not the whole set
        print(f"\nquick subset: {sorted(plan)}: {sum(len(c) for c in plan.values())} cases of "
              f"{sum(applies(p, k, sd) for p in ACC for k in fns for sd in range(seeds_for(k)))} applicable")


class MutationHarnessWiringTest(unittest.TestCase):
    """Regression: harness and fidelity must mutate/read the same OUTPUT tree, a temp copy."""

    def test_out_matches_common_output_dir(self):
        _smoke_paper()
        _ensure_env()
        import src.common as common
        self.assertEqual(_out().resolve(), Path(common.OUTPUT_DIR).resolve())
        self.assertEqual(
            Path(os.environ["LATEX_JATS_OUTPUT"]).resolve(),
            Path(common.OUTPUT_DIR).resolve(),
        )

    def test_mutations_never_touch_data_output(self):
        pid = _smoke_paper()
        _ensure_env()
        self.assertNotEqual(_out().resolve(), DATA_OUTPUT.resolve())
        self.assertNotEqual(_out().resolve(), SOURCE_OUTPUT.resolve())
        self.assertTrue(str(_out().resolve()).startswith(str(Path(tempfile.gettempdir()).resolve())))
        real = SOURCE_OUTPUT / pid / f"{pid}.xml"
        before = real.read_bytes()
        self.pdf = _PdfCache()
        self.orig_xml = {pid: (_out() / pid / f"{pid}.xml").read_bytes()}
        root = etree.fromstring(self.orig_xml[pid])
        self.assertTrue(m_insert_sentence(root, random.Random(0)))
        MutationReleaseTest._run_fidelity(self, pid, root)
        self.assertEqual(real.read_bytes(), before)
        self.assertEqual((_out() / pid / f"{pid}.xml").read_bytes(), self.orig_xml[pid])  # copy restored too

    def test_insert_sentence_caught_on_fresh_paper(self):
        """One-paper smoke: inserted prose must fail CHK-01 words_extras."""
        pid = _smoke_paper()
        _ensure_env()
        out = _out()
        xml = out / pid / f"{pid}.xml"
        if not xml.is_file():
            self.skipTest(f"missing {xml}")
        self.pdf = _PdfCache()
        self.orig_xml = {pid: xml.read_bytes()}
        base = etree.parse(
            str(xml),
            etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True),
        ).getroot()
        base_fails, base_soft = MutationReleaseTest._run_fidelity(self, pid, base)
        root = copy.deepcopy(base)
        self.assertTrue(m_insert_sentence(root, random.Random(0)))
        fails, soft = MutationReleaseTest._run_fidelity(self, pid, root)
        self.assertTrue(
            (fails - base_fails) or (soft - base_soft),
            f"insert not caught; new_fails={fails - base_fails} soft={soft - base_soft}",
        )
        self.assertIn("words_extras", fails - base_fails)

    def test_duplicate_paragraph_caught_on_fresh_paper(self):
        pid = _smoke_paper()
        _ensure_env()
        out = _out()
        xml = out / pid / f"{pid}.xml"
        if not xml.is_file():
            self.skipTest(f"missing {xml}")
        self.pdf = _PdfCache()
        self.orig_xml = {pid: xml.read_bytes()}
        base = etree.parse(
            str(xml),
            etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True),
        ).getroot()
        base_fails, base_soft = MutationReleaseTest._run_fidelity(self, pid, base)
        root = copy.deepcopy(base)
        self.assertTrue(m_duplicate_paragraph(root, random.Random(0)))
        fails, soft = MutationReleaseTest._run_fidelity(self, pid, root)
        self.assertTrue(
            (fails - base_fails) or (soft - base_soft),
            f"duplicate not caught; new_fails={fails - base_fails} soft={soft - base_soft}",
        )
        self.assertIn("words_extras", fails - base_fails)


class MutationOracleRegressionTest(unittest.TestCase):
    """Targeted oracles for the last mutfix misses (author-fix / fn-label no-op)."""

    def test_stable_seed_is_process_independent(self):
        a = _stable_seed("1910.10683v4", "swap author order", 0)
        b = _stable_seed("1910.10683v4", "swap author order", 0)
        self.assertEqual(a, b)
        self.assertNotEqual(a, _stable_seed("1910.10683v4", "swap author order", 1))

    def test_author_seq_detects_swap(self):
        """On every present paper with two or more distinct authors."""
        _smoke_paper()
        _ensure_env()
        out = _out()
        tried = 0
        for pid in ACC:
            _CURRENT["pid"] = pid
            base = etree.parse(
                str(out / pid / f"{pid}.xml"),
                etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True),
            ).getroot()
            if len(set(_author_seq(base))) < 2:
                continue
            root = copy.deepcopy(base)
            self.assertTrue(m_swap_authors(root, random.Random(0)), pid)
            self.assertNotEqual(_author_seq(root), _author_seq(base), pid)
            tried += 1
        if not tried:
            self.skipTest("no present paper has two or more authors")

    def test_swap_footnote_label_requires_unequal_texts(self):
        root = etree.fromstring(
            b"<article><fn id=\"fn1\"><label>1</label></fn>"
            b"<fn id=\"fn2\"><label>1</label></fn>"
            b"<fn id=\"fn3\"><label>2</label></fn></article>"
        )
        # With only equal-text pairs among first two, mutation must still find 1<->2.
        self.assertTrue(m_swap_footnote_label(root, random.Random(0)))
        labs = [l.text for l in root.findall(".//{*}fn/{*}label")]
        self.assertNotEqual(labs, ["1", "1", "2"])
        # All labels identical -> cannot apply
        root2 = etree.fromstring(
            b"<article><fn id=\"a\"><label>1</label></fn>"
            b"<fn id=\"b\"><label>1</label></fn></article>"
        )
        self.assertFalse(m_swap_footnote_label(root2, random.Random(0)))


if __name__ == "__main__":
    unittest.main()
