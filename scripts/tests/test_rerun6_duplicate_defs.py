"""Rerun6 (2106.09685v2): \\rvu defined twice; unresolved answers; call A without a macro slice."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from latex_digest import (  # noqa: E402
    NO_MACROS_EXTRA, DigestMacrosReply, DigestReply, MacroDef, Unresolved, _whole_check, d2_case,
    d2_problems, locate_all, repair_json_escapes, ws_norm,
)
from src.texutil import collect_macros, split_document  # noqa: E402

FLAT = r"""\documentclass{article}
\def\rvu{{\mathbf{i}}}
\newcommand{\other}{x}
\def\rvu{{\mathbf{u}}}
\begin{document}
$\rvu \other$
\end{document}
"""


def row(body, src):
    return MacroDef(name="rvu", kind="def", nargs=0, body=body, source=src, location="main_flat.tex preamble")


class PerSiteVerification(unittest.TestCase):
    def setUp(self):
        self.sites = locate_all(FLAT, {})
        pre, _b, _ = split_document(FLAT)
        self.code = collect_macros(pre)[0]["rvu"]  # last wins: {\mathbf{u}}

    def test_earlier_site_row_is_checked_against_its_own_site(self):
        r = row(r"{\mathbf{i}}", r"\def\rvu{{\mathbf{i}}}")
        self.assertEqual(d2_case(r, self.code, self.sites), 6)
        self.assertEqual(d2_problems(r, self.code, self.sites)[1], [])

    def test_in_force_row_is_case_1(self):
        r = row(r"{\mathbf{u}}", r"\def\rvu{{\mathbf{u}}}")
        self.assertEqual(d2_case(r, self.code, self.sites), 1)

    def test_wrong_body_for_earlier_site_is_still_hard(self):
        r = row(r"{\mathbf{u}}", r"\def\rvu{{\mathbf{i}}}")  # body not of this site
        case, probs = d2_problems(r, self.code, self.sites)
        # equal to the in-force reading, so the probe passes (body containment is a separate check)
        self.assertEqual(case, 1)
        r2 = MacroDef(name="rvu", kind="def", nargs=0, body=r"{\mathbf{z}}", source=r"\def\rvu{{\mathbf{i}}}")
        case2, probs2 = d2_problems(r2, self.code, self.sites)
        self.assertEqual(case2, 3)
        self.assertIn("own site", probs2[0])


class WholeCheck(unittest.TestCase):
    def test_unresolved_answers_a_requested_name(self):
        reply = DigestMacrosReply(macros=[], unresolved=[Unresolved(
            source=r"\def\rvu{{\mathbf{i}}}", reason="cannot_tell_meaning", file="main_flat.tex", names=["rvu"])])
        self.assertEqual(_whole_check({"rvu"}, False)(reply), [])

    def test_missing_name_still_reported(self):
        reply = DigestMacrosReply(macros=[MacroDef(name="other", body="x", source=r"\newcommand{\other}{x}")])
        self.assertEqual(_whole_check({"rvu", "other"}, False)(reply), ["reply missing requested names ['rvu']"])

    def test_macros_must_be_empty_is_hard(self):
        check = _whole_check(set(), allow_empty=True, want_headings=True, macros_must_be_empty=True)
        self.assertEqual(check(DigestReply()), [])
        probs = check(DigestReply(macros=[MacroDef(name="other", body="x", source=r"\newcommand{\other}{x}")]))
        self.assertEqual(len(probs), 1)
        self.assertIn("macros must be empty", probs[0])

    def test_payload_line(self):
        self.assertIn("macros must be empty", NO_MACROS_EXTRA)
        self.assertIn("non_heading_commands", NO_MACROS_EXTRA)


class JsonEscapeRepair(unittest.TestCase):
    # 2106 rerun6 digest_01 really sent "\\\\def\\ref{{..." for \\def\\eps: that one is a wrong name, not
    # repairable (the repaired text is not in the sources), so it still goes to a fix round.
    HAY = ws_norm(r"\newcommand{\half}{\frac12} \newcommand{\vb}{\beta\textbf{x}\right)}")

    def test_form_feed_backspace_tab_cr(self):
        bad = "\\newcommand{\\half}{" + "\x0c" + "rac12}"  # JSON "\frac" read as form feed + "rac"
        self.assertEqual(repair_json_escapes(bad, self.HAY), r"\newcommand{\half}{\frac12}")
        bad2 = "\\newcommand{\\vb}{" + "\x08" + "eta" + "\t" + "extbf{x}" + "\r" + "ight)}"
        self.assertEqual(repair_json_escapes(bad2, self.HAY), r"\newcommand{\vb}{\beta\textbf{x}\right)}")

    def test_kept_when_not_verbatim_or_already_fine(self):
        self.assertEqual(repair_json_escapes("a\tb", self.HAY), "a\tb")  # repaired text not in the sources
        ok = r"\newcommand{\half}{\frac12}"
        self.assertEqual(repair_json_escapes(ok, self.HAY), ok)


if __name__ == "__main__":
    unittest.main()
