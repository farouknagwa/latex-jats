"""Regression (1706.06083): the model wrote the definition's line breaks as a literal \\n."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from latex_digest import unescape_newlines  # noqa: E402


class Newlines(unittest.TestCase):
    DEF = "\\newcommand{\\newrep}[2]{\n\\newenvironment{rep#1}[1]{\n \\def\\x{#2}}}"

    def test_literal_backslash_n_repaired(self):
        norm = " ".join(self.DEF.split())
        bad = "\\newcommand{\\newrep}[2]{\\n\\newenvironment{rep#1}[1]{\\n \\def\\x{#2}}}"
        self.assertEqual(" ".join(unescape_newlines(bad, norm).split()), norm)

    def test_control_word_kept(self):
        norm = "\\newcommand{\\nx}{y}"
        self.assertEqual(unescape_newlines("\\newcommand{\\nx}{y}", norm), "\\newcommand{\\nx}{y}")
        self.assertEqual(unescape_newlines("\\nope", norm), "\\nope")


if __name__ == "__main__":
    unittest.main()
