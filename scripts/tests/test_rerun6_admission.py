"""Rerun6 (1409 \\vect x16, 2610.35037 \\Mult x91): admission is a fixpoint over the bodies of
admitted macros, and normalize fails loudly if an admitted (or "never used") name is left."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from latex_digest import NOT_IN_BODY, MacroDef, admission, body_reach, locate_all  # noqa: E402
from normalize import leftover_macro_problems  # noqa: E402
from src.texutil import collect_macros, split_document  # noqa: E402

FLAT = r"""\documentclass{article}
\newcommand{\vect}[1]{\mathbf{#1}}
\newcommand{\vx}{\vect{x}}
\DeclareMathOperator{\Mult}{Mult}
\newcommand{\M}{\Mult}
\newcommand{\foo}{FOO}
\newcommand{\mysec}[1]{\section{\foo #1}}
\newcommand{\unused}{U}
\begin{document}
$\vx$ and $\M(a)$ \mysec{T}
\end{document}
"""


def rows():
    def r(name, body, src, nargs=0, kind="newcommand"):
        return MacroDef(name=name, kind=kind, nargs=nargs, body=body, source=src, location="main_flat.tex preamble")
    return [
        r("vect", r"\mathbf{#1}", r"\newcommand{\vect}[1]{\mathbf{#1}}", 1),
        r("vx", r"\vect{x}", r"\newcommand{\vx}{\vect{x}}"),
        r("Mult", "Mult", r"\DeclareMathOperator{\Mult}{Mult}", kind="DeclareMathOperator"),
        r("M", r"\Mult", r"\newcommand{\M}{\Mult}"),
        r("foo", "FOO", r"\newcommand{\foo}{FOO}"),
        r("mysec", r"\section{\foo #1}", r"\newcommand{\mysec}[1]{\section{\foo #1}}", 1),
        r("unused", "U", r"\newcommand{\unused}{U}"),
    ]


class TransitiveAdmission(unittest.TestCase):
    def setUp(self):
        self.rows = rows()
        self.sites = locate_all(FLAT, {})
        preamble, _b, _ = split_document(FLAT)
        self.code_all, _s, _sp = collect_macros(preamble)
        self.heads = {"mysec"}
        self.reach = body_reach(self.rows, FLAT, self.heads, self.sites, set(), self.code_all)

    def adm(self, name):
        row = next(r for r in self.rows if r.name == name)
        return admission(row, FLAT, self.heads, self.sites, set(), self.reach)

    def test_reached_through_admitted_body(self):
        self.assertIsNone(self.adm("vx"))
        self.assertIsNone(self.adm("vect"))  # only reached through \vx
        self.assertIsNone(self.adm("M"))
        self.assertIsNone(self.adm("Mult"))  # only reached through \M

    def test_direct_test_alone_was_the_bug(self):
        vect = next(r for r in self.rows if r.name == "vect")
        self.assertEqual(admission(vect, FLAT, self.heads, self.sites, set()), NOT_IN_BODY)

    def test_not_through_non_admitted_parent_and_unused(self):
        self.assertEqual(self.adm("mysec"), "heading_commands row")
        self.assertEqual(self.adm("foo"), NOT_IN_BODY)  # only inside a heading command's body
        self.assertEqual(self.adm("unused"), NOT_IN_BODY)

    def test_code_reading_is_followed(self):
        # code's own reading of a name is followed too (what normalize really expands)
        reach = body_reach([r for r in self.rows if r.name != "vx"], FLAT, self.heads, self.sites, set(), self.code_all)
        self.assertIn("vect", reach)


class LeftoverAfterNormalize(unittest.TestCase):
    MAC = {"simple_macros": {"vx": {}, "vect": {}}, "model_macros": [],
           "not_expanded": [{"name": "Mult", "reason": "name does not occur in the document body"},
                            {"name": "mysec", "reason": "heading_commands row"}]}

    def test_clean(self):
        tokens = {"T1": {"kind": "INL", "tex": r"\mathbf{x}", "source": r"$\vx$"}}
        self.assertEqual(leftover_macro_problems(self.MAC, [r"text \mysec{T}"], tokens), [])

    def test_admitted_left_in_tokens_fails(self):
        tokens = {"T1": {"kind": "INL", "tex": r"\vect{x}", "source": r"$\vx$"}}
        probs = leftover_macro_problems(self.MAC, ["text"], tokens)
        self.assertEqual(len(probs), 1)
        self.assertIn(r"\vect was admitted", probs[0])

    def test_claimed_unused_but_present_fails(self):
        tokens = {"T1": {"kind": "INL", "tex": r"\Mult(a)", "source": r"$\M(a)$"}}
        probs = leftover_macro_problems(self.MAC, ["text"], tokens)
        self.assertTrue(any(r"\Mult" in p and "never uses" in p for p in probs), probs)

    def test_verbatim_and_prefix_names_ignored(self):
        text = "\\begin{verbatim}\\vect{x}\\end{verbatim} \\verb|\\vx| \\vectorfield"
        self.assertEqual(leftover_macro_problems(self.MAC, [text], {}), [])


if __name__ == "__main__":
    unittest.main()
