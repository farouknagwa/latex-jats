r"""Link numbering of floats the paper defines itself (REVIEW_2026-12-14 section 12, 2026-12-20).

A paper's own `\newenvironment{myfig}{\begin{figure}}{\end{figure}}` or `\newcommand{\myfig}[3]{\begin{figure}..
\caption{#1}..\label{#3}\end{figure}}` is a float the PDF prints and the XML holds (normalize expands the macro), and
the inventory counts it (it reads the typeset view, src/typeset.py). `links.py` and `src/float_counters.py` used to read
the WRITTEN source: the macro's `\caption` stood in the preamble, the call sites showed no caption, so the source
counters were short of the XML floats, the numbers were not worked out (the model, or nothing in a $0 run, decided) and
a hand-typed "Figure 7" was linked to nothing or to the wrong figure.

Now every float reader of float_counters reads `float_source(flat)`: comments and dead code out, then the paper's own
macros and environments that print a float expanded at their call sites (the code the inventory reads through).
Identity: a paper without such macros reads byte for byte as before. All offline, no model (a stub fails the test if the
model is asked)."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lxml import etree  # noqa: E402

import links  # noqa: E402
import src.llm as llm  # noqa: E402
from src import counters as C  # noqa: E402
from src import facts, typeset  # noqa: E402
from src.float_counters import float_source, match_caption, source_counters, subfloat_style, thefloat_plan  # noqa: E402
from src.texutil import drop_dead_code, split_document, strip_comments  # noqa: E402

DEFS = r"""\documentclass{article}\usepackage{graphicx}
\newcommand{\myfig}[3]{\begin{figure}\centering\includegraphics{#2}\caption{#1}\label{#3}\end{figure}}
\newenvironment{panelfig}{\begin{figure}\centering}{\end{figure}}
\newcommand{\mytab}[2]{\begin{table}\caption{#1}\label{#2}\begin{tabular}{c}x\end{tabular}\end{table}}
"""
BODY = r"""\begin{document}
\section{Intro}
Figure 7 is the third float and Table 2 the second table.
\myfig{First macro figure caption}{a.png}{fig:a}
\begin{panelfig}\includegraphics{b.png}\caption{Second environment figure caption}\label{fig:b}\end{panelfig}
\mytab{First macro table caption}{tab:a}
\myfig{Third macro figure caption}{c.png}{fig:c}
\begin{figure}\caption{Fourth plain figure caption}\label{fig:d}\end{figure}
\mytab{Second macro table caption}{tab:b}
\end{document}
"""


def setUpModule():
    facts.clear()
    typeset.register_digest(None)
    C.clear()


class FloatSource(unittest.TestCase):
    def test_identity_without_float_macros(self):
        doc = (r"\documentclass{article}\newcommand{\bold}[1]{\textbf{#1}}\begin{document}"
               r"\begin{figure}\caption{Plain float caption here}\end{figure} \bold{x}\end{document}")
        self.assertEqual(float_source(doc), drop_dead_code(strip_comments(doc)))   # the reading code made before
        for doc2 in (r"\renewcommand\thefigure{A.\arabic{figure}} text", "", r"\def\thefigure{S\arabic{figure}}"):
            self.assertEqual(float_source(doc2), drop_dead_code(strip_comments(doc2)))

    def test_a_call_site_shows_the_float_the_definition_prints(self):
        body = split_document(float_source(DEFS + BODY))[1]
        self.assertEqual(body.count(r"\begin{figure}"), 4)         # three macro / environment floats + the plain one
        self.assertEqual(body.count(r"\begin{table}"), 2)
        self.assertIn("First macro figure caption", body)         # the caption is the macro's ARGUMENT
        self.assertNotIn(r"\myfig{", body)

    def test_a_definition_written_in_the_body_is_not_a_float(self):
        doc = (r"\documentclass{article}\begin{document}"
               + r"\newcommand{\myfig}[2]{\begin{figure}\caption{#1}\end{figure}}" + "\n"
               + r"\myfig{One call only}{x}\end{document}")
        c = source_counters(doc)
        self.assertEqual((c.figure_steps, len(c.captions)), (1, 1))

    def test_a_commented_call_prints_nothing(self):
        doc = DEFS + BODY.replace(r"\myfig{Third", r"% \myfig{Third")
        self.assertEqual(source_counters(doc).figure_steps, 3)

    def test_the_static_fallback_reads_the_written_source(self):
        with mock.patch.object(typeset, "printed_flat", side_effect=RuntimeError("boom")):
            c = source_counters(DEFS + BODY)
        self.assertEqual(c.figure_steps, 1)     # only the plain float is written in the body
        self.assertEqual(thefloat_plan(DEFS + r"\renewcommand\thefigure{S.\arabic{figure}}" + BODY, "figure"), ("prefix", "S"))

    def test_a_counter_printer_in_the_body_stays_where_it_is(self):
        doc = (r"\documentclass{article}\newcommand{\myfig}[1]{\begin{figure}\caption{#1}\end{figure}}\begin{document}"
               r"\myfig{Before the appendix words}\appendix\def\thefigure{A.\arabic{figure}}\myfig{Inside the appendix words}"
               r"\end{document}")
        c = source_counters(doc)
        self.assertEqual(c.figure_regions, ["body", "appendix"])
        self.assertEqual(thefloat_plan(doc, "figure"), "unknown")   # set after the first float: positional, as written


class SourceCounters(unittest.TestCase):
    def test_numbers_and_captions_of_macro_floats(self):
        c = source_counters(DEFS + BODY)
        self.assertEqual(c.figure_numbers, ["1", "2", "3", "4"])
        self.assertEqual(c.table_numbers, ["1", "2"])
        words = [cap.words[:3] for cap in c.captions]
        self.assertIn(["first", "macro", "figure"], words)            # the macro's argument, not the definition's #1
        self.assertIn(["second", "environment", "figure"], words)
        self.assertEqual(match_caption(c, "Third macro figure caption.").number, "3")

    def test_a_macro_called_several_times_counts_each_call(self):
        doc = DEFS + r"\begin{document}" + "".join(
            r"\myfig{Caption number " + n + r" words}{f" + n + r".png}{fig:" + n + "}" for n in "abcde") + r"\end{document}"
        c = source_counters(doc)
        self.assertEqual(c.figure_numbers, ["1", "2", "3", "4", "5"])
        self.assertEqual([cap.number for cap in c.captions], ["1", "2", "3", "4", "5"])

    def test_the_counter_settings_see_the_expanded_floats(self):
        doc = DEFS + r"\renewcommand\thefigure{S.\arabic{figure}}" + BODY
        self.assertEqual(thefloat_plan(doc, "figure"), ("prefix", "S"))
        shifted = DEFS + BODY.replace(r"\begin{document}", r"\begin{document}\setcounter{figure}{4}")
        self.assertEqual(source_counters(shifted).figure_numbers, ["5", "6", "7", "8"])

    def test_a_macro_in_the_appendix_is_an_appendix_float(self):
        doc = DEFS + BODY.replace(r"\myfig{Third", r"\appendix\myfig{Third")
        c = source_counters(doc)
        self.assertEqual(c.figure_regions, ["body", "body", "appendix", "appendix"])

    def test_a_custom_float_macro_keeps_its_own_counter(self):
        doc = (DEFS + r"\newcommand{\scheme}[1]{\begin{scheme}\caption{#1}\end{scheme}}" + BODY.replace(
            r"\end{document}", r"\scheme{A scheme caption words}\end{document}"))
        c = source_counters(doc, {"scheme": {"label": "Scheme", "counter": "scheme", "within": ""}})
        self.assertEqual(c.figure_numbers, ["1", "2", "3", "4"])
        self.assertEqual(c.custom_numbers, {"scheme": ["1"]})

    def test_a_panel_style_inside_a_macro_is_read(self):
        doc = (r"\documentclass{article}\usepackage{caption,subcaption}"
               r"\renewcommand\thesubfigure{\Alph{subfigure}}"
               r"\newcommand{\pair}[1]{\begin{figure}\begin{subfigure}{.4\linewidth}\caption{#1}\end{subfigure}\caption{Outer}\end{figure}}"
               r"\begin{document}\pair{Panel words}\end{document}")
        self.assertEqual(subfloat_style(doc, "figure"), "Alph")

    def test_an_xparse_environment_is_a_float_the_counters_count(self):
        # \NewDocumentEnvironment is read by code (src/typeset.py, REVIEW section 13 b1) like \newenvironment: the float
        # counters see the float pandoc expands, so the XML floats and the source floats are the same two
        doc = (r"\documentclass{article}\usepackage{xparse}\NewDocumentEnvironment{xfig}{}{\begin{figure}}{\end{figure}}"
               r"\begin{document}\begin{xfig}\caption{Hidden in xparse}\end{xfig}"
               r"\begin{figure}\caption{Plain one}\end{figure}\end{document}")
        self.assertNotEqual(float_source(doc), drop_dead_code(strip_comments(doc)))
        c = source_counters(doc)
        self.assertEqual((c.figure_steps, c.figure_numbers), (2, ["1", "2"]))
        self.assertEqual(match_caption(c, "Hidden in xparse").number, "1")

    def test_an_xparse_spec_code_does_not_read_is_left_as_written(self):
        doc = (r"\documentclass{article}\NewDocumentEnvironment{efig}{e{^_}}{\begin{figure}}{\end{figure}}"
               r"\begin{document}\begin{efig}\caption{Embellished one}\end{efig}\end{document}")
        self.assertEqual(float_source(doc), drop_dead_code(strip_comments(doc)))
        self.assertEqual(source_counters(doc).figure_steps, 0)    # unknown defers: the written source stands


class LinksNumbering(unittest.TestCase):
    """links.main on the XML normalize writes for DEFS + BODY: the macro floats are four figures and two tables."""

    XML = ("<sec id='s1'><label>1</label><title>Intro</title>"
           "<p>Figure 7 is the third float and Table 2 the second table.</p>"
           "<fig id='f1'><caption><p>First macro figure caption</p></caption></fig>"
           "<fig id='f2'><caption><p>Second environment figure caption</p></caption></fig>"
           "<table-wrap id='t1'><caption><p>First macro table caption</p></caption><table><tbody><tr><td>x</td></tr></tbody></table></table-wrap>"
           "<fig id='f3'><caption><p>Third macro figure caption</p></caption></fig>"
           "<fig id='f4'><caption><p>Fourth plain figure caption</p></caption></fig>"
           "<table-wrap id='t2'><caption><p>Second macro table caption</p></caption><table><tbody><tr><td>x</td></tr></tbody></table></table-wrap>"
           "</sec>")

    def run_links(self, flat: str, body: str):
        tmp = Path(tempfile.mkdtemp())

        def stage(pid, name, create=True):
            d = tmp / name
            d.mkdir(parents=True, exist_ok=True)
            return d
        stage("p", "body").joinpath("body.xml").write_text(body, encoding="utf-8")
        for name in ("front_parts.json", "back_parts.json"):
            stage("p", "body").joinpath(name).write_text("{}", encoding="utf-8")
        stage("p", "normalize").joinpath("tokens.json").write_text("{}", encoding="utf-8")
        stage("p", "references").joinpath("references.json").write_text(
            json.dumps({"refs": [], "cite_style": {"mode": "numeric"}}), encoding="utf-8")
        stage("p", "sources").joinpath("main_flat.tex").write_text(flat, encoding="utf-8")

        def no_model(*a, **k):
            raise AssertionError("the model was asked: code could number these floats")
        with mock.patch.object(links, "stage_dir", stage), mock.patch.object(llm, "ask", no_model), \
                mock.patch.object(sys, "argv", ["links.py", "p", "--no-model"]):
            self.assertEqual(links.main(), 0)
        data = json.loads((tmp / "links" / "links.json").read_text())
        out = etree.fromstring("<r>" + (tmp / "links" / "body.xml").read_text() + "</r>")
        return data, out

    def test_a_prefix_plan_numbers_the_macro_floats_without_the_model(self):
        flat = DEFS + r"\renewcommand\thefigure{S.\arabic{figure}}" + BODY
        data, _ = self.run_links(flat, self.XML)
        self.assertEqual(data["figure_numbers"], {"f1": "S.1", "f2": "S.2", "f3": "S.3", "f4": "S.4"})
        self.assertEqual(data["table_numbers"], {"t1": "1", "t2": "2"})

    def test_a_hand_typed_figure_is_linked_to_the_float_with_that_number(self):
        flat = DEFS + BODY.replace(r"\begin{document}", r"\begin{document}\setcounter{figure}{4}")
        data, out = self.run_links(flat, self.XML)
        self.assertEqual(data["figure_numbers"], {"f1": "5", "f2": "6", "f3": "7", "f4": "8"})
        xrefs = {(x.get("ref-type"), x.get("rid"), x.text) for x in out.iter("xref")}
        self.assertIn(("fig", "f3", "7"), xrefs)               # "Figure 7": the third float, a macro call
        self.assertIn(("table", "t2", "2"), xrefs)             # "Table 2": the second table, a macro call
        self.assertEqual([lab.text for lab in out.findall("./sec/fig/label")], ["Figure 5", "Figure 6", "Figure 7", "Figure 8"])

    def test_the_written_source_would_not_have_numbered_them(self):
        flat = DEFS + BODY.replace(r"\begin{document}", r"\begin{document}\setcounter{figure}{4}")
        with mock.patch.object(typeset, "printed_flat", side_effect=lambda f, **k: f):   # the old reading
            c = source_counters(flat)
        self.assertEqual(c.figure_numbers, ["5"])               # one float is written in the body: short of the four in the XML

    def test_a_paper_without_macros_is_numbered_as_before(self):
        flat = r"\documentclass{article}\begin{document}\begin{figure}\caption{Only plain float here}\end{figure}\end{document}"
        data, _ = self.run_links(flat, "<sec id='s1'><label>1</label><title>A</title>"
                                       "<fig id='f1'><caption><p>Only plain float here</p></caption></fig></sec>")
        self.assertEqual(data["figure_numbers"], {"f1": "1"})


if __name__ == "__main__":
    unittest.main()


class FloatDefinitionsAreNotFloats(unittest.TestCase):
    """Found on the first paid run of simmyfig: the preamble definitions `\\newenvironment{myfig}{\\begin{figure}}{\\end{figure}}` and
    `\\newcommand{\\figbox}[3]{\\begin{figure}..\\caption{#2}\\label{#3}..}` were read as two extra floats by the
    whole-flat readers (fidelity float_units / order failed on a caption `#3`)."""

    FLAT = (r"\documentclass{article}\usepackage{graphicx}" "\n"
            r"\newenvironment{myfig}{\begin{figure}[h]\centering}{\end{figure}}" "\n"
            r"\newcommand{\figbox}[3]{\begin{figure}[h]\includegraphics{#1}\caption{#2}\label{#3}\end{figure}}" "\n"
            r"\begin{document}" "\n"
            r"\figbox{a.png}{Words of caption one}{fig:one}" "\n"
            r"\begin{myfig}\includegraphics{b.png}\caption{Second caption}\label{fig:two}\end{myfig}" "\n"
            r"\end{document}")

    def test_definitions_are_not_float_units(self):
        from src import integrity
        units = integrity._source_float_units(self.FLAT)
        self.assertEqual([u["labels"] for u in units], [["fig:one"], ["fig:two"]])

    def test_offsets_and_a_paper_without_such_definitions_are_unchanged(self):
        macros, envs = typeset.paper_table(self.FLAT)
        out = typeset._blank_float_definitions(self.FLAT, self.FLAT.index(r"\begin{document}"), macros, envs)
        self.assertEqual(len(out), len(self.FLAT))
        self.assertEqual(out.count("\n"), self.FLAT.count("\n"))
        plain = r"\documentclass{article}\newcommand{\foo}{x}\begin{document}\begin{figure}\caption{c}\end{figure}\end{document}"
        m2, e2 = typeset.paper_table(plain)
        self.assertIs(typeset._blank_float_definitions(plain, plain.index(r"\begin{document}"), m2, e2), plain)
