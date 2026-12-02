import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import body  # noqa: E402
from src.jats_walk import Context  # noqa: E402

TOK = {"XJATSINL0001X": {"kind": "INL", "tex": "x", "source": "$x$", "env": "$"}}


def ctx():
    return Context(tokens=TOK, formulas={"XJATSINL0001X": {"tex_for_mathml": "x", "mathml": "<mml:math><mml:mi>x</mml:mi></mml:math>"}},
                   ref_ids={}, image_names={}, raw_decisions={})


class LayoutOnly(unittest.TestCase):
    def test_spacing_grouping_lengths(self):
        for t in [r"\quad ", r"\qquad", r"\;", r"\,", r"\!", r"\:", r"\enspace", r"\hspace{2em}", r"\hfill",
                  r"\begingroup", r"\endgroup", r"\setlength{\tabcolsep}{3pt}", r"\addtolength{\tabcolsep}{-4pt}",
                  r"\addtolength{\textwidth}{2\offsetpage}", r"\newlength{\saved}", r"\setlength{\saved}{\tabcolsep}",
                  r"\eject  ", r"\hbadness=10000", r"\tabcolsep=3pt", r"\arraybackslash", r"\protected",
                  r"\fontsize{6pt}{1pt}", r"\color{gray}", r"\bibliographystyle{alpha}", r"\setcounter{section}{1}"]:
            self.assertTrue(body.layout_only(t), t)

    def test_words_or_unknown_commands_are_not_layout(self):
        for t in [r"\quad text", r"\hbox", r"\appendixpage", r"\if ", r"\numtablestyle", r"\textendash",
                  r"\setlength{\tabcolsep}{3pt} Results", "{}", ""]:
            self.assertFalse(body.layout_only(t), t)


class StripEdges(unittest.TestCase):
    def test_strip(self):
        self.assertEqual(body.strip_edges(r"\quad {XJATSINL0001X Sample minibatch.}"), "XJATSINL0001X Sample minibatch.")
        self.assertEqual(body.strip_edges(r"\noindent {\bf Case II.}"), r"\bf Case II.")
        self.assertEqual(body.strip_edges(r"\hspace{1em}{a} \;"), "a")
        self.assertEqual(body.strip_edges(r"{a} {b}"), "{a} {b}")  # not one group
        self.assertEqual(body.strip_edges(r"a\\ "), r"a\\")  # a line break is not spacing to strip
        self.assertEqual(body.strip_edges(r"\foo{a}"), r"\foo{a}")


class RuleDecision(unittest.TestCase):
    def test_spacing_around_readable_latex(self):
        d = body.rule_decision({"key": "k1", "kind": "inline", "text": r"\quad {XJATSINL0001X Sample minibatch.}"}, ctx())
        self.assertEqual((d["action"], d["by"], d["value"]), ("latex", "rule", "XJATSINL0001X Sample minibatch."))
        self.assertIn("Sample minibatch.", d["xml"])
        self.assertIn("inline-formula", d["xml"])

    def test_layout_dropped(self):
        d = body.rule_decision({"key": "k2", "kind": "inline", "text": r"\begingroup"}, ctx())
        self.assertEqual(d["action"], "drop")

    def test_unreadable_rest_goes_to_model(self):
        self.assertIsNone(body.rule_decision({"key": "k3", "kind": "inline", "text": r"\quad {\weirdmacro{x} text}"}, ctx()))
        self.assertIsNone(body.rule_decision({"key": "k4", "kind": "inline", "text": r"\appendixpage"}, ctx()))

    def test_box_rule_kept(self):
        d = body.rule_decision({"key": "k5", "kind": "inline", "text": r"\mbox{(soft-)search}"}, ctx())
        self.assertEqual((d["action"], d["value"]), ("xml", "(soft-)search"))

    def test_textls_rule(self):
        d = body.rule_decision(
            {"key": "k6", "kind": "inline", "text": r"\textls[200]{SPACED WORDS}"}, ctx())
        self.assertEqual((d["action"], d["value"], d["by"]), ("xml", "SPACED WORDS", "rule"))

    def test_lsstyle_strip_then_rule(self):
        self.assertEqual(body.strip_edges(r"{\lsstyle SPACED}"), "SPACED")
        d = body.rule_decision({"key": "k7", "kind": "inline", "text": r"{\lsstyle SPACED}"}, ctx())
        self.assertEqual(d["by"], "rule")
        self.assertEqual(d["action"], "latex")


if __name__ == "__main__":
    unittest.main()
