"""Regression (2204.02311): a siunitx S column made pandoc drop the table (and its caption)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.latexfix import column_types  # noqa: E402
from src.pandoc_ast import parse_latex  # noqa: E402


class SiunitxColumns(unittest.TestCase):
    def test_s_column_becomes_c(self):
        out = column_types(r"\begin{tabular}{ll SS|S[table-format=2.1]}a&b&1&2&3\\\end{tabular}")
        self.assertIn("{ll cc|c}", out)
        ast = parse_latex(out)
        blocks = ast["blocks"] if isinstance(ast, dict) else ast
        self.assertEqual(blocks[0]["t"], "Table")

    def test_user_defined_s_wins(self):
        out = column_types(r"\newcolumntype{S}{>{\bfseries}l}\begin{tabular}{S}x\end{tabular}")
        self.assertIn(r"{>{\bfseries}l}", out)

    def test_other_specs_unchanged(self):
        t = r"\begin{tabular}{p{2cm}|l@{}r}x\end{tabular}"
        self.assertEqual(column_types(t), t)

    def test_bang_rule_column(self):  # 2010.11929: !{\color{lightgray}\vline} kept the tabularx raw
        out = column_types(r"\begin{tabular}{l!{\color{gray}\vline}c!{}r}a&b&c\\\end{tabular}")
        self.assertIn("{l|cr}", out)
        ast = parse_latex(out)
        blocks = ast["blocks"] if isinstance(ast, dict) else ast
        self.assertEqual(blocks[0]["t"], "Table")


if __name__ == "__main__":
    unittest.main()
