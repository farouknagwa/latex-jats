"""\\autoref prints the counter's name before the number ("Table 5", "Section 2.1", "Appendix A").

Before 2 Dec 2026 only theorem-like targets got their name; 2106.09685v2 printed
"presented in <xref>5</xref>" where the PDF prints "presented in Table 5" (67 \\autoref)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from links import pending_number_prefix  # noqa: E402
from src.integrity import ExcuseReason, autoref_name_excuses  # noqa: E402
from src.jats_walk import Context, Walker, resolve_refs  # noqa: E402
from src.refnames import HYPERREF_DEFAULTS, autoref_name, autoref_names  # noqa: E402


def _ctx(names=None) -> Context:
    return Context(tokens={}, formulas={}, ref_ids={}, raw_decisions={}, image_names={}, autoref_names=names)


def _ref(labels: dict, key: str, command: str = "autoref") -> str:
    return resolve_refs(f"\x00REF:{key}:{command}\x00", labels, [])


class Names(unittest.TestCase):
    def test_hyperref_defaults(self):
        names = autoref_names("")
        self.assertEqual(names["section"], "section")  # hyperref's English default is lower case
        self.assertEqual(names["figure"], "Figure")
        self.assertEqual(names["appendix"], "Appendix")

    def test_source_definitions_override(self):
        tex = (r"\def\sectionautorefname{Section}" "\n"
               r"\renewcommand{\subsectionautorefname}{Sec.~}" "\n"
               r"\renewcommand*\figureautorefname{Fig.}" "\n"
               r"\providecommand{\algorithmautorefname}{Algorithm}" "\n"
               r"\addto\extrasenglish{\def\tableautorefname{\textbf{Tab}}}" "\n"
               r"\renewcommand{\paragraphautorefname}{\S}")
        names = autoref_names(tex)
        self.assertEqual(names["section"], "Section")
        self.assertEqual(names["subsection"], "Sec.")
        self.assertEqual(names["figure"], "Fig.")
        self.assertEqual(names["algorithm"], "Algorithm")
        self.assertEqual(names["table"], "Tab")
        self.assertEqual(names["paragraph"], "§")

    def test_last_definition_wins_and_generic_helpers_are_ignored(self):
        tex = (r"\def\sectionautorefname{Section}\def\sectionautorefname{Sect.}"
               r"\def\setname#1#2{\expandafter\def\csname #1autorefname\endcsname{#2}}")
        names = autoref_names(tex)
        self.assertEqual(names["section"], "Sect.")
        self.assertNotIn("", names)

    def test_name_per_target(self):
        self.assertEqual(autoref_name("sec", None, level=1), "section")
        self.assertEqual(autoref_name("sec", None, level=2), "subsection")
        self.assertEqual(autoref_name("sec", None, level=1, role="appendix"), "Appendix")
        self.assertEqual(autoref_name("sec", None, level=2, role="appendix"), "subsection")
        self.assertEqual(autoref_name("disp-formula", None), "Equation")
        self.assertEqual(autoref_name("fn", None), "footnote")
        self.assertEqual(autoref_name("statement", None), "")  # comes from the digest's printed_name
        self.assertEqual(autoref_name("other", None), "")


class Resolve(unittest.TestCase):
    def _labels(self, names=None):
        w = Walker(_ctx(names))
        w._register("sec:a", "sec", "sec1", "2.1", level=2, role="section")
        w._register("app:b", "sec", "sec9", "B", level=1, role="appendix")
        w._register("eq:c", "disp-formula", "disp3", "3", tag="(3)")
        w._register("tab:d", "table", "tab5", "")
        w._register("thm:e", "statement", "st1", "4")
        w.r.labels["thm:e"]["name"] = "Theorem"
        return w.r.labels

    def test_autoref_text(self):
        names = autoref_names(r"\def\subsectionautorefname{Section}")
        labels = self._labels(names)
        self.assertEqual(_ref(labels, "sec:a"), '<xref ref-type="sec" rid="sec1">Section 2.1</xref>')
        self.assertEqual(_ref(labels, "app:b"), '<xref ref-type="sec" rid="sec9">Appendix B</xref>')
        self.assertEqual(_ref(labels, "eq:c"), '<xref ref-type="disp-formula" rid="disp3">Equation 3</xref>')
        self.assertEqual(_ref(labels, "tab:d"), '<xref ref-type="table" rid="tab5">Table ?</xref>')  # links fills 5
        self.assertEqual(_ref(labels, "thm:e"), '<xref ref-type="statement" rid="st1">Theorem 4</xref>')

    def test_plain_ref_and_eqref_unchanged(self):
        labels = self._labels()
        self.assertEqual(_ref(labels, "sec:a", "ref"), '<xref ref-type="sec" rid="sec1">2.1</xref>')
        self.assertEqual(_ref(labels, "eq:c", "eqref"), '<xref ref-type="disp-formula" rid="disp3">(3)</xref>')
        self.assertEqual(_ref(labels, "tab:d", "ref"), '<xref ref-type="table" rid="tab5">?</xref>')

    def test_name_already_in_label_is_not_doubled(self):
        w = Walker(_ctx())
        w._register("app:z", "sec", "sec2", "Appendix C", level=1, role="appendix")
        self.assertEqual(_ref(w.r.labels, "app:z"), '<xref ref-type="sec" rid="sec2">Appendix C</xref>')

    def test_defaults_without_names(self):
        self.assertEqual(HYPERREF_DEFAULTS["table"], "Table")
        w = Walker(_ctx(None))
        w._register("s", "sec", "sec1", "1", level=1, role="section")
        self.assertEqual(_ref(w.r.labels, "s"), '<xref ref-type="sec" rid="sec1">section 1</xref>')


class LinksFill(unittest.TestCase):
    def test_pending_prefix(self):
        x = etree.fromstring('<xref ref-type="table" rid="tab5">Table ?</xref>')
        self.assertEqual(pending_number_prefix(x), "Table")
        self.assertEqual(pending_number_prefix(etree.fromstring("<xref>?</xref>")), "")
        self.assertEqual(pending_number_prefix(etree.fromstring("<xref/>")), "")
        self.assertIsNone(pending_number_prefix(etree.fromstring("<xref>Table 5</xref>")))
        self.assertIsNone(pending_number_prefix(etree.fromstring("<xref>5</xref>")))


class Excuses(unittest.TestCase):
    XML = ('<article><body><sec id="sec1"><label>2.1</label><title>T</title>'
           '<p>See <xref ref-type="sec" rid="sec1">Section 2.1</xref> and '
           '<xref ref-type="disp-formula" rid="d3">Equation 3</xref> and '
           '<xref ref-type="sec" rid="sec1">Lemma 2.1</xref>.</p>'
           '<disp-formula id="d3"><label>(3)</label></disp-formula></sec></body></article>')

    def test_names_excused_only_for_autoref_names(self):
        root = etree.fromstring(self.XML)
        flat = r"\def\sectionautorefname{Section} \autoref{a} \autoref{b} \autoref{c}"
        ex = autoref_name_excuses(root, flat)
        self.assertEqual([e.words for e in ex], [["section", "2", "1"], ["equation", "3"]])
        self.assertTrue(all(e.reason == ExcuseReason.AUTOREF_NAME and e.zone.startswith("xref@") for e in ex))

    def test_no_autoref_in_source_no_excuse(self):
        self.assertEqual(autoref_name_excuses(etree.fromstring(self.XML), r"\ref{a}"), [])

    def test_budget_is_the_number_of_autoref_keys(self):
        ex = autoref_name_excuses(etree.fromstring(self.XML), r"\def\sectionautorefname{Section}\autoref{a}")
        self.assertEqual(len(ex), 1)

    def test_number_must_belong_to_the_target(self):
        root = etree.fromstring(self.XML.replace(">Section 2.1<", ">Section 9<"))
        ex = autoref_name_excuses(root, r"\def\sectionautorefname{Section} \autoref{a} \autoref{b}")
        self.assertEqual([e.words for e in ex], [["equation", "3"]])

    CREF_XML = ('<article><body><sec id="sec1"><label>2</label><title>Our Method</title>'
                '<p>See <xref ref-type="disp-formula" rid="d3">eq. (3)</xref>, '
                '<xref ref-type="fig" rid="f1">Figs. 1</xref> and '
                '<xref ref-type="sec" rid="sec1">Our Method</xref>.</p>'
                '<disp-formula id="d3"><label>(3)</label></disp-formula>'
                '<fig id="f1"><label>Figure 1</label></fig></sec></body></article>')

    def test_cref_names_budgeted_from_cleveref(self):
        root = etree.fromstring(self.CREF_XML)
        ex = autoref_name_excuses(root, r"\usepackage{cleveref} \cref{eq:a} \Cref{fig:a,fig:b}")
        self.assertEqual([e.words for e in ex], [["eq", "3"], ["figs", "1"]])

    def test_cref_budget_is_the_number_of_cref_keys(self):
        ex = autoref_name_excuses(etree.fromstring(self.CREF_XML), r"\cref{eq:a}")
        self.assertEqual([e.words for e in ex], [["eq", "3"]])

    def test_autoref_names_need_autoref_and_cref_names_need_cref(self):
        # "eq." is a cleveref name, not an autoref one: an \autoref-only source excuses nothing here
        ex = autoref_name_excuses(etree.fromstring(self.CREF_XML), r"\autoref{eq:a}")
        self.assertEqual(ex, [])

    def test_nameref_title_excused_once_per_key(self):
        root = etree.fromstring(self.CREF_XML)
        ex = autoref_name_excuses(root, r"\nameref{sec:m}")
        self.assertEqual([e.words for e in ex], [["our", "method"]])
        self.assertEqual(autoref_name_excuses(root, r"\ref{sec:m}"), [])


if __name__ == "__main__":
    unittest.main()
