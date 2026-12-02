"""Tests for walking algorithmic lists into nested <list list-type='simple' list-content='algorithm'>
and fidelity's algorithm check."""
import shutil
import sys
import unittest
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fidelity import check_algorithm  # noqa: E402
from normalize import Tokens, protect  # noqa: E402
from src.jats_walk import Context, WalkResult, Walker  # noqa: E402
from src.latexfix import algorithms  # noqa: E402
from src.pandoc_ast import parse_latex  # noqa: E402


@unittest.skipUnless(shutil.which("pandoc"), "pandoc not installed")
class WalkAlgorithmList(unittest.TestCase):
    def walk_alg(self, src_body: str) -> str:
        toks = Tokens()
        norm = protect(algorithms(src_body), toks, {}, "body")
        doc = (
            "\\documentclass{article}\\usepackage{amsthm}\\theoremstyle{definition}"
            "\\newtheorem{algorithm}{Algorithm}\\begin{document}\n" + norm + "\n\\end{document}"
        )
        ast = parse_latex(doc)
        ctx = Context(
            tokens=toks.items, formulas={}, ref_ids={}, image_names={}, raw_decisions={},
            theorems={"algorithm": {"env": "algorithm", "printed_name": "Algorithm", "counter": "algorithm",
                                    "within": "", "numbered": True, "style": "definition"}},
        )
        r = WalkResult()
        xml = Walker(ctx, r).body(ast["blocks"])
        self.assertEqual(r.problems, [])
        self.assertEqual(r.raw, [])
        return xml

    def test_unnumbered_nested_algorithm_and_trailing_paragraph(self):
        src = (
            "\\begin{algorithm}[ht]\\caption{Minibatch SGD.}\\begin{algorithmic}"
            "\\FOR{number of training iterations}"
            "\\FOR{$k$ steps}"
            "\\STATE{Sample minibatch.}"
            "\\ENDFOR"
            "\\ENDFOR\n\\\\The gradient-based updates can use momentum."
            "\\end{algorithmic}\\end{algorithm}"
        )
        xml = self.walk_alg(src)
        root = etree.fromstring(f"<article><body>{xml}</body></article>")
        st = root.find(".//statement[@content-type='algorithm']")
        self.assertIsNotNone(st)
        self.assertEqual(root.findall(".//list[@list-type='order']"), [])
        alg_lists = st.findall(".//list[@list-content='algorithm']")
        self.assertEqual(len(alg_lists), 3)
        self.assertTrue(all(l.get("list-type") == "simple" for l in alg_lists))
        self.assertEqual(st.findall(".//list-item/label"), [])
        paras = st.findall("./p")
        self.assertEqual(len(paras), 2)
        self.assertIn("The gradient-based updates can use momentum.", "".join(paras[1].itertext()))

        chk = check_algorithm(src, root)
        self.assertTrue(chk["ok"], chk["detail"])

    def test_numbered_algorithm_emits_item_labels(self):
        src = (
            "\\begin{algorithm}\\caption{Counted.}\\begin{algorithmic}[1]"
            "\\FOR{all items}\\STATE{process item}\\ENDFOR"
            "\\end{algorithmic}\\end{algorithm}"
        )
        xml = self.walk_alg(src)
        root = etree.fromstring(f"<article><body>{xml}</body></article>")
        labels = ["".join(l.itertext()) for l in root.findall(".//list-item/label")]
        self.assertEqual(labels, ["1:", "2:", "3:"])
        chk = check_algorithm(src, root)
        self.assertTrue(chk["ok"], chk["detail"])

    def test_flattened_or_ordered_algorithm_fails_fidelity(self):
        src = "\\begin{document}\\begin{algorithmic}\\FOR{a}\\STATE{b}\\ENDFOR\\end{algorithmic}\\end{document}"
        bad_flat = etree.fromstring(
            '<article><body><statement content-type="algorithm"><p>'
            '<list list-type="order"><list-item><p>for a do</p></list-item>'
            '<list-item><p>b</p></list-item><list-item><p>end for</p></list-item></list>'
            '</p></statement></body></article>'
        )
        chk = check_algorithm(src, bad_flat)
        self.assertFalse(chk["ok"])

    def test_no_algorithms_passes(self):
        root = etree.fromstring("<article><body><p>Hello</p></body></article>")
        chk = check_algorithm("\\begin{document}Hello\\end{document}", root)
        self.assertTrue(chk["ok"])
        self.assertEqual(chk["detail"], "no algorithms in source")


if __name__ == "__main__":
    unittest.main()
