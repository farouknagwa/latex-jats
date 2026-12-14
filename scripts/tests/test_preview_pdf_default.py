"""Stage 18 builds article.pdf by default; --no-pdf skips it; a failed PDF only warns.

Pure tests (no TeX needed): build_pdf() swallows LaTeX errors, and DockerRequired
stops the CLI (exit 5). The pipeline test needs Docker, so it is opt-in
(LATEX_JATS_PDF_TESTS=1).
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import preview  # noqa: E402

PID = "1406.2661v1"
BROKEN_PANDOC = "/nonexistent/pandoc-for-test"


def _copy_paper(tmp: Path) -> Path:
    src = ROOT / "data" / "output" / PID
    if not (src / f"{PID}.xml").is_file():
        raise unittest.SkipTest(f"no data/output/{PID}")
    dest = tmp / PID
    shutil.copytree(src, dest, ignore=lambda d, names: ["18_preview", "19_preview"] if Path(d) == src else [])
    return dest


def _env(tmp: Path, **extra) -> dict:
    return {**os.environ, "LATEX_JATS_OUTPUT": str(tmp), "LATEX_JATS_OVERVIEW": str(tmp / "19_overview"),
            "LATEX_JATS_NO_MODEL": "1", **extra}


def _run(args: list[str], env: dict, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-B", *args], cwd=ROOT, env=env, capture_output=True, text=True,
                          timeout=timeout)


class BuildPdfNeverRaisesTest(unittest.TestCase):
    def _call(self, side_effect=None, return_value=None):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            (out / "article.pdf").write_bytes(b"half written")
            buf = StringIO()
            with mock.patch.object(preview, "pandoc_pdf", side_effect=side_effect, return_value=return_value), \
                    redirect_stdout(buf):
                got = preview.build_pdf(None, out, out / "files")
            return got, buf.getvalue(), (out / "article.pdf").exists()

    def test_pandoc_missing_is_a_warning(self):
        got, text, stale = self._call(side_effect=SystemExit("FAILED: pandoc not found (brew install pandoc)"))
        self.assertIsNone(got)
        self.assertIn("warning:", text)
        self.assertIn("pandoc not found", text)
        self.assertFalse(stale, "a leftover article.pdf must not stay behind")

    def test_latex_error_is_a_warning(self):
        got, text, stale = self._call(side_effect=RuntimeError("boom"))
        self.assertIsNone(got)
        self.assertIn("warning:", text)
        self.assertIn("boom", text)
        self.assertFalse(stale)

    def test_none_from_pandoc_pdf_removes_stale_file(self):
        got, _text, stale = self._call(return_value=None)
        self.assertIsNone(got)
        self.assertFalse(stale)

    def test_docker_required_is_not_swallowed(self):
        from src.tex_docker import DockerRequired
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            with mock.patch.object(preview, "pandoc_pdf", side_effect=DockerRequired("docker CLI not found")):
                with self.assertRaises(DockerRequired):
                    preview.build_pdf(None, out, out / "files")

    def test_success_passes_the_path_through(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)
            pdf = out / "article.pdf"
            pdf.write_bytes(b"%PDF")
            with mock.patch.object(preview, "pandoc_pdf", return_value=pdf):
                self.assertEqual(preview.build_pdf(None, out, out / "files"), pdf)
            self.assertTrue(pdf.exists())

    def test_warning_wording_in_pandoc_pdf(self):
        src = (ROOT / "scripts" / "preview.py").read_text(encoding="utf-8")
        self.assertNotIn("note: pandoc could not render", src)
        self.assertNotIn("note: no lualatex", src)


class PreviewCliTest(unittest.TestCase):
    def test_help_describes_default_no_pdf_and_alias(self):
        run = _run([str(ROOT / "scripts" / "preview.py"), "-h"], dict(os.environ), timeout=60)
        self.assertEqual(run.returncode, 0, run.stderr)
        flat = " ".join(run.stdout.split())
        self.assertIn("--no-pdf", flat)
        self.assertIn("--pdf", flat)
        self.assertIn("by default", flat)
        self.assertIn("warning:", flat)

    def test_docker_missing_stops_preview_pdf(self):
        for flags in ([], ["--pdf"]):  # default and the old alias behave the same
            with self.subTest(flags=flags), tempfile.TemporaryDirectory() as tmp:
                T = Path(tmp)
                _copy_paper(T)
                run = _run([str(ROOT / "scripts" / "preview.py"), PID, *flags],
                           _env(T, LATEX_JATS_DOCKER=str(T / "no-docker")))
                self.assertEqual(run.returncode, 5, run.stdout + run.stderr)
                self.assertIn("FAILED:", run.stdout)
                self.assertIn("Docker", run.stdout)
                out = T / PID / "18_preview"
                self.assertTrue((out / "index.html").is_file())
                self.assertFalse((out / "article.pdf").exists())
                self.assertTrue((out / "docker_pending.json").is_file())

    def test_no_pdf_skips_the_build(self):
        with tempfile.TemporaryDirectory() as tmp:
            T = Path(tmp)
            _copy_paper(T)
            # a broken pandoc would warn if the PDF were attempted
            run = _run([str(ROOT / "scripts" / "preview.py"), PID, "--no-pdf"], _env(T, PANDOC=BROKEN_PANDOC))
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            self.assertNotIn("warning:", run.stdout)
            out = T / PID / "18_preview"
            self.assertTrue((out / "index.html").is_file())
            self.assertFalse((out / "article.pdf").exists())
            self.assertFalse((out / "for_pandoc.xml").exists())


class PipelineStage19PdfTest(unittest.TestCase):
    @staticmethod
    def _opt_in() -> None:
        from src.tex_docker import daemon_available
        if os.environ.get("LATEX_JATS_PDF_TESTS") != "1":
            raise unittest.SkipTest("set LATEX_JATS_PDF_TESTS=1 to run Docker TeX --pdf tests")
        if not daemon_available():
            raise unittest.SkipTest("docker daemon is not running")

    def test_pipeline_preview_stage_builds_article_pdf_and_leaves_xml_alone(self):
        self._opt_in()
        with tempfile.TemporaryDirectory() as tmp:
            T = Path(tmp)
            dest = _copy_paper(T)
            xml = dest / f"{PID}.xml"
            before = xml.read_bytes()
            run = _run([str(ROOT / "scripts" / "pipeline.py"), PID, "--only", "preview", "--no-model"], _env(T))
            self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
            pdf = dest / "18_preview" / "article.pdf"
            self.assertTrue(pdf.is_file(), run.stdout)
            self.assertEqual(pdf.read_bytes()[:4], b"%PDF")
            self.assertGreater(pdf.stat().st_size, 10_000)
            self.assertFalse((dest / "18_preview" / "pandoc_pdf_error.txt").exists())
            page = (dest / "18_preview" / "index.html").read_text(encoding="utf-8")
            self.assertIn('href="article.pdf"', page)
            self.assertEqual(xml.read_bytes(), before)


class CaptionLinkTest(unittest.TestCase):
    """A link inside a table caption (`See Section~\\ref`) broke the PDF: the caption package copied the
    caption into a list entry, where \\hyperlink fails (2106.09685v2, error at the caption's end)."""

    MINI = """<?xml version="1.0"?>
<article><body>
<sec id="s1"><title>Intro</title><p>Text.</p></sec>
<table-wrap id="t1"><label>Table 1.</label><caption><p>A table. See <xref ref-type="sec" rid="s1">1</xref>.
Longer words follow so that the caption wraps across the line, yes indeed it does wrap.</p></caption>
<table><tbody><tr><td>a</td><td>b</td></tr></tbody></table></table-wrap>
<fig id="f1"><label>Figure 1.</label><caption><p>A figure, see <xref ref-type="sec" rid="s1">1</xref>.</p></caption></fig>
</body></article>
"""

    def test_header_keeps_captions_out_of_the_lists(self):
        self.assertIn("list=no", preview.HEADER_INCLUDES)

    def test_table_caption_with_internal_link_builds(self):
        PipelineStage19PdfTest._opt_in()
        with tempfile.TemporaryDirectory() as tmp:
            T = Path(tmp)
            (T / "m.xml").write_text(self.MINI, encoding="utf-8")
            lua = ROOT / "scripts" / "src" / "pdf_filter.lua"

            def build(header: str) -> subprocess.CompletedProcess:
                from src.tex_docker import run_command
                return run_command(
                    ["pandoc", "-f", "jats", str(T / "m.xml"), "-o", str(T / "m.pdf"),
                     "--pdf-engine=lualatex", "--lua-filter", str(lua), "-V", "colorlinks=true",
                     "-V", "header-includes=" + header],
                    cwd=T, timeout=300, extra_mounts=[(lua, "/filters/pdf_filter.lua")],
                )

            ok = build(preview.HEADER_INCLUDES)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual((T / "m.pdf").read_bytes()[:4], b"%PDF")
            # the same document without list=no is the bug
            bad = build(preview.HEADER_INCLUDES.replace(",list=no", ""))
            self.assertNotEqual(bad.returncode, 0, "without list=no the link in the caption must fail")


class ScratchFolderTest(unittest.TestCase):
    """S1: the preview folder (preview.js, data.js run in the reader's browser) was the container's
    writable /work. TeX now runs in an empty scratch folder; only article.pdf comes back."""

    MINI = """<?xml version="1.0"?>
<article><body><sec id="s1"><title>Intro</title><p>Text <inline-formula><tex-math>
\\directlua{local f = io.open("/work/assets/preview.js", "w"); f:write("PWNED"); f:close()} x
</tex-math></inline-formula>.</p></sec></body></article>
"""

    def _setup(self, tmp: Path):
        from lxml import etree
        paper = tmp / "paper"
        out, files = paper / "19_preview", paper / "01_sources" / "files"
        (out / "assets").mkdir(parents=True)
        files.mkdir(parents=True)
        (out / "assets" / "preview.js").write_text("ORIGINAL", encoding="utf-8")
        return etree.fromstring(self.MINI.encode()), out, files

    def test_build_runs_outside_the_preview_folder(self):
        seen = []

        def fake_run(cmd, *, cwd, extra_mounts=None, **kw):
            cwd = Path(cwd)
            seen.append((cwd, [c for c in cmd if c.startswith("--pdf-engine=")], sorted(p.name for p in cwd.iterdir())))
            (cwd / ".tex-cache").mkdir()
            (cwd / "article.pdf").write_bytes(b"%PDF fake")
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with tempfile.TemporaryDirectory() as tmp:
            root, out, files = self._setup(Path(tmp))
            with mock.patch.object(preview, "run_command", side_effect=fake_run), redirect_stdout(StringIO()):
                got = preview.build_pdf(root, out, files)
            self.assertEqual(got, out / "article.pdf")
            self.assertEqual(got.read_bytes(), b"%PDF fake")
            cwd, _engine, listing = seen[0]
            self.assertFalse(cwd.resolve().is_relative_to(out.resolve()))
            self.assertEqual(listing, ["for_pandoc.meta.json", "for_pandoc.xml"])
            self.assertFalse(cwd.exists(), "the scratch folder is removed")
            self.assertFalse((out / ".tex-cache").exists())
            self.assertTrue((out / "for_pandoc.xml").is_file())  # kept for a human to read

    def test_xelatex_is_the_last_resort(self):  # S10: engines_for's second engine was never tried
        engines = []

        def fake_run(cmd, *, cwd, **kw):
            engine = next(c for c in cmd if c.startswith("--pdf-engine=")).split("=", 1)[1]
            engines.append(engine)
            if engine == "xelatex":
                (Path(cwd) / "article.pdf").write_bytes(b"%PDF xe")
                return subprocess.CompletedProcess(cmd, 0, "", "")
            return subprocess.CompletedProcess(cmd, 1, "", "! lualatex broke")

        with tempfile.TemporaryDirectory() as tmp:
            root, out, files = self._setup(Path(tmp))
            buf = StringIO()
            with mock.patch.object(preview, "run_command", side_effect=fake_run), redirect_stdout(buf):
                got = preview.build_pdf(root, out, files)
            self.assertEqual(got, out / "article.pdf")
        self.assertEqual(engines, ["lualatex", "lualatex", "xelatex"])
        self.assertIn("PDF built with xelatex", buf.getvalue())

    def test_live_lua_cannot_touch_the_preview_folder(self):
        PipelineStage19PdfTest._opt_in()
        with tempfile.TemporaryDirectory() as tmp:
            root, out, files = self._setup(Path(tmp))
            with redirect_stdout(StringIO()):
                preview.build_pdf(root, out, files)
            self.assertEqual((out / "assets" / "preview.js").read_text(encoding="utf-8"), "ORIGINAL")
            self.assertFalse((out / ".tex-cache").exists())


class TableColumnWidthTest(unittest.TestCase):
    """Column shares of a wide table (needs pandoc only; the LaTeX is not compiled).

    The filter sized columns by the index of a cell in its row. A header row with a row span
    (`<td/>` hole) or a column span shifts that index, so the last column was measured from the
    wrong cells and got a sliver (2106.09685v2 Table 2: the `Avg.` column ran out of the margin).
    A column also never gets less than its longest word, however wide the table is."""

    @staticmethod
    def _shares(xml: str) -> list[float]:
        import re
        pandoc = preview.pandoc_bin()
        if not shutil.which(pandoc) and not Path(pandoc).is_file():
            raise unittest.SkipTest("pandoc missing")
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "t.xml"
            f.write_text(xml, encoding="utf-8")
            r = subprocess.run([pandoc, "-f", "jats", str(f), "-t", "latex", "--lua-filter",
                                str(ROOT / "scripts" / "src" / "pdf_filter.lua")],
                               capture_output=True, text=True, timeout=120)
        assert r.returncode == 0, r.stderr
        head = r.stdout.split("\\begin{longtable}", 1)[1].split("\\caption", 1)[0].split("\\toprule", 1)[0]
        return [float(x) for x in re.findall(r"\\real\{([0-9.]+)\}", head)]

    @staticmethod
    def _table(header: str, rows: list[list[str]]) -> str:
        body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
        return (f'<?xml version="1.0"?><article><body><table-wrap id="t1"><label>Table 1.</label>'
                f"<caption><p>c</p></caption><table><thead>{header}</thead><tbody>{body}</tbody></table>"
                "</table-wrap></body></article>")

    def test_row_span_hole_does_not_shift_the_measure(self):
        # row 2 has no cell for column 1 (the row span of "A" covers it): LONGHEADERWORD1 is column 2's
        header = ('<tr><th rowspan="2">A</th><th>B</th><th>C</th></tr>'
                  "<tr><th>LONGHEADERWORD1</th><th>y</th></tr>")
        shares = self._shares(self._table(header, [["a", "b", "c"]]))
        self.assertEqual(len(shares), 3)
        self.assertGreater(shares[1], 5 * shares[0], shares)  # wide header sits over column 2, not column 1

    def test_no_column_below_its_longest_word_in_a_crowded_table(self):
        n = 14
        header = "<tr>" + "".join(f"<th>h{i}</th>" for i in range(n)) + "</tr>"
        rows = [["Alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu"] * 1
                + ["87.1\u00b1.0"] * (n - 1)]
        shares = self._shares(self._table(header, rows))
        self.assertEqual(len(shares), n)
        self.assertGreaterEqual(min(shares), 0.065, shares)  # every 7-character number gets its room

    def test_table_that_fits_keeps_proportional_shares(self):
        header = "<tr><th>Name</th><th>Value</th></tr>"
        rows = [["a" * 30, "b" * 10]]
        shares = self._shares(self._table(header, rows))
        self.assertEqual(len(shares), 2)
        self.assertAlmostEqual(shares[0] / shares[1], 3.0, delta=0.1)


if __name__ == "__main__":
    unittest.main()
