"""FIG_RE / TAB_RE letter-prefixed numbers (F4) and D5 mention-summary text."""
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from links import (  # noqa: E402
    FIG_RE, NUM, TAB_RE, duplicate_number_values, unique_numbers,
    mention_fingerprint, mention_key, mention_summary, resolve_mention_decisions,
)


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


class MentionIds(unittest.TestCase):
    def test_id_is_content_not_index(self):
        a = {"text": "(1)", "before": "see eq ", "after": " in sec A", "section": "s1"}
        b = {"text": "(1)", "before": "see eq ", "after": " in sec B", "section": "s2"}
        self.assertNotEqual(mention_key(a), mention_key(b))
        self.assertEqual(mention_key(a), mention_key(dict(a)))

    def test_cache_does_not_reuse_m1_for_a_different_span(self):
        old = {"text": "(1)", "before": "first ", "after": " place", "section": "s1"}
        new = {"text": "(1)", "before": "second ", "after": " place", "section": "s1"}
        old["mention_id"] = mention_key(old)
        new["mention_id"] = mention_key(new)
        cache = {"mentions": {"m1": "disp1"}, "mention_texts": {
            "m1": "first <<(1)>> place"}}
        got = resolve_mention_decisions([new], cache)
        self.assertNotIn(new["mention_id"], got)

    def test_legacy_m1_reused_only_when_span_matches(self):
        m = {"text": "(1)", "before": "first ", "after": " place", "section": "s1"}
        m["mention_id"] = mention_key(m)
        cache = {"mentions": {"m1": "disp1"}, "mention_texts": {"m1": mention_fingerprint(m)}}
        got = resolve_mention_decisions([m], cache)
        self.assertEqual(got[m["mention_id"]], "disp1")


class TableNumbers(unittest.TestCase):
    def test_duplicate_numbers_are_listed(self):
        self.assertEqual(duplicate_number_values(["1", "2", "1"]), ["1"])
        self.assertEqual(duplicate_number_values(["1", "2"]), [])

    def test_duplicate_number_links_nothing(self):
        # merged with Track D 25f9cf5: a shared number is reported and links nothing (first-wins guessed)
        self.assertEqual(unique_numbers({"tab1": "1", "tab2": "1", "tab3": "2"}, "table"), {"2": "tab3"})


if __name__ == "__main__":
    unittest.main()
