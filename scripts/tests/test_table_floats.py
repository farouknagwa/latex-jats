"""Regression (1512.03385): one table float with two tabulars and two captions; pandoc gave both
tables the last caption, so the first caption (and a formula in it) was lost."""
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.latexfix import split_table_floats  # noqa: E402

TEX = r"""\begin{table}[t]
\begin{center}\begin{tabular}{l|c} a & b\\ \end{tabular}\end{center}
\caption{First cap $x$.}
XJATSLABEL0001X
\small
\begin{center}\begin{tabular}{l|c} c & d\\ \end{tabular}\end{center}
\caption[short]{Second cap.}
\label{t2}
\end{table}"""


class TableFloats(unittest.TestCase):
    def test_split(self):
        out = split_table_floats(TEX)
        self.assertEqual(out.count("\\begin{table}[t]"), 2)
        self.assertEqual(out.count("\\end{table}"), 2)
        first = out[:out.index("\\end{table}")]
        self.assertIn("First cap", first)
        self.assertIn("XJATSLABEL0001X", first)
        self.assertNotIn("Second", first)

    def test_one_caption_unchanged(self):
        t = "\\begin{table}\\begin{tabular}{c}a\\end{tabular}\\begin{tabular}{c}b\\end{tabular}\\caption{C}\\end{table}"
        self.assertEqual(split_table_floats(t), t)

    def test_caption_on_top_unchanged(self):
        t = "\\begin{table}\\caption{A}\\caption{B}\\begin{tabular}{c}a\\end{tabular}\\end{table}"
        self.assertEqual(split_table_floats(t), t)

    @unittest.skipUnless(shutil.which("pandoc"), "pandoc not installed")
    def test_pandoc_keeps_both_captions(self):
        native = subprocess.run(["pandoc", "-f", "latex", "-t", "plain"], input=split_table_floats(TEX),
                                capture_output=True, text=True, check=True).stdout
        self.assertIn("First cap", native)
        self.assertIn("Second cap", native)

    def test_captions_above_side_by_side_parboxes(self):
        """Regression (2203.02155): two \\parbox tables, captions above; the first caption was lost."""
        from src.latexfix import unwrap_boxes
        t = ("\\begin{table}\\parbox[t]{.3\\linewidth}{\\caption{A cap}\\label{a}\\begin{tabular}{l}x\\end{tabular}}"
             "\\hfill\\parbox[t]{.6\\linewidth}{\\caption{B cap}\\label{b}\\begin{tabular}{l}y\\end{tabular}}\\end{table}")
        out = split_table_floats(unwrap_boxes(t))
        self.assertEqual(out.count("\\begin{table}"), 2)
        first, second = out.split("\\end{table}")[:2]
        self.assertIn("A cap", first)
        self.assertIn("x", first)
        self.assertIn("B cap", second)
        self.assertNotIn("parbox", out)


if __name__ == "__main__":
    unittest.main()
