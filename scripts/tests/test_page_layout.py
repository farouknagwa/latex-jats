import os, sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.latexfix import page_layout
from src.texutil import tex_text

class PageLayout(unittest.TestCase):
    def test_dropped(self):
        self.assertEqual(page_layout("a \\pagenumbering{arabic} b \\thispagestyle{empty}").split(), ["a", "b"])
    def test_not_counted_as_words(self):
        self.assertNotIn("arabic", tex_text("x \\pagenumbering{arabic} y"))

class SetupCommands(unittest.TestCase):
    def test_pgfplotsset_and_algrenewcommand_dropped(self):
        t = "a \\pgfplotsset{x={1}, y=2} b \\algrenewcommand\\algorithmicindent{0.5em} c"
        self.assertEqual(page_layout(t).split(), ["a", "b", "c"])

    def test_not_counted_as_words(self):
        t = tex_text("a \\pgfplotsset{every axis/.style={width=5cm}} b \\algrenewcommand\\algorithmicindent{0.5em} c")
        self.assertEqual(t.split(), ["a", "b", "c"])


class DrawingDataFiles(unittest.TestCase):
    def test_drawing_reads_paper_relative_files(self):
        import shutil, tempfile
        from src.drawings import render_drawings
        from src.tex_docker import daemon_available
        if os.environ.get("LATEX_JATS_DOCKER_TESTS") != "1" and os.environ.get("LATEX_JATS_PDF_TESTS") != "1":
            self.skipTest("set LATEX_JATS_DOCKER_TESTS=1 to compile drawings in Docker")
        if not daemon_available():
            self.skipTest("docker daemon is not running")
        d = Path(tempfile.mkdtemp())
        try:
            (d / "data").mkdir()
            (d / "data" / "frag.tex").write_text("\\draw (0,0) -- (1,1);", encoding="utf-8")
            flat = "\\documentclass{article}\n\\usepackage{tikz}\n\\begin{document}\nx\n\\begin{tikzpicture}\\input{data/frag.tex}\\end{tikzpicture}\n\\end{document}\n"
            log = []
            out, assets, _ = render_drawings(flat, d, log)
            self.assertEqual(assets, ["jats-drawings/drawing-1.pdf"], log)
        finally:
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
