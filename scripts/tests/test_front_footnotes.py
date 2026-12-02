"""Regression (2106.09685): a \\footnotetext in the front region kept as other_metadata was counted as a lost footnote."""
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import inventory  # noqa: E402


class FrontFootnotes(unittest.TestCase):
    def test_footnote_texts(self):
        got = inventory.footnote_texts(r"a\footnotetext{Compared to \textbf{V1}, ok.} b\footnote[2]{X y}")
        self.assertEqual(len(got), 2)
        self.assertIn("V1", got[0])
        self.assertEqual(got[1], "X y")

    def test_fidelity_credits_front_matter(self):
        src = (Path(__file__).resolve().parents[1] / "fidelity.py").read_text()
        self.assertIn("kept in front matter", src)

    def test_title_footnote_is_inventoried(self):
        """A \\footnote inside preamble \\title is a printed note (2610.35187)."""
        tex = (
            r"\documentclass{article}"
            r"\title{{\bf A Title}\footnote{\today}}"
            r"\begin{document}Hello\end{document}"
        )
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "main_flat.tex").write_text(tex, encoding="utf-8")
            with mock.patch.object(inventory, "stage_dir", lambda *a, **k: Path(d)):
                inv = inventory.build("x")
        self.assertEqual(inv["footnotes"], 1)
        self.assertEqual(len(inv["footnote_texts"]), 1)


if __name__ == "__main__":
    unittest.main()
