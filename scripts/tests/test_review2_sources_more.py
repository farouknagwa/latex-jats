"""Review 2026-12-02 section 4 (Track C1), items not covered by test_review2_sources.py:
4.14 \\IfFileExists, 4.15 cycles, 4.16 converted figure, 4.17 includesvg cut, 4.20 limits and
00README, find_main with commented / standalone files."""
import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import inventory  # noqa: E402
import sources  # noqa: E402
from src.source_check import check  # noqa: E402


class Tmp(unittest.TestCase):
    def setUp(self):
        self._t = tempfile.TemporaryDirectory()
        self.d = Path(self._t.name)

    def tearDown(self):
        self._t.cleanup()

    def flat(self, main="main.tex"):
        log = []
        m = self.d / main
        return sources.flatten(m, self.d, {m.resolve()}, log), log


class IfFileExists(Tmp):
    def test_missing_alternative_is_not_an_error(self):
        (self.d / "main.tex").write_text("\\documentclass{article}\\begin{document}\n"
                                         "\\IfFileExists{a.tex}{\\input{a}}{\\input{b}}\nx\n\\end{document}\n")
        (self.d / "b.tex").write_text("B text\n")
        flat, log = self.flat()
        self.assertIn("B text", flat)
        errors, _ = check(flat, ["main.tex", "b.tex"], log)
        self.assertEqual(errors, [])

    def test_missing_figure_in_alternative_is_not_an_error(self):
        flat = ("\\documentclass{article}\\begin{document}\n\\IfFileExists{new.pdf}"
                "{\\includegraphics{new}}{\\includegraphics{old}}\n\\end{document}")
        self.assertEqual(check(flat, ["main.tex", "old.pdf"])[0], [])
        self.assertTrue(check(flat.replace("\\IfFileExists{new.pdf}", ""), ["main.tex", "old.pdf"])[0])


class Cycles(Tmp):
    def test_cycle_is_cut_once(self):
        (self.d / "main.tex").write_text("\\documentclass{article}\\begin{document}\\input{a}\\end{document}")
        (self.d / "a.tex").write_text("A \\input{main} end")
        flat, log = self.flat()
        self.assertEqual(flat.count("A "), 1)
        self.assertIn("cyclic input skipped: main", log)


class FindMain(Tmp):
    def test_commented_documentclass_is_not_main(self):
        (self.d / "main.tex").write_text("%\\documentclass{article}\n%\\begin{document}\n\\section{X}\n")
        (self.d / "mypaper.tex").write_text("\\documentclass{article}\n\\begin{document}\n\\input{main}\n\\end{document}\n")
        self.assertEqual(sources.find_main(self.d, ["main.tex", "mypaper.tex"]).name, "mypaper.tex")

    def test_subfiles_class_is_not_main(self):
        (self.d / "sec").mkdir()
        (self.d / "sec" / "main.tex").write_text("\\documentclass[../p.tex]{subfiles}\\begin{document}x\\end{document}")
        (self.d / "p.tex").write_text("\\documentclass{article}\\begin{document}\\subfile{sec/main}\\end{document}")
        self.assertEqual(sources.find_main(self.d, ["sec/main.tex", "p.tex"]).name, "p.tex")

    def test_readme_toplevel_outside_archive_is_ignored(self):
        (self.d / "files").mkdir()
        (self.d / "secret.tex").write_text("\\documentclass{article}\\begin{document}secret\\end{document}")
        (self.d / "files" / "paper.tex").write_text("\\documentclass{article}\\begin{document}x\\end{document}")
        (self.d / "files" / "00README.json").write_text(json.dumps(
            {"sources": [{"filename": "../secret.tex", "usage": "toplevel"}]}))
        self.assertEqual(sources.find_main(self.d / "files", ["paper.tex"]).name, "paper.tex")

    def test_several_readme_toplevels(self):
        for n in ("supp.tex", "main.tex"):
            (self.d / n).write_text("\\documentclass{article}\\begin{document}x\\end{document}")
        (self.d / "00README.json").write_text(json.dumps({"sources": [
            {"filename": "supp.tex", "usage": "toplevel"}, {"filename": "main.tex", "usage": "toplevel"}]}))
        self.assertEqual(sources.find_main(self.d, ["supp.tex", "main.tex"]).name, "main.tex")


class Limits(Tmp):
    def test_unpacked_size_limit(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as t:
            data = b"x" * 5000
            ti = tarfile.TarInfo("main.tex")
            ti.size = len(data)
            t.addfile(ti, io.BytesIO(data))
        arc = self.d / "a.tar.gz"
        arc.write_bytes(buf.getvalue())
        (self.d / "out").mkdir()
        with self.assertRaises(SystemExit):
            sources.safe_extract(arc, self.d / "out", limit=1000)


class ConvertedFigure(Tmp):
    def test_author_png_is_not_overwritten(self):
        (self.d / "fig.eps").write_text("%!PS")
        (self.d / "fig.png").write_bytes(b"AUTHOR")

        def fake_run(cmd, **_):
            out = next(a for a in cmd if a.startswith("-sOutputFile="))[len("-sOutputFile="):]
            Path(out).write_bytes(b"CONVERTED")

        with mock.patch.object(sources.shutil, "which", return_value="/bin/gs"), \
                mock.patch.object(sources.subprocess, "run", fake_run):
            conv = sources.convert_figures(self.d, ["fig.eps", "fig.png"], [])
        self.assertEqual((self.d / "fig.png").read_bytes(), b"AUTHOR")
        self.assertEqual(conv["fig.eps"], "fig-eps.png")
        self.assertEqual((self.d / "fig-eps.png").read_bytes(), b"CONVERTED")


class IncludesvgCut(Tmp):
    def test_formula_before_bibliography_is_counted(self):
        flat = ("\\documentclass{article}\\begin{document}\n\\includesvg{a}\\includesvg{b}\nText $yy$ end.\n"
                "\\begin{thebibliography}{1}\\bibitem{k} Ref.\\end{thebibliography}\n\\end{document}\n")
        (self.d / "main_flat.tex").write_text(flat)
        with mock.patch.object(inventory, "stage_dir", lambda *a, **k: self.d):
            inv = inventory.build("x")
        self.assertIn("yy", inv["inline_math"])
        self.assertEqual(inv["graphics"], ["a.svg", "b.svg"])


if __name__ == "__main__":
    unittest.main()
