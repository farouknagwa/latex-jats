"""Regression (1810.04805): a \\footnotetext (no \\footnotemark) was dropped by pandoc."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.latexfix import footnote_text  # noqa: E402


class FootnoteText(unittest.TestCase):
    def test_lone_text_becomes_footnote(self):
        self.assertEqual(footnote_text("a \\footnotetext{See {x}.} b"), "a \\footnote{See {x}.} b")

    def test_mark_paired(self):
        out = footnote_text("T\\footnotemark{} end \\footnotetext[2]{N} after")
        self.assertEqual(out, "T\\footnote{N}{} end  after")

    def test_untouched(self):
        self.assertEqual(footnote_text("a\\footnote{x}"), "a\\footnote{x}")


if __name__ == "__main__":
    unittest.main()
