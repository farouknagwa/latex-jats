import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from normalize import Tokens


class TheEquationTest(unittest.TestCase):
    def test_section_prefix_and_fixed_appendix_prefix(self):
        t = Tokens()
        h2 = t.add("HEAD", {"label": "2", "level": 1})
        hA = t.add("HEAD", {"label": "A", "level": 1})
        t.set_format(r"\arabic{section}.\arabic{equation}")
        t.track(h2 + r" \setcounter{equation}{0} text")
        t.auto_eq += 1
        self.assertEqual(t.eq_tag(t.auto_eq), "(2.1)")
        t.track(hA + r" \renewcommand{\theequation}{B.\arabic{equation}} \setcounter{equation}{0}")
        t.auto_eq += 1
        self.assertEqual(t.eq_tag(t.auto_eq), "(B.1)")
        t.track(r"\renewcommand{\theequation}{\arabic{equation}}")
        self.assertEqual(t.eq_tag(4), "(4)")

    def test_arabic_section_with_roman_headings(self):
        t = Tokens()
        h1 = t.add("HEAD", {"label": "I", "level": 1})
        h2 = t.add("HEAD", {"label": "II", "level": 1})
        t.set_format(r"\arabic{section}.\arabic{equation}")
        t.track(h1 + " a " + h2 + r" \setcounter{equation}{0}")
        self.assertEqual(t.eq_tag(1), "(2.1)")
        t.set_format(r"\thesection.\arabic{equation}")
        self.assertEqual(t.eq_tag(1), "(II.1)")

    def test_addtocounter_and_stepcounter_equation(self):
        t = Tokens()
        t.track(r"\addtocounter{equation}{2} \stepcounter{equation} \refstepcounter{equation}")
        self.assertEqual(t.auto_eq, 4)
        t.track(r"\setcounter{equation}{10} \addtocounter{equation}{-3}")
        self.assertEqual(t.auto_eq, 7)


if __name__ == "__main__":
    unittest.main()
