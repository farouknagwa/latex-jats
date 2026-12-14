"""CHK-04 hand-typed panel labels (minipage/parbox) vs walker fig-group labels."""
from __future__ import annotations

import copy
import json
import shutil
import sys
import unittest
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.float_counters import (  # noqa: E402
    format_panel_letter,
    subfloat_style,
)
from src.integrity import (  # noqa: E402
    _source_float_units,
    _source_panel_labels,
    _xml_panel_labels,
    check_float_units,
)
from src.layout import canonical_panel, is_panel_marker, panel_plain  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
OUTPUT = ROOT / "data" / "output"
PAPERS = ["1406.2661v1", "1406.2661v1_authorheads", "1409.0473v7", "2610.35187v1", "2610.35037v1", "2106.09685v2", "1801.00862v3"]


def _flat(pid: str) -> str:
    return (OUTPUT / pid / "01_sources" / "main_flat.tex").read_text(encoding="utf-8")


def _root(pid: str):
    return etree.parse(
        str(OUTPUT / pid / f"{pid}.xml"),
        etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True),
    ).getroot()


class PanelHelpers(unittest.TestCase):
    def test_panel_plain_layout_and_font(self):
        self.assertEqual(panel_plain("\\centering\n (a)"), "(a)")
        self.assertEqual(panel_plain("\\bfseries (a)"), "(a)")
        self.assertEqual(panel_plain("\\quad (a)"), "(a)")
        self.assertEqual(panel_plain("a)"), "a)")
        self.assertEqual(panel_plain("( a )"), "( a )")
        self.assertEqual(canonical_panel(panel_plain("( a )")), "(a)")
        self.assertEqual(panel_plain("(A)"), "(A)")
        self.assertEqual(panel_plain("\\textbf{(a)}"), "(a)")
        self.assertEqual(panel_plain("a cat sat"), "a cat sat")

    def test_label_stripped_before_layout_names(self):
        self.assertEqual(panel_plain("\\centering\\label{fig:a}(a)"), "(a)")
        self.assertEqual(panel_plain("\\nocite{x}(a)"), "(a)")

    def test_is_panel_marker_does_not_strip_tags(self):
        self.assertTrue(is_panel_marker("(a)"))
        self.assertTrue(is_panel_marker("a)"))
        self.assertTrue(is_panel_marker("( a )"))
        self.assertFalse(is_panel_marker("<bold>(a)</bold>"))
        self.assertFalse(is_panel_marker("a cat"))
        self.assertFalse(is_panel_marker("a )"))  # not canonicalised here

    def test_canonical_then_marker(self):
        self.assertEqual(canonical_panel("( a )"), "(a)")
        self.assertEqual(canonical_panel("a )"), "a)")
        self.assertTrue(is_panel_marker(canonical_panel("a )")))
        self.assertTrue(is_panel_marker(canonical_panel("( a )")))


class SourcePanels(unittest.TestCase):
    def test_tabular_grid_source_panel_labels(self):
        tex = (
            r"\begin{tabular}{cc}"
            r"\includegraphics{a.png} & \includegraphics{b.png} \\"
            r"a) & b) \\"
            r"\includegraphics{c.png} & \includegraphics{d.png} \\"
            r"c) & d)"
            r"\end{tabular}"
        )
        self.assertEqual(_source_panel_labels(tex, "figure"), ["a)", "b)", "c)", "d)"])

    def test_parbox_text_vs_image(self):
        tex_ok = r"\parbox[t]{0.3\textwidth}{\centering (b)}"
        self.assertEqual(_source_panel_labels(tex_ok, "figure"), ["(b)"])
        tex_img = r"\parbox{0.3\textwidth}{\includegraphics{x.pdf}}"
        self.assertEqual(_source_panel_labels(tex_img, "figure"), [])

    def test_table_and_algorithm_ignored(self):
        mini = r"\begin{minipage}{1em}(a)\end{minipage}"
        self.assertEqual(_source_panel_labels(mini, "table"), [])
        self.assertEqual(_source_panel_labels(mini, "algorithm"), [])
        self.assertEqual(_source_panel_labels(mini, "figure"), ["(a)"])

    def test_1406_tabular_grids_have_panel_labels(self):
        if not (OUTPUT / "1406.2661v1" / "01_sources" / "main_flat.tex").is_file():
            self.skipTest("1406 flat missing")
        units = _source_float_units(_flat("1406.2661v1"))
        fig_panels = [_source_panel_labels(u["body"], u["kind"]) for u in units if "figure" in (u["kind"] or "")]
        self.assertIn(["(a)", "(b)", "(c)", "(d)"], fig_panels)
        self.assertIn(["a)", "b)", "c)", "d)"], fig_panels)

    def test_1409_fig3_abcd(self):
        if not (OUTPUT / "1409.0473v7" / "01_sources" / "main_flat.tex").is_file():
            self.skipTest("1409 flat missing")
        units = _source_float_units(_flat("1409.0473v7"))
        found = [_source_panel_labels(u["body"], u["kind"]) for u in units]
        self.assertIn(["(a)", "(b)", "(c)", "(d)"], found)


class XmlAndCheck(unittest.TestCase):
    def test_canonical_source_matches_xml(self):
        xml = (
            b"<article><body><fig-group id='fig1'>"
            b"<caption><p>Hello there unique caption zzq</p></caption>"
            b"<fig><label>(a)</label></fig>"
            b"</fig-group></body></article>"
        )
        root = etree.fromstring(xml)
        flat = (
            r"\begin{figure}\begin{minipage}{1em}( a )\end{minipage}"
            r"\caption{Hello there unique caption zzq}\end{figure}"
        )
        r = check_float_units(root, flat, cells_as_error=True)
        self.assertTrue(r["ok"], r)
        self.assertEqual(_xml_panel_labels(root.find(".//{*}fig-group")), ["(a)"])

    def test_check_ok_on_tool_papers(self):
        for pid in PAPERS:
            xml = OUTPUT / pid / f"{pid}.xml"
            flat_p = OUTPUT / pid / "01_sources" / "main_flat.tex"
            if not (xml.is_file() and flat_p.is_file()):
                continue
            st = OUTPUT / pid / "16_status" / "status.json"
            if st.is_file():
                status = json.loads(st.read_text(encoding="utf-8")).get("status")
                if status and status != "ACCEPTED":
                    continue
            r = check_float_units(_root(pid), _flat(pid), cells_as_error=True)
            self.assertTrue(r["ok"], f"{pid}: {r}")

    def test_1409_sweep_empty_swap_drop(self):
        pid = "1409.0473v7"
        if not (OUTPUT / pid / f"{pid}.xml").is_file():
            self.skipTest("1409 xml missing")
        flat = _flat(pid)
        base = _root(pid)
        self.assertTrue(check_float_units(base, flat, cells_as_error=True)["ok"])
        group = None
        for g in base.findall(".//{*}fig-group"):
            labs = [f.find("{*}label") for f in g.findall("{*}fig")]
            labs = [l for l in labs if l is not None and (l.text or "").strip()]
            if len(labs) >= 2:
                group, labels = g, labs
                break
        self.assertIsNotNone(group)
        for lab in labels:
            root = copy.deepcopy(base)
            fid = lab.getparent().get("id")
            hit = None
            for fig in root.findall(".//{*}fig-group/{*}fig"):
                if fig.get("id") == fid:
                    hit = fig.find("{*}label")
                    break
            hit.text = ""
            r = check_float_units(root, flat, cells_as_error=True)
            self.assertFalse(r["ok"], f"empty {fid} not caught")
            self.assertTrue(any(p.get("panel_labels") for p in r["data"]["float_units_failed"]))

        root = copy.deepcopy(base)
        pair = []
        for fig in root.findall(".//{*}fig-group/{*}fig"):
            lab = fig.find("{*}label")
            if lab is not None and (lab.text or "").strip():
                pair.append(lab)
                if len(pair) == 2:
                    break
        pair[0].text, pair[1].text = pair[1].text, pair[0].text
        r = check_float_units(root, flat, cells_as_error=True)
        self.assertFalse(r["ok"], "swap not caught")

        root = copy.deepcopy(base)
        g = root.find(".//{*}fig-group")
        child = g.find("{*}fig")
        g.remove(child)
        r = check_float_units(root, flat, cells_as_error=True)
        self.assertFalse(r["ok"], "drop sub-fig not caught")

    def test_unpaired_source_float_with_panels(self):
        xml = b"<article><body><p>no floats here</p></body></article>"
        root = etree.fromstring(xml)
        flat = (
            r"\begin{figure}\begin{minipage}{1em}(a)\end{minipage}"
            r"\caption{Unique orphan panel caption qvxz}\end{figure}"
        )
        r = check_float_units(root, flat, cells_as_error=True)
        self.assertFalse(r["ok"])
        self.assertTrue(
            any(p.get("why") == "no xml float for panel labels" for p in r["data"]["float_units_failed"])
        )

    def test_walker_1409_fig3_labels_on_disk(self):
        pid = "1409.0473v7"
        xml = OUTPUT / pid / f"{pid}.xml"
        if not xml.is_file():
            self.skipTest("1409 xml missing")
        root = _root(pid)
        labs = []
        for fig in root.findall(".//{*}fig[@id]"):
            if (fig.get("id") or "").startswith("fig3-"):
                lab = fig.find("{*}label")
                labs.append((fig.get("id"), (lab.text or "").strip() if lab is not None else ""))
        self.assertEqual(
            labs,
            [("fig3-a", "(a)"), ("fig3-b", "(b)"), ("fig3-c", "(c)"), ("fig3-d", "(d)")],
        )


@unittest.skipUnless(shutil.which("pandoc"), "pandoc not installed")
class WalkerPanelRegression(unittest.TestCase):
    def _walk(self, body: str) -> str:
        from src.jats_walk import Context, WalkResult, Walker
        from src.pandoc_ast import parse_latex

        doc = (
            "\\documentclass{article}\\usepackage{graphicx}\\begin{document}\n"
            + body
            + "\n\\end{document}"
        )
        ast = parse_latex(doc)
        xml = Walker(
            Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={}),
            WalkResult(),
        ).body(ast["blocks"])
        return xml

    def test_plain_markers_become_fig_labels(self):
        body = r"""
\begin{figure}
\begin{minipage}{0.4\textwidth}\includegraphics{x.pdf}\end{minipage}
\begin{minipage}{0.4\textwidth}\includegraphics{y.pdf}\end{minipage}
\begin{minipage}{0.4\textwidth}\centering (a)\end{minipage}
\begin{minipage}{0.4\textwidth}\centering (b)\end{minipage}
\caption{Two panels.}
\end{figure}
"""
        xml = self._walk(body)
        self.assertIn("<label>(a)</label>", xml)
        self.assertIn("<label>(b)</label>", xml)

    def test_textbf_stays_caption_bold_not_label(self):
        body = r"""
\begin{figure}
\begin{minipage}{0.4\textwidth}\includegraphics{x.pdf}\end{minipage}
\begin{minipage}{0.4\textwidth}\includegraphics{y.pdf}\end{minipage}
\begin{minipage}{0.4\textwidth}\textbf{(a)}\end{minipage}
\begin{minipage}{0.4\textwidth}\textbf{(b)}\end{minipage}
\caption{Two bold panels unique zzq.}
\end{figure}
"""
        xml = self._walk(body)
        self.assertNotIn("<label>(a)</label>", xml)
        self.assertNotIn("<label>(b)</label>", xml)
        self.assertIn("<bold>(a)</bold>", xml)
        self.assertIn("<p><bold>(a)</bold></p>", xml)
        wrap = (
            '<article xmlns:xlink="http://www.w3.org/1999/xlink">'
            f"<body>{xml}</body></article>"
        )
        root = etree.fromstring(wrap)
        flat = (
            r"\begin{figure}"
            r"\begin{minipage}{0.4\textwidth}\includegraphics{x.pdf}\end{minipage}"
            r"\begin{minipage}{0.4\textwidth}\includegraphics{y.pdf}\end{minipage}"
            r"\begin{minipage}{0.4\textwidth}\textbf{(a)}\end{minipage}"
            r"\begin{minipage}{0.4\textwidth}\textbf{(b)}\end{minipage}"
            r"\caption{Two bold panels unique zzq.}"
            r"\end{figure}"
        )
        r = check_float_units(root, flat, cells_as_error=True)
        self.assertTrue(r["ok"], r)

    def test_tabular_image_grid_becomes_fig_group(self):
        body = r"""
\begin{figure}
\begin{tabular}{cc}
 \includegraphics{mnist.png} & \includegraphics{tfd.png} \\
 a) & b) \\
 \includegraphics{cifar.png} & \includegraphics{conv.png} \\
 c) & d)
\end{tabular}
\caption{Visualization of samples from the model.}
\end{figure}
"""
        xml = self._walk(body)
        self.assertIn("<fig-group", xml)
        self.assertIn("<graphic", xml)
        self.assertNotIn("<table-wrap", xml)
        self.assertNotIn("inline-graphic", xml)
        self.assertIn("<label>a)</label>", xml)
        self.assertIn("<label>b)</label>", xml)
        self.assertIn("<label>c)</label>", xml)
        self.assertIn("<label>d)</label>", xml)

    def test_tabular_dots_column_not_a_panel(self):
        body = r"""
\begin{figure}
\begin{tabular}{ccccc}
\includegraphics{a.pdf} & \includegraphics{b.pdf} & \includegraphics{c.pdf} &
\dots & \includegraphics{d.pdf} \\
(a) & (b) & (c) & & (d)
\end{tabular}
\caption{Training cartoon.}
\end{figure}
"""
        xml = self._walk(body)
        self.assertIn("<fig-group", xml)
        self.assertEqual(xml.count('fig-type="subfigure"'), 4)
        self.assertIn("<label>(a)</label>", xml)
        self.assertIn("<label>(d)</label>", xml)
        self.assertNotIn("<table-wrap", xml)

    def test_numeric_table_inside_figure_stays_table(self):
        body = r"""
\begin{figure}
\begin{tabular}{cc}
 Accuracy & 0.91 \\
 Loss & 0.12
\end{tabular}
\caption{A real data table inside a figure.}
\end{figure}
"""
        xml = self._walk(body)
        self.assertIn("<table-wrap", xml)
        self.assertNotIn("<fig-group", xml)
        self.assertIn("Accuracy", xml)

    def _walk_doc(self, doc: str) -> str:
        from src.jats_walk import Context, WalkResult, Walker
        from src.pandoc_ast import parse_latex

        ast = parse_latex(doc)
        xml = Walker(
            Context(
                tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={},
                subfig_style=subfloat_style(doc),
            ),
            WalkResult(),
        ).body(ast["blocks"])
        return xml

    def test_subcaption_env_gets_counter_letters(self):
        doc = r"""
\documentclass{article}\usepackage{graphicx,subcaption}\begin{document}
\begin{figure}
\begin{subfigure}{.45\linewidth}\includegraphics{a.pdf}\caption{Train}\label{fig:a}\end{subfigure}
\begin{subfigure}{.45\linewidth}\includegraphics{b.pdf}\caption{Test}\end{subfigure}
\caption{Loss curves unique zzqsubcap.}
\end{figure}
\end{document}
"""
        xml = self._walk_doc(doc)
        wrap = (
            '<article xmlns:xlink="http://www.w3.org/1999/xlink">'
            f"<body>{xml}</body></article>"
        )
        root = etree.fromstring(wrap)
        labs = [l.text for l in root.findall(".//{*}fig[@fig-type='subfigure']/{*}label")]
        self.assertEqual(labs, ["(a)", "(b)"])
        self.assertEqual(
            [p.text for p in root.findall(".//{*}fig[@fig-type='subfigure']/{*}caption/{*}p")],
            ["Train", "Test"],
        )
        r = check_float_units(root, doc, cells_as_error=True)
        self.assertTrue(r["ok"], r)

    def test_thesubfigure_roman(self):
        doc = r"""
\documentclass{article}\usepackage{graphicx,subcaption}
\renewcommand{\thesubfigure}{\Roman{subfigure}}
\begin{document}
\begin{figure}
\begin{subfigure}{.45\linewidth}\includegraphics{a.pdf}\caption{Train}\end{subfigure}
\begin{subfigure}{.45\linewidth}\includegraphics{b.pdf}\caption{Test}\end{subfigure}
\caption{Roman panels unique zzqrom.}
\end{figure}
\end{document}
"""
        xml = self._walk_doc(doc)
        wrap = (
            '<article xmlns:xlink="http://www.w3.org/1999/xlink">'
            f"<body>{xml}</body></article>"
        )
        root = etree.fromstring(wrap)
        labs = [l.text for l in root.findall(".//{*}fig[@fig-type='subfigure']/{*}label")]
        self.assertEqual(labs, ["(I)", "(II)"])
        r = check_float_units(root, doc, cells_as_error=True)
        self.assertTrue(r["ok"], r)

    def test_unknown_thesubfigure_does_not_invent(self):
        doc = r"""
\documentclass{article}\usepackage{graphicx,subcaption}
\renewcommand{\thesubfigure}{\thefigure.\alph{subfigure}}
\begin{document}
\begin{figure}
\begin{subfigure}{.45\linewidth}\includegraphics{a.pdf}\caption{Train}\end{subfigure}
\begin{subfigure}{.45\linewidth}\includegraphics{b.pdf}\caption{Test}\end{subfigure}
\caption{Unknown format unique zzqunk.}
\end{figure}
\end{document}
"""
        xml = self._walk_doc(doc)
        self.assertNotIn("<label>(a)</label>", xml)
        self.assertNotIn("<label>(b)</label>", xml)
        wrap = (
            '<article xmlns:xlink="http://www.w3.org/1999/xlink">'
            f"<body>{xml}</body></article>"
        )
        root = etree.fromstring(wrap)
        r = check_float_units(root, doc, cells_as_error=True)
        self.assertTrue(r["ok"], r)

    def test_minipage_without_markers_stays_unlabeled(self):
        body = r"""
\begin{figure}
\begin{minipage}{0.4\textwidth}\includegraphics{x.pdf}\end{minipage}
\begin{minipage}{0.4\textwidth}\includegraphics{y.pdf}\end{minipage}
\caption{Two panels unique zzqmini.}
\end{figure}
"""
        xml = self._walk(body)
        self.assertIn("<fig-group", xml)
        self.assertNotIn("<label>(a)</label>", xml)
        self.assertNotIn("<label>(b)</label>", xml)


class SubfloatStyle(unittest.TestCase):
    def test_default_alph(self):
        self.assertEqual(subfloat_style(r"\begin{document}x\end{document}"), "alph")
        self.assertEqual(format_panel_letter(1, "alph"), "(a)")
        self.assertEqual(format_panel_letter(2, "alph"), "(b)")

    def test_roman_and_unknown(self):
        src = r"\renewcommand{\thesubfigure}{\Roman{subfigure}}"
        self.assertEqual(subfloat_style(src), "Roman")
        self.assertEqual(format_panel_letter(1, "Roman"), "(I)")
        self.assertEqual(format_panel_letter(2, "Roman"), "(II)")
        unk = r"\renewcommand{\thesubfigure}{\thefigure.\alph{subfigure}}"
        self.assertEqual(subfloat_style(unk), "unknown")
        self.assertEqual(format_panel_letter(1, "unknown"), "")

    def test_comment_ignored_last_wins(self):
        src = (
            "% \\renewcommand{\\thesubfigure}{\\Roman{subfigure}}\n"
            "\\renewcommand{\\thesubfigure}{\\Alph{subfigure}}"
        )
        self.assertEqual(subfloat_style(src), "Alph")

    def test_expected_package_labels(self):
        body = (
            r"\begin{subfigure}{.4\linewidth}\includegraphics{a}\caption{Train}\end{subfigure}"
            r"\begin{subfigure}{.4\linewidth}\includegraphics{b}\caption{Test}\end{subfigure}"
        )
        self.assertEqual(_source_panel_labels(body, "figure", style="unknown"), [])
        self.assertEqual(
            _source_panel_labels(body, "figure", style="alph"),
            ["(a)", "(b)"],
        )
        mini = r"\begin{minipage}{1em}(a)\end{minipage}"
        self.assertEqual(_source_panel_labels(mini, "figure"), ["(a)"])


class PanelLettersReview1214(unittest.TestCase):
    """REVIEW_2026-12-14 N5: letters only where LaTeX prints them; never invented."""

    def _walk_labels(self, doc: str) -> list:
        from src.jats_walk import Context, WalkResult, Walker
        from src.pandoc_ast import parse_latex
        xml = Walker(Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={},
                             subfig_style=subfloat_style(doc)), WalkResult()).body(parse_latex(doc)["blocks"])
        root = etree.fromstring(f'<article xmlns:xlink="http://www.w3.org/1999/xlink"><body>{xml}</body></article>')
        return root, [lab.text for lab in root.findall(".//{*}fig[@fig-type='subfigure']/{*}label")]

    def test_first_uncaptioned_panel_prints_nothing(self):
        doc = (r"\documentclass{article}\usepackage{graphicx,subcaption}\begin{document}\begin{figure}"
               r"\begin{subfigure}{.3\linewidth}\includegraphics{a.pdf}\end{subfigure}"
               r"\begin{subfigure}{.3\linewidth}\includegraphics{b.pdf}\caption{Bee}\end{subfigure}"
               r"\begin{subfigure}{.3\linewidth}\includegraphics{c.pdf}\caption{Cee}\end{subfigure}"
               r"\caption{Three panels unique zzqfirst.}\end{figure}\end{document}")
        root, labs = self._walk_labels(doc)
        self.assertEqual(labs, ["(a)", "(b)"])
        self.assertTrue(check_float_units(root, doc, cells_as_error=True)["ok"])

    def test_label_changes_defer(self):
        for setting in (r"\captionsetup[sub]{labelformat=simple}", r"\captionsetup[subfigure]{labelformat=empty}",
                        r"\usepackage[labelformat=brace]{subcaption}"):
            self.assertEqual(subfloat_style(setting + r"\begin{document}\end{document}"), "unknown", setting)
        self.assertEqual(subfloat_style(r"\begin{figure}\ContinuedFloat\end{figure}"), "unknown")
        star = r"\begin{subfigure}{1em}\caption*{x}\end{subfigure}"
        self.assertEqual(subfloat_style(star), "unknown")
        self.assertEqual(subfloat_style(r"\begin{subfigure}{1em}\caption{}\end{subfigure}"), "unknown")
        doc = (r"\documentclass{article}\usepackage{graphicx,subcaption}\captionsetup[sub]{labelformat=simple}"
               r"\begin{document}\begin{figure}"
               r"\begin{subfigure}{.4\linewidth}\includegraphics{a.pdf}\caption{Train}\end{subfigure}"
               r"\begin{subfigure}{.4\linewidth}\includegraphics{b.pdf}\caption{Test}\end{subfigure}"
               r"\caption{Simple labels unique zzqsimple.}\end{figure}\end{document}")
        self.assertEqual(self._walk_labels(doc)[1], [])

    def test_per_type_style(self):
        src = r"\renewcommand\thesubtable{\Roman{subtable}}"
        self.assertEqual(subfloat_style(src, "figure"), "alph")
        self.assertEqual(subfloat_style(src, "table"), "Roman")
        self.assertEqual(subfloat_style(r"\def\thesubfigure{\Alph{subfigure}}", "figure"), "Alph")
        self.assertEqual(subfloat_style(r"\def\thesubfigure{\Alph{subfigure}}", "table"), "alph")

    def test_check_reads_source_independently(self):
        styles = {"figure": "alph", "table": "Roman"}
        body = (r"\subfloat{\includegraphics{a}}\subfloat[]{\includegraphics{b}}"
                r"\subfloat[Cap]{\includegraphics{c}}\subcaptionbox*{x}{\includegraphics{d}}"
                r"\subcaptionbox{Box}{\includegraphics{e}}")
        self.assertEqual(_source_panel_labels(body, "figure", style=styles), ["(a)", "(b)", "(c)"])
        mixed = (r"\begin{subfigure}{1em}\includegraphics{a}\end{subfigure}"
                 r"\begin{subfigure}{1em}\includegraphics{b}\caption{B}\end{subfigure}"
                 r"\begin{subtable}{1em}\begin{tabular}{c}x\end{tabular}\caption{T}\end{subtable}"
                 r"\begin{subfigure}{1em}\includegraphics{c}\caption*{C}\end{subfigure}")
        self.assertEqual(_source_panel_labels(mixed, "figure", style=styles), ["(a)", "(I)"])
        self.assertEqual(_source_panel_labels(mixed, "figure", style={"figure": "alph", "table": "unknown"}), [])


if __name__ == "__main__":
    unittest.main()
