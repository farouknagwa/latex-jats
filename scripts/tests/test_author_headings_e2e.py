"""End to end at $0: test paper finder vs 1406.2661v1 headings (no model)."""
from __future__ import annotations

import json
import sys
import tarfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from latex_digest import (  # noqa: E402
    DigestReply, HeadingCommand, MacroDef, coverage_problems, required_sites,
)
from src.headings import find_headings  # noqa: E402
from src.texutil import split_document  # noqa: E402
import structure  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "data" / "input" / "1406.2661v1_authorheads.tar.gz"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "author_headings" / "digest_reply.json"
STRUCT = ROOT / "data" / "output" / "1406.2661v1" / "04_structure" / "structure.json"


def _flat_from_archive() -> str:
    with tarfile.open(ARCHIVE) as tar:
        tex = tar.extractfile("adversarial.tex").read().decode("utf-8")
    return tex


class AuthorHeadingsE2E(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not ARCHIVE.exists():
            raise unittest.SkipTest("test archive absent")
        cls.flat = _flat_from_archive()
        cls.fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        cls.reply = DigestReply.model_validate(cls.fixture)

    def test_verifier_accepts_fixture(self):
        from latex_digest import consistency_problems
        req, leftover = required_sites(self.flat, {}, set())
        self.assertEqual(len(self.reply.heading_commands), 8)
        p = coverage_problems(req, leftover, list(self.reply.macros),
                              list(self.reply.heading_commands), [], [], [], self.flat)
        # fixture is the heading-command rows; missing unrelated macros is ok for this test
        heading_names = {h.name for h in self.reply.heading_commands}
        heading_probs = [x for x in p if any(n in x for n in heading_names)]
        self.assertFalse(heading_probs, heading_probs)
        self.assertEqual(consistency_problems(list(self.reply.macros), list(self.reply.heading_commands)), [])

    def test_broken_copy_rejected(self):
        bad = MacroDef(name="mysection", source=r"\newcommand{\mysection}[1]{NOPE}",
                       body="NOPE", location="main_flat.tex preamble")
        from latex_digest import check_verbatim_containment
        p = check_verbatim_containment(bad, self.flat, {}, set())
        self.assertTrue(p)

    def test_finder_ten_rows(self):
        _, body, _ = split_document(self.flat)
        digest = {"heading_commands": [h.model_dump() for h in self.reply.heading_commands]}
        rows = [r for r in find_headings(body, digest, flat=self.flat) if "command" in r]
        self.assertEqual(len(rows), 10)
        cached = json.loads(STRUCT.read_text(encoding="utf-8"))["headings"]
        got = [(r["command"], bool(r["starred"]), r["title"]) for r in rows]
        want = [(h["command"], bool(h["starred"]), h["title"]) for h in cached]
        self.assertEqual(got, want)
        via_n = sum(1 for r in rows if r.get("via"))
        self.assertEqual(via_n, 7)

    def test_refresh_offsets_with_1406_cache(self):
        cached = json.loads(STRUCT.read_text(encoding="utf-8"))
        _, body, _ = split_document(self.flat)
        digest = {"heading_commands": [h.model_dump() for h in self.reply.heading_commands]}
        rows = [r for r in find_headings(body, digest, flat=self.flat) if "command" in r]
        self.assertTrue(structure.refresh_offsets(cached, rows))


if __name__ == "__main__":
    unittest.main()
