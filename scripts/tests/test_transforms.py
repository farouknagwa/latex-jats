"""Unit tests of the deterministic LaTeX/MathML rewrites (no model calls, no data/output).

Run from the project root:  python3 -B -m unittest discover -s scripts/tests -v
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from formulas import MML, fix_empty_bases  # noqa: E402
from normalize import apply_edits, longtable_heads  # noqa: E402
from src.drawings import _spans  # noqa: E402
from src.latexfix import algorithms, ce_to_text, mhchem  # noqa: E402


def mml(inner: str):
    return etree.fromstring(f'<math xmlns="{MML}">{inner}</math>')


class EmptyBases(unittest.TestCase):
    def test_attaches_to_previous(self):
        m = mml("<mi>e</mi><mspace/><msup><mrow/><mi>a</mi></msup>")
        self.assertEqual(fix_empty_bases(m), 1)
        sup = m.find(f"{{{MML}}}msup")
        self.assertEqual("".join(sup[0].itertext()), "e")
        self.assertEqual(len(m), 1)

    def test_prescript(self):
        m = mml("<msup><mrow/><mn>14</mn></msup><mi>C</mi>")
        self.assertEqual(fix_empty_bases(m), 1)
        self.assertIsNotNone(m.find(f"{{{MML}}}mmultiscripts/{{{MML}}}mprescripts"))

    def test_untouched(self):
        self.assertEqual(fix_empty_bases(mml("<msup><mi>x</mi><mn>2</mn></msup>")), 0)


class Longtable(unittest.TestCase):
    def test_repeats_dropped(self):
        body = (r"\begin{longtable}{ll}A&B\\ \endfirsthead C&D\\ \endhead F\\ \endfoot L\\ \endlastfoot "
                r"x&y\\ \end{longtable}")
        drops = []
        out = longtable_heads(body, drops)
        self.assertIn("A&B", out)
        self.assertNotIn("C&D", out)
        self.assertIn("L", out)
        self.assertNotIn("F\\", out)
        self.assertTrue(drops)


class Algorithms(unittest.TestCase):
    SRC = r"""\begin{algorithm}[t]\caption{Train}\label{alg:t}
\begin{algorithmic}[1]
\State $x \gets 0$ \Comment{init}
\For{$i=1$ to $n$}
\If{$x>0$}
\State update
\EndIf
\EndFor
\State \Return $x$
\end{algorithmic}\end{algorithm}"""

    def test_caption_to_title_and_list(self):
        out = algorithms(self.SRC)
        self.assertTrue(out.startswith(r"\begin{algorithm}[Train]\label{alg:t}"))
        self.assertIn(r"\begin{itemize}", out)
        self.assertIn(r"\item \jatsalgline{3:} \textbf{if} $x>0$ \textbf{then}", out)
        self.assertIn(r"\item \jatsalgline{4:} update", out)
        self.assertIn(r"\triangleright", out)
        self.assertNotIn("\\item \n", out)


class Mhchem(unittest.TestCase):
    def test_formulas(self):
        self.assertEqual(ce_to_text("H2O"), r"H\textsubscript{2}O")
        self.assertIn(r"\textsuperscript{2−}", ce_to_text("SO4^2-"))
        self.assertIn("→", mhchem(r"\ce{2H2 + O2 -> 2H2O}"))
        self.assertTrue(mhchem(r"\ce{2H2}").startswith("2H"))


class Drawings(unittest.TestCase):
    def test_spans(self):
        body = r"a \begin{tikzpicture}\draw (0,0)--(1,1);\end{tikzpicture} b \chemfig{*6(-=-=-=)} c"
        kinds = [k for _s, _e, k in _spans(body)]
        self.assertEqual(kinds, ["tikzpicture", "chemfig"])


class ApplyEdits(unittest.TestCase):
    def test_outer_region_wins_over_inner_definition(self):
        # regression (2104.09864): \providecommand inside an inlined .bbl kept thebibliography in the body
        body = "A \\begin{thebibliography}{1} \\providecommand{\\x}{y} \\bibitem{k} K \\end{thebibliography} B"
        bib = (body.index("\\begin"), body.index("} B") + 1)
        d = body.index("\\providecommand")
        edits = [bib + ("",), (d, d + len("\\providecommand{\\x}{y}"), "")]
        self.assertEqual(apply_edits(body, edits), "A  B")

    def test_disjoint_edits_all_applied(self):
        self.assertEqual(apply_edits("abcdef", [(0, 1, "X"), (3, 4, "Y")]), "XbcYef")


class CellOptions(unittest.TestCase):
    def test_makecell_alignment_is_not_a_word(self):
        # regression (2104.09864): \makecell[c]{Model} made the body check demand the word "c"
        from src.texutil import tex_words
        self.assertNotIn("c", tex_words(r"\makecell[c]{Model} & x"))
        self.assertIn("model", tex_words(r"\makecell[c]{Model}"))


class DisplayEnv(unittest.TestCase):
    def test_cases_alone_gets_delimiters(self):
        # regression (2104.09864): a display formula that is just \begin{cases} went to pandoc bare
        from formulas import formula_latex, pandoc_batch
        from src.texutil import tex_delims
        tex = "\\begin{cases} a &= b \\\\ c &= d \\end{cases}"
        self.assertEqual(tex_delims(tex, True), "$$")
        self.assertEqual(formula_latex(tex, True), "\\[" + tex + "\\]")
        self.assertEqual(tex_delims("\\begin{align*} a \\end{align*}", True), "")
        self.assertIn("t", pandoc_batch([("t", tex, True)]))


class ColumnTypesSubequations(unittest.TestCase):
    # regression (1512.03385): "#1" of a body \newcolumntype stopped pandoc; x{42} is a custom column
    def test_custom_columns_expanded(self):
        from src.latexfix import column_types
        t = ("\\newcolumntype{x}[1]{>{\\centering}p{#1pt}}\n\\newcolumntype{y}{>{\\centering}p{16pt}}\n"
             "\\begin{tabular}{l|x{42}|c y}a\\end{tabular}")
        got = column_types(t)
        self.assertNotIn("newcolumntype", got)
        self.assertIn("\\begin{tabular}{l|>{\\centering}p{42pt}|c >{\\centering}p{16pt}}", got)

    def test_subequations_unwrapped(self):
        # regression (2104.09864): the align inside subequations was never placed
        from src.latexfix import subequations
        self.assertNotIn("subequations", subequations("\\begin{subequations} X \\end{subequations}"))

    def test_align_rows_and_subequation_letters(self):
        # regression (2104.09864): align rows each take a number; subequations print 26a, 26b
        from normalize import Tokens, protect
        from src.latexfix import subequations
        t = ("\\begin{equation}x\\end{equation}" + subequations(
            "\\begin{subequations}\\begin{align}a\\label{r1}\\\\ b\\label{r2}\\end{align}\\end{subequations}")
             + "\\begin{align}c\\\\ d\\nonumber\\\\ e\\label{r3}\\end{align}\\begin{equation}f\\end{equation}")
        tok = Tokens()
        out = protect(t, tok, {}, "body")
        self.assertNotIn("SUBEQ", out)
        disp = [d for d in tok.items.values() if d["kind"] == "DISP"]
        self.assertEqual([d["tags"] for d in disp], [["(1)"], ["(2a)", "(2b)"], ["(3)", "(4)"], ["(5)"]])
        self.assertEqual(disp[1]["label_tags"], {"r1": "(2a)", "r2": "(2b)"})
        self.assertEqual(disp[2]["label_tags"], {"r3": "(4)"})

    def test_delimiter_macros_expanded_before_scan(self):
        # regression (2001.08361): \be..\ee left the equation unscanned and its \label unplaced
        from normalize import Tokens, protect
        from src.texutil import Macro
        macros = {"be": Macro("be", 0, None, "\\begin{equation}", ""), "ee": Macro("ee", 0, None, "\\end{equation}", "")}
        tok = Tokens()
        out = protect("\\be x=1 \\label{a} \\ee", tok, macros, "body")
        self.assertIn("XJATSDISP", out)
        self.assertNotIn("XJATSLABEL", out)

    def test_centering_environment(self):
        # regression (2001.08361): a figure body inside \begin{centering} went raw and became a fig in a fig
        from normalize import Tokens, protect
        out = protect("\\begin{figure}\\begin{centering}\\includegraphics{a}\\end{centering}\\end{figure}",
                      Tokens(), {}, "body")
        self.assertNotIn("{centering}", out)
        self.assertIn("\\centering", out)

    def test_fontsize_and_multirow_marker_are_not_words(self):
        # regression (1512.03385): \fontsize{6pt}{1pt}\selectfont stayed raw; "1em" and XJATSRS03X counted as words
        from body import content_words
        from normalize import Tokens, protect
        from src.texutil import tex_words
        self.assertNotIn("fontsize", protect("\\fontsize{6pt}{1pt}\\selectfont{bike} x", Tokens(), {}, "body"))
        self.assertEqual(tex_words("\\fontsize{6.5pt}{1em} bike"), tex_words("bike"))
        self.assertEqual(content_words("XJATSRS03X conv"), tex_words("conv"))

    def test_numberwithin_section(self):
        # regression (2001.08361): \numberwithin{equation}{section} prints (1.1), (1.2), (2.1)
        from normalize import Tokens, protect
        tok = Tokens()
        tok.eq_within = 1
        h1 = tok.add("HEAD", {"label": "1", "level": 1})
        h2 = tok.add("HEAD", {"label": "2", "level": 1})
        eq = "\\begin{equation}x\\end{equation}"
        protect(f"{h1} {eq} {eq} {h2} {eq}", tok, {}, "body")
        self.assertEqual([d["tags"] for d in tok.items.values() if d["kind"] == "DISP"], [["(1.1)"], ["(1.2)"], ["(2.1)"]])

    def test_bbl_setup_and_braced_acronym(self):
        from inventory import BBL_SETUP
        from src.texutil import tex_words
        b = "\\begin{thebibliography}{9}\n\\ifx\\csname urlstyle\\endcsname\\relax\\fi\n\\bibitem{k} A."
        self.assertNotIn("urlstyle", BBL_SETUP.sub(r"\\1", b))
        self.assertIn("iwp2005", tex_words("({IWP}2005)"))

    def test_penalty_and_braced_number_list(self):
        from src.texutil import tex_words
        w = tex_words("rates {2,3,4,5}e-5, 21:\\penalty0 140")
        self.assertIn("5e", w)
        self.assertNotIn("0", w)
        self.assertNotIn("e", w)
        self.assertEqual(tex_words("a \\setlength\\itemsep{0.5em} b \\\\[0.5ex] c"), tex_words("a b c"))

    def test_inventory_short_captions_and_body_defs(self):
        from inventory import count_captions, drop_short_captions
        self.assertEqual(drop_short_captions("\\caption[Short]{Long}"), "\\caption{Long}")
        self.assertEqual(count_captions("\\caption[s]{\n\\label{f}}"), 0)

    def test_inventory_counts_footnotetext(self):
        import inventory
        src = Path(inventory.__file__).read_text(encoding="utf-8")
        self.assertIn("footnote(?:text)?", src)

    def test_adjustwidth_is_layout(self):
        from normalize import PRE_REPLACE
        from src.texutil import tex_words
        src = "\\begin{adjustwidth}{-.8in}{-.8in} Model \\end{adjustwidth}"
        out = src
        for pattern, repl in PRE_REPLACE:
            out = pattern.sub(repl, out)
        self.assertNotIn("adjustwidth", out)
        self.assertEqual(dict(tex_words(src)), {"model": 1})

    def test_macro_with_math_expanded_before_scan(self):
        from src.texutil import collect_macros, expand_delim_macros
        m = collect_macros("\\newcommand{\\blocka}[2]{\\multirow{3}{*}{\\(x_{#1}\\)}} "
                           "\\newcommand{\\ve}[1]{\\mathbf{#1}} \\newcommand{\\sp}{a\\\\[2pt]b}")[0]
        out = expand_delim_macros("\\blocka{64}{2} \\ve{x} \\sp", m)
        self.assertIn("\\(x_{64}\\)", out)
        self.assertIn("\\ve{x}", out)
        self.assertIn("\\sp", out)

    def test_counterwithin_section_numbers_floats(self):
        # regression (2005.14165): \\counterwithin{figure}{section} prints Figure 3.1, not Figure 5
        import importlib
        from lxml import etree
        links = importlib.import_module("links")
        root = etree.fromstring('<body><sec id="s1"><label>1</label><fig id="f1"/></sec>'
                                '<sec id="s3"><label>3</label><sec id="s31"><label>3.1</label><fig id="f2"/></sec>'
                                '<fig id="f3"/></sec></body>')
        figs = list(root.iter("fig"))
        self.assertEqual(links.within_section_numbers(figs, "figure", "\\counterwithin{figure}{section}"),
                         {"f1": "1.1", "f2": "3.1", "f3": "3.2"})
        self.assertIsNone(links.within_section_numbers(figs, "figure", ""))
        # review 2026-12-14 N1: \thesection prefix without a reset keeps ONE running counter
        running = r"\renewcommand{\thefigure}{\thesection.\arabic{figure}}"
        self.assertEqual(links.within_section_numbers(figs, "figure", running, ["1", "2", "3"]),
                         {"f1": "1.1", "f2": "3.2", "f3": "3.3"})
        self.assertIsNone(links.within_section_numbers(figs, "figure", running))  # counter unknown: model

    def test_stacked_cells_keep_words(self):
        # regression (2005.14165): pandoc dropped \shortstack{.. \\ ..} cells and their formulas
        from src.latexfix import stacked_cells
        self.assertEqual(stacked_cells(r"a & \shortstack{X to \\ control ($p$)} & \makecell[l]{u\\[2pt] \textbf{v}} \\ x"),
                         r"a & {X to   control ($p$)} & {u  \textbf{v}} \\ x")

    def test_tabularx_column_spec_is_not_a_word(self):
        from src.texutil import tex_words
        w = tex_words(r"\begin{tabularx}{\linewidth}{X} cell \end{tabularx}")
        self.assertEqual(dict(w), {"cell": 1})

    def test_ensuremath_in_text_is_a_formula(self):
        # regression (2005.14165): -\ensuremath{>} stayed untokenized LaTeX
        from src.texutil import ensuremath, scan_math
        out = ensuremath(r"a -\ensuremath{>} b $x\ensuremath{y}$")
        self.assertEqual(out, r"a -$>$ b $xy$")
        self.assertEqual(len(scan_math(out)), 2)

    def test_resizebox_around_tabular_is_unwrapped(self):
        # regression (1512.03385): pandoc kept \resizebox raw and lost the table's \caption and \label
        from src.latexfix import unwrap_boxes
        src = "\\resizebox{0.7\\linewidth}{!}{\n\\begin{tabular}{c}a\\end{tabular}\n}\\caption{C}"
        self.assertEqual(unwrap_boxes(src), "\n\\begin{tabular}{c}a\\end{tabular}\n\\caption{C}")
        # a box around a lone image is scaling only: keep the image (1005.3002 lost 5 raw-box images)
        self.assertEqual(unwrap_boxes("\\scalebox{0.5}{\\includegraphics{x}}"), "\\includegraphics{x}")



class RuleArgumentWords(unittest.TestCase):
    def test_rule_height_is_not_glued_to_the_next_word(self):
        from src.texutil import tex_words
        w = tex_words(r"\rule{0pt}{2.2ex}Transformer (base) and Neural {GPU}s")
        self.assertEqual((w["transformer"], w["gpus"]), (1, 1))
        self.assertFalse(any("ex" in k for k in w))



class PmcTidy(unittest.TestCase):
    def test_empty_styles_dropped_and_bare_domain_linked(self):
        from lxml import etree
        from assemble import pmc_tidy
        root = etree.fromstring('<p xmlns:xlink="http://www.w3.org/1999/xlink">a<underline/> b <monospace> </monospace>c '
                                '<underline>29.8</underline> <ext-link xlink:href="newser.com">newser.com</ext-link> '
                                '<ext-link xlink:href="https://x.org">x</ext-link></p>')
        pmc_tidy(root)
        out = etree.tostring(root, encoding="unicode")
        self.assertNotIn("<monospace", out)
        self.assertEqual(out.count("<underline"), 1)
        self.assertIn("a b  c", out)
        self.assertIn('href="http://newser.com"', out)
        self.assertIn('href="https://x.org"', out)

    def test_empty_row_dropped_and_rowspan_shortened(self):
        from lxml import etree
        from assemble import pmc_tidy
        root = etree.fromstring('<table><tbody><tr><td rowspan="3">a</td><td>b</td></tr><tr/>'
                                '<tr><td>c</td></tr><tr><td>d</td><td>e</td></tr></tbody></table>')
        pmc_tidy(root)
        rows = root.findall(".//tr")
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0][0].get("rowspan"), "2")
        self.assertTrue(all(len(r) for r in rows))

    def test_whitespace_only_p_dropped(self):
        from lxml import etree
        from assemble import pmc_tidy
        root = etree.fromstring('<fig><caption><p>Cap</p></caption><p> </p><table-wrap/><p/></fig>')
        pmc_tidy(root)
        out = etree.tostring(root, encoding="unicode")
        self.assertEqual(out.count("<p"), 1)
        self.assertIn("<p>Cap</p>", out)


if __name__ == "__main__":
    unittest.main()
