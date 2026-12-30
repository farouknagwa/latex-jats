"""Code stays code, formulas keep their TeX, the body is placed whole (review 2 Dec 2026, 4.5, 4.10, 4.12).

Verbatim / lstlisting / minted / \\verb / \\lstinline are masked before formulas, citations, refs,
labels and macros are read, and restored unchanged; \\ce{} inside a formula is not rewritten
(tex-math keeps the author's TeX); a "{}" in the theorem preamble never receives the body."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from normalize import (  # noqa: E402
    Tokens, expand_environments, model_macro, protect,
    rewrite_thm_counters, theorem_counter_names, wrap_document,
)
from src.latexfix import mhchem  # noqa: E402
from src.texutil import collect_macros, env_is_simple, mask_verbatim  # noqa: E402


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

    def test_definitions_shown_in_code_are_not_macros(self):
        # REVIEW_2026-12-14 section 2 (the 2 Dec review's open list): the \def loop skips verbatim like \newcommand
        tex = ("\\def\\real{R}\n\\begin{lstlisting}\n\\def\\baz{Z}\n\\gdef\\qux#1{Q#1}\n"
               "\\newcommand{\\foo}{F}\n\\end{lstlisting}\n\\verb|\\edef\\vv{V}| and "
               "\\begin{verbatim}\\def\\vb{B}\\end{verbatim}")
        macros, _, spans = collect_macros(tex)
        self.assertEqual(set(macros), {"real"})
        self.assertEqual(len(spans), 1)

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


class SimpleEnvExpand(unittest.TestCase):
    """Schema-4 digest lists description/thebibliography; only simple wrappers expand."""

    DESC = {
        "name": "description", "nargs": 0,
        "begin": r"\list{}{\labelwidth\z@ \itemindent-\leftmargin \let\makelabel\descriptionlabel}",
        "end": r"\endlist",
    }
    ACK = {"name": "acknowledgements", "nargs": 0, "begin": r"\section*{Acknowledgements}", "end": ""}

    def test_description_with_list_let_is_not_simple(self):
        self.assertFalse(env_is_simple(self.DESC))
        self.assertTrue(env_is_simple(self.ACK))

    def test_description_stays_begin_end(self):
        tex = r"before \begin{description}\item x\end{description} after"
        self.assertEqual(expand_environments(tex, [self.DESC, self.ACK]), tex)
        self.assertNotIn(r"\list", expand_environments(tex, [self.DESC]))

    def test_simple_wrapper_expands(self):
        tex = r"\begin{acknowledgements}thanks\end{acknowledgements}"
        out = expand_environments(tex, [self.ACK])
        self.assertIn(r"\section*{Acknowledgements}", out)
        self.assertIn("thanks", out)
        self.assertNotIn(r"\begin{acknowledgements}", out)


class TheoremCounterRewrite(unittest.TestCase):
    def test_rewrites_named_counters_only(self):
        names = theorem_counter_names([
            {"env": "probelemma", "counter": "probelemma"},
            {"env": "probetheorem", "counter": "probelemma"},
        ])
        self.assertEqual(names, {"probelemma", "probetheorem"})
        src = (
            r"\setcounter{probelemma}{4}\addtocounter{equation}{1}"
            r"\numberwithin{probelemma}{section}"
            r"\setcounter{equation}{2}"
        )
        out = rewrite_thm_counters(src, names)
        self.assertIn(r"\jatsThmCnt{setcounter}{probelemma}{4}", out)
        self.assertIn(r"\jatsThmCnt{numberwithin}{probelemma}{section}", out)
        self.assertIn(r"\setcounter{equation}{2}", out)
        self.assertIn(r"\addtocounter{equation}{1}", out)


if __name__ == "__main__":
    unittest.main()
