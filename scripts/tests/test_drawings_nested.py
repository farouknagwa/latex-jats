import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.drawings import _compile, _spans  # noqa: E402


class NestedTikz(unittest.TestCase):
    def test_inner_tikzpicture_stays_in_outer_span(self):
        body = (r"a \begin{tikzpicture}\node (B) {\begin{tikzpicture}\draw (0,0)--(1,1);"
                r"\end{tikzpicture}};\end{tikzpicture} b")
        spans = _spans(body)
        self.assertEqual(len(spans), 1)
        s, e, k = spans[0]
        self.assertEqual(body[s:e].count("\\end{tikzpicture}"), 2)

    def test_compile_uses_temp_cwd_and_copies_named_inputs(self):
        recorded = {}
        with tempfile.TemporaryDirectory() as tmp:
            files = Path(tmp) / "files"
            out = files / "jats-drawings"
            files.mkdir()
            out.mkdir()
            data = files / "plot_data"
            data.mkdir()
            (data / "x.csv").write_text("1,2\n", encoding="utf-8")
            tex = r"\documentclass{standalone}\begin{document}{plot_data/x.csv}\end{document}"

            def fake_run(cmd, *, cwd, **kw):
                recorded["cwd"] = Path(cwd)
                recorded["cmd"] = list(cmd)
                recorded["has_csv"] = (Path(cwd) / "plot_data" / "x.csv").is_file()
                Path(cwd, "drawing-1.pdf").write_bytes(b"%PDF-1.4")
                return mock.Mock(returncode=0)

            with mock.patch("src.drawings.run_command", fake_run):
                pdf = _compile(tex, out, "drawing-1", files_dir=files)
            self.assertIsNotNone(pdf)
            self.assertTrue(pdf.is_file())
            self.assertNotEqual(recorded["cwd"].resolve(), files.resolve())
            self.assertTrue(recorded["has_csv"])
            self.assertEqual(recorded["cmd"][0], "pdflatex")
            self.assertIn("-no-shell-escape", recorded["cmd"])

    def test_docker_required_is_not_left_as_latex(self):
        from src.drawings import render_drawings
        from src.tex_docker import DockerRequired
        flat = ("\\documentclass{article}\\begin{document}\n"
                "\\begin{tikzpicture}\\draw(0,0)--(1,1);\\end{tikzpicture}\n"
                "\\end{document}\n")
        with tempfile.TemporaryDirectory() as tmp:
            files = Path(tmp)
            log = []
            with mock.patch("src.drawings.run_command",
                            side_effect=DockerRequired("docker CLI not found")):
                with self.assertRaises(DockerRequired):
                    render_drawings(flat, files, log)


def _paper_files(root: Path) -> Path:
    """files/ with what a drawing reaches the TeX way: a local .sty, \\input without .tex
    (nested), \\includegraphics without extension."""
    files = root / "files"
    (files / "fig").mkdir(parents=True)
    (files / "jats-drawings").mkdir()
    (files / "mystyle.sty").write_text("\\ProvidesPackage{mystyle}\\newcommand{\\mylen}{1}\n", encoding="utf-8")
    (files / "fig" / "plot.tex").write_text("\\input{fig/inner}\n", encoding="utf-8")
    (files / "fig" / "inner.tex").write_text("\\draw (0,0) -- (\\mylen,1);\n", encoding="utf-8")
    from PIL import Image
    Image.new("RGB", (8, 8), "red").save(files / "img.png")
    return files


DOC = ("\\documentclass[border=2pt]{standalone}\n\\usepackage{tikz}\\usepackage{graphicx}\\usepackage{mystyle}\n"
       "\\begin{document}\\begin{tikzpicture}\\input{fig/plot}\\node {\\includegraphics[width=1cm]{img}};"
       "\\end{tikzpicture}\\end{document}\n")


class TexStyleInputs(unittest.TestCase):
    """S5: only `{path}` groups naming an existing file exactly were copied."""

    def test_scratch_folder_has_the_whole_files_tree(self):
        seen = {}
        with tempfile.TemporaryDirectory() as tmp:
            files = _paper_files(Path(tmp))
            (files / "jats-drawings" / "drawing-0.pdf").write_bytes(b"%PDF old")

            def fake_run(cmd, *, cwd, **kw):
                cwd = Path(cwd)
                seen.update({rel: (cwd / rel).is_file() for rel in
                             ("mystyle.sty", "fig/plot.tex", "fig/inner.tex", "img.png", "drawing-1.tex")})
                seen["out_dir"] = (cwd / "jats-drawings").exists()
                (cwd / "drawing-1.pdf").write_bytes(b"%PDF-1.4")
                return mock.Mock(returncode=0)

            with mock.patch("src.drawings.run_command", fake_run):
                pdf = _compile(DOC, files / "jats-drawings", "drawing-1", files_dir=files)
            self.assertIsNotNone(pdf)
        self.assertFalse(seen.pop("out_dir"))
        self.assertTrue(all(seen.values()), seen)

    def test_a_pdf_the_paper_ships_is_not_taken_for_the_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = _paper_files(Path(tmp))
            (files / "drawing-1.pdf").write_bytes(b"%PDF shipped by the paper")
            with mock.patch("src.drawings.run_command", return_value=mock.Mock(returncode=1)):
                self.assertIsNone(_compile(DOC, files / "jats-drawings", "drawing-1", files_dir=files))
            self.assertEqual((files / "drawing-1.pdf").read_bytes(), b"%PDF shipped by the paper")

    def test_live_compile_resolves_tex_style_inputs(self):
        if os.environ.get("LATEX_JATS_DOCKER_TESTS") != "1":
            self.skipTest("set LATEX_JATS_DOCKER_TESTS=1 to compile drawings in Docker")
        from src.tex_docker import daemon_available
        if not daemon_available():
            self.skipTest("docker daemon is not running")
        with tempfile.TemporaryDirectory() as tmp:
            files = _paper_files(Path(tmp))
            pdf = _compile(DOC, files / "jats-drawings", "drawing-1", files_dir=files)
            self.assertIsNotNone(pdf, "the drawing did not compile with its TeX-style inputs")
            self.assertGreater(pdf.stat().st_size, 1000)
