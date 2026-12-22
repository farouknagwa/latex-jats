"""Phase 4 follow-ups (DIGEST_V5_DESIGN.md, "Phase 4 follow-up"): the cases the first Phase 4 left unswitched.

  1. floats whose number prints differently in the appendix: a plan per region (body / appendix), each from its verified
     CounterRow, applied by where the float sits relative to \\appendix;
  2. a float counter reset by `chapter` (book / report): taken from a verified row, only when structure says the
     top-level headings are chapters; any other reset stays `unknown` (the links model decides) and a status note says so;
  3. equation formats with \\thechapter / \\thepart: the tracker follows those labels by heading command;
  4. hyperref's \\theH<counter> is an anchor name: never asked, never a format, never a source witness;
  5. \\ContinuedFloat: the number of the continued float repeats the previous float's (caption package); panel letters
     continue across the continued floats when the continuation is read (tests/test_continued_panels.py), else they stay
     unknown with a status note; \\DeclareCaptionSubType of another type no longer blanks figure/table panels.

All offline. The model is a hand-written reply run through verify()."""
from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cost  # noqa: E402,F401
import digest_counters as DC  # noqa: E402
from digest_counters import CounterRow  # noqa: E402
from lxml import etree  # noqa: E402

import links  # noqa: E402
from src import counters as C  # noqa: E402
from src.float_counters import (  # noqa: E402
    _thefloat_plan_source, source_counters, subfloat_continues, subfloat_notes, subfloat_style, thefloat_plan,
    thefloat_plans)
from test_handover_fixes import TempPaper  # noqa: E402

BODY_FIG = r"\thesection.\arabic{figure}"
APP_FIG = r"A.\arabic{figure}"
SIMNUM = r"""\documentclass{article}
\usepackage{graphicx}
\renewcommand{\thefigure}{\thesection.\arabic{figure}}
\begin{document}
\section{One}
\begin{figure}\caption{First body figure here}\end{figure}
\section{Two}
\begin{figure}\caption{Second body figure here}\end{figure}
\begin{figure}\caption{Third body figure here}\end{figure}
\appendix
\renewcommand{\thefigure}{A.\arabic{figure}}\setcounter{figure}{0}
\section{Extra}
\begin{figure}\caption{First appendix figure here}\end{figure}
\begin{figure}\caption{Second appendix figure here}\end{figure}
\end{document}
"""


def article(body: str):
    return etree.fromstring(f"<article><body>{body}</body></article>")


def figs_of(xml: str):
    return list(article(xml).iter("fig"))


SIM_XML = ("<sec id='s1'><label>1</label><fig id='f1'/></sec>"
           "<sec id='s2'><label>2</label><fig id='f2'/><fig id='f3'/></sec>"
           "<app id='a1'><label>A</label><fig id='f4'/><fig id='f5'/></app>")


def rows(*r):
    C.set_rows(list(r), [])


def fig_row(fmt, region="body", reset=()):
    return {"counter": "figure", "region": region, "format": fmt, "reset_by": list(reset)}


class Cleared(unittest.TestCase):
    def setUp(self):
        C.clear()
        C._LOGGED.clear()

    def tearDown(self):
        C.clear()


# ---------------------------------------------------------------------------------------------------------------------
# 1. appendix prints differently

class RegionPlans(Cleared):
    def test_float_plans_only_when_the_regions_differ(self):
        rows(fig_row(BODY_FIG), fig_row(APP_FIG, "appendix"))
        self.assertEqual(C.float_plans("figure"), {"body": ("section", "thesection", False), "appendix": ("prefix", "A")})
        self.assertIsNone(C.float_plan("figure"))                    # the one-plan reader still declines
        rows(fig_row(BODY_FIG), fig_row(BODY_FIG, "appendix"))        # same print: one plan
        self.assertIsNone(C.float_plans("figure"))
        self.assertEqual(C.float_plan("figure"), ("section", "thesection", False))
        rows(fig_row(BODY_FIG))
        self.assertIsNone(C.float_plans("figure"))

    def test_a_region_code_cannot_link_stays_unknown_and_is_noted(self):
        rows(fig_row(r"\arabic{figure}"), fig_row(r"\Roman{figure}", "appendix"))
        self.assertEqual(C.float_plans("figure"), {"body": "arabic", "appendix": "unknown"})
        text = "\n".join(C.notes())
        self.assertIn("figure numbers print differently in the appendix", text)
        self.assertIn("links model decides", text)

    def test_a_literal_prefix_without_a_dot_is_a_plan_code_can_link(self):
        # `S\arabic{figure}` prints S1, S2: a verified row (code measured the format from the source) gives the plan
        rows(fig_row(r"\arabic{figure}"), fig_row(r"S\arabic{figure}", "appendix"))
        self.assertEqual(C.float_plans("figure"), {"body": "arabic", "appendix": ("prefix", "S", "")})
        self.assertEqual(C.notes(), [])
        rows(fig_row(r"\arabic{figure}"), fig_row(r"S\arabic{figure}", "appendix", ["section"]))   # a reset: not linkable
        self.assertEqual(C.float_plans("figure"), {"body": "arabic", "appendix": "unknown"})

    def test_linkable_regions_need_no_note(self):
        rows(fig_row(BODY_FIG), fig_row(APP_FIG, "appendix"))
        self.assertEqual(C.notes(), [])

    def test_static_region_reading_agrees_with_the_rows_on_the_simnum_shape(self):
        self.assertEqual(thefloat_plan(SIMNUM, "figure"), "unknown")                 # the whole-document reader: unchanged
        self.assertEqual(_thefloat_plan_source(SIMNUM, "figure", "body"), ("section", "thesection", False))
        self.assertEqual(_thefloat_plan_source(SIMNUM, "figure", "appendix"), ("prefix", "A"))
        self.assertEqual(_thefloat_plan_source(SIMNUM, "table", "appendix"), "default")

    def test_thefloat_plans_takes_the_region_rows(self):
        self.assertIsNone(thefloat_plans(SIMNUM, "figure"))                           # no rows: unchanged
        rows(fig_row(BODY_FIG), fig_row(APP_FIG, "appendix"))
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(thefloat_plans(SIMNUM, "figure"), {"body": ("section", "thesection", False), "appendix": ("prefix", "A")})
        self.assertEqual(err.getvalue(), "")                                          # code reads the same: nothing to log

    def test_a_disagreement_with_the_static_region_reading_is_logged_and_the_row_wins(self):
        flat = r"\begin{document}\begin{figure}\caption{x y z}\end{figure}\appendix\end{document}"
        rows(fig_row(BODY_FIG), fig_row(APP_FIG, "appendix"))
        err = io.StringIO()
        with redirect_stderr(err):
            plans = thefloat_plans(flat, "figure")
        self.assertEqual(plans["appendix"], ("prefix", "A"))
        self.assertIn("counters: figure numbers (appendix) model=('prefix', 'A') static=default", err.getvalue())

    def test_source_counters_split_the_floats_at_appendix(self):
        sc = source_counters(SIMNUM)
        self.assertEqual(sc.figure_numbers, ["1", "2", "3", "1", "2"])               # \setcounter{figure}{0} after \appendix
        self.assertEqual(sc.figure_regions, ["body", "body", "body", "appendix", "appendix"])
        self.assertEqual([c.region for c in sc.captions], sc.figure_regions)

    def test_appendix_inside_a_definition_is_not_the_start_of_the_appendix(self):
        flat = (r"\begin{document}\renewcommand{\appendixname}{x}\newcommand{\go}{\appendix}"
                r"\begin{figure}\caption{only body figure}\end{figure}\end{document}")
        self.assertEqual(source_counters(flat).figure_regions, ["body"])
        flat2 = r"\begin{document}\begin{appendices}\begin{figure}\caption{appendix figure x}\end{figure}\end{appendices}\end{document}"
        self.assertEqual(source_counters(flat2).figure_regions, ["appendix"])

    def test_each_float_takes_the_plan_of_its_region(self):
        rows(fig_row(BODY_FIG), fig_row(APP_FIG, "appendix"))
        sc = source_counters(SIMNUM)
        report: dict = {}
        out = links.code_float_numbers(figs_of(SIM_XML), "figure", SIMNUM, sc.figure_numbers, sc.figure_regions, None, report,
                                       sc.figure_continued)
        self.assertEqual(out, {"f1": "1.1", "f2": "2.2", "f3": "2.3", "f4": "A.1", "f5": "A.2"})
        self.assertEqual(report["figure"]["decided_by"], "code")

    def test_without_rows_the_old_answer_is_kept(self):
        sc = source_counters(SIMNUM)
        self.assertIsNone(links.code_float_numbers(figs_of(SIM_XML), "figure", SIMNUM, sc.figure_numbers, sc.figure_regions))

    def test_appendix_plan_with_a_reset_per_section(self):
        flat = (r"\begin{document}\begin{figure}\caption{body fig one}\end{figure}\begin{figure}\caption{body fig two}\end{figure}"
                r"\appendix\numberwithin{figure}{section}"
                r"\begin{figure}\caption{app fig one here}\end{figure}\begin{figure}\caption{app fig two here}\end{figure}"
                r"\begin{figure}\caption{app fig three}\end{figure}\end{document}")
        xml = ("<sec id='s1'><label>1</label><fig id='f1'/><fig id='f2'/></sec>"
               "<app id='a'><label>A</label><fig id='f3'/><fig id='f4'/></app><app id='b'><label>B</label><fig id='f5'/></app>")
        rows(fig_row(r"\arabic{figure}"), fig_row(r"\thesection.\arabic{figure}", "appendix", ["section"]))
        sc = source_counters(flat)
        self.assertEqual(sc.figure_regions, ["body", "body", "appendix", "appendix", "appendix"])
        out = links.code_float_numbers(figs_of(xml), "figure", flat, sc.figure_numbers, sc.figure_regions)
        self.assertEqual(out, {"f1": "1", "f2": "2", "f3": "A.1", "f4": "A.2", "f5": "B.1"})

    def test_a_region_code_cannot_link_is_left_to_the_links_model(self):
        rows(fig_row(r"\arabic{figure}"), fig_row(r"\Roman{figure}", "appendix"))
        sc = source_counters(SIMNUM)
        report: dict = {}
        self.assertIsNone(links.code_float_numbers(figs_of(SIM_XML), "figure", SIMNUM, sc.figure_numbers, sc.figure_regions, None, report))
        self.assertIn("links model", report["figure"]["decided_by"])

    def test_xml_and_source_must_agree_on_which_floats_are_in_the_appendix(self):
        rows(fig_row(BODY_FIG), fig_row(APP_FIG, "appendix"))
        sc = source_counters(SIMNUM)
        wrong = ("<sec id='s1'><label>1</label><fig id='f1'/></sec>"
                 "<app id='a1'><label>A</label><fig id='f2'/><fig id='f3'/><fig id='f4'/><fig id='f5'/></app>")
        self.assertIsNone(links.code_float_numbers(figs_of(wrong), "figure", SIMNUM, sc.figure_numbers, sc.figure_regions))

    def test_counts_that_do_not_match_are_not_numbered(self):
        rows(fig_row(BODY_FIG), fig_row(APP_FIG, "appendix"))
        sc = source_counters(SIMNUM)
        self.assertIsNone(links.code_float_numbers(figs_of(SIM_XML)[:-1], "figure", SIMNUM, sc.figure_numbers, sc.figure_regions))

    def test_no_appendix_floats_means_only_the_body_plan_is_needed(self):
        flat = r"\begin{document}\begin{figure}\caption{only body figure}\end{figure}\appendix\end{document}"
        rows(fig_row(BODY_FIG), fig_row(r"S\arabic{figure}", "appendix"))
        sc = source_counters(flat)
        out = links.code_float_numbers(figs_of("<sec id='s'><label>3</label><fig id='f1'/></sec>"), "figure", flat,
                                       sc.figure_numbers, sc.figure_regions)
        self.assertEqual(out, {"f1": "3.1"})


class RegionRowsVerify(TempPaper):
    """The rows that reach the consumer are the ones verify() accepts: a hand-written reply, as the model would give it."""

    def setUp(self):
        super().setUp()
        C.clear()
        src = self.dir / "01_sources"
        (src / "files").mkdir(parents=True)
        (src / "main_flat.tex").write_text(SIMNUM, encoding="utf-8")
        (self.dir / "03_latex_digest").mkdir()
        (self.dir / "03_latex_digest" / "latex_digest.json").write_text(json.dumps(
            {"macro_table": [], "heading_commands": [], "non_heading_commands": [], "theorems": [], "environments": [],
             "other_definitions": [], "external_names": []}), encoding="utf-8")

    def tearDown(self):
        C.clear()
        super().tearDown()

    def test_the_simnum_reply_verifies_and_is_consumed(self):
        paper = DC.build_paper(self.pid)[0]
        asked = DC.candidate_keys(paper)
        reply = [
            CounterRow(counter="figure", format=BODY_FIG, source=r"\renewcommand{\thefigure}{\thesection.\arabic{figure}}"),
            CounterRow(counter="figure", region="appendix", format=APP_FIG, source=r"\renewcommand{\thefigure}{A.\arabic{figure}}"),
        ]
        per, whole, _w, _a = DC.verify(reply, [], asked, paper)
        self.assertEqual((per, whole), ({}, []))
        good, _k, dropped = DC.accepted_rows(reply, [], asked, paper)
        self.assertEqual(dropped, [])
        C.set_rows(good, [])
        self.assertEqual(C.float_plans("figure"), {"body": ("section", "thesection", False), "appendix": ("prefix", "A")})

    def test_an_appendix_row_that_contradicts_the_source_is_rejected(self):
        paper = DC.build_paper(self.pid)[0]
        reply = [CounterRow(counter="figure", format=BODY_FIG, source=r"\renewcommand{\thefigure}{\thesection.\arabic{figure}}"),
                 CounterRow(counter="figure", region="appendix", format=r"B.\arabic{figure}",
                            source=r"\renewcommand{\thefigure}{A.\arabic{figure}}")]
        per, whole, _w, _a = DC.verify(reply, [], DC.candidate_keys(paper), paper)
        self.assertTrue(any("the format must say so" in p for p in per["counter:figure:appendix"]), per)
        self.assertNotIn("counter:figure:body", per)


# ---------------------------------------------------------------------------------------------------------------------
# 2. reset by chapter / other counters

BOOK_XML = ("<sec id='c1'><label>1</label><sec id='s11'><label>1.1</label><fig id='f1'/><fig id='f2'/></sec></sec>"
            "<sec id='c2'><label>2</label><fig id='f3'/></sec>")


class ChapterFloats(Cleared):
    def test_chapter_plan_from_a_verified_row(self):
        rows(fig_row(r"\thechapter.\arabic{figure}", reset=["chapter"]))
        self.assertEqual(C.float_plan("figure"), ("chapter", "thechapter", True))
        rows(fig_row(r"\arabic{chapter}.\arabic{figure}", reset=["chapter"]))
        self.assertEqual(C.float_plan("figure"), ("chapter", "arabic", True))
        rows(fig_row(r"\thechapter.\arabic{figure}"))                       # running counter with a chapter prefix
        self.assertEqual(C.float_plan("figure"), ("chapter", "thechapter", False))

    def test_other_resets_stay_unknown_and_are_noted(self):
        for reset in (["part"], ["subsection"], ["myctr"], ["chapter", "section"]):
            rows(fig_row(r"\thechapter.\arabic{figure}", reset=reset))
            self.assertEqual(C.float_plan("figure"), "unknown", reset)
        rows(fig_row(r"\thesection.\arabic{figure}", reset=["chapter"]))     # section prefix, chapter reset: not a shape code links
        self.assertEqual(C.float_plan("figure"), "unknown")
        text = "\n".join(C.notes())
        self.assertIn("figure numbers print as", text)
        self.assertIn("links model decides", text)

    def test_a_chapter_row_numbers_the_floats_when_structure_says_chapters(self):
        flat = r"\documentclass{book}\begin{document}\chapter{A}\begin{figure}\caption{one two three}\end{figure}\end{document}"
        rows(fig_row(r"\thechapter.\arabic{figure}", reset=["chapter"]))
        err = io.StringIO()
        with redirect_stderr(err):
            plan = thefloat_plan(flat, "figure")
        self.assertEqual(plan, ("chapter", "thechapter", True))                 # the source shows no \counterwithin: a class rule
        self.assertIn("counters: figure numbers model=('chapter', 'thechapter', True) static=default", err.getvalue())
        figs = figs_of(BOOK_XML)
        out = links.code_float_numbers(figs, "figure", flat, ["1", "2", "1"], ["body"] * 3, "chapter")
        self.assertEqual(out, {"f1": "1.1", "f2": "1.2", "f3": "2.1"})

    def test_a_chapter_plan_is_not_applied_without_chapter_structure(self):
        flat = r"\begin{document}\end{document}"
        rows(fig_row(r"\thechapter.\arabic{figure}", reset=["chapter"]))
        figs = figs_of(BOOK_XML)
        for top in (None, "section", "part"):
            self.assertIsNone(links.code_float_numbers(figs, "figure", flat, ["1", "2", "1"], ["body"] * 3, top), top)

    def test_a_section_plan_is_not_applied_to_a_book(self):
        rows(fig_row(BODY_FIG, reset=["section"]))
        figs = figs_of(BOOK_XML)
        self.assertIsNone(links.code_float_numbers(figs, "figure", "", ["1", "2", "1"], ["body"] * 3, "chapter"))
        self.assertIsNotNone(links.code_float_numbers(figs, "figure", "", ["1", "2", "1"], ["body"] * 3, "section"))
        self.assertIsNotNone(links.code_float_numbers(figs, "figure", "", ["1", "2", "1"], ["body"] * 3, None))   # no structure: as before

    def test_running_chapter_prefix_uses_the_source_counter(self):
        rows(fig_row(r"\thechapter.\arabic{figure}"))
        figs = figs_of(BOOK_XML)
        out = links.code_float_numbers(figs, "figure", "", ["1", "2", "3"], ["body"] * 3, "chapter")
        self.assertEqual(out, {"f1": "1.1", "f2": "1.2", "f3": "2.3"})

    def test_top_level_command_from_structure(self):
        class P(TempPaper):
            def runTest(self):
                pass
        p = P()
        p.setUp()
        try:
            (p.dir / "04_structure").mkdir()
            path = p.dir / "04_structure" / "structure.json"

            def heads(*rows_):
                path.write_text(json.dumps({"headings": [{"command": c, "level": lv, "label": lab} for c, lv, lab in rows_]}),
                                encoding="utf-8")
            heads(("chapter", 1, "1"), ("section", 2, "1.1"), ("chapter", 1, "2"))
            self.assertEqual(links.top_level_command(p.pid), "chapter")
            heads(("section", 1, "1"), ("subsection", 2, "1.1"), ("section", 1, "A"))
            self.assertEqual(links.top_level_command(p.pid), "section")
            heads(("section", 1, "1"), ("chapter", 1, "2"))
            self.assertIsNone(links.top_level_command(p.pid))                    # mixed: not decided
            heads(("section", 1, ""))
            self.assertIsNone(links.top_level_command(p.pid))                    # nothing numbered
            path.unlink()
            self.assertIsNone(links.top_level_command(p.pid))
        finally:
            p.tearDown()


BOOK = r"""\documentclass{book}
\usepackage{graphicx}
\begin{document}
\chapter{One}
\begin{equation} x = 1 \end{equation}
\begin{figure}\caption{First figure here}\end{figure}
\end{document}
"""


class BookRows(TempPaper):
    """A book/report class numbers figures and equations within chapters; the archive does not show it, so the row
    stands on class knowledge (stored with a warning, the PDF is the evidence) and is verified like any other."""

    def setUp(self):
        super().setUp()
        C.clear()
        (self.dir / "01_sources" / "files").mkdir(parents=True)
        (self.dir / "01_sources" / "main_flat.tex").write_text(BOOK, encoding="utf-8")
        (self.dir / "03_latex_digest").mkdir()
        (self.dir / "03_latex_digest" / "latex_digest.json").write_text(json.dumps(
            {"macro_table": [], "heading_commands": [], "non_heading_commands": [], "theorems": [], "environments": [],
             "other_definitions": [], "external_names": []}), encoding="utf-8")

    def tearDown(self):
        C.clear()
        super().tearDown()

    def run_rows(self, rows_):
        paper = DC.build_paper(self.pid)[0]
        per, whole, _w, warn = DC.verify(rows_, [], DC.candidate_keys(paper), paper)
        return whole + [p for ps in per.values() for p in ps], warn

    def test_chapter_rows_from_class_knowledge_pass_with_a_warning(self):
        kw = dict(origin="class-knowledge", reason="book numbers floats and equations within chapters")
        probs, warn = self.run_rows([
            CounterRow(counter="equation", format=r"\thechapter.\arabic{equation}", reset_by=["chapter"], **kw),
            CounterRow(counter="figure", format=r"\thechapter.\arabic{figure}", reset_by=["chapter"], **kw)])
        self.assertEqual(probs, [])
        self.assertIn("class-knowledge", warn["counter:figure:body"])

    def test_without_a_reason_the_row_is_rejected(self):
        probs, _warn = self.run_rows([
            CounterRow(counter="equation", format=r"\thechapter.\arabic{equation}", reset_by=["chapter"]),
            CounterRow(counter="figure", format=r"\thechapter.\arabic{figure}", reset_by=["chapter"])])
        self.assertEqual(len([p for p in probs if "not in the source" in p or "nothing in the paper changes" in p]), 2, probs)

    def test_a_verified_row_becomes_the_plan_and_a_note_free_status(self):
        kw = dict(origin="class-knowledge", reason="book")
        row = CounterRow(counter="figure", format=r"\thechapter.\arabic{figure}", reset_by=["chapter"], **kw)
        paper = DC.build_paper(self.pid)[0]
        good, _k, dropped = DC.accepted_rows([CounterRow(counter="equation", format=r"\arabic{equation}"), row], [],
                                             DC.candidate_keys(paper), paper)
        self.assertEqual(dropped, [])
        C.set_rows(good, [])
        self.assertEqual(C.float_plan("figure"), ("chapter", "thechapter", True))
        self.assertEqual(C.notes(), [])


# ---------------------------------------------------------------------------------------------------------------------
# 3. equation numbers with \thechapter / \thepart

class EquationChapters(Cleared):
    def tokens(self, row, appendix=None):
        import normalize
        rows_ = [{"counter": "equation", "region": "body", **row}]
        if appendix:
            rows_.append({"counter": "equation", "region": "appendix", **appendix})
        C.set_rows(rows_, [])
        t = normalize.Tokens()
        with redirect_stderr(io.StringIO()):
            t.use_counters()
        return t

    def head(self, t, label, command, level=1):
        tok = t.add("HEAD", {"label": label, "level": level, "command": command})
        t.track(tok)

    def eq(self, t):
        t.auto_eq += 1
        return t.eq_number(t.auto_eq)

    def test_chapter_prefix_and_reset_by_chapter(self):
        t = self.tokens({"format": r"\thechapter.\arabic{equation}", "reset_by": ["chapter"]})
        self.assertEqual(t.eq_number(5), "5")                     # no chapter seen yet: today's reading
        self.head(t, "1", "chapter")
        self.head(t, "1.1", "section", 2)
        self.assertEqual([self.eq(t), self.eq(t)], ["1.1", "1.2"])
        self.head(t, "1.2", "section", 2)
        self.assertEqual(self.eq(t), "1.3")                       # a section does not reset it
        self.head(t, "2", "chapter")
        self.assertEqual(self.eq(t), "2.1")                       # a chapter does

    def test_a_chapter_row_in_a_paper_with_chapter_at_level_two(self):
        """\\part at level 1, \\chapter at level 2: the chapter label is found by command, not by level."""
        t = self.tokens({"format": r"\thechapter.\arabic{equation}", "reset_by": ["chapter"]})
        self.head(t, "I", "part", 1)
        self.head(t, "3", "chapter", 2)
        self.assertEqual(self.eq(t), "3.1")

    def test_section_inside_chapter_is_found_by_command(self):
        """\\thesection of a book is the section's own label (1.2), not the chapter's (level 1)."""
        t = self.tokens({"format": r"\thesection.\arabic{equation}", "reset_by": ["section"]})
        self.head(t, "4", "chapter", 1)
        self.head(t, "4.2", "section", 2)
        self.assertEqual(t.eq_number(1), "4.2.1")

    def test_appendix_chapter_letter(self):
        t = self.tokens({"format": r"\thechapter.\arabic{equation}", "reset_by": ["chapter"]})
        self.head(t, "3", "chapter")
        t.track(r"\appendix")
        t.in_appendix = False       # the appendix row is the body's when no appendix row exists
        self.head(t, "A", "chapter")
        self.assertEqual(self.eq(t), "A.1")

    def test_part_label(self):
        t = self.tokens({"format": r"\thepart.\arabic{equation}", "reset_by": ["part"]})
        self.head(t, "II", "part", 1)
        self.assertEqual(self.eq(t), "II.1")
        self.head(t, "III", "part", 1)
        self.assertEqual(self.eq(t), "III.1")

    def test_the_value_of_a_chapter_counter_is_not_tracked(self):
        t = self.tokens({"format": r"\arabic{chapter}.\arabic{equation}", "reset_by": ["chapter"]})
        self.head(t, "2", "chapter")
        self.assertEqual(self.eq(t), "1")                         # not renderable: today's reading, not a guess

    def test_without_a_row_nothing_changes(self):
        import normalize
        C.clear()
        t = normalize.Tokens()
        t.use_counters()
        tok = t.add("HEAD", {"label": "2", "level": 1, "command": "chapter"})
        t.track(tok)
        self.assertEqual(t.eq_number(3), "3")
        self.assertEqual(t.cmd_label, {})

    def test_heading_tokens_carry_the_command(self):
        import inspect
        import normalize
        self.assertIn('"command": h.get("command", "")', inspect.getsource(normalize))


# ---------------------------------------------------------------------------------------------------------------------
# 4. hyperref \theH<counter>

THEH_FLAT = r"""\documentclass{article}
\usepackage{hyperref}
\renewcommand{\theHfigure}{\thesection.\arabic{figure}}
\renewcommand{\theHsection}{\arabic{section}}
\begin{document}
\section{One}
\begin{figure}\caption{First figure here}\end{figure}
\end{document}
"""


class HyperrefAnchors(TempPaper):
    def setUp(self):
        super().setUp()
        C.clear()
        src = self.dir / "01_sources"
        (src / "files").mkdir(parents=True)
        (src / "main_flat.tex").write_text(THEH_FLAT, encoding="utf-8")
        (self.dir / "03_latex_digest").mkdir()
        (self.dir / "03_latex_digest" / "latex_digest.json").write_text(json.dumps(
            {"macro_table": [], "heading_commands": [], "non_heading_commands": [], "theorems": [], "environments": [],
             "other_definitions": [], "external_names": []}), encoding="utf-8")

    def tearDown(self):
        C.clear()
        super().tearDown()

    def paper(self, flat=None):
        if flat is not None:
            (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        return DC.build_paper(self.pid)[0]

    def problems(self, rows_, paper):
        per, whole, _w, _a = DC.verify(rows_, [], DC.candidate_keys(paper), paper)
        return whole + [p for ps in per.values() for p in ps]

    def test_anchor_names_are_not_candidates_and_are_kept_apart(self):
        p = self.paper()
        self.assertEqual([k for k in DC.candidate_keys(p)], [("counter", "figure")])
        self.assertEqual(sorted(e.counter for e in p.events if e.op == "theH"), ["Hfigure", "Hsection"])
        self.assertFalse([e for e in p.events if e.op == "the"])

    def test_the_anchor_is_not_the_printed_format(self):
        m = DC.measured_for(self.paper(), "figure", "body")
        self.assertEqual((m.fmt, m.status), (r"\arabic{figure}", "default"))       # \theHfigure did not become \thefigure
        self.assertEqual(m.sites, [])

    def test_a_row_cannot_stand_on_the_anchor_line(self):
        p = self.paper()
        row = CounterRow(counter="figure", format=BODY_FIG, source=r"\renewcommand{\theHfigure}{\thesection.\arabic{figure}}")
        probs = self.problems([row], p)
        self.assertTrue(any("anchor name" in x and "never printed" in x for x in probs), probs)

    def test_a_format_cannot_use_an_anchor(self):
        p = self.paper()
        row = CounterRow(counter="figure", format=r"\theHsection.\arabic{figure}", origin="class-knowledge", reason="x")
        probs = self.problems([row], p)
        self.assertTrue(any("hyperref's anchor name" in x for x in probs), probs)

    def test_the_honest_default_row_passes(self):
        row = CounterRow(counter="figure", format=r"\arabic{figure}")
        self.assertEqual(self.problems([row], self.paper()), [])

    def test_the_payload_says_the_anchor_is_not_a_format(self):
        p = self.paper()
        import latex_digest as D
        flat = (self.dir / "01_sources" / "main_flat.tex").read_text(encoding="utf-8")
        payload = DC.build_payload(flat, None, {}, set(), p, DC.candidate_keys(p))
        self.assertIn(r"hyperref sets \theHfigure", payload)

    def test_a_counter_really_named_like_an_anchor_is_a_counter(self):
        flat = THEH_FLAT.replace(r"\begin{document}", r"\newcounter{Hypothesis}\renewcommand{\theHypothesis}{\Roman{Hypothesis}}" "\n" r"\begin{document}")
        p = self.paper(flat)
        self.assertIn(("counter", "Hypothesis"), DC.candidate_keys(p))
        m = DC.measured_for(p, "Hypothesis", "body")
        self.assertEqual((m.fmt, m.status), (r"\Roman{Hypothesis}", "source"))

    def test_expander_names_the_mistake(self):
        with self.assertRaises(C.Unexpandable) as cm:
            C.expand_format(r"\theHsection.\arabic{figure}", {"figure": 3, "section": 2})
        self.assertIn("anchor name", str(cm.exception))
        self.assertEqual(C.expand_format(r"\thesection.\arabic{figure}", {"figure": 3, "section": 2}), "2.3")
        # a counter that really has this name and a row is expanded as a counter
        self.assertEqual(C.expand_format(r"\theHypothesis", {"Hypothesis": 3}, rows={"Hypothesis": r"\Roman{Hypothesis}"}), "III")

    def test_other_readers_do_not_take_the_anchor_for_a_format(self):
        import normalize
        from src.float_counters import footnote_label_plan
        src = r"\renewcommand{\theHfigure}{\arabic{section}.\arabic{figure}}\renewcommand{\theHtable}{\arabic{table}}"
        self.assertEqual(thefloat_plan(src, "figure"), "default")
        self.assertEqual(thefloat_plan(src, "table"), "default")
        # equations: \theHequation is not \theequation
        t = normalize.Tokens()
        t.track(r"\renewcommand{\theHequation}{\thesection.\arabic{equation}}")
        self.assertEqual((t.eq_prefix, t.eq_by_section, t.eq_number(3)), ("", False, "3"))
        # theorems: the walker's \jatsThmCnt rewrite does not see \theHlemma as the format of `lemma`
        out = normalize.rewrite_thm_counters(r"\renewcommand{\theHlemma}{\arabic{section}.\arabic{lemma}}", {"lemma"})
        self.assertNotIn("jatsThmCnt", out)
        self.assertEqual(footnote_label_plan(r"\renewcommand{\theHfootnote}{\fnsymbol{footnote}}\begin{document}\maketitle\footnote{a}").style_after, "arabic")

    def test_the_prompt_tells_the_model(self):
        from src.prompting import assemble
        text = assemble("latex_digest/counters").text
        self.assertIn(r"\theH<counter>", text)
        self.assertIn("never printed", text)


# ---------------------------------------------------------------------------------------------------------------------
# 5. \ContinuedFloat / \DeclareCaptionSubType

CONT = r"""\documentclass{article}
\usepackage{subcaption}
\begin{document}
\begin{figure}\caption{First figure with panels}\end{figure}
\begin{figure}\ContinuedFloat\caption{Second part of the first figure}\end{figure}
\begin{figure}\caption{Third figure here again}\end{figure}
\begin{table}\caption{A table in the middle}\end{table}
\begin{table}\ContinuedFloat\caption{More rows of the table}\end{table}
\end{document}
"""


class ContinuedFloats(Cleared):
    def test_the_number_of_a_continued_float_repeats(self):
        sc = source_counters(CONT)
        self.assertEqual(sc.figure_numbers, ["1", "1", "2"])
        self.assertEqual(sc.figure_continued, [False, True, False])
        self.assertEqual(sc.table_numbers, ["1", "1"])
        self.assertEqual(sc.table_continued, [False, True])
        self.assertEqual([c.continued for c in sc.captions], [False, True, False, False, True])

    def test_it_needs_the_caption_package(self):
        sc = source_counters(CONT.replace(r"\usepackage{subcaption}", ""))
        self.assertEqual(sc.figure_numbers, ["1", "2", "3"])            # nothing says what \ContinuedFloat does: as before
        self.assertEqual(sc.figure_continued, [False, False, False])

    def test_the_starred_form_is_not_read(self):
        sc = source_counters(CONT.replace(r"\ContinuedFloat", r"\ContinuedFloat*", 1))
        self.assertEqual(sc.figure_numbers, ["1", "2", "3"])

    def test_the_continuation_must_be_in_the_floats_own_environment(self):
        flat = (r"\usepackage{caption}\begin{document}\begin{figure}\caption{First float here}\end{figure}\ContinuedFloat"
                r"\begin{figure}\caption{Second float here}\end{figure}\end{document}")
        self.assertEqual(source_counters(flat).figure_numbers, ["1", "2"])

    def test_the_later_floats_keep_the_right_numbers_under_a_running_prefix(self):
        flat = r"\renewcommand{\thefigure}{B.\arabic{figure}}" + CONT
        sc = source_counters(flat)
        xml = "<fig id='f1'/><fig id='f2'/><fig id='f3'/>"
        self.assertEqual(links.code_float_numbers(figs_of(xml), "figure", flat, sc.figure_numbers, sc.figure_regions, None, None,
                                                  sc.figure_continued),
                         {"f1": "B.1", "f2": "B.1", "f3": "B.2"})

    def test_with_a_reset_per_section_the_repeat_is_in_the_same_section_only(self):
        flat = r"\numberwithin{figure}{section}" + CONT
        sc = source_counters(flat)
        same = "<sec id='s'><label>2</label><fig id='f1'/><fig id='f2'/><fig id='f3'/></sec>"
        self.assertEqual(links.code_float_numbers(figs_of(same), "figure", flat, sc.figure_numbers, sc.figure_regions, None, None,
                                                  sc.figure_continued),
                         {"f1": "2.1", "f2": "2.1", "f3": "2.2"})
        split = "<sec id='s'><label>2</label><fig id='f1'/></sec><sec id='t'><label>3</label><fig id='f2'/><fig id='f3'/></sec>"
        self.assertIsNone(links.code_float_numbers(figs_of(split), "figure", flat, sc.figure_numbers, sc.figure_regions, None, None,
                                                   sc.figure_continued))

    def test_panel_letters_continue_when_the_continuation_is_read(self):
        sub = CONT.replace(r"\begin{figure}\caption{First", r"\begin{figure}\begin{subfigure}x\caption{p}\end{subfigure}\caption{First", 1)
        self.assertEqual(subfloat_style(sub, "figure"), "alph")
        self.assertTrue(subfloat_continues(sub, "figure"))
        C.set_rows([{"counter": "subfigure", "region": "body", "format": r"(\alph{subfigure})", "reset_by": ["figure"]}], [])
        self.assertEqual(subfloat_style(sub, "figure"), "alph")          # a verified row that agrees keeps it
        C.set_rows([{"counter": "subfigure", "region": "body", "format": r"(\alph{subfigure})", "reset_by": ["section"]}], [])
        self.assertEqual(subfloat_style(sub, "figure"), "unknown")       # a row that says another counter restarts them: not known
        self.assertFalse(subfloat_continues(sub, "figure"))
        text = "\n".join(subfloat_notes(sub))
        self.assertIn("ContinuedFloat x2", text)
        self.assertIn("repeats the previous float's", text)

    def test_panel_letters_stay_unknown_with_a_note_that_says_why_when_it_is_not_read(self):
        sub = CONT.replace(r"\begin{figure}\caption{First", r"\begin{figure}\begin{subfigure}x\caption{p}\end{subfigure}\caption{First", 1)
        for bad, why in ((sub.replace(r"\ContinuedFloat", r"\ContinuedFloat*", 1), "starred"),
                         (sub.replace(r"\usepackage{subcaption}", ""), "not loaded")):
            self.assertEqual(subfloat_style(bad, "figure"), "unknown", why)
            self.assertFalse(subfloat_continues(bad, "figure"), why)
            text = "\n".join(subfloat_notes(bad))
            self.assertIn("ContinuedFloat x2", text)
            self.assertIn("sub-float letters are left out", text)

    def test_the_note_without_subfloats_is_only_about_numbers(self):
        text = "\n".join(subfloat_notes(CONT))
        self.assertIn("repeats the previous float's", text)
        self.assertNotIn("panel letters", text)

    def test_the_note_when_the_package_is_not_loaded(self):
        text = "\n".join(subfloat_notes(CONT.replace(r"\usepackage{subcaption}", "")))
        self.assertIn("not loaded", text)
        self.assertIn("numbered as a new float", text)

    def test_no_continued_float_no_note(self):
        self.assertEqual(subfloat_notes(r"\begin{document}\begin{figure}\caption{a b c}\end{figure}\end{document}"), [])


class DeclareSubType(Cleared):
    def test_another_type_does_not_blank_figure_panels(self):
        src = r"\DeclareCaptionSubType{algorithm}\DeclareCaptionSubType*[roman]{listing}"
        self.assertEqual(subfloat_style(src, "figure"), "alph")
        self.assertEqual(subfloat_style(src, "table"), "alph")
        self.assertEqual(subfloat_notes(src), [])

    def test_the_same_type_is_left_to_a_verified_row(self):
        src = r"\DeclareCaptionSubType[roman]{figure}"
        self.assertEqual(subfloat_style(src, "figure"), "unknown")
        self.assertEqual(subfloat_style(src, "table"), "alph")           # the other kind is not touched
        C.set_rows([{"counter": "subfigure", "region": "body", "format": r"(\roman{subfigure})"}], [])
        self.assertEqual(subfloat_style(src, "figure"), "roman")
        self.assertIn("DeclareCaptionSubType for figure", "\n".join(subfloat_notes(src)))


class StatusNotes(TempPaper):
    def test_status_carries_the_float_notes(self):
        import status
        src = self.dir / "01_sources"
        src.mkdir()
        (src / "main_flat.tex").write_text(CONT, encoding="utf-8")
        from unittest import mock
        with mock.patch.object(status, "paper_dir", lambda pid: self.tmp / pid):
            self.assertIn("ContinuedFloat", "\n".join(subfloat_notes((src / "main_flat.tex").read_text(encoding="utf-8"))))
        self.assertIn("subfloat_notes", Path(status.__file__).read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
