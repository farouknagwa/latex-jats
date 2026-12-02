import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.texutil import resolve_toggles


class TogglesTest(unittest.TestCase):
    def test_iftoggle_picks_branch(self):
        src = (r"\newtoggle{hq}\togglefalse{hq} \includegraphics{\iftoggle{hq}{hi/a.pdf}{lo/a.jpg}}"
               r"\toggletrue{hq}\iftoggle{hq}{X{y}}{Z}\nottoggle{hq}{N}{M}")
        out = resolve_toggles(src)
        self.assertIn(r"\includegraphics{lo/a.jpg}", out)
        self.assertIn("X{y}", out)
        self.assertIn("M", out)
        self.assertNotIn("toggle", out)

    def test_unknown_toggle_left(self):
        self.assertEqual(resolve_toggles(r"\iftoggle{u}{a}{b}"), r"\iftoggle{u}{a}{b}")


if __name__ == "__main__":
    unittest.main()
