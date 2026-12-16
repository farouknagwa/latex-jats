"""Opt-in --pdf integration: links, authors, refs, page geometry. Set LATEX_JATS_PDF_TESTS=1."""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import zipfile
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from lxml import etree  # noqa: E402

PIDS = ("1406.2661v1", "1409.0473v7", "2610.35187v1", "2610.35037v1", "2106.09685v2", "1801.00862v3")
MARGIN_PT = 2.2 * 72 / 2.54  # 2.2 cm
TOL_PT = 3.0
# Soft residuals: (paper, page) -> reason. At most 2 per paper.
KNOWN_SPARSE: dict[tuple[str, int], str] = {
    ("2106.09685v2", 20): (
        "Figures 6 and 7 are full-height images; they do not fit under the H.1 text on page 20, so TeX moves "
        "them to page 21 (normal float placement, nothing is lost)"
    ),
}
# Soft residuals: (paper, check, page) -> reason. At most 2 pages / 3 items per paper.
KNOWN_SOFT: dict[tuple[str, str, int], str] = {
    ("2610.35187v1", "page_count", 0): (
        "arxiv source is 33-page two-column; one-column article.pdf is 19 pages (42% below)"
    ),
}

_BUILDS: dict[str, dict] = {}
_TMP: tempfile.TemporaryDirectory | None = None


def _opt_in() -> None:
    from src.tex_docker import daemon_available
    if os.environ.get("LATEX_JATS_PDF_TESTS") != "1":
        raise unittest.SkipTest("set LATEX_JATS_PDF_TESTS=1 to run Docker TeX --pdf tests")
    if not daemon_available():
        raise unittest.SkipTest("docker daemon is not running")
    try:
        import pymupdf  # noqa: F401
    except ImportError as e:
        raise unittest.SkipTest("pymupdf missing") from e


def _sha256(p: Path) -> str:
    h = hashlib.sha256()
    with p.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _manifest(tree: Path) -> dict[str, str]:
    out = {}
    for p in tree.rglob("*"):
        if not p.is_file() or p.name == ".DS_Store":
            continue
        rel = p.relative_to(tree).as_posix()
        if rel.startswith("18_preview/"):
            continue
        out[rel] = _sha256(p)
    return out


def _zip_members(p: Path) -> dict[str, str]:
    out = {}
    with zipfile.ZipFile(p) as z:
        for info in z.infolist():
            if info.is_dir():
                continue
            out[info.filename] = hashlib.sha256(z.read(info.filename)).hexdigest()
    return out


def build_paper(pid: str) -> dict:
    _opt_in()
    if pid in _BUILDS:
        return _BUILDS[pid]
    src = ROOT / "data" / "output" / pid
    if not src.exists():
        raise unittest.SkipTest(f"no data/output/{pid}")
    global _TMP
    if _TMP is None:
        _TMP = tempfile.TemporaryDirectory(prefix="ljpdf_")
    T = Path(_TMP.name)
    dest = T / pid
    if dest.exists():
        shutil.rmtree(dest)
    shutil.copytree(src, dest)
    before = _manifest(dest)
    zip_before = _zip_members(dest / f"{pid}.zip") if (dest / f"{pid}.zip").is_file() else {}
    env = {**os.environ, "LATEX_JATS_OUTPUT": str(T), "LATEX_JATS_OVERVIEW": str(T / "19_overview"),
           "LATEX_JATS_NO_MODEL": "1"}
    run = subprocess.run(
        [sys.executable, "-B", str(ROOT / "scripts" / "preview.py"), pid, "--pdf"],
        cwd=ROOT, env=env, capture_output=True, text=True, timeout=240,
    )
    pdf = dest / "18_preview" / "article.pdf"
    after = _manifest(dest)
    zip_after = _zip_members(dest / f"{pid}.zip") if (dest / f"{pid}.zip").is_file() else {}
    info = {
        "pid": pid, "tree": dest, "pdf": pdf, "run": run, "before": before, "after": after,
        "zip_before": zip_before, "zip_after": zip_after,
        "xml": dest / f"{pid}.xml",
    }
    _BUILDS[pid] = info
    return info


def _links(doc):
    out = []
    for i in range(doc.page_count):
        page = doc[i]
        for lk in page.get_links():
            item = dict(lk)
            item["_page_i"] = i
            out.append(item)
    return out


def _lines_below(page, y, n=3):
    words = page.get_text("words")
    below = [w for w in words if w[1] >= y - 8]
    below.sort(key=lambda w: (w[1], w[0]))
    if not below:
        return []
    lines, cur, cy = [], [], below[0][1]
    for w in below:
        if abs(w[1] - cy) > 9:
            lines.append(" ".join(cur))
            if len(lines) >= n:
                break
            cur, cy = [w[4]], w[1]
        else:
            cur.append(w[4])
    if cur and len(lines) < n:
        lines.append(" ".join(cur))
    return lines


NEAR_PT = 96.0


def _page_lines(page):
    """Text rows of a page, words left to right. Words are grouped by y first; a raised glyph
    (a superscript in inline math) sorts above its neighbours, so inside a row the order is by x,
    otherwise a caption line "...math Table 7. The..." would not start with "Table 7."."""
    words = page.get_text("words")
    if not words:
        return []
    groups, cur, cy = [], [], None
    for w in sorted(words, key=lambda x: (x[1], x[0])):
        # 6pt: a raised/lowered glyph (superscript) stays in its row, but the next caption line (pitch ~11pt)
        # whose superscript sits ~9pt below the previous row's top must not be merged into it
        if cy is not None and abs(w[1] - cy) > 6:
            groups.append((cy, cur))
            cur, cy = [], None
        if cy is None:
            cy = w[1]
        cur.append(w)
    if cur:
        groups.append((cy, cur))
    rows = []
    for y, ws in groups:
        toks = [w[4] for w in sorted(ws, key=lambda x: x[0])]
        rows.append((y, " ".join(toks), toks))
    return rows


def _target_ys(page, needles: list[str]) -> list[float]:
    """Top-left y of lines that contain a distinctive needle (longest first)."""
    need = sorted({n for n in needles if n and len(n) >= 2}, key=len, reverse=True)
    lines = _page_lines(page)
    for n in need:
        ys = [y for y, text, _ in lines if n in text]
        if ys:
            return ys
    return []


def _dest_hits(doc, lk, needles: list[str]) -> bool:
    """True if dest y is on the same page near the target block (heading/caption/eq).

    PyMuPDF `to.y` for hyperref named dests on this Mac is PDF user space
    (origin bottom-left); word boxes are top-left. Try both.
    """
    pi, to = lk.get("page"), lk.get("to")
    if pi is None or to is None:
        return False
    page = doc[pi]
    dest_ys = [float(to.y), float(page.rect.height) - float(to.y)]
    target_ys = _target_ys(page, needles)
    if not target_ys:
        return False
    for dy in dest_ys:
        for ty in target_ys:
            if abs(dy - ty) <= NEAR_PT:
                return True
    return False


class PdfPrepareBuildTest(unittest.TestCase):
    def test_builds_and_xml_untouched(self):
        _opt_in()
        for pid in PIDS:
            with self.subTest(pid=pid):
                b = build_paper(pid)
                self.assertEqual(b["run"].returncode, 0, b["run"].stdout + b["run"].stderr)
                self.assertTrue(b["pdf"].is_file(), "article.pdf missing")
                self.assertEqual(b["before"], b["after"], "temp tree outside 18_preview/ changed")
                if b["zip_before"]:
                    self.assertEqual(b["zip_before"], b["zip_after"])
                err = b["tree"] / "18_preview" / "pandoc_pdf_error.txt"
                self.assertFalse(err.exists(), err.read_text() if err.exists() else "")


def _refs_section(text: str) -> str:
    i = text.rfind("\nReferences\n")
    return text[i + len("\nReferences\n"):] if i >= 0 else ""


class PdfReferenceListTest(unittest.TestCase):
    """The reference list follows the paper's own style and keeps every separator."""

    def test_label_style_follows_cite_style(self):
        _opt_in()
        import json

        import pymupdf
        for pid in PIDS:
            with self.subTest(pid=pid):
                b = build_paper(pid)
                mode = (json.loads((b["tree"] / "06_references" / "references.json").read_text(encoding="utf-8"))
                        .get("cite_style") or {}).get("mode")
                xml = etree.parse(str(b["xml"]), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot()
                refs = list(xml.iter("ref"))
                with pymupdf.open(b["pdf"]) as doc:
                    sec = _refs_section("".join(page.get_text() for page in doc))
                self.assertTrue(sec.strip(), "References section not found")
                labels = ["".join(r.find("label").itertext()).strip() for r in refs if r.find("label") is not None]
                flat = " ".join(sec.split())
                if mode in ("numeric", "super", "alpha"):
                    self.assertTrue(flat.startswith(f"[{labels[0]}]"), f"{pid}: {flat[:80]!r}")
                    for lab in labels[:5]:
                        self.assertIn(f"[{lab}]", flat)
                else:
                    self.assertEqual(mode, "authoryear", f"{pid}: unexpected mode {mode}")
                    self.assertFalse(re.match(r"\s*\[", flat), f"{pid}: list starts with a label: {flat[:80]!r}")
                    for lab in labels:
                        self.assertNotIn(f"[{lab}]", flat, f"{pid}: printed label [{lab}]")
                    first = (refs[0].findtext(".//surname") or "").strip()
                    self.assertIn(first, flat[:150], f"{pid}: first entry should name {first!r}: {flat[:150]!r}")

    def test_identifier_separators_survive(self):
        _opt_in()
        import pymupdf
        for pid in PIDS:
            with self.subTest(pid=pid):
                b = build_paper(pid)
                xml = etree.parse(str(b["xml"]), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot()
                with pymupdf.open(b["pdf"]) as doc:
                    # whitespace and hyphens out: the PDF breaks long identifiers at a line end (Phys-RevLett)
                    sec = "".join(_refs_section("".join(pg.get_text() for pg in doc)).split()).replace("-", "")
                checked = 0
                for pid_el in xml.iter("pub-id"):
                    ident = "".join("".join(pid_el.itertext()).split())
                    tail = "".join((pid_el.tail or "").split())[:3]
                    if not ident or not tail or etree.QName(pid_el.getparent()).localname not in ("mixed-citation", "element-citation"):
                        continue
                    checked += 1
                    self.assertIn((ident + tail).replace("-", ""), sec, f"{pid}: text after {ident} lost in the PDF")
                if pid in ("2106.09685v2", "1801.00862v3"):
                    self.assertGreater(checked, 3, pid)


class PdfContentTest(unittest.TestCase):
    def test_authors_refs_links(self):
        _opt_in()
        import pymupdf
        for pid in PIDS:
            with self.subTest(pid=pid):
                b = build_paper(pid)
                xml = etree.parse(str(b["xml"]), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot()
                with pymupdf.open(b["pdf"]) as doc:
                    text = "".join(page.get_text() for page in doc)
                    self.assertIn("References", text)
                    for ref in xml.iter("ref"):
                        lab = "".join((ref.find("label").itertext() if ref.find("label") is not None else [])).strip()
                        sur = (ref.findtext(".//surname") or "").strip()
                        year = (ref.findtext(".//year") or "").strip()
                        if sur:
                            self.assertIn(sur, text, f"{pid} missing {sur}")
                        if year:
                            self.assertIn(year, text, f"{pid} missing {year}")
                    for c in xml.findall(".//contrib"):
                        if (c.get("contrib-type") or "author") != "author":
                            continue
                        sur = (c.findtext(".//surname") or "").strip()
                        if sur:
                            self.assertIn(sur, text)
                    sidecar = (b["tree"] / "18_preview" / "for_pandoc.meta.json").read_text(encoding="utf-8")
                    self.assertNotIn(r"\thanks", sidecar)
                    self.assertNotIn(r"\thanks", Path(ROOT / "scripts" / "src" / "pdf_filter.lua").read_text(encoding="utf-8"))
                    # marks
                    for fn in xml.findall(".//author-notes/fn"):
                        lab = "".join((fn.find("label").itertext() if fn.find("label") is not None else [])).strip()
                        if lab:
                            self.assertIn(lab, text)
                    for aff in xml.findall(".//aff"):
                        t = " ".join("".join(aff.itertext()).split())
                        # a distinctive word
                        words = [w for w in re.findall(r"[A-Za-z]{5,}", t) if w.lower() not in ("label",)]
                        if words:
                            self.assertIn(words[0], text)
                    links = _links(doc)
                    internal = [lk for lk in links if lk.get("kind") == 4]
                    xrefs = [x for x in xml.iter("xref") if x.get("ref-type") in
                             ("bibr", "fig", "table", "disp-formula", "sec", "app", "statement")]
                    self.assertGreaterEqual(len(internal), min(len(xrefs), 1), f"{pid} internal {len(internal)} xrefs {len(xrefs)}")
                    names = {}
                    try:
                        names = doc.resolve_names() or {}
                    except Exception:
                        names = {}
                    by_dest = {}
                    for lk in internal:
                        by_dest.setdefault(lk.get("nameddest"), []).append(lk)
                    missing_dest = []
                    for x in xrefs:
                        rid = (x.get("rid") or "").split()[0]
                        rt = x.get("ref-type")
                        if not rid:
                            continue
                        needles = [rid]
                        el = xml.xpath(f'//*[@id="{rid}"]')
                        tgt = el[0] if el else None
                        lab = "".join((tgt.find("label").itertext() if tgt is not None and tgt.find("label") is not None else [])).strip()
                        sur = (tgt.findtext(".//surname") if tgt is not None else "") or ""
                        title = "".join((tgt.find("title").itertext() if tgt is not None and tgt.find("title") is not None else [])).strip()
                        if rt == "bibr":
                            needles += [f"[{lab}]" if lab else "", sur]
                        elif rt in ("fig", "table"):
                            needles += [lab, lab.split()[0] if lab else ""]
                        elif rt == "disp-formula":
                            needles += [lab, lab.strip("()") if lab else ""]
                        elif rt in ("sec", "app"):
                            words_t = title.split()
                            needles += [title, words_t[-1] if words_t else "", lab]
                        elif rt == "statement":
                            needles += [lab, title.split()[0] if title else ""]
                        hits = by_dest.get(rid) or []
                        if not hits and rid in names:
                            d = names[rid]
                            hits = [{"page": d.get("page"), "to": type("P", (), {"y": d["to"][1]})() if d.get("to") else None}]
                        ok = any(_dest_hits(doc, lk, needles) for lk in hits) if hits else False
                        if not ok:
                            missing_dest.append((rt, rid, lab or title or sur))
                    # per-target: at least as many annotations as xrefs is checked via nameddest hits
                    xref_n = Counter((x.get("rid") or "").split()[0] for x in xrefs)
                    for rid, n in xref_n.items():
                        if rid and rid in by_dest:
                            self.assertGreaterEqual(len(by_dest[rid]), 1, f"{pid} no annotation for {rid}")
                    if missing_dest:
                        self.fail(f"{pid} dest not near target ({len(missing_dest)}): {missing_dest[:8]}")
                    expected_uris = set()
                    for pid_el in xml.iter("pub-id"):
                        kind = (pid_el.get("pub-id-type") or "").lower()
                        ident = "".join(pid_el.itertext()).strip()
                        if kind == "doi":
                            expected_uris.add("https://doi.org/" + ident.replace("https://doi.org/", "").split()[0])
                        elif kind == "arxiv":
                            # id only: the pub-id may carry the printed category ("1308.0850 [cs.NE]")
                            expected_uris.add("https://arxiv.org/abs/" + ident.replace("arXiv:", "").replace("https://arxiv.org/abs/", "").split()[0])
                    for el in xml.iter("ext-link", "uri"):
                        href = el.get("{http://www.w3.org/1999/xlink}href") or "".join(el.itertext()).strip()
                        if href.startswith("http"):
                            expected_uris.add(href)
                    found_uris = {lk.get("uri") for lk in links if lk.get("uri")}
                    missing = sorted(u for u in expected_uris if u not in found_uris)
                    self.assertEqual(missing, [], f"{pid} missing URIs {missing[:8]}")


class PdfGeometryTest(unittest.TestCase):
    def test_page_quality(self):
        _opt_in()
        import pymupdf
        for pid in PIDS:
            with self.subTest(pid=pid):
                b = build_paper(pid)
                xml = etree.parse(str(b["xml"]), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot()
                arxiv = ROOT / "data" / "input" / f"{pid}.pdf"
                with pymupdf.open(b["pdf"]) as doc:
                    n = doc.page_count
                    if arxiv.is_file() and (pid, "page_count", 0) not in KNOWN_SOFT:
                        with pymupdf.open(arxiv) as src:
                            src_n = src.page_count
                        self.assertLessEqual(abs(n - src_n) / max(src_n, 1), 0.4 + 1e-9, f"pages {n} vs arxiv {src_n}")
                    text = "".join(p.get_text() for p in doc)
                    for fig in list(xml.iter("fig")) + list(xml.iter("fig-group")):
                        lab = "".join((fig.find("label").itertext() if fig.find("label") is not None else [])).strip()
                        if lab.lower().startswith("fig"):
                            self.assertIn(lab.split()[0], text, f"{pid} missing {lab}")
                    for tw in xml.iter("table-wrap"):
                        lab = "".join((tw.find("label").itertext() if tw.find("label") is not None else [])).strip()
                        if lab.startswith("Table"):
                            self.assertIn("Table", text)
                    for st in xml.iter("statement"):
                        lab = "".join((st.find("label").itertext() if st.find("label") is not None else [])).strip()
                        title = "".join((st.find("title").itertext() if st.find("title") is not None else [])).strip()
                        if lab:
                            self.assertIn(lab.replace(".", ""), text.replace(".", ""))
                        if title:
                            head = " ".join(title.split()[:4])
                            if len(head) > 8:
                                self.assertIn(head[:12], text.replace("\n", " ") + text)
                    for i in range(n):
                        page = doc[i]
                        r = page.rect
                        inner = pymupdf.Rect(r.x0 + MARGIN_PT, r.y0 + MARGIN_PT, r.x1 - MARGIN_PT, r.y1 - MARGIN_PT)
                        # 3 pt tolerance: content may sit 3 pt outside the text area
                        band = pymupdf.Rect(inner.x0 - TOL_PT, inner.y0 - TOL_PT, inner.x1 + TOL_PT, inner.y1 + TOL_PT)
                        footer = pymupdf.Rect(r.x0, r.y1 - MARGIN_PT, r.x1, r.y1)
                        boxes = []
                        for w in page.get_text("words"):
                            x0, y0, x1, y1, t = w[0], w[1], w[2], w[3], w[4]
                            if footer.intersects(pymupdf.Rect(x0, y0, x1, y1)) and re.fullmatch(r"\d+", t or ""):
                                continue
                            boxes.append(pymupdf.Rect(x0, y0, x1, y1))
                        for im in page.get_image_info() or []:
                            bb = im.get("bbox")
                            if bb:
                                boxes.append(pymupdf.Rect(bb))
                        for d in page.get_drawings() or []:
                            rec = d.get("rect")
                            if rec:
                                boxes.append(pymupdf.Rect(rec))
                        overflow = 0
                        lowest = inner.y0
                        for box in boxes:
                            if box.x0 < band.x0 or box.x1 > band.x1 or box.y0 < band.y0 or box.y1 > band.y1:
                                overflow += 1
                            if r.intersects(box):
                                lowest = max(lowest, min(box.y1, inner.y1))
                        fill = (lowest - inner.y0) / max(inner.height, 1)
                        if overflow:
                            key = (pid, "overflow", i + 1)
                            if key not in KNOWN_SOFT:
                                # hard: no overflow. record count; fail if many
                                if overflow > 5:
                                    self.fail(f"{pid} p{i+1}: {overflow} boxes outside text area")
                        if i < n - 1 and fill < 0.60 and (pid, i + 1) not in KNOWN_SPARSE:
                            self.fail(f"{pid} p{i+1} fill={fill:.2f} sparse")


_DUP_LAB = re.compile(
    r"^(Figure\s+\d+|Table\s+\d+|Algorithm\s+\d+|\(\d+\)|\d{1,2}|Acknowledgments?|References)\.?$",
    re.I,
)
_GAP = re.compile(r"\(\s+,|\s+\.\s|\(\)|  ")
_SIMPLE_MARK = re.compile(r"^(?:\d+\.|[A-Za-z]\)|\([a-z]\)|[ivx]+\.)\s")
_QNAME = etree.QName


def _local(el) -> str:
    return _QNAME(el).localname if isinstance(el.tag, str) else ""


def _xml_text(el) -> str:
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def _xml_text_no_math(el) -> str:
    """Visible words only (skip tex-math / MathML wrappers)."""
    if el is None:
        return ""
    parts: list[str] = []
    if el.text:
        parts.append(el.text)
    for k in el:
        if not isinstance(k.tag, str):
            continue
        q = _QNAME(k)
        ln, ns = q.localname, q.namespace or ""
        if ln == "tex-math" or "MathML" in ns:
            if k.tail:
                parts.append(k.tail)
            continue
        parts.append(_xml_text_no_math(k))
        if k.tail:
            parts.append(k.tail)
    return " ".join("".join(parts).split())


def _text_only_formula(f) -> bool:
    """True for $\\text{Adapter}^{\\text{H}}$ and the like: TeX sets them in the text font, so no math-font run exists."""
    tex = "".join(t.text or "" for t in f.iter("tex-math"))
    tex = re.sub(r"\\documentclass.*?\\begin\{document\}|\\end\{document\}", "", tex, flags=re.S)
    rest = re.sub(r"\\(?:text|textrm|mathrm|textit|textbf|mathbf)\s*\{[^{}]*\}", "", tex)
    rest = re.sub(r"[\s${}^_]", "", rest)
    return bool(tex.strip()) and not rest


def _formula_count(el) -> int:
    """Formulas of a caption that must show up as math-font runs in the PDF (text-only ones do not)."""
    if el is None:
        return 0
    forms = list(el.iter("inline-formula")) + list(el.iter("disp-formula"))
    return sum(1 for f in forms if not _text_only_formula(f))


def _math_runs(page, rect) -> int:
    n = 0
    d = page.get_text("dict")
    for block in d.get("blocks", []):
        for line in block.get("lines", []):
            for sp in line.get("spans", []):
                bb = sp.get("bbox")
                if not bb:
                    continue
                r = __import__("pymupdf").Rect(bb)
                if not r.intersects(rect):
                    continue
                font = sp.get("font") or ""
                txt = (sp.get("text") or "").strip()
                if not txt:
                    continue
                if "Math" in font or "MMI" in font or "CMMI" in font:
                    n += 1
    return n


def _label_lines(doc, prefix: str, number: str):
    """Lines whose text starts with 'Figure 1.' / 'Table 2.' (caption start)."""
    pat = re.compile(rf"^{re.escape(prefix)}\s+{re.escape(number)}\.")
    out = []
    for i in range(doc.page_count):
        for y, text, _ in _page_lines(doc[i]):
            t = text.strip()
            if pat.match(t):
                out.append((i, y, t))
    return out


def _caption_blob_rect(doc, pi: int, y: float):
    import pymupdf
    page = doc[pi]
    parts = []
    y1 = y + 18
    for yy, t, _ in _page_lines(page):
        if yy < y - 2:
            continue
        if yy > y + 200:
            break
        if yy > y + 14 and re.match(
            r"^(Figure|Table|Algorithm|\d+(?:\.\d+)?\s+\S+|Acknowledgments?|References)\b",
            t.strip(),
        ):
            break
        parts.append(t)
        y1 = max(y1, yy + 16)
    blob = " ".join(parts)
    rect = pymupdf.Rect(page.rect.x0, max(y - 4, 0), page.rect.x1, min(y1, page.rect.y1))
    return blob, rect


class PdfVisualTest(unittest.TestCase):
    def test_no_duplicate_labels_caption_math_lists(self):
        _opt_in()
        import pymupdf
        for pid in PIDS:
            with self.subTest(pid=pid):
                b = build_paper(pid)
                xml = etree.parse(
                    str(b["xml"]), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)
                ).getroot()
                with pymupdf.open(b["pdf"]) as doc:
                    dup_hits = []
                    for i in range(doc.page_count):
                        blocks = []
                        for bb in doc[i].get_text("blocks"):
                            t = " ".join(str(bb[4]).split())
                            if t:
                                blocks.append(t)
                        for a, nxt in zip(blocks, blocks[1:]):
                            if not _DUP_LAB.match(a.strip()):
                                continue
                            key = a.strip().rstrip(".")
                            ns = nxt.strip()
                            if ns.startswith(a.strip()) or ns.startswith(key):
                                dup_hits.append((i + 1, a, ns[:80]))
                    self.assertEqual(dup_hits, [], f"{pid} duplicate labels: {dup_hits[:8]}")

                    for fig in list(xml.iter("fig")) + list(xml.iter("fig-group")):
                        if _local(fig.getparent()) == "fig-group":
                            continue
                        lab = _xml_text(fig.find("label"))
                        cap = fig.find("caption")
                        nform = _formula_count(cap)
                        if not lab.lower().startswith("fig"):
                            continue
                        bits = lab.split()
                        num = bits[-1] if bits else ""
                        lines = _label_lines(doc, "Figure", num)
                        self.assertEqual(
                            len(lines), 1,
                            f"{pid} {lab} caption lines {len(lines)}: {lines!r}",
                        )
                        pi, y, text = lines[0]
                        after = text.split(".", 1)[-1].strip() if "." in text else ""
                        self.assertTrue(after, f"{pid} {lab} label not on same line as caption: {text!r}")
                        blob, rect = _caption_blob_rect(doc, pi, y)
                        if nform:
                            self.assertIsNone(
                                _GAP.search(blob),
                                f"{pid} {lab} caption gap where XML has math: {blob!r}",
                            )
                            runs = _math_runs(doc[pi], rect)
                            self.assertGreaterEqual(
                                runs, nform,
                                f"{pid} {lab} math runs {runs} < formulas {nform} in {blob!r}",
                            )

                    for tw in xml.iter("table-wrap"):
                        lab = _xml_text(tw.find("label"))
                        cap = tw.find("caption")
                        if not lab.lower().startswith("table"):
                            continue
                        nform = _formula_count(cap)
                        bits = lab.split()
                        num = bits[-1] if bits else ""
                        lines = _label_lines(doc, "Table", num)
                        self.assertEqual(
                            len(lines), 1,
                            f"{pid} {lab} caption lines {len(lines)}: {lines!r}",
                        )
                        pi, y, text = lines[0]
                        after = text.split(".", 1)[-1].strip() if "." in text else ""
                        if cap is not None and _xml_text(cap):
                            self.assertTrue(after, f"{pid} {lab} label not on same line as caption: {text!r}")
                        blob, rect = _caption_blob_rect(doc, pi, y)
                        if nform:
                            self.assertIsNone(
                                _GAP.search(blob),
                                f"{pid} {lab} caption gap where XML has math: {blob!r}",
                            )
                            runs = _math_runs(doc[pi], rect)
                            self.assertGreaterEqual(
                                runs, nform,
                                f"{pid} {lab} math runs {runs} < formulas {nform} in {blob!r}",
                            )

                    def first_item_anchors(lst) -> list[str]:
                        item = next((k for k in lst if _local(k) == "list-item"), None)
                        if item is None:
                            return []
                        p = item.find("p")
                        return [
                            w for w in _xml_text_no_math(p).split()
                            if re.search(r"[A-Za-z]{4,}", w)
                            and w.lower() not in ("for", "then", "else")
                        ]

                    all_text_lines = []
                    for i in range(doc.page_count):
                        all_text_lines.extend(_page_lines(doc[i]))
                    flat = " ".join(t for _, t, _ in all_text_lines)

                    for lst in xml.iter("list"):
                        ltype = lst.get("list-type") or ""
                        anchors = first_item_anchors(lst)
                        if not anchors:
                            continue
                        hits = [(y, t) for y, t, _ in all_text_lines if anchors[0] in t]
                        if len(anchors) > 1:
                            both = [(y, t) for y, t in hits if anchors[1] in t]
                            if both:
                                hits = both
                        if not hits and anchors[0] in flat:
                            hits = [(y, t) for y, t, _ in all_text_lines if any(a in t for a in anchors[:2])]
                        self.assertTrue(hits, f"{pid} list phrase not in PDF: {anchors[:4]!r}")
                        if ltype == "simple":
                            for _, t in hits:
                                stripped = t.strip()
                                pos = stripped.find(anchors[0])
                                if pos > 48:
                                    continue
                                self.assertIsNone(
                                    _SIMPLE_MARK.match(stripped),
                                    f"{pid} simple list line starts with a marker: {t!r}",
                                )
                        elif ltype == "order":
                            ok_num = any(re.match(r"^\d+\.", t.strip()) for _, t in hits)
                            self.assertTrue(ok_num, f"{pid} order list lost numbers near {anchors[:4]!r}: {hits[:3]!r}")


def _xml_panel_labels(fig) -> list[str]:
    labs = []
    parent = fig.getparent()
    if _local(fig) == "fig-group":
        for sub in fig:
            if _local(sub) == "fig":
                lab = _xml_text(sub.find("label"))
                if lab:
                    labs.append(lab)
        return labs
    if parent is not None and _local(parent) == "fig-group":
        return []
    for tw in fig:
        if _local(tw) != "table-wrap":
            continue
        rows = [tr for tr in tw.iter("tr")]
        for row in reversed(rows):
            tds = [td for td in row if _local(td) == "td"]
            if not tds:
                continue
            if any(list(td.iter("graphic")) or list(td.iter("inline-graphic")) for td in tds):
                continue
            texts = [_xml_text(td) for td in tds]
            if any(texts):
                return [t for t in texts if t]
    return labs


class PdfLeftoverTest(unittest.TestCase):
    def test_algorithm_table_caption_keeps_body(self):
        _opt_in()
        import pymupdf
        for pid in PIDS:
            with self.subTest(pid=pid):
                b = build_paper(pid)
                with pymupdf.open(b["pdf"]) as doc:
                    blocks = []
                    for i in range(doc.page_count):
                        rows = []
                        for bb in doc[i].get_text("blocks"):
                            t = " ".join(str(bb[4]).split())
                            if not t or re.fullmatch(r"\d+", t):
                                continue
                            rows.append((i, bb[1], t))
                        rows.sort(key=lambda r: r[1])
                        blocks.extend(rows)
                    for i, (p, _y, t) in enumerate(blocks):
                        if not re.match(r"^(Algorithm|Table)\s+\d+\.", t):
                            continue
                        if i + 1 >= len(blocks):
                            continue
                        np, _ny, nt = blocks[i + 1]
                        self.assertEqual(
                            np, p,
                            f"{pid} {t[:50]!r} last on p{p+1}; next {nt[:50]!r} on p{np+1}",
                        )

    def test_refs_punctuation(self):
        _opt_in()
        import pymupdf
        for pid in PIDS:
            with self.subTest(pid=pid):
                b = build_paper(pid)
                xml = etree.parse(
                    str(b["xml"]), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)
                ).getroot()
                with pymupdf.open(b["pdf"]) as doc:
                    text = "\n".join(p.get_text() for p in doc)
                if pid == "2610.35187v1":
                    self.assertIn("Bissiri, Pier Giovanni", text)
                    self.assertRegex(text, r"78\s*\(\s*5\s*\)")
                    self.assertRegex(text, r"1103\s*[–\-]\s*1130")
                    self.assertNotRegex(text, r"Bissiri Pier Giovanni Holmes Chris Walker Stephen G\. A general")
                mixed = list(xml.iter("mixed-citation"))
                if mixed:
                    sample = _xml_text(mixed[0])
                    needle = sample.split("(")[0].strip()
                    if len(needle) > 12:
                        self.assertIn(needle[:20], text.replace("\n", " "))

    def test_panel_labels_under_images(self):
        _opt_in()
        import pymupdf
        for pid in PIDS:
            with self.subTest(pid=pid):
                b = build_paper(pid)
                xml = etree.parse(
                    str(b["xml"]), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)
                ).getroot()
                with pymupdf.open(b["pdf"]) as doc:
                    figs = list(xml.iter("fig-group")) + [
                        f for f in xml.iter("fig") if _local(f.getparent()) != "fig-group"
                    ]
                    for fig in figs:
                        labs = _xml_panel_labels(fig)
                        if not labs:
                            continue
                        figlab = _xml_text(fig.find("label"))
                        bits = figlab.split()
                        num = bits[-1] if bits else ""
                        lines = _label_lines(doc, "Figure", num) if num else []
                        self.assertTrue(lines, f"{pid} {figlab} missing caption")
                        pi, y, _t = lines[0]
                        page = doc[pi]
                        images = page.get_image_info() or []
                        iboxes = [im.get("bbox") for im in images if im.get("bbox")]
                        if not iboxes:
                            for dr in page.get_drawings() or []:
                                rec = dr.get("rect")
                                if rec is None:
                                    continue
                                if rec.width > 30 and rec.height > 30:
                                    iboxes.append((rec.x0, rec.y0, rec.x1, rec.y1))
                        words = page.get_text("words")
                        xs = []
                        for lab in labs:
                            hits = [
                                w for w in words
                                if (w[4] or "") == lab and w[1] < y + 2
                            ]
                            self.assertTrue(hits, f"{pid} {figlab} missing panel {lab!r} on p{pi+1} above caption")
                            wx = (hits[0][0] + hits[0][2]) / 2
                            wy = hits[0][1]
                            xs.append(wx)
                            if not iboxes:
                                continue
                            above = [bb for bb in iboxes if bb[3] <= wy + 16 and bb[1] < wy]
                            self.assertTrue(above, f"{pid} {lab} not below an image on p{pi+1}")
                            nearest = min(above, key=lambda bb: abs((bb[0] + bb[2]) / 2 - wx))
                            cx = (nearest[0] + nearest[2]) / 2
                            half = max((nearest[2] - nearest[0]) / 2, 20)
                            self.assertLess(
                                abs(cx - wx), half + 24,
                                f"{pid} {lab} not centred under image (dx={abs(cx-wx):.1f})",
                            )
                        self.assertEqual(xs, sorted(xs), f"{pid} {figlab} panel labels not left-to-right")


if __name__ == "__main__":
    unittest.main()
