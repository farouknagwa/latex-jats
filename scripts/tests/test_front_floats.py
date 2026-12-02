import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from normalize import front_floats  # noqa: E402


class FrontFloats(unittest.TestCase):
    def test_teaser_figure_kept(self):
        front = ("\\maketitle\\begin{abstract}A b.\\end{abstract}\n"
                 "\\begin{figure*}\\includegraphics{x}\\caption{C}\\label{fig:t}\\end{figure*}\n")
        out = front_floats(front)
        self.assertIn("\\label{fig:t}", out)
        self.assertNotIn("abstract", out)

    def test_no_float(self):
        self.assertEqual(front_floats("\\maketitle"), "")


if __name__ == "__main__":
    unittest.main()
