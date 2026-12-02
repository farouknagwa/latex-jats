"""Regression (1609.02907): natbib label kept '\\&'; an accented dotless i printed as U+0131 U+0301."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from references import natbib_label  # noqa: E402
from src.jats_walk import esc  # noqa: E402


class RefLabels(unittest.TestCase):
    def test_label_latex(self):
        self.assertEqual(natbib_label(r"Atwood \& Towsley(2016)"), "Atwood &amp; Towsley, 2016".replace("&amp;", "&"))
        self.assertEqual(natbib_label(r"Abadi et~al.(2015)"), "Abadi et al., 2015")

    def test_natbib_parts_and_label_fields(self):
        from references import _ref_label_fields, bib_entries
        from src.citestyle import CiteStyle
        tex = (
            "\\begin{document}\\begin{thebibliography}{}"
            "\\bibitem[Bastien {\\em et~al.}(2012)Bastien, Lamblin, and Bengio]{k1} Entry."
            "\\end{thebibliography}\\end{document}"
        )
        items = bib_entries(tex)
        self.assertEqual(items[0]["author_label"], "Bastien et al.")
        self.assertEqual(items[0]["year_label"], "2012")
        self.assertEqual(items[0]["full_author_label"], "Bastien, Lamblin, and Bengio")
        num_fields = _ref_label_fields(1, items[0], CiteStyle(mode="numeric"))
        self.assertEqual((num_fields["label"], num_fields["num"]), ("1", "1"))
        ay_fields = _ref_label_fields(1, items[0], CiteStyle(mode="authoryear", aysep=", "))
        self.assertEqual((ay_fields["label"], ay_fields["num"]), ("Bastien et al., 2012", "1"))

    def test_dotless_i_accent(self):
        self.assertEqual(esc("Mart\u0131\u0301n"), "Mart\u00edn")
        self.assertEqual(esc("\u0131"), "\u0131")

    def test_fold_dotless_matches_writer(self):
        """Regression (1609.02907): fidelity compared 'Martı́n' (source) with 'Martín' (JATS)."""
        from src.jats_walk import fold_dotless
        self.assertEqual(fold_dotless("Mart\u0131\u0301n"), "Mart\u00edn")
        self.assertEqual(fold_dotless("plain"), "plain")

    def test_structured_author_year_labels(self):
        from src.citestyle import CiteStyle, cite_author_labels, disambiguate_year_labels, labels_from_element
        from references import _ref_label_fields
        two = [{"surname": "Jiang"}, {"surname": "Tanner"}]
        self.assertEqual(cite_author_labels(two), ("Jiang and Tanner", "Jiang and Tanner"))
        three = [{"surname": "Bissiri"}, {"surname": "Holmes"}, {"surname": "Walker"}]
        self.assertEqual(cite_author_labels(three),
                         ("Bissiri et al.", "Bissiri, Holmes, and Walker"))
        self.assertEqual(cite_author_labels([{"surname": "Miller"}]), ("Miller", "Miller"))
        el = {"authors": two, "etal": False, "year": "2008"}
        self.assertEqual(labels_from_element(el), ("Jiang and Tanner", "2008", "Jiang and Tanner"))
        item = {"author_label": "Jiang and Tanner", "year_label": "2008",
                "full_author_label": "Jiang and Tanner"}
        ay = _ref_label_fields(1, item, CiteStyle(mode="authoryear", aysep=", "))
        self.assertEqual(ay["label"], "Jiang and Tanner, 2008")
        num = _ref_label_fields(1, item, CiteStyle(mode="numeric"))
        self.assertEqual((num["label"], num["num"]), ("1", "1"))
        refs = [
            {"author_label": "Cho et al.", "year_label": "2014"},
            {"author_label": "Cho et al.", "year_label": "2014"},
        ]
        disambiguate_year_labels(refs)
        self.assertEqual([r["year_label"] for r in refs], ["2014a", "2014b"])

    def test_bib_sort_key_author_year(self):
        from references import _bib_sort_key
        grunwald_2012 = {"type": "inproceedings", "fields": {
            "author": r'Gr{\"u}nwald, Peter', "year": "2012", "title": "The safe Bayesian"}}
        grunwald_2020 = {"type": "article", "fields": {
            "author": r'Gr{\"u}nwald, Peter and van Ommen, Thijs', "year": "2020",
            "title": "Inconsistency of Bayesian inference"}}
        holmes = {"type": "article", "fields": {
            "author": "Holmes, C. C. and Walker, S. G.", "year": "2017", "title": "Assigning"}}
        self.assertLess(_bib_sort_key(grunwald_2012), _bib_sort_key(grunwald_2020))
        self.assertLess(_bib_sort_key(grunwald_2020), _bib_sort_key(holmes))


if __name__ == "__main__":
    unittest.main()
