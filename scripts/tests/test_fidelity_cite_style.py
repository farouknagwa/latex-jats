"""Tests for fidelity's cite_style check."""
import sys
import unittest
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fidelity import check_cite_style  # noqa: E402


class FidelityCiteStyleTest(unittest.TestCase):
    def test_numeric_style_with_authoryear_xml_fails(self):
        refs_data = {
            "cite_style": {"mode": "numeric", "open": "[", "close": "]", "sep": ", ", "evidence": ["[numbers]{natbib}"]},
            "refs": [{"id": "r1", "key": "a", "label": "Bastien et al., 2012"}],
        }
        root = etree.fromstring(
            '<article><body><p>[<xref ref-type="bibr" rid="r1">Bastien et al., 2012</xref>]</p></body>'
            '<back><ref-list><ref id="r1"><label>Bastien et al., 2012</label></ref></ref-list></back></article>'
        )
        pdf = "References\n[1] Bastien, F. (2012).\n" + "word " * 80
        res = check_cite_style(refs_data, root, pdf)
        self.assertFalse(res["ok"])
        self.assertEqual(res["data"]["level"], "error")

    def test_authoryear_style_with_square_brackets_in_xml_fails(self):
        refs_data = {
            "cite_style": {"mode": "authoryear", "open": "(", "close": ")", "sep": "; ", "evidence": ["iclr2015.sty"]},
            "refs": [{"id": "r1", "key": "a", "label": "Cho et al., 2014"}],
        }
        root = etree.fromstring(
            '<article><body><p>[<xref ref-type="bibr" rid="r1">Cho et al., 2014</xref>]</p></body>'
            '<back><ref-list><ref id="r1"><label>Cho et al., 2014</label></ref></ref-list></back></article>'
        )
        res = check_cite_style(refs_data, root, None)
        self.assertFalse(res["ok"])
        self.assertTrue(any("brackets" in p for p in res["data"]["problems"]))

    def test_matching_numeric_passes(self):
        refs_data = {
            "cite_style": {"mode": "numeric", "open": "[", "close": "]", "sep": ", ", "evidence": ["[numbers]"]},
            "refs": [{"id": "r1", "key": "a", "label": "1"}, {"id": "r2", "key": "b", "label": "2"}],
        }
        root = etree.fromstring(
            '<article><body><p>[<xref ref-type="bibr" rid="r1">1</xref>, <xref ref-type="bibr" rid="r2">2</xref>]</p></body>'
            '<back><ref-list><ref id="r1"><label>1</label></ref><ref id="r2"><label>2</label></ref></ref-list></back></article>'
        )
        pdf = "Body text.\nReferences\n[1] First.\n[2] Second.\n" + "word " * 80
        res = check_cite_style(refs_data, root, pdf)
        self.assertTrue(res["ok"], res["detail"])

    def test_no_pdf_passes_with_not_compared_note(self):
        refs_data = {
            "cite_style": {"mode": "authoryear", "open": "(", "close": ")", "sep": "; ", "evidence": ["natbib"]},
            "refs": [{"id": "r1", "key": "a", "label": "Cho et al., 2014"}],
        }
        root = etree.fromstring(
            '<article><body><p>(<xref ref-type="bibr" rid="r1">Cho et al., 2014</xref>)</p></body>'
            '<back><ref-list><ref id="r1"><label>Cho et al., 2014</label></ref></ref-list></back></article>'
        )
        res = check_cite_style(refs_data, root, None)
        self.assertTrue(res["ok"])
        self.assertIn("not compared against PDF", res["detail"])

    def test_structured_refs_with_authoryear_fails_loud(self):
        refs_data = {
            "cite_style": {"mode": "authoryear", "open": "(", "close": ")", "sep": "; "},
            "refs": [{"id": "r1", "key": "a", "label": "1", "element": {"publication_type": "journal"}}],
        }
        root = etree.fromstring(
            '<article><body><p>(<xref ref-type="bibr" rid="r1">1</xref>)</p></body>'
            '<back><ref-list><ref id="r1"><label>1</label></ref></ref-list></back></article>'
        )
        res = check_cite_style(refs_data, root, None)
        self.assertFalse(res["ok"])
        self.assertTrue(any("structured references" in p for p in res["data"]["problems"]))


    def test_numeric_citeauthor_author_form_ok(self):
        """1705.07874v2: \\citeauthor in numeric mode prints author_label, not a digit."""
        refs_data = {
            "cite_style": {"mode": "numeric", "open": "[", "close": "]", "sep": ", ",
                           "evidence": ["nips_2017.sty: natbib loaded"]},
            "refs": [
                {"id": "r8", "key": "shrikumar2016not", "label": "8", "num": 8,
                 "author_label": "Shrikumar et al.",
                 "full_author_label": "Shrikumar, Greenside, Shcherbina, and Kundaje"},
                {"id": "r1", "key": "other", "label": "1", "num": 1,
                 "author_label": "Other", "full_author_label": "Other"},
            ],
        }
        root = etree.fromstring(
            '<article><body><p>As shown by '
            '<xref ref-type="bibr" rid="r8">Shrikumar et al.</xref> and '
            '[<xref ref-type="bibr" rid="r1">1</xref>]</p></body>'
            '<back><ref-list>'
            '<ref id="r8"><label>8</label></ref>'
            '<ref id="r1"><label>1</label></ref>'
            '</ref-list></back></article>'
        )
        res = check_cite_style(refs_data, root, None)
        self.assertTrue(res["ok"], res["detail"])

    def test_numeric_non_author_text_still_fails(self):
        refs_data = {
            "cite_style": {"mode": "numeric", "open": "[", "close": "]", "sep": ", ",
                           "evidence": ["numbers"]},
            "refs": [{"id": "r1", "key": "a", "label": "1", "num": 1,
                      "author_label": "Bastien et al.", "full_author_label": "Bastien et al."}],
        }
        root = etree.fromstring(
            '<article><body><p>[<xref ref-type="bibr" rid="r1">Bastien et al., 2012</xref>]</p></body>'
            '<back><ref-list><ref id="r1"><label>1</label></ref></ref-list></back></article>'
        )
        res = check_cite_style(refs_data, root, None)
        self.assertFalse(res["ok"])


if __name__ == "__main__":
    unittest.main()
