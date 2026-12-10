import sys, tempfile, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import inventory

TEX = r"""\documentclass{article}
\begin{document}
Body $a$ text.
\begin{thebibliography}{9}
\bibitem{k} Ref $r$.
\end{thebibliography}
\appendix
\section{App}
More $b$ and
\begin{align*} x = y \end{align*}
\end{document}
"""

class AppendixAfterBib(unittest.TestCase):
    def test_math_after_bibliography_counted(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "main_flat.tex").write_text(TEX, encoding="utf-8")
            with mock.patch.object(inventory, "stage_dir", lambda *a, **k: Path(d)):
                inv = inventory.build("x")
        self.assertEqual(inv["inline_math"], ["a", "b"])
        self.assertEqual(len(inv["display_math"]), 1)

TEX2 = r"""\documentclass{article}
\newcommand{\eat}[1]{\ignorespaces}
\begin{document}
Kept $a$ words.
\eat{Hidden $b$ words \cite{k}.}
\end{document}
"""


class TagWords(unittest.TestCase):
    def test_tag_argument_is_a_source_word(self):
        tex = r"""\documentclass{article}
\begin{document}
Hello.
\begin{equation}\tag{ProbeA}1=1\end{equation}
\end{document}
"""
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "main_flat.tex").write_text(tex, encoding="utf-8")
            with mock.patch.object(inventory, "stage_dir", lambda *a, **k: Path(d)):
                inv = inventory.build("x")
        self.assertIn("probea", inv["words"])
        self.assertEqual(inv["display_math"][0]["tags"], ["ProbeA"])


class GobbledMacro(unittest.TestCase):
    def test_eaten_argument_not_counted(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "main_flat.tex").write_text(TEX2, encoding="utf-8")
            with mock.patch.object(inventory, "stage_dir", lambda *a, **k: Path(d)):
                inv = inventory.build("x")
        self.assertEqual(inv["inline_math"], ["a"])
        self.assertNotIn("hidden", inv["words"])
        self.assertEqual(inv["cites"], [])

    def test_drop_gobbled_records_drop(self):
        from src.texutil import collect_macros, drop_gobbled
        drops = []
        out = drop_gobbled(TEX2, collect_macros(TEX2)[0], drops)
        self.assertNotIn("Hidden", out)
        self.assertIn("Kept", out)
        self.assertEqual(len(drops), 1)


class NoText(unittest.TestCase):
    def test_pdf_only_source_stops(self):
        import inventory
        self.assertTrue(inventory.no_text({"words_total": 0}))
        self.assertEqual(inventory.no_text({"words_total": 12}), "")


if __name__ == "__main__":
    unittest.main()
