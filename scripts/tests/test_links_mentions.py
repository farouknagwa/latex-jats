"""FIG_RE / TAB_RE letter-prefixed numbers (F4) and D5 mention-summary text."""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from links import FIG_RE, NUM, TAB_RE, mention_summary  # noqa: E402


class FigTabNum(unittest.TestCase):
    def test_fig_matches(self):
        self.assertIsNotNone(FIG_RE.search("Fig. S1"))
        self.assertIsNotNone(FIG_RE.search("Figs. S1 and S2"))
        self.assertIsNotNone(FIG_RE.search("Figure A.3"))
        self.assertEqual(FIG_RE.search("Fig. S1").group(3), "S1")
        self.assertEqual(FIG_RE.search("Figure A.3").group(3), "A.3")

    def test_tab_matches(self):
        self.assertIsNotNone(TAB_RE.search("Table B2"))
        self.assertIsNotNone(TAB_RE.search("Tables A1 and A2"))
        self.assertEqual(TAB_RE.search("Table B2").group(3), "B2")

    def test_non_matches(self):
        self.assertIsNone(FIG_RE.search("Fig. Sx"))
        self.assertIsNone(FIG_RE.search("FIGS1"))

    def test_continuations(self):
        m = FIG_RE.search("Figs. S1 and S2")
        self.assertEqual([n.group(0) for n in re.finditer(NUM, m.group(4))], ["S2"])
        m = FIG_RE.search("Figures A.1 and A.3")
        self.assertEqual([n.group(0) for n in re.finditer(NUM, m.group(4))], ["A.3"])

    def test_old_forms_unchanged(self):
        m = FIG_RE.search("Fig. 3")
        self.assertEqual(m.group(3), "3")
        m = FIG_RE.search("Figs. 2 and 4")
        self.assertEqual(m.group(3), "2")
        self.assertEqual([n.group(0) for n in re.finditer(NUM, m.group(4))], ["4"])
        m = TAB_RE.search("Table 1.2")
        self.assertEqual(m.group(3), "1.2")


class D5Messages(unittest.TestCase):
    def test_four_messages(self):
        self.assertEqual(mention_summary([], [], False), "no ambiguous mentions")
        self.assertEqual(
            mention_summary([{"mention_id": "m1"}], [{"mention_id": "m1"}], True),
            "1 ambiguous: decided by the model now",
        )
        self.assertEqual(
            mention_summary([{"mention_id": "m1"}], [], False),
            "1 ambiguous: decisions reused from model_decisions.json",
        )
        self.assertEqual(
            mention_summary([{"mention_id": "m1"}], [{"mention_id": "m1"}], False),
            "1 ambiguous: 1 not decided (--no-model), left unlinked",
        )


if __name__ == "__main__":
    unittest.main()
