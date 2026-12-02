import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import fidelity


class FrontFootnotes(unittest.TestCase):
    def test_keywords_and_funding_footnotes_count_as_placed(self):
        front = {"keywords_title": "Keywords", "keywords": ["stable maps", "multigerms"],
                 "funding": {"statement": "Supported by FAPESP grant 1."}}
        got = fidelity.front_footnote_texts(front)
        self.assertIn(fidelity._fn_norm("Keywords: stable\nmaps, multigerms."), got)
        self.assertIn(fidelity._fn_norm("Supported by FAPESP grant 1."), got)
