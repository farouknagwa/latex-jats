"""Regression (2203.02155): \\subsubsection{..}\\label{apdx:instructgpt-prompts} right before an
uncaptioned longtable was moved into that table (tab5, "4"); in LaTeX the label names the
subsubsection (A.2.1). A \\label binds to a table only inside a table float (label_scopes)."""
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.jats_walk import Context, WalkResult, Walker, label_scopes  # noqa: E402

HEADS = {"XJATSHEAD0001X": {"kind": "HEAD", "heading": "h1", "label": "A", "role": "section", "level": 1},
         "XJATSHEAD0002X": {"kind": "HEAD", "heading": "h2", "label": "A.1", "role": "section", "level": 2}}


def _core(label: dict) -> dict:
    """The binding itself; the cleveref names and the \\nameref title (1.6) are tested elsewhere."""
    return {k: v for k, v in label.items() if k not in ("cref", "title")}


def label_tokens(*keys):
    return {f"XJATSLABEL{n:04d}X": {"kind": "LABEL", "key": k} for n, k in enumerate(keys, start=3)}


class Scopes(unittest.TestCase):
    def test_outside_and_inside(self):
        tex = ("\\section{X}XJATSLABEL0001X\n\\begin{longtable}{l}a\\\\XJATSLABEL0002X\\end{longtable}\n"
               "\\begin{table*}\\caption{C}XJATSLABEL0003X\\begin{tabular}{l}b\\end{tabular}\\end{table*}"
               "XJATSLABEL0004X\n\\begin{sidewaystable}\\begin{center}XJATSLABEL0005X\\end{center}\\end{sidewaystable}"
               "\\begin{figure}XJATSLABEL0006X\\end{figure}")
        self.assertEqual(label_scopes(tex), {"XJATSLABEL0001X": False, "XJATSLABEL0002X": True, "XJATSLABEL0003X": True,
                                             "XJATSLABEL0004X": False, "XJATSLABEL0005X": True, "XJATSLABEL0006X": False})

    def test_captionof_table(self):
        tex = ("\\begin{minipage}{1cm}\\captionof{table}{T}XJATSLABEL0001X\\end{minipage}XJATSLABEL0002X"
               "\\begin{minipage}{1cm}\\captionof{figure}{F}XJATSLABEL0003X\\end{minipage}")
        self.assertEqual(label_scopes(tex), {"XJATSLABEL0001X": True, "XJATSLABEL0002X": False, "XJATSLABEL0003X": False})

    def test_unbalanced_end_is_ignored(self):
        self.assertEqual(label_scopes("\\end{table}XJATSLABEL0001X"), {"XJATSLABEL0001X": False})


@unittest.skipUnless(shutil.which("pandoc"), "pandoc not installed")
class Binding(unittest.TestCase):
    def walk_result(self, tex, keys, scoped=True):
        ast = json.loads(subprocess.run(["pandoc", "-f", "latex+raw_tex", "-t", "json"], input=tex,
                                        capture_output=True, text=True, check=True).stdout)
        ctx = Context(tokens={**HEADS, **label_tokens(*keys)}, formulas={}, ref_ids={}, image_names={},
                      raw_decisions={}, label_in_table=label_scopes(tex) if scoped else {})
        r = WalkResult()
        Walker(ctx, r).body(ast["blocks"])
        return r

    def walk(self, tex, keys, scoped=True):
        return self.walk_result(tex, keys, scoped).labels

    def test_section_label_before_uncaptioned_longtable(self):
        tex = ("\\section{XJATSHEAD0001X A}\n\\subsection{XJATSHEAD0002X Prompts}\nXJATSLABEL0003X\n\n\n"
               "\\begin{longtable}{ll}\na & b \\\\\n\\end{longtable}\n")
        self.assertEqual(_core(self.walk(tex, ["apdx:p"])["apdx:p"]), {"id": "sec2", "type": "sec", "text": "A.1", "autoref": "subsection"})

    def test_section_label_before_captioned_table_float(self):
        tex = ("\\section{XJATSHEAD0001X A}\nXJATSLABEL0003X\n\n\\begin{table}\n\\caption{C}\n"
               "\\begin{tabular}{l}\na \\\\\n\\end{tabular}\n\\end{table}\n")
        self.assertEqual(self.walk(tex, ["sec:a"])["sec:a"]["type"], "sec")

    def test_label_after_caption_names_table(self):
        tex = ("\\section{XJATSHEAD0001X A}\n\\begin{table}\n\\caption{Sizes}\nXJATSLABEL0003X\n"
               "\\begin{tabular}{ll}\nc & d \\\\\n\\end{tabular}\n\\end{table}\n")
        self.assertEqual(self.walk(tex, ["tab:s"])["tab:s"]["type"], "table")

    def test_label_after_table_in_float_names_table(self):
        tex = ("\\section{XJATSHEAD0001X A}\n\\begin{table}\n\\begin{tabular}{ll}\ne & f \\\\\n\\end{tabular}\n"
               "\\caption{After}\nXJATSLABEL0003X\n\\end{table}\n")
        self.assertEqual(self.walk(tex, ["tab:a"])["tab:a"]["type"], "table")

    def test_label_inside_longtable_names_table(self):
        tex = ("\\section{XJATSHEAD0001X A}\n\\begin{longtable}{ll}\n\\caption{L}XJATSLABEL0003X\\\\\n"
               "a & b \\\\\n\\end{longtable}\n")
        self.assertEqual(self.walk(tex, ["tab:l"])["tab:l"]["type"], "table")

    def test_unknown_scope_keeps_old_behaviour(self):
        tex = ("\\section{XJATSHEAD0001X A}\n\\begin{table}\n\\caption{Sizes}\nXJATSLABEL0003X\n"
               "\\begin{tabular}{ll}\nc & d \\\\\n\\end{tabular}\n\\end{table}\n")
        self.assertEqual(self.walk(tex, ["tab:s"], scoped=False)["tab:s"]["type"], "table")

    def test_label_then_normalsize_names_table(self):
        """1406.2661v1: \\caption{...}\\label{table:comparison}\\normalsize\\end{table}."""
        tex = ("\\section{XJATSHEAD0001X A}\n\\begin{table}[ht]\n\\small\n"
               "\\begin{tabular}{ll}\na & b \\\\\n\\end{tabular}\n"
               "\\caption{\\small Challenges in generative modeling.}\n"
               "XJATSLABEL0003X\n\\normalsize\n\\end{table}\n")
        r = self.walk_result(tex, ["table:comparison"])
        self.assertEqual(_core(r.labels["table:comparison"]), {"id": "tab1", "type": "table", "text": "", "autoref": "Table"})
        self.assertEqual(r.problems, [])

    def test_label_in_sibling_minipage_names_table(self):
        """1409.0473v7: tabular in minipage 1, \\caption + \\label in minipage 2."""
        tex = ("\\section{XJATSHEAD0001X A}\n\\begin{table}[t]\n\\centering\n\\hfill\n"
               "\\begin{minipage}[t]{0.42\\textwidth}\n\\begin{tabular}{ll}\na & b \\\\\n\\end{tabular}\n\\end{minipage}\n"
               "\\begin{minipage}[t]{0.53\\textwidth}\n\\vspace{-2mm}\n\\caption{BLEU scores.}\nXJATSLABEL0003X\n\\end{minipage}\n"
               "\\hfill\n\\end{table}\n")
        r = self.walk_result(tex, ["tab:bleu"])
        self.assertEqual(_core(r.labels["tab:bleu"]), {"id": "tab1", "type": "table", "text": "", "autoref": "Table"})
        self.assertEqual(r.problems, [])

    def test_two_minipage_figure_still_fig(self):
        """1409.0473v7 control: image in minipage 1, \\caption + \\label in minipage 2 stays fig."""
        tex = ("\\section{XJATSHEAD0001X A}\n\\begin{figure}[t]\n\\centering\n"
               "\\begin{minipage}[t]{0.48\\textwidth}\n\\includegraphics{bleu.pdf}\n\\end{minipage}\n"
               "\\begin{minipage}[t]{0.48\\textwidth}\n\\caption{BLEU vs length.}\nXJATSLABEL0003X\n\\end{minipage}\n"
               "\\end{figure}\n")
        r = self.walk_result(tex, ["fig:bleu_length"])
        self.assertEqual(_core(r.labels["fig:bleu_length"]), {"id": "fig1", "type": "fig", "text": "", "autoref": "Figure"})
        self.assertEqual(r.problems, [])

    def test_label_with_words_not_attached_from_sibling_div(self):
        tex = ("\\section{XJATSHEAD0001X A}\n\\begin{table}\n"
               "\\begin{minipage}{0.4\\textwidth}\\caption{Cap}\\begin{tabular}{l}a\\\\\\end{tabular}\\end{minipage}\n"
               "\\begin{minipage}{0.4\\textwidth}\\textbf{Note} XJATSLABEL0003X\\end{minipage}\n\\end{table}\n")
        r = self.walk_result(tex, ["tab:note"])
        self.assertEqual(r.labels["tab:note"]["type"], "sec")
        self.assertTrue(any("table label tab:note fell through" in p for p in r.problems))

    def test_consecutive_tables_caption_after_tabular(self):
        """2106.09685: two floats, each \\end{tabular}\\caption{}\\label{}\\end{table}. The first
        label must not attach to the second table."""
        tex = ("\\section{XJATSHEAD0001X A}\n"
               "\\begin{table}\\begin{tabular}{l}a\\\\\\end{tabular}\\caption{First}XJATSLABEL0003X\\end{table}\n"
               "\\begin{table}\\begin{tabular}{l}b\\\\\\end{tabular}\\caption{Second}XJATSLABEL0004X\\end{table}\n")
        r = self.walk_result(tex, ["tab:first", "tab:second"])
        self.assertEqual(r.labels["tab:first"]["id"], "tab1", r.labels)
        self.assertEqual(r.labels["tab:second"]["id"], "tab2", r.labels)
        self.assertEqual(r.problems, [])

    def test_two_tables_two_labels_pair_in_order(self):
        tex = ("\\section{XJATSHEAD0001X A}\n\\begin{table}\n"
               "\\begin{minipage}{0.2\\textwidth}\\begin{tabular}{l}a\\\\\\end{tabular}\\end{minipage}\n"
               "\\begin{minipage}{0.2\\textwidth}\\caption{First}XJATSLABEL0003X\\end{minipage}\n\\end{table}\n"
               "\\begin{table}\n"
               "\\begin{minipage}{0.2\\textwidth}\\begin{tabular}{l}b\\\\\\end{tabular}\\end{minipage}\n"
               "\\begin{minipage}{0.2\\textwidth}\\caption{Second}XJATSLABEL0004X\\end{minipage}\n\\end{table}\n")
        r = self.walk_result(tex, ["tab:first", "tab:second"])
        self.assertEqual(r.labels["tab:first"]["id"], "tab1")
        self.assertEqual(r.labels["tab:second"]["id"], "tab2")
        self.assertEqual(r.problems, [])

    def test_table_label_fallthrough_is_a_problem(self):
        """A table float without a Table node (e.g. an image) cannot attach its label -> reported as a problem."""
        tex = ("\\section{XJATSHEAD0001X A}\n\\begin{table}\n\\includegraphics{t.pdf}\n"
               "\\caption{Image table}\nXJATSLABEL0003X\n\\end{table}\n")
        r = self.walk_result(tex, ["tab:img"])
        self.assertTrue(any("table label tab:img fell through to section" in p for p in r.problems))


if __name__ == "__main__":
    unittest.main()
