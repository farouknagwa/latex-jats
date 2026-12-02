"""links / CHK-10 judge "(n)" against the whole paragraph, with formulas as words.

Before 2 Dec 2026 links.py judged the text between two formulas only, so the caption of
2106.09685v2 ("either (1) $\\Delta W_q$, (2) $W_q$, or (3) a random matrix") had its three
enumerators linked to equations 67, 77 and 108, and CHK-10 (which read MathML text) caught
only one of them."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fidelity import check_enumerator_xrefs  # noqa: E402
from links import EQ_RE, block_context, enumerator_rule  # noqa: E402

F = '<inline-formula><alternatives><tex-math>W_q</tex-math></alternatives></inline-formula>'


def _judge(text: str, target: str) -> bool:
    m = next(m for m in EQ_RE.finditer(text) if m.group(0) == target)
    return enumerator_rule(text, m)


class BlockContext(unittest.TestCase):
    def test_slots_see_the_whole_paragraph_with_formulas_as_words(self):
        p = etree.fromstring(f"<caption><p>directions of either (1) {F}, (2) {F}, or (3) a random matrix.</p></caption>")
        para = p[0]
        full = "directions of either (1) X, (2) X, or (3) a random matrix."
        self.assertEqual(block_context(para, "text"), (full, 0))
        self.assertEqual(block_context(para[0], "tail"), (full, full.index(", (2)")))
        self.assertEqual(block_context(para[1], "tail"), (full, full.index(", or (3)")))
        self.assertEqual(block_context(para[1], "element"), (full, full.index("X, or")))

    def test_every_enumerator_of_the_run_is_recognised(self):
        p = etree.fromstring(f"<p>directions of either (1) {F}, (2) {F}, or (3) a random matrix.</p>")
        found = []
        for el, where in ((p, "text"), (p[0], "tail"), (p[1], "tail")):
            text, off = block_context(el, where)
            slot = el.text if where == "text" else el.tail
            for m in EQ_RE.finditer(slot):
                found.append(enumerator_rule(text, EQ_RE.match(text, off + m.start())))
        self.assertEqual(found, [True, True, True])

    def test_no_block_no_context(self):
        root = etree.fromstring("<sec><x>(1) a</x></sec>")
        self.assertIsNone(block_context(root[0], "text"))


class Rule(unittest.TestCase):
    def test_enumerators(self):
        self.assertTrue(_judge("We use three steps: (1) train, (2) test, and (3) deploy.", "(2)"))
        self.assertTrue(_judge("directions of either (1) X, (2) X, or (3) a random matrix.", "(1)"))

    def test_equations(self):
        self.assertFalse(_judge("By Eq. (4) and (5) we get", "(5)"))
        self.assertFalse(_judge("Lemma 6 implies formulas (26) and (27) below.", "(27)"))
        self.assertFalse(_judge("Lemma 6 implies formulas (26), (27) and (28) below.", "(28)"))


class Chk10(unittest.TestCase):
    def test_flags_enumerator_xref_in_split_paragraph(self):
        root = etree.fromstring(
            f'<article><body><p>either <xref ref-type="disp-formula" rid="d1">(1)</xref> {F}, '
            f'<xref ref-type="disp-formula" rid="d2">(2)</xref> {F}, or '
            f'<xref ref-type="disp-formula" rid="d3">(3)</xref> a random matrix.</p></body></article>')
        self.assertEqual(sorted(check_enumerator_xrefs(root)["data"]["bad"]),
                         ["(1) -> d1", "(2) -> d2", "(3) -> d3"])

    def test_bare_number_xref_inside_brackets(self):
        root = etree.fromstring('<article><body><p>steps: (<xref ref-type="disp-formula" rid="d1">1</xref>) train, '
                                '(2) test.</p></body></article>')
        self.assertEqual(check_enumerator_xrefs(root)["data"]["bad"], ["(1) -> d1"])

    def test_equation_reference_not_flagged(self):
        root = etree.fromstring('<article><body><p>formulas <xref ref-type="disp-formula" rid="d1">(26)</xref> and '
                                '<xref ref-type="disp-formula" rid="d2">(27)</xref> below.</p></body></article>')
        self.assertEqual(check_enumerator_xrefs(root)["data"]["bad"], [])


if __name__ == "__main__":
    unittest.main()
