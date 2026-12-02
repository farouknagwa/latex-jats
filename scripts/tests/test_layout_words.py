"""Regression (1512.03385): a body \\newcolumntype and a register assignment (\\itemsep=-1pt)
were counted as source words ("p", "16pt", "1pt") that the JATS never prints."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.texutil import tex_text, tex_words  # noqa: E402


class LayoutWords(unittest.TestCase):
    def test_newcolumntype_not_words(self):
        self.assertEqual(tex_text(r"\newcolumntype{y}{>{\centering}p{16pt}} A \newcolumntype{x}[1]{p{#1pt}} B").split(), ["A", "B"])

    def test_register_assignment_not_words(self):
        self.assertEqual(tex_text(r"\itemsep=-1pt A \parskip = 0.5em B 5 pt").split(), ["A", "B", "5", "pt"])

    def test_textls_optional_not_words(self):
        bag = tex_words(r"\textls[200]{SPACED WORDS}")
        self.assertNotIn("200", bag)
        self.assertIn("spaced", bag)


if __name__ == "__main__":
    unittest.main()
