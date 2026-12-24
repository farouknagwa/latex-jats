"""Custom float environments from the digest (\\DeclareFloatingEnvironment, \\newfloat, \\DeclareCaptionType):
own counter, own printed name, never the figure / table counter (float_counters, links, integrity, fidelity)."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import links  # noqa: E402
from src import digest_forms, integrity  # noqa: E402
from src import style as S  # noqa: E402
from src.float_counters import source_counters  # noqa: E402

SUPP = {"suppfigure": {"label": "Supplementary Figure", "counter": "suppfigure", "within": "",
                       "form": "DeclareFloatingEnvironment", "label_from": "name option"}}
SRC = (r"\begin{document}"
       r"\begin{figure}\caption{First regular figure caption words}\end{figure}"
       r"\begin{suppfigure}\caption{Supplementary probe figure}\end{suppfigure}"
       r"\begin{figure}\caption{Second regular figure caption words}\end{figure}"
       r"\begin{suppfigure*}\caption{Another supplementary probe figure}\end{suppfigure*}"
       r"\end{document}")


class SourceCounters(unittest.TestCase):
    def test_custom_env_has_its_own_counter(self):
        c = source_counters(SRC, SUPP)
        self.assertEqual(c.figure_numbers, ["1", "2"])            # regular figures only
        self.assertEqual(c.figure_steps, 2)
        self.assertEqual(c.custom_numbers, {"suppfigure": ["1", "2"]})
        self.assertEqual([(x.kind, x.env) for x in c.captions],
                         [("figure", ""), ("custom", "suppfigure"), ("figure", ""), ("custom", "suppfigure")])

    def test_without_the_digest_nothing_is_custom(self):
        c = source_counters(SRC)
        self.assertEqual(c.figure_numbers, ["1", "2"])
        self.assertEqual(c.custom_numbers, {})
        self.assertTrue(all(x.kind != "custom" for x in c.captions))

    def test_captionof_a_custom_type_and_shared_counter(self):
        custom = {"a": {"label": "Box", "counter": "box", "within": ""}, "b": {"label": "Box", "counter": "box", "within": ""}}
        c = source_counters(r"\begin{document}\begin{a}\caption{x}\end{a}\captionof{box}{Third one here}\begin{b}\caption{y}\end{b}", custom)
        # the one counter runs through a, \\captionof{box} (filed under b, the last env naming it) and b
        self.assertEqual(c.custom_numbers, {"a": ["1"], "b": ["2", "3"]})

    def test_a_counter_reset_by_another_counter_is_not_numbered(self):
        custom = {"scheme": {"label": "Scheme", "counter": "scheme", "within": "section"}}
        c = source_counters(r"\begin{document}\begin{scheme}\caption{Reaction one}\end{scheme}", custom)
        self.assertEqual(c.custom_numbers, {})
        self.assertEqual(c.custom_unsure, {"scheme"})

    def test_caption_star_and_other_floats_inside_do_not_step(self):
        c = source_counters(r"\begin{document}\begin{suppfigure}\caption*{Unnumbered words here}\end{suppfigure}", SUPP)
        self.assertEqual(c.custom_numbers, {})


def article(body: str):
    return etree.fromstring(f"<article><body>{body}</body></article>")


class SplitCustomFloats(unittest.TestCase):
    def test_custom_float_leaves_the_figure_list_and_keeps_its_number(self):
        root = article("<fig id='f1'><caption><p>First regular figure caption words</p></caption></fig>"
                       "<fig id='raw-s1'><caption><p>Supplementary probe figure</p></caption></fig>"
                       "<fig id='f2'><caption><p>Second regular figure caption words</p></caption></fig>")
        figs = list(root.iter("fig"))
        c = source_counters(SRC, SUPP)
        rest, tables, found = links.split_custom_floats(figs, [], c, SUPP)
        self.assertEqual([f.get("id") for f in rest], ["f1", "f2"])
        self.assertEqual(found, {"raw-s1": {"env": "suppfigure", "label": "Supplementary Figure", "number": "1", "tag": "fig"}})
        fig_items, _, report = links.counted_floats(rest, tables, c)
        self.assertEqual([f.get("id") for f in fig_items], ["f1", "f2"])

    def test_no_custom_envs_changes_nothing(self):
        root = article("<fig id='f1'><caption><p>Supplementary probe figure</p></caption></fig>")
        figs = list(root.iter("fig"))
        self.assertEqual(links.split_custom_floats(figs, [], source_counters(SRC), {}), (figs, [], {}))

    def test_label_before_mention(self):
        by_label = {"supplementary figure": {"1": "raw-s1"}}
        text = "see Supplementary Figure 1 and Figure 1"
        self.assertEqual(links.custom_label_before(text, text.index("Figure 1"), "Figure", by_label), {"1": "raw-s1"})
        self.assertIsNone(links.custom_label_before(text, text.rindex("Figure 1"), "Figure", by_label))


class Registry(unittest.TestCase):
    def tearDown(self):
        digest_forms.set_registered_float_envs({})

    def test_integrity_sees_registered_envs(self):
        self.assertIsNone(integrity.float_env_re().search(r"\begin{suppfigure}"))
        self.assertIsNone(integrity.custom_float_label_re())
        digest_forms.set_registered_float_envs(SUPP)
        self.assertEqual(integrity.float_env_re().search(r"\begin{suppfigure*}").group(1), "suppfigure*")
        self.assertTrue(integrity.float_env_re().search(r"\begin{figure}"))
        self.assertTrue(integrity.custom_float_label_re().match("Supplementary Figure 12"))
        self.assertFalse(integrity.custom_float_label_re().match("Supplementary Figure and more words"))
        units = integrity._source_float_units(r"\begin{suppfigure}\caption{Supplementary probe figure}\label{sf}\end{suppfigure}")
        self.assertEqual([(u["kind"], u["labels"]) for u in units], [("suppfigure", ["sf"])])

    def test_label_words_are_excused_only_for_a_declared_name(self):
        from src.integrity import LABEL_WORD_RE
        self.assertIsNone(LABEL_WORD_RE.match("Supplementary Figure 1"))
        digest_forms.set_registered_float_envs(SUPP)
        self.assertIsNotNone(integrity.custom_float_label_re().match("Supplementary Figure 1"))


class LinksMain(unittest.TestCase):
    """links.main: the custom float gets '<printed name> N' as label and in-text xref, the figure counter skips it."""

    def run_links(self, flat, body, digest):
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
                mock.patch.object(sys, "argv", ["links.py", "p", "--no-model"]):
            self.assertEqual(links.main(), 0)
        return (tmp / "links" / "body.xml").read_text(encoding="utf-8"), json.loads((tmp / "links" / "links.json").read_text())

    def test_label_xref_and_figure_counter(self):
        digest = {"other_definitions": [{"names": ["suppfigure"], "what": "environment", "form": "DeclareFloatingEnvironment",
                                         "file": "main_flat.tex",
                                         "source": "\\DeclareFloatingEnvironment[name={Supplementary Figure}]{suppfigure}"}]}
        flat = ("\\begin{document}\\begin{figure}\\caption{First regular figure caption words}\\end{figure}"
                "\\begin{suppfigure}\\caption{Supplementary probe figure}\\end{suppfigure}"
                "\\begin{figure}\\caption{Second regular figure caption words}\\end{figure}\\end{document}")
        body = ("<fig id='f1'><caption><p>First regular figure caption words</p></caption></fig>"
                "<fig id='sf'><caption><p>Supplementary probe figure</p></caption></fig>"
                "<fig id='f2'><caption><p>Second regular figure caption words</p></caption></fig>"
                "<p>As in Supplementary Figure <xref ref-type='fig' rid='sf'>?</xref>, Supplementary Figure 1 and Figure 2.</p>")
        xml, data = self.run_links(flat, body, digest)
        self.assertEqual(data["figure_numbers"], {"f1": "1", "f2": "2"})
        self.assertEqual(data["custom_floats"]["sf"]["number"], "1")
        self.assertIn("<label>Supplementary Figure 1</label>", xml.replace("\n", "").replace("  ", ""))
        self.assertIn("<label>Figure 2</label>", xml.replace("\n", "").replace("  ", ""))
        self.assertIn('<xref ref-type="fig" rid="sf">1</xref>, Supplementary Figure <xref ref-type="fig" rid="sf">1</xref>'
                      ' and Figure <xref ref-type="fig" rid="f2">2</xref>', xml)

    def test_label_xref_and_typed_mention_use_the_printed_name(self):
        S.set_rows(None, [], NAME_ROW)
        self.addCleanup(S.clear)
        digest = {"other_definitions": [{"names": ["suppfigure"], "what": "environment", "form": "DeclareFloatingEnvironment",
                                         "file": "main_flat.tex", "source": "\\DeclareFloatingEnvironment{suppfigure}"}]}
        flat = ("\\begin{document}\\begin{figure}\\caption{First regular figure caption words}\\end{figure}"
                "\\begin{suppfigure}\\caption{Supplementary probe figure}\\end{suppfigure}\\end{document}")
        body = ("<fig id='f1'><caption><p>First regular figure caption words</p></caption></fig>"
                "<fig id='sf'><caption><p>Supplementary probe figure</p></caption></fig>"
                "<p>As in Supplementary Figure 1 and Figure 1.</p>")
        xml, data = self.run_links(flat, body, digest)
        flatxml = xml.replace("\n", "").replace("  ", "")
        self.assertEqual(data["custom_floats"]["sf"]["label"], "Supplementary Figure")
        self.assertIn("<label>Supplementary Figure 1</label>", flatxml)
        self.assertIn('Supplementary Figure <xref ref-type="fig" rid="sf">1</xref> and Figure <xref ref-type="fig" rid="f1">1</xref>', xml)


# r3-1: the label word of a custom float is the verified `<env>name` style row, the registered float env's label the fallback
NAMELESS = {"suppfigure": {"label": "Suppfigure", "counter": "suppfigure", "within": "",
                           "form": "DeclareFloatingEnvironment", "label_from": "default"}}
NAME_ROW = [{"name": "suppfigurename", "text": "Supplementary Figure", "kind": "float_name", "env": "suppfigure"}]


class LabelWordFromStyleRows(unittest.TestCase):
    def setUp(self):
        S.clear()

    def tearDown(self):
        S.clear()

    def split(self, custom):
        root = article("<fig id='f1'><caption><p>First regular figure caption words</p></caption></fig>"
                       "<fig id='raw-s1'><caption><p>Supplementary probe figure</p></caption></fig>")
        return links.split_custom_floats(list(root.iter("fig")), [], source_counters(SRC, custom), custom)[2]

    def test_the_style_row_names_the_label_when_the_registered_label_is_the_capitalised_env_name(self):
        S.set_rows(None, [], NAME_ROW)
        self.assertEqual(self.split(NAMELESS)["raw-s1"]["label"], "Supplementary Figure")

    def test_the_style_row_wins_over_a_declared_name_that_the_paper_does_not_print(self):
        S.set_rows(None, [], [{**NAME_ROW[0], "text": "Abb. S"}])
        self.assertEqual(self.split(SUPP)["raw-s1"]["label"], "Abb. S")

    def test_without_a_row_the_registered_label_stays(self):
        self.assertEqual(self.split(NAMELESS)["raw-s1"]["label"], "Suppfigure")
        self.assertEqual(self.split(SUPP)["raw-s1"]["label"], "Supplementary Figure")

    def test_a_row_of_another_environment_does_not_rename_this_one(self):
        S.set_rows(None, [], [{**NAME_ROW[0], "name": "othername", "env": "otherfig"}])
        self.assertEqual(self.split(NAMELESS)["raw-s1"]["label"], "Suppfigure")


if __name__ == "__main__":
    unittest.main()
