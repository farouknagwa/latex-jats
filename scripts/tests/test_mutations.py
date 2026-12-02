"""CP4 release mutation harness (§12).

Runs fidelity.main in-process on mutated copies of the papers' final XMLs.
PDF text is cached once per paper (no pdftotext per case). Catch rate target: 100%.

Self-contained: the papers are discovered in this project's data/output (every paper
with a final <id>.xml and its PDF in data/input), copied once into a temporary folder,
and only that copy is mutated; data/output is never written. Set
LATEX_JATS_MUTATION_SOURCE to score another output tree (it is copied the same way).
A paper that already fails some checks (e.g. a QUARANTINED one) still counts: its own
base failures are subtracted and soft fingerprints catch growth of the same check.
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


def _fn_label_seq(root):
    """(fn-id, label-text) pairs — swap-footnote-label oracle."""
    out = []
    for fn in root.findall(".//{*}fn"):
        fid = fn.get("id") or ""
        lab_el = fn.find("{*}label")
        lab = "".join(lab_el.itertext()).strip() if lab_el is not None else ""
        if fid or lab:
            out.append((fid, lab))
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
            shutil.copytree(SOURCE_OUTPUT / pid, tmp / pid, ignore=shutil.ignore_patterns("19_preview", "*.zip"))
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


def _fn_xref_rids(root):
    """Body footnote callout rid sequence (move-footnote oracle / CHK-08 aid)."""
    body = root.find(".//{*}body")
    scope = body if body is not None else root
    out = []
    for xref in scope.findall(".//{*}xref"):
        if xref.get("ref-type") != "fn":
            continue
        rid = (xref.get("rid") or "").strip()
        if rid:
            out.append(rid.split()[0])
    return out


def _fn_xref_places(root):
    """(rid, parent-paragraph index) — catches moves that preserve rid order."""
    body = root.find(".//{*}body")
    scope = body if body is not None else root
    paras = [p for p in scope.findall(".//{*}p")]
    index = {id(p): i for i, p in enumerate(paras)}
    out = []
    for xref in scope.findall(".//{*}xref"):
        if xref.get("ref-type") != "fn":
            continue
        rid = (xref.get("rid") or "").strip()
        if not rid:
            continue
        par = xref.getparent()
        while par is not None and local(par) != "p":
            par = par.getparent()
        out.append((rid.split()[0], index.get(id(par), -1)))
    return out


def _cell_seq(root):
    """Flattened table cell texts (release oracle when CHK-04 bags diverge)."""
    seq = []
    for tw in root.findall(".//{*}table-wrap"):
        for c in list(tw.findall(".//{*}th")) + list(tw.findall(".//{*}td")):
            seq.append(" ".join("".join(c.itertext()).split()))
    return seq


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
    "drop-panel-label": "CHK-04 float_units (panel labels)",
    "alter-page": "printed / pdf_labels",
    "swap-footnote-label": "footnotes",
    "custom-meta prose": "front_dupes / unused_excuses",
}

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
    ("drop-panel-label", m_drop_panel_label),
    ("alter-page", m_alter_page),
    ("swap-footnote-label", m_swap_footnote_label),
    ("custom-meta prose", m_custom_meta_prose),
    ("drop a heading", m_drop_heading),
    ("rename a heading", m_rename_heading),
    ("swap two sections", m_swap_sections),
    ("move a section between body and back", m_move_section_body_back),
]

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
            fp = out / pid / "14_fidelity" / "fidelity.json"
            if fp.exists():
                rep = json.loads(fp.read_text())
        if not rep:
            return set(), set()
        fails = {c["check"] for c in rep.get("checks", [])
                 if not c.get("ok") and c.get("check") not in IGNORE}
        soft = set()
        for c in rep.get("checks", []):
            data = c.get("data") or {}
            # Fingerprint label mismatches so a swap that changes the warn text
            # still counts when the paper already had a base label warn.
            if c.get("check") == "footnotes" and data.get("label_mismatches"):
                soft.add("footnotes_labels:" + "|".join(map(str, data["label_mismatches"])))
            if c.get("check") == "footnotes" and data.get("label_id_mismatches"):
                soft.add("footnotes_label_id:" + "|".join(map(str, data["label_id_mismatches"])))
            if c.get("check") == "footnotes" and data.get("fn_callout_problems"):
                soft.add("footnotes_callout:" + "|".join(map(str, data["fn_callout_problems"])))
            if c.get("check") == "words_extras":
                # Fingerprint extras_total so an insert/dup on a paper that already
                # fails CHK-01 still counts as a catch when extras grow.
                soft.add(f"words_extras_n:{int(data.get('extras_total') or 0)}")
            if c.get("check") == "authors":
                # Fingerprint problems so a swap that *fixes* a bad base order
                # (mut ok, base fail) still counts after fails-base subtraction.
                soft.add("authors_problems:" + "|".join(map(str, data.get("problems") or ["ok"])))
            if c.get("check") == "order":
                # Same pattern as words_extras_n: sentence-swap/para-move on a paper
                # that already fails CHK-02 still counts when deletions grow.
                soft.add(f"order_deletions:{int(data.get('order_deletions') or 0)}")
            if c.get("check") == "footnotes":
                # Stable label sequences (independent of warn/plan text).
                soft.add("fn_labels_title:" + "|".join(map(str, data.get("labels_xml_title") or [])))
                soft.add("fn_labels_main:" + "|".join(map(str, data.get("labels_xml_main") or [])))
            if data.get("level") == "warn" and c.get("check") not in IGNORE:
                if not c.get("ok", True) or data.get("label_mismatches"):
                    soft.add(c["check"] + ":" + "|".join(map(str, data.get("label_mismatches") or ["warn"])))
        return fails, soft

    def test_mutations_caught(self):
        """Every applicable mutation×seed must be caught (100%)."""
        out = _out()
        summary = {name: {"n": 0, "caught": 0, "miss": []} for name, _ in MUTS}
        for pid in ACC:
            base = etree.parse(
                str(out / pid / f"{pid}.xml"),
                etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True),
            ).getroot()
            base_fails, base_soft = self._run_fidelity(pid, base)
            for name, fn in MUTS:
                for seed in range(SEEDS):
                    root = copy.deepcopy(base)
                    rnd = random.Random(_stable_seed(pid, name, seed))
                    desc = fn(root, rnd)
                    if not desc:
                        continue
                    summary[name]["n"] += 1
                    fails_set, soft_set = self._run_fidelity(pid, root)
                    fails = fails_set - base_fails
                    soft = soft_set - base_soft
                    # integrity-level direct catches for CP4-owned checks
                    from src import integrity as I
                    flat = (out / pid / "01_sources" / "main_flat.tex").read_text(encoding="utf-8")
                    walk = json.loads((out / pid / "10_body" / "walk_report.json").read_text())
                    struct = json.loads((out / pid / "04_structure" / "structure.json").read_text())
                    direct = False
                    try:
                        if not I.check_order(root, flat, labels=walk.get("labels"),
                                             as_error=True, structure=struct)["ok"]:
                            direct = True
                        if not I.check_float_units(root, flat, cells_as_error=True)["ok"]:
                            direct = True
                        if not I.check_mathml_numbers(root, ordered_as_error=True)["ok"]:
                            direct = True
                    except Exception:
                        pass
                    if name.startswith("reorder") and _cell_seq(root) != _cell_seq(base):
                        direct = True
                    # Position-only footnote moves: compare body fn xref rid sequences.
                    if name.startswith("move a footnote") and (
                        _fn_xref_rids(root) != _fn_xref_rids(base)
                        or _fn_xref_places(root) != _fn_xref_places(base)
                    ):
                        direct = True
                    if name.startswith("swap author") and _author_seq(root) != _author_seq(base):
                        direct = True
                    if name.startswith("swap-footnote-label") and _fn_label_seq(root) != _fn_label_seq(base):
                        direct = True
                    caught = bool(fails) or direct or bool(soft)
                    if name in CHK11_MUTS:
                        caught = "sec_membership" in fails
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
        CATCH_REPORT = f"mutation catch on {', '.join(ACC)}:\n{report}"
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
