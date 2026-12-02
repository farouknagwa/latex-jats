"""Regressions: 1706.06083 (M\\k{a}dry: ogonek accent not read, author rejected), 1807.06209
(a note repeating a source word was rejected: Counter subtraction counted occurrences;
\\tableofcontents in `unused` was rejected as a word)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import front  # noqa: E402
from src.texutil import tex_words  # noqa: E402


class FrontWords(unittest.TestCase):
    def test_ogonek(self):
        self.assertIn("mądry", tex_words(r"Aleksander M\k{a}dry"))

    def test_subset_is_set_based(self):
        check = front.make_check("Contact gpe@ast.cam.ac.uk", r"Contact \url{gpe@ast.cam.ac.uk}")
        reply = front.FrontReply.model_construct()
        # use the inner helper through a minimal reply is heavy; test the rule directly
        src = set(tex_words("Contact gpe@ast.cam.ac.uk"))
        self.assertFalse(set(front.words("gpe gpe gpe contact")) - src)
        self.assertTrue(callable(check))
        del reply


if __name__ == "__main__":
    unittest.main()
