"""Parse \\includegraphics options for the preview PDF sidecar."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.pdf_sizes import parse_includegraphics, row_fit_percents  # noqa: E402


class ParseIncludegraphicsTest(unittest.TestCase):
    def test_cm_pair(self):
        t = parse_includegraphics(r"\includegraphics[width=3cm,height=4cm]{fig1.pdf}")
        self.assertEqual(t["fig1"]["width"], "3cm")
        self.assertEqual(t["fig1"]["height"], "4cm")

    def test_textwidth_percent(self):
        t = parse_includegraphics(r"\includegraphics[width=.5\textwidth]{x.png}")
        self.assertEqual(t["x"]["width"], "50%")

    def test_scale(self):
        t = parse_includegraphics(r"\includegraphics[scale=0.4]{pic}")
        self.assertEqual(t["pic"]["scale"], "0.4")

    def test_inch(self):
        t = parse_includegraphics(r"\includegraphics[width=2.6in]{mnist_samples.png}")
        self.assertEqual(t["mnist_samples"]["width"], "2.6in")

    def test_keepaspectratio_linewidth(self):
        t = parse_includegraphics(r"\includegraphics[width=0.9\linewidth,keepaspectratio]{z.pdf}")
        self.assertEqual(t["z"]["width"], "90%")
        self.assertTrue(t["z"]["keepaspectratio"])

    def test_star_form(self):
        t = parse_includegraphics(r"\includegraphics*[width=1cm]{a.pdf}")
        self.assertEqual(t["a"]["width"], "1cm")

    def test_no_options(self):
        t = parse_includegraphics(r"\includegraphics{plain.png}")
        self.assertEqual(t["plain"], {})

    def test_same_stem_last_wins_and_order(self):
        t = parse_includegraphics(r"\includegraphics[width=1cm]{a.pdf} \includegraphics[width=2cm]{a.pdf}")
        self.assertEqual(t["a"]["width"], "2cm")
        self.assertEqual(t["_order"], ["a", "a"])

    def test_unknown_option_ignored(self):
        t = parse_includegraphics(r"\includegraphics[width=1cm,trim=1 2 3 4,clip]{q.pdf}")
        self.assertEqual(t["q"]["width"], "1cm")
        self.assertNotIn("trim", t["q"])

    def test_comment_not_parsed(self):
        t = parse_includegraphics("% \\includegraphics[width=9cm]{hidden.pdf}\n\\includegraphics[width=1cm]{shown.pdf}")
        self.assertNotIn("hidden", t)
        self.assertEqual(t["shown"]["width"], "1cm")

    def test_iffalse_not_parsed(self):
        t = parse_includegraphics(r"\iffalse \includegraphics[width=9cm]{hidden.pdf} \fi \includegraphics[width=1cm]{shown.pdf}")
        self.assertNotIn("hidden", t)
        self.assertEqual(t["shown"]["width"], "1cm")

    def test_row_fit_scales_down(self):
        self.assertEqual(row_fit_percents([40.0, 40.0]), [40.0, 40.0])
        fitted = row_fit_percents([60.0, 60.0])
        self.assertAlmostEqual(sum(fitted), 100.0)
        self.assertAlmostEqual(fitted[0], 50.0)


if __name__ == "__main__":
    unittest.main()
