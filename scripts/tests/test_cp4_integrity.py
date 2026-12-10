"""CP4: enriched CHK-02/04/07/11 — promotions and FP guards."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.integrity import (  # noqa: E402
    _tex_numbers_structure_aware,
    _strip_math_overlays,
    check_float_units,
    check_mathml_numbers,
    check_order,
    check_sec_membership,
)


class TestChk02Enriched(unittest.TestCase):
    def test_caption_bag_ok_with_wrapfigure(self):
        xml = b"""<article><body>
          <fig id="f1"><caption><p>A cat sat</p></caption></fig>
        </body></article>"""
        root = etree.fromstring(xml)
        flat = r"\begin{wrapfigure}{r}{0.3\textwidth}\caption{A cat sat}\end{wrapfigure}"
        r = check_order(root, flat, as_error=True)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["order_deletions"], 0)

    def test_caption_sequence_swap_errors(self):
        xml = b"""<article><body>
          <fig id="f1"><caption><p>omega before alpha in this caption only</p></caption></fig>
        </body></article>"""
        root = etree.fromstring(xml)
        flat = r"\begin{figure}\caption{alpha before omega in this caption only}\end{figure}"
        r = check_order(root, flat, as_error=True)
        self.assertFalse(r["ok"], r)
        self.assertGreater(r["data"]["order_by_segment"].get("float:caption0", 0), 0)

    def test_caption_sequence_identical_ok(self):
        xml = b"""<article><body>
          <fig id="f1"><caption><p>alpha before omega in this caption only</p></caption></fig>
        </body></article>"""
        root = etree.fromstring(xml)
        flat = r"\begin{figure}\caption{alpha before omega in this caption only}\end{figure}"
        r = check_order(root, flat, as_error=True)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["order_by_segment"].get("float:caption0", 0), 0)

    def test_appendix_disp_label_mapped_ok(self):
        xml = b"""<article><body>
          <disp-formula id="disp1"/>
        </body>
        <back><app><disp-formula id="disp0177"/></app></back></article>"""
        root = etree.fromstring(xml)
        flat = (
            r"\begin{equation}\label{eq:body}x\end{equation}"
            r"\begin{equation}\label{eq:annotation}y\end{equation}"
        )
        labels = {
            "eq:body": {"id": "disp1", "type": "disp-formula"},
            "eq:annotation": {"id": "disp0177", "type": "disp-formula"},
        }
        r = check_order(root, flat, labels=labels, as_error=True)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["order_by_segment"].get("main_unmapped_labels", 0), 0)

    def test_two_labels_on_one_align_ok(self):
        """Two \\label's in one align share one disp-formula id (2610.35037 eq:valsom)."""
        xml = b"""<article><body>
          <disp-formula id="disp0151"/>
        </body></article>"""
        root = etree.fromstring(xml)
        flat = (
            r"\begin{align}\label{eq:inesommevaluation}x\\"
            r"y\label{eq:valsom}\end{align}"
        )
        labels = {
            "eq:inesommevaluation": {"id": "disp0151", "type": "disp-formula"},
            "eq:valsom": {"id": "disp0151", "type": "disp-formula"},
        }
        r = check_order(root, flat, labels=labels, as_error=True)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["order_by_segment"].get("main_unmapped_labels", 0), 0)

    def test_unmapped_display_label_errors(self):
        xml = b"""<article><body><disp-formula id="disp1"/></body></article>"""
        root = etree.fromstring(xml)
        flat = (
            r"\begin{equation}\label{eq:body}x\end{equation}"
            r"\begin{equation}\label{eq:dropped}y\end{equation}"
        )
        labels = {"eq:body": {"id": "disp1", "type": "disp-formula"}}
        r = check_order(root, flat, labels=labels, as_error=True)
        self.assertFalse(r["ok"], r)
        self.assertGreater(r["data"]["order_by_segment"].get("main_unmapped_labels", 0), 0)

    def test_caption_missing_word_errors(self):
        xml = b"""<article><body>
          <fig id="f1"><caption><p>A cat</p></caption></fig>
        </body></article>"""
        root = etree.fromstring(xml)
        flat = r"\begin{figure}\caption{A cat sat on the mat}\end{figure}"
        r = check_order(root, flat, as_error=True)
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["level"], "error")

    def test_formula_order_with_labels_map(self):
        xml = b"""<article><body>
          <disp-formula id="disp1"/><disp-formula id="disp2"/>
        </body></article>"""
        root = etree.fromstring(xml)
        flat = (
            r"\begin{equation}\label{eq:a}x\end{equation}"
            r"\begin{equation}\label{eq:b}y\end{equation}"
        )
        labels = {
            "eq:a": {"id": "disp1", "type": "disp-formula"},
            "eq:b": {"id": "disp2", "type": "disp-formula"},
        }
        r = check_order(root, flat, labels=labels, as_error=True)
        self.assertTrue(r["ok"], r)

    def test_formula_order_swap_errors(self):
        xml = b"""<article><body>
          <disp-formula id="disp2"/><disp-formula id="disp1"/>
        </body></article>"""
        root = etree.fromstring(xml)
        flat = (
            r"\begin{equation}\label{eq:a}x\end{equation}"
            r"\begin{equation}\label{eq:b}y\end{equation}"
        )
        labels = {
            "eq:a": {"id": "disp1", "type": "disp-formula"},
            "eq:b": {"id": "disp2", "type": "disp-formula"},
        }
        r = check_order(root, flat, labels=labels, as_error=True)
        self.assertFalse(r["ok"])

    def test_main_prose_sentence_swap_errors(self):
        """CHK-02 full order: swapped body sentences are order deletions (error)."""
        xml = b"""<article><body><sec><title>Intro</title>
          <p>Second sentence here.</p><p>First sentence here.</p>
        </sec></body></article>"""
        root = etree.fromstring(xml)
        flat = (
            r"\section{Intro} First sentence here. Second sentence here."
        )
        r = check_order(root, flat, as_error=True)
        self.assertFalse(r["ok"], r)
        self.assertGreater(r["data"]["order_by_segment"].get("main_prose", 0), 0)
        self.assertEqual(r["data"]["level"], "error")

    def test_main_prose_ack_cut_no_false_positive(self):
        """Ack in source + <ack> in XML must not inflate main_prose deletions."""
        xml = b"""<article><body><sec><title>Intro</title>
          <p>Hello world body text.</p>
        </sec></body>
        <back><ack><title>Acknowledgements</title>
          <p>We thank Alice for comments.</p>
        </ack></back></article>"""
        root = etree.fromstring(xml)
        flat = (
            r"\section{Intro} Hello world body text. "
            r"\section{Acknowledgements} We thank Alice for comments."
        )
        r = check_order(root, flat, as_error=True)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["order_by_segment"].get("main_prose", 0), 0)
        self.assertEqual(r["data"]["order_by_segment"].get("ack", 0), 0)

    def test_ack_order_swap_errors_when_xml_has_ack(self):
        xml = b"""<article><body><sec><title>Intro</title>
          <p>Body only.</p></sec></body>
        <back><ack><title>Acknowledgements</title>
          <p>Second thanks. First thanks.</p>
        </ack></back></article>"""
        root = etree.fromstring(xml)
        flat = (
            r"\section{Intro} Body only. "
            r"\section{Acknowledgements} First thanks. Second thanks."
        )
        r = check_order(root, flat, as_error=True)
        self.assertFalse(r["ok"], r)
        self.assertGreater(r["data"]["order_by_segment"].get("ack", 0), 0)


class TestChk04Cells(unittest.TestCase):
    def test_cell_bag_pass(self):
        xml = b"""<article><body><table-wrap><table>
          <tr><td>alpha</td><td>beta</td></tr>
        </table></table-wrap></body></article>"""
        root = etree.fromstring(xml)
        flat = r"\begin{table}\begin{tabular}{cc} alpha & beta \end{tabular}\end{table}"
        r = check_float_units(root, flat, cells_as_error=True)
        self.assertTrue(r["ok"], r)

    def test_cell_bag_missing_errors(self):
        xml = b"""<article><body><table-wrap><table>
          <tr><td>alpha</td></tr>
        </table></table-wrap></body></article>"""
        root = etree.fromstring(xml)
        flat = r"\begin{table}\begin{tabular}{cc} alpha & beta \end{tabular}\end{table}"
        r = check_float_units(root, flat, cells_as_error=True)
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["level"], "error")
        self.assertTrue(r["data"]["table_cells_failed"])


class TestChk07Ordered(unittest.TestCase):
    def test_nested_sub_before_sup(self):
        self.assertEqual(
            _tex_numbers_structure_aware(r"T^1_{A_1^2A_2}"),
            ["1", "2", "2", "1"],
        )

    def test_overlay_stripped(self):
        self.assertEqual(_strip_math_overlays(r"\overset{12}{M}"), "{M}")
        self.assertEqual(_tex_numbers_structure_aware(r"\overset{12}{M}"), [])

    def test_ordered_mismatch_errors(self):
        xml = (
            b'<article xmlns:mml="http://www.w3.org/1998/Math/MathML"><body>'
            b"<alternatives><tex-math>T^1_{A_1^2A_2}</tex-math>"
            b"<mml:math>"
            b"<mml:mn>1</mml:mn><mml:mn>1</mml:mn><mml:mn>2</mml:mn><mml:mn>2</mml:mn>"
            b"</mml:math></alternatives></body></article>"
        )
        root = etree.fromstring(xml)
        r = check_mathml_numbers(root, ordered_as_error=True)
        self.assertFalse(r["ok"], r)
        self.assertTrue(r["data"]["ordered_warn"] or r["data"]["ordered_failed"])

    def test_correct_nested_passes(self):
        xml = (
            b'<article xmlns:mml="http://www.w3.org/1998/Math/MathML"><body>'
            b"<alternatives><tex-math>T^1_{A_1^2A_2}</tex-math>"
            b"<mml:math><mml:msubsup><mml:mi>T</mml:mi>"
            b"<mml:mrow>"
            b"<mml:msubsup><mml:mi>A</mml:mi><mml:mn>1</mml:mn><mml:mn>2</mml:mn></mml:msubsup>"
            b"<mml:msub><mml:mi>A</mml:mi><mml:mn>2</mml:mn></mml:msub>"
            b"</mml:mrow><mml:mn>1</mml:mn></mml:msubsup></mml:math>"
            b"</alternatives></body></article>"
        )
        root = etree.fromstring(xml)
        r = check_mathml_numbers(root, ordered_as_error=True)
        self.assertTrue(r["ok"], r)


class TestChk11Membership(unittest.TestCase):
    def test_mismatch_is_error(self):
        xml = b"""<article><body><sec><title>Intro</title><p>Hi</p></sec></body></article>"""
        root = etree.fromstring(xml)
        structure = {"headings": [
            {"id": "h1", "title": "Intro", "title_latex": "Intro", "role": "section", "level": 1},
            {"id": "h2", "title": "Missing Section Title Here", "title_latex": "Missing Section Title Here",
             "role": "section", "level": 1},
        ]}
        r = check_sec_membership("", root, structure=structure)
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["level"], "error")
        self.assertTrue(r["data"]["missing"])

    def test_matching_is_ok(self):
        xml = b"""<article><body><sec><title>Intro</title><p>Hi</p></sec></body></article>"""
        root = etree.fromstring(xml)
        structure = {"headings": [
            {"id": "h1", "title": "Intro", "title_latex": "Intro", "role": "section", "level": 1},
        ]}
        r = check_sec_membership("", root, structure=structure)
        self.assertTrue(r["ok"])
        self.assertEqual(r["data"]["level"], "info")


if __name__ == "__main__":
    unittest.main()
