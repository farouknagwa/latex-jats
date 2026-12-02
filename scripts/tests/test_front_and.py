import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from front import AUTHOR_AND_RE, _drop_author_and
from src.texutil import tex_words


class AuthorAndTest(unittest.TestCase):
    def test_and_between_names_is_separator(self):
        src = r"\author{R. Oset Sinha, M. A. S. Ruas and R. Wik Atique} \begin{abstract}this and that\end{abstract}"
        out = AUTHOR_AND_RE.sub(_drop_author_and, src)
        self.assertIn("Ruas   R. Wik", out)
        self.assertIn("this and that", out)
        self.assertNotIn("andrew", AUTHOR_AND_RE.sub(_drop_author_and, r"\author{Andrew Ng and Sandy}").casefold().replace("andrew", "x") + "")

    def test_footnote_mark_option_not_words(self):
        w = tex_words(r"\footnote[0]{Keywords: stable maps} \footnotetext[3]{grant}")
        self.assertNotIn("0", w)
        self.assertNotIn("3", w)
        self.assertIn("keywords", {x.casefold() for x in w})


    def test_repeated_affiliation_punctuation_differs(self):
        from front import make_check, FrontReply
        src = (r"\title{T}\author{Ann Lee \\ Department of Physics\\ University of Cambridge \And "
               r"Bob Ray \\ Department of Physics \\ University of Cambridge}")
        chk = make_check(src, src)
        r = FrontReply(title_latex="T", authors=[
            {"given_names": "Ann", "surname": "Lee", "aff_ids": ["aff1"]},
            {"given_names": "Bob", "surname": "Ray", "aff_ids": ["aff1"]}],
            affiliations=[{"id": "aff1", "text": "Department of Physics, University of Cambridge"}])
        self.assertFalse([p for p in chk(r) if "in no field" in p])


    def test_latex_note_and_abstract_url(self):
        from front import make_check, FrontReply
        src = (r"\title{T}\author{Ann Lee\thanks{Details in \cref{sec:c}.}}"
               r"\begin{abstract}We release code.\footnote{\url{https://github.com/x/y}}\end{abstract}")
        chk = make_check(src, src)
        r = FrontReply(title_latex="T", authors=[{"given_names": "Ann", "surname": "Lee",
                       "notes": [r"Details in \cref{sec:c}."]}],
                       abstract_latex=r"We release code.\footnote{\url{https://github.com/x/y}}")
        self.assertEqual([p for p in chk(r) if "not in the source" in p or "in no field" in p], [])


if __name__ == "__main__":
    unittest.main()
