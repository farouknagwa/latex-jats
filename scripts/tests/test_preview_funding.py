"""Funding block in the preview renderer (S3)."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from lxml import etree, html as lhtml

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from src.jats_html import render  # noqa: E402

OUTPUT = ROOT / "data" / "output"
# S0 nav counts (S2/S3 must not add a Funding entry). 1406: 17→15 when Fig. 1–2
# became fig-groups (one nav item each; panels are not extra entries).
S0_NAV = {"1406.2661v1": 15, "1409.0473v7": 37, "2610.35187v1": 23,
          "2610.35037v1": 6, "2106.09685v2": 66, "1801.00862v3": 24}


def parse(xml: str):
    return etree.fromstring(xml.encode("utf-8"), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True))


def wrap_meta(inner: str, extra_body: str = "") -> str:
    return (
        "<article><front><article-meta>"
        "<title-group><article-title>T</article-title></title-group>"
        f"{inner}"
        "</article-meta></front>"
        f"<body><sec id='sec1'><title>Intro</title><p>x</p></sec>{extra_body}</body></article>"
    )


class FundingFixtureTest(unittest.TestCase):
    def test_two_awards_and_statement(self):
        root = parse(wrap_meta("""
        <funding-group>
          <award-group id="award1"><funding-source>Alpha Fund</funding-source></award-group>
          <award-group id="award2">
            <funding-source>Beta Council</funding-source>
            <award-id>AA-1</award-id>
            <award-id>BB-2</award-id>
            <principal-award-recipient>Jane Roe</principal-award-recipient>
          </award-group>
          <funding-statement>Thanks to <ext-link xmlns:xlink="http://www.w3.org/1999/xlink"
            xlink:href="https://example.org/grant">the grant page</ext-link>.</funding-statement>
        </funding-group>
        """))
        result = render(root, {})
        html = result.html
        self.assertIn("<h2>Funding</h2>", html)
        i_h = html.index("Funding")
        i_a = html.index("Alpha Fund")
        i_b = html.index("Beta Council")
        i_id1 = html.index("AA-1")
        i_id2 = html.index("BB-2")
        i_st = html.index("Thanks to")
        self.assertLess(i_h, i_a)
        self.assertLess(i_a, i_b)
        self.assertLess(i_b, i_id1)
        self.assertLess(i_id1, i_id2)
        self.assertLess(i_id2, i_st)
        self.assertIn("Award AA-1, BB-2", html)
        self.assertIn("Jane Roe", html)
        self.assertIn("the grant page", html)
        unknown = result.blocks.get("_unknown") or []
        self.assertNotIn("award-group", unknown)
        self.assertNotIn("funding-statement", unknown)
        self.assertNotIn("funding-source", unknown)
        doc = lhtml.fromstring(html)
        box = doc.get_element_by_id("ljfunding", None)
        self.assertIsNotNone(box)
        self.assertNotIn("ljfunding", {n["id"] for n in result.nav})
        self.assertTrue(all(n["kind"] in ("sec", "fig", "table") for n in result.nav))

    def test_institution_wrap_hides_institution_id(self):
        root = parse(wrap_meta("""
        <funding-group>
          <award-group>
            <funding-source>
              <institution-wrap>
                <institution>Visible Org</institution>
                <institution-id>XYZ-HIDDEN</institution-id>
              </institution-wrap>
            </funding-source>
          </award-group>
        </funding-group>
        """))
        html = render(root, {}).html
        self.assertIn("Visible Org", html)
        self.assertNotIn("XYZ-HIDDEN", html)

    def test_id_unique_against_xml(self):
        root = parse(wrap_meta(
            "<funding-group><award-group><funding-source>Z</funding-source></award-group></funding-group>",
            extra_body="<sec id='ljfunding'><title>Clash</title><p>y</p></sec>",
        ))
        result = render(root, {})
        xml_ids = {e.get("id") for e in root.iter() if isinstance(e.tag, str) and e.get("id")}
        doc = lhtml.fromstring(result.html)
        box = doc.get_element_by_id("ljfunding-1", None)
        self.assertIsNotNone(box)
        self.assertIn("ljfunding", xml_ids)
        self.assertNotIn("ljfunding-1", xml_ids)

    def test_unknown_child_keeps_fallback(self):
        root = parse(wrap_meta("""
        <funding-group>
          <award-group><funding-source>KeepMe</funding-source></award-group>
          <weird-child>secret leftover</weird-child>
          <funding-statement>Still here</funding-statement>
        </funding-group>
        """))
        result = render(root, {})
        self.assertIn("weird-child", result.blocks.get("_unknown") or [])
        self.assertIn("secret leftover", result.html)
        self.assertIn("KeepMe", result.html)
        self.assertIn("Still here", result.html)
        self.assertNotIn("award-group", result.blocks.get("_unknown") or [])
        self.assertNotIn("funding-statement", result.blocks.get("_unknown") or [])

    def test_open_access_and_principal_investigator_fallback(self):
        root = parse(wrap_meta("""
        <funding-group>
          <open-access>OA notice text</open-access>
          <award-group>
            <funding-source>Gamma</funding-source>
            <award-id>G-9</award-id>
            <principal-investigator>Pat Lee</principal-investigator>
          </award-group>
          <funding-statement>Statement kept</funding-statement>
        </funding-group>
        """))
        result = render(root, {})
        unknown = result.blocks.get("_unknown") or []
        self.assertIn("open-access", unknown)
        self.assertIn("principal-investigator", unknown)
        self.assertIn("OA notice text", result.html)
        self.assertIn("Pat Lee", result.html)
        self.assertIn("Gamma", result.html)
        self.assertIn("G-9", result.html)
        self.assertIn("Statement kept", result.html)
        self.assertNotIn("award-group", unknown)
        self.assertNotIn("funding-statement", unknown)


class FundingCorpusTest(unittest.TestCase):
    def test_sample_papers(self):
        for pid, want_nav in S0_NAV.items():
            with self.subTest(pid=pid):
                xml_path = OUTPUT / pid / f"{pid}.xml"
                if not xml_path.is_file():
                    self.skipTest(f"no data/output/{pid}")
                root = etree.parse(str(xml_path), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot()
                result = render(root, {})
                xml_award_ids = [" ".join("".join(a.itertext()).split()) for a in root.iter("award-id")]
                xml_stmts = [" ".join("".join(s.itertext()).split()) for s in root.iter("funding-statement")]
                for t in xml_award_ids:
                    if t:
                        self.assertIn(t, result.html, t)
                for t in xml_stmts:
                    if t:
                        self.assertIn(t, result.html, t[:80])
                unknown = result.blocks.get("_unknown") or []
                self.assertNotIn("award-group", unknown)
                self.assertNotIn("funding-statement", unknown)
                self.assertEqual(len(result.nav), want_nav)
                self.assertTrue(all(n["kind"] in ("sec", "fig", "table") for n in result.nav))
                self.assertNotIn("Funding", [n.get("title") for n in result.nav])
                xml_ids = {e.get("id") for e in root.iter() if isinstance(e.tag, str) and e.get("id")}
                doc = lhtml.fromstring(result.html)
                box = None
                for cand in ("ljfunding", "ljfunding-1", "ljfunding-2"):
                    try:
                        box = doc.get_element_by_id(cand)
                        break
                    except KeyError:
                        continue
                if xml_award_ids or xml_stmts:
                    self.assertIsNotNone(box, "funding block missing")
                    self.assertNotIn(box.get("id"), xml_ids)
                else:
                    # a paper that states no funding has no funding block
                    self.assertIsNone(box, "funding block shown for a paper with no funding")


if __name__ == "__main__":
    unittest.main()
