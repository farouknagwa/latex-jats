"""Regression (1304.0498): an amsrefs .bbl (\\bib{key}{type}{..}, \\bibselect, \\cites) gave no references."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.bibtex import element_from, parse_amsrefs  # noqa: E402
from src.texutil import CITE_COMMANDS  # noqa: E402

BBL = r"""
\bib{a:x}{article}{
  author={Andreadakis, Stylianos},
  author={Birman, Joan S.},
  title={On the automorphisms},
  journal={Proc. London Math. Soc. (3)},
  volume={15},
  date={1965},
  pages={239\ndash 268},
  review={MR 32 \#5746},
}
\bib{b:y}{incollection}{
  author={Brandt, A.},
  title={Chapter},
  book={title={Big Book}, publisher={Springer}, date={1990}},
  pages={1--9},
}
"""


class Amsrefs(unittest.TestCase):
    def test_parse(self):
        e = parse_amsrefs(BBL)
        self.assertEqual([k for k, _ in e], ["a:x", "b:y"])
        rec = element_from(*e[0])
        self.assertEqual([a["surname"] for a in rec["authors"]], ["Andreadakis", "Birman"])
        self.assertEqual((rec["year"], rec["fpage"], rec["lpage"]), ("1965", "239", "268"))
        rec = element_from(*e[1])
        self.assertEqual((rec["source"], rec["year"], rec["publisher-name"]), ("Big Book", "1990", "Springer"))

    def test_cites_is_a_cite(self):
        self.assertIn("cites", CITE_COMMANDS)

    def test_biblist_dropped_from_body(self):
        import normalize
        body = "text \\begin{bibsection}\\begin{biblist}\\bibselect{math}\\end{biblist}\\end{bibsection} end"
        span = normalize.bibliography_span(body)
        self.assertEqual(body[:span[0]] + body[span[3]:], "text  end")


if __name__ == "__main__":
    unittest.main()
