import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lxml import etree
from assemble import wrap_loose_text

class LooseText(unittest.TestCase):
    def run_on(self, xml):
        root = etree.fromstring(xml)
        wrap_loose_text(root)
        return etree.tostring(root, encoding="unicode")

    def test_tail_text_wrapped(self):
        self.assertEqual(self.run_on("<sec><title>T</title><p>a</p>arabic<p>b</p></sec>"),
                         "<sec><title>T</title><p>a</p><p>arabic</p><p>b</p></sec>")

    def test_inline_element_wrapped(self):
        self.assertEqual(self.run_on('<sec><title>T</title><named-content>x</named-content> y<p>b</p></sec>'),
                         '<sec><title>T</title><p><named-content>x</named-content> y</p><p>b</p></sec>')

    def test_valid_untouched(self):
        x = "<sec><title>T</title>\n<p>a</p>\n</sec>"
        self.assertEqual(self.run_on(x), x)

if __name__ == "__main__":
    unittest.main()
