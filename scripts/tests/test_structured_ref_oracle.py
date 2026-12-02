"""CP1 FIX-14h / CHK-05: independent structured-ref oracle."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from lxml import etree  # noqa: E402

from src.bibtex import parse_bib  # noqa: E402
from src.integrity import structured_ref_lost  # noqa: E402


class StructuredRefOracleTest(unittest.TestCase):
    def _entry(self):
        return parse_bib(
            r"@article{k, author={Fran{\c c}ois Briol and P{\ae}stgaard, J.}, "
            r"pages={123--133}, title={On nets}, year={1993}, journal={J. Test}}"
        )["k"]

    def test_lost_on_stripped_accents_and_fused_pages(self):
        entry = self._entry()
        bad = etree.fromstring(
            """<ref id="r1"><element-citation>
            <string-name><given-names>Francois</given-names> <surname>Briol</surname></string-name>
            <string-name><surname>Prstgaard</surname> <given-names>J.</given-names></string-name>
            <article-title>On nets</article-title>
            <source>J. Test</source><year>1993</year>
            <fpage>123133</fpage>
            </element-citation></ref>"""
        )
        lost = structured_ref_lost({"key": "k", "element": True}, entry, bad)
        # accents and split pages must be flagged
        self.assertTrue(any("fran" in w or "ç" in w or "fran\u00e7ois" in w for w in lost) or "françois" in lost)
        self.assertIn("133", lost)  # fused 123133 loses the separate 133 token vs source 123+133
        # 123 may still match as substring word inside 123133 depending on WORD_RE — 133 is the clear miss

    def test_ok_when_accents_and_pages_preserved(self):
        entry = self._entry()
        good = etree.fromstring(
            """<ref id="r1"><element-citation>
            <string-name><given-names>François</given-names> <surname>Briol</surname></string-name>
            <string-name><surname>Pæstgaard</surname> <given-names>J.</given-names></string-name>
            <article-title>On nets</article-title>
            <source>J. Test</source><year>1993</year>
            <fpage>123</fpage><lpage>133</lpage>
            </element-citation></ref>"""
        )
        self.assertEqual(structured_ref_lost({"key": "k", "element": True}, entry, good), [])


if __name__ == "__main__":
    unittest.main()
