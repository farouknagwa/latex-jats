"""Code stays code, formulas keep their TeX, the body is placed whole (review 2 Dec 2026, 4.5, 4.10, 4.12).

Verbatim / lstlisting / minted / \\verb / \\lstinline are masked before formulas, citations, refs,
labels and macros are read, and restored unchanged; \\ce{} inside a formula is not rewritten
(tex-math keeps the author's TeX); a "{}" in the theorem preamble never receives the body."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from normalize import Tokens, model_macro, protect, wrap_document  # noqa: E402
from src.latexfix import mhchem  # noqa: E402
from src.texutil import collect_macros, mask_verbatim  # noqa: E402


class Verbatim(unittest.TestCase):
    def test_code_is_not_tokenised(self):
        tex = ("Text $a$.\n\\begin{verbatim}\ncost = $x$ + \\cite{foo}  \\ref{bar} \\label{l}\n\\end{verbatim}\n"
               "Inline \\verb|a $b$ c| and \\lstinline{$y$} end.\n"
               "\\begin{lstlisting}\necho \"$HOME\" and \"$PATH\"\n\\end{lstlisting}\n"
               "\\begin{minted}{python}\nx = '$z$'\n\\end{minted}\n")
        tok = Tokens()
        out = protect(tex, tok, {}, "body")
        self.assertEqual([d["kind"] for d in tok.items.values()], ["INL"])  # only the $a$ outside the code
        for code in ("cost = $x$ + \\cite{foo}  \\ref{bar} \\label{l}", "\\verb|a $b$ c|", "\\lstinline{$y$}",
                     "echo \"$HOME\" and \"$PATH\"", "x = '$z$'"):
            self.assertIn(code, out)

    def test_macros_not_expanded_in_code(self):
        macros, _, _ = collect_macros(r"\newcommand{\R}{\mathbb{R}}")
        out = protect(r"\verb|\R| and \begin{verbatim}\R\end{verbatim}", Tokens(), macros, "body")
        self.assertEqual(out.count(r"\R"), 2)

    def test_mask_restores_exactly(self):
        tex = r"a \verb+$x$+ b \begin{Verbatim}%\cite{k}\end{Verbatim} c"
        masked, restore = mask_verbatim(tex)
        self.assertNotIn("$", masked)
        self.assertNotIn("cite", masked)
        self.assertEqual(restore(masked), tex)
        inner, restore2 = mask_verbatim(masked)  # a second mask over the first leaves it alone
        self.assertEqual(restore(restore2(inner)), tex)


class MhchemInMath(unittest.TestCase):
    def test_ce_in_math_untouched(self):
        self.assertEqual(mhchem(r"Water $\ce{H2O}$ and \ce{H2O}."), r"Water $\ce{H2O}$ and H\textsubscript{2}O.")

    def test_tex_math_keeps_ce(self):
        tok = Tokens()
        protect(mhchem(r"$\ce{SO4^2-}$"), tok, {}, "body")
        self.assertEqual(next(iter(tok.items.values()))["tex"], r"\ce{SO4^2-}")


class BodyPlaceholder(unittest.TestCase):
    def test_braces_in_preamble_do_not_take_the_body(self):
        doc = wrap_document("BODY {} TEXT", "\\newtheorem{x}{}\n")
        self.assertIn("\\newtheorem{x}{}\n\\begin{document}\nBODY {} TEXT\n\\end{document}", doc)

    def test_same_document_as_before_without_preamble(self):
        self.assertEqual(wrap_document("B"), "\\documentclass{article}\n\\begin{document}\nB\n\\end{document}\n")


class ModelMacroDefault(unittest.TestCase):
    def test_empty_default_is_kept(self):
        row = {"name": "topic", "nargs": 2, "default": "", "body": r"\section{#2}", "source": ""}
        self.assertEqual(model_macro(row).default, "")
        self.assertIsNone(model_macro(dict(row, default=None)).default)


if __name__ == "__main__":
    unittest.main()
