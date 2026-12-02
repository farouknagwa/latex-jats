"""Regression (1609.02907, 1706.06083): lengths, wrapfigure placement and \\ooalign symbols counted as
words, so every raw-node answer was rejected for 'words lost'."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.texutil import tex_text, tex_words  # noqa: E402


class Dimensions(unittest.TestCase):
    def test_layout_is_no_words(self):
        self.assertEqual(dict(tex_words(r"\begin{wrapfigure}{r}{0.5\textwidth}\caption{Wall time}\end{wrapfigure}")),
                         {"wall": 1, "time": 1})
        self.assertEqual(dict(tex_words(r"\tabcolsep{-.0cm}")), {})
        self.assertEqual(dict(tex_words(r"\backslashbox[3.1cm]{Target}{Source}")), {"target": 1, "source": 1})
        self.assertEqual(dict(tex_words(r"X\ooalign{\hfil\raise .00ex\hbox{\scriptsize R}\hfil\crcr\mathhexbox20D} y")),
                         {"x": 1, "y": 1})

    def test_prose_numbers_kept(self):
        self.assertIn("5", tex_words("we moved 5 cm"))

    def test_multicolumn_nested_spec_is_layout(self):
        """Regression (2203.02155): \\multicolumn{2}{p{0.95\\linewidth}}{..} counted a word 'p'."""
        out = tex_text(r"\multicolumn{2}{p{0.95\linewidth}}{Hello}")
        self.assertEqual(out.split(), ["Hello"])

    def test_environment_options_and_single_letter_spec(self):
        """Regression (1706.06083): minipage [c][3cm][t] and tabular {c} were counted as words."""
        self.assertEqual(tex_text(r"\begin{minipage}[c][3cm][t]{.60\textwidth} Hi \end{minipage}").split(), ["Hi"])
        self.assertEqual(tex_text(r"\begin{tabular}{c} a \end{tabular}").split(), ["a"])
        self.assertEqual(tex_text(r"Andr{\'e}s {\L}ukasz").split(), ["Andrés", "Łukasz"])

    def test_colour_names_are_not_words(self):
        """Regression (2106.09685): \\textcolor{myred1}{+2.2} counted 'myred1' as a word."""
        self.assertEqual(tex_text(r"(\textcolor{myred1}{+2.2}) \colorbox[RGB]{1,2,3}{Hi} \fcolorbox{a}{b}{Yo}").split(), ["(", "+2.2", ")", "Hi", "Yo"])


if __name__ == "__main__":
    unittest.main()
