"""Regression (1807.06209): Mac\\'{\\i}as read as 'Mac ıas', so a correct author name was rejected."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.texutil import tex_text  # noqa: E402


class DotlessAccent(unittest.TestCase):
    def test_forms(self):
        for t in ["Mac\\'{\\i}as", "Mac{\\'{\\i}}as", "Mac\\'\\i as", "Mac\\'{\\i}as"]:
            self.assertEqual(tex_text(t), "Mac\u00edas", t)
        self.assertEqual(tex_text('na\\"{\\i}ve'), "na\u00efve")

    def test_plain_dotless_untouched(self):
        self.assertIn("\u0131", tex_text("\\i\\ and"))


if __name__ == "__main__":
    unittest.main()
