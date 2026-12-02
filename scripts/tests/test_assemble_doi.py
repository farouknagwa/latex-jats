import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import assemble


class DoiValidation(unittest.TestCase):
    def test_is_doi(self):
        self.assertTrue(assemble.is_doi("10.1103/PhysRevD.82.074021"))
        for bad in ("", "doi:10.1/x", "10.12/x", "arXiv:1005.3002", "10.1000/a b"):
            self.assertFalse(assemble.is_doi(bad), bad)


class PrintedDate(unittest.TestCase):
    def test_printed_wording_kept(self):
        x = assemble.date_xml({"date_iso": "2018-07-30", "date_text": "30 July 2018"})
        self.assertIn("30 July 2018", x)
        self.assertIn("<month>07</month>", x)

    def test_text_only(self):
        self.assertIn("Spring 2010", assemble.date_xml({"date_text": "Spring 2010"}))
        self.assertEqual(assemble.date_xml({}), "")

    def test_raw_today_is_not_emitted(self):
        """\\today must not leak into XML and must not become the clock date."""
        self.assertEqual(assemble.date_xml({"date_text": r"\today"}), "")
        self.assertEqual(assemble.date_xml({"date_text": r"Date: \today", "date_iso": ""}), "")
        x = assemble.date_xml({"date_iso": "2026-10-27", "date_text": "October 27, 2026"})
        self.assertIn("October 27, 2026", x)
        self.assertNotIn(r"\today", x)


class TitleFontAndToday(unittest.TestCase):
    def test_strip_wrapping_font(self):
        from src.frontclean import strip_wrapping_font
        self.assertEqual(
            strip_wrapping_font(r"{\bf Fast Calibration \\ via Reweighting}\footnote{\today}"),
            r"Fast Calibration \\ via Reweighting\footnote{\today}",
        )
        self.assertEqual(strip_wrapping_font(r"\textbf{A Title}"), "A Title")
        self.assertEqual(
            strip_wrapping_font(r"Neural Machine Translation \\\\\n by Jointly Learning"),
            r"Neural Machine Translation \\\\\n by Jointly Learning",
        )
        self.assertEqual(strip_wrapping_font(r"The \textbf{Fast} Method"), r"The \textbf{Fast} Method")

    def test_replace_today_never_uses_clock(self):
        from src.frontclean import replace_today
        self.assertEqual(replace_today(r"\footnote{\today}", "October 27, 2026"),
                         r"\footnote{October 27, 2026}")
        self.assertEqual(replace_today(r"\footnote{\today}", ""), "")
        self.assertNotIn("2026-11-03", replace_today(r"\today", ""))

    def test_printed_date_from_2610_pdf(self):
        from src.common import INPUT_DIR
        from src.frontclean import printed_date_from_pdf
        pdf = INPUT_DIR / "2610.35187v1.pdf"
        if not pdf.is_file():
            self.skipTest("2610.35187v1.pdf not in data/input")
        text, iso = printed_date_from_pdf("2610.35187v1")
        self.assertEqual(text, "October 27, 2026")
        self.assertEqual(iso, "2026-10-27")


class PublishedDoiRelatedArticle(unittest.TestCase):
    def test_related_article_has_id_and_pmc_type(self):
        import re
        src = (Path(__file__).resolve().parents[1] / "assemble.py").read_text()
        tags = re.findall(r"<related-article [^>]*>", src)
        self.assertTrue(tags)
        for t in tags:
            self.assertIn("id=", t)
            self.assertRegex(t, r'related-article-type=\\"(published-article|preprint)\\"')

    def test_preprint_status_with_published_article(self):
        src = (Path(__file__).resolve().parents[1] / "assemble.py").read_text()
        self.assertIn('article-version-type=\\"status\\">preprint</article-version>', src)


class LiftDisplays(unittest.TestCase):
    def test_disp_formula_moved_out_of_italic(self):
        from lxml import etree
        root = etree.fromstring("<p>x <italic>a <bold>b<disp-formula id='d'/>c</bold> e</italic> f</p>")
        assemble.pmc_tidy(root)
        out = etree.tostring(root, encoding="unicode")
        self.assertEqual(root.find("disp-formula").getparent().tag, "p")
        self.assertEqual("".join(root.itertext()), "x a bc e f")
        self.assertNotIn("<italic/>", out)
