"""ACL-style \\newcite keys are citation keys, not words."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.texutil import tex_words  # noqa: E402


class CiteVariants(unittest.TestCase):
    def test_newcite_keys_are_not_words(self):
        w = tex_words(r"as in \newcite{parikh-etal:2016, bidaf} and \shortcite{qanet}")
        for k in ("bidaf", "etal", "qanet", "parikh"):
            self.assertNotIn(k, w)

    def test_token_forms_for_cite_variants(self):
        from src.citestyle import CiteStyle, token_form_for
        st = CiteStyle(mode="authoryear", open="(", close=")", sep="; ")
        self.assertEqual(token_form_for(st, "newcite"), "textual")
        self.assertEqual(token_form_for(st, "shortcite"), "author_year")
        self.assertEqual(token_form_for(st, "citealp"), "author_year")
        self.assertEqual(token_form_for(st, "citealt"), "author_year_bare")


if __name__ == "__main__":
    unittest.main()
