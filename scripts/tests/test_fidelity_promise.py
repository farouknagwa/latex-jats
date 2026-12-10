"""Part 1 fidelity promise: printed statement match is not a prefix of a longer number."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fidelity import compact_label_found  # noqa: E402


class PrintedStatementMatch(unittest.TestCase):
    def test_theorem1_is_not_inside_theorem15(self):
        compact = "Lemma1.5Theorem1.6"
        self.assertTrue(compact_label_found("Lemma1.5", compact))
        self.assertTrue(compact_label_found("Theorem1.6", compact))
        self.assertFalse(compact_label_found("Lemma1", compact))
        self.assertFalse(compact_label_found("Theorem1", compact))

    def test_theorem1_not_inside_theorem11(self):
        self.assertFalse(compact_label_found("Theorem1", "Theorem11"))
        self.assertTrue(compact_label_found("Theorem11", "Theorem11"))
        self.assertTrue(compact_label_found("Theorem1", "Theorem1Lemma2"))


if __name__ == "__main__":
    unittest.main()
