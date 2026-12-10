"""Inventory subfigure / panel counts (minipage, tabular image grids)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from inventory import count_subfigures  # noqa: E402
from src.texutil import drop_dead_code  # noqa: E402


class SubfigureInventory(unittest.TestCase):
    def test_two_image_minipages(self):
        body = r"""
\begin{figure}
  \begin{minipage}{.48\linewidth}\includegraphics{left.png}\end{minipage}
  \begin{minipage}{.48\linewidth}\includegraphics{right.png}\end{minipage}
  \caption{Two panels.}
\end{figure}
"""
        self.assertEqual(count_subfigures(body), 2)

    def test_iffalse_minipages_count_zero(self):
        body = r"""
\iffalse
\begin{figure}
  \begin{minipage}{.5\textwidth}\includegraphics{failure.pdf}\end{minipage}
  \begin{minipage}{.5\textwidth}\includegraphics{helvetica.png}\end{minipage}
\end{figure}
\fi
\begin{figure}\includegraphics{one.png}\caption{One.}\end{figure}
"""
        self.assertEqual(count_subfigures(drop_dead_code(body)), 0)

    def test_tabular_image_grid_counts_panels(self):
        body = r"""
\begin{figure}
\begin{tabular}{cc}
 \includegraphics{a.png} & \includegraphics{b.png} \\
 a) & b)
\end{tabular}
\caption{Grid.}
\end{figure}
"""
        self.assertEqual(count_subfigures(body), 2)

    def test_flat_xml_would_fail_figures_check(self):
        """Inventory 2 vs a single <fig> (no fig-group) is the hole this count closes."""
        body = r"""
\begin{figure}
  \begin{minipage}{.48\linewidth}\includegraphics{left.png}\end{minipage}
  \begin{minipage}{.48\linewidth}\includegraphics{right.png}\end{minipage}
  \caption{Two panels.}
\end{figure}
"""
        from lxml import etree
        root = etree.fromstring(b"<article><body><fig id='f1'><graphic/></fig></body></article>")
        subs = [f for f in root.findall(".//fig") if f.getparent() is not None and f.getparent().tag == "fig-group"]
        self.assertEqual(count_subfigures(body), 2)
        self.assertLess(len(subs), 2)


if __name__ == "__main__":
    unittest.main()
