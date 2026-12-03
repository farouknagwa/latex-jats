"""\\cref / \\Cref / \\nameref / \\pageref print what LaTeX prints (review 2 Dec 2026, item 1.6).

cleveref: "fig. 2", "Eq. (4)" (\\Cref), "table 1"; options `capitalise` / `noabbrev`;
\\crefname / \\Crefname override; several keys: one plural name per type, sorted, runs of
three or more as a range ("eqs. (1) to (3) and (5)"). \\nameref prints the target's title.
\\pageref: JATS has no pages; it links to the target, prints its number and records a note."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.jats_walk import Context, Walker, resolve_refs  # noqa: E402
from src.refnames import cleveref_names  # noqa: E402


def _labels(names=None) -> dict:
    w = Walker(Context(tokens={}, formulas={}, ref_ids={}, raw_decisions={}, image_names={}, cref_names=names))
    w._register("fig:a", "fig", "fig1", "1", title="A <italic>cat</italic>.")
    w._register("fig:b", "fig", "fig2", "2")
    w._register("fig:c", "fig", "fig3", "3")
    w._register("fig:e", "fig", "fig5", "5")
    w._register("tab:a", "table", "tab1", "1")
    for n in (1, 2, 3, 5):
        w._register(f"eq:{n}", "disp-formula", f"d{n}", str(n), tag=f"({n})")
    w._register("sec:i", "sec", "sec1", "1", level=1, title="Introduction")
    w._register("sec:s", "sec", "sec2", "2.1", level=2, title="Set-up with $x$")
    w._register("app:a", "sec", "sec9", "A", level=1, role="appendix", title="Proofs")
    w._register("thm:a", "statement", "st1", "3", name="Theorem")
    return w.r.labels


def _ref(keys: str, command: str, names=None, problems=None) -> str:
    return resolve_refs(f"\x00REF:{keys}:{command}\x00", _labels(names), problems if problems is not None else [])


class Single(unittest.TestCase):
    def test_default_names(self):
        self.assertEqual(_ref("fig:b", "cref"), '<xref ref-type="fig" rid="fig2">fig. 2</xref>')
        self.assertEqual(_ref("fig:b", "Cref"), '<xref ref-type="fig" rid="fig2">Fig. 2</xref>')
        self.assertEqual(_ref("eq:1", "cref"), '<xref ref-type="disp-formula" rid="d1">eq. (1)</xref>')
        self.assertEqual(_ref("eq:1", "Cref"), '<xref ref-type="disp-formula" rid="d1">Eq. (1)</xref>')
        self.assertIn(">table 1<", _ref("tab:a", "cref"))
        self.assertIn(">section 2.1<", _ref("sec:s", "cref"))
        self.assertIn(">appendix A<", _ref("app:a", "cref"))
        self.assertIn(">theorem 3<", _ref("thm:a", "cref"))
        self.assertIn(">Theorem 3<", _ref("thm:a", "Cref"))

    def test_labelcref_prints_no_name(self):
        self.assertIn(">(1)<", _ref("eq:1", "labelcref"))

    def test_package_options(self):
        cap = cleveref_names(r"\usepackage[capitalise,noabbrev]{cleveref}")
        self.assertIn(">Figure 2<", _ref("fig:b", "cref", cap))
        self.assertIn(">Equation (1)<", _ref("eq:1", "cref", cap))
        noabbrev = cleveref_names(r"\usepackage[noabbrev]{cleveref}")
        self.assertIn(">figure 2<", _ref("fig:b", "cref", noabbrev))

    def test_crefname_overrides(self):
        names = cleveref_names(r"\usepackage{cleveref}\crefname{figure}{Fig.}{Figs.}\Crefname{table}{Tab.}{Tabs.}"
                               r"\crefname{equation}{}{}")
        self.assertIn(">Fig. 2<", _ref("fig:b", "cref", names))
        self.assertIn(">Fig. 2<", _ref("fig:b", "Cref", names))
        self.assertIn(">tab. 1<", _ref("tab:a", "cref", names))
        self.assertIn(">Tab. 1<", _ref("tab:a", "Cref", names))
        self.assertIn('rid="d1">(1)<', _ref("eq:1", "cref", names))


class Several(unittest.TestCase):
    def test_two_of_a_type(self):
        self.assertEqual(_ref("fig:b,fig:a", "cref"),
                         '<xref ref-type="fig" rid="fig1">figs. 1</xref> and <xref ref-type="fig" rid="fig2">2</xref>')

    def test_range_and_rest(self):
        self.assertEqual(_ref("eq:3,eq:1,eq:5,eq:2", "cref"),
                         '<xref ref-type="disp-formula" rid="d1">eqs. (1)</xref> to '
                         '<xref ref-type="disp-formula" rid="d3">(3)</xref> and '
                         '<xref ref-type="disp-formula" rid="d5">(5)</xref>')

    def test_types_in_order_of_use(self):
        out = _ref("tab:a,fig:b,fig:e", "Cref")
        self.assertEqual(out, '<xref ref-type="table" rid="tab1">Table 1</xref> and '
                              '<xref ref-type="fig" rid="fig2">figs. 2</xref> and '
                              '<xref ref-type="fig" rid="fig5">5</xref>')

    def test_unknown_key_reported(self):
        problems = []
        self.assertIn("[nope?]", _ref("fig:a,nope", "cref", problems=problems))
        self.assertTrue(problems)


class NameAndPage(unittest.TestCase):
    def test_nameref_prints_title(self):
        self.assertEqual(_ref("sec:i", "nameref"), '<xref ref-type="sec" rid="sec1">Introduction</xref>')
        self.assertEqual(_ref("fig:a", "nameref"), '<xref ref-type="fig" rid="fig1">A <italic>cat</italic>.</xref>')

    def test_nameref_without_a_usable_title(self):
        problems = []
        self.assertIn(">1<", _ref("eq:1", "nameref", problems=problems))
        self.assertTrue(any("nameref" in p for p in problems))

    def test_pageref_links_with_number_and_note(self):
        problems = []
        self.assertEqual(_ref("fig:b", "pageref", problems=problems), '<xref ref-type="fig" rid="fig2">2</xref>')
        self.assertTrue(any("no pages" in p for p in problems))


if __name__ == "__main__":
    unittest.main()
