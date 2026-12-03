"""CP1 N-14: bib $...$ spans emitted as inline-formula/tex-math only (no MathML)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from assemble import emit_with_ref_math, mixed_citation, ref_math_inners  # noqa: E402


class RefMathN14Test(unittest.TestCase):
    def test_ref_math_inners_dollar_spans(self):
        self.assertEqual(
            ref_math_inners(r"A. B. {\it Maps to $\mathbb R^4$}."),
            [r"\mathbb R^4"],
        )

    def test_article_title_wraps_tex_math_only(self):
        ref = {
            "id": "r1",
            "key": "c",
            "latex": r"\bibitem{c} A. B. {\it Maps to $\mathbb R^4$}.",
            "text": r"A. B. Maps to \mathbb R^4.",
            "segments": [
                {"text": "A. B. ", "field": "none", "person": 0},
                {"text": r"Maps to \mathbb R^4", "field": "article-title", "person": 0},
                {"text": ".", "field": "none", "person": 0},
            ],
        }
        xml = mixed_citation(ref, {})
        self.assertIn("<article-title>", xml)
        self.assertIn("<inline-formula id=\"r1-rm1\">", xml)
        self.assertIn("<tex-math id=\"r1-rm1-tex\"><![CDATA[\\mathbb R^4]]></tex-math>", xml)
        self.assertNotIn("mml:math", xml)
        self.assertNotIn("<math", xml)
        # prose around the formula
        self.assertIn(">Maps to <inline-formula", xml)

    def test_k_in_mackay_is_not_math(self):
        xml = emit_with_ref_math("Mackay", ["k"], "r1", [0])
        self.assertEqual(xml, "Mackay")
        self.assertNotIn("inline-formula", xml)

    def test_standalone_k_is_math(self):
        xml = emit_with_ref_math("use k here", ["k"], "r1", [0])
        self.assertIn("<inline-formula", xml)
        self.assertIn("<![CDATA[k]]>", xml)

    def test_suffix_of_a_word_is_not_math(self):
        xml = emit_with_ref_math("Mackay", ["ay"], "r1", [0])
        self.assertEqual(xml, "Mackay")


def test_mixed_citation_compare_text_unwraps_pmc_doc():
    """Fidelity compare must see the raw TeX, not the PMC documentclass wrapper."""
    from fidelity import mixed_citation_compare_text
    from src.texutil import TEX_DOC_HEAD, TEX_DOC_TAIL
    from lxml import etree
    inner = r"\mathbb R^4"
    # Mirror formula_ids / wrap_tex_xml: HEAD + $ + body + $ + TAIL
    wrapped = f"{TEX_DOC_HEAD}${inner}${TEX_DOC_TAIL}"
    xml = (
        f"<mixed-citation>to "
        f'<inline-formula id="rf1"><tex-math id="rf1-tex">{wrapped}</tex-math></inline-formula>'
        f". Topology</mixed-citation>"
    )
    mc = etree.fromstring(xml)
    got = mixed_citation_compare_text(mc)
    assert got == f"to {inner}. Topology", repr(got)
    assert "documentclass" in "".join(mc.itertext())


if __name__ == "__main__":
    unittest.main()

