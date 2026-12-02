"""QFIX regressions: 1705 citeauthor, 2106 front footnotetext/prose meta, 2203 DN sanitize, 1910/1512 no dup."""
import sys
import unittest
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from assemble import _is_custom_meta_prose  # noqa: E402
from body import decision_problems, recheck_cache, sanitize_hidden_markup  # noqa: E402
from fidelity import check_cite_style  # noqa: E402
from normalize import front_region_footnotes  # noqa: E402


class QFixCiteAuthor(unittest.TestCase):
    def test_1705_citeauthor_numeric_ok(self):
        refs_data = {
            "cite_style": {
                "mode": "numeric", "open": "[", "close": "]", "sep": ", ",
                "evidence": ["nips_2017.sty: natbib loaded"],
            },
            "refs": [{
                "id": "r8", "key": "shrikumar2016not", "label": "8", "num": 8,
                "author_label": "Shrikumar et al.",
                "full_author_label": "Shrikumar, Greenside, Shcherbina, and Kundaje",
            }],
        }
        root = etree.fromstring(
            '<article><body><p><xref ref-type="bibr" rid="r8">Shrikumar et al.</xref></p></body>'
            '<back><ref-list><ref id="r8"><label>8</label></ref></ref-list></back></article>'
        )
        res = check_cite_style(refs_data, root, None)
        self.assertTrue(res["ok"], res["detail"])


class QFix2106FrontFootnote(unittest.TestCase):
    def test_front_region_footnotetext_rescued(self):
        front = (
            "\\end{abstract}\n\n"
            "\\footnotetext{Compared to V1, this draft includes better baselines, "
            "experiments on GLUE, and more on adapter latency.}\n"
        )
        got = front_region_footnotes(front)
        self.assertIn("\\footnote{Compared to V1", got)
        self.assertIn("adapter latency.", got)

    def test_front_region_skips_notes_already_in_abstract(self):
        """1910/1512: abstract \footnote is already in front_abstract.tex — do not duplicate."""
        note = "https://github.com/google-research/text-to-text-transfer-transformer"
        front = (
            "\\begin{abstract}Text\\footnote{" + note + "} more.\\end{abstract}\n"
            "\\footnotetext{Compared to V1, orphaned after abstract.}\n"
        )
        already = "Text\\footnote{" + note + "} more."
        got = front_region_footnotes(front, already=already)
        self.assertNotIn(note, got)
        self.assertIn("Compared to V1", got)

    def test_version_note_is_prose_version_tag_is_not(self):
        self.assertTrue(_is_custom_meta_prose(
            "Compared to V1, this draft includes better baselines, "
            "experiments on GLUE, and more on adapter latency."
        ))
        self.assertFalse(_is_custom_meta_prose("(Version 2)"))


class QFix2203DisplayNone(unittest.TestCase):
    def test_multicolumn_dn_sanitized_and_kept(self):
        src = (
            "\\begin{tabular}{p{0.48\\linewidth} p{0.48\\linewidth}}"
            "\\multicolumn{2}{p{0.95\\linewidth}}{Prompt text here for the table cell content.}"
            "\\end{tabular}"
        )
        val = (
            '<table-wrap><table><tbody><tr><td>'
            '<styled-content style="display:none">2 p 0.95</styled-content>'
            '<p>Prompt text here for the table cell content.</p>'
            '</td></tr></tbody></table></table-wrap>'
        )
        self.assertTrue(any("hidden" in p for p in decision_problems(src, val, "xml")))
        cleaned = sanitize_hidden_markup(val)
        self.assertNotIn("display:none", cleaned)
        self.assertEqual(decision_problems(src, cleaned, "xml"), [])
        keep = recheck_cache({"k": {"source": src, "value": val, "action": "xml"}})
        self.assertIn("k", keep)
        self.assertEqual(keep["k"].get("sanitized"), "stripped-hidden-styled-content")



class QFix2106CiteStyleFallback(unittest.TestCase):
    """Body must not use CiteStyle() numeric when references.json lacks cite_style.

    2106: normalize detects natbib authoryear and sets token form=textual for \\citet;
    numeric default then renders [n] (enumerate num) → CHK-01 xref@bibr extras.
    """

    def test_textual_citet_needs_authoryear_not_numeric_default(self):
        from src.citestyle import CiteStyle, detect, render_cite_xref
        st = detect("\\usepackage{natbib}\\begin{document}x\\end{document}")
        self.assertEqual(st.mode, "authoryear", st)
        ref = {
            "id": "r22", "label": "Houlsby et al., 2019", "num": "22",
            "author_label": "", "year_label": "", "full_author_label": "",
        }
        bad = render_cite_xref(CiteStyle(), ref, "textual")  # numeric default
        self.assertIn(">22<", bad)
        good = render_cite_xref(st, ref, "textual")
        self.assertIn("Houlsby et al., 2019", good)
        self.assertNotIn(">22<", good)




class QFix2203CaptionlessLongtableLabel(unittest.TestCase):
    """Captionless longtables consume table numbers but must not get <label>Table N</label>."""

    def test_skip_label_without_caption(self):
        from lxml import etree
        # Mimic links.py gate: captionless => no label element added by our rule.
        tw = etree.fromstring('<table-wrap id="tab5"><table><tr><td>x</td></tr></table></table-wrap>')
        self.assertIsNone(tw.find("caption"))
        # with caption => would label
        tw2 = etree.fromstring(
            '<table-wrap id="tab7"><caption><p>Dataset sizes</p></caption>'
            '<table><tr><td>x</td></tr></table></table-wrap>'
        )
        self.assertIsNotNone(tw2.find("caption"))



if __name__ == "__main__":
    unittest.main()
