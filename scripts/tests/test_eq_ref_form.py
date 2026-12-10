"""Issues 3+4: \\ref prints the bare equation number; \\eqref/\\cref print the tag."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fidelity import check_xref_form  # noqa: E402
from normalize import Tokens, protect  # noqa: E402
from src.jats_walk import Context, Walker, resolve_refs  # noqa: E402
from src.latexfix import subequations  # noqa: E402

LABELS = {"eq:a": {"id": "d1", "type": "disp-formula", "text": "4", "tag": "(4)"}}


class ResolveEqRefs(unittest.TestCase):
    def _out(self, command, labels=None):
        return resolve_refs(f"\x00REF:eq:a:{command}\x00", labels or LABELS, [])

    def test_ref_is_bare_number(self):
        self.assertEqual(self._out("ref"),
                         '<xref ref-type="disp-formula" rid="d1">4</xref>')

    def test_eqref_is_tag(self):
        self.assertEqual(self._out("eqref"),
                         '<xref ref-type="disp-formula" rid="d1">(4)</xref>')

    def test_cref_and_Cref_are_tag(self):
        self.assertIn(">eq. (4)<", self._out("cref"))  # cleveref names the equation (1.6)
        self.assertIn(">Eq. (4)<", self._out("Cref"))

    def test_autoref_is_bare(self):
        self.assertIn(">4<", self._out("autoref"))

    def test_labelref_is_bare_no_xref(self):
        self.assertEqual(self._out("labelref"), "4")
        self.assertNotIn("<xref", self._out("labelref"))

    def test_parens_in_source_stay(self):
        xml = "likelihood (\x00REF:eq:a:ref\x00) and"
        self.assertEqual(resolve_refs(xml, LABELS, []),
                         'likelihood (<xref ref-type="disp-formula" rid="d1">4</xref>) and')

    def test_legacy_wrapped_text(self):
        labels = {"eq:a": {"id": "d1", "type": "disp-formula", "text": "(3.1)"}}
        self.assertIn(">3.1<", resolve_refs("\x00REF:eq:a:ref\x00", labels, []))
        self.assertIn(">(3.1)<", resolve_refs("\x00REF:eq:a:eqref\x00", labels, []))

    def test_fig_ref_unchanged(self):
        labels = {"fig:a": {"id": "f1", "type": "fig", "text": "2"}}
        self.assertEqual(resolve_refs("\x00REF:fig:a:ref\x00", labels, []),
                         '<xref ref-type="fig" rid="f1">2</xref>')


class NormalizeEqNumbers(unittest.TestCase):
    def test_tag_A1_label_unchanged(self):
        tok = Tokens()
        protect(r"\begin{equation}x\tag{A1}\label{eq:t}\end{equation}", tok, {}, "body")
        disp = [d for d in tok.items.values() if d["kind"] == "DISP"][0]
        self.assertEqual(disp["tags"], ["(A1)"])
        ctx = Context(tokens=tok.items, formulas={}, ref_ids={}, raw_decisions={}, image_names={})
        w = Walker(ctx)
        token = next(k for k, d in tok.items.items() if d["kind"] == "DISP")
        w._token(token, "DISP")
        self.assertEqual(w.r.labels["eq:t"]["text"], "A1")
        self.assertIn("A1", w.r.labels["eq:t"].get("tag", "A1"))

    def test_subequation_numbers(self):
        tok = Tokens()
        protect("\\begin{equation}x\\end{equation}" + subequations(
            "\\begin{subequations}\\begin{align}a\\label{r1}\\\\ b\\label{r2}\\end{align}\\end{subequations}"),
            tok, {}, "body")
        disp = [d for d in tok.items.values() if d["kind"] == "DISP"]
        self.assertEqual(disp[1]["label_tags"], {"r1": "(2a)", "r2": "(2b)"})
        self.assertEqual(disp[1]["label_numbers"], {"r1": "2a", "r2": "2b"})

    def test_section_prefix_number(self):
        t = Tokens()
        t.eq_prefix = "3"
        self.assertEqual(t.eq_number(1), "3.1")
        self.assertEqual(t.eq_tag(1), "(3.1)")

    def test_eqno_strips_one_pair(self):
        tok = Tokens()
        protect(r"\begin{equation}x\label{eq:e}\eqno (1.1)\end{equation}", tok, {}, "body")
        disp = [d for d in tok.items.values() if d["kind"] == "DISP"][0]
        self.assertTrue(any("(1.1)" in t or "1.1" in t for t in disp["tags"]))
        ctx = Context(tokens=tok.items, formulas={}, ref_ids={}, raw_decisions={}, image_names={})
        w = Walker(ctx)
        token = next(k for k, d in tok.items.items() if d["kind"] == "DISP")
        w._token(token, "DISP")
        self.assertEqual(w.r.labels["eq:e"]["text"], "1.1")
        self.assertEqual(w.r.labels["eq:e"]["tag"].strip(), "(1.1)")


class XrefFormFidelity(unittest.TestCase):
    def test_double_parens_confirmed_fail(self):
        xml = '<article><body><p>likelihood (<xref ref-type="disp-formula" rid="d1">(4)</xref>) and</p></body></article>'
        compact = "likelihood(4)and"
        res = check_xref_form(etree.fromstring(xml), compact)
        self.assertFalse(res["ok"])
        self.assertTrue(res["data"]["confirmed"])

    def test_matching_tag_passes(self):
        xml = '<article><body><p>in Eq. <xref ref-type="disp-formula" rid="d1">(1)</xref>, reads</p></body></article>'
        compact = "inEq.(1),reads"
        res = check_xref_form(etree.fromstring(xml), compact)
        self.assertTrue(res["ok"])
        self.assertEqual(res["data"]["confirmed"], [])

    def test_missing_sentence_is_info(self):
        xml = '<article><body><p>likelihood (<xref ref-type="disp-formula" rid="d1">(4)</xref>) and</p></body></article>'
        res = check_xref_form(etree.fromstring(xml), "unrelatedpdftext")
        self.assertTrue(res["ok"])
        self.assertEqual(res["data"]["confirmed"], [])
        self.assertTrue(res["data"]["notes"])


if __name__ == "__main__":
    unittest.main()
