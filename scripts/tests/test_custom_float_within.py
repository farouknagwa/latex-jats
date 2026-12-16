"""Custom float environments, three gaps (digest `other_definitions`: \\DeclareFloatingEnvironment, \\newfloat,
\\DeclareCaptionType):

  1. `within=section` (or a verified counter row) numbers the float "2.1" like the phase-4 plans do for figure / table;
  2. a hand-typed "Supplementary Fig. 2.1" / "Suppl. Fig. 4.1" is linked to that float, the name's words in full or as
     the period-ended abbreviation the declared words give; a number no float has is never linked, and never becomes
     Figure N;
  3. a float whose caption is too short for the word match ("Overview.") is matched by its place, so the source's custom
     captions and links.json's custom floats agree (fidelity `figures`: custom_ok).

All offline: hand-written XML, counters rows through the module's own registry."""
import io
import json
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import links  # noqa: E402
from src import counters as C  # noqa: E402
from src import digest_forms  # noqa: E402
from src.float_counters import align_custom_captions, custom_float_plan, source_counters  # noqa: E402

DECL = r"\DeclareFloatingEnvironment[within=section,name={Supplementary Figure}]{suppfigure}"
WITHIN = {"suppfigure": {"label": "Supplementary Figure", "counter": "suppfigure", "within": "section",
                         "form": "DeclareFloatingEnvironment", "label_from": "name option"}}
PLAIN = {"suppfigure": {**WITHIN["suppfigure"], "within": ""}}
FLAT = (r"\begin{document}\section{One}\begin{figure}\caption{First regular figure caption words}\end{figure}"
        r"\begin{suppfigure}\caption{Overview.}\end{suppfigure}"
        r"\section{Two}\begin{suppfigure}\caption{Second supplementary probe figure}\end{suppfigure}"
        r"\begin{figure}\caption{Second regular figure caption words}\end{figure}\end{document}")
XML = ("<sec id='s1'><label>1</label>"
       "<fig id='f1'><caption><p>First regular figure caption words</p></caption></fig>"
       "<fig id='sf1'><caption><p>Overview.</p></caption></fig></sec>"
       "<sec id='s2'><label>2</label>"
       "<fig id='sf2'><caption><p>Second supplementary probe figure</p></caption></fig>"
       "<fig id='f2'><caption><p>Second regular figure caption words</p></caption></fig></sec>")


def article(body: str):
    return etree.fromstring(f"<article><body>{body}</body></article>")


def split(flat, xml, custom, top=None, report=None):
    root = article(xml)
    figs, tabs = list(root.iter("fig")), list(root.iter("table-wrap"))
    sc = source_counters(flat, custom)
    return links.split_custom_floats(figs, tabs, sc, custom, flat, top, report), sc


class Cleared(unittest.TestCase):
    def setUp(self):
        C.clear()
        C._LOGGED.clear()

    def tearDown(self):
        C.clear()


class Plan(Cleared):
    def test_static_reading_of_the_declared_within(self):
        self.assertEqual(custom_float_plan("suppfigure", ""), "arabic")
        self.assertEqual(custom_float_plan("suppfigure", "section"), ("section", "thesection", True))
        self.assertEqual(custom_float_plan("suppfigure", "chapter"), ("chapter", "thechapter", True))
        self.assertEqual(custom_float_plan("suppfigure", "subsection"), "unknown")   # not read: the links model decides

    def test_a_verified_row_adds_what_the_declaration_does_not_show(self):
        # \numberwithin{suppfigure}{section} in the source: the declaration has no within=, the row has the reset
        C.set_rows([{"counter": "suppfigure", "region": "body", "format": r"\thesection.\arabic{suppfigure}",
                     "reset_by": ["section"]}], [])
        self.assertEqual(custom_float_plan("suppfigure", ""), ("section", "thesection", True))

    def test_a_row_that_disagrees_wins_and_is_logged(self):
        C.set_rows([{"counter": "suppfigure", "region": "body", "format": r"S.\arabic{suppfigure}", "reset_by": []}], [])
        buf = io.StringIO()
        with mock.patch("sys.stderr", buf), redirect_stdout(buf):
            self.assertEqual(custom_float_plan("suppfigure", "section"), ("prefix", "S"))
        self.assertIn("counters: suppfigure numbers model=", buf.getvalue())

    def test_an_unreadable_row_defers(self):
        C.set_rows([{"counter": "suppfigure", "region": "body", "format": r"\arabic{suppfigure}", "reset_by": ["part"]}], [])
        self.assertEqual(custom_float_plan("suppfigure", "section"), "unknown")

    def test_body_and_appendix_printing_differently_defers(self):
        C.set_rows([{"counter": "suppfigure", "region": "body", "format": r"\arabic{suppfigure}", "reset_by": []},
                    {"counter": "suppfigure", "region": "appendix", "format": r"A\arabic{suppfigure}", "reset_by": []}], [])
        self.assertEqual(custom_float_plan("suppfigure", ""), "unknown")


class WithinNumbers(Cleared):
    def test_section_reset_numbers_follow_the_heading_labels(self):
        (rest, _t, found), _sc = split(FLAT, XML, WITHIN)
        self.assertEqual({k: v["number"] for k, v in found.items()}, {"sf1": "1.1", "sf2": "2.1"})
        self.assertEqual([f.get("id") for f in rest], ["f1", "f2"])

    def test_two_floats_in_one_section_count_up_and_a_new_section_restarts(self):
        xml = ("<sec id='s1'><label>1</label><fig id='a'><caption><p>First supplementary probe one</p></caption></fig>"
               "<fig id='b'><caption><p>Second supplementary probe two</p></caption></fig></sec>"
               "<sec id='s2'><label>2</label><fig id='c'><caption><p>Third supplementary probe three</p></caption></fig></sec>")
        flat = (r"\begin{document}\begin{suppfigure}\caption{First supplementary probe one}\end{suppfigure}"
                r"\begin{suppfigure}\caption{Second supplementary probe two}\end{suppfigure}"
                r"\begin{suppfigure}\caption{Third supplementary probe three}\end{suppfigure}")
        (_r, _t, found), _ = split(flat, xml, WITHIN)
        self.assertEqual({k: v["number"] for k, v in found.items()}, {"a": "1.1", "b": "1.2", "c": "2.1"})

    def test_appendix_label_is_the_prefix(self):
        xml = "<app id='a1'><label>A</label><fig id='a'><caption><p>First supplementary probe one</p></caption></fig></app>"
        flat = r"\begin{document}\appendix\section{X}\begin{suppfigure}\caption{First supplementary probe one}\end{suppfigure}"
        (_r, _t, found), _ = split(flat, xml, WITHIN)
        self.assertEqual(found["a"]["number"], "A.1")

    def test_a_float_outside_any_numbered_section_gets_no_number(self):
        xml = "<fig id='a'><caption><p>First supplementary probe one</p></caption></fig>"
        flat = r"\begin{document}\begin{suppfigure}\caption{First supplementary probe one}\end{suppfigure}"
        (_r, _t, found), _ = split(flat, xml, WITHIN)
        self.assertEqual(found["a"]["number"], "")

    def test_xml_and_source_counts_must_agree(self):
        xml = XML.replace("<fig id='sf1'><caption><p>Overview.</p></caption></fig>", "")
        report: dict = {}
        (_r, _t, found), _ = split(FLAT, xml, WITHIN, report=report)
        self.assertEqual(found["sf2"]["number"], "")           # one of two source captions has no XML float: no guess
        self.assertIn("not numbered", report["suppfigure"])

    def test_a_setcounter_on_the_counter_is_not_numbered(self):
        flat = FLAT.replace(r"\section{Two}", r"\section{Two}\setcounter{suppfigure}{4}")
        (_r, _t, found), _ = split(flat, XML, WITHIN)
        self.assertEqual({v["number"] for v in found.values()}, {""})

    def test_chapter_plan_needs_a_chapter_paper(self):
        flat = FLAT
        custom = {"suppfigure": {**WITHIN["suppfigure"], "within": "chapter"}}
        (_r, _t, found), _ = split(flat, XML, custom, top="section")
        self.assertEqual({v["number"] for v in found.values()}, {""})
        (_r, _t, found), _ = split(flat, XML, custom, top="chapter")
        self.assertEqual({k: v["number"] for k, v in found.items()}, {"sf1": "1.1", "sf2": "2.1"})

    def test_section_plan_in_a_chapter_paper_is_not_applied(self):
        (_r, _t, found), _ = split(FLAT, XML, WITHIN, top="chapter")
        self.assertEqual({v["number"] for v in found.values()}, {""})

    def test_a_verified_prefix_row_uses_the_source_counter(self):
        C.set_rows([{"counter": "suppfigure", "region": "body", "format": r"S.\arabic{suppfigure}", "reset_by": []}], [])
        (_r, _t, found), _ = split(FLAT, XML, PLAIN)
        self.assertEqual({k: v["number"] for k, v in found.items()}, {"sf1": "S.1", "sf2": "S.2"})

    def test_plain_counter_is_unchanged(self):
        (_r, _t, found), _ = split(FLAT, XML, PLAIN)
        self.assertEqual({k: v["number"] for k, v in found.items()}, {"sf1": "1", "sf2": "2"})


class ShortCaptions(Cleared):
    def test_a_one_word_caption_is_matched_by_its_place(self):
        (rest, _t, found), sc = split(FLAT, XML, WITHIN)
        self.assertEqual(sorted(found), ["sf1", "sf2"])
        self.assertEqual(found["sf1"]["matched_by"], "position")
        self.assertNotIn("matched_by", found["sf2"])                           # long caption: matched by words
        self.assertEqual(sum(1 for c in sc.captions if c.kind == "custom"), len(found))   # what fidelity compares
        self.assertEqual([f.get("id") for f in rest], ["f1", "f2"])           # it no longer takes a figure number

    def test_an_empty_caption_is_matched_by_its_place_too(self):
        flat = FLAT.replace("Overview.", "")
        xml = XML.replace("<p>Overview.</p>", "<p/>")
        (_r, _t, found), _ = split(flat, xml, WITHIN)
        self.assertEqual(sorted(found), ["sf1", "sf2"])

    def test_counts_that_differ_match_by_words_only(self):
        xml = XML + "<fig id='extra'><caption><p>An extra figure the source lacks</p></caption></fig>"
        (_r, _t, found), _ = split(FLAT, xml, WITHIN)
        self.assertEqual(sorted(found), ["sf2"])            # no positional guess: the short one stays unmatched, fidelity says so

    def test_a_long_caption_that_disagrees_with_its_place_stops_the_alignment(self):
        root = article(XML)
        sc = source_counters(FLAT.replace("Second supplementary probe figure", "Something else entirely here"), WITHIN)
        floats = [(f.get("id"), "".join(f.find("caption").itertext())) for f in root.iter("fig")]
        self.assertEqual(align_custom_captions(sc, floats), {})
        sc = source_counters(FLAT, WITHIN)
        self.assertEqual(sorted(align_custom_captions(sc, floats)), ["sf1", "sf2"])

    def test_tables_in_own_environments_align_too(self):
        custom = {"scheme": {"label": "Scheme", "counter": "scheme", "within": "", "form": "newfloat", "label_from": "default"}}
        flat = (r"\begin{document}\begin{scheme}\caption{Go.}\end{scheme}"
                r"\begin{table}\caption{Regular table caption words}\end{table}")
        xml = ("<table-wrap id='t0'><caption><p>Go.</p></caption></table-wrap>"
               "<table-wrap id='t1'><caption><p>Regular table caption words</p></caption></table-wrap>")
        root = article(xml)
        sc = source_counters(flat, custom)
        _f, tabs, found = links.split_custom_floats([], list(root.iter("table-wrap")), sc, custom, flat)
        self.assertEqual({k: (v["number"], v["tag"]) for k, v in found.items()}, {"t0": ("1", "table-wrap")})
        self.assertEqual([t.get("id") for t in tabs], ["t1"])


class Words(unittest.TestCase):
    def test_abbreviations_come_from_the_declared_word(self):
        a = links._abbreviates
        self.assertTrue(a("Supplementary", "Supplementary"))
        self.assertTrue(a("Suppl.", "Supplementary"))
        self.assertTrue(a("Supp.", "Supplementary"))
        self.assertTrue(a("Fig.", "Figure", plural=True))
        self.assertTrue(a("Figs.", "Figure", plural=True))
        self.assertTrue(a("Figures", "Figure", plural=True))
        self.assertTrue(a("(Suppl.", "Supplementary"))
        self.assertFalse(a("Suppl", "Supplementary"))        # no period: not an abbreviation
        self.assertFalse(a("Su.", "Supplementary"))          # under 3 letters
        self.assertFalse(a("Sup.", "Figure"))
        self.assertFalse(a("Figs.", "Figure"))               # a plural only for the name's last word
        self.assertFalse(a("Supplementary.", "Supplement"))


BY_LABEL = {"supplementary figure": {"2.1": "sf1", "4.1": "sf2"}}


class Mentions(unittest.TestCase):
    def hits(self, text, by=BY_LABEL):
        return [(text[s:e], [n for _a, _b, n in nums]) for s, e, _own, nums in links.custom_mentions(text, by)]

    def test_forms_of_the_declared_name(self):
        for text in ("see Supplementary Fig. 2.1 here", "see Suppl. Fig. 2.1 here", "see Supp. Fig. 2.1 here",
                     "see Supplementary Figure 2.1 here", "see (Supplementary Fig. 2.1)", "see supplementary figure 2.1 now"):
            with self.subTest(text=text):
                self.assertEqual([n for _s, n in self.hits(text)], [["2.1"]])

    def test_a_list_of_numbers(self):
        self.assertEqual(self.hits("Supplementary Figures 2.1 and 4.1."), [("Supplementary Figures 2.1 and 4.1", ["2.1", "4.1"])])
        self.assertEqual(self.hits("Suppl. Figs. 2.1, 4.1 hold"), [("Suppl. Figs. 2.1, 4.1", ["2.1", "4.1"])])

    def test_only_numbers_a_float_has_are_returned_but_the_mention_is_claimed(self):
        # "Suppl. Fig. 2" is claimed (so the built-in scan never turns it into Figure 2) and links nothing
        self.assertEqual(self.hits("and Suppl. Fig. 2 or Supplementary Fig. 1"), [("Suppl. Fig. 2", []), ("Supplementary Fig. 1", [])])
        self.assertEqual(self.hits("Supplementary Figures 2.1 and 9"), [("Supplementary Figures 2.1 and 9", ["2.1"])])

    def test_not_a_mention(self):
        self.assertEqual(self.hits("Fig. 2.1 shows"), [])                        # the name's first word is missing
        self.assertEqual(self.hits("the supplement Fig. 2.1"), [])               # not an abbreviation of Supplementary
        self.assertEqual(self.hits("Supplementary Material Fig. 2.1"), [])
        self.assertEqual(self.hits("Supplementary Fig. S2.1"), [("Supplementary Fig. S2.1", [])])

    def test_a_label_named_like_a_built_in_float_is_never_linked_by_name(self):
        self.assertEqual(self.hits("Figure 1 and Fig. 1", {"figure": {"1": "x"}}), [])

    def test_a_single_word_name(self):
        self.assertEqual(self.hits("Scheme 3 and Sch. 3", {"scheme": {"3": "s3"}}), [("Scheme 3", ["3"]), ("Sch. 3", ["3"])])

    def test_custom_label_before_takes_abbreviations(self):
        t = "see Suppl. Fig. 2.1"
        self.assertEqual(links.custom_label_before(t, t.index("Fig."), "Fig.", BY_LABEL), {"2.1": "sf1", "4.1": "sf2"})
        t = "see Fig. 2.1"
        self.assertIsNone(links.custom_label_before(t, t.index("Fig."), "Fig.", BY_LABEL))


class LinksMain(unittest.TestCase):
    """links.main on the simfloat shape: label, xref targets, no Figure-N link for a Suppl. Fig. N."""

    def run_links(self, flat, body, digest, rows=None):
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
        with mock.patch.object(links, "stage_dir", stage), \
                mock.patch.object(digest_forms, "register_for_paper", lambda pid: digest), \
                mock.patch.object(sys, "argv", ["links.py", "p", "--no-model"]), redirect_stdout(io.StringIO()):
            self.assertEqual(links.main(), 0)
        return (tmp / "links" / "body.xml").read_text(encoding="utf-8"), json.loads((tmp / "links" / "links.json").read_text())

    def test_within_numbers_short_caption_and_typed_mentions(self):
        digest = {"other_definitions": [{"names": ["suppfigure"], "what": "environment", "form": "DeclareFloatingEnvironment",
                                         "file": "main_flat.tex", "source": DECL}]}
        flat = ("\\begin{document}\\section{One}\\begin{figure}\\caption{First regular figure caption words}\\end{figure}"
                "\\begin{suppfigure}\\caption{Overview.}\\end{suppfigure}"
                "\\section{Two}\\begin{figure}\\caption{Second regular figure caption words}\\end{figure}"
                "\\begin{suppfigure}\\caption{Second supplementary probe figure}\\end{suppfigure}\\end{document}")
        body = ("<sec id='s1'><label>1</label>"
                "<fig id='f1'><caption><p>First regular figure caption words</p></caption></fig>"
                "<fig id='sf1'><caption><p>Overview.</p></caption></fig>"
                "<p>Typed: Supplementary Fig. 2.1 and Suppl. Fig. 1.1 and Supplementary Figures 1.1 and 2.1,"
                " not Suppl. Fig. 2 nor Suppl. Fig. 9; regular Fig. 2 and Figure 1.</p></sec>"
                "<sec id='s2'><label>2</label>"
                "<fig id='f2'><caption><p>Second regular figure caption words</p></caption></fig>"
                "<fig id='sf2'><caption><p>Second supplementary probe figure</p></caption></fig></sec>")
        xml, data = self.run_links(flat, body, digest)
        flat_xml = xml.replace("\n", "").replace("  ", "")
        self.assertEqual(data["figure_numbers"], {"f1": "1", "f2": "2"})
        self.assertEqual({k: v["number"] for k, v in data["custom_floats"].items()}, {"sf1": "1.1", "sf2": "2.1"})
        self.assertEqual(data["float_numbering"]["source_custom_captions"], len(data["custom_floats"]))
        self.assertIn("<label>Supplementary Figure 1.1</label>", flat_xml)
        self.assertIn("<label>Supplementary Figure 2.1</label>", flat_xml)
        self.assertIn("<label>Figure 2</label>", flat_xml)
        self.assertIn('Supplementary Fig. <xref ref-type="fig" rid="sf2">2.1</xref> and Suppl. Fig. '
                      '<xref ref-type="fig" rid="sf1">1.1</xref> and Supplementary Figures '
                      '<xref ref-type="fig" rid="sf1">1.1</xref> and <xref ref-type="fig" rid="sf2">2.1</xref>', flat_xml)
        self.assertIn("not Suppl. Fig. 2 nor Suppl. Fig. 9; regular Fig. <xref ref-type=\"fig\" rid=\"f2\">2</xref> and Figure "
                      "<xref ref-type=\"fig\" rid=\"f1\">1</xref>.", flat_xml)

    def test_a_float_without_a_number_still_claims_its_name(self):
        digest = {"other_definitions": [{"names": ["suppfigure"], "what": "environment", "form": "DeclareFloatingEnvironment",
                                         "file": "main_flat.tex", "source": DECL}]}
        flat = ("\\begin{document}\\section{One}\\begin{figure}\\caption{First regular figure caption words}\\end{figure}"
                "\\setcounter{suppfigure}{4}\\begin{suppfigure}\\caption{Overview.}\\end{suppfigure}\\end{document}")
        body = ("<sec id='s1'><label>1</label>"
                "<fig id='f1'><caption><p>First regular figure caption words</p></caption></fig>"
                "<fig id='sf1'><caption><p>Overview.</p></caption></fig>"
                "<p>Suppl. Fig. 1 is not Fig. 1.</p></sec>")
        xml, data = self.run_links(flat, body, digest)
        self.assertEqual(data["custom_floats"]["sf1"]["number"], "")     # \\setcounter: code does not work it out
        self.assertIn("Suppl. Fig. 1 is not Fig. <xref ref-type=\"fig\" rid=\"f1\">1</xref>.", xml)

    def test_a_custom_table_mention_links_to_the_table(self):
        digest = {"other_definitions": [{"names": ["scheme"], "what": "environment", "form": "newfloat", "file": "main_flat.tex",
                                         "source": "\\newfloat{scheme}{tbp}{lop}"}]}
        flat = "\\begin{document}\\begin{scheme}\\caption{Reaction scheme caption text}\\end{scheme}\\end{document}"
        body = ("<table-wrap id='t1'><caption><p>Reaction scheme caption text</p></caption></table-wrap>"
                "<p>See Scheme 1, Scheme 2 and Table 1.</p>")
        xml, data = self.run_links(flat, body, digest)
        self.assertIn('See Scheme <xref ref-type="table" rid="t1">1</xref>, Scheme 2 and Table 1.', xml)
        self.assertIn("<label>Scheme 1</label>", xml.replace("\n", "").replace("  ", ""))


if __name__ == "__main__":
    unittest.main()
