"""Unit tests of the Crossref match rule, package file names and ref/label rules (no network, no model).

Run from the project root:  python3 -B -m unittest discover -s scripts/tests -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from doi import pick  # noqa: E402
from package import flat_name, unique_name  # noqa: E402
from src.jats_walk import resolve_refs  # noqa: E402


def item(title, year, doi="10.1/x"):
    return {"title": [title], "issued": {"date-parts": [[year]]}, "DOI": doi}


class Pick(unittest.TestCase):
    def test_match(self):
        got = pick([item("Attention is all you need", 2017)], "Attention Is All You Need", "2017")
        self.assertEqual(got["doi"], "10.1/x")

    def test_year_too_far(self):
        self.assertIsNone(pick([item("Attention is all you need", 2021)], "Attention Is All You Need", "2017"))

    def test_title_too_different(self):
        self.assertIsNone(pick([item("Deep residual learning", 2017)], "Attention Is All You Need", "2017"))


class FlatName(unittest.TestCase):
    def test_folders_flattened(self):
        self.assertEqual(flat_name("./Figures/ModalNet-21.pdf", ".tif"), "Figures_ModalNet-21.tif")
        self.assertEqual(flat_name("img/a b(1).png", ".png"), "img_a_b_1_.png")

    def test_pdf_and_png_of_same_stem_do_not_collide(self):
        # regression: a.png (kept) and a.pdf (-> PNG) both became a.png and one overwrote the other
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(unique_name(Path(t), "a.png", {"a.png"}).name, "a-2.png")
            self.assertEqual(unique_name(Path(t), "b.png", {"a.png"}).name, "b.png")


class LabelRef(unittest.TestCase):
    labels = {"thm:a": {"text": "13", "type": "statement", "id": "st2", "name": "Theorem"}}

    def test_label_gets_number_only(self):
        self.assertEqual(resolve_refs("<label>Theorem \x00REF:thm:a:labelref\x00</label>", self.labels, []),
                         "<label>Theorem 13</label>")

    def test_body_ref_is_xref(self):
        self.assertIn("<xref", resolve_refs("see \x00REF:thm:a:ref\x00", self.labels, []))

    def test_label_with_comma_is_one_key(self):
        # regression (2005.14165): \\label{section:Language Modeling, Cloze, and Completion Tasks}
        labels = {"s:a, b": {"text": "3.1", "type": "sec", "id": "sec3", "name": "Section"}}
        problems = []
        self.assertIn('rid="sec3"', resolve_refs("\x00REF:s:a, b:ref\x00", labels, problems))
        self.assertEqual(problems, [])

    def test_multi_key_cref(self):
        # regression (2104.09864): \Cref{a,b} was looked up as one key "a,b"
        labels = dict(self.labels, **{"thm:b": {"text": "14", "type": "statement", "id": "st3", "name": "Theorem"}})
        problems = []
        out = resolve_refs("\x00REF:thm:a, thm:b:Cref\x00", labels, problems)
        self.assertEqual(problems, [])
        self.assertEqual(out.count("<xref"), 2)
        self.assertIn(">Theorems 13</xref> and <", out)  # cleveref: one plural name, "and" (1.6)
        self.assertIn(">14<", out)


class NestedAppendix(unittest.TestCase):
    def test_appendix_subsection_is_sec(self):
        # regression (2001.08361): appendix subsections became <app> inside <app> (DTD error)
        from types import SimpleNamespace
        from src.jats_walk import Walker
        w = SimpleNamespace(_order_sec_content=Walker._order_sec_content)
        child = Walker._sec_xml(w, {"id": "s2", "label": "B.1", "title": "T", "role": "appendix", "parts": ["<p>x</p>"]})
        top = Walker._sec_xml(w, {"id": "s1", "label": "B", "title": "T", "role": "appendix", "parts": ["<p>y</p>", child]})
        self.assertTrue(top.startswith("<app ") and top.endswith("</app>"))
        self.assertEqual(top.count("<app "), 1)
        self.assertIn('<sec id="s2">', top)


class Citation(unittest.TestCase):
    def test_given_names_merged_and_one_arxiv_id(self):
        from assemble import mixed_citation
        seg = lambda t, f, p=0: {"text": t, "field": f, "person": p}
        ref = {"segments": [seg("Quoc", "given-names", 1), seg(" ", "none", 1), seg("V.", "given-names", 1),
                             seg(" ", "none"), seg("Le", "surname", 1), seg(". arXiv:", "none"),
                             seg("1801.1", "pub-id-arxiv"), seg(", ", "none"), seg("1801.1", "pub-id-arxiv")]}
        xml = mixed_citation(ref, {})
        self.assertIn("<given-names>Quoc V.</given-names>", xml)
        self.assertEqual(xml.count('pub-id-type="arxiv"'), 1)
        self.assertIn(", 1801.1", xml)

    def test_bbl_fallback_macros_expanded(self):
        from references import bib_entries
        flat = ("\\documentclass{article}\\begin{document}\\begin{thebibliography}{1}\n"
                "\\expandafter\\ifx\\csname urlprefix\\endcsname\\relax\\def\\urlprefix{URL }\\fi\n"
                "\\expandafter\\ifx\\csname burlalt\\endcsname\\relax\\def\\burlalt#1#2{\\href{#2}{#1}}\\fi\n"
                "\\bibitem{a} A. \\burlalt{1710.1}{http://x/1710.1}. \\urlprefix\\url{http://y}\n"
                "\\end{thebibliography}\\end{document}")
        latex = bib_entries(flat)[0]["latex"]
        self.assertIn("\\href{http://x/1710.1}{1710.1}", latex)
        self.assertNotIn("burlalt", latex)
        self.assertNotIn("urlprefix", latex)

    def test_natbib_label(self):
        from references import natbib_label
        self.assertEqual(natbib_label("Devlin et~al.(2019)Devlin, Chang"), "Devlin et al., 2019")
        self.assertEqual(natbib_label("RRBS19b"), "RRBS19b")


class BblHref(unittest.TestCase):
    def test_spaced_href_arguments(self):
        # regression (1810.04805): "\href\n  {url} {text}" in a .bbl made pandoc fail
        import references
        self.assertEqual(references.tight_href("2018.\n  \\href\n  {https://a.b/c} {Quora\n  pairs}."),
                         "2018.\n  \\href{https://a.b/c}{Quora\n  pairs}.")

    def test_href_on_title_becomes_ext_link(self):
        """2610.35037: \\href{arxiv-pdf}{title} is dropped by stringify; assemble must keep the URL."""
        from assemble import mixed_citation
        ref = {
            "id": "r1",
            "text": "A. Author. Sparse systems with high local multiplicity. Journal, 2021.",
            "latex": r"A. Author. \href{https://arxiv.org/pdf/2402.08410}{Sparse systems with high local multiplicity}. Journal, 2021.",
            "segments": [
                {"text": "A. ", "field": "none", "person": 0},
                {"text": "Author", "field": "surname", "person": 1, "role": "author"},
                {"text": ". ", "field": "none", "person": 0},
                {"text": "Sparse systems with high local multiplicity", "field": "article-title", "person": 0},
                {"text": ". ", "field": "none", "person": 0},
                {"text": "Journal", "field": "source", "person": 0},
                {"text": ", 2021.", "field": "none", "person": 0},
            ],
        }
        xml = mixed_citation(ref, {})
        self.assertIn('xlink:href="https://arxiv.org/pdf/2402.08410"', xml)
        self.assertIn("Sparse systems with high local multiplicity", xml)
        self.assertNotIn("https://arxiv.org/pdf/2402.08410</ext-link>", xml)  # URL is not extra visible text
        self.assertRegex(xml, r"<article-title\b[^>]*>\s*<ext-link\b")

    def test_href_title_curly_apostrophe(self):
        """tex_text of Kouchnirenko's vs the model's curly apostrophe in article-title."""
        from assemble import mixed_citation
        ref = {
            "id": "r9",
            "latex": r"\href{https://ftp.example/a.pdf}{A Simple Counterexample to {Kouchnirenko's} Conjecture}.",
            "segments": [
                {"text": "A Simple Counterexample to Kouchnirenko’s Conjecture", "field": "article-title", "person": 0},
                {"text": ".", "field": "none", "person": 0},
            ],
        }
        xml = mixed_citation(ref, {})
        self.assertIn("ftp.example/a.pdf", xml)


class RawLatexDecision(unittest.TestCase):
    def test_latex_decision_registers_its_label(self):
        # regression (1512.03385): a raw table the model rewrote as LaTeX lost its \label (refs unresolved)
        from src.jats_walk import Context, WalkResult, Walker, raw_key
        src = "\\resizebox{1pt}{!}{x}"
        key = raw_key("block", "latex", src)
        ctx = Context(tokens={"XJATSLABEL0001X": {"kind": "LABEL", "key": "tab:a"}}, formulas={}, ref_ids={}, image_names={},
                      raw_decisions={key: {"action": "latex", "xml": "",
                                           "value": "\\begin{table}\\begin{tabular}{c}a\\\\\\end{tabular}"
                                                    "\\caption{C}XJATSLABEL0001X\\end{table}"}})
        r = WalkResult()
        xml = Walker(ctx, r)._raw("block", "latex", src)
        self.assertIn("table-wrap", xml)
        self.assertIn("tab:a", r.labels)



class BblFallbackWords(unittest.TestCase):
    def test_burlalt_url_is_not_counted_as_words(self):
        from inventory import BBL_SETUP, bbl_fallback_macros, expand_bbl
        from src.texutil import collect_macros, tex_words
        body = ("\\begin{thebibliography}{9}\n"
                "\\expandafter\\ifx\\csname burlalt\\endcsname\\relax\n  \\def\\burlalt#1#2{\\href{#2}{#1}}\\fi\n"
                "\\bibitem{a} A. Saxe. \\burlalt{1710.03667}{http://arxiv.org/abs/1710.03667}.\n\\end{thebibliography}")
        macros = bbl_fallback_macros(body)
        self.assertIn("burlalt", macros)
        for start, end in sorted(collect_macros(body)[2], reverse=True):  # build() drops definitions first
            body = body[:start] + body[end:]
        w = tex_words(BBL_SETUP.sub(r"\1", expand_bbl(body, macros)))
        self.assertEqual((w["1710"], w["arxiv"], w["org"], w["http"]), (1, 0, 0, 0))


if __name__ == "__main__":
    unittest.main()
