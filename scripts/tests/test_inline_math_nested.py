import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.texutil import scan_math


class NestedInlineMath(unittest.TestCase):
    def test_mbox_with_inner_dollars_is_one_span(self):
        t = r"see ${\bf A}_\mu={\mbox{\boldmath $\Phi$}_0}A_\mu$, done"
        s = scan_math(t)
        self.assertEqual(len(s), 1)
        self.assertTrue(s[0].inner.endswith("A_\\mu"))

    def test_plain_spans_unchanged(self):
        self.assertEqual([x.inner for x in scan_math("$a$ and $b{c}$")], ["a", "b{c}"])

    def test_unbalanced_falls_back(self):
        self.assertEqual([x.inner for x in scan_math("$a{b$ x\n\n y")], ["a{b"])
