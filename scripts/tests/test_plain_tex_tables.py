import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.latexfix import halign_tables, tex_registers, caption_paragraphs, page_layout


class PlainTexTablesTest(unittest.TestCase):
    def test_halign_to_tabular(self):
        src = (r"\halign{\hbox to 1in{#\hfil}\tabskip 1em&\hfil#\hfil\cr" "\n"
               r"\hline" "\n" r"\omit\hfil Name\hfil& \multispan2\hfil Both\hfil\cr" "\n" r"a& b\cr}")
        out = halign_tables(src)
        self.assertIn(r"\begin{tabular}{cc}", out)
        self.assertIn(r"Name & \multicolumn{2}{c}{Both} \\", out)
        self.assertIn(r"a & b \\", out)
        self.assertNotIn(r"\cr", out)

    def test_registers_and_active_digit_space(self):
        src = ("\\begingroup\n\\newdimen\\digitwidth\n\\setbox0=\\hbox{\\rm 0}\n\\digitwidth=\\wd0\n"
               "\\catcode`*=\\active\n\\def*{\\kern\\digitwidth}\n"
               "\\setbox\\tablebox=\\vbox{\\begin{tabular}{c}*12 \\\\\n\\end{tabular}}\n"
               "$$\\hss\\copy\\tablebox\\hss$$\n\\vskip-\\lastskip\\vskip -2pt\n\\endgroup a*b")
        out = tex_registers(src)
        for bad in ("newdimen", "setbox", "catcode", "lastskip", "\\wd0", "\\rm 0", "copy"):
            self.assertNotIn(bad, out)
        self.assertIn("12 \\\\", out)
        self.assertNotIn("*12", out)
        self.assertIn("a*b", out)  # after the group the character is ordinary again

    def test_delimited_def_dropped(self):
        out = tex_registers(r"x \def\eprinttmp@#1arXiv:#2 [#3]#4@{\ifthenelse{#3}{a}{b}} y \def\keep#1{#1}")
        self.assertNotIn("eprinttmp", out)
        self.assertIn(r"\def\keep#1{#1}", out)

    def test_blank_line_in_caption(self):
        out = caption_paragraphs("\\caption {\n a\n \n b.\n }\n\nnext")
        self.assertNotRegex(out.split("next")[0], r"\n[ \t]*\n.*\}")
        self.assertIn("\n\nnext", out)

    def test_page_layout_chain(self):
        self.assertNotIn("halign", page_layout(r"\halign{#&#\cr a&b\cr}"))


if __name__ == "__main__":
    unittest.main()
