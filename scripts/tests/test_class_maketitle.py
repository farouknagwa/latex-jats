"""The title-note mark: what the class's \\maketitle prints (src/class_maketitle.py), what the PDF prints
(src/title_marks.py), and how footnote_label_plan / digest_counters use them.

The class-structure parser is tested against excerpts of the REAL article.cls, report.cls, book.cls and
quantumarticle.cls of the the latex-jats-tex Docker image (tests/fixtures/class_maketitle/), kept verbatim, and,
behind LATEX_JATS_DOCKER_TESTS=1, against what LaTeX itself prints when it compiles the same documents.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from io import StringIO
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import counters as C  # noqa: E402
from src import title_marks as T  # noqa: E402
from src.class_maketitle import maketitle_reading, titlepage_value  # noqa: E402
from src.float_counters import (class_maketitle_reading, class_maketitle_uses_fnsymbol,  # noqa: E402
                                documentclass_of, footnote_label_plan, title_scope_positions)

FIX = Path(__file__).resolve().parent / "fixtures" / "class_maketitle"


def fixture(name: str) -> str:
    return (FIX / f"{name}.excerpt.cls").read_text(encoding="utf-8")


def no_class(_name: str):
    return None


class RealClassExcerpts(unittest.TestCase):
    """article: notitlepage by default, report/book: titlepage; the options titlepage / notitlepage decide."""

    def read(self, cls, *options):
        return maketitle_reading(fixture(cls), options, no_class)

    def test_defaults(self):
        self.assertIs(self.read("article").value, True)
        self.assertIs(self.read("report").value, False)
        self.assertIs(self.read("book").value, False)

    def test_the_branch_that_is_compiled_is_the_one_read(self):
        self.assertEqual(self.read("article").titlepage, False)
        self.assertEqual(self.read("report").titlepage, True)

    def test_options_override_the_default(self):
        self.assertIs(self.read("article", "titlepage").value, False)
        self.assertIs(self.read("report", "notitlepage").value, True)
        self.assertIs(self.read("book", "11pt", "twoside", "notitlepage").value, True)
        self.assertIs(self.read("report", "11pt", "titlepage").value, False)

    def test_unrelated_options_change_nothing(self):
        self.assertIs(self.read("report", "a4paper", "12pt", "twocolumn").value, False)
        self.assertIs(self.read("article", "a4paper", "12pt", "twocolumn").value, True)

    def test_both_options_is_not_guessed(self):
        r = self.read("report", "titlepage", "notitlepage")
        self.assertIsNone(r.value)
        self.assertIn("both titlepage and notitlepage", r.why)

    def test_the_old_regex_was_wrong_for_report_and_book(self):
        """The excerpt holds both branches; a grep for 'maketitle ... thefootnote ... fnsymbol' finds the else branch."""
        grep = r"\\maketitle\b[\s\S]{0,1200}?\\(?:renewcommand|def|let)\s*\\thefootnote\s*\{[^}]*fnsymbol"
        self.assertTrue(re.search(grep, fixture("report")))
        self.assertIs(self.read("report").value, False)

    def test_etoolbox_toggle_style_quantumarticle(self):
        """quantumarticle writes \\iftoggle{@titlepage}{..}{..} instead of \\if@titlepage .. \\else .. \\fi."""
        self.assertIs(self.read("quantumarticle").value, True)            # \ExecuteOptionsX{.., notitlepage, ..}
        self.assertIs(self.read("quantumarticle", "titlepage").value, False)


class HostClasses(unittest.TestCase):
    """The class files this machine's TeX has (kpsewhich), the same way footnote_label_plan reads them."""

    def setUp(self):
        if not shutil.which("kpsewhich") or not subprocess.run(["kpsewhich", "report.cls"], capture_output=True,
                                                               text=True).stdout.strip():
            self.skipTest("no TeX tree with report.cls")

    def test_standard_classes(self):
        self.assertIs(class_maketitle_uses_fnsymbol("article"), True)
        self.assertIs(class_maketitle_uses_fnsymbol("report"), False)
        self.assertIs(class_maketitle_uses_fnsymbol("book"), False)
        self.assertIs(class_maketitle_uses_fnsymbol("report", ["notitlepage"]), True)
        self.assertIs(class_maketitle_uses_fnsymbol("book", ["notitlepage"]), True)
        self.assertIs(class_maketitle_uses_fnsymbol("article", ["titlepage"]), False)

    def test_a_derived_class_follows_its_base(self):
        self.assertIs(class_maketitle_uses_fnsymbol("extarticle"), True)
        self.assertIs(class_maketitle_uses_fnsymbol("extreport"), False)

    def test_unknown_class_is_none_with_a_reason(self):
        r = class_maketitle_reading("no-such-class-xyz")
        self.assertIsNone(r.value)
        self.assertIn("cannot be read", r.why)


class Unreadable(unittest.TestCase):
    """Whatever cannot be read answers None with the reason; never a guess."""

    def read(self, text, *options, classes=None):
        return maketitle_reading(text, options, (classes or {}).get)

    def test_unbalanced_if(self):
        r = self.read("\\newif\\if@titlepage\\@titlepagefalse\n\\if@titlepage\n\\newcommand\\maketitle{x}\n")
        self.assertIsNone(r.value)
        self.assertIn("without \\fi", r.why)

    def test_a_conditional_the_text_does_not_decide(self):
        r = self.read("\\newif\\if@titlepage\\@titlepagefalse\n\\ifdraft\n\\newcommand\\maketitle{\\renewcommand\\thefootnote{\\@fnsymbol\\c@footnote}}\n\\fi\n")
        self.assertIsNone(r.value)
        self.assertIn("conditional", r.why)

    def test_a_definition_inside_a_group(self):
        r = self.read("\\AtBeginDocument{\\renewcommand\\maketitle{\\renewcommand\\thefootnote{\\@fnsymbol\\c@footnote}}}")
        self.assertIsNone(r.value)
        self.assertIn("inside a group", r.why)

    def test_maketitle_let_to_another_macro(self):
        r = self.read("\\let\\maketitle\\mytitle\n")
        self.assertIsNone(r.value)
        self.assertIn("\\let", r.why)

    def test_titlepage_default_not_set(self):
        r = self.read("\\newif\\if@titlepage\n\\if@titlepage\\newcommand\\maketitle{a}\\else\\newcommand\\maketitle{b}\\fi\n")
        self.assertIsNone(r.value)
        self.assertIn("default", r.why)

    def test_no_maketitle_and_no_base(self):
        r = self.read("\\ProvidesClass{x}\n")
        self.assertIsNone(r.value)
        self.assertIn("no \\maketitle", r.why)

    def test_base_class_cannot_be_read(self):
        r = self.read("\\LoadClass{article}\n")
        self.assertIsNone(r.value)
        self.assertIn("article.cls", r.why)

    def test_fnsymbol_that_no_compiled_maketitle_reaches(self):
        text = ("\\newcommand\\maketitle{\\par x}\n"
                "\\newcommand\\other{\\renewcommand\\thefootnote{\\@fnsymbol\\c@footnote}}\n")
        r = self.read(text)
        self.assertIsNone(r.value)
        self.assertIn("outside", r.why)


class Inheritance(unittest.TestCase):
    def classes(self):
        return {"article": fixture("article"), "report": fixture("report")}

    def test_derived_class_without_maketitle_follows_loadclass(self):
        text = "\\LoadClass[11pt]{report}\n"
        self.assertIs(maketitle_reading(text, [], self.classes().get).value, False)
        self.assertIs(maketitle_reading("\\LoadClass{article}", [], self.classes().get).value, True)

    def test_options_reach_the_base_only_when_the_class_passes_them_on(self):
        with_options = "\\LoadClassWithOptions{report}\n"
        self.assertIs(maketitle_reading(with_options, ["notitlepage"], self.classes().get).value, True)
        plain = "\\LoadClass{report}\n"
        self.assertIs(maketitle_reading(plain, ["notitlepage"], self.classes().get).value, False)
        passing = "\\DeclareOption*{\\PassOptionsToClass{\\CurrentOption}{report}}\n\\ProcessOptions\n\\LoadClass{report}\n"
        self.assertIs(maketitle_reading(passing, ["notitlepage"], self.classes().get).value, True)

    def test_global_fnsymbol_in_the_class_flow(self):
        """slides.cls: \\def\\thefootnote{\\fnsymbol{footnote}} at the top level covers every footnote, the title's too."""
        text = "\\def\\thefootnote{\\fnsymbol{footnote}}\n\\newcommand\\maketitle{{\\centering x\\par}}\n"
        self.assertIs(maketitle_reading(text, [], no_class).value, True)

    def test_class_without_the_titlepage_structure(self):
        """amsart-like: a \\maketitle with no \\thefootnote change at all is False, not unreadable."""
        text = "\\newcommand\\maketitle{\\par\\begingroup\\@maketitle\\endgroup}\n\\def\\@maketitle{\\vskip 2em}\n"
        self.assertIs(maketitle_reading(text, [], no_class).value, False)

    def test_titlepage_value_reads_declared_options(self):
        text = fixture("report")
        self.assertEqual(titlepage_value(text, [], no_class), (True, ""))
        self.assertEqual(titlepage_value(text, ["notitlepage"], no_class), (False, ""))


class DocumentClassLine(unittest.TestCase):
    def test_options_and_pass_options(self):
        src = "\\PassOptionsToClass{notitlepage}{report}\\documentclass[11pt, a4paper]{report}\\begin{document}"
        self.assertEqual(documentclass_of(src), ("report", ["11pt", "a4paper", "notitlepage"]))
        self.assertEqual(documentclass_of("\\begin{document}"), ("article", []))


# ---------------------------------------------------------------------------------------------------------------------
# the PDF side

PAGE_DIGIT = "A Small Report on Chapter Numbering\nAda Example1\n\n1\n\nExample University.\n"
PAGE_STAR = "A Title\nAda Example∗\nJane Roe†\n\n∗Example University.\n†Another note.\n"


class PdfMeasure(unittest.TestCase):
    def test_digit_mark(self):
        m = T.measure(PAGE_DIGIT, "Example", ["Example", "University"])
        self.assertEqual((m.style, m.mark), ("arabic", "1"))

    def test_symbol_mark(self):
        m = T.measure(PAGE_STAR, "Example", ["Example", "University"])
        self.assertEqual((m.style, m.mark), ("fnsymbol", "∗"))
        self.assertEqual(T.measure(PAGE_STAR.replace("∗", "*"), "Example", ["Example", "University"]).style, "fnsymbol")

    def test_letter_marks_need_both_places(self):
        page = "Title\nAda Examplea\n\na Example University.\n"
        self.assertEqual(T.measure(page, "Example", ["Example", "University"]).style, "alph")
        self.assertIsNone(T.measure("Title\nAda Examplea\n\nExample University.\n", "Example", ["Example", "University"]))

    def test_an_affiliation_digit_and_a_star_do_not_decide(self):
        """'Ada Example1,∗': the digit is the affiliation; the note prints a star. The two places disagree: no answer."""
        page = "Title\nAda Example1,∗\n\n∗ Example University.\n"
        self.assertIsNone(T.measure(page, "Example", ["Example", "University"]))

    def test_a_longer_word_is_not_the_anchor(self):
        self.assertIsNone(T.measure("Examples of 1 Example University.", "Example", ["Example", "University"]))

    def test_no_mark_no_answer(self):
        self.assertIsNone(T.measure("Ada Example\n\nExample University.\n", "Example", ["Example", "University"]))

    def test_note_context_from_the_source(self):
        src = "\\title{T}\\author{Ada Example\\thanks{Example University.}}\\date{}\\begin{document}\\maketitle"
        pos = title_scope_positions(src, src.index("\\maketitle"))[0]
        self.assertEqual(T.note_context(src, pos), ("Example", ["Example", "University"]))

    def test_no_pdf_registered(self):
        T.register_pdf(None)
        self.assertIsNone(T.measure_title_mark(None, "\\author{A B\\thanks{x yy}}", 9))
        self.assertIsNone(T.measure_title_mark(Path("/nonexistent/x.pdf"), "\\author{Ada Example\\thanks{Example University.}}", 21))

    def test_register_for_paper_follows_the_input_pdf(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "p1.pdf").write_bytes(b"%PDF-1.4\n")
            with mock.patch("src.common.INPUT_DIR", Path(tmp)):
                T.register_for_paper("p1")
                self.assertEqual(T.registered_pdf(), Path(tmp) / "p1.pdf")
                T.register_for_paper("p2")
                self.assertIsNone(T.registered_pdf())
        T.register_pdf(None)


# ---------------------------------------------------------------------------------------------------------------------
# footnote_label_plan

REPORT = ("\\documentclass[11pt]{report}\n\\title{A Small Report}\n\\author{Ada Example\\thanks{Example University.}}\n"
          "\\date{}\n\\begin{document}\n\\maketitle\n\\chapter{One}\nText.\n\\end{document}\n")
ARTICLE = REPORT.replace("{report}", "{article}")


def with_page(page):
    """A registered PDF whose first page reads `page`."""
    T.register_pdf(Path("/nonexistent/evidence.pdf"))
    return mock.patch.object(T, "first_page_text", return_value=page)


class PlanUsesClassStructure(unittest.TestCase):
    def setUp(self):
        T.register_pdf(None)
        C.clear()
        if not subprocess.run(["kpsewhich", "report.cls"], capture_output=True, text=True).stdout.strip():
            self.skipTest("no TeX tree with report.cls")

    def tearDown(self):
        T.register_pdf(None)

    def test_report_prints_digits_article_prints_symbols(self):
        pr = footnote_label_plan(REPORT)
        self.assertEqual((pr.title_labels, pr.uses_fnsymbol), (["1"], False))
        pa = footnote_label_plan(ARTICLE)
        self.assertEqual((pa.title_labels, pa.uses_fnsymbol), (["*"], True))

    def test_notitlepage_option_makes_report_print_symbols(self):
        p = footnote_label_plan(REPORT.replace("[11pt]", "[11pt,notitlepage]"))
        self.assertEqual((p.title_labels, p.uses_fnsymbol), (["*"], True))

    def test_pdf_confirms_the_class_reading(self):
        err = StringIO()
        with with_page(PAGE_DIGIT), redirect_stderr(err):
            p = footnote_label_plan(REPORT)
        self.assertEqual(p.title_labels, ["1"])
        self.assertNotIn("pdf=", err.getvalue())

    def test_pdf_contradicts_the_class_reading_and_wins(self):
        """The class says report prints digits; the PDF printed a star (the class option was set somewhere code cannot see)."""
        C._LOGGED.discard("counters: title footnote labels class/model=arabic pdf=fnsymbol")
        err = StringIO()
        with with_page(PAGE_STAR), redirect_stderr(err):
            p = footnote_label_plan(REPORT)
        self.assertEqual((p.title_labels, p.uses_fnsymbol), (["*"], True))
        self.assertIn("counters: title footnote labels class/model=arabic pdf=fnsymbol", err.getvalue())

    def test_pdf_contradicts_the_model_row(self):
        C.set_rows([{"counter": "footnote", "region": "title", "format": r"\fnsymbol{footnote}"}], [])
        C._LOGGED.discard("counters: title footnote labels class/model=fnsymbol pdf=arabic")
        err = StringIO()
        with with_page(PAGE_DIGIT), redirect_stderr(err):
            p = footnote_label_plan(REPORT)
        C.clear()
        self.assertEqual(p.title_labels, ["1"])
        self.assertIn("class/model=fnsymbol pdf=arabic", err.getvalue())

    def test_a_pdf_with_no_recognizable_mark_keeps_the_class_reading(self):
        with with_page("A Small Report\nAda Example\n\nExample University.\n"):
            p = footnote_label_plan(REPORT)
        self.assertEqual(p.title_labels, ["1"])

    def test_the_pdf_fills_in_a_class_code_cannot_read(self):
        tex = REPORT.replace("{report}", "{no-such-class-xyz}")
        p = footnote_label_plan(tex)
        self.assertTrue(p.warnings)
        self.assertIn("maketitle", p.warnings[0])
        with with_page(PAGE_STAR):
            p = footnote_label_plan(tex)
        self.assertEqual((p.title_labels, p.warnings), (["*"], []))

    def test_without_a_registered_pdf_nothing_changes(self):
        self.assertEqual(footnote_label_plan(ARTICLE).title_labels, ["*"])


# ---------------------------------------------------------------------------------------------------------------------
# digest_counters: the footnote counter is asked for a title note even when the body has no footnote

class CountersAsksAboutTitleNotes(unittest.TestCase):
    def setUp(self):
        C.clear()
        if not subprocess.run(["kpsewhich", "report.cls"], capture_output=True, text=True).stdout.strip():
            self.skipTest("no TeX tree with report.cls")

    def test_title_thanks_makes_footnote_a_candidate(self):
        import digest_counters as DC
        p = self.build(REPORT)
        self.assertIn(("counter", "footnote"), DC.candidate_keys(p))
        self.assertEqual(p.title_notes, 1)
        self.assertEqual(p.counters["footnote"]["uses"], 0)
        payload = DC.build_payload(REPORT, None, {}, set(), p, DC.candidate_keys(p))
        self.assertIn("1 title note(s)", payload)
        # a paper that already asks about body footnotes keeps its request text (a stored reply still replays)
        both = self.build(REPORT.replace("Text.", "Text.\\footnote{Body note.}"))
        self.assertEqual(both.title_notes, 1)
        self.assertNotIn("title note(s)", DC.build_payload(REPORT, None, {}, set(), both, DC.candidate_keys(both)))

    def test_no_note_no_candidate(self):
        import digest_counters as DC
        p = self.build(REPORT.replace("\\thanks{Example University.}", ""))
        self.assertNotIn(("counter", "footnote"), DC.candidate_keys(p))

    def test_a_note_after_maketitle_is_not_a_title_note(self):
        import digest_counters as DC
        flat = REPORT.replace("\\thanks{Example University.}", "").replace("Text.", "Text.\\footnote{Body note.}")
        p = self.build(flat)
        self.assertEqual(p.title_notes, 0)
        self.assertEqual(p.counters["footnote"]["uses"], 1)

    def test_the_default_the_row_is_checked_against_is_the_class_s(self):
        import digest_counters as DC
        report, article = self.build(REPORT), self.build(ARTICLE)
        self.assertEqual(DC.measured_for(report, "footnote", "title").fmt, r"\arabic{footnote}")
        self.assertEqual(DC.measured_for(article, "footnote", "title").fmt, r"\fnsymbol{footnote}")
        unknown = self.build(REPORT.replace("{report}", "{no-such-class-xyz}"))
        m = DC.measured_for(unknown, "footnote", "title")
        self.assertEqual(m.status, "unmeasurable")
        self.assertIn("cannot be read", m.why)

    def row(self, **kw):
        import digest_counters as DC
        return DC.CounterRow(**{"counter": "footnote", "region": "title", **kw})

    def verify(self, paper, rows):
        import digest_counters as DC
        asked = DC.candidate_keys(paper)
        per, whole, wit, warn = DC.verify(rows, [], asked, paper)
        return per, whole

    def test_a_hand_written_title_row_is_verified_against_the_class(self):
        body = self.row(region="body", format=r"\arabic{footnote}")
        report = self.build(REPORT)
        per, whole = self.verify(report, [body, self.row(format=r"\arabic{footnote}")])
        self.assertEqual((per, whole), ({}, []))
        per, whole = self.verify(report, [body, self.row(format=r"\fnsymbol{footnote}")])
        self.assertTrue(any("title" in k for k in per), per)
        article = self.build(ARTICLE)
        per, whole = self.verify(article, [body, self.row(format=r"\fnsymbol{footnote}")])
        self.assertEqual((per, whole), ({}, []))
        per, _ = self.verify(article, [body, self.row(format=r"\arabic{footnote}")])
        self.assertTrue(any("title" in k for k in per), per)

    def build(self, flat):
        import digest_counters as DC
        from src.texutil import drop_dead_code
        text = drop_dead_code(DC._strip_for_scan(flat))
        body_m = re.search(r"\\begin\s*\{document\}", text)
        events = DC.scan_events(text)
        mt = DC.MAKETITLE_RE.search(text, body_m.start())
        dm = DC.DOCCLASS_RE.search(text)
        p = DC.Paper(flat=flat, text=text, body_at=body_m.start(), events=events, app_pos=None,
                     title_pos=mt.start() if mt else None, counters={}, conds={}, corpus=[DC.collapse(flat)],
                     load_names={}, doc_class_line=DC.collapse(dm.group(0)) if dm else "", doc_options=set(),
                     theorem_init={}, known_counters=set(), has_appendix=False, labelformat=[])
        DC.find_counter_candidates(p)
        return p


# ---------------------------------------------------------------------------------------------------------------------
# LaTeX itself (Docker): the three documents differ only in class / option; read the printed mark back

DOC = "\\documentclass{CLS}\n\\author{Ada Example\\thanks{Example University.}}\\title{T}\\date{}\n\\begin{document}\\maketitle\nx\n\\end{document}\n"


class CompiledInDocker(unittest.TestCase):
    """What the parser says must be what LaTeX prints: report -> 1, article -> *, report+notitlepage -> *."""

    CASES = (("report", "1"), ("article", "*"), ("report,notitlepage", "*"), ("book", "1"), ("article,titlepage", "1"))

    def test_class_reading_matches_the_compiled_mark(self):
        if os.environ.get("LATEX_JATS_DOCKER_TESTS") != "1":
            self.skipTest("set LATEX_JATS_DOCKER_TESTS=1 to compile in Docker")
        from src.tex_docker import daemon_available, run_command
        if not daemon_available():
            self.skipTest("docker daemon is not running")
        if not shutil.which("pdftotext"):
            self.skipTest("no pdftotext")
        for spec, printed in self.CASES:
            name, _, option = spec.partition(",")
            doc = DOC.replace("{CLS}", f"[{option}]{{{name}}}" if option else f"{{{name}}}")
            with self.subTest(spec=spec), tempfile.TemporaryDirectory() as tmp:
                d = Path(tmp)
                (d / "m.tex").write_text(doc, encoding="utf-8")
                run = run_command(["pdflatex", "-interaction=nonstopmode", "m.tex"], cwd=d, timeout=120)
                self.assertTrue((d / "m.pdf").exists(), run.stdout[-600:])
                page = T.first_page_text(d / "m.pdf")
                mark = T.measure(page, "Example", ["Example", "University"])
                self.assertIsNotNone(mark, page)
                self.assertEqual(mark.mark.replace("\u2217", "*"), printed, page)
                reading = class_maketitle_reading(name, [option] if option else [])
                if reading.value is not None:        # this machine's class files; the Docker image's are in the excerpts
                    self.assertEqual(reading.value, printed == "*")
                self.assertEqual(maketitle_reading(fixture(name), [option] if option else [], no_class).value, printed == "*")
                plan = footnote_label_plan(doc)
                self.assertEqual(plan.title_labels, [printed], plan)


if __name__ == "__main__":
    unittest.main()


def test_archive_class_file_beats_the_host_tree(tmp_path):
    from src import float_counters
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "myclass.cls").write_text("% archive class\n\\ProvidesClass{myclass}\n", encoding="utf-8")
    try:
        float_counters.set_class_dir(tmp_path)
        assert "archive class" in float_counters._class_file_text("myclass")
        assert float_counters._class_file_text("surely-not-a-real-class-xyz") is None
    finally:
        float_counters.set_class_dir(None)
