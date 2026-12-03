"""Regression (1406.2661 and others): LaTeX leaked into the JATS text.

- cite labels: "Goodfellow \\em et al., 2013c" (a references.json kept from an older run never
  re-read its labels), "Liu et al., 2019{\\natexlab{c}}" (the year half of natbib's label was
  not converted), "VLL{\\etalchar{+}}10", "B{\\"o}hm et~al.";
- reference text: commands pandoc does not know (\\penalty0, \\doi's
  \\begingroup\\urlstyle{rm}\\Url{..}\\endgroup, \\path{..}, \\textendash, an author's
  \\newcommand{\\sll}{\\it});
- front: an author note's \\cref{sec:contributions}, an e-mail's toru\\_kitagawa."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import references  # noqa: E402
from references import clean_segments, natbib_label  # noqa: E402
from src.bibtex import single_word_aliases, strip_tex_residue  # noqa: E402


class Labels(unittest.TestCase):
    def test_font_switches(self):
        self.assertEqual(natbib_label(r"Goodfellow {\em et~al.}(2013c)Goodfellow, Mirza"), "Goodfellow et al., 2013c")
        self.assertEqual(natbib_label(r"Bergstra {\it et al.}(2010)"), "Bergstra et al., 2010")
        self.assertEqual(natbib_label(r"\textit{Smith} \emph{et al.}(2001)"), "Smith et al., 2001")
        self.assertEqual(natbib_label(r"{\bf Jones}(1999)"), "Jones, 1999")

    def test_year_half(self):
        self.assertEqual(natbib_label(r"Liu et~al.(2019{\natexlab{c}})Liu, Ott"), "Liu et al., 2019c")
        self.assertEqual(natbib_label(r"Radford et~al.({\natexlab{b}})"), "Radford et al., b")
        self.assertEqual(natbib_label(r"Allen-Zhu \& Li(2020{\natexlab{a}})"), "Allen-Zhu & Li, 2020a")
        self.assertEqual(natbib_label(r"Anon()"), "Anon")

    def test_accents_and_alpha(self):
        self.assertEqual(natbib_label(r'B{\"o}hm et~al.(2019)'), "Böhm et al., 2019")
        self.assertEqual(natbib_label(r'Hyv\"arinen(2005)'), "Hyvärinen, 2005")
        self.assertEqual(natbib_label(r"VLL{\etalchar{+}}10"), "VLL+10")
        self.assertEqual(natbib_label("RRBS19b"), "RRBS19b")
        self.assertEqual(natbib_label(""), "")


class Residue(unittest.TestCase):
    def test_commands(self):
        f = lambda s, a=None: strip_tex_residue([s], a)[0]  # noqa: E731
        self.assertEqual(f("28\\penalty0 (1), 1997."), "28(1), 1997.")
        self.assertEqual(f("7 \\penalty-100 (Nov)"), "7 (Nov)")
        self.assertEqual(f("doi: \\begingroup \\urlstyle{rm}\\Url{10.1109/72.572108}\\endgroup."), "doi: 10.1109/72.572108.")
        self.assertEqual(f("\\path{doi: 10.5194/gmd-17}."), "doi: 10.5194/gmd-17.")
        self.assertEqual(f("9(1):1\\textendash23"), "9(1):1–23")
        self.assertEqual(f("\\sc{V. I. Arnold} Critical"), "V. I. Arnold Critical")
        self.assertEqual(f("{\\sc K. Houston} and"), "K. Houston and")
        self.assertEqual(f('B{\\"o}hm, Erd\\H{o}s'), "Böhm, Erdős")
        self.assertEqual(f("a\\_b \\& c"), "a_b & c")
        self.assertEqual(f("Erd{\\H{o}}s, \\v{S}ediv\\'y"), "Erdős, Šedivý")

    def test_latex_to_text_letter_commands(self):
        from src.bibtex import latex_to_text
        self.assertEqual(latex_to_text("{\\it et al.} \\l{}ukasz Mart\\'{\\i}n \\oe uvre \\ss"), "et al. łukasz Martín œuvre ß")

    def test_author_aliases(self):
        aliases = single_word_aliases({"sll": {"nargs": 0, "body": "\\it"}, "bbf": {"nargs": 0, "body": "\\bf"},
                                       "R": {"nargs": 0, "body": "\\mathbb{R}"}, "x": {"nargs": 1, "body": "\\it"}})
        self.assertEqual(aliases, {"sll": "it", "bbf": "bf"})
        self.assertEqual(strip_tex_residue(["Witten, \\sll Strings. \\bbf 327"], aliases)[0], "Witten, Strings. 327")

    def test_math_and_literals_kept(self):
        for s in ("from \\R^3 to \\R^3", "{\\Delta} u", "Q: {question}", "{\\cal A}-simple", "a \\\\ b"):
            self.assertEqual(strip_tex_residue([s])[0], s)

    def test_braces_across_pieces(self):
        self.assertEqual(strip_tex_residue(["doi: \\Url{", "10.1/x", "}."]), ["doi: ", "10.1/x", "."])
        self.assertEqual(strip_tex_residue(["{a", "b}"]), ["{a", "b}"])

    def test_clean_segments_join(self):
        segs = [{"text": "Rich Caruana", "field": "surname"}, {"text": ". ", "field": "none"},
                {"text": "28", "field": "volume"}, {"text": "\\penalty0 ", "field": "none"},
                {"text": "(1)", "field": "issue"}, {"text": ", doi: \\begingroup \\urlstyle{rm}\\Url{", "field": "none"},
                {"text": "10.1/x", "field": "pub-id-doi"}, {"text": "}.", "field": "none"}]
        out = clean_segments(segs)
        self.assertEqual("".join(s["text"] for s in out), "Rich Caruana. 28(1), doi: 10.1/x.")
        self.assertEqual([s["field"] for s in out], ["surname", "none", "volume", "issue", "none", "pub-id-doi", "none"])

    def test_plain_texts_cleaned(self):
        if not shutil.which("pandoc"):
            self.skipTest("pandoc not installed")
        items = [{"key": "a", "latex": "R. Caruana.\n\\newblock Multitask.\n\\newblock {\\em ML}, 28\\penalty0 (1), 1997."}]
        self.assertEqual(references.plain_texts(items), ["R. Caruana. Multitask. ML, 28(1), 1997."])


class CachedRefresh(unittest.TestCase):
    """references.json kept from an older run: labels and text re-read, no model call."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "sources").mkdir()
        (self.tmp / "references").mkdir()
        (self.tmp / "sources" / "main_flat.tex").write_text(
            "\\documentclass{article}\\newcommand{\\sll}{\\it}\n\\begin{document}\nx\n"
            "\\begin{thebibliography}{2}\n"
            "\\bibitem[Goodfellow {\\em et~al.}(2013{\\natexlab{c}})]{g13}\nI. Goodfellow, \\sll Maxout.\n"
            "\\bibitem[Hyv\\\"arinen(2005)]{h05}\nA. Hyv\\\"arinen. Score matching.\n"
            "\\end{thebibliography}\n\\end{document}\n", encoding="utf-8")
        self.out = self.tmp / "references" / "references.json"
        refs = [{"key": "g13", "id": "r1", "label": "Goodfellow \\em et al., 2013c",
                 "text": "I. Goodfellow, \\sll Maxout.",
                 "segments": [{"text": "I.", "field": "given-names"}, {"text": " ", "field": "none"},
                              {"text": "Goodfellow", "field": "surname"}, {"text": ", \\sll ", "field": "none"},
                              {"text": "Maxout", "field": "article-title"}, {"text": ".", "field": "none"}]},
                {"key": "h05", "id": "r2", "label": "Hyv\\\"arinen, 2005", "text": "A. Hyvärinen. Score matching.",
                 "segments": [{"text": "A. Hyvärinen. Score matching.", "field": "none"}]}]
        self.out.write_text(json.dumps({"refs": refs}), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def stage(self, pid, name, create=True):
        return self.tmp / name

    def test_refresh(self):
        with mock.patch.object(references, "stage_dir", self.stage):
            self.assertEqual(references.refresh_cached("p", self.out), (2, 1, 0))
            data = json.loads(self.out.read_text(encoding="utf-8"))
            self.assertEqual([r["label"] for r in data["refs"]], ["Goodfellow et al., 2013c", "Hyvärinen, 2005"])
            g = data["refs"][0]
            self.assertEqual(g["text"], "I. Goodfellow, Maxout.")
            self.assertEqual("".join(s["text"] for s in g["segments"]), g["text"])
            self.assertEqual(references.refresh_cached("p", self.out), (0, 0, 0))  # idempotent

    def test_keys_differ_no_change(self):
        data = json.loads(self.out.read_text(encoding="utf-8"))
        data["refs"][0]["key"] = "other"
        self.out.write_text(json.dumps(data), encoding="utf-8")
        with mock.patch.object(references, "stage_dir", self.stage):
            self.assertEqual(references.refresh_cached("p", self.out), (0, 0, 0))


class FrontText(unittest.TestCase):
    def test_email_and_note(self):
        import assemble
        self.assertEqual(assemble.front_text_xml("toru\\_kitagawa@brown.edu"), "toru_kitagawa@brown.edu")
        labels = {"sec:contributions": {"id": "sec37", "type": "sec", "text": "A"}}
        self.assertEqual(assemble.front_text_xml("available in \\cref{sec:contributions}. A & B", labels),
                         'available in <xref ref-type="sec" rid="sec37">section A</xref>. A &amp; B')  # cleveref (1.6)
        problems = []
        self.assertEqual(assemble.front_text_xml("see \\ref{nope}", labels, problems), "see [nope?]")
        self.assertTrue(problems)


class SourceWords(unittest.TestCase):
    def test_urlstyle_prints_no_word(self):
        from src.texutil import tex_words
        w = tex_words("doi: \\begingroup \\urlstyle{rm}\\Url{10.1/x}\\endgroup. Text 28\\penalty0 (1)")
        self.assertNotIn("rm", w)
        self.assertIn("text", {k.lower() for k in w})


class AffCountry(unittest.TestCase):
    def test_org_filed_as_country(self):
        import assemble
        xml = assemble.aff_xml({"id": "aff1", "text": "Dept of CS University of Cambridge", "department": "Dept of CS",
                                "institution": "", "country": "University of Cambridge"})
        # not a country: blanked (src/affparts.py), never moved; its words stay as plain text
        self.assertIn("University of Cambridge", xml)
        self.assertNotIn("<country>", xml)
        xml = assemble.aff_xml({"id": "a", "text": "Keio University, Japan", "institution": "Keio University",
                                "country": "Keio University"})
        self.assertNotIn("<country>", xml)
        xml = assemble.aff_xml({"id": "a", "text": "MIT, Cambridge, USA", "institution": "MIT", "country": "USA"})
        self.assertIn("<country>USA</country>", xml)


if __name__ == "__main__":
    unittest.main()
