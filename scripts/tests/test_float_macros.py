"""Regression (2112.10752): figures defined in \\newcommand bodies kept raw \\label/\\cite (expanded after the scans)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from normalize import Tokens, protect  # noqa: E402
from src.texutil import Macro  # noqa: E402


class FloatMacros(unittest.TestCase):
    def test_label_and_cite_in_macro_body_are_tokens(self):
        body = r"\begin{figure}\caption{\label{fig:a} See \cite{k} and $x$.}\end{figure}"
        macros = {"fig": Macro("fig", 0, None, body, r"\newcommand{\fig}{" + body + "}")}
        out = protect(r"Text \fig more.", Tokens(), macros, "body")
        self.assertNotIn(r"\label", out)
        self.assertNotIn(r"\cite", out)
        self.assertNotIn("$", out)
        self.assertIn("XJATSLABEL", out)

    def test_float_macro_expanded_before_box_fixes(self):
        """Regression (2112.10752): a table in a macro body kept its adjustbox (expanded after unwrap_boxes),
        became a raw node, and lost its caption and label."""
        import inspect
        import normalize
        from src.latexfix import unwrap_boxes
        src = inspect.getsource(normalize.main)
        self.assertLess(src.index("expand_float_macros(text, macros)"), src.index("unwrap_boxes("))
        body = r"\begin{table}\begin{adjustbox}{max width=\linewidth}\begin{tabular}{c}a\end{tabular}\end{adjustbox}\caption{C}\end{table}"
        macros = {"tb": Macro("tb", 0, None, body, r"\newcommand{\tb}{" + body + "}")}
        out = unwrap_boxes(normalize.expand_float_macros(r"x \tb y", macros))
        self.assertNotIn("adjustbox", out)


if __name__ == "__main__":
    unittest.main()
