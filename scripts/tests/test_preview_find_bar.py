"""Opt-in Chrome dump-dom checks of the preview find bar. Set LATEX_JATS_FIND_TESTS=1."""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from lxml import html as lhtml

ROOT = Path(__file__).resolve().parents[2]
PIDS = ("1406.2661v1", "1409.0473v7", "2610.35187v1", "2610.35037v1", "2106.09685v2", "1801.00862v3")
CHROME_DEFAULT = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"

_WORK: Path | None = None


def work_dir() -> Path:
    """Chrome profile + smoke files. LATEX_JATS_FIND_WORK, else a temp dir outside the tool."""
    global _WORK
    if _WORK is not None:
        return _WORK
    env = (os.environ.get("LATEX_JATS_FIND_WORK") or "").strip()
    if env:
        p = Path(env)
        p.mkdir(parents=True, exist_ok=True)
        _WORK = p
        return p
    _WORK = Path(tempfile.mkdtemp(prefix="ljfind_"))
    return _WORK


def smoke_path() -> Path:
    return work_dir() / "find_bar_smoke.txt"


def _opt_in() -> None:
    if os.environ.get("LATEX_JATS_FIND_TESTS") != "1":
        raise unittest.SkipTest("set LATEX_JATS_FIND_TESTS=1 to run Chrome find-bar tests")


def chrome_bin() -> str:
    p = os.environ.get("LATEX_JATS_CHROME") or CHROME_DEFAULT
    if not Path(p).is_file():
        raise unittest.SkipTest(f"Chrome missing: {p}")
    return p


def preview_index(pid: str) -> Path:
    p = ROOT / "data" / "output" / pid / "19_preview" / "index.html"
    if not p.is_file():
        raise unittest.SkipTest(f"no {p}")
    return p


def dump_dom(url: str, extra: list[str] | None = None, size: str = "1500,900") -> tuple[str, str]:
    profile = work_dir() / "chrome_profile_find"
    profile.mkdir(parents=True, exist_ok=True)
    cmd = [
        chrome_bin(),
        "--headless=new",
        "--disable-gpu",
        "--hide-scrollbars",
        "--allow-file-access-from-files",
        f"--user-data-dir={profile}",
        "--virtual-time-budget=25000",
        "--run-all-compositor-stages-before-draw",
        "--dump-dom",
        f"--window-size={size}",
        *(extra or []),
        url,
    ]
    run = subprocess.run(cmd, capture_output=True, timeout=90)
    out = (run.stdout or b"").decode("utf-8", "replace")
    err = (run.stderr or b"").decode("utf-8", "replace")
    return out, " ".join(cmd) + "\nrc=" + str(run.returncode) + "\n" + err[-2000:]


def parse(dom: str):
    return lhtml.fromstring(dom)


def by_id(doc, name: str):
    try:
        return doc.get_element_by_id(name)
    except KeyError:
        return None


def has_class(el, name: str) -> bool:
    return name in (el.get("class") or "").split()


def descendants_with_class(root, name: str):
    if root is None:
        return []
    return [el for el in root.iter() if has_class(el, name)]


def no_hits_list(doc) -> bool:
    if by_id(doc, "hits") is not None:
        return False
    body = doc.find("body")
    return not descendants_with_class(body if body is not None else doc, "hit")


class FindBarChromeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        _opt_in()
        work_dir().mkdir(parents=True, exist_ok=True)
        cls.log: list[str] = []

    @classmethod
    def tearDownClass(cls) -> None:
        smoke_path().write_text("\n".join(cls.log) + "\n", encoding="utf-8")

    def _note(self, msg: str) -> None:
        self.log.append(msg)

    def test_dump_dom_find_bar(self):
        _opt_in()
        for pid in PIDS:
            with self.subTest(pid=pid):
                idx = preview_index(pid)
                base = idx.resolve().as_uri()
                dom, meta = dump_dom(base + "#q=introduction")
                self._note(f"=== {pid} #q=introduction ===\n{meta}\ndom_bytes={len(dom)}")
                self.assertIn("<html", dom.lower())
                doc = parse(dom)
                self.assertTrue(no_hits_list(doc), f"{pid} leftover hits list")
                q = by_id(doc, "q")
                fc = by_id(doc, "fcount")
                self.assertIsNotNone(q)
                self.assertIsNotNone(fc)
                text = (fc.text or "").strip()
                m = re.match(r"^1 / (\d+)$", text)
                self.assertIsNotNone(m, f"{pid} fcount={text!r}")
                n = int(m.group(1))
                self.assertGreaterEqual(n, 2)
                self.assertEqual(fc.get("data-n"), str(n))
                self.assertIn(fc.get("data-kind"), ("article", "pdf"))
                self._note(f"{pid} introduction {text} kind={fc.get('data-kind')} hl={fc.get('data-hl')}")

                dom2, meta2 = dump_dom(base + "#q=introduction&hit=2")
                self._note(f"=== {pid} hit=2 ===\n{meta2}")
                d2 = parse(dom2)
                fc2 = by_id(d2, "fcount")
                self.assertIsNotNone(fc2)
                self.assertRegex((fc2.text or "").strip(), rf"^2 / {n}$")

                last = base + f"#q=introduction&hit={n}"
                domL, metaL = dump_dom(last)
                self._note(f"=== {pid} hit={n} ===\n{metaL}")
                dL = parse(domL)
                fcL = by_id(dL, "fcount")
                self.assertIsNotNone(fcL)
                kind = fcL.get("data-kind")
                page = fcL.get("data-page") or ""
                pdf_el = by_id(dL, "pdf")
                n_pages = 0
                if pdf_el is not None:
                    n_pages = sum(1 for el in pdf_el.iter() if has_class(el, "pg"))
                if kind == "pdf":
                    self.assertRegex(page, r"^\d+$")
                    pno = int(page)
                    self.assertGreaterEqual(pno, 1)
                    if n_pages:
                        self.assertLessEqual(pno, n_pages)
                    cur = []
                    if pdf_el is not None:
                        for pg in pdf_el.iter():
                            if pg.get("data-n") == str(pno):
                                cur.extend(descendants_with_class(pg, "cur"))
                        if not cur:
                            cur = descendants_with_class(pdf_el, "cur")
                    self.assertTrue(cur, f"{pid} last hit pdf but no .hl.cur page={page}")
                else:
                    self._note(f"{pid} last introduction hit is {kind} (PDF text may be absent)")

                if (fc.get("data-kind") or "") == "article":
                    self.assertGreaterEqual(int(fc.get("data-hl") or "0"), 1)
                    pdf0 = by_id(doc, "pdf")
                    self.assertFalse(descendants_with_class(pdf0, "cur"))

                domZ, _ = dump_dom(base + "#q=zzzzqqqq")
                dZ = parse(domZ)
                qZ, fcZ = by_id(dZ, "q"), by_id(dZ, "fcount")
                self.assertEqual((fcZ.text or "").strip(), "0 / 0")
                cls = qZ.get("class") or ""
                self.assertIn("nohit", cls.split())
                self.assertTrue(by_id(dZ, "fprev").get("disabled") is not None or by_id(dZ, "fprev").get("disabled") == "")
                self.assertIsNotNone(by_id(dZ, "fprev").get("disabled"))
                self.assertIsNotNone(by_id(dZ, "fnext").get("disabled"))

                domA, _ = dump_dom(base + "#q=ab")
                dA = parse(domA)
                self.assertEqual((by_id(dA, "fcount").text or "").strip(), "min 3")

    def test_keyboard_copy(self):
        _opt_in()
        kb_root = work_dir() / "find_kb"
        kb_root.mkdir(parents=True, exist_ok=True)
        script = """
<script>
(function(){
  function mark(k, v){ document.documentElement.setAttribute(k, v); }
      function fire(el, key, shift){
        var ev = new KeyboardEvent('keydown', {key:key, shiftKey:!!shift, bubbles:true, cancelable:true});
        if (shift) try { Object.defineProperty(ev, 'shiftKey', {get: function(){ return true; }}); } catch (e) {}
        el.dispatchEvent(ev);
      }
      var tries = 0;
      function go(){
        var q = document.getElementById('q');
        var fc = document.getElementById('fcount');
        var n = fc && parseInt(fc.getAttribute('data-n') || '0', 10);
        if (!q || !n){
          if (++tries < 400) return setTimeout(go, 50);
          mark('data-find-fail', 'no-n');
          return;
        }
        try {
          var before = (fc.textContent || '').trim();
          mark('data-find-before', before);
          for (var i = 0; i < n; i++) fire(q, 'Enter', false);
          mark('data-find-wrap', (fc.textContent || '').trim());
          if (typeof window.__previewFindKey === 'function') window.__previewFindKey('Enter', true);
          else fire(q, 'Enter', true);
          mark('data-find-shift', (fc.textContent || '').trim());
          mark('data-find-navstep', PreviewSearch.counterText(PreviewSearch.navStep(0, n, -1), n));
          if (typeof window.__previewFindKey === 'function') window.__previewFindKey('Escape', false);
          else fire(q, 'Escape', false);
          mark('data-find-q', q.value || '');
          mark('data-find-hidden', fc.hidden ? '1' : '0');
          var sz = (window.CSS && CSS.highlights) ? CSS.highlights.size : 0;
          mark('data-hlsize', String(sz));
          mark('data-find-ok', '1');
        } catch (err) {
          mark('data-find-err', String(err));
          mark('data-find-ok', '0');
        }
      }
  if (window.MathJax && MathJax.startup && MathJax.startup.promise)
    MathJax.startup.promise.then(function(){ setTimeout(go, 300); });
  else setTimeout(go, 800);
})();
</script>
"""
        for pid in PIDS:
            with self.subTest(pid=pid):
                src = preview_index(pid)
                dest = kb_root / pid
                dest.mkdir(parents=True, exist_ok=True)
                href = src.parent.resolve().as_uri().rstrip("/") + "/"
                raw = src.read_text(encoding="utf-8")
                raw = raw.replace("<head>", '<head><base href="' + href + '">', 1)
                raw = raw.replace("</body>", script + "</body>")
                page = dest / "index.html"
                page.write_text(raw, encoding="utf-8")
                url = page.resolve().as_uri() + "#q=introduction"
                dom, meta = dump_dom(url)
                self._note(f"=== {pid} keyboard ===\n{meta}\n")
                doc = parse(dom)
                html_el = doc
                if html_el.tag != "html":
                    found = doc.find("html")
                    html_el = found if found is not None else doc
                self.assertEqual(
                    html_el.get("data-find-ok"), "1",
                    f"{pid} err={html_el.get('data-find-err')} fail={html_el.get('data-find-fail')} "
                    f"before={html_el.get('data-find-before')} attrs={dict(html_el.attrib)}",
                )
                before = html_el.get("data-find-before") or ""
                wrap = html_el.get("data-find-wrap") or ""
                self.assertEqual(wrap, before, f"{pid} wrap {wrap!r} vs {before!r}")
                n = int(re.search(r"/ (\d+)", before).group(1))
                self.assertEqual(html_el.get("data-find-shift"), f"{n} / {n}")
                self.assertEqual(html_el.get("data-find-q"), "")
                self.assertEqual(html_el.get("data-find-hidden"), "1")
                self.assertEqual(html_el.get("data-hlsize"), "0")

    def test_bar_fits_1280(self):
        _opt_in()
        script = """
<script>
(function(){
  function mark(k, v){ document.documentElement.setAttribute(k, v); }
  var tries = 0;
  function go(){
    var fc = document.getElementById('fcount');
    var n = fc && parseInt(fc.getAttribute('data-n') || '0', 10);
    if (!n){
      if (++tries < 400) return setTimeout(go, 50);
      mark('data-bar-fail', 'no-n');
      return;
    }
    var sz = (typeof window.__previewBarSize === 'function') ? window.__previewBarSize() : null;
    var b = document.getElementById('bar');
    var sw = sz ? sz.sw : (b ? b.scrollWidth : 0);
    var cw = sz ? sz.cw : (b ? b.clientWidth : 0);
    mark('data-bar-sw', String(sw));
    mark('data-bar-cw', String(cw));
    mark('data-bar-ok', (sw <= cw + 1) ? '1' : '0');
  }
  if (window.MathJax && MathJax.startup && MathJax.startup.promise)
    MathJax.startup.promise.then(function(){ setTimeout(go, 300); });
  else setTimeout(go, 800);
})();
</script>
"""
        root = work_dir() / "find_bar_width"
        root.mkdir(parents=True, exist_ok=True)
        for pid in PIDS:
            with self.subTest(pid=pid):
                src = preview_index(pid)
                dest = root / pid
                dest.mkdir(parents=True, exist_ok=True)
                href = src.parent.resolve().as_uri().rstrip("/") + "/"
                raw = src.read_text(encoding="utf-8")
                raw = raw.replace("<head>", '<head><base href="' + href + '">', 1)
                raw = raw.replace("</body>", script + "</body>")
                page = dest / "index.html"
                page.write_text(raw, encoding="utf-8")
                url = page.resolve().as_uri() + "#q=introduction"
                for size in ("1280,900", "1500,900"):
                    dom, meta = dump_dom(url, size=size)
                    self._note(f"=== {pid} bar {size} ===\n{meta}\n")
                    doc = parse(dom)
                    html_el = doc if doc.tag == "html" else (doc.find("html") or doc)
                    sw = int(html_el.get("data-bar-sw") or "0")
                    cw = int(html_el.get("data-bar-cw") or "0")
                    self._note(f"{pid} {size} scrollWidth={sw} clientWidth={cw}")
                    self.assertGreater(sw, 0, f"{pid} {size} no bar width fail={html_el.get('data-bar-fail')}")
                    if size.startswith("1280"):
                        self.assertLessEqual(
                            sw, cw + 1,
                            f"{pid} bar overflows at 1280: scrollWidth={sw} clientWidth={cw}",
                        )


def cdp_poll(url: str, expr: str, done: tuple[str, ...], seconds: float = 60) -> str:
    """Open url in headless Chrome with no file-access flags (as a reader double-clicks
    index.html) and poll a JS expression in real time until it contains one of `done`."""
    import json
    import shutil
    import time
    import urllib.request
    try:
        import websocket  # websocket-client
    except ImportError:
        raise unittest.SkipTest("websocket-client missing (pip install websocket-client)")
    profile = Path(tempfile.mkdtemp(prefix="ljcdp_"))
    proc = subprocess.Popen([chrome_bin(), "--headless=new", "--disable-gpu", f"--user-data-dir={profile}",
                             "--remote-debugging-port=0", "about:blank"],
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        port_file = profile / "DevToolsActivePort"
        for _ in range(200):
            if port_file.is_file() and port_file.read_text().strip():
                break
            time.sleep(0.1)
        port = port_file.read_text().split()[0]
        tabs = json.load(urllib.request.urlopen(f"http://127.0.0.1:{port}/json", timeout=10))
        ws = websocket.create_connection(next(t for t in tabs if t["type"] == "page")["webSocketDebuggerUrl"], timeout=30)
        seq = [0]

        def call(method: str, **params) -> dict:
            seq[0] += 1
            ws.send(json.dumps({"id": seq[0], "method": method, "params": params}))
            while True:
                msg = json.loads(ws.recv())
                if msg.get("id") == seq[0]:
                    return msg

        call("Page.navigate", url=url)
        value, end = "", time.time() + seconds
        while time.time() < end:
            value = str(call("Runtime.evaluate", expression=expr, returnByValue=True)
                        .get("result", {}).get("result", {}).get("value"))
            if any(d in value for d in done):
                break
            time.sleep(0.5)
        ws.close()
        return value
    finally:
        proc.kill()
        proc.wait()
        shutil.rmtree(profile, ignore_errors=True)


class PdfPaneFromDiskTest(unittest.TestCase):
    """S4: pdf.js 6 is ESM; Chrome refuses module loads from file://. The PDF pane must still
    draw when index.html is opened from disk without --allow-file-access-from-files."""

    def test_pdf_pane_draws_from_file_url(self):
        _opt_in()
        import shutil
        pid = "1409.0473v7"
        src = ROOT / "data" / "output" / pid
        if not (src / f"{pid}.xml").is_file() or not (ROOT / "data" / "input" / f"{pid}.pdf").is_file():
            self.skipTest(f"no data/output/{pid} or its arXiv PDF")
        with tempfile.TemporaryDirectory() as tmp:
            T = Path(tmp)
            shutil.copytree(src, T / pid, ignore=lambda d, names: ["19_preview"] if Path(d) == src else [])
            run = subprocess.run([sys.executable, "-B", str(ROOT / "scripts" / "preview.py"), pid, "--no-pdf"],
                                 cwd=ROOT, capture_output=True, text=True, timeout=300,
                                 env={**os.environ, "LATEX_JATS_OUTPUT": str(T),
                                      "LATEX_JATS_OVERVIEW": str(T / "20_overview")})
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            got = cdp_poll((T / pid / "19_preview" / "index.html").as_uri(),
                           "(document.getElementById('nopdf') ? 'FAILED ' + document.getElementById('nopdf').textContent"
                           " : document.querySelectorAll('#pdf canvas').length ? 'DRAWN ' +"
                           " document.querySelectorAll('#pdf .pg').length : 'waiting')", ("DRAWN", "FAILED"))
            self.assertRegex(got, r"^DRAWN \d+$", got)
            self.assertGreater(int(got.split()[1]), 1)


if __name__ == "__main__":
    unittest.main()
