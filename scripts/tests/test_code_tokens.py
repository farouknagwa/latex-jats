"""Regression (1810.04805): a formula token inside {\\tt ...} (pandoc Code) was printed literally."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.jats_walk import Context, WalkResult, Walker  # noqa: E402


class CodeTokens(unittest.TestCase):
    def test_token_in_code_is_resolved(self):
        ctx = Context(tokens={"XJATSINL0001X": {"kind": "INL", "tex": "x", "source": "$x$", "env": "$"}},
                      formulas={}, ref_ids={}, image_names={}, raw_decisions={})
        r = WalkResult()
        xml = Walker(ctx, r).inline({"t": "Code", "c": [["", [], []], "a < XJATSINL0001X b"]})
        self.assertNotIn("XJATSINL0001X", xml.replace('"XJATSINL0001X"', ""))
        self.assertIn("XJATSINL0001X", r.used_tokens)
        self.assertIn("&lt;", xml)


if __name__ == "__main__":
    unittest.main()
