import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.latexfix import item_labels
from src.pandoc_ast import parse_latex
from src.jats_walk import ITEM_LABEL_RE


class ItemLabels(unittest.TestCase):
    def test_enumerate_labels_marked_description_kept(self):
        t = ("\\begin{enumerate}\n\\item[i)] A\n\\item[{[b]}] B\n\\end{enumerate}\n"
             "\\begin{description}\\item[Term] x\\end{description}")
        out = item_labels(t)
        self.assertIn("\\item \\jatsitemlabel{i)}  A", out)
        self.assertIn("\\jatsitemlabel{{[b]}}", out)
        self.assertIn("\\item[Term]", out)

    def test_label_survives_pandoc_as_raw(self):
        ast = parse_latex(item_labels("\\begin{enumerate}\\item[ii)] Foo\\end{enumerate}"))
        blocks = ast["blocks"] if isinstance(ast, dict) else ast
        first = blocks[0]["c"][1][0][0]["c"][0]
        self.assertEqual(first["t"], "RawInline")
        self.assertEqual(ITEM_LABEL_RE.fullmatch(first["c"][1]).group(1), "ii)")
