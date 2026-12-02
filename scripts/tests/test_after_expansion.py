"""Regression (1807.06209): \\vskip-\\lastskip and a caption blank line reached pandoc from expanded
macro bodies (the pre-expansion fixes had already run)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.latexfix import after_expansion  # noqa: E402
from src.pandoc_ast import parse_latex  # noqa: E402


class AfterExpansion(unittest.TestCase):
    def test_fixes(self):
        t = ("\\begin{table}\\caption{a\n \nb}\n\\begin{tabular}{l}x\\\\\\end{tabular}\n"
             "\\tablewidth=\\textwidth \n  \\vskip-\\lastskip\\vskip -2pt\n\\end{table}\n"
             "\\setbox0=\\hbox{XJATSINL0001X} text\n")
        out = after_expansion(t)
        self.assertNotIn("lastskip", out)
        self.assertIn("XJATSINL0001X", out)  # token-safe
        parse_latex(out)

    def test_token_after_control_word(self):  # 1304.0498: \S\ref{x} -> \SXJATSREF0001X
        out = after_expansion("see \\SXJATSREF0001X and \\itemXJATSLABEL0002X a \\textbf{XJATSINL0003X}")
        self.assertEqual(out, "see \\S{}XJATSREF0001X and \\item{}XJATSLABEL0002X a \\textbf{XJATSINL0003X}")


if __name__ == "__main__":
    unittest.main()
