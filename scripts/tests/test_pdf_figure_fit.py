"""PDF figures are placed whole: on the current page when image + caption fit in the space left, otherwise on
the next page; one taller than a page is scaled to one page. 2106.09685v2 Figure 8 (an [h] float after a
longtable) ran past the page end. The LuaLaTeX test is opt-in (LATEX_JATS_PDF_TESTS=1)."""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import preview  # noqa: E402

LUA = ROOT / "scripts" / "src" / "pdf_filter.lua"


class HeaderTest(unittest.TestCase):
    def test_header_defines_the_fit_box_with_a_page_cap(self):
        h = preview.HEADER_INCLUDES
        self.assertIn(r"\newsavebox{\ljfigbox}", h)
        self.assertIn(r"\Needspace*{\dimexpr\ht\ljfigbox+\dp\ljfigbox", h)  # measured on the boxed figure
        self.assertIn(r"0.9\textheight", h)  # taller than a page: scaled down

    def test_filter_emits_a_boxed_figure_not_a_float(self):
        lua = LUA.read_text(encoding="utf-8")
        self.assertNotIn(r"\\begin{figure}", lua)
        self.assertIn(r"\\ljfitbox", lua)
        self.assertIn(r"height=0.7\\textheight,keepaspectratio", lua)


class LuaLatexTest(unittest.TestCase):
    def test_tall_and_late_figures_stay_inside_the_page(self):
        from src.tex_docker import daemon_available, run_command
        if os.environ.get("LATEX_JATS_PDF_TESTS") != "1" or not daemon_available():
            raise unittest.SkipTest("set LATEX_JATS_PDF_TESTS=1 (needs Docker TeX image)")
        try:
            import pdfplumber
            from PIL import Image
        except ImportError:
            raise unittest.SkipTest("needs pdfplumber + Pillow")
        with tempfile.TemporaryDirectory() as tmp:
            T = Path(tmp)
            Image.new("RGB", (300, 4000), "navy").save(T / "tall.png")   # taller than a page
            Image.new("RGB", (1200, 500), "teal").save(T / "wide.png")
            figs = "".join(
                f'<fig id="f{i}"><label>Figure {i}</label><caption><p>Caption {i}.</p></caption>'
                f'<graphic xlink:href="{n}"/></fig><p>{"text " * (60 + 40 * i)}</p>'
                for i, n in enumerate(["wide.png", "tall.png", "wide.png", "wide.png", "wide.png", "wide.png"], 1))
            xml = ('<article xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta><title-group>'
                   '<article-title>T</article-title></title-group></article-meta></front><body><sec><title>S</title>'
                   + "<p>" + "filler " * 700 + "</p>" + figs + "</sec></body></article>")
            (T / "a.xml").write_text(xml, encoding="utf-8")
            run = run_command(
                ["pandoc", "-f", "jats", str(T / "a.xml"), "-o", str(T / "a.pdf"), "--pdf-engine=lualatex",
                 "--resource-path=/files", "--lua-filter", str(LUA), "-V", "geometry:margin=2.2cm",
                 "-V", "header-includes=" + preview.HEADER_INCLUDES + r"\graphicspath{{/files/}}"],
                cwd=T, timeout=300, extra_mounts=[(T, "/files"), (LUA, "/filters/pdf_filter.lua")],
                env={"LATEX_JATS_SIDECAR": ""},
            )
            self.assertEqual(run.returncode, 0, run.stderr[-800:])
            with pdfplumber.open(T / "a.pdf") as pdf:
                images = 0
                for n, page in enumerate(pdf.pages, 1):
                    for im in page.images:
                        images += 1
                        self.assertLessEqual(im["bottom"], page.height - 0.5, f"image past the page end on page {n}")
                        self.assertGreaterEqual(im["top"], 0, f"image above the page on page {n}")
                self.assertEqual(images, 6)
                text = " ".join(p.extract_text() or "" for p in pdf.pages)
                for i in range(1, 7):  # every caption is on a page: nothing was cut
                    self.assertIn(f"Caption {i}.", text)


if __name__ == "__main__":
    unittest.main()
