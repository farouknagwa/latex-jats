import types
import unittest

import normalize


class CiteTextUnwrap(unittest.TestCase):
    def style(self, op="(", cl=")"):
        return types.SimpleNamespace(open=op, close=cl)

    def test_wraps_in_citation_brackets(self):
        out = normalize.unwrap_citetext(r"and \citetext{XJATSCITE1X, a note} end", self.style("[", "]"))
        self.assertEqual(out, "and [XJATSCITE1X, a note] end")

    def test_nested_braces_and_no_arg(self):
        st = self.style()
        self.assertEqual(normalize.unwrap_citetext(r"\citetext{a {b} c}", st), "(a {b} c)")
        self.assertEqual(normalize.unwrap_citetext(r"\citetext", st), r"\citetext")


if __name__ == "__main__":
    unittest.main()
