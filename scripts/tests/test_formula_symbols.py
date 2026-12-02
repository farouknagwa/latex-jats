import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import formulas  # noqa: E402
from src.formula_symbols import symbol_problems  # noqa: E402


class SymbolCheck(unittest.TestCase):
    def test_markup_changes_pass(self):
        ok = [(r"{\rm d}x \over 2", r"\frac{\mathrm{d}x}{2}"),
              (r"\bm{x}+\bf W", r"\boldsymbol{x}+\mathbf{W}"),
              (r"\begin{align}a&=b\\c&=d\end{align}", r"\begin{aligned}a&=b\\c&=d\end{aligned}"),
              (r"\left(\begin{array}{c}f_1\\f_2\end{array}\right)", r"\begin{pmatrix}f_1\\f_2\end{pmatrix}"),
              (r"\begin{CD}A @>f>> B\\ @VgVV\end{CD}", r"\begin{array}{c}A \xrightarrow{f} B\\ \downarrow g\end{array}"),
              (r"\frac{1}{\rho}(\rhou')'", r"\frac{1}{\rho}(\rho u')'"),
              (r"\operatorname*{\scalebox{1}[1.5]{$\parallel$}}_{k=1}", r"\operatorname*{\parallel}_{k=1}"),
              (r"v_{\mbox{\tiny ANO}}", r"v_{\mathrm{ANO}}")]
        for src, new in ok:
            self.assertEqual(symbol_problems(src, new), [], (src, new))

    def test_changed_content_rejected(self):
        bad = [(r"x^2+y_1", r"x^3+y_1"), (r"\alpha+b", r"\beta+b"), (r"a+b", r"a-b"), (r"a_{ij}", r"a_{i}"),
               (r"\sum_{k=1}^K x_k", r"\prod_{k=1}^K x_k")]
        for src, new in bad:
            self.assertTrue(symbol_problems(src, new), (src, new))


class ConverterTex(unittest.TestCase):
    def test_bookkeeping_and_eqref(self):
        nums = {"eq:m": "(6)"}
        src = "\\begin{align*}x=1\n\\addtocounter{equation}{1}\\end{align*}"
        self.assertEqual(formulas.converter_tex(src, nums), "\\begin{align*}x=1\n\\end{align*}")
        self.assertEqual(formulas.converter_tex(r"a \text{ s.t. } \eqref{eq:m}", nums), r"a \text{ s.t. } \text{(6)}")
        self.assertIsNone(formulas.converter_tex(r"\eqref{eq:unknown}", nums))
        self.assertIsNone(formulas.converter_tex(r"x+y", nums))
        self.assertEqual(formulas.converter_tex(r"\begin{split}a&=b\end{split}", nums), r"\begin{align*}a&=b\end{align*}")

    def test_converts_with_pandoc(self):
        src = "\\begin{align*}\\log p_{\\boldsymbol{\\theta}}(x) = 1\n\\addtocounter{equation}{1}\\end{align*}"
        self.assertEqual(formulas.pandoc_batch([("t", src, True)]), {})
        new = formulas.converter_tex(src, {})
        self.assertIn("t", formulas.pandoc_batch([("t", new, True)]))
        self.assertEqual(symbol_problems(src, new), [])

    def test_label_numbers(self):
        toks = {"A": {"kind": "DISP", "tex": "x", "label_tags": {"eq:a": "(1)"}}, "B": {"kind": "INL", "tex": "y"}}
        self.assertEqual(formulas.label_numbers(toks), {"eq:a": "(1)"})


if __name__ == "__main__":
    unittest.main()
