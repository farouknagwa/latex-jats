"""A references chunk whose reply had a bad entry is not asked again whole: only those entries are re-asked
(`refs_NN_fix`). That later successful subset call resolves the chunk's failed call; with no such success the
failure still counts (found on 1406.2661v1_simgraph: a spurious "model call never succeeded")."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import status  # noqa: E402
from src.common import STAGE_DIRS  # noqa: E402

PID = "test.00003"


def log(root, ts, item, ok, cid, payload):
    d = root / PID / "00_api_call_logs" / f"{ts.replace(':', '-')}_{item}_{cid}-a1_references"
    d.mkdir(parents=True)
    (d / "call.json").write_text(json.dumps({"timestamp": ts, "step": "references", "page_number": item, "attempt": 1,
                                             "status": "success" if ok else "error", "max_attempts": 4, "call_id": cid}))
    (d / "contents_02_text.txt").write_text(payload)


class RefsSubsetFix(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        p = mock.patch.object(status, "paper_dir", lambda pid: self.root / pid)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        out = self.root / PID / STAGE_DIRS["references"]
        out.mkdir(parents=True)
        (out / "references.json").write_text("{}")
        log(self.root, "2026-12-16T13:48:49+00:00", "refs_01", False, "c1", "chunk")

    def test_later_subset_success_resolves(self):
        log(self.root, "2026-12-16T13:49:35+00:00", "refs_01_fix", True, "c2", "subset")
        bad, resolved = status.failed_calls(PID)
        self.assertEqual(bad, [])
        self.assertEqual(resolved[0]["how"], "failed entries re-asked in a later successful subset call")

    def test_no_subset_call_still_fails(self):
        self.assertIn("never succeeded", status.failed_calls(PID)[0][0])

    def test_subset_before_the_failure_does_not_resolve(self):
        log(self.root, "2026-12-16T13:40:00+00:00", "refs_01_fix", True, "c3", "subset")
        self.assertEqual(len(status.failed_calls(PID)[0]), 1)

    def test_other_chunk_does_not_resolve(self):
        log(self.root, "2026-12-16T13:49:35+00:00", "refs_02_fix", True, "c4", "subset")
        self.assertEqual(len(status.failed_calls(PID)[0]), 1)


if __name__ == "__main__":
    unittest.main()
