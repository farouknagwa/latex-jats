"""Tests for src.citestyle detection, rendering, and normalize token-order invariance."""
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from normalize import Tokens, protect  # noqa: E402
from src.citestyle import CiteStyle, alpha_label, detect, render_cite_xref, render_group, token_form_for  # noqa: E402
from src.jats_walk import Context, WalkResult, Walker  # noqa: E402
from src.pandoc_ast import parse_latex  # noqa: E402


class CiteStyleDetector(unittest.TestCase):
    def test_natbib_numbers_option(self):
        tex = (
            "\\documentclass{article}\\usepackage[numbers]{natbib}\\begin{document}"
            "\\begin{thebibliography}{}\\bibitem[Bastien et~al.(2012)]{b}B.\\end{thebibliography}\\end{document}"
        )
        st = detect(tex)
        self.assertEqual((st.mode, st.open, st.close, st.sep), ("numeric", "[", "]", ", "))

    def test_bare_natbib_defaults_to_authoryear_round(self):
        tex = (
            "\\documentclass{article}\\usepackage{natbib}\\begin{document}"
            "\\begin{thebibliography}{}\\bibitem[Cho et~al.(2014)]{c}C.\\end{thebibliography}\\end{document}"
        )
        st = detect(tex)
        self.assertEqual((st.mode, st.open, st.close, st.sep), ("authoryear", "(", ")", "; "))

    def test_local_sty_setcitestyle_loaded_and_unloaded_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = Path(tmp)
            (files / "iclr2015.sty").write_text(
                "\\RequirePackage{natbib}\n\\setcitestyle{authoryear,round,citesep={;},aysep={,},yysep={;}}\n"
            )
            (files / "unused.sty").write_text("\\setcitestyle{numbers,square,citesep={,}}\n")
            tex = (
                "\\documentclass{article}\n\\usepackage{iclr2015,times}\n\\usepackage{natbib}\n\\begin{document}"
                "\\begin{thebibliography}{}\\bibitem[Cho et~al.(2014)]{c}C.\\end{thebibliography}\\end{document}"
            )
            st = detect(tex, files)
            self.assertEqual((st.mode, st.open, st.close, st.sep, st.aysep, st.yysep),
                             ("authoryear", "(", ")", "; ", ", ", "; "))

    def test_bibpunct_and_pass_options(self):
        tex = (
            "\\PassOptionsToPackage{square,comma}{natbib}\\usepackage{natbib}"
            "\\bibpunct{[}{]}{,}{a}{,}{;}\\begin{document}"
            "\\begin{thebibliography}{}\\bibitem[A(2020)]{a}A.\\end{thebibliography}\\end{document}"
        )
        st = detect(tex)
        self.assertEqual((st.mode, st.open, st.close, st.sep), ("authoryear", "[", "]", ", "))

    def test_biblatex_styles(self):
        self.assertEqual(detect("\\usepackage[style=authoryear]{biblatex}").mode, "authoryear")
        self.assertEqual(detect("\\usepackage[style=numeric-comp]{biblatex}").mode, "numeric")
        self.assertEqual(detect("\\usepackage[style=alphabetic]{biblatex}").mode, "alpha")

    def test_plain_bibitem_without_optarg_forces_numeric(self):
        tex = (
            "\\documentclass{article}\\usepackage{natbib}\\begin{document}"
            "\\begin{thebibliography}{9}\\bibitem{k1} First.\\bibitem{k2} Second.\\end{thebibliography}\\end{document}"
        )
        st = detect(tex)
        self.assertEqual(st.mode, "numeric")

    def test_alpha_bibitem_without_natbib(self):
        tex = (
            "\\documentclass{article}\\begin{document}"
            "\\begin{thebibliography}{RWC19}\\bibitem[RWC19]{k1} First.\\end{thebibliography}\\end{document}"
        )
        st = detect(tex)
        self.assertEqual((st.mode, st.open, st.close), ("alpha", "[", "]"))

    def test_plain_bst_is_sorted_numeric(self):
        st = detect("\\documentclass{article}\\bibliographystyle{plain}\\begin{document}\\end{document}")
        self.assertEqual(st.mode, "numeric")
        self.assertTrue(st.sort)

    def test_unsrt_bst_is_not_sorted(self):
        st = detect("\\documentclass{article}\\bibliographystyle{unsrt}\\begin{document}\\end{document}")
        self.assertEqual(st.mode, "numeric")
        self.assertFalse(st.sort)

    def test_unknown_biblatex_style_is_numeric(self):
        st = detect("\\usepackage[style=foobar]{biblatex}")
        self.assertEqual(st.mode, "numeric")

    def test_alpha_label_from_surnames(self):
        el = {"authors": [{"surname": "Smith"}, {"surname": "Jones"}], "year": "2019"}
        self.assertEqual(alpha_label(el), "SJ19")


class CiteRendering(unittest.TestCase):
    REF_NUM = {"id": "r8", "label": "8", "num": "8", "author_label": "Breuleux et al.",
               "year_label": "2011", "full_author_label": "Breuleux, Bengio, and Vincent"}
    REF_AY = {"id": "r18", "label": "Kalchbrenner and Blunsom, 2013", "num": "18",
              "author_label": "Kalchbrenner and Blunsom", "year_label": "2013",
              "full_author_label": "Kalchbrenner and Blunsom"}

    def test_numeric_commands(self):
        st = CiteStyle(mode="numeric", open="[", close="]", sep=", ")
        self.assertEqual(
            render_cite_xref(st, self.REF_NUM, token_form_for(st, "citep")),
            '<xref ref-type="bibr" rid="r8">8</xref>',
        )
        self.assertEqual(
            render_cite_xref(st, self.REF_NUM, token_form_for(st, "citet")),
            'Breuleux et al. [<xref ref-type="bibr" rid="r8">8</xref>]',
        )
        self.assertEqual(
            render_cite_xref(st, self.REF_NUM, token_form_for(st, "citet", star=True)),
            'Breuleux, Bengio, and Vincent [<xref ref-type="bibr" rid="r8">8</xref>]',
        )

    def test_authoryear_commands(self):
        st = CiteStyle(mode="authoryear", open="(", close=")", sep="; ", aysep=", ", yysep="; ")
        self.assertEqual(
            render_cite_xref(st, self.REF_AY, token_form_for(st, "citep")),
            '<xref ref-type="bibr" rid="r18">Kalchbrenner and Blunsom, 2013</xref>',
        )
        self.assertEqual(
            render_cite_xref(st, self.REF_AY, token_form_for(st, "citet")),
            '<xref ref-type="bibr" rid="r18">Kalchbrenner and Blunsom (2013)</xref>',
        )
        self.assertEqual(
            render_cite_xref(st, self.REF_AY, token_form_for(st, "citeauthor")),
            '<xref ref-type="bibr" rid="r18">Kalchbrenner and Blunsom</xref>',
        )
        self.assertEqual(
            render_cite_xref(st, self.REF_AY, token_form_for(st, "citeyear")),
            '<xref ref-type="bibr" rid="r18">2013</xref>',
        )
        self.assertEqual(
            render_group(st, "citep", ["T1", "T2"], pre="see, e.g.,", post="p. 5"),
            "(see, e.g., T1; T2, p. 5)",
        )
        self.assertEqual(render_group(st, "citealp", ["T1", "T2"]), "T1; T2")

    def test_token_order_invariant_across_styles(self):
        doc = "Text $x$ and \\citet{a}, then \\citep[see][]{b,c} and $y=1$."
        t_num, t_ay = Tokens(), Tokens()
        protect(doc, t_num, {}, "body", style=CiteStyle(mode="numeric"))
        protect(doc, t_ay, {}, "body", style=CiteStyle(mode="authoryear", open="(", close=")", sep="; "))
        self.assertEqual(list(t_num.items.keys()), list(t_ay.items.keys()))
        for k in t_num.items:
            self.assertEqual(t_num.items[k]["kind"], t_ay.items[k]["kind"])

    @unittest.skipUnless(shutil.which("pandoc"), "pandoc not installed")
    def test_plain_numeric_byte_identical_to_legacy(self):
        src = "Models~\\cite{a,b} and~\\citep[p.~2]{a}."
        toks = Tokens()
        norm = protect(src, toks, {}, "body", style=CiteStyle())
        self.assertEqual(norm, "Models~[XJATSCITE0001X, XJATSCITE0002X] and~[XJATSCITE0003X, p.~2].")
        ast = parse_latex("\\documentclass{article}\\begin{document}\n" + norm + "\n\\end{document}")
        ctx = Context(
            tokens=toks.items, formulas={},
            ref_ids={"a": {"id": "r1", "label": "1", "num": "1"}, "b": {"id": "r2", "label": "2", "num": "2"}},
            raw_decisions={}, image_names={}, cite_style=CiteStyle(),
        )
        xml = Walker(ctx, WalkResult()).body(ast["blocks"])
        self.assertEqual(
            xml,
            '<p>Models\u00a0[<xref ref-type="bibr" rid="r1">1</xref>, <xref ref-type="bibr" rid="r2">2</xref>] '
            'and\u00a0[<xref ref-type="bibr" rid="r1">1</xref>, p.\u00a02].</p>',
        )


if __name__ == "__main__":
    unittest.main()
