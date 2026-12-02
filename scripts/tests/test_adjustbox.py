"""Regression (2112.10752): a tabular inside \\begin{adjustbox} became a raw node."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.latexfix import unwrap_boxes  # noqa: E402


class Adjustbox(unittest.TestCase):
    def test_tabular_unwrapped(self):
        t = "\\begin{adjustbox}{max width=\\linewidth}\n\\begin{tabular}{l}a\\\\\n\\end{tabular}\n\\end{adjustbox}"
        out = unwrap_boxes(t)
        self.assertNotIn("adjustbox", out)
        self.assertIn("\\begin{tabular}{l}a", out)

    def test_other_content_kept(self):
        t = "\\begin{adjustbox}{center}\\includegraphics{x}\\end{adjustbox}"
        self.assertEqual(unwrap_boxes(t), t)

    def test_wrapfigure_is_figure(self):
        t = "\\begin{wrapfigure}{r}{0.5\\textwidth}\\includegraphics{x}\\caption{C}\\end{wrapfigure}"
        self.assertEqual(unwrap_boxes(t), "\\begin{figure}\\includegraphics{x}\\caption{C}\\end{figure}")

    def test_wrapfigure_counted_as_figure(self):
        """Regression (1609.02907): inventory counted 4 figures, JATS 5 (the wrapfigure)."""
        import inventory
        body = "\\begin{figure}x\\caption{a}\\end{figure}\\begin{wrapfigure}{r}{0.5\\textwidth}\\caption{b}\\end{wrapfigure}"
        import re
        self.assertEqual(len(re.findall(r"\\begin\s*\{(?:wrap)?figure\*?\}", body)), 2)
        self.assertIn("(?:wrap)?figure", Path(inventory.__file__).read_text(encoding="utf-8"))

    def test_unbraced_setlength_dropped(self):
        """Regression (1706.06083): {\\setlength\\tabcolsep{-.0cm} ..} left '-.0cm' as a paragraph."""
        from src.latexfix import page_layout
        out = page_layout(r"{\setlength\tabcolsep{-.0cm} \begin{tabular}{c}x\end{tabular}}")
        self.assertNotIn("cm", out)
        self.assertIn("tabular", out)


    def test_size_environment_unwrapped(self):
        from src.latexfix import page_layout
        out = page_layout("\\begin{table}\\begin{footnotesize}\\begin{tabular}{c}a\\end{tabular}\\end{footnotesize}\\caption{C}\\end{table}")
        self.assertNotIn("footnotesize", out)
        self.assertIn("\\caption{C}", out)


    def test_noalign_rules(self):
        from src.latexfix import noalign
        out = noalign("a\\\\\n\\noalign{\\vskip 3pt\\hrule\\vskip 4pt}\nb\\\\\\noalign{\\vskip -1pt}c\\noalign{\\doubleline}")
        self.assertNotIn("noalign", out)
        self.assertEqual(out.count("\\hline"), 2)


    def test_close_stray_groups(self):
        from src.latexfix import close_stray_groups
        t = "a ({\\textit{i.e.}, b) c.\n\nnext {\\bf ok} \\{ % {\n"
        out = close_stray_groups(t)
        self.assertEqual(out, "a ({\\textit{i.e.}, b) c.}\n\nnext {\\bf ok} \\{ % {\n")
        self.assertEqual(close_stray_groups("{a\n\nb}"), "{a\n\nb}")


if __name__ == "__main__":
    unittest.main()
