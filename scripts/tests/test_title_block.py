r"""The typeset view of the title block (REVIEW_2026-12-14 section 13, item c1).

`typeset.printed_flat` expanded the body only. The arguments of the preamble's \title / \author / \date stand BEFORE
\begin{document}, and \maketitle prints them: a paper macro that prints a footnote or a \thanks there

    \newcommand{\mytitle}{A title\footnote{Funded by X.}}      \title{\mytitle}

printed a note the PDF and the XML hold and the written call site does not show, so the footnote plan did not number it
and the inventory did not count its text. `printed_title_block` expands the ARGUMENTS of these commands the way the body
is expanded (printing macros / environments only), and `title_scope_positions` no longer reads a note inside a
DEFINITION as a note at that place (the call site is). A paper without such macros reads byte for byte as before.
All offline, no model."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import counters as C  # noqa: E402
from src import facts, title_marks, typeset  # noqa: E402
from src.float_counters import float_source, footnote_label_plan, title_scope_positions  # noqa: E402
from src.texutil import split_document  # noqa: E402
from test_typeset import build  # noqa: E402


def setUpModule():
    facts.clear()
    typeset.register_digest(None)


def setUp_plan():
    C.clear()
    title_marks.register_pdf(None)


def paper(defs: str, front: str, body: str = "Text.") -> str:
    return "\\documentclass{article}\n" + defs + front + "\\begin{document}\n\\maketitle\n" + body + "\n\\end{document}\n"


MYTITLE = "\\newcommand{\\mytitle}{A title\\footnote{Funded by the Example Foundation.}}\n"
MYAUTH = "\\newcommand{\\auth}{Ada Example\\thanks{Example University.}}\n"


class View(unittest.TestCase):
    def test_a_note_a_macro_prints_in_the_title_is_in_the_view(self):
        tex = paper(MYTITLE, "\\title{\\mytitle}\\author{A}\\date{}\n")
        got = typeset.printed_title_block(tex)
        self.assertIn("\\title{A title\\footnote{Funded by the Example Foundation.}}", got)
        self.assertIn("\\newcommand{\\mytitle}", got)           # the definition stays as written
        self.assertEqual(split_document(got)[1], split_document(tex)[1])   # only the title block changed

    def test_author_and_date_and_a_bare_thanks_are_read_too(self):
        tex = paper(MYAUTH + "\\newcommand{\\today2}{Today\\footnote{Dated.}}\n",
                    "\\title{T}\\author[1]{\\auth}\\date{\\today2}\\thanks{\\auth}\n")
        got = typeset.printed_title_block(tex)
        self.assertIn("\\author[1]{Ada Example\\thanks{Example University.}}", got)
        self.assertIn("\\date{Today\\footnote{Dated.}}", got)
        self.assertIn("\\thanks{Ada Example\\thanks{Example University.}}", got)

    def test_an_environment_in_the_title_is_expanded_as_in_the_body(self):
        tex = paper("\\newenvironment{ack}{\\par A note\\footnote{Env note.}}{\\par}\n",
                    "\\title{\\begin{ack}T\\end{ack}}\\author{A}\n")
        self.assertIn("A note\\footnote{Env note.}", typeset.printed_title_block(tex))

    def test_identity_without_such_macros(self):
        tex = paper("\\newcommand{\\sh}[1]{\\textbf{#1}}\n", "\\title{A \\sh{plain} title\\footnote{Own note.}}\\author{A\\thanks{B}}\n")
        self.assertIs(typeset.printed_title_block(tex), tex)
        plain = paper("", "\\title{T}\\author{A}\n")
        self.assertIs(typeset.printed_title_block(plain), plain)
        self.assertEqual(typeset.printed_flat(plain, title_block=True), typeset.printed_flat(plain))

    def test_off_by_default(self):
        tex = paper(MYTITLE, "\\title{\\mytitle}\\author{A}\n")
        self.assertIn("\\title{\\mytitle}", typeset.printed_flat(tex))
        self.assertIn("\\title{A title\\footnote", typeset.printed_flat(tex, title_block=True))
        self.assertIn("\\title{A title\\footnote", float_source(tex))     # the float / footnote readers take the view

    def test_a_definition_that_defines_a_title_command_is_not_a_call(self):
        tex = paper("\\renewcommand{\\title}[1]{\\def\\x{#1}}\n\\newcommand{\\mytitle}{T\\footnote{n}}\n", "\\author{A}\n")
        self.assertIs(typeset.printed_title_block(tex), tex)

    def test_a_title_in_the_body_is_the_body_views(self):
        tex = "\\documentclass{article}\n" + MYTITLE + "\\begin{document}\n\\title{\\mytitle}\\maketitle\n\\end{document}\n"
        self.assertIn("\\title{A title\\footnote{Funded", typeset.printed_flat(tex))


class Plan(unittest.TestCase):
    def setUp(self):
        setUp_plan()

    def test_the_note_is_a_title_note_numbered_before_the_body(self):
        tex = paper(MYTITLE, "\\title{\\mytitle}\\author{A}\\date{}\n", "One\\footnote{Body one.} two\\footnote{Body two.}")
        plan = footnote_label_plan(tex)
        self.assertEqual(len(plan.title_labels), 1)            # the written call site shows none
        self.assertEqual(plan.main_labels, ["1", "2"])         # the body notes restart after \maketitle

    def test_thanks_in_an_author_macro_is_counted_once(self):
        """The definition holds the \thanks too: it is not a second note (the call site is the note)."""
        tex = paper(MYAUTH, "\\title{T}\\author{\\auth}\\date{}\n")
        self.assertEqual(len(footnote_label_plan(tex).title_labels), 1)
        twice = paper(MYAUTH, "\\title{T}\\author{\\auth \\and \\auth}\\date{}\n")
        self.assertEqual(len(footnote_label_plan(twice).title_labels), 2)

    def test_an_unused_definition_prints_no_note(self):
        tex = paper(MYAUTH + MYTITLE, "\\title{T}\\author{A}\\date{}\n")
        self.assertEqual(footnote_label_plan(tex).title_labels, [])

    def test_a_footnote_in_the_date_is_a_title_note(self):
        tex = paper("", "\\title{T}\\author{A}\\date{May\\footnote{Dated.}}\n")
        self.assertEqual(len(footnote_label_plan(tex).title_labels), 1)

    def test_the_positions_skip_definitions_only(self):
        src = "\\newcommand{\\a}{x\\thanks{n}}\\author{B\\thanks{m}}\\begin{document}\\maketitle"
        pos = title_scope_positions(src, src.index("\\maketitle"))
        self.assertEqual(len(pos), 1)
        self.assertTrue(src[pos[0]:].startswith("\\thanks{m}"))

    def test_a_paper_without_such_macros_has_the_plan_it_had(self):
        tex = paper("", "\\title{T\\footnote{t}}\\author{A\\thanks{B}}\\date{}\n", "x\\footnote{y}")
        plan = footnote_label_plan(tex)
        self.assertEqual((len(plan.title_labels), plan.main_labels), (2, ["1"]))


class Inventory(unittest.TestCase):
    def test_the_note_a_title_macro_prints_is_counted(self):
        inv = build(paper(MYTITLE, "\\title{\\mytitle}\\author{A}\n"))
        self.assertEqual(inv["footnotes"], 1)
        self.assertEqual(inv["footnote_texts"], ["Funded by the Example Foundation."])

    def test_the_written_title_note_is_counted_as_before(self):
        inv = build(paper("", "\\title{T\\footnote{Own note.}}\\author{A}\n"))
        self.assertEqual((inv["footnotes"], inv["footnote_texts"]), (1, ["Own note."]))

    def test_a_macro_used_in_title_and_body_is_two_notes(self):
        inv = build(paper(MYTITLE, "\\title{\\mytitle}\\author{A}\n", "Again \\mytitle ."))
        self.assertEqual(inv["footnotes"], 2)


if __name__ == "__main__":
    unittest.main()
