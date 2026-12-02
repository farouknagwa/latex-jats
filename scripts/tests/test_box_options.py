"""Regression (1910.10683): \\makebox[0pt][l]{x} stayed raw; the model step lost its token and the
word check counted the position letter 'l'."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.latexfix import box_options  # noqa: E402


class BoxOptions(unittest.TestCase):
    def test_options_dropped(self):
        self.assertEqual(box_options(r"\makebox[0pt][l]{XJATSINL0915X}"), r"\mbox{XJATSINL0915X}")
        self.assertEqual(box_options(r"\framebox[2cm]{a \makebox[1em][r]{b}}"), r"\mbox{a \mbox{b}}")

    def test_laps(self):  # 2006.11239: \rlap{x} stayed raw
        self.assertEqual(box_options(r"\rlap{XJATSINL0287X}\llap{a}"), r"\mbox{XJATSINL0287X}\mbox{a}")

    def test_labelcref_is_a_ref(self):  # 2006.11239: \labelcref{eq:x} stayed raw
        from src.texutil import REF_COMMANDS
        self.assertIn("labelcref", REF_COMMANDS)

    def test_plain_untouched(self):
        self.assertEqual(box_options(r"\makebox{k} \makeboxes[x]"), r"\makebox{k} \makeboxes[x]")


if __name__ == "__main__":
    unittest.main()
