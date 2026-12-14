"""REVIEW 2 Track D: front / references / DOI / links / assemble (5.1–5.8).

5.1 Mackay/$k$ and 5.2 mention ids are in test_ref_math_n14.py / test_links_mentions.py.
5.3–5.4 front checks and editor-in-prose are in test_front_recheck.py / test_cp2_integrity.py.
5.5 ATLAS / plain.bst / alpha labels: test_bibtex.py / test_cite_style.py.
5.6 DOI title match and disabled cache: gone with the 07_doi stage (removed 2026-12-14).
This file covers remaining 5.7 text-not-length reuse, 5.8 MSC heads, and alpha labels on refs.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import assemble  # noqa: E402
import references  # noqa: E402
from src.citestyle import CiteStyle  # noqa: E402


class RefReuse(unittest.TestCase):
    # merged with Track D 25f9cf5: reusable_tagged keeps only the model's fields, never the old id
    SEG = [{"text": "Smith, J. Title one. 2019.", "field": "none", "person": 0}]

    def test_same_length_edit_drops_tagged_cache(self):
        old = [{"key": "k1", "text": "Smith, J. Title one. 2019.", "id": "r1", "segments": self.SEG}]
        items = [{"key": "k1", "text": "Smith, J. Title two. 2019."}]
        self.assertEqual(len(old[0]["text"]), len(items[0]["text"]))
        self.assertEqual(references.reusable_tagged(old, items), {})

    def test_unchanged_text_is_kept(self):
        old = [{"key": "k1", "text": "Smith, J. Title one. 2019.", "id": "r1", "segments": self.SEG}]
        items = [{"key": "k1", "text": "Smith, J. Title one. 2019."}]
        kept = references.reusable_tagged(old, items)
        self.assertEqual(kept["k1"]["segments"], self.SEG)
        self.assertNotIn("id", kept["k1"])


class AlphaLabels(unittest.TestCase):
    def test_alpha_uses_optarg_not_running_number(self):
        item = {
            "author_label": "Smith", "year_label": "2019", "raw_opt": "Smi19",
            "element": {"authors": [{"surname": "Smith"}], "year": "2019"},
        }
        fields = references._ref_label_fields(7, item, CiteStyle(mode="alpha"))
        self.assertEqual(fields["label"], "Smi19")
        self.assertEqual(fields["num"], "7")

    def test_alpha_falls_back_to_bst_letters(self):
        item = {
            "author_label": "Smith", "year_label": "2019",
            "element": {"authors": [{"surname": "Smith"}], "year": "2019"},
        }
        fields = references._ref_label_fields(1, item, CiteStyle(mode="alpha"))
        self.assertEqual(fields["label"], "Smi19")


class MscKwds(unittest.TestCase):
    def test_classification_head_is_not_a_code(self):
        self.assertEqual(
            assemble._split_kwds("2010 Mathematics Subject Classification: 58K40, 14J70", "MSC"),
            ["58K40", "14J70"],
        )
        self.assertEqual(
            assemble._split_kwds("PACS numbers: 05.40.-a, 05.45.Yv", "PACS"),
            ["05.40.-a", "05.45.Yv"],
        )


class BibSort(unittest.TestCase):
    def test_plain_order_is_by_author_not_cite_order(self):
        zebra = {"fields": {"author": "Zebra, A.", "year": "2000", "title": "Z"}}
        alpha = {"fields": {"author": "Alpha, B.", "year": "1999", "title": "A"}}
        keys = [references._bib_sort_key(zebra), references._bib_sort_key(alpha)]
        self.assertLess(keys[1], keys[0])


if __name__ == "__main__":
    unittest.main()
