"""Regression (2203.02155): a \\part inside \\iffalse was counted as a dropped heading (headings check off by one)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from normalize import in_dead_code  # noqa: E402


class DeadHeading(unittest.TestCase):
    def test_probe(self):
        body = "A \\iffalse \\part{Appendix} \\fi \\section{B}"
        self.assertTrue(in_dead_code(body, body.index("\\part")))
        self.assertFalse(in_dead_code(body, body.index("\\section")))


if __name__ == "__main__":
    unittest.main()
