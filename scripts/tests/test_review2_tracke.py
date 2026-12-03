"""REVIEW 2 Track E: preview / setup / jats_html (6.2–6.6)."""
from __future__ import annotations

import hashlib
import io
import tempfile
import unittest
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

from lxml import etree

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from setup import unpack_schema_zip  # noqa: E402
from src.jats_html import render, safe_href  # noqa: E402
from src.pdf_prepare import _split_urls  # noqa: E402

XLINK = "http://www.w3.org/1999/xlink"
ROOT = Path(__file__).resolve().parents[2]


def parse(xml: str):
    return etree.fromstring(xml.encode("utf-8"), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True))


class PreviewHtml(unittest.TestCase):
    def test_title_fn_group_kwd_title_and_related_article_are_kept(self):
        xml = f'''<article xmlns:xlink="{XLINK}">
          <front><article-meta>
            <title-group>
              <article-title>T</article-title>
              <fn-group><fn id="tfn1"><p>title note</p></fn></fn-group>
            </title-group>
            <kwd-group><title>MSC</title><kwd>60B20</kwd></kwd-group>
            <related-article related-article-type="published-article"
              xlink:href="https://doi.org/10.1/x">10.1/x</related-article>
          </article-meta></front><body><p>x</p></body></article>'''
        html = render(parse(xml), {}).html
        self.assertIn("title note", html)
        self.assertIn("title-fn-group", html)
        self.assertIn("<b>MSC:</b>", html)
        self.assertIn("related-article", html)
        self.assertIn("https://doi.org/10.1/x", html)

    def test_subfig_does_not_invent_letter_labels(self):
        xml = '''<article><body><fig-group>
          <fig id="fa"><graphic/></fig><fig id="fb"><graphic/></fig>
        </fig-group></body></article>'''
        html = render(parse(xml), {}).html
        self.assertNotIn("(a)", html)
        self.assertNotIn("(b)", html)

    def test_javascript_and_data_are_not_hrefs(self):
        xml = f'''<article xmlns:xlink="{XLINK}"><body>
          <p><ext-link xlink:href="javascript:alert(1)">click</ext-link>
             <ext-link xlink:href="data:text/html,x">data</ext-link>
             <ext-link xlink:href="https://example.org/ok">ok</ext-link></p>
        </body></article>'''
        html = render(parse(xml), {}).html
        self.assertNotIn("javascript:", html)
        self.assertNotIn("data:text/html", html)
        self.assertIn('href="https://example.org/ok"', html)
        self.assertIn("<span class=\"ext\">click</span>", html)

    def test_pre_keeps_blank_lines(self):
        xml = "<article><body><preformat>a\n\nb</preformat><p>x\n\ny</p></body></article>"
        html = render(parse(xml), {}).html
        self.assertIn("a\n\nb", html)

    def test_safe_href_rejects_schemes(self):
        self.assertEqual(safe_href("javascript:alert(1)"), "")
        self.assertEqual(safe_href("DATA:text/plain,x"), "")
        self.assertEqual(safe_href("https://x.org"), "https://x.org")
        self.assertEqual(safe_href("#fn1"), "#fn1")


class UrlOrder(unittest.TestCase):
    def test_linkify_does_not_move_url_past_following_markup(self):
        p = etree.fromstring("<p>see https://x.org <italic>here</italic></p>")
        _split_urls(p, "text")
        self.assertEqual(p.text, "see ")
        link = p[0]
        self.assertEqual(link.tag, "ext-link")
        self.assertEqual(link.get(f"{{{XLINK}}}href"), "https://x.org")
        self.assertEqual(p[1].tag, "italic")
        self.assertEqual("".join(p.itertext()), "see https://x.org here")


class LuaEscape(unittest.TestCase):
    def test_tex_escape_replaces_backslash_after_specials(self):
        src = (ROOT / "scripts" / "src" / "pdf_filter.lua").read_text(encoding="utf-8")
        fn = src.split("local function tex_escape", 1)[1].split("\nend", 1)[0]
        i_special = fn.find("%%$&#_{}")
        i_bs = fn.rfind("textbackslash")
        self.assertGreater(i_special, 0)
        self.assertGreater(i_bs, i_special)
        self.assertIn("\\begin{itemize}", src)

    def test_setup_pdf_message_is_not_the_old_flag(self):
        src = (ROOT / "scripts" / "setup.py").read_text(encoding="utf-8")
        self.assertIn("--no-pdf", src)
        self.assertNotIn("preview --pdf", src)


class SchemaZip(unittest.TestCase):
    def test_non_zip_is_failed_not_raised(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            archive = d / "x.zip"
            archive.write_text("not a zip", encoding="utf-8")
            dest = d / "out"
            dest.mkdir()
            buf = io.StringIO()
            with redirect_stdout(buf):
                ok = unpack_schema_zip("dtd", archive, dest)
            self.assertFalse(ok)
            self.assertIn("is not a zip", buf.getvalue())

    def test_checksum_mismatch(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            archive = d / "x.zip"
            dest = d / "out"
            dest.mkdir()
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("a.dtd", "ok")
            buf = io.StringIO()
            with redirect_stdout(buf):
                ok = unpack_schema_zip("dtd", archive, dest, expected_sha="0" * 64)
            self.assertFalse(ok)
            self.assertIn("checksum mismatch", buf.getvalue())

    def test_good_zip_extracts(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            archive = d / "x.zip"
            dest = d / "out"
            dest.mkdir()
            with zipfile.ZipFile(archive, "w") as zf:
                zf.writestr("a.dtd", "ok")
            sha = hashlib.sha256(archive.read_bytes()).hexdigest()
            self.assertTrue(unpack_schema_zip("dtd", archive, dest, expected_sha=sha))
            self.assertEqual((dest / "a.dtd").read_text(encoding="utf-8"), "ok")


if __name__ == "__main__":
    unittest.main()
