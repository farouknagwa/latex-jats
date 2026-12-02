"""Regression (1406.2661): figures inside \\iffalse ... \\fi were counted as source content."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.texutil import drop_dead_code  # noqa: E402


class DeadCode(unittest.TestCase):
    def test_iffalse(self):
        drops = []
        self.assertEqual(drop_dead_code("a \\iffalse x \\ifx\\y\\z q\\fi w \\fi b", drops), "a  b")
        self.assertEqual(len(drops), 1)

    def test_else_kept(self):
        self.assertEqual(drop_dead_code("\\iffalse old\\else new\\fi."), " new.")

    def test_comment_env_and_ifthenelse(self):
        self.assertEqual(drop_dead_code("a\\begin{comment}z\\end{comment}b"), "ab")
        s = "\\iffalse \\ifthenelse{1}{a}{b} c\\fi d"
        self.assertEqual(drop_dead_code(s), " d")

    def test_unbalanced_left(self):
        self.assertEqual(drop_dead_code("\\iffalse x"), "\\iffalse x")


if __name__ == "__main__":
    unittest.main()
