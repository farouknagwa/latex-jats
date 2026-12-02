"""Every XML a stage writes is indented for people, and indenting never changes text.

Run from scripts/:  python3 -B -m pytest tests/test_xml_pretty.py -q
"""

from __future__ import annotations

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lxml import etree  # noqa: E402

from src.xmlpretty import _WRAP_CLOSE, _WRAP_OPEN, indent, pretty_fragment  # noqa: E402

SAMPLE = (
    '<body><sec id="s1"><label>1</label><title>Intro <italic>to</italic> GANs</title>'
    '<p>We train <inline-formula id="i1"><alternatives><tex-math><![CDATA[p_g < 1]]></tex-math>'
    '<mml:math xmlns:mml="http://www.w3.org/1998/Math/MathML"><mml:mi>p</mml:mi><mml:mo>&lt;</mml:mo>'
    '<mml:mn>1</mml:mn></mml:math></alternatives></inline-formula> and see '
    '<xref ref-type="bibr" rid="r1">[1]</xref>.<disp-formula id="e1"><label>(1)</label>'
    '<alternatives><tex-math>x</tex-math><mml:math><mml:mi>x</mml:mi></mml:math></alternatives>'
    '</disp-formula> Then more.</p>'
    '<fig id="f1"><label>Figure 1</label><caption><p>A <bold>plot</bold>.</p></caption>'
    '<graphic xlink:href="a.png"/></fig>'
    '<preformat>  keep\n   this </preformat>'
    '<table-wrap><table><tbody><tr><td>a</td><td></td></tr></tbody></table></table-wrap>'
    '</sec></body>'
)


def _tree(fragment: str):
    return etree.fromstring(_WRAP_OPEN + fragment + _WRAP_CLOSE, etree.XMLParser(strip_cdata=False))


def _strip_ws(el) -> None:
    """Drop whitespace-only text/tails (what indenting may add), keep everything else."""
    for e in el.iter():
        if e.text is not None and not e.text.strip() and len(e):
            e.text = None
        if e.tail is not None and not e.tail.strip():
            e.tail = None


class PrettyFragmentTest(unittest.TestCase):
    def test_indented_multiline(self):
        out = pretty_fragment(SAMPLE)
        self.assertGreater(out.count("\n"), 10)
        self.assertIn("\n  <sec", out)
        self.assertIn("\n    <title>", out)

    def test_text_unchanged(self):
        out = pretty_fragment(SAMPLE)
        before, after = _tree(SAMPLE), _tree(out)
        # mixed-content elements keep their own text and their children's tails byte for byte
        # (only blocks inside them, e.g. <disp-formula> in a <p>, are indented inside)
        for tag in ("title", "p", "preformat", "tex-math", "xref", "label", "td", "italic", "bold"):
            own = lambda t: [(e.text, [c.tail for c in e]) for e in t.iter(tag)]  # noqa: E731
            self.assertEqual(own(before), own(after), tag)
        self.assertIn("<preformat>  keep\n   this </preformat>", out)
        for e in after.iter("{http://www.w3.org/1998/Math/MathML}*"):
            self.assertFalse((e.text or "").startswith("\n"), "MathML is not indented")
        _strip_ws(before)
        _strip_ws(after)
        self.assertEqual(etree.tostring(before, method="c14n"), etree.tostring(after, method="c14n"))

    def test_cdata_and_undeclared_prefixes_kept(self):
        out = pretty_fragment(SAMPLE)
        self.assertIn("<![CDATA[p_g < 1]]>", out)
        self.assertIn('xlink:href="a.png"', out)
        self.assertNotIn("xmlns:xlink", out)  # the wrapper's declarations do not leak
        self.assertEqual(out.count("xmlns:mml"), SAMPLE.count("xmlns:mml"))

    def test_idempotent_and_safe(self):
        once = pretty_fragment(SAMPLE)
        self.assertEqual(pretty_fragment(once), once)
        self.assertEqual(pretty_fragment("<body><p>broken"), "<body><p>broken")

    def test_article_indent_same_text(self):
        root = etree.fromstring(f'<article xmlns:xlink="http://www.w3.org/1999/xlink" xmlns:mml="http://www.w3.org/1998/Math/MathML">{SAMPLE}</article>'.encode())
        text = "".join(root.itertext())
        indent(root)
        self.assertGreater(etree.tostring(root, encoding="unicode").count("\n"), 10)
        self.assertEqual(re.sub(r"\s+", "", "".join(root.itertext())), re.sub(r"\s+", "", text))
        p = root.find(".//p")
        self.assertEqual(p.text, "We train ")  # no whitespace injected into mixed content


if __name__ == "__main__":
    unittest.main()


class MixedContentModel(unittest.TestCase):
    """A mixed element (JATS #PCDATA) is never indented, even when it holds only elements:
    a newline between <bold> and <sub> is a visible space (2106.09685v2: "90.6 ±.2")."""

    def test_cell_and_paragraph_of_only_elements_stay_on_one_line(self):
        for xml in ('<table><tbody><tr><td><bold>90.6</bold><sub>±.2</sub></td></tr></tbody></table>',
                    '<p><italic>x</italic><sup>2</sup></p>',
                    '<title><bold>A</bold><italic>B</italic></title>',
                    '<kwd><italic>a</italic><sub>b</sub></kwd>'):
            out = pretty_fragment(xml)
            inner = re.search(r"<(td|p|title|kwd)>.*?</\1>", out, re.S).group(0)
            self.assertNotIn("\n", inner, out)
            tag = re.match(r"<(td|p|title|kwd)>", inner).group(1)
            text = [next(etree.fromstring(x).iter(tag)).xpath("string()") for x in (out, xml)]
            self.assertEqual(text[0], text[1])

    def test_element_only_containers_still_indented(self):
        out = pretty_fragment('<sec><title>T</title><p>a</p><disp-formula id="d"><label>(1)</label>'
                              '<alternatives><tex-math>x</tex-math></alternatives></disp-formula></sec>')
        self.assertIn("\n  <p>a</p>", out)
        self.assertIn("\n    <label>(1)</label>", out)  # disp-formula keeps its indented insides

    def test_mixed_list_matches_the_dtd(self):
        from src.xmlpretty import MIXED
        vendor = Path(__file__).resolve().parents[1] / "vendor"
        dtds = sorted(vendor.glob("jats-*-1.4-mathml3/dtd/*/JATS-*1-4-mathml3.dtd"))
        if not dtds:
            self.skipTest("JATS DTDs not vendored; run scripts/setup.py")
        names = set()
        for path in dtds:
            names |= {e.name for e in etree.DTD(str(path)).elements() if e.type == "mixed" and not e.prefix}
        self.assertEqual(set(MIXED), names)


class StructuredCitation(unittest.TestCase):
    def test_person_group_in_element_citation_keeps_its_indent(self):
        out = pretty_fragment('<ref-list><ref id="r1"><element-citation><person-group person-group-type="author">'
                              '<name><surname>Bissiri</surname><given-names>Pier</given-names></name>'
                              '<name><surname>Holmes</surname><given-names>Chris</given-names></name></person-group>'
                              '<year>2016</year></element-citation></ref></ref-list>')
        self.assertIn("<person-group person-group-type=\"author\">\n", out)
        self.assertIn("<surname>Bissiri</surname>\n", out)

    def test_person_group_in_mixed_citation_untouched(self):
        xml = ('<ref-list><ref id="r1"><mixed-citation><person-group><string-name>A</string-name>'
               '<string-name>B</string-name></person-group></mixed-citation></ref></ref-list>')
        self.assertIn("<person-group><string-name>A</string-name><string-name>B</string-name></person-group>",
                      pretty_fragment(xml))
