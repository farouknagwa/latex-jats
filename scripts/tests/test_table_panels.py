r"""Panel letters of tables: `subtable` panels are a <table-wrap-group> with lettered <table-wrap> panels (2026-12-22).

pandoc has no `subtable`: it kept the panels as raw blocks (the paid model decided each) and dropped the outer
`\caption` / `\label`. Now `latexfix.table_panels` hands pandoc a figure-shaped float (`\begin{figure}[jatstable]`,
subtable -> subfigure) and `Walker._table_group` writes, as `_figure` does for figures:

  <table-wrap-group id=tab1><label>Table 1</label><caption>outer</caption>
     <table-wrap id=tab1-a><label>(a)</label><caption>..</caption><table/></table-wrap> ...

  * the letters are the caption package's, in the verified style (float_counters.subfloat_style(.., "table")); the panel
    counter restarts with every table float, and goes on across a `\ContinuedFloat` float when the continuation is read;
  * links numbers the group as ONE table (its panels take no number) and "Table 1a" for a \ref to a panel;
  * integrity: `float_units` pairs the group with its source float, `panel_markers` compares the letters with the
    source reading (also against the PDF text), and a wrong letter fails each;
  * the other readers (fidelity printed numbers, pdf_labels, preview, validate) treat the group like a fig-group.
All offline: pandoc for the walker; no model."""
from __future__ import annotations

import copy
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.tex_docker import image_name as _tex_image  # noqa: E402  (the pipeline's own image tag)
from lxml import etree  # noqa: E402

from src import counters as C  # noqa: E402
from src import facts, typeset  # noqa: E402
from src import integrity as I  # noqa: E402
from src.float_counters import subfloat_continues, subfloat_notes, subfloat_style  # noqa: E402
from src.jats_walk import Context, WalkResult, Walker  # noqa: E402
from src.latexfix import table_panels  # noqa: E402
from test_appendix_floats import parse_out, run_links  # noqa: E402

HAVE_PANDOC = bool(shutil.which("pandoc"))
PRE = r"\documentclass{article}\usepackage{caption}\usepackage{subcaption}" "\n"


def setUpModule():
    facts.clear()
    typeset.register_digest(None)


def sub(cap: str, cells: str = "a&b", label: str = "") -> str:
    return (r"\begin{subtable}{.45\linewidth}\centering\begin{tabular}{cc}" + cells + r"\end{tabular}\caption{" + cap + "}"
            + (r"\label{" + label + "}" if label else "") + "\\end{subtable}\n")


def table(panels: list[tuple], caption: str, continued: bool = False, label: str = "", star: str = "") -> str:
    return (f"\\begin{{table{star}}}[h]\n" + ("\\ContinuedFloat\n" if continued else "") + "\\centering\n"
            + "".join(sub(*p) for p in panels) + "\\caption{" + caption + "}" + (r"\label{" + label + "}" if label else "")
            + f"\n\\end{{table{star}}}\n")


# (a)(b) in the first float, (c)(d) in the continued one, then a new float (a)(b)
DOC = (PRE + "\\begin{document}\n"
       + table([("First panel words", "a&b", "tab:one"), ("Second panel words", "c&d")], "Outer table caption words", label="tab:outer")
       + table([("Third panel words", "e&f"), ("Fourth panel words", "g&h")], "Outer table caption continued", continued=True)
       + table([("Fifth panel words", "i&j"), ("Sixth panel words", "k&l")], "A second table caption words")
       + "As Table~\\ref{tab:outer} and Table~\\ref{tab:one} say.\n\\end{document}\n")


class Cleared(unittest.TestCase):
    def setUp(self):
        C.clear()
        C._LOGGED.clear()

    def tearDown(self):
        C.clear()


def walk(doc: str, *, force_continue: bool | None = None):
    """(the article body the walker writes for `doc`, the WalkResult); body.py's raw decisions are dropped."""
    from src.pandoc_ast import parse_latex

    class DropAll(dict):
        def get(self, key, default=None):
            return {"action": "drop", "value": ""}
    cont = subfloat_continues(doc, "table") if force_continue is None else force_continue
    toks: dict[str, dict] = {}

    def tok(m):   # normalize turns every \label{key} into a token the walker reads
        t = f"XJATSLABEL{len(toks) + 1:04d}X"
        toks[t] = {"kind": "LABEL", "key": m.group(1)}
        return t
    tokenised = re.sub(r"\\label\{([^{}]*)\}", tok, doc)
    ctx = Context(tokens=toks, formulas={}, ref_ids={}, image_names={}, raw_decisions=DropAll(),
                  subtab_style=subfloat_style(doc, "table"), subtab_continue=cont)
    result = WalkResult()
    xml = Walker(ctx, result).body(parse_latex(table_panels(tokenised))["blocks"])
    return etree.fromstring(f'<article xmlns:xlink="http://www.w3.org/1999/xlink"><body>{xml}</body></article>'), result


def labels(root) -> list[list[str]]:
    return [[(t.findtext("{*}label") or "") for t in g.findall("{*}table-wrap")] for g in root.iter("{*}table-wrap-group")]


class Rewrite(Cleared):
    def test_a_table_without_subtables_is_untouched(self):
        for src in (r"\begin{table}\caption{x}\begin{tabular}{c}a\end{tabular}\end{table}", "", PRE,
                    r"\begin{figure}\begin{subfigure}{1em}x\caption{y}\end{subfigure}\end{figure}"):
            self.assertEqual(table_panels(src), src)

    def test_a_table_float_with_subtables_becomes_a_figure_shaped_float_for_pandoc(self):
        out = table_panels(DOC)
        self.assertNotIn(r"\begin{subtable}", out)
        self.assertEqual(out.count(r"\begin{figure}[jatstable]"), 3)
        self.assertEqual(out.count(r"\begin{subfigure}"), 6)
        self.assertNotIn(r"\begin{table}", out)
        self.assertEqual(out.count("\\caption{Outer table caption words}"), 1)

    def test_the_star_form_and_surrounding_text_survive(self):
        doc = "before\n" + table([("P one words", "a&b"), ("P two words", "c&d")], "Wide caption words", star="*") + "after\n"
        out = table_panels(doc)
        self.assertTrue(out.startswith("before\n") and out.endswith("after\n"))
        self.assertIn(r"\begin{figure}[jatstable]", out)
        self.assertIn(r"\end{figure}", out)
        self.assertNotIn("table*", out)

    def test_a_float_without_an_outer_caption_gets_an_empty_one_for_pandoc(self):
        doc = r"\begin{table}\begin{subtable}{1em}\begin{tabular}{c}a\end{tabular}\caption{only}\end{subtable}\end{table}"
        self.assertTrue(table_panels(doc).endswith(r"\caption{}\end{figure}"))
        with_outer = r"\begin{table}\begin{subtable}{1em}\caption{only}\end{subtable}\caption{outer}\end{table}"
        self.assertEqual(table_panels(with_outer).count(r"\caption{"), 2)
        self.assertNotIn(r"\caption{}", table_panels(with_outer))

    def test_a_figure_float_that_holds_a_subfigure_is_not_a_table_group(self):
        doc = PRE + r"\begin{figure}\begin{subfigure}{1em}\includegraphics{a}\caption{c}\end{subfigure}\caption{d}\end{figure}"
        self.assertEqual(table_panels(doc), doc)


@unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
class WalkerGroups(Cleared):
    def test_each_table_float_with_subtables_is_a_group_with_lettered_panels(self):
        root, _ = walk(DOC)
        groups = root.findall(".//{*}table-wrap-group")
        self.assertEqual([g.get("id") for g in groups], ["tab1", "tab2", "tab3"])
        self.assertEqual(labels(root), [["(a)", "(b)"], ["(c)", "(d)"], ["(a)", "(b)"]])
        self.assertEqual([[t.get("id") for t in g.findall("{*}table-wrap")] for g in groups],
                         [["tab1-a", "tab1-b"], ["tab2-a", "tab2-b"], ["tab3-a", "tab3-b"]])
        self.assertEqual(groups[0].findtext("{*}caption/{*}p"), "Outer table caption words")
        self.assertEqual(groups[0].findall("{*}table-wrap")[1].findtext("{*}caption/{*}p"), "Second panel words")
        self.assertEqual(len(root.findall(".//{*}table-wrap[{*}table]")), 6)         # every panel keeps its tabular

    def test_the_cells_of_every_panel_are_kept_in_order(self):
        root, _ = walk(DOC)
        cells = ["".join(td.itertext()) for td in root.iter("{*}td")]
        self.assertEqual(cells, list("abcdefghijkl"))

    def test_the_continuation_goes_on_only_when_the_paper_reads_it(self):
        root, _ = walk(DOC, force_continue=False)
        self.assertEqual(labels(root), [["(a)", "(b)"]] * 3)
        starred = DOC.replace(r"\ContinuedFloat", r"\ContinuedFloat*", 1)
        self.assertEqual(subfloat_style(starred, "table"), "unknown")
        root, _ = walk(starred)
        self.assertEqual([l for g in labels(root) for l in g], [""] * 6)       # no letter is guessed

    def test_a_chain_of_continued_floats_and_a_restart(self):
        doc = (PRE + "\\begin{document}\n" + table([("A one words", "1&2")], "Head caption words")
               + table([("B two words", "3&4"), ("C three words", "5&6")], "Second caption words", continued=True)
               + table([("D four words", "7&8")], "Third caption words", continued=True)
               + table([("E five words", "9&0")], "Fresh caption words") + "\\end{document}\n")
        root, _ = walk(doc)
        self.assertEqual(labels(root), [["(a)"], ["(b)", "(c)"], ["(d)"], ["(a)"]])

    def test_labels_register_on_the_group_and_on_the_panel(self):
        _root, result = walk(DOC)
        ids = {k: (v["id"], v["type"]) for k, v in result.labels.items()}
        self.assertEqual(ids.get("tab:outer"), ("tab1", "table"), ids)
        self.assertEqual(ids.get("tab:one"), ("tab1-a", "table"), ids)

    def test_a_panel_without_a_tabular_is_still_a_panel(self):
        doc = (PRE + "\\begin{document}\\begin{table}\\begin{subtable}{.4\\linewidth}Only words in this panel"
               "\\caption{Words panel}\\end{subtable}\\begin{subtable}{.4\\linewidth}\\begin{tabular}{c}z\\end{tabular}"
               "\\caption{Real panel}\\end{subtable}\\caption{Mixed outer caption}\\end{table}\\end{document}")
        root, _ = walk(doc)
        self.assertEqual(labels(root), [["(a)", "(b)"]])
        self.assertEqual(len(root.findall(".//{*}table-wrap-group/{*}table-wrap")), 2)

    def test_a_plain_table_is_not_a_group(self):
        doc = PRE + r"\begin{document}\begin{table}\caption{Plain table caption}\begin{tabular}{cc}a&b\end{tabular}\end{table}\end{document}"
        root, _ = walk(doc)
        self.assertEqual(len(root.findall(".//{*}table-wrap-group")), 0)
        self.assertEqual(len(root.findall(".//{*}table-wrap")), 1)


@unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
class Links(Cleared):
    def run_links(self, doc: str, xrefs: str = ""):
        root, _ = walk(doc)
        body = "".join(etree.tostring(c, encoding="unicode") for c in root.find("{*}body"))
        body = body.replace(' xmlns:xlink="http://www.w3.org/1999/xlink"', "") + xrefs
        return run_links(doc, body, {})

    def test_the_group_is_one_numbered_table_and_its_panels_take_no_number(self):
        data, out, _back, asked = self.run_links(DOC)
        self.assertEqual(asked, [])
        # a \ContinuedFloat float is the same table: "Table 1" again (LaTeX does not step the counter)
        self.assertEqual(data["table_numbers"], {"tab1": "1", "tab2": "1", "tab3": "2"})
        self.assertEqual(sorted(data["table_numbers"]), ["tab1", "tab2", "tab3"])     # no panel id has a number
        root = parse_out(out)
        labs = {g.get("id"): g.findtext("label") for g in root.iter("table-wrap-group")}
        self.assertEqual(labs, {"tab1": "Table 1", "tab2": "Table 1", "tab3": "Table 2"})
        panel_labels = [p.findtext("label") for p in root.iterfind(".//table-wrap-group/table-wrap")]
        self.assertEqual(panel_labels, ["(a)", "(b)", "(c)", "(d)", "(a)", "(b)"])    # links leaves the panel letters alone

    def test_the_numbering_counts_a_group_once_not_once_per_panel(self):
        data, _out, _b, _a = self.run_links(DOC)
        self.assertEqual(data["float_numbering"]["source_table_steps"], 3)
        self.assertEqual(len(data["table_numbers"]), 3)

    def test_a_reference_to_a_panel_reads_table_1a(self):
        xrefs = ('<p><xref ref-type="table" rid="tab3">?</xref> <xref ref-type="table" rid="tab3-b">?</xref> '
                 '<xref ref-type="table" rid="tab1-a">Table ?</xref></p>')
        _data, out, _b, _a = self.run_links(DOC, xrefs)
        got = ["".join(x.itertext()) for x in parse_out(out).iter("xref") if x.get("rid") in ("tab3", "tab3-b", "tab1-a")]
        self.assertEqual(got, ["2", "2b", "Table 1a"])

    def test_a_group_without_an_outer_caption_takes_no_label(self):
        doc = (PRE + "\\begin{document}\\begin{table}\\begin{subtable}{.4\\linewidth}\\begin{tabular}{c}z\\end{tabular}"
               "\\caption{Only panel caption}\\end{subtable}\\end{table}\\end{document}")
        _data, out, _b, _a = self.run_links(doc)
        self.assertIsNone(parse_out(out).find(".//table-wrap-group/label"))


@unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
class Integrity(Cleared):
    def check_units(self, root, doc=DOC):
        return I.check_float_units(root, doc, cells_as_error=True)

    def test_walker_source_reader_and_links_agree_on_the_letters(self):
        root, _ = walk(DOC)
        res = self.check_units(root)
        self.assertTrue(res["ok"], res["detail"])
        res = I.check_panel_markers(root, DOC)
        self.assertTrue(res["ok"], res["detail"])
        self.assertEqual((res["data"]["groups"], res["data"]["markers"]), (3, 6))

    def test_the_source_reader_gives_the_letters_per_float(self):
        units = I._source_float_units(DOC)
        starts = I._panel_chain_starts(units, {k: subfloat_continues(DOC, k) for k in ("figure", "table")})
        styles = {"figure": "alph", "table": "alph"}
        got = [I._source_panel_labels(u["body"], u["kind"], style=styles, start=s) for u, s in zip(units, starts)]
        self.assertEqual(got, [["(a)", "(b)"], ["(c)", "(d)"], ["(a)", "(b)"]])
        self.assertEqual(I._source_panel_labels(r"\begin{tabular}{c}x\end{tabular}", "table", style=styles), [])

    def test_a_wrong_letter_fails_both_checks(self):
        root, _ = walk(DOC)

        def mutated(fn):
            r = copy.deepcopy(root)
            fn(r.findall(".//{*}table-wrap-group"))
            return r

        def lab(g, k):
            return g.findall("{*}table-wrap")[k].find("{*}label")

        cases = {
            "restart": lambda gs: (setattr(lab(gs[1], 0), "text", "(a)"), setattr(lab(gs[1], 1), "text", "(b)")),
            "swap": lambda gs: (setattr(lab(gs[0], 0), "text", "(b)"), setattr(lab(gs[0], 1), "text", "(a)")),
            "repeat": lambda gs: setattr(lab(gs[0], 1), "text", "(a)"),
            "drop": lambda gs: lab(gs[2], 1).getparent().remove(lab(gs[2], 1)),
        }
        for name, fn in cases.items():
            r = mutated(fn)
            self.assertFalse(I.check_panel_markers(r, DOC)["ok"], name)
            self.assertFalse(self.check_units(r)["ok"], name)

    def test_the_harness_mutations_apply_to_a_table_group(self):
        import test_mutations as T
        root, _ = walk(DOC)
        for name, fn in (("swap", T.m_swap_panel_markers), ("drop", T.m_drop_panel_marker), ("dup", T.m_duplicate_panel_marker)):
            hit = 0
            for seed in range(6):
                r = copy.deepcopy(root)
                if fn(r, random.Random(seed)):
                    hit += 1
                    self.assertFalse(I.check_panel_markers(r, DOC)["ok"], (name, seed))
            self.assertTrue(hit or name, name)

    def test_the_pdf_must_print_the_same_letter_before_the_panel_caption(self):
        root, _ = walk(DOC)
        pdf = "(a) First panel words (b) Second panel words\nTable 1: Outer table caption words"
        self.assertTrue(I.check_panel_markers(root, DOC, pdf_text=pdf)["ok"])
        bad = "(b) First panel words (a) Second panel words"
        odd = DOC.replace(r"\begin{document}", r"\captionsetup[sub]{labelformat=simple}\begin{document}")
        res = I.check_panel_markers(root, odd, pdf_text=bad)
        self.assertFalse(res["ok"], res["detail"])

    def test_a_caption_word_removed_from_a_panel_is_still_a_deletion(self):
        root, _ = walk(DOC)
        p = root.findall(".//{*}table-wrap-group")[0].findall("{*}table-wrap")[1].find("{*}caption/{*}p")
        p.text = "Second words"
        self.assertFalse(self.check_units(root)["ok"])

    def test_the_main_stream_holds_a_group_as_one_float(self):
        root, _ = walk(DOC)
        res = I.check_float_units(root, DOC)
        self.assertEqual(res["check"], "float_units")
        units = I._xml_float_units(root)
        self.assertEqual([u["tag"] for u in units], ["table-wrap-group"] * 3)      # panels are not units of their own


class Readers(Cleared):
    XML = ("<article><body><table-wrap-group id='tab1'><label>Table 1</label><caption><p>Outer words</p></caption>"
           "<table-wrap id='tab1-a'><label>(a)</label><caption><p>One</p></caption><table><tbody><tr><td>a</td></tr></tbody></table></table-wrap>"
           "<table-wrap id='tab1-b'><label>(b)</label><caption><p>Two</p></caption><table><tbody><tr><td>b</td></tr></tbody></table></table-wrap>"
           "</table-wrap-group></body></article>")

    def test_pdf_labels_count_the_group_as_one_table(self):
        from src import pdf_labels
        got = pdf_labels.xml_floats(etree.fromstring(self.XML))
        self.assertEqual([n for n, _ in got["table"]], ["1"])
        self.assertEqual(got["fig"], [])

    def test_xml_panel_labels_read_a_table_group(self):
        g = etree.fromstring(self.XML).find(".//table-wrap-group")
        self.assertEqual(I._xml_panel_labels(g), ["(a)", "(b)"])
        self.assertEqual([m["text"] for m in I._xml_panel_markers(g)], ["(a)", "(b)"])

    def test_validate_knows_the_group_as_a_float(self):
        import validate
        self.assertIn("table-wrap-group", validate.FLOATS)

    def test_the_preview_shows_one_nav_entry_for_the_group_and_every_panel_cell(self):
        from src.jats_html import render
        res = render(etree.fromstring(self.XML), {})
        self.assertEqual([(n["id"], n["kind"], n["label"]) for n in res.nav], [("tab1", "table", "Table 1")])
        self.assertIn('class="table-wrap table-group"', res.html)
        self.assertEqual(res.html.count('class="table-wrap"'), 2)                  # the two panels, rendered inside the group
        self.assertIn('id="tab1-a"', res.html)
        self.assertLess(res.html.index("Outer words"), res.html.index("(a)"))

    def test_the_preview_review_accepts_a_reference_to_the_group_and_to_a_panel(self):
        from src import preview_data
        self.assertIn("table-wrap-group", preview_data.EXPECT["table"])
        self.assertIn("table-wrap-group", preview_data.PREFIX["tab"])

    def test_the_pdf_preview_folds_the_group_into_one_table_wrap(self):
        from src import pdf_prepare
        root = etree.fromstring(self.XML)
        pdf_prepare._flatten_table_groups(root)
        self.assertEqual(len(list(root.iter("table-wrap-group"))), 0)
        tw = list(root.iter("table-wrap"))
        self.assertEqual(len(tw), 1)
        self.assertEqual(tw[0].get("id"), "tab1")
        self.assertEqual(tw[0].findtext("label"), "Table 1")
        self.assertEqual(["".join(p.itertext()) for p in tw[0].find("caption")], ["Outer words", "(a) One", "(b) Two"])
        self.assertEqual(len(tw[0].findall("table")), 2)

    def test_the_pdf_preview_keeps_the_panel_anchors_before_the_folded_float(self):
        """b10: a reference to a panel (`Table 1a`) must find its anchor in the preview PDF: one `LJHT:<id>` paragraph per
        panel id, in front of the folded table-wrap and never in its caption."""
        from src import pdf_prepare
        root = etree.fromstring(self.XML)
        pdf_prepare._flatten_table_groups(root)
        body = root.find("body")
        self.assertEqual([c.tag for c in body], ["p", "p", "table-wrap"])
        self.assertEqual([c.text for c in body.findall("p")], ["LJHT:tab1-a", "LJHT:tab1-b"])
        self.assertNotIn("LJHT", "".join(body.find("table-wrap/caption").itertext()))

    def test_a_panel_with_pictures_and_words_keeps_both_in_the_preview(self):
        from src import pdf_prepare
        xml = ("<article xmlns:xlink='http://www.w3.org/1999/xlink'><body><sec><table-wrap-group id='tab1'><label>Table 1</label>"
               "<caption><p>Outer</p></caption><table-wrap id='tab1-a'><label>(a)</label><caption><p>Pic</p></caption>"
               "<graphic xlink:href='a.png'/></table-wrap><table-wrap id='tab1-b'><label>(b)</label><caption><p>Txt</p></caption>"
               "<table-wrap-foot><p>footer words</p></table-wrap-foot></table-wrap></table-wrap-group></sec></article>")
        xml = xml.replace("</article>", "</body></article>")
        root = etree.fromstring(xml)
        pdf_prepare._flatten_table_groups(root)
        sec = root.find(".//sec")
        self.assertEqual([c.tag for c in sec], ["p", "p", "p", "table-wrap"])
        self.assertEqual(sec[2].find("inline-graphic").get("{http://www.w3.org/1999/xlink}href"), "a.png")
        caps = ["".join(p.itertext()) for p in sec.find("table-wrap/caption")]
        self.assertEqual(caps, ["Outer", "(a) Pic", "(b) Txt footer words"])

    @unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
    def test_pandoc_turns_the_panel_anchors_into_link_targets(self):
        """The filter of the preview PDF writes a \\ljdest target for each marker, so a link to `tab1-b` has somewhere to land."""
        from src import pdf_prepare
        root = etree.fromstring(self.XML)
        pdf_prepare._flatten_table_groups(root)
        tex = subprocess.run(["pandoc", "-f", "jats", "-t", "latex", "--lua-filter", str(Path(pdf_prepare.__file__).parent / "pdf_filter.lua")],
                             input=etree.tostring(root, encoding="unicode"), capture_output=True, text=True).stdout
        self.assertIn("\\ljdest{tab1-a}", tex)
        self.assertIn("\\ljdest{tab1-b}", tex)
        self.assertEqual(tex.count("\\ljdest{tab1}"), 1)    # the group's own id, as before

    XML_CELLS = XML.replace("<td>a</td>", "<td>alphacell</td>").replace("<td>b</td>", "<td>betacell</td>")

    def test_the_folded_float_names_a_later_panel_in_front_of_its_table(self):
        """c4: the panels' tables stay in one table-wrap; a panel after the first has its label as a paragraph before its table."""
        from src import pdf_prepare
        root = etree.fromstring(self.XML_CELLS)
        pdf_prepare._flatten_table_groups(root)
        tw = root.find(".//table-wrap")
        self.assertEqual([c.tag for c in tw], ["label", "caption", "table", "p", "table"])
        self.assertEqual(tw[3].text, "(b)")

    @unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
    def test_pandoc_and_the_filter_keep_every_panels_table(self):
        """c4: pandoc kept only the LAST <table> of the folded float, so the other panels' cells were missing from article.pdf."""
        from src import pdf_prepare
        root = etree.fromstring(self.XML_CELLS)
        pdf_prepare._flatten_table_groups(root)
        tex = subprocess.run(["pandoc", "-f", "jats", "-t", "latex", "--lua-filter", str(Path(pdf_prepare.__file__).parent / "pdf_filter.lua")],
                             input=etree.tostring(root, encoding="unicode"), capture_output=True, text=True).stdout
        self.assertIn("alphacell", tex)
        self.assertIn("betacell", tex)
        self.assertEqual(tex.count("\\caption{"), 1)                                  # one caption, on the first table
        self.assertLess(tex.index("alphacell"), tex.index("betacell"))
        self.assertLess(tex.index("\\caption{"), tex.index("alphacell"))
        self.assertEqual(tex.count("\\begin{longtable}"), 2)
        self.assertLess(tex.index("(b)\n"), tex.index("betacell"))                      # the marker in front of its table

    @unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
    def test_a_table_wrap_with_one_table_is_unchanged_by_the_filter(self):
        """Identity: one table, its caption and label as before (the caption on the longtable, anchor before)."""
        root = etree.fromstring("<article><body><table-wrap id='t1'><label>Table 1</label><caption><p>Only words</p></caption>"
                                "<table><tbody><tr><td>cell</td></tr></tbody></table></table-wrap></body></article>")
        from src import pdf_prepare
        tex = subprocess.run(["pandoc", "-f", "jats", "-t", "latex", "--lua-filter", str(Path(pdf_prepare.__file__).parent / "pdf_filter.lua")],
                             input=etree.tostring(root, encoding="unicode"), capture_output=True, text=True).stdout
        self.assertEqual(tex.count("\\begin{longtable}"), 1)
        self.assertIn("\\caption{\\protect\\ljdest{t1}Only words}", tex)
        self.assertNotIn("def\\LTcaptype", tex)

    def test_a_figure_group_keeps_its_panel_anchors_too(self):
        from src import pdf_prepare
        root = etree.fromstring(
            "<article xmlns:xlink='http://www.w3.org/1999/xlink'><body><fig-group id='fig1'><label>Figure 1</label>"
            "<caption><p>Outer</p></caption><fig id='fig1-a'><label>(a)</label><graphic xlink:href='a.png'/></fig>"
            "<fig id='fig1-b'><label>(b)</label><graphic xlink:href='b.png'/></fig></fig-group></body></article>")
        pdf_prepare._flatten_fig_groups(root)
        body = root.find("body")
        self.assertEqual([(c.tag, c.text) for c in body][:2], [("p", "LJHT:fig1-a"), ("p", "LJHT:fig1-b")])
        self.assertEqual(body[-1].tag, "fig")
        self.assertEqual(body[-1].get("id"), "fig1")


class Notes(Cleared):
    def test_a_continued_table_float_is_noted_as_followed(self):
        text = "\n".join(subfloat_notes(DOC))
        self.assertIn("follow that", text)


SUBFIG = r"\documentclass{article}\usepackage{caption}\usepackage{subfig}" "\n"
BOXES = (PRE + "\\begin{document}\n"
         "\\begin{table}\\centering\n"
         "\\subfloat[First panel words\\label{tab:fa}]{\\begin{tabular}{cc}a&b\\end{tabular}}\\quad\n"
         "\\subfloat[][Second panel words]{\\begin{tabular}{cc}c&d\\end{tabular}}\n"
         "\\caption{Subfloat outer words}\\label{tab:fo}\\end{table}\n"
         "\\begin{table}\n"
         "\\subcaptionbox{Box one words}{\\begin{tabular}{c}x\\end{tabular}}\n"
         "\\subcaptionbox[short]{Box two words}[.4\\linewidth][c]{\\begin{tabular}{c}y\\end{tabular}}\n"
         "\\caption{Box outer words}\\end{table}\n"
         "\\begin{table}\\begin{minipage}[t]{.45\\linewidth}\\begin{tabular}{c}m\\end{tabular}"
         "\\subcaption{Left mini words}\\label{tab:ml}\\end{minipage}\n"
         "\\begin{minipage}{.45\\linewidth}\\begin{tabular}{c}n\\end{tabular}\\subcaption{Right mini words}\\end{minipage}"
         "\\caption{Minipage outer words}\\end{table}\n\\end{document}\n")


class PackageCommands(Cleared):
    r"""b4: `\subfloat` / `\subcaptionbox` / a minipage's `\subcaption` inside a table float are subtable panels
    (the same <table-wrap-group> as `\begin{subtable}`): the counter and letters are the caption package's."""

    def test_subfloat_and_subcaptionbox_become_subfigure_panels_for_pandoc(self):
        out = table_panels(BOXES)
        self.assertEqual(out.count(r"\begin{figure}[jatstable]"), 3)
        self.assertEqual(out.count(r"\begin{subfigure}"), 6)
        self.assertNotIn(r"\subfloat", out)
        self.assertNotIn(r"\subcaptionbox", out)
        self.assertNotIn(r"\subcaption{", out)
        self.assertIn(r"\caption{First panel words}\label{tab:fa}", out)   # the label leaves the caption, stays on the panel
        self.assertIn(r"\caption{Second panel words}", out)               # [list][caption]: the last optional is the caption
        self.assertIn(r"\caption{Box two words}", out)                    # [short]{caption}[width][ipos][pos]{content}

    def test_a_starred_or_uncaptioned_panel_prints_no_letter(self):
        doc = (r"\begin{table}\subfloat{\begin{tabular}{c}a\end{tabular}}\subcaptionbox*{Starred words}{\begin{tabular}{c}b\end{tabular}}"
               r"\subfloat[Real]{\begin{tabular}{c}c\end{tabular}}\caption{Outer}\end{table}")
        out = table_panels(doc)
        self.assertEqual(out.count(r"\caption{Real}"), 1)
        self.assertEqual(out.count(r"\caption{"), 2)       # Real + Outer: the other two panels have none
        self.assertIn("Starred words", out)                 # the words of a starred box stay as text, never dropped

    def test_an_unreadable_call_is_left_as_written(self):
        doc = r"\begin{table}\subfloat[Cap{\begin{tabular}{c}a\end{tabular}}\caption{Outer}\end{table}"
        self.assertEqual(table_panels(doc), doc)

    def test_a_subcaption_outside_a_minipage_is_not_a_panel(self):
        doc = r"\begin{table}\begin{tabular}{c}a\end{tabular}\subcaption{Loose}\caption{Outer}\end{table}"
        self.assertEqual(table_panels(doc), doc)

    def test_a_figure_float_with_subfloat_is_not_touched(self):
        doc = r"\begin{figure}\subfloat[A]{\includegraphics{a}}\caption{B}\end{figure}"
        self.assertEqual(table_panels(doc), doc)

    def test_the_identity_rule_a_paper_without_such_panels_reads_as_before(self):
        for doc in (DOC.replace(r"\begin{subtable}", r"\begin{subtable}"), PRE + r"\begin{table}\caption{x}\begin{tabular}{c}a\end{tabular}\end{table}"):
            self.assertEqual(table_panels(table_panels(doc)), table_panels(doc))


@unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
class PackageCommandGroups(Cleared):
    def test_every_form_is_a_group_with_the_package_letters(self):
        root, result = walk(BOXES)
        self.assertEqual(labels(root), [["(a)", "(b)"]] * 3)
        panels = [[" ".join("".join(t.find("{*}caption").itertext()).split()) for t in g.findall("{*}table-wrap")]
                  for g in root.iter("{*}table-wrap-group")]
        self.assertEqual(panels, [["First panel words", "Second panel words"], ["Box one words", "Box two words"],
                                  ["Left mini words", "Right mini words"]])
        outer = ["".join(g.find("{*}caption").itertext()).strip() for g in root.iter("{*}table-wrap-group")]
        self.assertEqual(outer, ["Subfloat outer words", "Box outer words", "Minipage outer words"])
        self.assertEqual(result.labels["tab:fa"]["id"], "tab1-a")
        self.assertEqual(result.labels["tab:fo"]["id"], "tab1")
        self.assertEqual(result.labels["tab:ml"]["id"], "tab3-a")

    def test_the_cells_of_every_panel_are_kept(self):
        root, _ = walk(BOXES)
        cells = ["".join(c.itertext()) for c in root.iter("{*}td")]
        self.assertEqual(cells, ["a", "b", "c", "d", "x", "y", "m", "n"])

    def test_the_source_reader_agrees_with_the_walker_and_the_checks_pass(self):
        root, _ = walk(BOXES)
        self.assertEqual(I.check_panel_markers(root, BOXES)["detail"], "CHK-04b panel_markers groups=3 markers=6 failed=0")
        self.assertTrue(I.check_float_units(root, BOXES, cells_as_error=True)["ok"])

    def test_a_wrong_letter_fails_the_panel_markers_check(self):
        root, _ = walk(BOXES)
        root.findall(".//{*}table-wrap-group")[1].findall("{*}table-wrap")[0].find("{*}label").text = "(b)"
        out = I.check_panel_markers(root, BOXES)
        self.assertFalse(out["ok"], out)

    def test_the_subfig_package_reads_the_same(self):
        doc = (SUBFIG + "\\begin{document}\\begin{table}\\subfloat[Alpha words]{\\begin{tabular}{c}a\\end{tabular}}"
               "\\subfloat[Beta words]{\\begin{tabular}{c}b\\end{tabular}}\\caption{Outer words}\\end{table}\\end{document}")
        root, _ = walk(doc)
        self.assertEqual(labels(root), [["(a)", "(b)"]])

    def test_the_source_labels_of_a_table_float_use_the_floats_own_counter(self):
        body = r"\subfloat[A]{x}\subcaptionbox{B}{y}\subfloat{z}\subcaptionbox*{C}{w}"
        self.assertEqual(I._source_panel_labels(body, "table", style={"figure": "alph", "table": "Roman"}), ["(I)", "(II)"])
        self.assertEqual(I._source_panel_labels(body, "figure", style={"figure": "alph", "table": "Roman"}), ["(a)", "(b)"])
        mini = r"\begin{minipage}{1em}x\subcaption{A}\end{minipage}\begin{minipage}{1em}y\subcaption{B}\end{minipage}"
        self.assertEqual(I._source_panel_labels(mini, "table", style={"table": "alph"}), ["(a)", "(b)"])
        self.assertEqual(I._source_panel_labels(mini, "figure", style={"figure": "alph"}), [])


@unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
class TypedPanelMarkers(Cleared):
    """b9: two minipages with a tabular and typed `(a)` / `(b)` text are the paper's own words, not a counter:
    each table keeps its text marker, and `panel_markers` does not flag the float (no group, nothing to compare)."""
    TYPED = (PRE + "\\begin{document}\\begin{table}\\centering\n"
             "\\begin{minipage}{.45\\linewidth}\\centering (a)\\\\ \\begin{tabular}{cc}a&b\\end{tabular}\\end{minipage}\n"
             "\\begin{minipage}{.45\\linewidth}\\centering (b)\\\\ \\begin{tabular}{cc}c&d\\end{tabular}\\end{minipage}\n"
             "\\caption{Typed panel outer caption}\\end{table}\\end{document}")

    def test_typed_markers_are_left_as_the_papers_text_and_not_flagged(self):
        self.assertEqual(table_panels(self.TYPED), self.TYPED)
        root, _ = walk(self.TYPED)
        self.assertEqual(len(root.findall(".//{*}table-wrap-group")), 0)
        self.assertEqual([p.text for p in root.findall("{*}body/{*}p")], ["(a)", "(b)"])
        self.assertEqual(["".join(c.itertext()) for c in root.iter("{*}td")], ["a", "b", "c", "d"])
        # one float, one caption (pandoc copies the outer caption onto each minipage's tabular; found by the paid simsubbox
        # run: two <table-wrap> with the caption twice and the \label fallen through to the section)
        self.assertEqual(len(root.findall(".//{*}table-wrap")), 1)
        self.assertEqual(len(root.findall(".//{*}table-wrap/{*}table")), 2)
        labelled = walk(self.TYPED.replace("outer caption}", "outer caption}\\label{tab:typed}"))
        self.assertEqual(labelled[1].problems, [])
        out = I.check_panel_markers(root, self.TYPED)
        self.assertTrue(out["ok"], out)
        self.assertEqual(out["data"]["failed"], [])

    def test_the_source_reader_gives_no_counter_letters_for_typed_text(self):
        body = self.TYPED.split("\\begin{table}", 1)[1]
        self.assertEqual(I._source_panel_labels(body, "table", style={"table": "alph"}), [])   # typed text is not the package's counter

@unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
class PanelWithoutTabular(Cleared):
    """b8: a panel with no tabular (a picture, words, nothing). JATS: a <table-wrap> holds a table, <graphic>s or
    <alternatives>, and words only as <table-wrap-foot>; PMC style: a <table-wrap> cannot be empty. So a picture is a
    <graphic> (never an <inline-graphic> in a footer), words are the panel's footer, and a panel with no letter, no caption
    and no content is not written (its labels name the group)."""
    DOC = (PRE + "\\begin{document}\\begin{table}\n"
           "\\begin{subtable}{.4\\linewidth}\\includegraphics{pic1.png}\\caption{Image panel}\\label{tab:img}\\end{subtable}\n"
           "\\begin{subtable}{.4\\linewidth}Only words here\\caption{Words panel}\\end{subtable}\n"
           "\\begin{subtable}{.4\\linewidth}\\label{tab:void}\\end{subtable}\n"
           "\\begin{subtable}{.4\\linewidth}\\includegraphics{pic2.png} note words\\caption{Mixed}\\end{subtable}\n"
           "\\caption{Outer caption}\\end{table}\\end{document}")

    def test_a_picture_is_a_graphic_words_are_the_footer_and_an_empty_panel_is_skipped(self):
        root, result = walk(self.DOC)
        panels = root.findall(".//{*}table-wrap-group/{*}table-wrap")
        self.assertEqual([p.findtext("{*}label") for p in panels], ["(a)", "(b)", "(c)"])
        self.assertEqual([p.get("id") for p in panels], ["tab1-a", "tab1-b", "tab1-c"])
        first, second, third = panels
        self.assertEqual([g.get("{http://www.w3.org/1999/xlink}href") for g in first.findall("{*}graphic")], ["pic1.png"])
        self.assertEqual(first.find("{*}table-wrap-foot"), None)
        self.assertEqual("".join(second.find("{*}table-wrap-foot").itertext()).strip(), "Only words here")
        self.assertEqual(second.find("{*}graphic"), None)
        self.assertEqual("".join(third.find("{*}table-wrap-foot").itertext()).split(), "note words".split())
        self.assertEqual(root.findall(".//{*}table-wrap//{*}table-wrap/{*}p"), [])
        self.assertEqual(result.labels["tab:void"]["id"], "tab1")     # the skipped panel's label names the group
        self.assertEqual(result.labels["tab:img"]["id"], "tab1-a")

    def test_no_table_wrap_is_empty_and_none_holds_a_paragraph_directly(self):
        root, _ = walk(self.DOC)
        for tw in root.iter("{*}table-wrap"):
            self.assertTrue(len(tw) > 0)
            self.assertEqual([c.tag for c in tw if c.tag == "{*}p" or c.tag.endswith("}p")], [])

    def test_the_group_validates_against_the_jats_schema(self):
        import validate
        dtd, xsd = validate.schemas()
        body = etree.tostring(walk(self.DOC)[0].find("{*}body"), encoding="unicode")
        inner = body[len("<body>"):-len("</body>")] if body.startswith("<body>") else re.sub(r"^<body[^>]*>|</body>$", "", body)
        doc = etree.fromstring(
            '<article article-type="research-article" xmlns:xlink="http://www.w3.org/1999/xlink"><front><article-meta><title-group>'
            "<article-title>T</article-title></title-group></article-meta></front><body><sec><title>S</title>"
            + inner + "</sec></body></article>").getroottree()
        bad = [e["message"] for e in validate.errors(doc, dtd, xsd)
               if not any(k in e["message"] for k in ("pub-date", "journal-meta", "article-meta", "contrib"))]
        self.assertEqual(bad, [])

    def test_a_float_whose_panels_are_all_empty_still_has_its_caption(self):
        doc = (PRE + "\\begin{document}\\begin{table}\\begin{subtable}{1em}\\end{subtable}\\begin{subtable}{1em}\\end{subtable}"
               "\\caption{Lonely outer caption}\\end{table}\\end{document}")
        root, _ = walk(doc)
        self.assertEqual(len(root.findall(".//{*}table-wrap")), 0)
        group = root.find(".//{*}table-wrap-group")
        self.assertIsNotNone(group)
        self.assertEqual("".join(group.find("{*}caption").itertext()).strip(), "Lonely outer caption")


@unittest.skipUnless(os.environ.get("LATEX_JATS_DOCKER_TESTS") == "1" and shutil.which("docker") and shutil.which("pdftotext"),
                     "set LATEX_JATS_DOCKER_TESTS=1 (the latex-jats-tex Docker image and pdftotext) to compile the fixture")
class DockerProof(unittest.TestCase):
    def test_pdflatex_prints_the_table_letters_and_numbers_the_code_expects(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "t.tex").write_text(DOC, encoding="utf-8")
            subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{tmp}:/work", "-w", "/work", _tex_image(),
                            "sh", "-c", "pdflatex -interaction=nonstopmode t.tex >/dev/null; pdflatex -interaction=nonstopmode t.tex >/dev/null"],
                           capture_output=True, timeout=300)
            text = subprocess.run(["pdftotext", str(tmp / "t.pdf"), "-"], capture_output=True, text=True).stdout
            flat = re.sub(r"\s+", " ", text)
            found = re.findall(r"\(([a-z])\) (First|Second|Third|Fourth|Fifth|Sixth) panel", flat)
            self.assertEqual([f[0] for f in found], ["a", "b", "c", "d", "a", "b"])
            self.assertEqual(re.findall(r"Table (\d+):", flat), ["1", "1", "2"])
        finally:
            shutil.rmtree(tmp)

    def _compile(self, doc: str) -> str:
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "t.tex").write_text(doc, encoding="utf-8")
            subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{tmp}:/work", "-w", "/work", _tex_image(),
                            "sh", "-c", "pdflatex -interaction=nonstopmode t.tex >/dev/null; pdflatex -interaction=nonstopmode t.tex >/dev/null"],
                           capture_output=True, timeout=300)
            return re.sub(r"\s+", " ", subprocess.run(["pdftotext", str(tmp / "t.pdf"), "-"], capture_output=True, text=True).stdout)
        finally:
            shutil.rmtree(tmp)

    def test_subcaptionbox_and_a_minipage_subcaption_print_the_table_letters(self):
        doc = (PRE + "\\begin{document}\n" + BOXES.split("\\begin{document}\n", 1)[1].split("\\end{document}")[0]
               .replace("\\subfloat[First panel words\\label{tab:fa}]{\\begin{tabular}{cc}a&b\\end{tabular}}\\quad\n"
                        "\\subfloat[][Second panel words]{\\begin{tabular}{cc}c&d\\end{tabular}}\n",
                        "\\subcaptionbox{First panel words}{\\begin{tabular}{cc}a&b\\end{tabular}}\n"
                        "\\subcaptionbox{Second panel words}{\\begin{tabular}{cc}c&d\\end{tabular}}\n")
               + "\\end{document}\n")
        flat = self._compile(doc)
        self.assertEqual(sorted(re.findall(r"\(([a-z])\)", flat)), ["a", "a", "a", "b", "b", "b"], flat)   # text order of side-by-side boxes varies
        self.assertEqual(re.findall(r"Table (\d+):", flat), ["1", "2", "3"])

    def test_subfloat_prints_the_table_letters(self):
        doc = (SUBFIG + "\\begin{document}\\begin{table}\\subfloat[Alpha words]{\\begin{tabular}{c}a\\end{tabular}}"
               "\\subfloat[Beta words]{\\begin{tabular}{c}b\\end{tabular}}\\caption{Outer words}\\end{table}\\end{document}")
        flat = self._compile(doc)
        self.assertEqual(re.findall(r"\(([a-z])\)", flat), ["a", "b"], flat)
        self.assertEqual(re.findall(r"Table (\d+):", flat), ["1"])


@unittest.skipUnless(os.environ.get("LATEX_JATS_DOCKER_TESTS") == "1" and shutil.which("docker") and shutil.which("pdftotext"),
                     "set LATEX_JATS_DOCKER_TESTS=1 (the latex-jats-tex Docker image and pdftotext) to compile the preview PDF")
class DockerPreviewPdf(unittest.TestCase):
    def test_article_pdf_holds_every_panels_cells(self):
        """c4: the preview PDF is built by pandoc inside the TeX image from the folded float: pdftotext must find the cells of
        EVERY panel (the first, the second and the third), the group's caption once, and the panel labels."""
        import preview
        xml = ("<article><front><article-meta><title-group><article-title>T</article-title></title-group></article-meta></front>"
               "<body><sec><title>Intro</title><table-wrap-group id='tab1'><label>Table 1</label><caption><p>Outer words</p></caption>"
               "<table-wrap id='tab1-a'><label>(a)</label><caption><p>One</p></caption><table><tbody><tr><td>alphacell</td></tr></tbody></table></table-wrap>"
               "<table-wrap id='tab1-b'><label>(b)</label><caption><p>Two</p></caption><table><tbody><tr><td>betacell</td></tr></tbody></table></table-wrap>"
               "<table-wrap id='tab1-c'><label>(c)</label><caption><p>Three</p></caption><table><tbody><tr><td>gammacell</td></tr></tbody></table></table-wrap>"
               "</table-wrap-group></sec></body></article>")
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "files").mkdir()
            pdf = preview.build_pdf(etree.fromstring(xml), tmp, tmp / "files")
            self.assertIsNotNone(pdf, "article.pdf was not built")
            flat = re.sub(r"\s+", " ", subprocess.run(["pdftotext", str(pdf), "-"], capture_output=True, text=True).stdout)
            for cell in ("alphacell", "betacell", "gammacell"):
                self.assertIn(cell, flat)
            self.assertLess(flat.index("alphacell"), flat.index("betacell"))
            self.assertLess(flat.index("betacell"), flat.index("gammacell"))
            self.assertEqual(flat.count("Outer words"), 1)
            self.assertIn("(b) betacell", flat.replace("(b) Two", ""))            # the marker stands right in front of its table
            self.assertIn("(c) gammacell", flat)
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()


class PanelFloatsAreNotSplit(unittest.TestCase):
    """Found on the first paid run of simsubtab: `split_table_floats` (two tables, each with its own caption) cut a table of
    `subtable` panels into pieces (`\\end{table}\\n\\begin{table}[h]\\end{subtable}`), and pandoc failed at `body`."""

    def test_subtable_float_stays_whole(self):
        from src.latexfix import split_table_floats
        panel = (r"\begin{subtable}{.45\linewidth}\centering\begin{tabular}{cc}%s\end{tabular}"
                 r"\caption{%s}XJATSLABEL%04dX\end{subtable}" "\n")
        tex = ("\\begin{table}[h]\n\\centering\n" + panel % ("1 & 2", "Panel one", 1) + panel % ("3 & 4", "Panel two", 2)
               + "\\caption{Whole}XJATSLABEL0003X\n\\end{table}")
        self.assertEqual(split_table_floats(tex), tex)

    def test_a_plain_two_table_float_is_still_split(self):
        from src.latexfix import split_table_floats
        tex = (r"\begin{table}\begin{tabular}{c}1\end{tabular}\caption{One}\begin{tabular}{c}2\end{tabular}\caption{Two}\end{table}")
        self.assertNotEqual(split_table_floats(tex), tex)


class PanelLetterOfALink(unittest.TestCase):
    """Found on the first paid run of simsubtab: `Table~\\ref{tab:sim-st-d}` (the 2nd panel of a \\ContinuedFloat float, printed
    `3d`) was linked as `3b`: the letter came from the panel's place in its group, not from its printed label."""

    def test_letter_comes_from_the_label(self):
        import links
        self.assertEqual(links.panel_letter("(d)", "b"), "d")
        self.assertEqual(links.panel_letter("d)", "b"), "d")
        self.assertEqual(links.panel_letter("d", "b"), "d")
        self.assertEqual(links.panel_letter("Panel d of it", "b"), "b")
        self.assertEqual(links.panel_letter(None, "b"), "b")


class PanelLinkNumbers(unittest.TestCase):
    """A link to a panel prints the group's number and the panel's printed letter ("3d"): neither a numbers-differ error
    (xref_numbers) nor an unexplained extra word (words_extras)."""

    XML = ('<article><body><table-wrap-group id="t4"><label>Table 3</label>'
           '<table-wrap id="t4-b"><label>(d)</label><caption><p>c</p></caption></table-wrap></table-wrap-group>'
           '<p><xref ref-type="table" rid="t4-b">3d</xref></p></body></article>')

    def test_xref_numbers(self):
        from lxml import etree
        from src import integrity
        res = integrity.check_xref_numbers(etree.fromstring(self.XML))
        self.assertTrue(res["ok"], res["detail"])
        bad = integrity.check_xref_numbers(etree.fromstring(self.XML.replace(">3d<", ">3b<")))
        self.assertFalse(bad["ok"])


class SubfloatsOfATableAreNotSubfigures(unittest.TestCase):
    """Found on the first paid simsubfl run: the inventory counted a table's `\\subfloat` panels as sub-figures and fidelity
    `figures` expected sub-figures the XML (rightly) does not have."""

    def test_count(self):
        import inventory
        body = (r"\begin{figure}\subfloat[a]{\includegraphics{x}}\subfloat[b]{\includegraphics{y}}\caption{c}\end{figure}"
                r"\begin{table}\subfloat[p]{\begin{tabular}{c}1\end{tabular}}\subfloat{\begin{tabular}{c}2\end{tabular}}\caption{t}\end{table}")
        self.assertEqual(inventory.package_subfigures(body), 2)
