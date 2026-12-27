"""Smoke test of the `preview` stage on copies of the real outputs (never touches data/output).

Run from the project root:  python3 -B -m unittest discover -s scripts/tests -v
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from lxml import etree, html as lhtml

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "data" / "output"
# Pinned from the XML; 1409 fig=6 is the fig-group (4 panels) plus 2 other figs.
# 1406/authorheads: tabular image grids are fig-groups (4+4 panels) plus the remaining fig;
# authorheads also has the injected two-panel minipage figure.
PAPERS = {
    "1406.2661v1": {"math": 200, "fig": 9, "table": 2},
    "1409.0473v7": {"math": 196, "fig": 6, "table": 3},
    "2610.35187v1": {"math": 505, "fig": 2, "table": 3},
    # samples 4-6 (2026-11-19), counted from the XML: 79 display + 313 inline formulas, no figures or tables
    "2610.35037v1": {"math": 392, "fig": 0, "table": 0},
    "2106.09685v2": {"math": 631, "fig": 8, "table": 18},
    "1801.00862v3": {"math": 69, "fig": 0, "table": 0},
    # author-heading test variant of 1406 (data/input has its own tar+pdf), counted from its XML 2026-12-08
    # (200 from 1406 + the injected \\tag{ProbeA} display)
    "1406.2661v1_authorheads": {"math": 201, "fig": 11, "table": 2},
    # simulation papers (review 2026-12-14, data/input/<id>.tar.gz + .pdf), counted from their XML 2026-12-16
    # 2 of the 507 formulas are in reference titles (R13); they carry MathML too (R13b), so the page shows all 507 <math>
    "2610.35187v1_simrefs": {"math": 507, "fig": 2, "table": 3},
    "1406.2661v1_simnum": {"math": 203, "fig": 13, "table": 2},
    "1406.2661v1_simfront": {"math": 200, "fig": 9, "table": 2},
    "1406.2661v1_simcites": {"math": 200, "fig": 9, "table": 2},
    "1406.2661v1_simfacts": {"math": 201, "fig": 10, "table": 2},
    # simauth and simgraph (counted from their XML 2026-12-16); simgraph: 200 + the end code's $\square$, 9 + the probe figure
    "1406.2661v1_simauth": {"math": 200, "fig": 9, "table": 2},
    "1406.2661v1_simgraph": {"math": 201, "fig": 10, "table": 2},
    # simfloat (two supplementary figures, one with a one-word caption) and simbook (report class, chapters)
    "1406.2661v1_simfloat": {"math": 200, "fig": 11, "table": 2},
    "1406.2661v1_simbook": {"math": 3, "fig": 3, "table": 1},
    # alg (Phase 5, counted from its XML 2026-12-22): the base's 200 formulas + the $k$ of the injected \REQUIRE
    "1406.2661v1_alg": {"math": 201, "fig": 9, "table": 2},
    # the sims of rounds 2-4 (first paid runs 2026-12-22 and 2026-12-24, counted from their XML); alg2/alg2p replace the base algorithm
    # by one with fewer formulas ($k$, $m$ only); alg2's algorithm2e body converts since r3-2 (same 187 formulas before and after)
    "1406.2661v1_alg2": {"math": 187, "fig": 9, "table": 2},
    "1406.2661v1_alg2p": {"math": 185, "fig": 9, "table": 2},
    "1406.2661v1_drawing": {"math": 200, "fig": 12, "table": 2},
    "1406.2661v1_envs": {"math": 203, "fig": 10, "table": 2},
    "1406.2661v1_lang": {"math": 200, "fig": 9, "table": 2},
    "1406.2661v1_lists": {"math": 200, "fig": 9, "table": 2},
    "1406.2661v1_marks": {"math": 200, "fig": 9, "table": 2},
    "1406.2661v1_simappend": {"math": 200, "fig": 12, "table": 2},
    "1406.2661v1_simmyfig": {"math": 200, "fig": 12, "table": 2},
    "1406.2661v1_simsubbox": {"math": 200, "fig": 9, "table": 9},
    "1406.2661v1_simsubfl": {"math": 200, "fig": 9, "table": 5},
    "1406.2661v1_simsubtab": {"math": 200, "fig": 9, "table": 8},
    "1406.2661v1_simxparse": {"math": 200, "fig": 13, "table": 2},
    "1406.2661v1_subfig": {"math": 200, "fig": 14, "table": 2},
    # 24-25 Dec 2026: title and authors through macros (the two formulas of the macro title count), S1/T1 numbering, local pgfpicture wrapper
    "1406.2661v1_simtitle": {"math": 202, "fig": 9, "table": 2},
    "1406.2661v1_simdotless": {"math": 200, "fig": 9, "table": 2},
    "1406.2661v1_drawingpgf": {"math": 200, "fig": 10, "table": 2},
    "1406.2661v1_algstar": {"math": 201, "fig": 9, "table": 2},   # the `_alg` algorithm as a starred float
}
KEPT = ["{pid}.xml", "13_fidelity/fidelity.json", "14_pmc_style/pmc_style.json"]

FORBIDDEN = (
    "syncbtn", "syncon", "sync scroll", "onPdfScroll", "lockLeft", "lastSync", "syncOn",
    "showSrc", "srcbtn", "srcpop", "nomatch", "no PDF match", "anchors", "⇢", "</>",
    "#hits", "hitsBox", "hitRows", 'id="hits"',
)
SKIP_ASSET_SUFFIXES = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")
SKIP_ASSET_NAMES = {"pdf-data.js", "pdf-text.js"}  # PDF payload / letters stream, not page code

JS_KEYWORDS = {
    "break", "case", "catch", "class", "const", "continue", "debugger", "default", "delete",
    "do", "else", "export", "extends", "finally", "for", "function", "if", "import", "in",
    "instanceof", "let", "new", "return", "super", "switch", "this", "throw", "try", "typeof",
    "var", "void", "while", "with", "yield", "async", "await", "of", "true", "false", "null",
    "undefined", "from",
}
BROWSER_GLOBALS = {
    "window", "document", "Date", "Math", "Promise", "Array", "Object", "String", "Number",
    "Boolean", "RegExp", "Error", "JSON", "Map", "Set", "WeakMap", "WeakSet", "Symbol",
    "Uint8Array", "Int8Array", "Uint16Array", "Int16Array", "Uint32Array", "Int32Array",
    "Float32Array", "Float64Array", "ArrayBuffer", "DataView", "atob", "btoa", "parseInt",
    "parseFloat", "isNaN", "isFinite", "encodeURIComponent", "decodeURIComponent",
    "encodeURI", "decodeURI", "setTimeout", "clearTimeout", "setInterval", "clearInterval",
    "requestAnimationFrame", "cancelAnimationFrame", "console", "navigator", "location",
    "history", "Image", "Node", "Element", "Event", "MouseEvent", "KeyboardEvent",
    "CustomEvent", "Intl", "URL", "Blob", "File", "FileReader", "Worker", "performance",
    "getComputedStyle", "MutationObserver", "IntersectionObserver", "ResizeObserver",
    "XMLHttpRequest", "Infinity", "NaN", "arguments", "globalThis", "self", "MathJax",
    "pdfjsLib", "PREVIEW_DATA", "PDF_B64", "PDF_TEXT", "PreviewSearch", "Range",
    "CSS", "Highlight",
}
IDENT = re.compile(r"[A-Za-z_$][\w$]*")


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


_REGEX_PREV = set("=(:!?&|,;{[+~*%<>^")


def _strip_js_strings_comments(src: str) -> str:
    out = []
    i, n = 0, len(src)
    while i < n:
        c = src[i]
        nxt = src[i + 1] if i + 1 < n else ""
        if c == "/" and nxt == "/":
            i = src.find("\n", i)
            if i < 0:
                break
            out.append("\n")
            i += 1
            continue
        if c == "/" and nxt == "*":
            j = src.find("*/", i + 2)
            i = n if j < 0 else j + 2
            out.append(" ")
            continue
        if c == "/":
            prev = next((ch for ch in reversed(out) if not ch.isspace()), "")
            if prev in _REGEX_PREV or not prev:
                i += 1
                while i < n:
                    if src[i] == "\\":
                        i += 2
                        continue
                    if src[i] == "/":
                        i += 1
                        while i < n and src[i] in "gimsuyd":
                            i += 1
                        break
                    i += 1
                out.append(" ")
                continue
        if c in "\"'":
            q = c
            i += 1
            while i < n:
                if src[i] == "\\":
                    i += 2
                    continue
                if src[i] == q:
                    i += 1
                    break
                i += 1
            out.append('""')
            continue
        out.append(c)
        i += 1
    return "".join(out)


def declared_js_names(src: str) -> set[str]:
    code = _strip_js_strings_comments(src)
    names: set[str] = set()
    for m in re.finditer(r"\bfunction\s+([A-Za-z_$][\w$]*)\s*\(", code):
        names.add(m.group(1))
    for m in re.finditer(r"\bfunction\s*(?:[A-Za-z_$][\w$]*)?\s*\(([^)]*)\)", code):
        for p in m.group(1).split(","):
            p = p.strip()
            if p:
                names.add(p.split("=")[0].strip())
    for m in re.finditer(r"\b(?:var|let|const)\s+", code):
        rest = code[m.end():]
        depth = 0
        buf = []
        for ch in rest:
            if ch in "([{":
                depth += 1
            elif ch in ")]}":
                depth = max(0, depth - 1)
            elif ch == ";" and depth == 0:
                break
            elif ch == "," and depth == 0:
                buf.append(ch)
                continue
            buf.append(ch)
        for part in "".join(buf).split(","):
            ident = IDENT.match(part.strip())
            if ident:
                names.add(ident.group(0))
    return names


def extra_js_globals(src: str) -> set[str]:
    """Names defined on window.* in companion scripts (data.js, pdf-data.js, …)."""
    names: set[str] = set()
    for m in re.finditer(r"\bwindow\.([A-Za-z_$][\w$]*)", src):
        names.add(m.group(1))
    return names


def undeclared_js_uses(preview_js: str, extras: set[str]) -> set[str]:
    code = _strip_js_strings_comments(preview_js)
    declared = declared_js_names(preview_js) | BROWSER_GLOBALS | JS_KEYWORDS | extras
    used: set[str] = set()
    for m in IDENT.finditer(code):
        name = m.group(0)
        if name in declared:
            continue
        prev = code[m.start() - 1] if m.start() else ""
        if prev == ".":
            continue
        rest = code[m.end():]
        nxt = rest.lstrip()[:1]
        if nxt == ":":  # object-literal key (or unused label)
            continue
        used.add(name)
    return used


def present_papers() -> list[str]:
    if not OUTPUT.is_dir():
        return []
    return sorted(
        d.name for d in OUTPUT.iterdir()
        if d.is_dir() and (d / f"{d.name}.xml").is_file()
    )


def asset_files(assets: Path) -> list[Path]:
    files = []
    for p in assets.rglob("*"):
        if not p.is_file():
            continue
        if "vendor" in p.relative_to(assets).parts:
            continue
        if p.name in SKIP_ASSET_NAMES or p.suffix.lower() in SKIP_ASSET_SUFFIXES:
            continue
        files.append(p)
    return files


def assert_no_forbidden(tc: unittest.TestCase, text: str, label: str) -> None:
    for tok in FORBIDDEN:
        tc.assertNotIn(tok, text, f"{label} still contains {tok!r}")


class PreviewSourceTest(unittest.TestCase):
    """Fast checks that do not need paper data."""

    def test_generated_page_has_no_removed_ui(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import preview
        from src.preview_assets import CSS, JS
        doc = lhtml.fromstring(preview.page("0000.00000v1", "<div id='jats'></div>", False))
        self.assertIsNone(doc.get_element_by_id("syncbtn", None))
        self.assertIsNone(doc.get_element_by_id("srcpop", None))
        self.assertIsNotNone(doc.get_element_by_id("q", None))
        self.assertIsNone(doc.get_element_by_id("hits", None))
        self.assertIsNotNone(doc.get_element_by_id("findbar", None))
        self.assertIsNotNone(doc.get_element_by_id("fcount", None))
        self.assertIsNotNone(doc.get_element_by_id("fprev", None))
        self.assertIsNotNone(doc.get_element_by_id("fnext", None))
        assert_no_forbidden(self, preview.page("0000.00000v1", "<div id='jats'></div>", False), "page()")
        assert_no_forbidden(self, CSS, "preview.css source")
        assert_no_forbidden(self, JS, "preview.js source")
        extras = extra_js_globals(JS)
        leftover = undeclared_js_uses(JS, extras)
        self.assertFalse(leftover, f"undeclared identifiers in preview.js: {sorted(leftover)}")
        self.assertIn("isEvalSupported: false", JS)
        self.assertIn("enableScripting: false", JS)
        self.assertNotIn("pdf.min.js", JS)
        # Chrome refuses module loads from file:// (S4): no import() of a file URL, the module texts
        # come in classic scripts and run from blob:/data: URLs
        self.assertNotIn("import(new URL(", JS)
        self.assertNotIn("workerSrc", JS)
        self.assertIn("import(URL.createObjectURL(new Blob([window.PDFJS_LIB_SRC]", JS)
        self.assertIn("new Worker('data:text/javascript;charset=utf-8,' + encodeURIComponent(window.PDFJS_WORKER_SRC)", JS)
        html = preview.page("0000.00000v1", "<div id='jats'></div>", False)
        self.assertNotIn("pdf.min.js", html)
        self.assertNotIn("pdf.worker.min.js", html)
        self.assertNotIn('type="module"', html)
        self.assertLess(html.index("assets/vendor/pdfjs-lib.js"), html.index("assets/preview.js"))
        self.assertLess(html.index("assets/vendor/pdfjs-worker.js"), html.index("assets/preview.js"))

    def test_pdfjs_pin_is_6_5_438(self):
        sys.path.insert(0, str(ROOT / "scripts"))
        import setup
        import preview
        pdf = [lib for lib in setup.WEB_VENDOR if lib["dir"].startswith("pdfjs-")]
        self.assertEqual(len(pdf), 1)
        self.assertEqual(pdf[0]["dir"], "pdfjs-6.5.438")
        self.assertEqual(pdf[0]["sha256"], "7461aefcd27c4ef0dd76f9ca5760f09466eb6b3f934432670c12132e7b3d6faa")
        dests = {dest for dest, _sha in pdf[0]["files"].values()}
        self.assertIn("pdf.min.mjs", dests)
        self.assertIn("pdf.worker.min.mjs", dests)
        self.assertNotIn("pdf.min.js", dests)
        self.assertEqual(preview.VENDOR_FILES["pdf.min.mjs"], "pdfjs-6.5.438/pdf.min.mjs")
        self.assertEqual(preview.VENDOR_FILES["pdf.worker.min.mjs"], "pdfjs-6.5.438/pdf.worker.min.mjs")
        self.assertNotIn("pdf.min.js", preview.VENDOR_FILES)

    def test_go_with_dom_stub(self):
        """Exercise go() with a minimal DOM stub (S2 verify route a)."""
        node = shutil.which("node")
        if not node:
            self.skipTest("node missing")
        sys.path.insert(0, str(ROOT / "scripts"))
        from src.preview_assets import JS
        m = re.search(r"function go\(id, scrollHtml\)\{.*?\n\}", JS, re.S)
        self.assertIsNotNone(m, "go() not found in preview.js")
        stub = r"""
const {JSDOM} = (() => { try { return require("jsdom"); } catch (e) { return {JSDOM: null}; } })();
class ClassList {
  constructor(){ this._s = new Set(); }
  add(x){ this._s.add(x); }
  remove(x){ this._s.delete(x); }
  contains(x){ return this._s.has(x); }
  toggle(x, on){ if (on === undefined) { if (this._s.has(x)) this._s.delete(x); else this._s.add(x); return this._s.has(x); }
    if (on) this._s.add(x); else this._s.delete(x); return on; }
}
class El {
  constructor(){ this.scrollTop = 100; this.classList = new ClassList(); this.offsetWidth = 10;
    this.style = {}; this.id = ""; }
  getBoundingClientRect(){ return {top: 80, left: 0, bottom: 100, right: 10, width: 10, height: 20}; }
}
const left = new El();
const target = new El(); target.id = "sec1";
const document = { getElementById(id){ return id === "sec1" ? target : null; } };
"""
        script = stub + "\n" + m.group(0) + "\ngo('sec1', true);\n" \
            "if (!target.classList.contains('focus')) { console.error('no focus'); process.exit(1); }\n" \
            "if (!(left.scrollTop !== 100 || target.classList.contains('focus'))) { process.exit(1); }\n" \
            "console.log('go_ok', left.scrollTop, [...target.classList._s]);\n"
        run = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=20)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.assertIn("go_ok", run.stdout)


class PreviewTest(unittest.TestCase):
    def run_paper(self, pid: str, want: dict) -> None:
        src = OUTPUT / pid
        if not src.exists():
            self.skipTest(f"no data/output/{pid}")
        with tempfile.TemporaryDirectory() as tmp:
            T = Path(tmp)
            shutil.copytree(src, T / pid, ignore=lambda d, names: ["18_preview", "19_preview"] if Path(d) == src else [])
            before = {k: sha(T / pid / k.format(pid=pid)) for k in KEPT if (T / pid / k.format(pid=pid)).exists()}
            run = subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "preview.py"), pid, "--no-pdf"], cwd=ROOT,
                                 env={**os.environ, "LATEX_JATS_OUTPUT": str(T), "LATEX_JATS_OVERVIEW": str(T / "19_overview")}, capture_output=True, text=True, timeout=300)
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)

            out = T / pid / "18_preview"
            assets = out / "assets"
            for name in ("data.js", "pdf-data.js", "pdf-text.js", "search-core.js", "preview.js", "preview.css",
                         "vendor/mml-svg.js", "vendor/pdfjs-lib.js", "vendor/pdfjs-worker.js"):
                self.assertTrue((assets / name).is_file(), name)
            sys.path.insert(0, str(ROOT / "scripts"))
            import preview
            for name, (dest, var) in preview.MODULE_TEXT.items():  # the module text, unchanged, in a classic script
                wrapped = (assets / "vendor" / dest).read_text(encoding="utf-8")
                self.assertTrue(wrapped.startswith(f"window.{var}="), dest)
                self.assertEqual(json.loads(wrapped[len(f"window.{var}="):].rstrip().rstrip(";")),
                                 (ROOT / "scripts" / "vendor" / preview.VENDOR_FILES[name]).read_text(encoding="utf-8"))
                self.assertFalse((assets / "vendor" / name).exists(), name)
            page = (out / "index.html").read_text(encoding="utf-8")
            doc = lhtml.fromstring(page)
            self.assertIsNotNone(doc.get_element_by_id("q", None))
            self.assertIsNone(doc.get_element_by_id("hits", None))
            self.assertIsNotNone(doc.get_element_by_id("findbar", None))
            self.assertIsNotNone(doc.get_element_by_id("fcount", None))
            self.assertIsNotNone(doc.get_element_by_id("fprev", None))
            self.assertIsNotNone(doc.get_element_by_id("fnext", None))
            self.assertIn("assets/search-core.js", page)
            self.assertIn("assets/pdf-text.js", page)
            raw_idx = (assets / "pdf-text.js").read_text(encoding="utf-8")
            idx = json.loads(raw_idx.removeprefix("window.PDF_TEXT=").rstrip().rstrip(";").replace("<\\/", "</"))
            self.assertIn("pages", idx)
            info = shutil.which("pdfinfo")
            pdf_in = ROOT / "data" / "input" / f"{pid}.pdf"
            if info and pdf_in.is_file():
                inf = subprocess.run([info, str(pdf_in)], capture_output=True, text=True, timeout=30)
                m = re.search(r"Pages:\s+(\d+)", inf.stdout)
                if m:
                    self.assertEqual(len(idx["pages"]), int(m.group(1)))

            # offline: no network URLs in the page's own src/href, none in our JS/CSS, no modules, no fetch
            for el in doc.iter():
                if not isinstance(el.tag, str):
                    continue
                for attr in ("src", "href"):
                    v = el.get(attr) or ""
                    if v.startswith(("http://", "https://")):
                        self.assertIsNotNone(next((a for a in el.iterancestors() if a.get("id") == "jats"), None),
                                             f"network URL outside the article: {v}")
            self.assertNotIn('type="module"', page)
            for name in ("preview.js", "preview.css", "data.js"):
                text = (assets / name).read_text(encoding="utf-8")
                if name != "data.js":
                    self.assertIsNone(re.search(r"https?://", text), name)
            self.assertNotIn("fetch(", (assets / "preview.js").read_text(encoding="utf-8"))

            # nothing lost: counts in HTML == counts in XML
            xml = etree.parse(str(T / pid / f"{pid}.xml"), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot()
            n_xml = len(list(xml.iter("inline-formula"))) + len(list(xml.iter("disp-formula")))
            n_fig = len(list(xml.iter("fig")))
            n_tbl = len(list(xml.iter("table-wrap")))
            self.assertEqual(n_xml, want["math"])
            self.assertEqual(n_fig, want["fig"])
            self.assertEqual(n_tbl, want["table"])
            self.assertEqual(len(re.findall(r"<math[\s>]", page)), want.get("page_math", want["math"]))
            # one data-kind=fig per XML fig (panels inside a fig-group count as figs, not as extra fig-groups)
            self.assertEqual(page.count('data-kind="fig"'), want["fig"])
            self.assertEqual(page.count('data-kind="table-wrap"'), want["table"])
            html_ids = {el.get("id") for el in doc.iter() if isinstance(el.tag, str) and el.get("id")}
            for tag in ("sec", "fig", "fig-group", "table-wrap", "disp-formula"):
                for el in xml.iter(tag):
                    if el.get("id"):
                        self.assertIn(el.get("id"), html_ids, f"{tag} {el.get('id')}")
            if pid == "1409.0473v7":
                self.assertGreaterEqual(len(list(xml.iter("fig-group"))), 1)

            data_js = (assets / "data.js").read_text(encoding="utf-8")
            data = json.loads(data_js.removeprefix("window.PREVIEW_DATA=").rstrip().rstrip(";").replace("<\\/", "</"))
            self.assertNotIn("anchors", data)
            self.assertNotIn("sources", data)
            self.assertFalse((out / "anchors.json").exists())
            self.assertEqual(len(data["nav"]), sum(1 for n in data["nav"] if n["kind"] in ("sec", "fig", "table")))

            assert_no_forbidden(self, page, "index.html")
            for p in asset_files(assets):
                assert_no_forbidden(self, p.read_text(encoding="utf-8", errors="replace"), str(p.relative_to(out)))

            node = shutil.which("node")
            if node:
                for name in ("preview.js", "search-core.js"):
                    f = assets / name
                    if not f.is_file():
                        continue
                    chk = subprocess.run([node, "--check", str(f)], capture_output=True, text=True, timeout=20)
                    self.assertEqual(chk.returncode, 0, f"{name}: {chk.stderr}")
            extras = extra_js_globals(data_js)
            for name in ("pdf-data.js", "pdf-text.js", "search-core.js"):
                f = assets / name
                if f.is_file() and name != "pdf-data.js":
                    extras |= extra_js_globals(f.read_text(encoding="utf-8"))
                    extras |= declared_js_names(f.read_text(encoding="utf-8"))
            leftover = undeclared_js_uses((assets / "preview.js").read_text(encoding="utf-8"), extras)
            self.assertFalse(leftover, f"undeclared identifiers: {sorted(leftover)}")

            # read-only for everything else; legacy page gone; corpus index written
            for k, h in before.items():
                self.assertEqual(sha(T / pid / k.format(pid=pid)), h, k)
            self.assertFalse((T / pid / "preview.html").exists())
            self.assertFalse((out / "article.pdf").exists())
            self.assertIn(f"../{pid}/18_preview/index.html", (T / "19_overview" / "index.html").read_text(encoding="utf-8"))
            self.assertIn('href="../../19_overview/index.html"', page)

    def test_present_papers(self):
        pids = present_papers()
        self.assertTrue(pids, "no papers in data/output")
        for pid in pids:
            with self.subTest(pid=pid):
                self.assertIn(pid, PAPERS, f"pin math/fig/table for {pid}")
                self.run_paper(pid, PAPERS[pid])

    def test_pinned_papers_have_xml(self):
        """A pinned paper without a final XML (e.g. QUARANTINED) shows up as a skip with its
        name (pytest -rs), instead of being dropped silently by test_present_papers."""
        missing = sorted(set(PAPERS) - set(present_papers()))
        if missing:
            self.skipTest("pinned but no final XML in data/output (preview not checked): " + ", ".join(missing))


if __name__ == "__main__":
    unittest.main()
