"""F9 / F7: local-paper identifiers and placeholder pub-date (temp tree, not data/output)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import assemble  # noqa: E402


class IdentifiersAndPubdate(unittest.TestCase):
    def test_local(self):
        arxiv = {"source": "local", "published": "2026-11-11", "published_source": "placeholder-run-date"}
        ids, posted, self_uri = assemble.identifiers_and_pubdate("manualdemo_a", arxiv)
        joined = "".join(ids) + posted + self_uri
        self.assertIn('pub-id-type="publisher-id"', joined)
        self.assertIn("manualdemo_a", joined)
        self.assertNotIn('pub-id-type="arxiv"', joined)
        self.assertNotIn("10.48550", joined)
        self.assertNotIn("arxiv.org/abs", joined)
        self.assertEqual(joined.count("<pub-date"), 1)
        self.assertIn('date-type="pub"', posted)
        self.assertIn("2026-11-11", posted)
        self.assertIn("<day>11</day>", posted)

    def test_arxiv_unchanged(self):
        arxiv = {"published": "2014-06-10T18:58:17Z", "license": "http://arxiv.org/licenses/nonexclusive-distrib/1.0/"}
        ids, posted, self_uri = assemble.identifiers_and_pubdate("1406.2661v1", arxiv)
        joined = "".join(ids) + posted + self_uri
        self.assertIn('pub-id-type="arxiv"', joined)
        self.assertIn("10.48550/arXiv.1406.2661", joined)
        self.assertIn("arxiv.org/abs/1406.2661v1", self_uri)
        self.assertIn('date-type="preprint"', posted)
        self.assertNotIn('date-type="pub"', posted)
        self.assertNotIn("publisher-id", joined)


if __name__ == "__main__":
    unittest.main()
