import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from body import recheck_cache, repeated_tokens

class RepeatedTokens(unittest.TestCase):
    def test_twice_flagged(self):
        self.assertEqual(repeated_tokens("BERTXJATSINL0136X x", "<p>BERTXJATSINL0136X</p><th>BERTXJATSINL0136X</th>"), ["XJATSINL0136X"])
    def test_once_ok(self):
        self.assertEqual(repeated_tokens("a XJATSINL0001X", "<p>XJATSINL0001X</p>"), [])

class CacheRecheck(unittest.TestCase):
    def test_bad_cached_decision_dropped(self):
        c = {"a": {"source": "XJATSINL0001X", "value": "XJATSINL0001X XJATSINL0001X"},
             "b": {"source": "XJATSINL0002X", "value": "XJATSINL0002X"}}
        self.assertEqual(list(recheck_cache(c)), ["b"])


if __name__ == "__main__":
    unittest.main()
