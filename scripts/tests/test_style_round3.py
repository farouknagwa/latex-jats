"""Round 3 of the `style` stage (items p3-p7, a4 of REVIEW_2026-12-14): the proof name, algorithm2e / algpseudocode keywords
outside the algorithmic family, language words (non-ASCII, plural witnesses, babel / polyglossia reading), the reference-list
heading macro from the class file, custom float names, bibliography wrappers in citestyle. All offline: the model is a stub."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path
from unittest import mock

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import digest_style as DS  # noqa: E402
from digest_style import PrintedTextRow, RefNameRow  # noqa: E402
from src import citestyle, class_headings, integrity, pdf_labels, style as S  # noqa: E402
from test_digest_style import DIGEST, Fixture, StageFixture, good_cite  # noqa: E402


def P(name, text, **kw):
    return PrintedTextRow(name=name, text=text, **kw)


class Accents(unittest.TestCase):
    def test_tex_accents_are_the_letters_they_print(self):
        for tex, want in ((r'zur\"uck', "zurück"), (r'Zusammenf\"{u}hrung', "Zusammenführung"), (r"Demostraci\'on", "Demostración"),
                          (r"Stra\ss e", "Straße"), (r"\c{c}a", "ça"), (r'{\"U}bersicht', "Übersicht")):
            self.assertEqual(DS.plain_value("{" + tex + "}"), want, tex)

    def test_not_plain_stays_none(self):
        self.assertIsNone(DS.plain_value(r"\foo"))
        self.assertIsNone(DS.plain_value("#1"))

    def test_pdf_witness_folds_accents_both_ways(self):
        self.assertTrue(S.in_pdf("x Zuru\u00a8ck y", "Zürück"))             # OT1 prints the accent beside the letter
        self.assertTrue(S.in_pdf("x Zu\u0308ru\u0308ck y", "Zürück"))       # decomposed
        self.assertTrue(S.in_pdf("Demostracio\u00b4n 3", "Demostración"))
        self.assertTrue(S.in_pdf("Strasse 3", "Straße"))
        self.assertTrue(S.in_pdf("Straße 3", "Strasse"))
        self.assertFalse(S.in_pdf("Zuruck", "Zürich"))

    def test_word_before_number_folds_accents(self):
        self.assertTrue(S.word_before_number("siehe Abschnitt 3", "Abschnitt"))
        self.assertTrue(S.word_before_number("vea Secci\u00b4on 3", "Sección"))
        self.assertFalse(S.word_before_number("Abbildung drei", "Abbildung"))

    def test_caption_word_needs_a_caption_line(self):
        pdf = "text mentions Abbildung in the middle\nAbbildung 3: a caption\n"
        self.assertTrue(S.caption_word_in_pdf(pdf, "Abbildung"))
        self.assertFalse(S.caption_word_in_pdf("see Abbildung 3 in the text\n", "Abbildung"))
        self.assertTrue(S.caption_word_in_pdf("Fig. S2. caption\n", "Fig."))


class LanguageReading(unittest.TestCase):
    def read(self, text):
        return S.language_reading(text)

    def test_babel_option(self):
        r = self.read(r"\usepackage[ngerman]{babel}")
        self.assertEqual((r["main"], r["systems"]), ("german", ["babel"]))

    def test_babel_main_option_and_others(self):
        r = self.read(r"\usepackage[main=french,english]{babel}")
        self.assertEqual(r["main"], "french")
        self.assertIn("english", [r["main"], *r["others"]])

    def test_last_babel_option_is_main(self):
        self.assertEqual(self.read(r"\usepackage[english,french]{babel}")["main"], "french")

    def test_polyglossia(self):
        r = self.read("\\usepackage{polyglossia}\n\\setmainlanguage{german}\n\\setotherlanguage{english}")
        self.assertEqual((r["main"], r["others"]), ("german", ["english"]))
        self.assertIn("polyglossia", r["systems"])

    def test_no_language_is_english(self):
        r = self.read(r"\usepackage{hyperref}")
        self.assertFalse(r["main"])

    def test_class_option_with_babel(self):
        self.assertEqual(self.read("\\documentclass[ngerman]{article}\n\\usepackage{babel}")["main"], "german")


FLAT_DE = r"""\documentclass[12pt]{article}
\usepackage[T1]{fontenc}
\usepackage[ngerman]{babel}
\usepackage{hyperref}
\usepackage[ngerman]{cleveref}
\begin{document}
\begin{abstract} Kurz. \end{abstract}
\section{Einleitung}
\begin{figure}\caption{a}\label{f}\end{figure}
\begin{table}\caption{b}\label{t}\end{table}
Siehe \autoref{f}, \autoref{t} und \cref{f,t}.
\begin{proof} Klar. \end{proof}
\begin{thebibliography}{9}
\bibitem{a} A.
\end{thebibliography}
\end{document}
"""

PDF_DE = ("Zusammenfassung\nKurz.\n1 Einleitung\nSiehe Abbildung 1, Tabelle 1 und Abb. 1 und 2.\nAbbildung 1: a\nTabelle 1: b\n"
          "Beweis. Klar.\nLiteratur\n[1] A.\n")


class German(Fixture):
    flat = FLAT_DE
    pdf = PDF_DE

    def verify(self, prints=None, refs=None, pdf=...):
        """print and ref rows only (the cite row is another test's business)."""
        p = self.paper()
        if pdf is not ...:
            p.pdf = pdf
        asked = [k for k in DS.candidate_keys(p) if k[0] in ("print", "ref")]
        return DS.verify(None, self.refs() if refs is None else refs, self.rows() if prints is None else prints, asked, p)

    def rows(self, **over):
        words = {"abstractname": "Zusammenfassung", "figurename": "Abbildung", "tablename": "Tabelle", "proofname": "Beweis",
                 "refname": "Literatur"}
        words.update(over)
        return [P(n, words.get(n) or S.STATIC_PRINTED[n]) for n in sorted(self.paper().prints)]

    def refs(self, **over):
        fig = dict(counter="figure", autoref="Abbildung", cref="Abb.", cref_plural="Abb.", Cref="Abb.", Cref_plural="Abb.")
        fig.update(over)
        return [RefNameRow(**fig), RefNameRow(counter="table", autoref="Tabelle", cref="Tabelle", cref_plural="Tabellen",
                                              Cref="Tabelle", Cref_plural="Tabellen"), RefNameRow(counter="section")]

    def test_the_paper_language_is_measured(self):
        p = self.paper()
        self.assertEqual(p.language["main"], "german")
        self.assertEqual(p.heading_why.split()[0], "article.cls")

    def test_the_proof_name_is_a_candidate(self):
        self.assertIn("proofname", self.paper().prints)

    def test_german_words_stand_in_the_pdf_without_an_origin(self):
        self.assertEqual(self.say(prints=self.rows(), refs=self.refs()), "")

    def test_a_german_word_the_pdf_does_not_print_is_refused(self):
        self.assertIn("not in the arXiv PDF", self.say(prints=self.rows(figurename="Bild"), refs=self.refs()))

    def test_the_english_default_under_german_must_stand_in_the_pdf(self):
        say = self.say(prints=self.rows(figurename="Figure", proofname="Proof", refname="References"), refs=self.refs())
        self.assertIn("the source selects the language german", say)
        for name in ("figurename", "proofname", "refname"):
            self.assertIn(f"printed_text {name}", say)

    def test_an_english_word_that_does_stand_in_the_pdf_is_fine(self):
        pdf = PDF_DE.replace("Literatur", "References")        # a class that prints its own English word
        self.assertEqual(self.say(prints=self.rows(refname="References"), refs=self.refs(), pdf=pdf), "")

    def test_the_plural_is_witnessed_by_the_plural_word(self):
        per, whole, wit, warn = self.verify(prints=self.rows(), refs=self.refs(cref="Abb.", cref_plural="Abbn."))
        self.assertIn("plural 'Abbn.' not seen in the PDF", str(warn.get("ref:figure")))
        self.assertFalse([x for ps in per.values() for x in ps] + whole)

    def test_a_plural_standing_before_a_number_is_a_witness(self):
        pdf = PDF_DE + "\nsiehe Tabellen 1 und 2\n"
        _per, _whole, wit, warn = self.verify(prints=self.rows(), refs=self.refs(), pdf=pdf)
        self.assertIn("plural 'Tabellen' stands before a number", str(wit.get("ref:table")))
        self.assertFalse(warn.get("ref:table"))

    def test_the_plural_only_is_enough_when_the_singular_is_not_used(self):
        pdf = "Zusammenfassung\nsiehe Tabellen 1 und 2\nAbbildung 1: a\nBeweis. Literatur\n"
        table = RefNameRow(counter="table", cref="Tabelle", cref_plural="Tabellen", Cref="Tabelle", Cref_plural="Tabellen")
        self.assertEqual(self.say(prints=self.rows(), refs=[table, self.refs()[2], RefNameRow(counter="figure")], pdf=pdf), "")

    def test_the_payload_shows_the_language(self):
        p = self.paper()
        payload = DS.build_payload(self.flat, self.dir / "01_sources" / "files", {}, set(), p, DS.candidate_keys(p))
        self.assertIn("LANGUAGE READING", payload)
        self.assertIn("main language german", payload)
        self.assertIn("REFERENCE-LIST HEADING MACRO", payload)


class ClassHeadings(unittest.TestCase):
    def test_reading_the_class_file(self):
        def read(name):
            return {
                "myreport": r"\LoadClass{report}",
                "report": r"\def\@makechapterhead{}\chapter*{\bibname}\newcommand\bibname{Bibliography}",
                "article": r"\section*{\refname}",
                "weird": r"\LoadClass{article}",
            }.get(name)
        self.assertEqual(class_headings.reference_heading_name("myreport", "", None, read)[0], "bibname")
        self.assertEqual(class_headings.reference_heading_name("weird", "", None, read)[0], "refname")
        self.assertIsNone(class_headings.reference_heading_name("nothing", "", None, read)[0])

    def test_standard_classes_by_their_files(self):
        for cls, want in (("article", False), ("amsart", False), ("report", True), ("book", True), ("scrbook", True)):
            chapters, why = class_headings.uses_bibname(cls, "", None)
            if chapters is not None:
                self.assertEqual(bool(chapters), want, (cls, why))

    def test_unknown_class_falls_back_to_the_list(self):
        chapters, why = class_headings.uses_bibname("nosuchclass", "", None)
        self.assertFalse(chapters)
        self.assertIn("list of chapter classes", why)

    def test_memoir_article_option(self):
        self.assertEqual(class_headings.uses_bibname("memoir", ["article"], None)[0], False)
        self.assertEqual(class_headings.uses_bibname("memoir", "12pt,article", None)[0], False)


class Bibitems(unittest.TestCase):
    def test_wrapper_environment_is_read(self):
        flat = r"\begin{mybibliography}\bibitem{a} A. One.\bibitem{b} B. Two.\end{mybibliography}"
        with mock.patch("src.texutil.bibliography_env_names", lambda: ("thebibliography", "mybibliography")):
            items = citestyle._extract_bibitems(flat)
        self.assertEqual(len(items), 2)

    def test_without_the_wrapper_nothing_is_read(self):
        flat = r"\begin{mybibliography}\bibitem{a} A. One.\end{mybibliography}"
        self.assertEqual(citestyle._extract_bibitems(flat), [])


ALG2E = r"""\documentclass{article}
\usepackage[ruled,vlined]{algorithm2e}
\usepackage{hyperref}
\SetKwInOut{KwIn}{Given}
\SetKwInOut{KwOut}{Result}
\SetKw{KwRet}{give back}
\begin{document}
\begin{algorithm}
\caption{A}
\KwIn{x}
\KwOut{y}
\KwData{z}
\For{i}{ \Return{x}; \KwRet{y} }
\end{algorithm}
\begin{thebibliography}{9}\bibitem{a} A.\end{thebibliography}
\end{document}
"""


class PrintsOnly(Fixture):
    def verify(self, prints=None, pdf=...):
        p = self.paper()
        if pdf is not ...:
            p.pdf = pdf
        asked = [k for k in DS.candidate_keys(p) if k[0] == "print"]
        return DS.verify(None, [], self.rows() if prints is None else prints, asked, p)


class Algorithm2e(PrintsOnly):
    flat = ALG2E
    pdf = "Given : x\nResult: y\nData: z\nreturn x\ngive back y\n"

    def test_candidates_are_the_commands_the_algorithm_calls(self):
        p = self.paper()
        for n in ("KwIn", "KwOut", "KwRet", "KwData", "Return"):
            self.assertIn(n, p.prints, n)
            self.assertEqual(p.prints[n].kind, "keyword")
        self.assertNotIn("KwResult", p.prints)

    def test_definitions_are_measured(self):
        p = self.paper()
        self.assertEqual((p.prints["KwIn"].measured.status, p.prints["KwIn"].measured.value), ("source", "Given"))
        self.assertEqual(p.prints["KwRet"].measured.value, "give back")
        self.assertEqual(p.prints["KwData"].measured.status, "default")

    def rows(self, **over):
        words = {"KwIn": "Given", "KwOut": "Result", "KwRet": "give back", "KwData": "Data", "Return": "return"}
        words.update(over)
        return [P(n, words.get(n) or S.static_word(n) or S.STATIC_PRINTED.get(n, "")) for n in sorted(self.paper().prints)]

    def test_the_papers_own_words_are_accepted(self):
        self.assertEqual(self.say(prints=self.rows()), "")

    def test_a_row_against_the_paper_definition_is_refused(self):
        self.assertIn("the paper's own text makes it print 'Given'", self.say(prints=self.rows(KwIn="Input")))

    def test_the_static_default_is_algorithm2e_own(self):
        self.assertEqual(S.static_word("KwIn"), "Input")
        self.assertEqual(S.static_word("KwData"), "Data")
        self.assertEqual(S.static_word("KwRet"), "return")

    def test_an_undefined_default_with_another_word_needs_evidence(self):
        self.assertIn("nothing in the paper defines it", self.say(prints=self.rows(KwData="Daten")))

    def test_rows_are_marked_as_keywords_by_code(self):
        p = self.paper()
        _c, _r, kept, _d = DS.accepted_rows(good_cite(), [], self.rows(), DS.candidate_keys(p), p)
        self.assertTrue(kept)
        self.assertEqual({r["kind"] for r in kept if r["name"].startswith("Kw")}, {"keyword"})

    def test_registered_keyword_rows_feed_the_consumers(self):
        S.set_rows(None, [], [{"name": "KwIn", "text": "Given", "kind": "keyword"}, {"name": "KwRet", "text": "give back", "kind": "keyword"},
                              {"name": "figurename", "text": "Fig."}])
        self.assertEqual(S.keyword_rows(), {"KwIn": "Given", "KwRet": "give back"})
        self.assertEqual(S.keyword_defaults(), {"input": [("KwIn", "Given")], "return": [("KwRet", "give back")]})


class Algorithm2eStage(StageFixture):
    flat = ALG2E
    pdf = Algorithm2e.pdf

    def reply(self):
        words = {"KwIn": "Given", "KwOut": "Result", "KwRet": "give back"}
        prints = [P(n, words.get(n) or S.static_word(n) or S.STATIC_PRINTED[n]) for n in sorted(self.paper().prints)]
        from digest_style import DigestStyle  # noqa: PLC0415
        return DigestStyle(cite_style=None, ref_names=[], printed_text=prints)

    def test_rows_carry_the_kind_and_survive_a_reuse(self):
        code, fake, _out = self.run_stage([self.reply()])
        self.assertEqual(code, 0)
        rows = {r["name"]: r for r in self.style_json()["printed_text"]}
        self.assertEqual(rows["KwIn"]["kind"], "keyword")
        self.assertTrue(all("kind" not in r for n, r in rows.items() if not n.startswith("Kw") and n != "Return"))
        self.assertEqual(S.keyword_rows()["KwRet"], "give back")
        code, fake, _out = self.run_stage([])           # a second run reuses the stored rows and re-verifies them
        self.assertEqual(fake.calls, [])
        self.assertEqual([d for d in self.style_json()["dropped"] if d["kind"] == "print"], [])
        self.assertEqual({r["name"]: r["kind"] for r in self.style_json()["printed_text"] if r.get("kind")}["KwIn"], "keyword")

    def test_the_payload_names_the_keywords(self):
        p = self.paper()
        payload = DS.build_payload(self.flat, self.dir / "01_sources" / "files", {}, set(), p, DS.candidate_keys(p))
        self.assertIn("KwIn", payload)
        self.assertIn("[algorithm keyword]", payload)
        self.assertIn("English default: 'Input'", payload)


class CustomFloatCandidates(Fixture):
    flat = (r"\documentclass{article}\usepackage{float}\newfloat{suppfigure}{tbp}{lsf}\floatname{suppfigure}{Supplementary Figure}"
            "\n\\renewcommand{\\suppfigurename}{Fig. S}\n\\begin{document}\\begin{suppfigure}\\caption{a}\\end{suppfigure}"
            "\n\\begin{thebibliography}{9}\\bibitem{a} A.\\end{thebibliography}\\end{document}\n")
    pdf = "Fig. S1: a\n"

    def test_the_float_environment_is_a_candidate(self):
        with mock.patch("src.digest_forms.registered_float_envs", lambda: {"suppfigure": {"label": "Supplementary Figure"}}):
            p = self.paper()
        c = p.prints["suppfigurename"]
        self.assertEqual((c.kind, c.env, c.default), ("float_name", "suppfigure", "Supplementary Figure"))
        self.assertEqual((c.measured.status, c.measured.value), ("source", "Fig. S"))


ALGPSEUDO = r"""\documentclass{article}
\usepackage{algpseudocode}
\algrenewcommand\algorithmicrequire{\textbf{Eingabe:}}
\algrenewcommand\algorithmicend{\textbf{Ende}}
\algrenewcommand\algorithmicreturn{\textbf{zur\"uck}}
\begin{document}
\begin{algorithmic}
\Require x
\For{i}\State a\EndFor
\Return x
\end{algorithmic}
\begin{thebibliography}{9}\bibitem{a} A.\end{thebibliography}
\end{document}
"""


class AlgpseudocodeComposed(PrintsOnly):
    flat = ALGPSEUDO
    pdf = "Eingabe: x\nfor i do\nEnde for\nzurück x\n"

    def test_composed_names_are_measured_from_their_parts(self):
        m = self.paper().prints["algorithmicendfor"].measured
        self.assertEqual((m.status, m.value), ("source", "Ende for"))
        self.assertEqual(self.paper().prints["algorithmicreturn"].measured.value, "zurück")   # \" decoded

    def test_a_row_equal_to_the_composition_is_accepted(self):
        rows = [P(n, {"algorithmicendfor": "Ende for", "algorithmicend": "Ende", "algorithmicrequire": "Eingabe:",
                      "algorithmicreturn": "zurück"}.get(n) or S.static_word(n) or S.STATIC_PRINTED.get(n)) for n in sorted(self.paper().prints)]
        self.assertEqual(self.say(prints=rows), "")

    def test_a_row_against_the_composition_is_refused(self):
        rows = [P(n, {"algorithmicendfor": "end for", "algorithmicend": "Ende", "algorithmicrequire": "Eingabe:",
                      "algorithmicreturn": "zurück"}.get(n) or S.static_word(n) or S.STATIC_PRINTED.get(n)) for n in sorted(self.paper().prints)]
        self.assertIn("makes it print 'Ende for'", self.say(prints=rows))

    def test_the_composition_helper(self):
        self.assertEqual(S.ALG_COMPOSED["algorithmicendif"], ("algorithmicend", "algorithmicif"))
        self.assertEqual(S.static_word("algorithmicendif"), "end if")
        self.assertEqual(S.static_word("algorithmicelsif"), "else if")


class ProofLabel(unittest.TestCase):
    def setUp(self):
        S.clear()

    def tearDown(self):
        S.clear()

    def test_proof_name_registry(self):
        self.assertEqual(S.proof_name(), "Proof")
        S.set_rows(None, [], [{"name": "proofname", "text": "Beweis"}])
        self.assertEqual(S.proof_name(), "Beweis")

    def check(self, xml):
        return integrity.check_style_words(etree.fromstring(xml))

    XML = ("<article><body><statement content-type='proof'><label>{}</label><p>Klar.</p></statement></body></article>")

    def test_style_words_catches_the_english_proof(self):
        S.set_rows(None, [], [{"name": "proofname", "text": "Beweis"}])
        res = self.check(self.XML.format("Proof"))
        self.assertFalse(res["ok"])
        self.assertIn("proofname", res["detail"])
        self.assertTrue(self.check(self.XML.format("Beweis"))["ok"])

    def test_no_row_asks_nothing(self):
        self.assertTrue(self.check(self.XML.format("Proof"))["ok"])

    def test_walker_uses_the_printed_name(self):
        from src.jats_walk import Context, WalkResult, Walker  # noqa: PLC0415
        S.set_rows(None, [], [{"name": "proofname", "text": "Beweis"}])
        w = Walker(Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={}), WalkResult())
        blocks = [{"t": "Para", "c": [{"t": "Emph", "c": [{"t": "Str", "c": "Proof."}]}, {"t": "Space"}, {"t": "Str", "c": "Klar."}]}]
        out = w._statement(None, blocks)
        self.assertIn("<label>Beweis</label>", out)
        S.clear()
        w = Walker(Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={}), WalkResult())
        self.assertIn("<label>Proof</label>", w._statement(None, blocks))

    def test_an_optional_title_is_kept(self):
        from src.jats_walk import Context, WalkResult, Walker  # noqa: PLC0415
        S.set_rows(None, [], [{"name": "proofname", "text": "Beweis"}])
        w = Walker(Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={}), WalkResult())
        blocks = [{"t": "Para", "c": [{"t": "Emph", "c": [{"t": "Str", "c": "Proof"}, {"t": "Space"}, {"t": "Str", "c": "sketch."}]},
                                     {"t": "Space"}, {"t": "Str", "c": "Klar."}]}]
        self.assertIn("<label>Proof sketch</label>", w._statement(None, blocks))

    def test_the_preview_prints_the_xml_label(self):
        """pdf_prepare needs no row of its own: it appends the final dot to the label the XML carries (Beweis -> "Beweis.")."""
        from src import pdf_prepare  # noqa: PLC0415
        doc = etree.fromstring("<article><body><statement id='st1' content-type='proof'><label>Beweis</label><p>Klar.</p></statement></body></article>")
        pdf_prepare._rewrite_statements(doc)
        self.assertEqual(doc.find(".//boxed-text/p/bold").text, "Beweis.")

    def test_integrity_excuses_the_printed_proof_word(self):
        S.set_rows(None, [], [{"name": "proofname", "text": "Beweis"}])
        self.assertIn("beweis", integrity._statement_label_names(None))


class CustomFloats(unittest.TestCase):
    def setUp(self):
        S.clear()

    def tearDown(self):
        S.clear()

    def rows(self):
        return [{"name": "suppfigurename", "text": "Supplementary Figure", "kind": "float_name", "env": "suppfigure"}]

    def test_rows_are_read_by_env(self):
        S.set_rows(None, [], self.rows())
        self.assertEqual(S.float_name_rows(), {"suppfigure": "Supplementary Figure"})
        self.assertEqual(S.custom_float_words(), ["Supplementary Figure"])

    FILLER = ("Body text of the paper with enough words to be compared at all. " * 60) + "\n"
    CAP = {n: f"Results of experiment number {n} on the benchmark suite with all models" for n in range(1, 6)}

    def jats(self, *floats):
        body = "".join(f"<fig id='x{i}'><label>{l}</label><caption><p>{c}</p></caption></fig>" for i, (l, c) in enumerate(floats))
        return etree.fromstring(f"<article><body><sec>{body}</sec></body></article>")

    def compare(self, root, *lines):
        return pdf_labels.compare(self.FILLER + "\n".join(lines) + "\n" + self.FILLER, pdf_labels.xml_labels(root), pdf_labels.xml_floats(root))

    def test_pdf_labels_gets_a_type_of_its_own(self):
        root = self.jats(("Supplementary Figure 1", self.CAP[1]), ("Supplementary Figure 2", self.CAP[2]), ("Figure 1", self.CAP[3]))
        lines = [f"Supplementary Figure 1: {self.CAP[1]}", f"Supplementary Figure 2: {self.CAP[2]}", f"Figure 1: {self.CAP[3]}"]
        S.set_rows(None, [], self.rows())
        self.assertIn("x:suppfigure", pdf_labels.types())
        self.assertEqual(pdf_labels.xml_labels(root)["x:suppfigure"], ["1", "2"])
        self.assertEqual(pdf_labels.xml_labels(root)["fig"], ["1"])
        res = self.compare(root, *lines)
        self.assertTrue(res["ok"], pdf_labels.detail(res))
        self.assertEqual(res["per_type"]["x:suppfigure"]["xml"], 2)
        self.assertEqual(res["per_type"]["x:suppfigure"]["pdf_captions"], 2)
        self.assertEqual(res["per_type"]["fig"]["xml"], 1)

    def test_a_duplicated_custom_float_is_a_confirmed_mismatch(self):
        S.set_rows(None, [], self.rows())
        root = self.jats(("Supplementary Figure 1", self.CAP[1]), ("Supplementary Figure 2", self.CAP[2]),
                         ("Supplementary Figure 3", self.CAP[2]), ("Supplementary Figure 4", self.CAP[3]))
        res = self.compare(root, *[f"Supplementary Figure {n}: {self.CAP[n]}" for n in (1, 2, 3)])
        self.assertFalse(res["ok"], pdf_labels.detail(res))
        self.assertIn("Supplementary Figure 4", res["confirmed"][0])

    def test_the_custom_word_is_not_mistaken_for_the_plain_type(self):
        S.set_rows(None, [], self.rows())
        c = pdf_labels.pdf_captions("Supplementary Figure 3: x\nFigure 1: y\n")
        self.assertEqual(dict(c["x:suppfigure"]), {"3": 1})
        self.assertEqual(dict(c["fig"]), {"1": 1})

    def test_no_rows_no_change(self):
        self.assertEqual(pdf_labels.types(), pdf_labels.TYPES)

    def test_style_words_catches_the_declared_name(self):
        S.set_rows(None, [], [{"name": "suppfigurename", "text": "Fig. S", "kind": "float_name", "env": "suppfigure"}])
        xml = "<article><body><fig><label>Supplementary Figure 1</label></fig></body></article>"
        with mock.patch("src.digest_forms.registered_float_envs", lambda: {"suppfigure": {"label": "Supplementary Figure"}}):
            res = integrity.check_style_words(etree.fromstring(xml))
        self.assertFalse(res["ok"])
        self.assertIn("suppfigurename", res["detail"])


class CompoundKeywordsArePositive(unittest.TestCase):
    FLAT = r"\begin{algorithmic}\IF{a}\STATE b\ELSIF{c}\STATE d\ENDIF\FOR{i}\STATE e\ENDFOR\end{algorithmic}"

    def setUp(self):
        S.clear()

    def tearDown(self):
        S.clear()

    def xml(self, *words):
        body = "".join(f"<list-item><p><bold>{w}</bold> x</p></list-item>" for w in words)
        return etree.fromstring(f"<article><body><list list-content='algorithm'>{body}</list></body></article>")

    ROWS = [{"name": n, "text": t} for n, t in (("algorithmicif", "if"), ("algorithmicelse", "else"), ("algorithmicend", "end"),
                                                  ("algorithmicfor", "for"), ("algorithmicthen", "then"), ("algorithmicdo", "do"))] + [
        {"name": "algorithmicendif", "text": "end if"}, {"name": "algorithmicendfor", "text": "end for"},
        {"name": "algorithmicelsif", "text": "else if"}]

    def test_present_compound_keywords_pass(self):
        S.set_rows(None, [], self.ROWS)
        res = integrity.check_style_words(self.xml("if", "then", "else if", "end if", "for", "do", "end for"), self.FLAT)
        self.assertTrue(res["ok"], res["detail"])

    def test_a_missing_compound_keyword_fails(self):
        S.set_rows(None, [], self.ROWS)
        res = integrity.check_style_words(self.xml("if", "then", "else if", "for", "do"), self.FLAT)
        self.assertFalse(res["ok"])
        self.assertIn("no bold 'end if'", " ".join(res["data"]["bad"]))

    def test_a_translated_composed_keyword_must_be_there(self):
        rows = [r for r in self.ROWS if r["name"] != "algorithmicendfor"] + [{"name": "algorithmicendfor", "text": "Ende for"}]
        S.set_rows(None, [], rows)
        res = integrity.check_style_words(self.xml("if", "then", "else if", "end if", "for", "do", "end for"), self.FLAT)
        self.assertFalse(res["ok"])
        self.assertIn("Ende for", " ".join(res["data"]["bad"]))

    def test_without_the_source_the_check_stays_negative_only(self):
        S.set_rows(None, [], self.ROWS)
        self.assertTrue(integrity.check_style_words(self.xml("if"))["ok"])

    def test_a_command_with_an_unverified_part_is_not_asked(self):
        rows = [r for r in self.ROWS if r["name"] != "algorithmicendfor"]
        S.set_rows(None, [], rows)
        res = integrity.check_style_words(self.xml("if", "then", "else if", "end if", "for", "do"), self.FLAT)
        self.assertTrue(res["ok"], res["detail"])


if __name__ == "__main__":
    unittest.main()


def test_group_label_with_the_papers_float_word_is_a_label_word():
    """Found on the first paid `_lang` run: `Abbildung 1` on a <fig-group> label was an unexplained extra word (the
    verified figurename row excused a <fig> label but not a group's)."""
    from lxml import etree
    from src import integrity, style
    xml = ('<article><body><fig-group id="f1"><label>Abbildung 1</label><caption><p>c</p></caption>'
           '<fig id="f1a"><label>Abbildung 1a</label></fig></fig-group></body></article>')
    def zones():
        ex = integrity.allowlist(etree.fromstring(xml), {})
        return {e.zone for e in ex if e.reason == integrity.ExcuseReason.LABEL_WORD}
    style.set_rows(None, [], [])
    assert "label@fig-group" not in zones()                      # no verified row: the German word stays an extra
    style.set_rows(None, [], [{"name": "figurename", "text": "Abbildung", "witness": "x"}])
    try:
        assert "label@fig-group" in zones() and "label@fig" in zones()
    finally:
        style.set_rows(None, [], [])


def test_renamed_algorithmicend_still_counts_as_the_end_marker():
    """Found on the first paid `_alg2p` run: the XML prints `Ende` (the paper's \\algorithmicend), the source side has the
    `end` marker of every \\EndFor: the order check saw 2 deletions."""
    from src import integrity, style
    style.set_rows(None, [], [{"name": "algorithmicend", "text": "Ende", "witness": "x"}])
    try:
        assert integrity._algo_words(["update", "ende", "the", "generator"]) == ["update", "end", "the", "generator"]
    finally:
        style.set_rows(None, [], [])
    assert integrity._algo_words(["update", "ende"]) == ["update", "ende"]   # without the verified row nothing changes
