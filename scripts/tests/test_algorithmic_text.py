"""Regression (1406.2661): printed text after \\ENDFOR (no-argument command) or before the first
command of an algorithmic is kept as a separate paragraph, and loop depth becomes nested itemize."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from normalize import Tokens, protect  # noqa: E402
from src.latexfix import algorithmic_outline, algorithmic_to_list, algorithms, detect_unsupported_pseudocode  # noqa: E402


class AlgorithmicText(unittest.TestCase):
    def test_text_after_endfor_kept(self):
        out = algorithmic_to_list("\\FOR{a} \\STATE{b} \\ENDFOR\n  \\\\The updates use momentum.")
        self.assertTrue(out.endswith("\\end{itemize}\n\nThe updates use momentum."), out)
        self.assertNotIn("\\\\The", out)

    def test_text_after_else_kept(self):
        self.assertIn("else} y", algorithmic_to_list("\\IF{a} \\STATE x \\ELSE y \\ENDIF"))

    def test_leading_text_kept(self):
        out = algorithmic_to_list("Input: data\n\\STATE x")
        self.assertTrue(out.startswith("Input: data\n\n\\begin{itemize}"), out)


class AlgorithmicProse(unittest.TestCase):
    def test_prose_condition_not_math(self):
        out = algorithmic_to_list("\\FOR{number of training iterations} \\STATE x \\ENDFOR")
        self.assertIn("number of training iterations", out)
        self.assertNotIn("$number", out)

    def test_math_condition_stays_math(self):
        self.assertIn("$i = 1 \\to n$", algorithmic_to_list("\\FOR{i = 1 \\to n} \\STATE x \\ENDFOR"))


class AlgorithmicNestingAndNumbering(unittest.TestCase):
    def test_nested_for_produces_nested_itemize(self):
        out = algorithmic_to_list("\\FOR{outer} \\FOR{inner} \\STATE step \\ENDFOR \\ENDFOR")
        self.assertEqual(out.count("\\begin{itemize}"), 3)
        self.assertEqual(out.count("\\end{itemize}"), 3)
        self.assertNotIn("\\quad", out)

    def test_no_option_means_no_numbers(self):
        out = algorithms("\\begin{algorithmic}\\STATE a\\STATE b\\end{algorithmic}")
        self.assertIn("\\jatsalgline{} a", out)
        self.assertIn("\\jatsalgline{} b", out)

    def test_option_1_numbers_every_line(self):
        out = algorithms("\\begin{algorithmic}[1]\\Require $x$\\STATE a\\STATE b\\end{algorithmic}")
        self.assertIn("\\jatsalgline{} \\textbf{Require:} $x$", out)
        self.assertIn("\\jatsalgline{1:} a", out)
        self.assertIn("\\jatsalgline{2:} b", out)

    def test_option_5_numbers_every_fifth(self):
        body = "".join(f"\\STATE s{i}\n" for i in range(1, 11))
        out = algorithms(f"\\begin{{algorithmic}}[5]\n{body}\\end{{algorithmic}}")
        self.assertIn("\\jatsalgline{} s1", out)
        self.assertIn("\\jatsalgline{5:} s5", out)
        self.assertIn("\\jatsalgline{10:} s10", out)

    def test_if_else_depth(self):
        src = "\\IF{$a$} \\STATE x \\ELSIF{$b$} \\STATE y \\ELSE \\STATE z \\ENDIF"
        outline = algorithmic_outline(src)
        self.assertEqual(outline["items"], 7)
        self.assertEqual(outline["max_depth"], 2)
        self.assertFalse(outline["unbalanced"])

    def test_lowercase_algpseudocode_for(self):
        src = "\\For{$i = 1$} \\State $x_i$ \\EndFor"
        outline = algorithmic_outline(src)
        self.assertEqual(outline["items"], 3)
        self.assertEqual(outline["max_depth"], 2)

    def test_algorithm2e_flagged(self):
        """Since r3-2 the simple algorithm2e forms convert (tests/test_algorithm2e.py): what stays flagged is what is not read."""
        self.assertEqual(detect_unsupported_pseudocode("\\usepackage[ruled]{algorithm2e}\\begin{document}x\\end{document}"), [])
        self.assertEqual(detect_unsupported_pseudocode("\\begin{document}\\begin{algorithm}\\KwIn{$x$}\\end{algorithm}\\end{document}"), [])
        self.assertTrue(detect_unsupported_pseudocode(
            "\\usepackage{algorithm2e}\\SetKwFor{Fr}{for}{do}{end}\\begin{document}\\begin{algorithm}\\Fr{a}{b\\;}\\end{algorithm}\\end{document}"))
        self.assertEqual(detect_unsupported_pseudocode("\\begin{document}\\begin{algorithmic}\\STATE x\\end{algorithmic}\\end{document}"), [])

    def test_token_order_unchanged(self):
        src = (
            "\\begin{algorithm}[ht]\\caption{Cap $k$ and $k=1$}\\begin{algorithmic}\\label{alg:1}"
            "\\FOR{number of training iterations}\\FOR{$k$ steps}\\STATE{$\\bullet$ Sample $m$}"
            "\\ENDFOR\\ENDFOR\\\\Trailing text.\\end{algorithmic}\\end{algorithm}"
        )
        t1 = Tokens()
        protect(algorithms(src), t1, {}, "body")
        self.assertEqual(
            [(k, v["kind"], v.get("tex") or v.get("key")) for k, v in t1.items.items()],
            [
                ("XJATSINL0001X", "INL", "k"),
                ("XJATSINL0002X", "INL", "k=1"),
                ("XJATSINL0003X", "INL", "k"),
                ("XJATSINL0004X", "INL", "\\bullet"),
                ("XJATSINL0005X", "INL", "m"),
                ("XJATSLABEL0006X", "LABEL", "alg:1"),
            ],
        )


if __name__ == "__main__":
    unittest.main()
