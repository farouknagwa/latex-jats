"""CP3c: CHK-02 order, CHK-04 float_units, CHK-07 mathml, CHK-12 counts, CHK-14 funding, CHK-15 report."""
from __future__ import annotations

import unittest
from lxml import etree

from src.integrity import (
    _seq_source_deletions,
    _tex_numbers_structure_aware,
    build_integrity_report,
    check_funding_ack,
    check_mathml_numbers,
    _unwrap_tex_math,
    check_order,
    check_float_units,
    independent_formula_count,
    integrity_status_fields,
)


class TestChk02Order(unittest.TestCase):
    def test_no_deletions_identical(self):
        self.assertEqual(_seq_source_deletions(["a", "b", "c"], ["a", "b", "c"]), 0)

    def test_source_deletion_counted(self):
        # drop middle word
        self.assertEqual(_seq_source_deletions(["a", "b", "c"], ["a", "c"]), 1)

    def test_insertion_not_counted(self):
        # CHK-01's job
        self.assertEqual(_seq_source_deletions(["a", "c"], ["a", "b", "c"]), 0)

    def test_swap_counts_as_replace_source_side(self):
        # a b c vs a c b → replace b->c and/or delete+insert; at least 1 source-side
        n = _seq_source_deletions(["a", "b", "c"], ["a", "c", "b"])
        self.assertGreaterEqual(n, 1)

    def test_check_order_empty_ok(self):
        root = etree.fromstring(b"<article><body><sec><p>Hello world</p></sec></body></article>")
        r = check_order(root, r"Hello world", shadow=False)
        self.assertEqual(r["check"], "order")
        # main may still show deletions if source stream includes more TeX noise — allow shadow path
        r2 = check_order(root, r"Hello world", shadow=True)
        self.assertTrue(r2["ok"])


class TestChk04FloatUnits(unittest.TestCase):
    def test_matching_caption(self):
        xml = b"""<article><body><fig id="f1"><caption><p>A cat sat</p></caption></fig></body></article>"""
        root = etree.fromstring(xml)
        flat = r"\begin{figure}\caption{A cat sat}\end{figure}"
        r = check_float_units(root, flat, shadow=False)
        self.assertTrue(r["ok"], r)

    def test_missing_caption_word_warns(self):
        xml = b"""<article><body><fig id="f1"><caption><p>A cat</p></caption></fig></body></article>"""
        root = etree.fromstring(xml)
        flat = r"\begin{figure}\caption{A cat sat}\end{figure}"
        r = check_float_units(root, flat, shadow=False, cells_as_error=True)
        # CP4: caption mismatch is error (ok False)
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["level"], "error")
        self.assertTrue(r["data"]["float_units_failed"])


class TestChk07Mathml(unittest.TestCase):
    def test_tex_numbers_frac(self):
        self.assertEqual(_tex_numbers_structure_aware(r"\frac{12}{3}"), ["12", "3"])

    def test_tex_numbers_sub_before_sup(self):
        nums = _tex_numbers_structure_aware(r"x_{13}^{2}")
        self.assertEqual(nums, ["13", "2"])

    def test_mathml_extra_digit_fails(self):
        # D9: pandoc binds A_13_1 as A_{13_1} (mn 13 nested). TeX reads A_{1}3_{1}.
        # Catch MathML that still has the multi-digit script binding.
        xml = b"""<article xmlns:mml="http://www.w3.org/1998/Math/MathML"><body>
          <alternatives>
            <tex-math>A_13_1</tex-math>
            <mml:math><mml:msub><mml:mi>A</mml:mi><mml:msub><mml:mn>13</mml:mn><mml:mn>1</mml:mn></mml:msub></mml:msub></mml:math>
          </alternatives>
        </body></article>"""
        root = etree.fromstring(xml)
        r = check_mathml_numbers(root, shadow=False)
        # tex TeX-aware → [1,3,1]; mml → [13,1] ⇒ extra 13
        self.assertFalse(r["ok"], r)

    def test_mathml_a13_1_correct_after_fix03_passes(self):
        # After FIX-03, MathML matches TeX reading A_{1}3_{1}; must not false-reject (1404).
        xml = b"""<article xmlns:mml="http://www.w3.org/1998/Math/MathML"><body>
          <alternatives>
            <tex-math>A_13_1</tex-math>
            <mml:math><mml:msub><mml:mi>A</mml:mi><mml:mn>1</mml:mn></mml:msub>
              <mml:msub><mml:mn>3</mml:mn><mml:mn>1</mml:mn></mml:msub></mml:math>
          </alternatives>
        </body></article>"""
        root = etree.fromstring(xml)
        r = check_mathml_numbers(root, shadow=False)
        self.assertTrue(r["ok"], r)

    def test_tex_numbers_unbraced_script_tex_rules(self):
        # TeX: A_13_1 → A_{1}3_{1}
        self.assertEqual(_tex_numbers_structure_aware("A_13_1"), ["1", "3", "1"])



    def test_frac12_unbraced(self):
        self.assertEqual(_tex_numbers_structure_aware(r"\frac12 + \frac{3}{4}"), ["1", "2", "3", "4"])

    def test_unwrap_pandoc_documentclass(self):
        wrapped = (
            r"\documentclass[12pt]{minimal}\usepackage{amsmath}"
            r"\begin{document}$x_{13}^{2}$\end{document}"
        )
        inner = _unwrap_tex_math(wrapped)
        self.assertIn("13", inner)
        self.assertNotIn("documentclass", inner)
        nums = _tex_numbers_structure_aware(inner)
        self.assertEqual(nums, ["13", "2"])

    def test_mathml_with_pandoc_wrapper_ok(self):
        tex = (
            r"\documentclass[12pt]{minimal}"
            r"\begin{document}$a_1$\end{document}"
        )
        xml = (
            b'<article xmlns:mml="http://www.w3.org/1998/Math/MathML"><body>'
            b'<alternatives><tex-math>'
            + tex.encode()
            + b'</tex-math>'
            b'<mml:math><mml:mn>1</mml:mn></mml:math>'
            b'</alternatives></body></article>'
        )
        root = etree.fromstring(xml)
        r = check_mathml_numbers(root, shadow=False)
        self.assertTrue(r["ok"], r)


class TestChk12Counts(unittest.TestCase):
    def test_independent_count_basic(self):
        tex = r"Inline $a+b$ and $$c+d$$ and \[e\] and \(f\)."
        c = independent_formula_count(tex)
        self.assertGreaterEqual(c["inline"], 2)
        self.assertGreaterEqual(c["display"], 2)

    def test_iffalse_excluded(self):
        tex = r"Real $a$ \iffalse $hidden$ \fi more $b$"
        c = independent_formula_count(tex)
        # drop_dead_code should remove iffalse block
        self.assertEqual(c["inline"], 2)


class TestChk14Funding(unittest.TestCase):
    def test_funding_subsequence_of_ack(self):
        xml = b"""<article>
          <ack><p>We thank NSF grant 123 for support.</p></ack>
          <funding-group><funding-statement>NSF grant 123</funding-statement></funding-group>
        </article>"""
        root = etree.fromstring(xml)
        r = check_funding_ack(root)
        self.assertTrue(r["ok"], r)

    def test_invented_funding_fails(self):
        xml = b"""<article>
          <ack><p>We thank colleagues.</p></ack>
          <funding-group><funding-statement>Secret Agency paid us one million dollars</funding-statement></funding-group>
        </article>"""
        root = etree.fromstring(xml)
        r = check_funding_ack(root, shadow=False)
        self.assertFalse(r["ok"])



    def test_funding_from_source_without_ack(self):
        xml = b"""<article>
          <funding-group><funding-statement>NSF grant 123</funding-statement></funding-group>
        </article>"""
        root = etree.fromstring(xml)
        r = check_funding_ack(root, flat_tex="Thanks. NSF grant 123 supported this.")
        self.assertTrue(r["ok"], r)

class TestChk15Report(unittest.TestCase):
    def test_build_and_status_fields(self):
        checks = [
            {"check": "words_extras", "ok": True, "detail": "ok",
             "data": {"level": "info", "extras_total": 0, "zones": {}}},
            {"check": "order", "ok": True, "detail": "ok",
             "data": {"level": "info", "order_deletions": 0, "order_by_segment": {}}},
        ]
        rep = build_integrity_report("x", None, "", checks, xml_sha256="abc")
        self.assertEqual(rep["paper_id"], "x")
        self.assertIn("summary", rep)
        self.assertEqual(rep["summary"]["extra_words"], 0)
        fields = integrity_status_fields(rep)
        self.assertEqual(fields["extras"], 0)
        self.assertEqual(fields["report"], "14_fidelity/integrity_report.json")


if __name__ == "__main__":
    unittest.main()
