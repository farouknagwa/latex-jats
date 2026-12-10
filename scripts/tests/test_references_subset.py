"""A keyed references failure retries only the failing entries, not the whole chunk."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from references import subset_retry_keys  # noqa: E402


class SubsetRetryKeys(unittest.TestCase):
    def test_keyed_problems_return_those_keys(self):
        batch = {"a", "b", "c"}
        got = subset_retry_keys(
            ["a: segments joined do not equal the entry text; first difference at character 0: expected 'x', got 'y'",
             "advice: b: source 'J, NY' ends with 'NY'"],
            batch,
        )
        self.assertEqual(got, {"a"})

    def test_missing_entry_is_chunk_level(self):
        self.assertIsNone(subset_retry_keys(["entry 'a' must appear exactly once (found 0)"], {"a", "b"}))

    def test_unknown_key_is_chunk_level(self):
        self.assertIsNone(subset_retry_keys(["unknown entry key 'z'"], {"a", "b"}))
