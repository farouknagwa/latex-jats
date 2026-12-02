"""Task 18: the generator's own XML is valid JATS before validate's model repair.

Regressions: 1404.3149 (<p> in <p> in list items whose label pandoc put in a RawBlock or
inside an italic theorem body), 1705.07874 (an empty-base script inside <munder> took the
munder's base: one child), 2005.14165 (header-only tabulars gave <tbody/>; a \\captionof
caption among a fig's content)."""
import sys
import unittest
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from formulas import MML, fix_empty_bases, label_numbers, resolve_refs  # noqa: E402
from src.formula_symbols import symbol_problems  # noqa: E402
from src.jats_walk import Context, WalkResult, Walker, place_stray_captions, stray_caption_text  # noqa: E402
from src.pandoc_ast import parse_latex  # noqa: E402


def ctx(**kw):
    return Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={}, **kw)


def walker():
    return Walker(ctx(), WalkResult())


def s(text):
    return {"t": "Str", "c": text}


SP = {"t": "Space"}


def lab(text):
    return {"t": "RawInline", "c": ["latex", f"\\jatsitemlabel{{{text}}}"]}


def no_nested_p(test, xml):
    root = etree.fromstring(f"<r>{xml}</r>")
    test.assertEqual(root.findall(".//p//p"), [], xml)


class ItemLabels(unittest.TestCase):
    def test_label_in_its_own_raw_block(self):
        items = [[{"t": "RawBlock", "c": ["latex", "\\jatsitemlabel{2)}"]}, {"t": "Para", "c": [s("If"), SP, s("n")]}]]
        xml = walker().block({"t": "OrderedList", "c": [[1, {"t": "Decimal"}, {"t": "Period"}], items]})
        self.assertIn("<list-item><label>2)</label><p>If n</p></list-item>", xml)
        self.assertNotIn("jatsitemlabel", xml)
        no_nested_p(self, xml)

    def test_label_inside_emphasis(self):
        items = [[{"t": "Para", "c": [{"t": "Emph", "c": [lab("1)"), SP, s("When"), SP, s("p")]}]}]]
        xml = walker().block({"t": "BulletList", "c": items})
        self.assertIn("<label>1)</label><p><italic>When p</italic></p>", xml)
        self.assertIn('list-type="simple"', xml)

    def test_emphasis_left_empty_goes(self):
        items = [[{"t": "Para", "c": [{"t": "Strong", "c": [lab("a)")]}, SP, s("x")]}]]
        xml = walker().block({"t": "BulletList", "c": items})
        self.assertIn("<label>a)</label><p>x</p>", xml)
        self.assertNotIn("<bold></bold>", xml)

    def test_plain_item_unchanged(self):
        xml = walker().block({"t": "BulletList", "c": [[{"t": "Plain", "c": [s("x")]}]]})
        self.assertEqual(xml, '<list list-type="bullet"><list-item><p>x</p></list-item></list>')

    def test_loose_text_beside_paragraph_is_its_own_p(self):
        w = walker()
        parts = iter(["2)", "<p>If n</p>", "<list list-type=\"bullet\"><list-item><p>y</p></list-item></list>", "tail"])
        w.block = lambda b: next(parts)
        xml = w._item_content([{}, {}, {}, {}])
        self.assertEqual(xml, '<p>2)</p><p>If n</p><list list-type="bullet"><list-item><p>y</p></list-item></list><p>tail</p>')
        no_nested_p(self, xml)

    def test_real_enumerate_with_display(self):
        from src.latexfix import item_labels
        ast = parse_latex(item_labels("\\begin{enumerate}\\item[1)] \\emph{When $p=1$} x\n"
                                      "\\item[2)] \\[ a=b \\] then\\end{enumerate}"))
        blocks = ast["blocks"] if isinstance(ast, dict) else ast
        xml = walker().blocks(blocks)
        self.assertIn("<label>1)</label>", xml)
        self.assertIn("<label>2)</label>", xml)
        self.assertNotIn("jatsitemlabel", xml)


class Tables(unittest.TestCase):
    def test_no_empty_tbody(self):
        for tex in ("\\begin{tabular}{cc}\\toprule A & B \\\\ \\midrule \\end{tabular}",
                    "\\begin{tabular}{c} A \\\\ \\hline \\end{tabular}",
                    "\\begin{tabular}{cc} A & B \\\\ C & D \\end{tabular}"):
            ast = parse_latex(tex)
            blocks = ast["blocks"] if isinstance(ast, dict) else ast
            xml = walker().blocks(blocks)
            self.assertNotIn("<tbody></tbody>", xml, tex)
            self.assertIn("<tbody><tr>", xml, tex)
            self.assertIn("A", xml)


class StrayCaption(unittest.TestCase):
    def test_caption_among_content_becomes_text(self):
        self.assertEqual(stray_caption_text("<caption><p><bold>Figure:</bold> Results.</p></caption>"),
                         "<p><bold>Figure:</bold> Results.</p>")
        self.assertEqual(stray_caption_text("<p><caption><p>A</p></caption></p>"), "<p>A</p>")
        self.assertEqual(stray_caption_text("<p>x</p>"), "<p>x</p>")


class CaptionofInFigure(unittest.TestCase):
    def test_caption_goes_into_the_captionless_table_wrap_before_it(self):
        tw = '<table-wrap id="t1"><table><tbody><tr><td>i</td></tr></tbody></table></table-wrap>'
        out = place_stray_captions([tw, "<caption><p>SAT.</p></caption>", '<table-wrap id="t2"><table/></table-wrap>'])
        self.assertEqual(out[0], '<table-wrap id="t1"><caption><p>SAT.</p></caption><table><tbody><tr><td>i</td></tr></tbody></table></table-wrap>')
        self.assertEqual(len(out), 2)

    def test_otherwise_text(self):
        out = place_stray_captions(["<p>a</p>", "<caption><p>B.</p></caption>"])
        self.assertEqual(out, ["<p>a</p>", "<p>B.</p>"])
        tw = '<table-wrap id="t"><caption><p>own</p></caption><table/></table-wrap>'
        self.assertEqual(place_stray_captions([tw, "<caption><p>B.</p></caption>"]), [tw, "<p>B.</p>"])


class ScriptArity(unittest.TestCase):
    def test_empty_base_inside_munder_keeps_two_children(self):
        m = etree.fromstring(f'<math xmlns="{MML}"><munder><mi>min</mi><msub><mi/><mi>g</mi></msub></munder></math>')
        fix_empty_bases(m)
        under = m.find(f"{{{MML}}}munder")
        self.assertEqual(len(under), 2)
        self.assertEqual("".join(under[0].itertext()), "min")

    def test_empty_base_in_row_still_attaches(self):
        m = etree.fromstring(f'<math xmlns="{MML}"><mrow><mi>e</mi><msup><mrow/><mi>a</mi></msup></mrow></math>')
        self.assertEqual(fix_empty_bases(m), 1)

    def test_standalone_empty_base_script_unwrapped(self):
        m = etree.fromstring(f'<math xmlns="{MML}"><msup><mi/><mo>⋆</mo></msup></math>')
        self.assertEqual(fix_empty_bases(m), 1)
        self.assertIsNone(m.find(f"{{{MML}}}msup"))
        self.assertEqual("".join(m.itertext()), "⋆")

    def test_mathbf_turned_into_upright_bold(self):
        from formulas import fix_mathbf
        m = etree.fromstring(f'<math xmlns="{MML}"><mi mathvariant="bold-italic">𝒙</mi><mi mathvariant="bold-italic">𝒛</mi></math>')
        self.assertEqual(fix_mathbf(m, r"\mathbf{x} + \bm{z}"), 1)
        mis = list(m.findall(f"{{{MML}}}mi"))
        self.assertEqual((mis[0].get("mathvariant"), mis[0].text), ("bold", "𝐱"))
        self.assertEqual((mis[1].get("mathvariant"), mis[1].text), ("bold-italic", "𝒛"))

    def test_subfigure_panel_labels_attached(self):
        tex = (
            "\\documentclass{article}\\begin{document}\\begin{figure}"
            "\\begin{minipage}{0.4\\textwidth}\\includegraphics{a.pdf}\\end{minipage}"
            "\\begin{minipage}{0.4\\textwidth}\\includegraphics{b.pdf}\\end{minipage}"
            "\\begin{minipage}{0.4\\textwidth}\\centering (a)\\end{minipage}"
            "\\begin{minipage}{0.4\\textwidth}\\centering (b)\\end{minipage}"
            "\\caption{Main caption.}\\end{figure}\\end{document}"
        )
        ast = parse_latex(tex)
        xml = walker().blocks(ast["blocks"])
        root = etree.fromstring(f"<r xmlns:xlink='http://www.w3.org/1999/xlink'>{xml}</r>")
        self.assertEqual([l.text for l in root.findall(".//fig[@fig-type='subfigure']/label")], ["(a)", "(b)"])
        self.assertEqual(len(root.findall(".//fig-group/caption/p")), 1)


class ResolvedRefs(unittest.TestCase):
    def test_eqref_number_is_not_a_symbol_change(self):
        numbers = label_numbers({"t": {"label_tags": {"eq:a": "(6)"}}})
        src = "x = y \\eqref{eq:a}"
        new = resolve_refs(src, numbers)
        self.assertEqual(new, "x = y \\text{(6)}")
        self.assertEqual(symbol_problems(resolve_refs(src, numbers), new), [])
        self.assertNotEqual(symbol_problems(resolve_refs(src, numbers), "x = z \\text{(6)}"), [])
        self.assertIsNone(resolve_refs("\\eqref{nope}", numbers))


if __name__ == "__main__":
    unittest.main()
