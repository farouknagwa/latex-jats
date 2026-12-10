"""Equation numbers as LaTeX prints them (review 2 Dec 2026, 4.3 and 4.9).

multline takes one number; a \\tag on one row of an align numbers only that row (the others
keep LaTeX's numbers); each row's \\label gets its own row's tag; a \\tag argument may hold
braces; a \\label right after \\begin{subequations} names the group ((2), not (2a))."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from normalize import Tokens, protect  # noqa: E402
from src.jats_walk import Context, Walker, resolve_refs  # noqa: E402
from src.latexfix import subequations  # noqa: E402
from src.texutil import clean_formula, collect_macros, scan_math  # noqa: E402


def _disp(tex: str) -> list[dict]:
    tok = Tokens()
    protect(tex, tok, {}, "body")
    return [d for d in tok.items.values() if d["kind"] == "DISP"]


def _refs(tex: str, refs: str) -> str:
    """Walk the formulas, then resolve `refs` (\\eqref keys separated by spaces)."""
    tok = Tokens()
    protect(tex, tok, {}, "body")
    w = Walker(Context(tokens=tok.items, formulas={}, ref_ids={}, raw_decisions={}, image_names={}))
    for token, d in tok.items.items():
        if d["kind"] == "DISP":
            w._token(token, "DISP")
    return " ".join(resolve_refs(f"\x00REF:{k}:eqref\x00", w.r.labels, []) for k in refs.split())


class Multline(unittest.TestCase):
    def test_multline_takes_one_number(self):
        d = _disp(r"\begin{equation}a\end{equation}\begin{multline}c \\ + e\label{m}\end{multline}"
                  r"\begin{equation}f\end{equation}")
        self.assertEqual([x["tags"] for x in d], [["(1)"], ["(2)"], ["(3)"]])
        self.assertEqual(d[1]["label_tags"], {"m": "(2)"})

    def test_starred_or_nonumber_multline_has_none(self):
        d = _disp(r"\begin{multline*}a \\ b\end{multline*}\begin{multline}a \\ b\nonumber\end{multline}"
                  r"\begin{equation}f\end{equation}")
        self.assertEqual([x["tags"] for x in d], [[], [], ["(1)"]])


class RowTags(unittest.TestCase):
    def test_one_tag_does_not_stop_the_other_rows(self):
        d = _disp(r"\begin{align} x &= 1 \tag{*} \\ y &= 2 \label{e4} \end{align}"
                  r"\begin{equation} h \label{e5}\end{equation}")
        self.assertEqual(d[0]["tags"], ["(*)", "(1)"])
        self.assertEqual(d[0]["label_tags"], {"e4": "(1)"})
        self.assertEqual(d[1]["tags"], ["(2)"])

    def test_each_row_label_gets_its_row_tag(self):
        self.assertEqual(_refs(r"\begin{align} x &= 1 \tag{A}\label{la} \\ y &= 2 \tag{B}\label{lb} \end{align}",
                               "la lb"),
                         '<xref ref-type="disp-formula" rid="disp0001">(A)</xref> '
                         '<xref ref-type="disp-formula" rid="disp0001">(B)</xref>')

    def test_tag_in_starred_align(self):
        d = _disp(r"\begin{align*} x &= 1 \tag{T}\label{t} \\ y &= 2 \end{align*}\begin{equation}z\end{equation}")
        self.assertEqual(d[0]["tags"], ["(T)"])
        self.assertEqual(d[0]["label_tags"], {"t": "(T)"})
        self.assertEqual(d[1]["tags"], ["(1)"])

    def test_tag_with_braces(self):
        tex = (r"\begin{equation} a=b \label{e1}\end{equation}"
               r"\begin{equation} a'=b' \tag{\ref{e1}$'$} \label{e1p}\end{equation}"
               r"\begin{equation} c=d \label{e2}\end{equation}")
        d = _disp(tex)
        self.assertEqual([x["tags"] for x in d], [["(1)"], ["(1′)"], ["(2)"]])
        self.assertEqual(d[1]["tex"], "a'=b'")  # the \tag leaves tex-math whole, braces and all
        self.assertIn(">(1′)<", _refs(tex, "e1p"))

    def test_tag_span_reads_nested_braces(self):
        span = scan_math(r"\begin{equation} x \tag{$\alpha_{1}$} \end{equation}")[0]
        self.assertEqual(span.tags, [r"$\alpha_{1}$"])
        self.assertEqual(span.tag_starred, [False])
        self.assertEqual(clean_formula(span), "x")

    def test_tag_star_stays_bare(self):
        d = _disp(r"\begin{equation} x \tag*{ProbeA} \end{equation}")
        self.assertEqual(d[0]["tags"], ["ProbeA"])

    def test_tag_already_parenthesized_is_not_wrapped_twice(self):
        d = _disp(r"\begin{equation} x \tag{(A)} \end{equation}")
        self.assertEqual(d[0]["tags"], ["(A)"])


class SubequationsParentLabel(unittest.TestCase):
    def test_label_after_begin_names_the_group(self):
        tex = (r"\begin{equation}x\end{equation}"
               + subequations(r"\begin{subequations}\label{grp}\begin{align}p&=q \label{e6a}\\ r&=s\end{align}"
                              r"\end{subequations}"))
        d = _disp(tex)
        self.assertEqual(d[1]["label_tags"], {"grp": "(2)", "e6a": "(2a)"})
        self.assertIn("grp", d[1]["labels"])
        self.assertEqual(_refs(tex, "grp e6a"),
                         '<xref ref-type="disp-formula" rid="disp0002">(2)</xref> '
                         '<xref ref-type="disp-formula" rid="disp0002">(2a)</xref>')

    def test_label_token_not_left_in_text(self):
        tok = Tokens()
        out = protect(subequations(r"\begin{subequations}\label{grp}\begin{equation}a\end{equation}"
                                   r"\end{subequations}"), tok, {}, "body")
        self.assertNotIn("XJATSLABEL", out)
        self.assertFalse([d for d in tok.items.values() if d["kind"] == "LABEL"])

    def test_group_without_numbered_formula_keeps_its_label(self):
        tok = Tokens()
        out = protect(subequations(r"\begin{subequations}\label{grp} text \end{subequations}"), tok, {}, "body")
        self.assertIn("XJATSLABEL", out)


class CounterCommands(unittest.TestCase):
    def test_preamble_setcounter_is_tracked(self):
        tok = Tokens()
        tok.track(r"\setcounter{equation}{9}")
        protect(r"\begin{equation}a\end{equation}", tok, {}, "body")
        d = [x for x in tok.items.values() if x["kind"] == "DISP"]
        self.assertEqual(d[0]["tags"], ["(10)"])

    def test_skipeq_macro_is_expanded(self):
        macros = collect_macros(r"\newcommand{\skipeq}{\addtocounter{equation}{1}}")[0]
        tok = Tokens()
        protect(r"\begin{equation}a\end{equation}\skipeq\begin{equation}b\end{equation}", tok, macros, "body")
        d = [x for x in tok.items.values() if x["kind"] == "DISP"]
        self.assertEqual([x["tags"] for x in d], [["(1)"], ["(3)"]])

    def test_counterwithout_clears_section_prefix(self):
        tok = Tokens()
        tok.eq_within = 1
        tok.eq_prefix = "3"
        tok.eq_by_section = True
        tok.track(r"\counterwithout{equation}{section}")
        self.assertEqual(tok.eq_within, 0)
        self.assertEqual(tok.eq_prefix, "")
        self.assertFalse(tok.eq_by_section)


if __name__ == "__main__":
    unittest.main()
