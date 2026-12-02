"""Regressions (1404.3149): \\item[i)] labels lost; a shared-counter theorem missed the [section] prefix."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.jats_walk import Context, WalkResult, Walker  # noqa: E402
from src.latexfix import item_labels  # noqa: E402
from src.pandoc_ast import parse_latex  # noqa: E402


def ctx(**kw):
    return Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={}, **kw)


class ListLabels(unittest.TestCase):
    def test_item_labels_become_list_item_labels(self):
        ast = parse_latex(item_labels("\\begin{enumerate}\\item[i)] Foo\n\\item[ii)] Bar\\end{enumerate}"))
        blocks = ast["blocks"] if isinstance(ast, dict) else ast
        xml = Walker(ctx(), WalkResult()).blocks(blocks)
        self.assertIn('list-type="simple"', xml)
        self.assertIn("<list-item><label>i)</label>", xml)
        self.assertIn("<label>ii)</label>", xml)
        self.assertNotIn("jatsitemlabel", xml)


class SharedCounterWithin(unittest.TestCase):
    def test_sharer_uses_owner_section_prefix(self):
        thms = {"definition": {"env": "definition", "printed_name": "Definition", "counter": "definition",
                               "within": "section", "numbered": True, "style": "plain"},
                "teo": {"env": "teo", "printed_name": "Theorem", "counter": "definition",
                        "within": "", "numbered": True, "style": "plain"}}
        w = Walker(ctx(theorems=thms), WalkResult())
        w.top_label = "2"
        xml = w._statement("teo", [{"t": "Para", "c": [{"t": "Str", "c": "x"}]}])
        self.assertIn("Theorem 2.1", xml)


if __name__ == "__main__":
    unittest.main()
