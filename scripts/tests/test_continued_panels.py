"""Panel letters across \\ContinuedFloat, the panel-marker check, and a custom float with no number.

  1. With the caption / subcaption package a \\ContinuedFloat float does not step the float counter and the panel
     counter does not restart: its panels go on ((c), (d)). The walker, the integrity source reader and the verified
     subfloat style agree; whatever is not read (starred form, no package, another layout) stays `unknown` + a note.
     The behaviour was checked with pdflatex in Docker (`DockerProof`, switch LATEX_JATS_DOCKER_TESTS=1).
  2. `integrity.check_panel_markers`: the markers of every fig-group are the ones the source gives (typed markers, or
     the caption package's letters in the verified style, continued across floats); a swapped, missing or repeated marker
     fails, also one that sits in a panel's caption (a minipage's "(a)"), also against the arXiv PDF text.
  3. A custom float that gets no number is a status.json note naming its environment; the verdict is unchanged.

All offline; pandoc for the walker."""
from __future__ import annotations

import copy
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.tex_docker import image_name as _tex_image  # noqa: E402  (the pipeline's own image tag)
import src.common as common  # noqa: E402
import status  # noqa: E402
from src import counters as C  # noqa: E402
from src import integrity as I  # noqa: E402
from src import ledger  # noqa: E402
from src.float_counters import continuation, subfloat_continues, subfloat_notes, subfloat_style  # noqa: E402
from src.jats_walk import Context, WalkResult, Walker  # noqa: E402

HAVE_PANDOC = bool(shutil.which("pandoc"))
PRE = r"\documentclass{article}\usepackage{graphicx}\usepackage{caption}\usepackage{subcaption}" "\n"


def panel(img: str, cap: str) -> str:
    return (r"\begin{subfigure}{.45\linewidth}\centering\includegraphics{" + img + r".png}"
            r"\caption{" + cap + r"}\end{subfigure}" "\n")


def fig(panels: list[tuple[str, str]], caption: str, continued: bool = False) -> str:
    return ("\\begin{figure}[h]\n" + ("\\ContinuedFloat\n" if continued else "") + "\\centering\n"
            + "".join(panel(*p) for p in panels) + "\\caption{" + caption + "}\n\\end{figure}\n")


# the simulation paper's three floats (sim_build.py `1406.2661v1_simcont`): panels (a)(b), then (c)(d), then (a)(b) again
DOC = (PRE + "\\begin{document}\n"
       + fig([("m", "MNIST panel one"), ("t", "TFD panel two")], "Probe first float.")
       + fig([("c", "CIFAR panel three"), ("v", "Conv panel four")], "Probe first float, continued.", continued=True)
       + fig([("x", "Again panel five"), ("y", "Again panel six")], "Probe second float.")
       + "\\end{document}\n")
CHAIN = (PRE + "\\begin{document}\n"
         + fig([("a1", "Alpha panel"), ("a2", "Beta panel")], "Chain head.")
         + fig([("b1", "Gamma panel"), ("b2", "Delta panel")], "Chain second.", continued=True)
         + fig([("c1", "Epsilon panel")], "Chain third.", continued=True)
         + fig([("d1", "Zeta panel")], "A new float.")
         + fig([("e1", "Eta panel")], "Continues the new float.", continued=True)
         + "\\end{document}\n")


class Cleared(unittest.TestCase):
    def setUp(self):
        C.clear()
        C._LOGGED.clear()

    def tearDown(self):
        C.clear()


def walk(doc: str, *, force_continue: bool | None = None) -> etree._Element:
    """The article body the walker writes for `doc`; the raw \\ContinuedFloat is dropped as the model decides it."""
    from src.pandoc_ast import parse_latex
    class DropAll(dict):   # body.py decides the raw nodes (\\centering by rule, \\ContinuedFloat by the model): both are dropped
        def get(self, key, default=None):
            return {"action": "drop", "value": ""}
    decisions = DropAll()
    cont = subfloat_continues(doc) if force_continue is None else force_continue
    ctx = Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions=decisions,
                  subfig_style=subfloat_style(doc), subfig_continue=cont)
    xml = Walker(ctx, WalkResult()).body(parse_latex(doc)["blocks"])
    return etree.fromstring(f'<article xmlns:xlink="http://www.w3.org/1999/xlink"><body>{xml}</body></article>')


def labels(root) -> list[list[str]]:
    return [[(f.findtext("{*}label") or "") for f in g.findall("{*}fig")] for g in root.iter("{*}fig-group")]


class Continuation(Cleared):
    def test_the_plain_form_with_the_package_is_read(self):
        self.assertEqual(continuation(DOC), {"figure": (1, None), "table": (0, None)})
        self.assertEqual(continuation(CHAIN)["figure"], (3, None))
        self.assertEqual(subfloat_style(DOC, "figure"), "alph")
        self.assertTrue(subfloat_continues(DOC, "figure"))
        self.assertFalse(subfloat_continues(DOC, "table"))          # no table float holds it

    def test_what_is_not_read_stays_unknown(self):
        cases = {
            "starred": DOC.replace(r"\ContinuedFloat", r"\ContinuedFloat*", 1),
            "no package": DOC.replace(r"\usepackage{caption}\usepackage{subcaption}", ""),
            "outside a float": DOC.replace("\\begin{document}\n", "\\begin{document}\n\\ContinuedFloat\n", 1),
            "after a panel": DOC.replace("\\ContinuedFloat\n\\centering\n" + panel("c", "CIFAR panel three"),
                                         "\\centering\n" + panel("c", "CIFAR panel three") + "\\ContinuedFloat\n", 1),
            "panel after the caption": DOC.replace("\\caption{Probe first float, continued.}\n",
                                                   "\\caption{Probe first float, continued.}\n" + panel("q", "Late"), 1),
        }
        for why, doc in cases.items():
            self.assertEqual(subfloat_style(doc, "figure"), "unknown", why)
            self.assertFalse(subfloat_continues(doc, "figure"), why)
            self.assertIn("left out", "\n".join(subfloat_notes(doc)), why)

    def test_the_verified_row_must_agree_that_the_figure_counter_restarts_the_letters(self):
        C.set_rows([{"counter": "subfigure", "region": "body", "format": r"(\alph{subfigure})", "reset_by": ["figure"]}], [])
        self.assertEqual(subfloat_style(DOC, "figure"), "alph")
        C.set_rows([{"counter": "subfigure", "region": "body", "format": r"(\alph{subfigure})", "reset_by": ["section"]}], [])
        self.assertEqual(subfloat_style(DOC, "figure"), "unknown")

    def test_a_verified_style_row_decides_the_letters_that_continue(self):
        doc = DOC.replace(r"\usepackage{subcaption}", r"\usepackage{subcaption}\captionsetup[sub]{labelformat=simple}")
        self.assertEqual(subfloat_style(doc, "figure"), "unknown")   # labelformat: only a verified row can say
        C.set_rows([{"counter": "subfigure", "region": "body", "format": r"\alph{subfigure}", "reset_by": ["figure"]}], [])
        self.assertEqual(subfloat_style(doc, "figure"), "bare:alph")
        self.assertTrue(subfloat_continues(doc, "figure"))
        self.assertEqual([lab for g in labels(walk(doc)) for lab in g], ["a", "b", "c", "d", "a", "b"]) if HAVE_PANDOC else None

    def test_the_note_says_the_continuation_is_followed(self):
        text = "\n".join(subfloat_notes(DOC))
        self.assertIn("follow that", text)
        self.assertNotIn("left out", text)


class SourceReader(Cleared):
    def starts(self, doc: str) -> list[dict]:
        units = I._source_float_units(doc)
        return I._panel_chain_starts(units, {k: subfloat_continues(doc, k) for k in ("figure", "table")})

    def test_letters_go_on_across_the_continued_float_and_restart_after_it(self):
        units = I._source_float_units(DOC)
        st = self.starts(DOC)
        styles = {"figure": "alph", "table": "alph"}
        got = [I._source_panel_labels(u["body"], u["kind"], style=styles, start=s) for u, s in zip(units, st)]
        self.assertEqual(got, [["(a)", "(b)"], ["(c)", "(d)"], ["(a)", "(b)"]])

    def test_a_chain_of_continued_floats_goes_on_and_a_new_float_restarts(self):
        units = I._source_float_units(CHAIN)
        st = self.starts(CHAIN)
        styles = {"figure": "alph", "table": "alph"}
        got = [I._source_panel_labels(u["body"], u["kind"], style=styles, start=s) for u, s in zip(units, st)]
        self.assertEqual(got, [["(a)", "(b)"], ["(c)", "(d)"], ["(e)"], ["(a)"], ["(b)"]])

    def test_without_a_read_continuation_every_float_counts_from_a(self):
        units = I._source_float_units(DOC)
        st = I._panel_chain_starts(units, {"figure": False, "table": False})
        self.assertEqual([s["figure"] for s in st], [0, 0, 0])

    def test_a_table_float_does_not_restart_the_figure_letters_and_the_other_way_round(self):
        tab = ("\\begin{table}\\ContinuedFloat\\begin{subtable}{.4\\linewidth}\\begin{tabular}{c}x\\end{tabular}"
               "\\caption{t}\\end{subtable}\\caption{Tab}\\end{table}\n")
        doc = (PRE + "\\begin{document}\n"
               + fig([("m", "MNIST panel one")], "First.") + tab + fig([("c", "CIFAR panel three")], "Next.", continued=True)
               + "\\end{document}\n")
        units = I._source_float_units(doc)
        st = self.starts(doc)
        figs = [s["figure"] for u, s in zip(units, st) if u["kind"] == "figure"]
        tabs = [s["table"] for u, s in zip(units, st) if u["kind"] == "table"]
        self.assertEqual(figs, [0, 1])      # the table float between them did not restart the figure panels
        self.assertEqual(tabs, [0])         # the figure floats did not touch the table panels (one unit: a subtable caption is not a float)

    def test_the_xml_reader_needs_no_change(self):
        xml = etree.fromstring("<fig-group><caption><p>x</p></caption><fig><label>(c)</label></fig><fig><label>(d)</label></fig></fig-group>")
        self.assertEqual(I._xml_panel_labels(xml), ["(c)", "(d)"])


@unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
class Walker_(Cleared):
    def test_the_walker_continues_the_letters(self):
        self.assertEqual(labels(walk(DOC)), [["(a)", "(b)"], ["(c)", "(d)"], ["(a)", "(b)"]])
        self.assertEqual(labels(walk(CHAIN)), [["(a)", "(b)"], ["(c)", "(d)"], ["(e)"], ["(a)"], ["(b)"]])

    def test_without_the_continuation_read_no_letter_is_written(self):
        for why, doc in (("starred", DOC.replace(r"\ContinuedFloat", r"\ContinuedFloat*", 1)),
                         ("no package", DOC.replace(r"\usepackage{caption}\usepackage{subcaption}", ""))):
            self.assertEqual(subfloat_style(doc, "figure"), "unknown", why)
            self.assertEqual([l for g in labels(walk(doc)) for l in g], [""] * 6, why)

    def test_a_float_that_holds_the_command_in_the_source_only_when_the_paper_read_it(self):
        # the walker looks at the float's own content: a continued float of a paper whose continuation is not read
        # (ctx.subfig_continue False) restarts like any float
        self.assertEqual(labels(walk(DOC, force_continue=False)), [["(a)", "(b)"], ["(a)", "(b)"], ["(a)", "(b)"]])

    def test_walker_and_source_reader_agree_so_the_existing_check_passes(self):
        for doc in (DOC, CHAIN):
            root = walk(doc)
            res = I.check_float_units(root, doc, cells_as_error=True)
            self.assertTrue(res["ok"], res["detail"])

    def test_a_wrong_letter_is_still_caught_by_the_float_units_check(self):
        root = walk(DOC)
        lab = root.findall(".//{*}fig-group")[1].findall("{*}fig")[0].find("{*}label")
        lab.text = "(a)"          # the continued float's first panel starts over: wrong, the PDF says (c)
        self.assertFalse(I.check_float_units(root, DOC, cells_as_error=True)["ok"])


# ---------------------------------------------------------------------------------------------------------------------
# panel markers


def group(markers: list[str], where: str = "label", caps: list[str] | None = None) -> str:
    out = []
    for k, m in enumerate(markers):
        cap = (caps or [""] * len(markers))[k]
        if where == "label":
            out.append(f"<fig id='g-{k}'><label>{m}</label>" + (f"<caption><p>{cap}</p></caption>" if cap else "") + "<graphic xlink:href='a.png'/></fig>")
        else:
            out.append(f"<fig id='g-{k}'><caption><p>{m}</p></caption><graphic xlink:href='a.png'/></fig>")
    return out


def article(groups: list[str]) -> etree._Element:
    body = "".join(f"<fig-group id='fig{n + 1}'><caption><p>Outer caption {n + 1} words here.</p></caption>{''.join(g)}</fig-group>"
                   for n, g in enumerate(groups))
    return etree.fromstring(f'<article xmlns:xlink="http://www.w3.org/1999/xlink"><body>{body}</body></article>')


MINI = (r"\begin{figure}\centering"
        r"\begin{minipage}{.48\linewidth}\centering\includegraphics{a.png}\\(a)\end{minipage}"
        r"\begin{minipage}{.48\linewidth}\centering\includegraphics{b.png}\\(b)\end{minipage}"
        r"\begin{minipage}{.48\linewidth}\centering\includegraphics{c.png}\\(c)\end{minipage}"
        r"\caption{Outer caption 1 words here.}\end{figure}")


class Markers(Cleared):
    def check(self, root, doc, pdf=None):
        return I.check_panel_markers(root, doc, pdf_text=pdf)

    def test_a_minipage_markers_kept_as_panel_captions_are_read_on_both_sides(self):
        self.assertEqual(I._source_image_panel_markers(MINI, "figure"), ["(a)", "(b)", "(c)"])
        self.assertEqual(I._source_image_panel_markers(MINI, "table"), [])
        self.assertEqual(I._source_image_panel_markers(r"\begin{minipage}{1cm}\includegraphics{a.png} Words here\end{minipage}", "figure"), [])
        root = article([group(["(a)", "(b)", "(c)"], "caption")])
        self.assertEqual([m["text"] for m in I._xml_panel_markers(root.find(".//{*}fig-group"))], ["(a)", "(b)", "(c)"])
        self.assertEqual({m["where"] for m in I._xml_panel_markers(root.find(".//{*}fig-group"))}, {"caption"})

    def test_the_right_markers_pass(self):
        res = self.check(article([group(["(a)", "(b)", "(c)"], "caption")]), MINI)
        self.assertTrue(res["ok"], res["detail"])
        self.assertEqual(res["data"]["markers"], 3)

    def test_swapped_removed_and_repeated_markers_fail_for_caption_markers(self):
        for markers in (["(b)", "(a)", "(c)"], ["(a)", "(b)"], ["(a)", "(b)", "(b)"], ["(a)", "(c)", "(c)"], ["(b)", "(c)", "(d)"]):
            res = self.check(article([group(markers, "caption")]), MINI)
            self.assertFalse(res["ok"], markers)
        self.assertFalse(self.check(article([group(["(a)", "(b)", "(c)"], "caption")]), MINI.replace("(c)", "(d)"))["ok"])

    def test_a_panel_with_two_markers_fails(self):
        root = article([group(["(a)", "(b)", "(c)"], "caption")])
        fig = root.findall(".//{*}fig")[0]
        etree.SubElement(fig, "label").text = "(a)"
        fig.insert(0, fig[-1])
        res = self.check(root, MINI)
        self.assertFalse(res["ok"])
        self.assertTrue(any("more than one marker" in w for p in res["data"]["failed"] for w in p["why"]))

    def test_typed_labels_in_a_grid(self):
        grid = (r"\begin{figure}\begin{tabular}{cc}\includegraphics{a.png}&\includegraphics{b.png}\\a)&b)\end{tabular}"
                r"\caption{Outer caption 1 words here.}\end{figure}")
        self.assertTrue(self.check(article([group(["a)", "b)"])]), grid)["ok"])
        self.assertFalse(self.check(article([group(["b)", "a)"])]), grid)["ok"])
        self.assertFalse(self.check(article([group(["a)"])]), grid)["ok"])

    @unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
    def test_generated_letters_are_checked_against_the_verified_style_across_the_continued_float(self):
        for doc in (DOC, CHAIN):
            root = walk(doc)
            self.assertTrue(self.check(root, doc)["ok"], doc[:40])
        root = walk(DOC)
        groups = root.findall(".//{*}fig-group")

        def edit(fn):
            r = copy.deepcopy(root)
            fn(r.findall(".//{*}fig-group"))
            return self.check(r, DOC)

        def set_label(g, k, text):
            g.findall("{*}fig")[k].find("{*}label").text = text

        self.assertFalse(edit(lambda gs: (set_label(gs[1], 0, "(d)"), set_label(gs[1], 1, "(c)")))["ok"])      # swapped
        self.assertFalse(edit(lambda gs: set_label(gs[1], 1, "(c)"))["ok"])                                  # repeated
        self.assertFalse(edit(lambda gs: set_label(gs[1], 0, "(a)"))["ok"])                                  # restarted: (a),(d)
        self.assertFalse(edit(lambda gs: (set_label(gs[1], 0, "(a)"), set_label(gs[1], 1, "(b)")))["ok"])    # starts over: the PDF has (c),(d)
        self.assertFalse(edit(lambda gs: gs[2].findall("{*}fig")[1].remove(gs[2].findall("{*}fig")[1].find("{*}label")))["ok"])
        self.assertEqual(len(groups), 3)

    @unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
    def test_without_a_source_reading_the_markers_must_be_the_canonical_run_and_typed_in_the_source(self):
        doc = r"\begin{figure}\includegraphics{a.png}\includegraphics{b.png}\caption{Outer caption 1 words here.}\end{figure}"
        res = self.check(article([group(["(a)", "(b)"])]), doc)
        self.assertFalse(res["ok"])          # nothing in the source gives these markers
        self.assertTrue(any("neither typed" in w for p in res["data"]["failed"] for w in p["why"]))
        # unpaired / no float: the canonical run alone
        self.assertFalse(self.check(article([group(["(b)", "(a)"])]), "")["ok"])
        self.assertTrue(self.check(article([group(["(a)", "(b)"])]), "")["ok"])
        self.assertFalse(self.check(article([group(["(a)", "b)"])]), "")["ok"])       # two bracket shapes
        self.assertFalse(self.check(article([group(["(b)", "(c)"])]), "")["ok"])      # does not start at (a)

    def test_the_canonical_run_in_every_style(self):
        run = I._canonical_marker_run
        self.assertEqual(run(["(a)", "(b)"], 0), "alph")
        self.assertEqual(run(["(c)", "(d)"], 2), "alph")
        self.assertEqual(run(["(A)", "(B)"], 0), "Alph")
        self.assertEqual(run(["(i)", "(ii)", "(iii)"], 0), "roman")
        self.assertEqual(run(["(I)", "(II)"], 0), "Roman")
        self.assertEqual(run(["1)", "2)"], 0), "arabic")
        self.assertIsNone(run(["(a)", "(c)"], 0))
        self.assertIsNone(run(["(a)", "(b)"], 1))

    def test_the_pdf_must_print_the_same_marker_before_the_panel_caption(self):
        doc = (r"\begin{figure}\begin{subfigure}{1em}\includegraphics{a.png}\caption{MNIST panel number one}\end{subfigure}"
               r"\begin{subfigure}{1em}\includegraphics{b.png}\caption{TFD panel number two}\end{subfigure}"
               r"\caption{Outer caption 1 words here.}\end{figure}")
        caps = ["MNIST panel number one", "TFD panel number two"]
        root = article([group(["(a)", "(b)"], "label", caps)])
        pdf = "Some text.\n(a) MNIST panel number one (b) TFD panel number two\nFigure 1: Outer caption 1 words here."
        self.assertTrue(self.check(root, doc, pdf)["ok"])
        swapped = article([group(["(b)", "(a)"], "label", caps)])
        res = self.check(swapped, doc, pdf)
        self.assertFalse(res["ok"])
        # the PDF witness alone: the source reading is silent here (labelformat), the PDF still contradicts the XML
        odd = doc.replace(r"\begin{figure}", r"\captionsetup[sub]{labelformat=simple}\begin{figure}")
        res = self.check(swapped, odd, pdf)
        self.assertFalse(res["ok"])
        self.assertTrue(any("the PDF prints" in w for p in res["data"]["failed"] for w in p["why"]), res["detail"])
        # a caption that occurs twice in the PDF text, or none: nothing is concluded
        twice = pdf + "\n(c) MNIST panel number one"
        self.assertTrue(self.check(article([group(["(a)", "(b)"], "label", caps)]), doc, twice)["ok"])


class MarkerMutations(unittest.TestCase):
    """The harness's mutations (tests/test_mutations.py) on a hand-built figure: panel_markers itself must fail."""

    def test_each_mutation_fails_the_check_on_label_and_caption_markers(self):
        import test_mutations as T
        for where, doc in (("label", None), ("caption", MINI)):
            grid = (r"\begin{figure}\begin{tabular}{ccc}\includegraphics{a.png}&\includegraphics{b.png}&\includegraphics{c.png}\\"
                    r"(a)&(b)&(c)\end{tabular}\caption{Outer caption 1 words here.}\end{figure}")
            src = doc or grid
            for name, fn in (("swap", T.m_swap_panel_markers), ("drop", T.m_drop_panel_marker), ("dup", T.m_duplicate_panel_marker)):
                for seed in range(4):
                    root = article([group(["(a)", "(b)", "(c)"], where)])
                    self.assertTrue(I.check_panel_markers(root, src)["ok"])
                    desc = fn(root, __import__("random").Random(seed))
                    self.assertTrue(desc, (where, name))
                    self.assertFalse(I.check_panel_markers(root, src)["ok"], (where, name, seed, desc))


# ---------------------------------------------------------------------------------------------------------------------
# a custom float with no number is a note


class Unnumbered(unittest.TestCase):
    CUSTOM = {"suppfigure": {"label": "Supplementary Figure", "counter": "suppfigure", "within": "section"}}

    def test_the_floats_without_a_number_are_named_by_environment(self):
        import links
        found = {"sf1": {"env": "suppfigure", "label": "Supplementary Figure", "number": "", "tag": "fig"},
                 "sf2": {"env": "suppfigure", "label": "Supplementary Figure", "number": "2.1", "tag": "fig"},
                 "sf3": {"env": "suppfigure", "label": "Supplementary Figure", "number": "", "tag": "fig"}}
        plans = {"suppfigure": "('section', 'thesection', True) (not numbered: 3 XML float(s) against 2 source caption(s))"}
        got = links.unnumbered_custom_floats(found, self.CUSTOM, plans)
        self.assertEqual(list(got), ["suppfigure"])
        self.assertEqual(got["suppfigure"]["floats"], ["sf1", "sf3"])
        self.assertIn("not numbered: 3 XML float(s) against 2 source caption(s)", got["suppfigure"]["why"])
        self.assertEqual(links.unnumbered_custom_floats({"sf2": found["sf2"]}, self.CUSTOM, plans), {})

    def test_links_main_path_reports_the_disagreement(self):
        import links
        flat = (r"\DeclareFloatingEnvironment[within=section,name={Supplementary Figure}]{suppfigure}"
                r"\begin{document}\section{One}\begin{suppfigure}\caption{First supplementary caption words}\end{suppfigure}"
                r"\begin{suppfigure}\caption{Second supplementary caption words}\end{suppfigure}\end{document}")
        xml = ("<sec id='s1'><label>1</label>"
               "<fig id='sf1'><caption><p>First supplementary caption words</p></caption></fig></sec>")
        root = etree.fromstring(f"<article><body>{xml}</body></article>")
        report: dict = {}
        from src.float_counters import source_counters
        sc = source_counters(flat, self.CUSTOM)
        _f, _t, found = links.split_custom_floats(list(root.iter("fig")), [], sc, self.CUSTOM, flat, None, report)
        self.assertEqual(found["sf1"]["number"], "")
        got = links.unnumbered_custom_floats(found, self.CUSTOM, report)
        self.assertEqual(got["suppfigure"]["floats"], ["sf1"])

    def test_status_shows_a_note_and_the_verdict_does_not_change(self):
        tmp = Path(tempfile.mkdtemp())
        pid = "9999.unnumbered"
        (tmp / pid / common.STAGE_DIRS["links"]).mkdir(parents=True)
        fake = lambda p: tmp / p  # noqa: E731
        patches = [mock.patch.object(common, "OUTPUT_DIR", tmp), mock.patch.object(common, "paper_dir", fake),
                   mock.patch.object(ledger, "paper_dir", fake), mock.patch.object(status, "paper_dir", fake)]
        for p in patches:
            p.start()
        try:
            before = status.decide(pid)
            self.assertFalse([n for n in before.get("notes", []) if "custom float" in n])
            (tmp / pid / common.STAGE_DIRS["links"] / "links.json").write_text(json.dumps({"float_numbering": {
                "unnumbered_custom_floats": {"suppfigure": {
                    "label": "Supplementary Figure", "counter": "suppfigure", "floats": ["fig7", "fig9"],
                    "why": "(not numbered: 3 XML float(s) against 2 source caption(s))"}}}}), encoding="utf-8")
            after = status.decide(pid)
            notes = [n for n in after["notes"] if "custom float" in n]
            self.assertEqual(len(notes), 1)
            self.assertIn("`suppfigure`", notes[0])
            self.assertIn("fig7", notes[0])
            self.assertIn("3 XML float(s) against 2 source caption(s)", notes[0])
            self.assertEqual((after["status"], after["reasons"]), (before["status"], before["reasons"]))
        finally:
            for p in patches:
                p.stop()
            shutil.rmtree(tmp)


# ---------------------------------------------------------------------------------------------------------------------
# the proof the behaviour is LaTeX's (Docker, off by default)


@unittest.skipUnless(os.environ.get("LATEX_JATS_DOCKER_TESTS") == "1" and shutil.which("docker") and shutil.which("pdftotext"),
                     "set LATEX_JATS_DOCKER_TESTS=1 (the latex-jats-tex Docker image and pdftotext) to compile the fixture")
class DockerProof(unittest.TestCase):
    def test_pdflatex_prints_the_letters_the_code_expects(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            doc = DOC.replace(r"\usepackage{graphicx}", r"\usepackage{graphicx}\usepackage{mwe}")
            for n in ("m", "t", "c", "v", "x", "y"):
                doc = doc.replace(f"{{{n}.png}}", "{example-image-a}")
            (tmp / "t.tex").write_text(doc, encoding="utf-8")
            subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{tmp}:/work", "-w", "/work", _tex_image(),
                            "sh", "-c", "pdflatex -interaction=nonstopmode t.tex >/dev/null; pdflatex -interaction=nonstopmode t.tex >/dev/null"],
                           capture_output=True, timeout=300)
            text = subprocess.run(["pdftotext", str(tmp / "t.pdf"), "-"], capture_output=True, text=True).stdout
            import re
            found = re.findall(r"\(([a-z])\) (MNIST|TFD|CIFAR|Conv|Again)", text)
            self.assertEqual([f[0] for f in found], ["a", "b", "c", "d", "a", "b"])
            self.assertEqual(re.findall(r"Figure (\d+):", text), ["1", "1", "2"])
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
