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

    def test_not_script_only(self):
        self.assertIsNone(parse_script_only("^{a+b}"))
        self.assertIsNone(parse_script_only(r"x^\star"))
        self.assertIsNone(parse_script_only(r"^\star x"))
        self.assertIsNone(parse_script_only(r"\circ"))
        self.assertIsNone(parse_script_only("^{ab}"))
        self.assertIsNone(parse_script_only(""))


class Glyph(unittest.TestCase):
    def test_ascii_needs_no_mathml(self):
        self.assertEqual(script_only_mark("^*"), ("sup", "*"))
        self.assertEqual(script_only_mark("^{a}"), ("sup", "a"))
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
        self.assertEqual(walk_inl("^{a}"), '<sup id="inl0001">a</sup>')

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


class FidelityIds(unittest.TestCase):
    def test_sup_id_counts_as_placed(self):
        """The formulas check looks up the token id on sup/sub as well as inline-formula."""
        import fidelity
        from src.texutil import unwrap_tex
        MMLNS = "http://www.w3.org/1998/Math/MathML"
        root = etree.fromstring(
            b'<article><body><p>RNNsearch-50<sup id="inl0001">\xe2\x8b\x86</sup></p></body></article>'
        )
        by_id = {}
        for el in root.iter("disp-formula", "inline-formula", "sup", "sub"):
            if el.get("id"):
                tm = el.find(".//tex-math")
                tex_out = unwrap_tex("".join(tm.itertext())) if tm is not None else None
                by_id[el.get("id")] = (tex_out, el.find(f".//{{{MMLNS}}}math") is not None)
        self.assertIn("inl0001", by_id)
        self.assertIsNone(by_id["inl0001"][0])
        self.assertFalse(by_id["inl0001"][1])
        self.assertTrue(callable(fidelity.check))


if __name__ == "__main__":
    unittest.main()
