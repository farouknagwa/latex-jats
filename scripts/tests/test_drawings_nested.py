import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.drawings import _spans


class NestedTikz(unittest.TestCase):
    def test_inner_tikzpicture_stays_in_outer_span(self):
        body = (r"a \begin{tikzpicture}\node (B) {\begin{tikzpicture}\draw (0,0)--(1,1);"
                r"\end{tikzpicture}};\end{tikzpicture} b")
        spans = _spans(body)
        self.assertEqual(len(spans), 1)
        s, e, k = spans[0]
        self.assertEqual(body[s:e].count("\\end{tikzpicture}"), 2)
