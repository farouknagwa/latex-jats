"""A failed or interrupted re-ask of a one-file stage (front, structure, references, macros)
whose output file is still the one an earlier successful call wrote is not in the output
(2610.36326 front, Task 7: the re-ask was stopped after 3 rejected attempts)."""
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import status  # noqa: E402
from src.common import STAGE_DIRS  # noqa: E402

PID = "test.00002"


def log(root, ts, attempt, ok, payload, cid, step="front"):
    d = root / PID / "00_api_call_logs" / f"{ts.replace(':', '-')}_paper_{cid}-a{attempt}_{step}"
    d.mkdir(parents=True)
    (d / "call.json").write_text(json.dumps({"timestamp": ts, "step": step, "page_number": "paper", "attempt": attempt,
                                             "status": "success" if ok else "error", "max_attempts": 4,
                                             "call_id": cid}))
    (d / "contents_02_text.txt").write_text(payload)


def epoch(ts):
    return datetime.fromisoformat(ts).timestamp()


class Interrupted(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        p = mock.patch.object(status, "paper_dir", lambda pid: self.root / pid)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)
        log(self.root, "2026-10-29T16:10:35+00:00", 1, True, "old", "ok1")
        for a, t in ((1, "06:40:26"), (2, "06:41:51"), (3, "06:43:55")):
            log(self.root, f"2026-11-02T{t}+00:00", a, False, "new", "bad1")
        self.out = self.root / PID / STAGE_DIRS["front"] / "front.json"
        self.out.parent.mkdir(parents=True)
        self.out.write_text("{}")

    def touch(self, ts):
        os.utime(self.out, (epoch(ts), epoch(ts)))

    def test_output_from_earlier_success_resolves(self):
        self.touch("2026-10-29T16:10:40+00:00")
        bad, resolved = status.failed_calls(PID)
        self.assertEqual(bad, [])
        self.assertEqual(resolved[0]["how"], "output kept from an earlier successful call")

    def test_output_written_after_failed_call_does_not_resolve(self):
        self.touch("2026-11-02T06:50:00+00:00")
        self.assertIn("never succeeded", status.failed_calls(PID)[0][0])

    def test_no_earlier_success_does_not_resolve(self):
        self.touch("2026-10-29T16:00:00+00:00")  # written before the only success
        self.assertEqual(len(status.failed_calls(PID)[0]), 1)

    def test_missing_output_does_not_resolve(self):
        self.out.unlink()
        self.assertEqual(len(status.failed_calls(PID)[0]), 1)


if __name__ == "__main__":
    unittest.main()
