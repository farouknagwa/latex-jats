"""TeX read as TeX reads it (review 2 Dec 2026, 4.6 and 4.8, plus \\providecommand and etoolbox).

strip_comments: % is a character inside verbatim, \\verb and a \\url / \\href URL; a comment
also eats its end of line (`foo%` + `bar` = `foobar`). Macro arguments: a control word and a
letter keep a space between them (\\lVert#1 + x = \\lVert x), \\#1 is "#1", not a parameter.
\\providecommand never replaces a definition before it. drop_dead_code reads \\iftoggle /
\\ifbool (no \\fi) inside \\iffalse."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.texutil import collect_macros, drop_dead_code, expand_macros, strip_comments  # noqa: E402


class Comments(unittest.TestCase):
    def test_percent_ends_line_joins(self):
        self.assertEqual(strip_comments("foo%\n   bar"), "foobar")
        self.assertEqual(strip_comments("abc%\n%c2\ndef"), "abcdef")

    def test_blank_line_after_comment_still_ends_paragraph(self):
        self.assertEqual(strip_comments("abc%\n\ndef"), "abc\n\ndef")

    def test_comment_only_line_dropped(self):
        self.assertEqual(strip_comments("abc\n  % c\ndef"), "abc\ndef")
        self.assertEqual(strip_comments("a \\% b % c\nd"), "a \\% b d")

    def test_percent_in_url_and_verbatim(self):
        self.assertEqual(strip_comments("x \\url{a%20b} y % c\nz"), "x \\url{a%20b} y z")
        self.assertEqual(strip_comments("\\href{http://x/%7Eme}{me} % c"), "\\href{http://x/%7Eme}{me} ")
        self.assertEqual(strip_comments("v \\verb|50%| w % x"), "v \\verb|50%| w ")
        tex = "\\begin{verbatim}\na % b\n\\end{verbatim} q % r\ns"
        self.assertEqual(strip_comments(tex), "\\begin{verbatim}\na % b\n\\end{verbatim} q s")


class MacroArgs(unittest.TestCase):
    def _expand(self, defs: str, text: str) -> str:
        return expand_macros(text, collect_macros(defs)[0])

    def test_control_word_then_letter_argument(self):
        self.assertEqual(self._expand(r"\newcommand{\norm}[1]{\lVert#1\rVert}", r"\norm{x}"), r"\lVert x\rVert")
        self.assertEqual(self._expand(r"\newcommand{\vb}[1]{\mathbf#1}", r"\vb{v}"), r"\mathbf v")

    def test_argument_ending_in_control_word_then_letter(self):
        self.assertEqual(self._expand(r"\newcommand{\sqr}[1]{#1x}", r"\sqr{\alpha}"), r"\alpha x")

    def test_escaped_hash_is_not_a_parameter(self):
        self.assertEqual(self._expand(r"\newcommand{\hash}[1]{\#1 and #1}", r"\hash{z}"), r"\#1 and z")

    def test_empty_optional_default(self):
        macros = collect_macros(r"\newcommand{\topic}[2][]{\section{#2}}")[0]
        self.assertEqual(macros["topic"].default, "")
        self.assertEqual(expand_macros(r"\topic{Intro}", macros), r"\section{Intro}")


class ProvideCommand(unittest.TestCase):
    def test_does_not_override_earlier_definition(self):
        macros = collect_macros(r"\newcommand{\R}{\mathbb{R}} \providecommand{\R}{\mathbb{Q}}")[0]
        self.assertEqual(macros["R"].body, r"\mathbb{R}")

    def test_defines_a_new_name_once(self):
        macros = collect_macros(r"\providecommand{\Q}{\mathbb{Q}} \providecommand{\Q}{q}")[0]
        self.assertEqual(macros["Q"].body, r"\mathbb{Q}")

    def test_later_def_still_wins(self):
        macros = collect_macros(r"\providecommand{\x}{a} \def\x{b}")[0]
        self.assertEqual(macros["x"].body, "b")

    def test_package_command_is_kept(self):
        macros, _, spans = collect_macros("\\usepackage{hyperref}\n\\providecommand{\\url}[1]{\\texttt{#1}}")
        self.assertNotIn("url", macros)
        self.assertEqual(len(spans), 1)  # the definition is still cut from the text


class DeadCode(unittest.TestCase):
    def test_etoolbox_tests_inside_iffalse(self):
        self.assertEqual(drop_dead_code(r"a \iffalse x \iftoggle{t}{y}{z} w \fi b"), "a  b")
        self.assertEqual(drop_dead_code(r"a \iffalse \ifbool{t}{y}{z} \ifdefined\foo q\fi \else K \fi b"), "a  K  b")


class VerbatimDefs(unittest.TestCase):
    def test_newcommand_inside_verbatim_is_not_a_macro(self):
        macros, _, _ = collect_macros(
            r"\begin{verbatim}\newcommand{\jatsProbeFake}{not a macro}\end{verbatim}"
            r"\newcommand{\real}{ok}"
        )
        self.assertNotIn("jatsProbeFake", macros)
        self.assertIn("real", macros)


if __name__ == "__main__":
    unittest.main()
