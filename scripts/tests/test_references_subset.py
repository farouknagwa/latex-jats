"""A keyed references failure retries only the failing entries, not the whole chunk."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from references import RefsReply, Segment, TaggedRef, make_check, subset_retry_keys  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


def _seg(text: str, field: str = "none", person: int = 0) -> Segment:
    return Segment(text=text, field=field, person=person, role="none")


def _tagged(key: str, segs: list[Segment], ptype: str = "journal") -> TaggedRef:
    return TaggedRef(key=key, publication_type=ptype, language="", segments=segs)  # type: ignore[arg-type]


class SubsetRetryKeys(unittest.TestCase):
    def test_keyed_problems_return_those_keys(self):
        batch = {"a", "b", "c"}
        got = subset_retry_keys(
            ["a: segments joined do not equal the entry text; first difference at character 0: expected 'x', got 'y'",
             "advice: b: source 'J, NY' ends with 'NY'"],
            batch,
        )
        self.assertEqual(got, {"a"})

    def test_missing_entry_is_keyed(self):
        self.assertEqual(subset_retry_keys(["a: missing from the reply"], {"a", "b"}), {"a"})

    def test_duplicate_entry_is_keyed(self):
        self.assertEqual(subset_retry_keys(["a: appears more than once"], {"a", "b"}), {"a"})

    def test_unknown_extra_is_dropped_not_chunk_level(self):
        # extras are omitted from make_check problems; leftover unkeyed text is still chunk-level
        self.assertIsNone(subset_retry_keys(["unknown entry key 'z'"], {"a", "b"}))

    def test_mix_of_missing_and_field(self):
        got = subset_retry_keys(
            ["a: missing from the reply", "b: year segment '1999' is not the entry's year 2001"],
            {"a", "b", "c"},
        )
        self.assertEqual(got, {"a", "b"})


class MakeCheckSubset(unittest.TestCase):
    def setUp(self):
        self.batch = [{"key": "a", "text": "Smith 2001 Title."},
                      {"key": "b", "text": "Jones 2002 Other."}]
        self.check = make_check(self.batch)

    def test_faithful_passes(self):
        reply = RefsReply(refs=[
            _tagged("a", [_seg("Smith ", "surname", 1), _seg("2001", "year"), _seg(" Title.", "article-title")]),
            _tagged("b", [_seg("Jones ", "surname", 1), _seg("2002", "year"), _seg(" Other.", "article-title")]),
        ])
        hard = [p for p in self.check(reply) if not p.startswith("advice:")]
        self.assertEqual(hard, [])

    def test_missing_is_keyed(self):
        reply = RefsReply(refs=[
            _tagged("a", [_seg("Smith 2001 Title.")]),
        ])
        problems = self.check(reply)
        self.assertTrue(any(p.startswith("b: missing") for p in problems), problems)
        keys = subset_retry_keys([p for p in problems if not p.startswith("advice:")], {"a", "b"})
        self.assertEqual(keys, {"b"})

    def test_duplicate_is_keyed(self):
        reply = RefsReply(refs=[
            _tagged("a", [_seg("Smith 2001 Title.")]),
            _tagged("a", [_seg("Smith 2001 Title.")]),
            _tagged("b", [_seg("Jones 2002 Other.")]),
        ])
        problems = self.check(reply)
        self.assertTrue(any(p.startswith("a: appears more than once") for p in problems), problems)
        keys = subset_retry_keys([p for p in problems if not p.startswith("advice:")], {"a", "b"})
        self.assertEqual(keys, {"a"})

    def test_unknown_extra_dropped_when_batch_complete(self):
        reply = RefsReply(refs=[
            _tagged("a", [_seg("Smith 2001 Title.")]),
            _tagged("b", [_seg("Jones 2002 Other.")]),
            _tagged("z", [_seg("ghost")]),
        ])
        hard = [p for p in self.check(reply) if not p.startswith("advice:")]
        self.assertEqual(hard, [])

    def test_year_segment_must_be_the_only_year_in_the_text(self):
        reply = RefsReply(refs=[
            _tagged("a", [_seg("Smith ", "surname", 1), _seg("1999", "year"), _seg(" Title.", "article-title")]),
            _tagged("b", [_seg("Jones 2002 Other.")]),
        ])
        problems = self.check(reply)
        self.assertTrue(any("year segment" in p and p.startswith("a:") for p in problems), problems)

    def test_article_title_only_a_year_fails(self):
        reply = RefsReply(refs=[
            _tagged("a", [_seg("Smith ", "surname", 1), _seg("2001", "article-title"), _seg(" Title.")]),
            _tagged("b", [_seg("Jones 2002 Other.")]),
        ])
        problems = self.check(reply)
        self.assertTrue(any("article-title" in p and "year or volume" in p for p in problems), problems)

    def test_two_years_in_text_does_not_guess(self):
        batch = [{"key": "a", "text": "Smith 2001 reviewed 1999."}]
        reply = RefsReply(refs=[
            _tagged("a", [_seg("Smith ", "surname", 1), _seg("2001", "year"), _seg(" reviewed 1999.")]),
        ])
        hard = [p for p in make_check(batch)(reply) if not p.startswith("advice:")]
        self.assertEqual(hard, [])


class LiveStoredMixedRefs(unittest.TestCase):
    """New mixed-citation field rules must not fail stored replies of the sample papers."""

    def test_stored_replies_pass_year_and_title_rules(self):
        out = ROOT / "data" / "output"
        if not out.is_dir():
            self.skipTest("no data/output")
        found = list(out.glob("*/06_references/references.json"))
        self.assertTrue(found, "expected live references.json")
        for path in found:
            if "authorheads" in str(path):
                continue
            data = json.loads(path.read_text(encoding="utf-8"))
            mixed = [r for r in data.get("refs") or [] if not r.get("element") and r.get("segments") and r.get("text")]
            if not mixed:
                continue
            check = make_check([{"key": r["key"], "text": r["text"]} for r in mixed])
            refs = []
            for r in mixed:
                segs = [Segment(text=s["text"], field=s.get("field") or "none",
                                person=int(s.get("person") or 0),
                                role=s.get("role") or "none") for s in r["segments"]]
                refs.append(TaggedRef(key=r["key"],
                                      publication_type=r.get("publication_type") or "other",
                                      language=r.get("language") or "",
                                      segments=segs))
            hard = [p for p in check(RefsReply(refs=refs)) if not p.startswith("advice:")]
            self.assertEqual(hard, [], f"{path}: {hard[:3]}")


if __name__ == "__main__":
    unittest.main()
