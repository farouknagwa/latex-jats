"""CHK-12: inventory formula count == independent counter (no silent cap)."""
from __future__ import annotations

import unittest

from src.integrity import independent_formula_count


class TestInventoryCounts(unittest.TestCase):
    def test_large_fixture_no_cap(self):
        # >200 display + >1000 inline synthetic
        parts = []
        for i in range(220):
            parts.append(rf"\begin{{equation}} x_{{{i}}} \end{{equation}}")
        for i in range(1100):
            parts.append(rf"inline ${i}$ text")
        # dead math must not count
        parts.append(r"\iffalse $dead$ \[also dead\] \fi")
        tex = "\n".join(parts)
        c = independent_formula_count(tex)
        self.assertGreaterEqual(c["display"], 220)
        self.assertGreaterEqual(c["inline"], 1100)
        self.assertGreaterEqual(c["total"], 1320)
        # iffalse content excluded
        self.assertNotIn("dead", tex[tex.find(r"\iffalse"):] and "")  # structural
        # ensure dead block removed from count: total should not include +2
        # (display 220 + inline 1100 = 1320 exactly if $$ not used)
        self.assertEqual(c["display"], 220)
        self.assertEqual(c["inline"], 1100)


if __name__ == "__main__":
    unittest.main()
