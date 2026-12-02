"""Verifier checks (fake rows, no model)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from latex_digest import (  # noqa: E402
    HeadingCommand, MacroDef, TheoremDef, Unresolved,
    admission, check_nargs_default, check_unresolved_row, check_verbatim_containment,
    consistency_problems, coverage_problems, d2_problems, locate_all, locate_sites,
    required_sites, trim_and_build_unresolved, unescape_newlines, ws_norm,
)
from src.texutil import Macro, collect_macros  # noqa: E402


def _md(**kw):
    return MacroDef(**{"name": "x", "kind": "newcommand", "nargs": 0, "source": r"\newcommand{\x}{y}",
                       "body": "y", "location": "main_flat.tex preamble", **kw})


FLAT = r"""\documentclass{article}
\newcommand{\x}{y}
\newcommand{\opt}[1][]{Z#1}
\newcommand{\argmax}{placeholder}
\DeclareMathOperator{\argmax}{arg\,max}
\newcommand{\fnmark}{\protected@xdef\@thefnmark{\ref{#1}}\@footnotemark}
\let\heading\section
\newcommand{\mysec}{\section}
\renewcommand{\later}{second}
\newcommand{\later}{first}
\begin{document}
\x \heading{T} \mysec{U}
\end{document}
"""


class VerbatimAndNargs(unittest.TestCase):
    def test_source_not_verbatim(self):
        row = _md(source=r"\newcommand{\x}{NOPE}", body="NOPE")
        p = check_verbatim_containment(row, FLAT, {}, set())
        self.assertTrue(any("not verbatim" in x for x in p), p)
        self.assertFalse(any(x.startswith("advice:") for x in p))

    def test_json_escaped_newline_repaired(self):
        src = "\\newcommand{\\nline}{a\\n b}"
        blob = "\\newcommand{\\nline}{a\n b}"
        fixed = unescape_newlines(src, ws_norm(blob))
        self.assertIn("\n", fixed)

    def test_body_not_in_source(self):
        row = _md(source=r"\newcommand{\x}{y}", body="zzz")
        p = check_verbatim_containment(row, FLAT, {}, set())
        self.assertTrue(any("body is not contained" in x for x in p), p)

    def test_nargs_and_default_null_vs_empty(self):
        sites = locate_sites(FLAT, "main_flat.tex")
        opt = next(s for s in sites if s.name == "opt")
        bad_null = MacroDef(name="opt", kind="newcommand", nargs=1, default=None,
                            body="Z#1", source=r"\newcommand{\opt}[1][]{Z#1}",
                            location="main_flat.tex preamble")
        p = check_nargs_default(bad_null, opt)
        self.assertTrue(any("null" in x for x in p), p)
        good = MacroDef(name="opt", kind="newcommand", nargs=1, default="",
                        body="Z#1", source=r"\newcommand{\opt}[1][]{Z#1}",
                        location="main_flat.tex preamble")
        self.assertEqual(check_nargs_default(good, opt), [])
        xsite = next(s for s in sites if s.name == "x")
        with_empty = _md(default="")
        p2 = check_nargs_default(with_empty, xsite)
        self.assertTrue(p2)


class D2Triage(unittest.TestCase):
    def setUp(self):
        self.preamble = FLAT.split("\\begin{document}")[0]
        self.code, _, _ = collect_macros(self.preamble)
        self.sites = locate_sites(FLAT, "main_flat.tex")

    def test_equal_probes_case_1(self):
        row = _md()
        case, p = d2_problems(row, self.code["x"], self.sites)
        self.assertEqual(case, 1)
        self.assertEqual(p, [])
        stored = {"nargs": self.code["x"].nargs, "default": self.code["x"].default,
                  "body": self.code["x"].body}
        self.assertEqual(stored["body"], self.code["x"].body)

    def test_optional_probe_mismatch(self):
        row = MacroDef(name="opt", kind="newcommand", nargs=1, default="",
                       body="WRONG#1", source=r"\newcommand{\opt}[1][]{Z#1}",
                       location="main_flat.tex preamble")
        case, p = d2_problems(row, self.code["opt"], self.sites)
        self.assertEqual(case, 3)
        self.assertTrue(p)
        self.assertTrue(any("OPTA" in x or "probes differ" in x for x in p), p)

    def test_declare_math_operator_case_5(self):
        # code stores \operatorname{...}; model body is the second argument
        mac = self.code.get("argmax")
        self.assertIsNotNone(mac)
        row = MacroDef(name="argmax", kind="DeclareMathOperator", nargs=0,
                       body=r"arg\,max", source=r"\DeclareMathOperator{\argmax}{arg\,max}",
                       location="main_flat.tex preamble")
        case, p = d2_problems(row, mac, self.sites)
        self.assertIn(case, (4, 5, 1))
        self.assertEqual(p, [])

    def test_footnote_mark_idiom(self):
        mac = self.code.get("fnmark")
        if mac is None:
            self.skipTest("collect_macros did not read fnmark")
        row = MacroDef(name="fnmark", kind="newcommand", nargs=0,
                       body=r"\protected@xdef\@thefnmark{\ref{#1}}\@footnotemark",
                       source=r"\newcommand{\fnmark}{\protected@xdef\@thefnmark{\ref{#1}}\@footnotemark}",
                       location="main_flat.tex preamble")
        case, p = d2_problems(row, mac, self.sites)
        self.assertEqual(p, [])
        self.assertIn(case, (1, 4, 5))


class CoverageAndHeadings(unittest.TestCase):
    def test_main_site_missing_row(self):
        req, leftover = required_sites(FLAT, {}, set())
        p = coverage_problems(req, leftover, [], [], [], [], [], FLAT)
        self.assertTrue(any("missing row" in x for x in p), p)

    def test_user_level_two_steps(self):
        local = {"mypkg.sty": r"\newcommand{\a}{\b}\newcommand{\b}{Z}\newcommand{\@hid}{H}"}
        main = r"\documentclass{article}\usepackage{mypkg}\begin{document}\a\end{document}"
        req, leftover = required_sites(main, local, {"mypkg"})
        names = {s.name for s in req if s.file != "main_flat.tex"}
        self.assertIn("a", names)
        self.assertIn("b", names)
        self.assertNotIn("@hid", names)
        hid = leftover.get("mypkg.sty") or leftover.get("mypkg") or []
        leftover_names = {s.name for sites in leftover.values() for s in sites}
        self.assertIn("@hid", leftover_names)
        code_unres, ignored = trim_and_build_unresolved(leftover, [])
        self.assertEqual(
            code_unres,
            [{"file": "mypkg.sty", "names": ["@hid"], "reason": "internal, not reached by user-level names", "by": "code"}],
        )
        self.assertEqual(ignored, [])
        macros = [
            MacroDef(name="a", source=r"\newcommand{\a}{\b}", body=r"\b", location="mypkg.sty"),
            MacroDef(name="b", source=r"\newcommand{\b}{Z}", body="Z", location="mypkg.sty"),
        ]
        # plus main_flat sites
        for s in req:
            if s.file == "main_flat.tex" and s.group == "macro":
                macros.append(MacroDef(name=s.name, source=s.source, body="x", location="main_flat.tex preamble"))
        p = coverage_problems(req, leftover, macros, [], [], [], [], main)
        self.assertEqual(p, [])

    def test_extra_wrapper_row_not_coverage(self):
        req, leftover = required_sites(FLAT, {}, set())
        macros = []
        for s in req:
            if s.group == "macro":
                macros.append(MacroDef(name=s.name, source=s.source, body="y",
                                       location="main_flat.tex preamble"))
        macros.append(MacroDef(name="wrappermade", source=r"\foo{\bar}", body="x",
                               location="main_flat.tex preamble"))
        p = coverage_problems(req, leftover, macros, [], [], [], [], FLAT)
        self.assertFalse(any("wrappermade" in x for x in p), p)

    def test_heading_chain_and_standard_name_not_required(self):
        let = MacroDef(name="heading", kind="let", nargs=0, let_target="section",
                       body="", source=r"\let\heading\section", location="main_flat.tex preamble")
        mysec = MacroDef(name="mysec", kind="newcommand", nargs=0, body=r"\section",
                         source=r"\newcommand{\mysec}{\section}", location="main_flat.tex preamble")
        h = HeadingCommand(name="heading", produces="section", source=r"\let\heading\section",
                           nargs=0, title_after_call=True)
        p = consistency_problems([let, mysec], [h])
        self.assertTrue(any("mysec" in x and "heading_commands" in x for x in p), p)
        p2 = consistency_problems([let], [h])
        self.assertFalse(any("does not reach" in x for x in p2), p2)

    def test_class_knowledge_needs_reason_and_loaded_class(self):
        h = HeadingCommand(name="addsec", produces="section", origin="class-knowledge",
                           reason="", source="")
        p = check_verbatim_containment(h, r"\documentclass{scrartcl}\begin{document}x\end{document}",
                                       {}, {"scrartcl"})
        self.assertTrue(any("reason" in x for x in p), p)

    def test_admission_heading_and_deny(self):
        row = _md(name="mysec", body=r"\section")
        self.assertEqual(admission(row, FLAT, {"mysec"}, [], set()), "heading_commands row")
        citep = _md(name="citep", body="x")
        self.assertEqual(admission(citep, FLAT, set(), [], set()), "NAME_DENY")
        at = _md(name="foo", body=r"\@thefnmark")
        self.assertIsNotNone(admission(at, FLAT, set(), [], set()))


if __name__ == "__main__":
    unittest.main()
