"""Script-only inline math ($^\\star$, $_{2}$) becomes JATS <sup>/<sub>, not a formula."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.jats_walk import Context, WalkResult, Walker  # noqa: E402
from src.script_marks import parse_script_only, script_only_mark  # noqa: E402

MML = '<mml:math xmlns:mml="http://www.w3.org/1998/Math/MathML" display="inline">'


def walk_inl(tex: str, mathml: str = "") -> str:
    tok = "XJATSINL0001X"
    ctx = Context(
        tokens={tok: {"kind": "INL", "tex": tex, "source": f"${tex}$", "env": "$"}},
        formulas={tok: {"mathml": mathml}} if mathml else {},
        ref_ids={}, image_names={}, raw_decisions={},
    )
    return Walker(ctx, WalkResult())._text(tok)


class ParseShape(unittest.TestCase):
    def test_simple_scripts(self):
        self.assertEqual(parse_script_only(r"^\star"), ("sup", r"\star"))
        self.assertEqual(parse_script_only("^*"), ("sup", "*"))
        self.assertEqual(parse_script_only(r"^\dagger"), ("sup", r"\dagger"))
        self.assertEqual(parse_script_only(r"^\circ"), ("sup", r"\circ"))
        self.assertEqual(parse_script_only("^{a}"), ("sup", "a"))
        self.assertEqual(parse_script_only("_{2}"), ("sub", "2"))

    def test_runs_and_empty_base(self):
        """REVIEW_2026-12-14 N8: one rule for 1-9 and 10+, lists, letters, charges, {}^{13}."""
        self.assertEqual(parse_script_only("^{12}"), ("sup", "12"))
        self.assertEqual(parse_script_only("^{1,2}"), ("sup", "1,2"))
        self.assertEqual(parse_script_only("^{1, 2, 3}"), ("sup", "1, 2, 3"))
        self.assertEqual(parse_script_only("_{10}"), ("sub", "10"))
        self.assertEqual(parse_script_only("{}^{13}"), ("sup", "13"))
        self.assertEqual(parse_script_only(r"^{\dagger}"), ("sup", r"\dagger"))
        self.assertEqual(parse_script_only("^{ab}"), ("sup", "ab"))
        self.assertEqual(parse_script_only("^{2+}"), ("sup", "2+"))
        self.assertEqual(parse_script_only("^-"), ("sup", "-"))

    def test_not_script_only(self):
        self.assertIsNone(parse_script_only("^{a+b}"))
        self.assertIsNone(parse_script_only(r"x^\star"))
        self.assertIsNone(parse_script_only(r"^\star x"))
        self.assertIsNone(parse_script_only(r"\circ"))
        self.assertIsNone(parse_script_only("x^2"))
        self.assertIsNone(parse_script_only("^12"))  # TeX raises only the 1
        self.assertIsNone(parse_script_only(r"^{\alpha}"))
        self.assertIsNone(parse_script_only("^{1}_{2}"))
        self.assertIsNone(parse_script_only(""))


class Glyph(unittest.TestCase):
    def test_ascii_needs_no_mathml(self):
        self.assertEqual(script_only_mark("^*"), ("sup", "*"))
        self.assertEqual(script_only_mark("^{a}"), ("sup", "<italic>a</italic>"))
        self.assertEqual(script_only_mark("^{1a}"), ("sup", "1<italic>a</italic>"))
        self.assertEqual(script_only_mark("^{1, 2}"), ("sup", "1,2"))
        self.assertEqual(script_only_mark("^{-}"), ("sup", "\u2212"))
        self.assertEqual(script_only_mark("_{2}"), ("sub", "2"))

    def test_command_needs_mathml(self):
        self.assertIsNone(script_only_mark(r"^\star"))
        self.assertEqual(
            script_only_mark(r"^\star", f"{MML}<mml:mo>⋆</mml:mo></mml:math>"),
            ("sup", "⋆"),
        )
        self.assertEqual(
            script_only_mark(r"^\circ", f"{MML}<mml:mo>∘</mml:mo></mml:math>"),
            ("sup", "∘"),
        )


class WalkerEmits(unittest.TestCase):
    def test_star_is_sup(self):
        xml = walk_inl(r"^\star", f"{MML}<mml:mo>⋆</mml:mo></mml:math>")
        self.assertEqual(xml, '<sup id="inl0001">⋆</sup>')
        self.assertNotIn("inline-formula", xml)
        self.assertNotIn("tex-math", xml)

    def test_circ_dagger_degree(self):
        xml = walk_inl(r"^\dagger", f"{MML}<mml:mo>†</mml:mo></mml:math>")
        self.assertEqual(xml, '<sup id="inl0001">†</sup>')

    def test_sub_two(self):
        self.assertEqual(walk_inl("_{2}"), '<sub id="inl0001">2</sub>')

    def test_letter_sup(self):
        self.assertEqual(walk_inl("^{a}"), '<sup id="inl0001"><italic>a</italic></sup>')

    def test_multi_digit_and_list_marks(self):
        self.assertEqual(walk_inl("^{12}"), '<sup id="inl0001">12</sup>')
        self.assertEqual(walk_inl("^{1,2}"), '<sup id="inl0001">1,2</sup>')
        self.assertEqual(walk_inl("_{10}"), '<sub id="inl0001">10</sub>')
        self.assertEqual(walk_inl("{}^{13}"), '<sup id="inl0001">13</sup>')
        self.assertEqual(walk_inl(r"^{\dagger}", f"{MML}<mml:mo>†</mml:mo></mml:math>"), '<sup id="inl0001">†</sup>')

    def test_real_math_stays_formula(self):
        xml = walk_inl("x^2", f"{MML}<mml:msup><mml:mi>x</mml:mi><mml:mn>2</mml:mn></mml:msup></mml:math>")
        self.assertIn("inline-formula", xml)

    def test_asterisk(self):
        self.assertEqual(walk_inl("^*"), '<sup id="inl0001">*</sup>')

    def test_expression_stays_formula(self):
        xml = walk_inl("^{a+b}", f"{MML}<mml:msup><mml:mi>a</mml:mi><mml:mi>b</mml:mi></mml:msup></mml:math>")
        self.assertIn("inline-formula", xml)
        self.assertNotIn("<sup", xml)

    def test_base_stays_formula(self):
        xml = walk_inl(r"x^\star", f"{MML}<mml:msup><mml:mi>x</mml:mi><mml:mo>⋆</mml:mo></mml:msup></mml:math>")
        self.assertIn("inline-formula", xml)
        self.assertNotIn("<sup", xml)

    def test_operator_circ_stays_formula(self):
        xml = walk_inl(r"\circ", f"{MML}<mml:mo>∘</mml:mo></mml:math>")
        self.assertIn("inline-formula", xml)


class IntegritySlots(unittest.TestCase):
    def test_sup_is_qqmath_and_tail_stays(self):
        from src.integrity import _ancestor_script_mark, _xml_order_tokens
        cell = etree.fromstring(
            '<td>RNNsearch-50<sup id="inl0124">⋆</sup> was trained</td>'
        )
        words = _xml_order_tokens(cell)
        self.assertIn("qqmath", words)
        self.assertIn("was", words)
        self.assertIn("trained", words)
        texts = cell.xpath(".//text()")
        insides = [t for t in texts if _ancestor_script_mark(t)]
        self.assertEqual([str(t) for t in insides], ["⋆"])
        self.assertFalse(_ancestor_script_mark([t for t in texts if t.is_tail][0]))


class FidelityPlacement(unittest.TestCase):
    """The real fidelity.formula_placement (review 2026-12-14 N6, N11)."""

    @staticmethod
    def place(xml: str, tex: str):
        import fidelity
        root = etree.fromstring(f"<article><body><p>{xml}</p></body></article>".encode("utf-8"))
        return fidelity.formula_placement(root, {"XJATSINL0001X": {"kind": "INL", "tex": tex}})

    def test_mark_placed_and_matches_source(self):
        self.assertEqual(self.place('RNNsearch-50<sup id="inl0001">⋆</sup>', r"^\star"), ([], [], [], 0))
        self.assertEqual(self.place('<sup id="inl0001">1,2</sup>', "^{1,2}"), ([], [], [], 0))
        self.assertEqual(self.place('<sup id="inl0001">13</sup>C', "{}^{13}"), ([], [], [], 0))
        self.assertEqual(self.place('<sup id="inl0001"><italic>a</italic></sup>', "^{a}"), ([], [], [], 0))

    def test_mark_text_or_direction_wrong_is_changed(self):
        changed = ["XJATSINL0001X"]
        self.assertEqual(self.place('<sup id="inl0001">12</sup>', "^{13}")[1], changed)
        self.assertEqual(self.place('<sub id="inl0001">2</sub>', "^{2}")[1], changed)
        self.assertEqual(self.place('<sup id="inl0001">a</sup>', "^{a}")[1], changed)  # lost italic
        self.assertEqual(self.place('<sup id="inl0001">†</sup>', r"^\star")[1], changed)

    def test_formula_that_lost_tex_math_is_changed(self):
        self.assertEqual(self.place('<inline-formula id="inl0001"/>', "x^2")[1], ["XJATSINL0001X"])
        self.assertEqual(self.place('<inline-formula id="inl0001"><tex-math>x^2</tex-math></inline-formula>', "x^2"),
                         ([], [], [], 0))

    def test_title_counts_script_marks(self):
        """N7: \\section{CO$_2$ capture} has one formula in its JATS title."""
        import fidelity
        title = etree.fromstring('<title>CO<sub id="inl0003">2</sub> capture</title>')
        self.assertEqual(fidelity.title_formula_count(title), 1)
        self.assertEqual(fidelity.title_formula_count(etree.fromstring("<title>x<sup>2</sup></title>")), 0)


if __name__ == "__main__":
    unittest.main()
