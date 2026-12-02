"""Regression (1512.03385): a tabular inside a table cell (line breaks in a header cell) became a
table-wrap of its own, repeating the float's caption and its formula ids (duplicate IDs in validate)."""
import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.jats_walk import Context, WalkResult, Walker  # noqa: E402

TEX = r"""\begin{tabular}{c|c}
\begin{tabular}{@{}c@{}}LOC \\ method\end{tabular} & testing \\
VGG & 1-crop \\
\end{tabular}"""


@unittest.skipUnless(shutil.which("pandoc"), "pandoc not installed")
class NestedTabular(unittest.TestCase):
    def test_inner_tabular_is_cell_text(self):
        ast = json.loads(subprocess.run(["pandoc", "-f", "latex", "-t", "json"], input=TEX,
                                        capture_output=True, text=True, check=True).stdout)
        ctx = Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={})
        w = Walker(ctx, WalkResult())
        xml = "".join(w.block(b) for b in ast["blocks"])
        self.assertEqual(xml.count("<table-wrap"), 1)
        self.assertEqual(xml.count("<table "), 1)
        self.assertIn("LOC<break/>method", xml)

    def test_paragraphs_in_cell_are_separated(self):
        """Regression (2203.02155): blank lines in a p{} cell ran the paragraphs' words together."""
        tex = "\\begin{tabular}{p{5cm}}\nStress at home\n\nOngoing conflict \\\\\n\\end{tabular}"
        ast = json.loads(subprocess.run(["pandoc", "-f", "latex", "-t", "json"], input=tex,
                                        capture_output=True, text=True, check=True).stdout)
        ctx = Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={})
        xml = "".join(Walker(ctx, WalkResult()).block(b) for b in ast["blocks"])
        self.assertIn("home<break/>Ongoing", xml)


if __name__ == "__main__":
    unittest.main()
