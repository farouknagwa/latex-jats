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
