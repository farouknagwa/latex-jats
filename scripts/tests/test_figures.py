"""Unit tests of \\includesvg and the SVG -> PMC PNG/TIFF route (no network, no model).

Run from the project root:  python3 -B -m unittest discover -s scripts/tests -v
"""
import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import tempfile  # noqa: E402

from package import svg_entities, svg_to_png, to_pmc  # noqa: E402
from src.latexfix import includesvg  # noqa: E402

SVG = ('<svg xmlns="http://www.w3.org/2000/svg" width="200" height="100">'
       '<rect width="200" height="100" fill="none" stroke="black"/><text x="10" y="50">a&nbsp;&amp;&nbsp;b</text></svg>')


class IncludeSvg(unittest.TestCase):
    def test_options_kept(self):
        self.assertEqual(includesvg(r"\includesvg[width=5cm]{svgfig/a}"), r"\includegraphics[width=5cm]{svgfig/a.svg}")

    def test_no_options_and_extension(self):
        self.assertEqual(includesvg(r"\includesvg{b.svg}"), r"\includegraphics{b.svg}")

    def test_other_text_untouched(self):
        self.assertEqual(includesvg(r"\includegraphics{c.pdf}"), r"\includegraphics{c.pdf}")


class SvgRoute(unittest.TestCase):
    def test_entities(self):
        self.assertEqual(svg_entities("a&nbsp;&amp;&lt;&deg;"), "a\u00a0&amp;&lt;\u00b0")

    def _route(self, fmt, ext):
        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "f.svg"
            src.write_text(SVG, encoding="utf-8")
            out, how = to_pmc(src, Path(t), "fig/f.svg", [], fmt=fmt)
            self.assertTrue(out.name.endswith(ext), out)
            self.assertIn(f"{fmt} 1200 dpi (line art)", how)
            from PIL import Image
            with Image.open(out) as im:
                self.assertEqual((im.size, im.mode), ((2500, 1250), "RGB"))
                self.assertEqual(round(im.info["dpi"][0]), 1200)
            self.assertEqual(sorted(p.name for p in Path(t).iterdir()), sorted(["f.svg", out.name]))

    def test_line_art_1200_dpi_png_default(self):
        from package import FIGURE_FORMAT
        self.assertEqual(FIGURE_FORMAT, "png")
        self._route("png", ".png")
        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "f.svg"
            src.write_text(SVG, encoding="utf-8")
            self.assertTrue(to_pmc(src, Path(t), "f.svg", [])[0].name.endswith(".png"))

    def test_line_art_1200_dpi_tiff_option(self):
        self._route("tiff", ".tif")

    def test_transparent_png_flattened(self):
        from PIL import Image
        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "src" / "a.png"
            src.parent.mkdir()
            Image.new("RGBA", (4, 4), (0, 0, 0, 0)).save(src)
            out, how = to_pmc(src, Path(t), "a.png", [], fmt="png")
            with Image.open(out) as im:
                self.assertEqual((im.mode, im.getpixel((0, 0))), ("RGB", (255, 255, 255)))
            self.assertIn("png on white", how)

    def test_pixel_cap(self):
        with tempfile.TemporaryDirectory() as t:
            src = Path(t) / "big.svg"
            src.write_text(SVG.replace('width="200" height="100"', 'width="5000" height="100"'), encoding="utf-8")
            _, dpi, _ = svg_to_png(src, Path(t) / "big.png")
            self.assertLess(dpi * 5000 / 96, 20000)


if __name__ == "__main__":
    unittest.main()
