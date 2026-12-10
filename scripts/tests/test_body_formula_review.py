"""Raw nodes, formulas and prompts (review 2 Dec 2026, review_body extras).

- A raw node answered `latex` keeps its \\label: the sub-walker gives it to what encloses the
  node, and convert_latex fails on a label it cannot place.
- The body_raw prompt's own examples pass the word check.
- {}^{14}C after an operator is a prescript of C (mmultiscripts), not a superscript of "=".
- pandoc_batch: one formula pandoc cannot read does not lose the MathML of the others.
- box_content: \\raisebox without its lift argument is not read as a box."""
from __future__ import annotations

import os
import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("LATEX_JATS_NO_MODEL", "1")

import body  # noqa: E402
import formulas  # noqa: E402
from src.jats_walk import Context, Walker, WalkResult, raw_key, raw_key_exact  # noqa: E402
from src.pandoc_ast import parse_latex  # noqa: E402

HAVE_PANDOC = shutil.which("pandoc") is not None
PROMPT = Path(__file__).resolve().parents[2] / "prompts" / "body_raw" / "core.md"


def _walk(body_tex: str, tokens: dict, decisions: dict) -> tuple[str, WalkResult]:
    ctx = Context(tokens=tokens, formulas={}, ref_ids={}, raw_decisions=decisions, image_names={})
    res = WalkResult()
    xml = Walker(ctx, res).body(parse_latex("\\documentclass{article}\\begin{document}\n" + body_tex
                                            + "\n\\end{document}")["blocks"])
    return xml, res


@unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
class RawLatexLabel(unittest.TestCase):
    TOKENS = {"XJATSHEAD0001X": {"kind": "HEAD", "heading": "h1", "label": "1", "role": "section", "level": 1},
              "XJATSLABEL0002X": {"kind": "LABEL", "key": "box1"}}
    BODY = "\\section{XJATSHEAD0001X Intro}\nPara.\n\n\\begin{mybox}Boxed words hereXJATSLABEL0002X\\end{mybox}\n"
    RAW = "\\begin{mybox}Boxed words hereXJATSLABEL0002X\\end{mybox}"

    def test_label_of_latex_decision_binds_to_section(self):
        key = raw_key("block", "latex", self.RAW)
        _xml, res = _walk(self.BODY, self.TOKENS, {key: {"action": "latex", "value": "Boxed words hereXJATSLABEL0002X"}})
        self.assertEqual(res.labels["box1"]["id"], "sec1")
        self.assertFalse([p for p in res.problems if "label" in p])

    def test_convert_latex_places_the_label(self):
        ctx = Context(tokens=self.TOKENS, formulas={}, ref_ids={}, raw_decisions={}, image_names={})
        xml, problems = body.convert_latex("Boxed words hereXJATSLABEL0002X", "block", ctx, "k", self.RAW)
        self.assertEqual(problems, [])
        self.assertIn("Boxed words here", xml)

    def test_convert_latex_fails_when_the_label_is_lost(self):
        ctx = Context(tokens=self.TOKENS, formulas={}, ref_ids={}, raw_decisions={}, image_names={})
        _xml, problems = body.convert_latex("Boxed words here", "block", ctx, "k", self.RAW)
        self.assertTrue(any("XJATSLABEL0002X" in p for p in problems))


class PromptExamples(unittest.TestCase):
    def test_latex_examples_pass_the_word_check(self):
        text = PROMPT.read_text(encoding="utf-8")
        self.assertNotIn("Theorem 1.", text)  # an invented label word fails "extra words"
        self.assertEqual(body.decision_problems(r"\textls{word}", "word", "text"), [])
        self.assertEqual(body.decision_problems(r"\ldots", "…", "text"), [])
        self.assertEqual(body.decision_problems(r"\begin{mylist}\myitem one \myitem two\end{mylist}",
                                                r"\begin{itemize}\item one \item two\end{itemize}", "latex"), [])
        self.assertEqual(body.decision_problems(r"\begin{mybox}Every map is continuous.\end{mybox}",
                                                "Every map is continuous.", "latex"), [])


class BoxContent(unittest.TestCase):
    def test_raisebox_needs_its_lift(self):
        self.assertEqual(body.box_content(r"\raisebox{0.05em}{word}"), "word")
        self.assertIsNone(body.box_content(r"\raisebox"))


@unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
class Formulas(unittest.TestCase):
    def test_prescript_after_operator(self):
        out = formulas.pandoc_batch([("A", r"m = {}^{14}\mathrm{C}", False)])["A"]
        self.assertIn("<mml:mo>=</mml:mo><mml:mmultiscripts>", out)
        self.assertNotIn("<mml:msup><mml:mrow><mml:mo>=", out)

    def test_script_after_closing_bracket_unchanged(self):
        out = formulas.pandoc_batch([("A", r"(a+b)^{2}", False)])["A"]
        self.assertNotIn("mmultiscripts", out)

    def test_one_bad_formula_keeps_the_others(self):
        for bad in ("{", "}"):
            out = formulas.pandoc_batch([("ok1", "a+b", False), ("bad", bad, False), ("ok2", "c+d", True)])
            self.assertEqual(sorted(out), ["ok1", "ok2"], bad)


class RawKeyWhitespace(unittest.TestCase):
    def test_collapsed_whitespace_shares_the_key(self):
        a = raw_key("block", "latex", "\\begin{description}\n  \\item x\n\\end{description}")
        b = raw_key("block", "latex", "\\begin{description} \\item x \\end{description}")
        self.assertEqual(a, b)
        self.assertNotEqual(a, raw_key_exact("block", "latex",
                                             "\\begin{description}\n  \\item x\n\\end{description}"))

    def test_old_exact_key_is_copied_onto_the_new_key(self):
        text = "\\begin{description}\n  \\item x\n\\end{description}"
        old = raw_key_exact("block", "latex", text)
        ctx = Context(tokens={}, formulas={}, ref_ids={},
                      raw_decisions={old: {"action": "drop"}}, image_names={})
        res = WalkResult()
        w = Walker(ctx, res)
        self.assertEqual(w._raw("block", "latex", text), "")
        self.assertIn(raw_key("block", "latex", text), ctx.raw_decisions)


if __name__ == "__main__":
    unittest.main()
