import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.texutil import drop_dead_code


class PsfragTest(unittest.TestCase):
    def test_psfrag_dropped(self):
        src = "\\begin{figure}\n\\psfrag{lnx}{$\\ln(1+\\rho)$}\n\\psfrag{u3}[c][c]{\\large{}$u_3$}\n\\includegraphics{a.eps}\\caption{C $x$}\\end{figure}"
        drops = []
        out = drop_dead_code(src, drops)
        self.assertNotIn("psfrag", out)
        self.assertIn("\\caption{C $x$}", out)
        self.assertEqual(len(drops), 2)


    def test_hbox_to_linewidth_unwrapped(self):
        from src.latexfix import unwrap_boxes
        src = "\\hbox to \\linewidth{ \\hss\n\\resizebox{8cm}{6cm}{\\includegraphics{a.eps}}\\hspace{2mm}\\includegraphics{b.eps}\n\\hss}"
        out = unwrap_boxes(src)
        self.assertNotIn("hbox", out)
        self.assertNotIn("hss", out)
        self.assertIn("\\includegraphics{b.eps}", out)
        self.assertEqual(unwrap_boxes("\\hbox{text}"), "\\hbox{text}")


if __name__ == "__main__":
    unittest.main()
