"""\\footnotemark / \\footnotetext and footnote numbers (review 2 Dec 2026, 4.4 and 4.11).

Marks and texts pair in order (first mark, first text), or by their optional [n]; the counter
steps at \\footnote and \\footnotemark, never at \\footnotetext, which prints the current value
(2106.09685v2's lone \\footnotetext after \\maketitle prints "0" in the PDF). A \\footnote inside
\\author / \\title / \\thanks belongs to the title block and is not copied into the body."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from normalize import front_region_footnotes  # noqa: E402
from src.float_counters import footnote_label_plan  # noqa: E402
from src.latexfix import footnote_text  # noqa: E402

DOC = "\\documentclass{article}\n\\begin{document}\n\\maketitle\n%s\n\\end{document}"


class Pairing(unittest.TestCase):
    def test_first_mark_takes_first_text(self):
        out = footnote_text(r"Alpha\footnotemark{} and Beta\footnotemark{}. \addtocounter{footnote}{-1}"
                            r"\footnotetext{note for Alpha}\stepcounter{footnote}\footnotetext{note for Beta}")
        self.assertLess(out.index("note for Alpha"), out.index("Beta"))
        self.assertGreater(out.index("note for Beta"), out.index("Beta"))
        self.assertNotIn("footnotetext", out)

    def test_optional_numbers_pair(self):
        out = footnote_text(r"A\footnotemark[2] B\footnotemark[1] \footnotetext[1]{one}\footnotetext[2]{two}")
        self.assertEqual(out.split()[:2], [r"A\footnote{two}", r"B\footnote{one}"])

    def test_lone_text_stays_in_place(self):
        self.assertEqual(footnote_text(r"x \footnotetext{n} y"), r"x \footnote{n} y")


class Labels(unittest.TestCase):
    def test_counter_steps_at_marks(self):
        plan = footnote_label_plan(DOC % (
            r"Alpha\footnotemark{} and Beta\footnotemark{}."
            r"\addtocounter{footnote}{-1}\footnotetext{note for Alpha}"
            r"\addtocounter{footnote}{1}\footnotetext{note for Beta}"
            r"Gamma\footnote{note for Gamma}."))
        self.assertEqual(plan.main_labels, ["1", "2", "3"])

    def test_text_without_setup_keeps_its_mark_number(self):
        plan = footnote_label_plan(DOC % r"A\footnotemark{} B\footnotemark{} \footnotetext{a}\footnotetext{b} C\footnote{c}")
        self.assertEqual(plan.main_labels, ["1", "2", "3"])

    def test_lone_text_prints_current_value(self):
        # 2106.09685v2: \footnotetext{Compared to V1...} right after \maketitle; the PDF prints 0, then 1
        plan = footnote_label_plan(DOC % r"\footnotetext{Compared to V1.} Intro\footnote{While GPT-3.}")
        self.assertEqual(plan.main_labels, ["0", "1"])

    def test_stepcounter_counts(self):
        plan = footnote_label_plan(DOC % r"\stepcounter{footnote}A\footnote{a}")
        self.assertEqual(plan.main_labels, ["2"])


class FrontRegion(unittest.TestCase):
    def test_notes_inside_title_block_args_are_not_copied(self):
        front = (r"\title{T\footnote{title note}}\author{A\thanks{x\footnote{inner}} B\footnote{author note}}"
                 r"\maketitle \footnotetext{Compared to V1.}")
        self.assertEqual(front_region_footnotes(front), "\\footnote{Compared to V1.}\n\n")


if __name__ == "__main__":
    unittest.main()
