"""Phase 5: the `style` call (digest_style.py), its reading side (src/style.py) and the consumers it switches
(citestyle.detect, refnames, latexfix algorithm keywords, integrity keyword / heading / label excuses, links and
fidelity label words, the reference-list heading). All offline: the model is a stub."""
from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cost  # noqa: E402,F401  (ledger imports it lazily; first imported under TempPaper's paper_dir patch it would keep the temp folder)
import digest_style as DS  # noqa: E402
from digest_style import CiteStyleRow, DigestStyle, PrintedTextRow, RefNameRow  # noqa: E402
from src import citestyle, counters as C, latexfix, refnames, style as S  # noqa: E402
from src.llm import ModelBlocked, ModelFailed  # noqa: E402
from test_digest_facts import FakeAsk  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402

FLAT = r"""\documentclass[12pt]{article}
\usepackage[numbers]{natbib}
\usepackage{hyperref}
\usepackage{algorithmic}
\usepackage{cleveref}
\renewcommand{\algorithmicrequire}{\textbf{Input:}}
\renewcommand{\figurename}{Fig.}
\def\figureautorefname{Fig.}
\crefname{figure}{fig.}{figs.}
\begin{document}
\begin{abstract} A short abstract. \end{abstract}
\section{Intro}
\begin{figure}\caption{a}\label{f}\end{figure}
\begin{table}\caption{b}\label{t}\end{table}
See \autoref{f} and \cref{t}, \cite{a,b}.
\begin{algorithmic}
\REQUIRE x
\IF{y} \STATE z \ENDIF
\end{algorithmic}
\begin{thebibliography}{9}
\bibitem{a} A.
\bibitem{b} B.
\end{thebibliography}
\end{document}
"""

DIGEST = {"macro_table": [], "heading_commands": [], "non_heading_commands": [], "theorems": [], "environments": [],
          "other_definitions": [], "external_names": []}

PDF_NUMERIC = ("Introduction\nSee Fig. 1 and table 2 [1, 2].\n" + "x " * 150 + "\nReferences\n[1] A. A thing.\n[2] B. Another thing.\n")
PDF_AUTHOR_YEAR = ("Introduction\nSee Fig. 1 (Smith, 2020), (Jones, 2019), (Lee, 2018).\n" + "x " * 150 + "\nReferences\nSmith. A thing. 2020.\nJones. Another. 2019.\n")

FIG = r"\renewcommand{\figurename}{Fig.}"
REQ = r"\renewcommand{\algorithmicrequire}{\textbf{Input:}}"


def good_cite():
    return CiteStyleRow(mode="numeric", open="[", close="]", sep=",", source=r"\usepackage[numbers]{natbib}")


def good_refs():
    return [
        RefNameRow(counter="figure", autoref="Fig.", cref="fig.", cref_plural="figs.", Cref="Fig.", Cref_plural="Figs.",
                   source="\\def\\figureautorefname{Fig.}\n\\crefname{figure}{fig.}{figs.}"),
        RefNameRow(counter="table", autoref="Table", cref="table", cref_plural="tables", Cref="Table", Cref_plural="Tables"),
        RefNameRow(counter="section", autoref="section"),
    ]


def good_prints(paper):
    """One row per printed-text candidate: the paper's definitions where it has them, the English default else."""
    rows = []
    for name in sorted(paper.prints):
        text = {"figurename": "Fig.", "algorithmicrequire": "Input:"}.get(name) or S.STATIC_PRINTED[name]
        rows.append(PrintedTextRow(name=name, text=text))
    return rows


class Fixture(TempPaper):
    flat = FLAT
    pdf: str | None = None

    def setUp(self):
        super().setUp()
        S.clear()
        S._LOGGED.clear()
        C.clear()
        src = self.dir / "01_sources"
        (src / "files").mkdir(parents=True)
        (src / "main_flat.tex").write_text(self.flat, encoding="utf-8")
        (self.dir / "03_latex_digest").mkdir()
        self.digest_path = self.dir / "03_latex_digest" / "latex_digest.json"
        self.digest_path.write_text(json.dumps(DIGEST), encoding="utf-8")
        p = mock.patch.object(S, "pdf_text", lambda pid: self.pdf)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        S.clear()
        C.clear()
        super().tearDown()

    def paper(self):
        return DS.build_paper(self.pid)[0]

    only_cite = False

    def verify(self, cite=..., refs=None, prints=None, pdf=...):
        p = self.paper()
        if pdf is not ...:
            p.pdf = pdf
        asked = [("cite",)] if self.only_cite else DS.candidate_keys(p)
        return DS.verify(good_cite() if cite is ... else cite, good_refs() if refs is None else refs,
                         good_prints(p) if prints is None else prints, asked, p)

    def problems(self, **kw):
        per, whole, _w, _a = self.verify(**kw)
        return whole + [x for ps in per.values() for x in ps]

    def say(self, **kw):
        return "\n".join(self.problems(**kw))


class Census(Fixture):
    def test_candidates_are_measured_from_the_source(self):
        p = self.paper()
        keys = DS.candidate_keys(p)
        self.assertIn(("cite",), keys)
        self.assertEqual([k[1] for k in keys if k[0] == "ref"], ["figure", "table", "section"])
        self.assertEqual([k[1] for k in keys if k[0] == "print"],
                         ["abstractname", "algorithmicendif", "algorithmicif", "algorithmicrequire", "algorithmicthen",
                          "figurename", "refname", "tablename"])

    def test_nothing_is_asked_when_the_paper_uses_none_of_it(self):
        flat = r"\documentclass{article}\begin{document}Hello \end{document}"
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        self.assertEqual(DS.candidate_keys(self.paper()), [])

    def test_refs_are_asked_only_for_the_forms_used(self):
        flat = FLAT.replace(r"\cref{t}", r"\ref{t}")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        self.assertTrue(all(c.forms == ("autoref",) for c in self.paper().refs.values()))
        flat = FLAT.replace(r"\autoref{f}", r"\ref{f}")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        self.assertTrue(all(c.forms == ("cref",) for c in self.paper().refs.values()))
        flat = FLAT.replace(r"\autoref{f}", r"\ref{f}").replace(r"\cref{t}", r"\ref{t}")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        self.assertEqual(self.paper().refs, {})

    def test_measured_definitions(self):
        p = self.paper()
        m = p.prints["algorithmicrequire"].measured
        self.assertEqual((m.value, m.status), ("Input:", "source"))
        self.assertEqual(p.prints["figurename"].measured.value, "Fig.")
        self.assertEqual(p.prints["tablename"].measured.status, "default")
        c = p.refs["figure"]
        self.assertEqual((c.auto_src, c.cref_src[0]), ("Fig.", ("fig.", "figs.")))
        self.assertEqual(c.static_auto, "Fig.")
        self.assertEqual(p.refs["table"].static_auto, "Table")

    def test_a_definition_in_a_group_is_unmeasurable(self):
        flat = FLAT.replace(FIG, r"\addto\captionsenglish{\renewcommand{\figurename}{Abb.}}")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        m = self.paper().prints["figurename"].measured
        self.assertEqual((m.status, m.value), ("unmeasurable", None))
        self.assertIn("inside a group", m.why)

    def test_a_definition_with_other_macros_is_unmeasurable(self):
        flat = FLAT.replace(FIG, r"\renewcommand{\figurename}{\myfig}")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        self.assertEqual(self.paper().prints["figurename"].measured.status, "unmeasurable")

    def test_captionsetup_name_is_a_definition(self):
        flat = FLAT.replace(FIG, r"\captionsetup[figure]{name=Abb.}")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        m = self.paper().prints["figurename"].measured
        self.assertEqual((m.value, m.status), ("Abb.", "source"))

    def test_a_name_of_the_papers_own_is_not_asked(self):
        flat = FLAT.replace(FIG, FIG + "\n\\newcommand{\\authorname}{Ada}")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        self.assertNotIn("authorname", self.paper().prints)

    def test_book_class_asks_bibname(self):
        flat = FLAT.replace(r"\documentclass[12pt]{article}", r"\documentclass{book}")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        p = self.paper()
        self.assertIn("bibname", p.prints)
        self.assertNotIn("refname", p.prints)


class CiteVerification(Fixture):
    def test_good_row_passes_with_a_witness(self):
        per, whole, wit, _ = self.verify()
        self.assertEqual((per, whole), ({}, []))
        self.assertIn("as code reads the paper's settings", wit["cite"])

    def test_mode_must_agree_with_the_papers_own_settings(self):
        row = CiteStyleRow(mode="author_year", open="(", close=")", sep=";", source=r"\usepackage[numbers]{natbib}")
        self.assertIn("the paper's own settings make the style numeric", self.say(cite=row))

    def test_brackets_must_agree_with_the_papers_own_settings(self):
        row = CiteStyleRow(mode="numeric", open="(", close=")", sep=",", source=r"\usepackage[numbers]{natbib}")
        self.assertIn("give the brackets '['", self.say(cite=row))

    def test_separator_must_agree_with_the_papers_own_settings(self):
        row = CiteStyleRow(mode="numeric", open="[", close="]", sep=";", source=r"\usepackage[numbers]{natbib}")
        self.assertIn("give the separator", self.say(cite=row))

    def test_punctuation_only(self):
        row = good_cite().model_copy(update={"open": "ab"})
        self.assertIn("must be punctuation only", self.say(cite=row))

    def test_superscript_prints_no_brackets(self):
        row = CiteStyleRow(mode="superscript", open="[", close="]", source=r"\usepackage[numbers]{natbib}")
        self.assertIn("superscript citations print no brackets", self.say(cite=row))

    def test_source_must_be_verbatim(self):
        row = good_cite().model_copy(update={"source": r"\usepackage[round]{natbib}"})
        self.assertIn("source is not verbatim", self.say(cite=row))

    def test_missing_and_unasked_row(self):
        self.assertIn("missing cite_style", self.say(cite=None))
        (self.dir / "01_sources" / "main_flat.tex").write_text(
            r"\documentclass{article}\begin{document}\section{A}\begin{figure}\caption{x}\end{figure}\end{document}", encoding="utf-8")
        self.assertIn("cites nothing", self.say(cite=good_cite(), refs=[], prints=[PrintedTextRow(name="figurename", text="Figure"),
                                                                           PrintedTextRow(name="abstractname", text="")]))

    def test_other_mode_is_accepted_and_never_used(self):
        row = CiteStyleRow(mode="other")
        per, whole, wit, _ = self.verify(cite=row)
        self.assertEqual((per, whole), ({}, []))
        self.assertIn("code keeps its own reading", wit["cite"])


class SoftCiteVerification(Fixture):
    """A paper whose style code only guesses (a .bst name, plain bibitems): the row needs a witness."""
    flat = (r"\documentclass{article}" "\n" r"\begin{document}" "\nSee \\cite{a}.\n"
            r"\bibliographystyle{icml2024}" "\n"
            r"\begin{thebibliography}{9}" "\n" r"\bibitem[Smith(2020)]{a} Smith. A thing. 2020." "\n"
            r"\bibitem[Jones(2019)]{b} Jones. Another. 2019." "\n" r"\end{thebibliography}" "\n" r"\end{document}")

    only_cite = True

    def verify(self, **kw):
        kw.setdefault("refs", [])
        kw.setdefault("prints", [])
        return super().verify(**kw)

    def test_static_is_not_firm(self):
        st = self.paper().static_cite
        self.assertFalse(S.evidence_is_firm(st.evidence))

    def test_a_row_needs_a_witness(self):
        row = CiteStyleRow(mode="author_year", open="(", close=")", sep=";", aysep=",")
        self.assertIn("nothing the paper shows decides this", self.say(cite=row))

    def test_source_line_is_a_witness(self):
        row = CiteStyleRow(mode="author_year", open="(", close=")", sep=";", aysep=",", source=r"\bibliographystyle{icml2024}")
        per, whole, wit, warn = self.verify(cite=row)
        self.assertEqual((per, whole), ({}, []))
        self.assertIn("verbatim source", wit["cite"])
        self.assertIn("no PDF text", warn["cite"])

    def test_package_witness_needs_a_loaded_package_and_a_reason(self):
        row = CiteStyleRow(mode="author_year", open="(", close=")", package="icml2024", reason="the style prints author-year")
        self.assertIn("is not loaded", self.say(cite=row))
        flat = self.flat.replace(r"\begin{document}", r"\usepackage{natbib}" + "\n" + r"\begin{document}")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        row = CiteStyleRow(mode="author_year", open="(", close=")", package="natbib")
        self.assertIn("needs a one-line reason", self.say(cite=row))
        row = row.model_copy(update={"reason": "icml uses natbib author-year"})
        self.assertEqual(self.problems(cite=row), [])

    def test_the_pdf_is_the_arbiter(self):
        row = CiteStyleRow(mode="numeric", open="[", close="]", sep=",", source=r"\bibliographystyle{icml2024}")
        self.assertIn("the row says numeric", self.say(cite=row, pdf=PDF_AUTHOR_YEAR.replace("Smith. A thing. 2020.", "Smith. A thing. 2020.")))
        row = CiteStyleRow(mode="author_year", open="(", close=")", sep=";", aysep=",", source=r"\bibliographystyle{icml2024}")
        self.assertIn("the row says author_year", self.say(cite=row, pdf=PDF_NUMERIC))
        self.assertEqual(self.problems(cite=row, pdf=PDF_AUTHOR_YEAR), [])

    def test_the_pdf_confirms(self):
        row = CiteStyleRow(mode="numeric", open="[", close="]", sep=",", source=r"\bibliographystyle{icml2024}")
        flat = self.flat.replace("\\bibitem[Smith(2020)]{a}", "\\bibitem{a}").replace("\\bibitem[Jones(2019)]{b}", "\\bibitem{b}")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        per, whole, wit, warn = self.verify(cite=row, pdf=PDF_NUMERIC)
        self.assertEqual((per, whole), ({}, []))
        self.assertIn("PDF agrees", wit["cite"])


class RefVerification(Fixture):
    def test_good_rows_pass(self):
        per, whole, wit, _ = self.verify()
        self.assertEqual((per, whole), ({}, []))
        self.assertIn("as the paper defines it", wit["ref:figure"])
        self.assertIn("same as the default", wit["ref:table"])

    def test_missing_duplicate_and_extra_rows(self):
        self.assertIn("missing ref_names row(s) for counter(s): section", self.say(refs=good_refs()[:2]))
        self.assertIn("figure: 2 rows", self.say(refs=good_refs() + good_refs()[:1]))
        extra = RefNameRow(counter="theorem", autoref="Theorem")
        self.assertIn("ref_names theorem: not in the list asked", self.say(refs=good_refs() + [extra]))

    def test_the_papers_own_definition_decides(self):
        rows = good_refs()
        rows[0] = rows[0].model_copy(update={"autoref": "Figure"})
        self.assertIn("the paper defines it as ['Fig.']", self.say(refs=rows))
        rows[0] = good_refs()[0].model_copy(update={"cref": "figure", "cref_plural": "figures"})
        self.assertIn("ref_names figure cref: the paper defines it", self.say(refs=rows))

    def test_a_word_the_paper_does_not_define_needs_a_witness(self):
        rows = good_refs()
        rows[1] = RefNameRow(counter="table", autoref="Tabelle")
        self.assertIn("is not what hyperref / cleveref print by default", self.say(refs=rows))
        rows[1] = RefNameRow(counter="table", autoref="Tabelle", origin="package", package="babel", reason="ngerman")
        self.assertIn("is not loaded", self.say(refs=rows))     # babel is not in this paper
        rows[1] = RefNameRow(counter="table", autoref="Tabelle", origin="package", package="hyperref", reason="ngerman")
        self.assertIn("no arXiv PDF text to confirm it", self.say(refs=rows))
        self.assertIn("does not stand before a number anywhere in the arXiv PDF", self.say(refs=rows, pdf=PDF_NUMERIC))
        german = PDF_NUMERIC + "\nTabelle 2 zeigt es\n"
        self.assertEqual(self.problems(refs=rows, pdf=german), [])

    def test_a_source_line_is_a_witness_when_it_is_verbatim(self):
        rows = good_refs()
        rows[1] = RefNameRow(counter="table", autoref="Tabelle", source=r"\usepackage{hyperref}")
        self.assertEqual(self.problems(refs=rows, pdf=PDF_NUMERIC + "\nTabelle 2 zeigt es\n"), [])
        rows[1] = RefNameRow(counter="table", autoref="Tabelle", source=r"\usepackage[ngerman]{babel}")
        self.assertIn("source is not verbatim", self.say(refs=rows, pdf=PDF_NUMERIC + "\nTabelle 2\n"))

    def test_unused_forms_must_stay_empty(self):
        flat = FLAT.replace(r"\autoref{f}", r"\ref{f}")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        rows = good_refs()
        self.assertIn("autoref given but the paper never uses \\autoref", self.say(refs=rows))
        flat = FLAT.replace(r"\cref{t}", r"\ref{t}")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        self.assertIn("cref forms given but the paper never uses \\cref", self.say(refs=rows))

    def test_singular_and_plural_go_together(self):
        rows = good_refs()
        rows[1] = RefNameRow(counter="table", autoref="Table", cref="table")
        self.assertIn("cref and cref_plural go together", self.say(refs=rows))
        rows[1] = RefNameRow(counter="table", autoref="Table", Cref_plural="Tables")
        self.assertIn("Cref and Cref_plural go together", self.say(refs=rows))

    def test_plain_words_only(self):
        rows = good_refs()
        rows[2] = RefNameRow(counter="section", autoref="\\S")
        self.assertIn("must be plain words", self.say(refs=rows))

    def test_origin_is_checked(self):
        rows = good_refs()
        rows[1] = RefNameRow(counter="table", autoref="Table", origin="magic")
        self.assertIn("origin must be empty", self.say(refs=rows))
        rows[1] = RefNameRow(counter="table", autoref="Table", origin="package")
        self.assertIn("origin package needs the package name", self.say(refs=rows))
        rows[1] = RefNameRow(counter="table", autoref="Table", origin="class-knowledge")
        self.assertIn("needs a one-line reason", self.say(refs=rows))

    def test_empty_fields_are_unknown_and_accepted(self):
        rows = [RefNameRow(counter="figure"), RefNameRow(counter="table"), RefNameRow(counter="section")]
        self.assertEqual(self.problems(refs=rows), [])

    def test_plural_not_in_the_pdf_is_a_warning_only(self):
        rows = good_refs()
        rows[1] = RefNameRow(counter="table", autoref="Table", cref="tabelle", cref_plural="tabellen", origin="package",
                             package="hyperref", reason="x")
        per, whole, wit, warn = self.verify(refs=rows, pdf=PDF_NUMERIC + "\ntabelle 2\n")
        self.assertEqual((per, whole), ({}, []))
        self.assertIn("plural 'tabellen' not seen", warn["ref:table"])


class PrintVerification(Fixture):
    def test_good_rows_pass(self):
        per, whole, wit, _ = self.verify()
        self.assertEqual((per, whole), ({}, []))
        self.assertIn("as the paper defines it", wit["print:figurename"])
        self.assertIn("the English default", wit["print:tablename"])

    def test_missing_duplicate_and_extra_rows(self):
        p = self.paper()
        rows = good_prints(p)
        self.assertIn("missing printed_text row(s) for name(s): abstractname", self.say(prints=rows[1:]))
        self.assertIn("printed_text abstractname: 2 rows", self.say(prints=rows + rows[:1]))
        extra = PrintedTextRow(name="proofname", text="Proof")
        self.assertIn("printed_text proofname: not in the list asked", self.say(prints=rows + [extra]))

    def test_the_papers_definition_decides(self):
        rows = [r if r.name != "algorithmicrequire" else r.model_copy(update={"text": "Require:"}) for r in good_prints(self.paper())]
        self.assertIn("makes it print 'Input:'", self.say(prints=rows))
        rows = [r if r.name != "figurename" else r.model_copy(update={"text": "Figure"}) for r in good_prints(self.paper())]
        self.assertIn("makes it print 'Fig.'", self.say(prints=rows))

    def test_a_different_word_needs_origin_or_source_and_the_pdf(self):
        rows = [r if r.name != "tablename" else PrintedTextRow(name="tablename", text="Tabelle") for r in good_prints(self.paper())]
        self.assertIn("nothing in the paper defines it", self.say(prints=rows))
        rows = [r if r.name != "tablename" else PrintedTextRow(name="tablename", text="Tabelle", origin="class-knowledge", reason="german")
                for r in good_prints(self.paper())]
        self.assertIn("no arXiv PDF text to confirm it", self.say(prints=rows))
        self.assertIn("'Tabelle' is not in the arXiv PDF text", self.say(prints=rows, pdf=PDF_NUMERIC))
        self.assertEqual(self.problems(prints=rows, pdf=PDF_NUMERIC + "\nTabelle 1: caption\n"), [])

    def test_text_is_plain_words(self):
        rows = [r if r.name != "tablename" else PrintedTextRow(name="tablename", text=r"\textbf{Table}") for r in good_prints(self.paper())]
        self.assertIn("must be the plain printed words", self.say(prints=rows))

    def test_unmeasurable_definition_needs_a_source_and_the_pdf(self):
        flat = FLAT.replace(FIG, r"\addto\captionsenglish{\renewcommand{\figurename}{Abb.}}")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        rows = [r if r.name != "figurename" else PrintedTextRow(name="figurename", text="Abb.") for r in good_prints(self.paper())]
        self.assertIn("code cannot read the definition", self.say(prints=rows))
        src = r"\addto\captionsenglish{\renewcommand{\figurename}{Abb.}}"
        rows = [r if r.name != "figurename" else PrintedTextRow(name="figurename", text="Abb.", source=src) for r in good_prints(self.paper())]
        per, whole, wit, warn = self.verify(prints=rows)
        self.assertEqual((per, whole), ({}, []))
        self.assertIn("no PDF text", warn["print:figurename"])
        self.assertIn("'Abb.' is not in the arXiv PDF text", self.say(prints=rows, pdf=PDF_NUMERIC))
        self.assertEqual(self.problems(prints=rows, pdf=PDF_NUMERIC + "\nAbb. 1: x\n"), [])

    def test_empty_text_is_unknown_and_accepted(self):
        rows = [PrintedTextRow(name=r.name, text="") for r in good_prints(self.paper())]
        self.assertEqual(self.problems(prints=rows), [])

    def test_source_and_origin_are_checked(self):
        rows = [r if r.name != "figurename" else r.model_copy(update={"source": r"\renewcommand{\figurename}{Figure}"}) for r in good_prints(self.paper())]
        self.assertIn("source is not verbatim", self.say(prints=rows))
        rows = [r if r.name != "tablename" else r.model_copy(update={"origin": "package", "package": "babel", "reason": "x"}) for r in good_prints(self.paper())]
        self.assertIn("package 'babel' is not loaded", self.say(prints=rows))


class Accepted(Fixture):
    def test_rejected_rows_are_dropped_the_rest_kept(self):
        p = self.paper()
        prints = good_prints(p)
        prints[0] = prints[0].model_copy(update={"text": "Zusammenfassung"})     # abstractname: no witness
        cite, refs, kept_p, dropped = DS.accepted_rows(good_cite(), good_refs()[:2], prints, DS.candidate_keys(p), p)
        self.assertIsNotNone(cite)
        self.assertEqual([r["counter"] for r in refs], ["figure", "table"])
        self.assertNotIn("abstractname", [r["name"] for r in kept_p])
        kinds = {(d["kind"], d.get("counter") or d.get("name")) for d in dropped}
        self.assertEqual(kinds, {("print", "abstractname"), ("ref", "section")})

    def test_merge_keeps_what_verified_earlier(self):
        kept = {"counter": "section", "autoref": "section"}
        cite, refs, prints, dropped = DS.merge_kept(None, [], [], [{"kind": "ref", "counter": "section", "problems": ["x"]},
                                                              {"kind": "cite", "problems": ["y"]}],
                                                    {"mode": "numeric"}, {"section": kept}, {})
        self.assertEqual((cite, refs, dropped), ({"mode": "numeric"}, [kept], []))


class StageFixture(Fixture):
    def run_stage(self, replies, update=False):
        fake = FakeAsk(replies)
        out = io.StringIO()
        stub_logger = mock.Mock(utc_now=lambda: __import__("datetime").datetime(2026, 12, 20, 10, 0))
        with mock.patch("src.llm.ask", fake), mock.patch("src.llm.logger_for", lambda pid: stub_logger), \
                mock.patch("sys.stdout", out), redirect_stderr(io.StringIO()):
            code = DS.run(self.pid, "gemini-3.8-flash", "medium", update)
        return code, fake, out.getvalue()

    def reply(self, cite=..., refs=None, prints=None):
        return DigestStyle(cite_style=good_cite() if cite is ... else cite, ref_names=good_refs() if refs is None else refs,
                           printed_text=good_prints(self.paper()) if prints is None else prints)

    def style_json(self):
        return json.loads((self.dir / "03_latex_digest" / "style.json").read_text(encoding="utf-8"))


class StageRun(StageFixture):
    def test_accepted_reply_is_written_and_registered(self):
        code, fake, out = self.run_stage([self.reply()])
        self.assertEqual(code, 0)
        call = fake.calls[0]
        self.assertEqual((call["item"], call["step"], call["prompt_stage"], call["schema"]),
                         ("style", "style", "latex_digest/style", "DigestStyle"))
        self.assertEqual(call["max_attempts"], DS.MAX_ATTEMPTS)
        self.assertEqual(call["thinking"], "medium")
        data = self.style_json()
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["digest_sha256"], C.digest_hash(DIGEST))
        self.assertEqual(data["dropped"], [])
        self.assertEqual(data["cite_style"]["mode"], "numeric")
        self.assertEqual([r["counter"] for r in data["ref_names"]], ["figure", "table", "section"])
        self.assertEqual(S.printed("figurename"), "Fig.")                       # registered for this process
        self.assertEqual(S.cite_row()["mode"], "numeric")

    def test_unresolved_rows_are_dropped_and_the_rest_kept(self):
        prints = good_prints(self.paper())
        prints[0] = prints[0].model_copy(update={"text": "Zusammenfassung"})
        code, fake, out = self.run_stage([self.reply(prints=prints)] * DS.MAX_ATTEMPTS)
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.calls), 1)       # the stub raises ModelFailed itself after the first bad reply
        data = self.style_json()
        self.assertEqual([d["name"] for d in data["dropped"]], ["abstractname"])
        self.assertNotIn("abstractname", [r["name"] for r in data["printed_text"]])
        self.assertIsNone(S._PRINTED.get("abstractname"))
        self.assertEqual(data["calls"][0]["outcome"], "partial")

    def test_no_usable_reply_drops_everything(self):
        code, _, _ = self.run_stage([ModelFailed("style: bad", call_id="c", reply=None)])
        self.assertEqual(code, 0)
        data = self.style_json()
        self.assertEqual((data["cite_style"], data["ref_names"], data["printed_text"]), (None, [], []))
        self.assertEqual(len(data["dropped"]), len(data["asked"]))

    def test_api_failure_stops_the_stage(self):
        code, _, _ = self.run_stage([ModelFailed("style: api", call_id="c", no_response=True)])
        self.assertEqual(code, 1)
        self.assertFalse((self.dir / "03_latex_digest" / "style.json").exists())

    def test_no_model_skips_without_error_and_writes_nothing(self):
        code, _, out = self.run_stage([ModelBlocked("style: model calls are switched off")])
        self.assertEqual(code, 0)
        self.assertIn("style: skipped", out)
        self.assertFalse((self.dir / "03_latex_digest" / "style.json").exists())

    def test_valid_file_is_reused_without_a_call(self):
        self.run_stage([self.reply()])
        code, fake, out = self.run_stage([])
        self.assertEqual((code, fake.calls), (0, []))
        self.assertIn("re-verified with current code", out)

    def test_changed_digest_asks_again(self):
        self.run_stage([self.reply()])
        self.digest_path.write_text(json.dumps(dict(DIGEST, theorems=[{"env": "thm", "counter": "thm"}])), encoding="utf-8")
        code, fake, out = self.run_stage([self.reply()])
        self.assertEqual(len(fake.calls), 1)

    def test_changed_source_asks_again(self):
        self.run_stage([self.reply()])
        (self.dir / "01_sources" / "main_flat.tex").write_text(FLAT + "\n% edit\n", encoding="utf-8")
        code, fake, out = self.run_stage([self.reply()])
        self.assertEqual(len(fake.calls), 1)

    def test_update_asks_again(self):
        self.run_stage([self.reply()])
        code, fake, out = self.run_stage([self.reply()], update=True)
        self.assertEqual(len(fake.calls), 1)

    def test_reuse_drops_rows_that_current_checks_reject(self):
        self.run_stage([self.reply()])
        path = self.dir / "03_latex_digest" / "style.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["cite_style"]["mode"] = "author_year"
        for r in data["printed_text"]:
            if r["name"] == "figurename":
                r["text"] = "Figure"
        path.write_text(json.dumps(data), encoding="utf-8")
        code, fake, out = self.run_stage([])
        self.assertEqual(fake.calls, [])
        dropped = self.style_json()["dropped"]
        self.assertEqual({(d["kind"], d.get("name")) for d in dropped}, {("cite", None), ("print", "figurename")})

    def test_reuse_reports_candidates_the_stored_call_never_saw(self):
        self.run_stage([self.reply()])
        flat = FLAT.replace(r"\IF{y} \STATE z \ENDIF", r"\IF{y} \STATE z \ENDIF \WHILE{q} \STATE w \ENDWHILE")
        # the stored call is bound to the old source: a changed source is ignored (asks again), so go through reuse() directly
        paper = self.paper()
        paper.prints["algorithmicwhile"] = DS.PrintCand("algorithmicwhile", "x")
        stored = self.style_json()
        with mock.patch("sys.stdout", io.StringIO()) as out:
            DS.reuse(self.pid, stored, DIGEST, FLAT, DS.candidate_keys(paper), paper, "m", "medium")
        self.assertIn("1 candidate(s) were not in the stored call: algorithmicwhile", out.getvalue())
        self.assertIn("algorithmicwhile", {d.get("name") for d in self.style_json()["dropped"]})

    def test_nothing_to_ask_writes_an_empty_file_without_a_call(self):
        (self.dir / "01_sources" / "main_flat.tex").write_text(r"\documentclass{article}\begin{document}hi\end{document}", encoding="utf-8")
        code, fake, out = self.run_stage([])
        self.assertEqual((code, fake.calls), (0, []))
        self.assertEqual(self.style_json()["asked"], [])

    def test_estimate_has_no_model_call(self):
        with mock.patch("src.llm.ask", side_effect=AssertionError("a model call")):
            est = DS.estimate(self.pid, "medium")
        self.assertEqual((est["cite"], est["ref_names"], est["printed_text"], est["calls"]), (1, 3, 8, 1))
        self.assertGreater(est["est_input_tokens"], 100)

    def test_payload_shows_what_code_found(self):
        code, fake, out = self.run_stage([self.reply()])
        payload = fake.calls[0]["payload"]
        self.assertIn(r"\renewcommand{\algorithmicrequire}{\textbf{Input:}}", payload)
        self.assertIn("code reads it as: 'Input:'", payload)
        self.assertIn("code's own reading: mode=numeric", payload)
        self.assertIn("English default: 'Abstract'", payload)
        self.assertIn(r"\def\figureautorefname{Fig.}", payload)

    def test_slices(self):
        with mock.patch.object(DS, "CANDIDATES_PER_CALL", 6), mock.patch.object(DC_chunks := DS.DC, "chunks", lambda items, n=None: [items[:6], items[6:]]):
            p = self.paper()
            asked = DS.candidate_keys(p)
            first = DigestStyle(cite_style=good_cite(), ref_names=good_refs(), printed_text=[
                r for r in good_prints(p) if ("print", r.name) in asked[:6]])
            second = DigestStyle(cite_style=None, ref_names=[], printed_text=[r for r in good_prints(p) if ("print", r.name) in asked[6:]])
            code, fake, out = self.run_stage([first, second])
        self.assertEqual([c["item"] for c in fake.calls], ["style_01", "style_02"])
        data = self.style_json()
        self.assertEqual((len(data["ref_names"]), len(data["printed_text"])), (3, 8))


class FileValidity(StageFixture):
    def test_valid_file_registers(self):
        self.run_stage([self.reply()])
        S.clear()
        self.assertIsNotNone(S.register_for_paper(self.pid, DIGEST))
        self.assertEqual(S.printed("algorithmicrequire"), "Input:")

    def test_changed_digest_invalidates_and_clears(self):
        self.run_stage([self.reply()])
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertIsNone(S.register_for_paper(self.pid, dict(DIGEST, theorems=[{"env": "x"}])))
        self.assertFalse(S.has_rows())
        self.assertIn("style: ignored", err.getvalue())

    def test_no_file_is_silent(self):
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertIsNone(S.register_for_paper(self.pid, DIGEST))
        self.assertEqual(err.getvalue(), "")

    def test_digest_forms_registers_style(self):
        from src import digest_forms
        self.run_stage([self.reply()])
        S.clear()
        digest_forms.register_for_paper(self.pid)
        self.assertEqual(S.printed("figurename"), "Fig.")


class Registry(unittest.TestCase):
    def setUp(self):
        S.clear()
        S._LOGGED.clear()

    def tearDown(self):
        S.clear()

    def test_empty_registry_answers_the_static_value(self):
        self.assertEqual(S.printed("figurename"), "Figure")
        self.assertIsNone(S.printed("modelname"))
        self.assertEqual(S.printed("modelname", "x"), "x")
        self.assertEqual(S.label_word("table", "Table"), "Table")
        self.assertEqual(S.reference_heading(), "References")
        self.assertEqual(S.keyword_words(), set())
        self.assertEqual(S.label_words("figure"), [])
        self.assertEqual(S.notes(), [])

    def test_shapeless_rows_are_ignored(self):
        S.set_rows({"mode": "bogus"}, [{"counter": "bad name"}, "x"], [{"name": "ok", "text": 3}, {"name": "x y", "text": "a"}])
        self.assertFalse(S.has_rows())

    def test_empty_text_is_unknown(self):
        S.set_rows(None, [], [{"name": "figurename", "text": ""}])
        self.assertEqual(S.printed("figurename"), "Figure")
        self.assertFalse(S.has_printed("figurename"))

    def test_a_disagreement_is_logged_once(self):
        S.set_rows(None, [], [{"name": "figurename", "text": "Abb."}])
        err = io.StringIO()
        with redirect_stderr(err):
            S.printed("figurename")
            S.printed("figurename")
        self.assertEqual(err.getvalue().count("style: figurename model=Abb. static=Figure"), 1)

    def test_reference_heading_prefers_the_verified_row(self):
        S.set_rows(None, [], [{"name": "bibname", "text": "Literatur"}])
        self.assertEqual(S.reference_heading(), "Literatur")

    def test_notes_name_the_dropped_rows(self):
        S.set_rows(None, [], [], [{"kind": "print", "name": "figurename", "problems": ["x"]}, {"kind": "cite", "problems": ["y"]}])
        self.assertIn("figurename, cite_style", "\n".join(S.notes()))


class CiteConsumer(unittest.TestCase):
    SOFT = (r"\documentclass{article}\usepackage{natbib}" "\n" r"\begin{document}" "\n" r"\bibliographystyle{icml2024}" "\n"
            r"\begin{thebibliography}{9}" "\n" r"\bibitem[Smith(2020)]{a} Smith." "\n" r"\end{thebibliography}" "\n" r"\end{document}")
    FIRM = (r"\documentclass{article}\usepackage[numbers]{natbib}" "\n" r"\begin{document}" "\n" r"\bibitem{a}.\end{document}")

    def setUp(self):
        S.clear()
        S._LOGGED.clear()

    def tearDown(self):
        S.clear()

    def row(self, **kw):
        base = {"mode": "author_year", "open": "(", "close": ")", "sep": ";", "aysep": ",", "witness": "verbatim"}
        S.set_rows({**base, **kw}, [], [])

    def test_no_row_is_exactly_the_static_reading(self):
        style = citestyle.detect(self.SOFT)
        self.assertEqual((style.mode, style.open), ("authoryear", "("))
        self.assertEqual(citestyle.detect(self.FIRM).mode, "numeric")

    def test_a_soft_reading_is_refined_by_the_row(self):
        plain = r"\documentclass{article}" "\n" r"\begin{document}" "\n" r"\begin{thebibliography}{9}" "\n" r"\bibitem{a} x" "\n" r"\end{thebibliography}" "\n" r"\end{document}"
        static = citestyle.detect(plain)
        self.assertEqual((static.mode, static.open, static.close), ("numeric", "[", "]"))
        self.row(mode="author_year")
        err = io.StringIO()
        with redirect_stderr(err):
            style = citestyle.detect(plain)
        self.assertEqual((style.mode, style.open, style.close, style.sep, style.aysep), ("authoryear", "(", ")", "; ", ", "))
        self.assertIn("style.json: model row verified", style.evidence[-1])
        self.assertIn("style: cite mode model=author_year static=numeric", err.getvalue())

    def test_a_setting_of_the_paper_wins(self):
        self.row(mode="author_year")
        err = io.StringIO()
        with redirect_stderr(err):
            style = citestyle.detect(self.FIRM)
        self.assertEqual((style.mode, style.open), ("numeric", "["))
        self.assertIn("style: cite mode model=author_year static=numeric", err.getvalue())

    def test_other_never_refines(self):
        self.row(mode="other")
        self.assertEqual(citestyle.detect(self.SOFT).mode, "authoryear")

    def test_superscript_row_keeps_a_bare_comma(self):
        plain = self.SOFT.replace(r"\bibliographystyle{icml2024}", "").replace(r"\bibitem[Smith(2020)]{a}", r"\bibitem{a}")
        self.row(mode="superscript", open="", close="", sep=",")
        style = citestyle.detect(plain)
        self.assertEqual((style.mode, style.open, style.close, style.sep), ("super", "", "", ","))

    def test_an_equal_reading_returns_the_static_object(self):
        plain = r"\documentclass{article}" "\n" r"\begin{document}" "\n" r"\begin{thebibliography}{9}" "\n" r"\bibitem{a} x" "\n" r"\end{thebibliography}" "\n" r"\end{document}"
        S.clear()
        static = citestyle.detect(plain)
        self.row(mode="numeric", open="[", close="]", sep=",", aysep="")
        self.assertEqual(citestyle.detect(plain), static)


class RefConsumer(unittest.TestCase):
    def setUp(self):
        S.clear()
        S._LOGGED.clear()

    def tearDown(self):
        S.clear()

    def test_no_rows_is_the_static_answer(self):
        self.assertEqual(refnames.autoref_names(""), refnames.static_autoref_names(""))
        self.assertEqual(refnames.cleveref_names(""), refnames.static_cleveref_names(""))

    def test_autoref_row_refines_and_adds(self):
        S.set_rows(None, [{"counter": "figure", "autoref": "Abbildung"}, {"counter": "section", "autoref": "Abschnitt"},
                          {"counter": "listing", "autoref": "Listing"}, {"counter": "table"}], [])
        err = io.StringIO()
        with redirect_stderr(err):
            names = refnames.autoref_names("")
        self.assertEqual((names["figure"], names["section"], names["listing"], names["table"]),
                         ("Abbildung", "Abschnitt", "Listing", "Table"))
        self.assertIn("style: autoref figure model=Abbildung static=Figure", err.getvalue())

    def test_cleveref_row_refines_both_forms_and_defers_when_empty(self):
        S.set_rows(None, [{"counter": "figure", "cref": "abb.", "cref_plural": "abbn.", "Cref": "Abb.", "Cref_plural": "Abbn."},
                          {"counter": "table", "cref": "tabelle", "cref_plural": "tabellen"}, {"counter": "section"}], [])
        names = refnames.cleveref_names("")
        self.assertEqual(names["figure"], {"cref": ("abb.", "abbn."), "Cref": ("Abb.", "Abbn.")})
        self.assertEqual(names["table"], {"cref": ("tabelle", "tabellen"), "Cref": ("Table", "Tables")})
        self.assertEqual(names["section"], refnames.static_cleveref_names("")["section"])

    def test_the_walker_reads_the_merged_names(self):
        S.set_rows(None, [{"counter": "figure", "autoref": "Abbildung"}], [])
        self.assertEqual(refnames.autoref_name("fig", refnames.autoref_names("")), "Abbildung")


class AlgorithmConsumer(unittest.TestCase):
    SRC = r"\begin{algorithmic}\REQUIRE $x$ \ENSURE y \IF{a} \STATE b \ELSIF{c} \STATE d \ENDIF \FOR{i} \STATE e \ENDFOR\end{algorithmic}"

    def setUp(self):
        S.clear()
        S._LOGGED.clear()

    def tearDown(self):
        S.clear()

    def test_without_rows_the_static_words(self):
        out = latexfix.algorithms(self.SRC)
        self.assertIn(r"\textbf{Require:}", out)
        self.assertIn(r"\textbf{end if}", out)

    def test_a_verified_keyword_is_printed(self):
        S.set_rows(None, [], [{"name": "algorithmicrequire", "text": "Input:"}, {"name": "algorithmicensure", "text": "Output:"}])
        err = io.StringIO()
        with redirect_stderr(err):
            out = latex = latexfix.algorithms(self.SRC)
        self.assertIn(r"\textbf{Input:} $x$", out)
        self.assertIn(r"\textbf{Output:} y", out)
        self.assertNotIn("Require:", out)
        self.assertIn("style: algorithmicrequire model=Input: static=Require:", err.getvalue())

    def test_a_command_with_two_names_needs_both(self):
        S.set_rows(None, [], [{"name": "algorithmicif", "text": "falls"}])
        self.assertIn(r"\textbf{if}", latexfix.algorithms(self.SRC))
        S.set_rows(None, [], [{"name": "algorithmicif", "text": "falls"}, {"name": "algorithmicthen", "text": "dann"}])
        out = latexfix.algorithms(self.SRC)
        self.assertIn(r"\textbf{falls} $a$ \textbf{dann}", out)

    def test_a_composed_keyword_is_one_name(self):
        S.set_rows(None, [], [{"name": "algorithmicendfor", "text": "fin pour"}])
        self.assertIn(r"\textbf{fin pour}", latexfix.algorithms(self.SRC))

    def test_text_with_tex_or_braces_is_not_used(self):
        S.set_rows(None, [], [{"name": "algorithmicrequire", "text": r"\textbf{In}"}])
        self.assertIn("Require:", latexfix.algorithms(self.SRC))

    def test_special_characters_are_escaped(self):
        S.set_rows(None, [], [{"name": "algorithmicrequire", "text": "Input & data:"}])
        self.assertIn(r"\textbf{Input \& data:}", latexfix.algorithms(self.SRC))

    def test_the_outline_is_unchanged(self):
        before = latexfix.algorithmic_outline(r"\REQUIRE x \IF{a}\STATE b\ENDIF")
        S.set_rows(None, [], [{"name": "algorithmicrequire", "text": "Input:"}])
        self.assertEqual(latexfix.algorithmic_outline(r"\REQUIRE x \IF{a}\STATE b\ENDIF"), before)


class IntegrityConsumer(unittest.TestCase):
    def setUp(self):
        S.clear()
        S._LOGGED.clear()

    def tearDown(self):
        S.clear()

    def test_keywords(self):
        from src import integrity
        self.assertIs(integrity.algorithmic_keywords(), integrity.ALGORITHMIC_KEYWORDS)
        S.set_rows(None, [], [{"name": "algorithmicrequire", "text": "Given:"}, {"name": "figurename", "text": "Abb."}])
        kw = integrity.algorithmic_keywords()
        self.assertIn("given", kw)
        self.assertNotIn("abb", kw)
        self.assertIn("require", kw)
        self.assertEqual(integrity._algo_words(["given", "x", "end"]), ["x", "end"])

    def test_generated_headings(self):
        from src import integrity
        self.assertIs(integrity.generated_headings(), integrity.GENERATED_HEADINGS)
        S.set_rows(None, [], [{"name": "abstractname", "text": "Zusammenfassung"}, {"name": "refname", "text": "Literatur"}])
        self.assertTrue({"Zusammenfassung", "Literatur"} <= integrity.generated_headings())

    def test_label_words(self):
        from src import integrity
        self.assertIsNone(integrity.custom_float_label_re())
        S.set_rows(None, [], [{"name": "figurename", "text": "Abb."}])
        rx = integrity.custom_float_label_re()
        self.assertTrue(rx.match("Abb. 3"))
        self.assertFalse(rx.match("Tab. 3"))


class FidelityAndLabelConsumers(unittest.TestCase):
    def setUp(self):
        S.clear()
        S._LOGGED.clear()

    def tearDown(self):
        S.clear()

    def test_pdf_label_words(self):
        from src import pdf_labels
        self.assertEqual(pdf_labels.pdf_captions("Abb. 3: x")["fig"], {})
        S.set_rows(None, [], [{"name": "figurename", "text": "Abb."}, {"name": "tablename", "text": "Tabelle"}])
        caps = pdf_labels.pdf_captions("Abb. 3: x\nTabelle 2. y\nFigure 1: z")
        self.assertEqual((dict(caps["fig"]), dict(caps["table"])), ({"3": 1, "1": 1}, {"2": 1}))
        self.assertTrue(pdf_labels.word_re("fig").search("see abb. 3"))

    def test_fidelity_label_words_have_no_blanks(self):
        import fidelity
        S.set_rows(None, [], [{"name": "figurename", "text": "Abb."}, {"name": "tablename", "text": "Table S"}])
        self.assertEqual((fidelity._label_words("figure"), fidelity._label_words("table")), (["Abb."], ["TableS"]))

    def test_pdf_cite_mode_finds_the_papers_reference_heading(self):
        import fidelity
        text = "intro " * 80 + "\nLiteratur\n" + "\n".join(f"[{k}] ref {k}" for k in range(1, 6))
        self.assertEqual(fidelity._pdf_cite_mode(text, 5)[0], "numeric")
        S.set_rows(None, [], [{"name": "refname", "text": "Literatur"}])
        self.assertEqual(fidelity._pdf_cite_mode(text, 5)[0], "numeric")
        self.assertIn("5/5", fidelity._pdf_cite_mode(text, 5)[1])


class StyleWordsCheck(unittest.TestCase):
    """fidelity `style_words`: the verified printed words are the words the XML carries (nothing compared them with
    the PDF before: an XML saying "Require:" under a PDF saying "Input:" passed every check)."""
    XML = ("<article><body><fig id='f1'><label>Fig. 1</label></fig><table-wrap id='t1'><label>Tabelle 2</label></table-wrap>"
           "<list><list-item><p><bold>Input:</bold> x</p></list-item><list-item><p><bold>falls</bold> y</p></list-item></list></body>"
           "<back><ref-list><title>Literature</title></ref-list></back></article>")
    ROWS = [{"name": "figurename", "text": "Fig."}, {"name": "tablename", "text": "Tabelle"}, {"name": "refname", "text": "Literature"},
            {"name": "algorithmicrequire", "text": "Input:"}, {"name": "algorithmicif", "text": "falls"}]

    def setUp(self):
        S.clear()
        S._LOGGED.clear()
        from lxml import etree
        self.etree = etree

    def tearDown(self):
        S.clear()

    def run_check(self, xml=None):
        from src import integrity
        S.set_rows(None, [], self.ROWS)
        return integrity.check_style_words(self.etree.fromstring(xml or self.XML))

    def test_passes_without_rows(self):
        from src import integrity
        res = integrity.check_style_words(self.etree.fromstring(self.XML.replace("Fig. 1", "Figure 1")))
        self.assertTrue(res["ok"])
        self.assertIn("0 verified printed word(s)", res["detail"])

    def test_passes_when_the_xml_carries_the_words(self):
        res = self.run_check()
        self.assertTrue(res["ok"], res["detail"])
        self.assertIn("5 verified printed word(s)", res["detail"])

    def test_caption_word_reverted(self):
        res = self.run_check(self.XML.replace("Fig. 1", "Figure 1"))
        self.assertFalse(res["ok"])
        self.assertIn("still starts with the default 'Figure'", res["detail"])
        res = self.run_check(self.XML.replace("Tabelle 2", "Table 2"))
        self.assertIn("still starts with the default 'Table'", res["detail"])

    def test_reference_heading_reverted(self):
        res = self.run_check(self.XML.replace("Literature", "References"))
        self.assertFalse(res["ok"])
        self.assertIn("the paper prints 'Literature'", res["detail"])

    def test_algorithm_keyword_reverted(self):
        res = self.run_check(self.XML.replace("<bold>Input:</bold>", "<bold>Require:</bold>"))
        self.assertFalse(res["ok"])
        self.assertIn("bold keyword 'require:' is still the default", res["detail"])
        res = self.run_check(self.XML.replace("<bold>falls</bold>", "<bold>if</bold>"))
        self.assertFalse(res["ok"])

    def test_a_row_equal_to_the_default_asks_nothing(self):
        from src import integrity
        S.set_rows(None, [], [{"name": "figurename", "text": "Figure"}, {"name": "refname", "text": "References"}])
        res = integrity.check_style_words(self.etree.fromstring(self.XML.replace("Fig. 1", "Figure 1").replace("Literature", "References")))
        self.assertTrue(res["ok"])

    def test_a_figure_of_panels_carries_its_label_on_the_group(self):
        xml = "<article><body><fig-group id='g1'><label>Fig. 1</label><fig id='g1-a'><label>(a)</label></fig></fig-group></body></article>"
        self.assertTrue(self.run_check(xml)["ok"])
        res = self.run_check(xml.replace("Fig. 1", "Figure 1"))
        self.assertFalse(res["ok"])
        self.assertIn("still starts with the default 'Figure'", res["detail"])

    def test_a_supplementary_float_label_is_not_the_default_word(self):
        res = self.run_check(self.XML.replace("Fig. 1", "Supplementary Figure 1"))
        self.assertTrue(res["ok"], res["detail"])

    def test_the_fidelity_run_lists_the_check(self):
        import inspect
        import fidelity
        self.assertIn("check_style_words", inspect.getsource(fidelity))


class StyleMutations(unittest.TestCase):
    """The three mutations of tests/test_mutations.py that only a style.json makes applicable."""

    def setUp(self):
        import test_mutations as TM
        from lxml import etree
        self.TM, self.etree = TM, etree
        self.tmp = Path(__import__("tempfile").mkdtemp())
        self.addCleanup(__import__("shutil").rmtree, self.tmp, True)
        (self.tmp / "p1" / "03_latex_digest").mkdir(parents=True)
        (self.tmp / "p1" / "03_latex_digest" / "style.json").write_text(json.dumps({"printed_text": StyleWordsCheck.ROWS}), encoding="utf-8")
        p = mock.patch.object(TM, "_out", lambda: self.tmp)
        p.start()
        self.addCleanup(p.stop)
        TM._CURRENT["pid"] = "p1"
        self.addCleanup(TM._CURRENT.update, {"pid": None})

    def mutate(self, fn, xml=StyleWordsCheck.XML):
        import random
        root = self.etree.fromstring(xml)
        return fn(root, random.Random(0)), root

    def test_each_mutation_changes_the_xml_and_the_check_catches_it(self):
        from src import integrity
        for fn in (self.TM.m_revert_algorithm_keyword, self.TM.m_revert_label_word, self.TM.m_revert_reference_heading):
            desc, root = self.mutate(fn)
            self.assertTrue(desc, fn.__name__)
            S.set_rows(None, [], StyleWordsCheck.ROWS)
            self.assertFalse(integrity.check_style_words(root)["ok"], fn.__name__)
            S.clear()

    def test_without_a_style_json_nothing_applies(self):
        self.TM._CURRENT["pid"] = "other"
        for fn in (self.TM.m_revert_algorithm_keyword, self.TM.m_revert_label_word, self.TM.m_revert_reference_heading):
            self.assertFalse(self.mutate(fn)[0], fn.__name__)

    def test_registered_with_their_own_catcher(self):
        for name in ("algorithm keyword reverted to the default", "caption word reverted to the default",
                     "reference heading reverted to the default"):
            self.assertEqual(self.TM.REQUIRED_CATCHER[name], "style_words")
            self.assertIn(name, [n for n, _ in self.TM.MUTS])
            self.assertIn(name, self.TM.EXPECTED_CATCHER)


class PipelineWiring(unittest.TestCase):
    def test_style_runs_after_facts_and_counters(self):
        import pipeline
        names = [s[0] for s in pipeline.with_sub_stages(pipeline.STAGES)]
        i = names.index("latex_digest")
        self.assertEqual(names[i + 1:i + 5], ["facts", "drawings", "counters", "style"])
        self.assertEqual(names[i + 5], "structure")
        self.assertNotIn("style", [s[0] for s in pipeline.STAGES])
        self.assertEqual(pipeline.STEPS["style"], "style")

    def test_flags_reach_the_style_script(self):
        import subprocess
        scripts = Path(__file__).resolve().parents[1]
        out = subprocess.run([sys.executable, "-B", str(scripts / "pipeline.py"), "9999.00001v1", "--only", "style",
                              "--no-model", "--update", "--dry-run"], capture_output=True, text=True, check=True).stdout
        line = [x for x in out.splitlines() if "digest_style.py" in x][0]
        self.assertIn("digest_style.py 9999.00001v1", line)
        self.assertIn("--update", line)
        self.assertIn("--no-model", line)

    def test_prompt_is_separate_from_the_other_digest_calls(self):
        from src.prompting import assemble
        a = assemble("latex_digest")
        f = assemble("latex_digest/facts")
        c = assemble("latex_digest/counters")
        s = assemble("latex_digest/style")
        self.assertEqual([p.name for p in a.paths], ["core.md"])
        self.assertEqual([p.name for p in s.paths], ["core.md"])
        for other in (a, f, c):
            self.assertNotEqual(other.text, s.text)
        self.assertIn("cite_style", s.text)
        self.assertNotIn("cite_style", a.text)
        self.assertNotIn("ref_names", c.text)

    def test_thinking_level_is_configured(self):
        self.assertEqual(DS.DEFAULT_THINKING, "medium")


class StatusProof(StageFixture):
    def test_later_style_file_resolves_the_failed_call(self):
        import status
        (self.dir / "03_latex_digest" / "style.json").write_text(json.dumps(
            {"written_at": "2026-12-20T10:05:00+00:00", "cite_style": {"mode": "numeric"}, "ref_names": [{}], "printed_text": [{}, {}],
             "dropped": [{}]}), encoding="utf-8")
        chain = {"attempts": [{"at": "2026-12-20T10:00:00+00:00"}], "label": "style style"}
        with mock.patch.object(status, "paper_dir", lambda pid: self.tmp / pid):
            proof = status.facts_superseded(self.pid, chain, "style.json")
            self.assertIsNotNone(proof)
            self.assertEqual(proof["how"], "later style file")
            self.assertIn("4 kept, 1 dropped", proof["proof"])
            chain["attempts"][0]["at"] = "2026-12-20T10:09:00+00:00"
            self.assertIsNone(status.facts_superseded(self.pid, chain, "style.json"))


if __name__ == "__main__":
    unittest.main()
