"""13_fidelity check "pdf_labels": XML table/figure labels vs the arXiv PDF's caption lines.
Regression (2005.14165v4): the SuperGLUE table was duplicated, so the XML ran to Table 3.13
while the PDF stops at Table 3.12. The check must fail only on such a confirmed mismatch and
leave everything ambiguous as an informational note (it must never stop a good paper)."""
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lxml import etree  # noqa: E402
from src import pdf_labels as pl  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
FILLER = ("Body text of the paper with enough words to be compared at all. " * 60) + "\n"


def jats(*floats):
    """floats: (tag, label, caption) -> a parsed JATS article root."""
    body = "".join(f"<{t} id='x{i}'><label>{l}</label><caption><p>{c}</p></caption></{t}>"
                   for i, (t, l, c) in enumerate(floats))
    return etree.fromstring(f"<article><body><sec>{body}</sec></body></article>")


def pdf(*lines):
    return FILLER + "\n".join(lines) + "\n" + FILLER


CAP = {n: f"Results of experiment number {n} on the benchmark suite with all models" for n in range(1, 9)}


def run(root, text):
    return pl.compare(text, pl.xml_labels(root), pl.xml_floats(root))


class Helpers(unittest.TestCase):
    def test_series(self):
        self.assertEqual(pl.series("3.12"), ("3.", 12))
        self.assertEqual(pl.series("G.4"), ("G.", 4))
        self.assertEqual(pl.series("5"), ("", 5))
        self.assertEqual(pl.series("IV")[1], 4)

    def test_caption_lines(self):
        c = pl.pdf_captions("Table 1: a\nTABLE II. b\nFigure 3.2: c\nFig. 4. d\nsee Table 9 in the text\n")
        self.assertEqual(dict(c["table"]), {"1": 1, "II": 1})
        self.assertEqual(dict(c["fig"]), {"3.2": 1, "4": 1})

    def test_short_caption_has_no_key(self):
        self.assertEqual(pl.caption_key("Results."), "")


class Compare(unittest.TestCase):
    def test_consistent_passes(self):
        root = jats(*[("table-wrap", f"Table {n}", CAP[n]) for n in (1, 2, 3)], ("fig", "Figure 1", "A plot of things"))
        r = run(root, pdf(*[f"Table {n}: {CAP[n]}" for n in (1, 2, 3)], "Figure 1: A plot of things"))
        self.assertTrue(r["ok"]) ; self.assertEqual(r["confirmed"], [])

    def test_duplicated_float_is_confirmed(self):
        # XML repeats Table 2's float, so the old Table 3 becomes Table 4: PDF captions 1-3 once each
        root = jats(("table-wrap", "Table 1", CAP[1]), ("table-wrap", "Table 2", CAP[2]),
                    ("table-wrap", "Table 3", CAP[2]), ("table-wrap", "Table 4", CAP[3]))
        r = run(root, pdf(*[f"Table {n}: {CAP[n]}" for n in (1, 2, 3)]))
        self.assertFalse(r["ok"])
        self.assertEqual(len(r["confirmed"]), 1)
        self.assertIn("Table 4", r["confirmed"][0])

    def test_extra_label_without_duplicate_is_only_noted(self):
        # the XML numbering runs ahead of the PDF's, but no caption can tell which float moved
        root = jats(("table-wrap", "Table 1", ""), ("table-wrap", "Table 2", CAP[1]), ("table-wrap", "Table 3", CAP[2]))
        r = run(root, pdf("Table 1: (caption lost by pdftotext)", "Table 2: (also lost)"))
        self.assertTrue(r["ok"])
        self.assertTrue(any("Table 3" in n for n in r["notes"]))

    def test_shifted_label_is_confirmed(self):
        # 1406.2661 / 1512.03385 before the fix: an uncaptioned tabular took Table 1, so the PDF's
        # Table 1 caption sits on the XML's Table 2
        root = jats(("table-wrap", "Table 1", ""), ("table-wrap", "Table 2", CAP[1]), ("table-wrap", "Table 3", CAP[2]))
        r = run(root, pdf(f"Table 1: {CAP[1]}", f"Table 2: {CAP[2]}"))
        self.assertFalse(r["ok"])
        self.assertTrue(any("Table 2 carries the caption" in c and "prints as 1" in c for c in r["confirmed"]))

    def test_shift_in_one_series_while_another_is_inconsistent(self):
        # 2005.14165 H.*: the plain figure series has PDF noise, the H series is clean
        root = jats(("fig", "Figure 1", CAP[1]), ("fig", "Figure H.1", CAP[2]), ("fig", "Figure H.2", CAP[4]))
        r = run(root, pdf(f"Figure 1: {CAP[1]}", "Figure 1: noise", f"Figure H.1: {CAP[2]}",
                          f"Figure H.2: {CAP[3]}", f"Figure H.3: {CAP[4]}"))
        self.assertFalse(r["ok"])
        self.assertIn("Figure H.2 carries the caption", r["confirmed"][0])

    def test_repeated_or_short_caption_never_confirms_a_shift(self):
        same = "Same caption used for two different result tables here"
        root = jats(("table-wrap", "Table 1", same), ("table-wrap", "Table 2", same), ("table-wrap", "Table 3", "Short one"))
        r = run(root, pdf(f"Table 1: {same}", f"Table 2: {same}", "Table 3: Short one"))
        self.assertTrue(r["ok"])

    def test_correct_labels_pass_with_captions_wrapped(self):
        root = jats(*[("table-wrap", f"Table {n}", CAP[n]) for n in (1, 2)])
        r = run(root, pdf("Table 1:", CAP[1], "Table 2: Results of", "experiment number 2 on the benchmark"))
        self.assertTrue(r["ok"])

    def test_extra_label_printed_in_a_range_is_only_noted(self):
        root = jats(("table-wrap", "Table 1", CAP[1]), ("table-wrap", "Table 2", CAP[1]), ("table-wrap", "Table 3", CAP[2]))
        r = run(root, pdf(f"Table 1: {CAP[1]}", f"Table 2: {CAP[2]}", "as shown in Tables 1-3 below"))
        self.assertTrue(r["ok"])

    def test_ambiguous_pdf_numbering_is_only_noted(self):
        root = jats(("table-wrap", "Table 1", CAP[1]), ("table-wrap", "Table 2", CAP[1]), ("table-wrap", "Table 3", CAP[2]))
        # PDF caption 1 twice (e.g. a running header): series inconsistent -> not compared
        r = run(root, pdf(f"Table 1: {CAP[1]}", "Table 1: again", f"Table 2: {CAP[2]}"))
        self.assertTrue(r["ok"])
        self.assertTrue(r["notes"])

    def test_caption_not_shown_by_pdf_text_proves_nothing(self):
        root = jats(("table-wrap", "Table 1", CAP[1]), ("table-wrap", "Table 2", CAP[1]), ("table-wrap", "Table 3", CAP[2]))
        r = run(root, pdf("Table 1: (caption lost by pdftotext)", "Table 2: also lost"))
        self.assertTrue(r["ok"])

    def test_same_label_twice_same_caption_is_confirmed(self):
        root = jats(("table-wrap", "Table 1", CAP[1]), ("table-wrap", "Table 1", CAP[1]), ("table-wrap", "Table 2", CAP[2]))
        r = run(root, pdf(f"Table 1: {CAP[1]}", f"Table 2: {CAP[2]}"))
        self.assertFalse(r["ok"])

    def test_continued_float_same_label_is_only_noted(self):
        root = jats(("table-wrap", "Table 1", CAP[1]), ("table-wrap", "Table 1", "Continued from the previous page of results here"),
                    ("table-wrap", "Table 2", CAP[2]))
        r = run(root, pdf(f"Table 1: {CAP[1]}", "Table 1 (continued)", f"Table 2: {CAP[2]}"))
        self.assertTrue(r["ok"])

    def test_roman_numbering(self):
        root = jats(*[("table-wrap", f"Table {r}", CAP[n]) for n, r in ((1, "I"), (2, "II"), (3, "III"))])
        r = run(root, pdf(*[f"TABLE {r}. {CAP[n]}" for n, r in ((1, "I"), (2, "II"), (3, "III"))]))
        self.assertTrue(r["ok"]) ; self.assertEqual(r["notes"], [])

    def test_appendix_series_without_pdf_captions_not_compared(self):
        root = jats(("table-wrap", "Table 1", CAP[1]), ("table-wrap", "Table G.1", CAP[2]), ("table-wrap", "Table G.2", CAP[2]))
        r = run(root, pdf(f"Table 1: {CAP[1]}", f"Figure G.1: {CAP[2]}"))
        self.assertTrue(r["ok"])

    def test_short_text_not_compared(self):
        root = jats(("table-wrap", "Table 1", CAP[1]), ("table-wrap", "Table 2", CAP[1]))
        r = run(root, "Table 1: x")
        self.assertTrue(r["ok"]) ; self.assertIn("too short", r["notes"][0])

    def test_subfigures_not_counted(self):
        root = etree.fromstring("<article><body><fig-group id='g'><label>Figure 1</label><caption><p>c</p></caption>"
                                "<fig id='a'><label>(a)</label></fig><fig id='b'><label>(b)</label></fig></fig-group></body></article>")
        self.assertEqual(pl.xml_labels(root)["fig"], ["1"])

    def test_pdf_gap_passes_when_xml_matches_and_fails_when_shifted(self):
        # PDF jumps Table 1, Table 2, Table 4
        pdf_txt = pdf(f"Table 1: {CAP[1]}", f"Table 2: {CAP[2]}", f"Table 4: {CAP[4]}")
        good_xml = jats(("table-wrap", "Table 1", CAP[1]), ("table-wrap", "Table 2", CAP[2]), ("table-wrap", "Table 4", CAP[4]))
        self.assertTrue(run(good_xml, pdf_txt)["ok"])
        self.assertEqual(run(good_xml, pdf_txt)["notes"], [])
        bad_xml = jats(("table-wrap", "Table 1", CAP[1]), ("table-wrap", "Table 2", CAP[2]), ("table-wrap", "Table 3", CAP[4]))
        res = run(bad_xml, pdf_txt)
        self.assertFalse(res["ok"])
        self.assertTrue(any("3 carries the caption" in c for c in res["confirmed"]))


class Evidence2005(unittest.TestCase):
    """The real case: the defective 2005.14165v4 XML (floats fixture) must be flagged at Table 3.13."""
    FIX = Path(__file__).resolve().parent / "fixtures" / "pdf_labels_2005"
    OLD = FIX / "2005.14165v4.floats.xml"
    TXT = FIX / "2005.14165v4.pdftotext.txt"

    def parse(self, p):
        return etree.parse(str(p), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot()

    def test_old_defective_xml_is_flagged(self):
        r = run(self.parse(self.OLD), self.TXT.read_text(encoding="utf-8"))
        self.assertFalse(r["ok"])
        dup = [c for c in r["confirmed"] if "repeats one float" in c]
        self.assertEqual(len(dup), 1)
        self.assertIn("Table 3.13", dup[0])
        self.assertIn("Table 3.8, Table 3.9", dup[0])
        # the stricter shift check sees the same defect from the captions after the duplicate
        self.assertTrue(all("the XML numbering is shifted" in c for c in r["confirmed"] if c not in dup))


@unittest.skipUnless(shutil.which("pdftotext"), "pdftotext not installed")
class PresentPapersPdfLabels(unittest.TestCase):
    def test_pdf_labels_ok_on_every_output_paper(self):
        out = ROOT / "data" / "output"
        if not out.is_dir():
            self.skipTest("no data/output")
        n = 0
        for d in sorted(out.iterdir()):
            xml = d / f"{d.name}.xml"
            pdf = ROOT / "data" / "input" / f"{d.name}.pdf"
            if not (d.is_dir() and xml.is_file() and pdf.is_file()):
                continue
            text = subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True).stdout
            root = etree.parse(str(xml), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot()
            self.assertTrue(run(root, text)["ok"], d.name)
            n += 1
        self.assertGreater(n, 0)


if __name__ == "__main__":
    unittest.main()
