"""Preview renderer: <article-version> (front) and <isbn> (reference) have handlers, so the review shows no red."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from lxml import etree

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from src.jats_html import render  # noqa: E402

OUTPUT = ROOT / "data" / "output"


def parse(xml: str):
    return etree.fromstring(xml.encode("utf-8"), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True))


DOC = ('<article><front><article-meta>'
       '<article-version article-version-type="status">preprint</article-version>'
       '<title-group><article-title>T</article-title></title-group></article-meta></front>'
       '<body><p>x</p></body><back><ref-list><ref id="r1"><mixed-citation>A. B. ACM, 2008. ISBN '
       '<isbn>978-1-60558-205-4</isbn>. doi: <pub-id pub-id-type="doi">10.1/x</pub-id>'
       '</mixed-citation></ref></ref-list></back></article>')


class HandlersTest(unittest.TestCase):
    def test_article_version_is_a_meta_line_and_not_unknown(self):
        r = render(parse(DOC), {})
        self.assertNotIn("article-version", r.blocks["_unknown"])
        self.assertIn("Version (status): preprint", r.html)
        self.assertEqual(r.html.count("preprint"), 1)

    def test_isbn_renders_inside_its_reference_and_is_not_unknown(self):
        r = render(parse(DOC), {})
        self.assertNotIn("isbn", r.blocks["_unknown"])
        self.assertIn('ISBN <span class="isbn">978-1-60558-205-4</span>. doi: 10.1/x', r.html)
        self.assertNotIn('class="unknown"', r.html)

    def test_article_version_without_a_type(self):
        r = render(parse(DOC.replace(' article-version-type="status"', "")), {})
        self.assertIn("Version: preprint", r.html)

    def test_live_papers_have_no_unknown_elements(self):
        for pid in ("1801.00862v3", "2106.09685v2"):
            xml = OUTPUT / pid / f"{pid}.xml"
            if not xml.is_file():
                continue
            with self.subTest(pid=pid):
                r = render(etree.parse(str(xml), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot(), {})
                self.assertEqual(r.blocks["_unknown"], [])


if __name__ == "__main__":
    unittest.main()
