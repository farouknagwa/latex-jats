"""status.digest_superseded: written_at, never file times."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import src.common as common  # noqa: E402
import status  # noqa: E402
from src import ledger  # noqa: E402


PID = "9999.supersede"


def _call_json(folder: Path, **extra):
    data = {
        "timestamp": extra.pop("timestamp"),
        "status": extra.pop("status", "error"),
        "step": extra.pop("step", "latex_digest"),
        "page_number": extra.pop("item", "paper"),
        "attempt": extra.pop("attempt", 1),
        "max_attempts": extra.pop("max_attempts", 4),
        "call_id": extra.pop("call_id", folder.name[-12:]),
        **extra,
    }
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "call.json").write_text(json.dumps(data), encoding="utf-8")
    (folder / "contents_02_text.txt").write_text("payload", encoding="utf-8")


class DigestSuperseded(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.dir = self.tmp / PID
        self.dir.mkdir()
        self.logs = self.dir / "00_api_call_logs"
        self.logs.mkdir()
        fake = lambda pid: self.tmp / pid  # noqa: E731
        self.patches = [
            mock.patch.object(common, "OUTPUT_DIR", self.tmp),
            mock.patch.object(common, "paper_dir", fake),
            mock.patch.object(status, "paper_dir", fake),
            mock.patch.object(ledger, "paper_dir", fake),
        ]
        for p in self.patches:
            p.start()
        os.environ["LATEX_JATS_OUTPUT"] = str(self.tmp)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        os.environ.pop("LATEX_JATS_OUTPUT", None)
        shutil.rmtree(self.tmp, ignore_errors=True)

    def _digest(self, written_at: str):
        d = self.dir / "03_latex_digest"
        d.mkdir(exist_ok=True)
        (d / "latex_digest.json").write_text(json.dumps({"written_at": written_at, "macros": []}), encoding="utf-8")

    def test_one_run_resolved(self):
        _call_json(self.logs / "2026-01-01T00-00-00_digest_03_latex_digest",
                   timestamp="2026-01-01T00:00:00+00:00", item="digest_03", status="error",
                   finish_reason="MAX_TOKENS", max_attempts=4, call_id="c1")
        _call_json(self.logs / "2026-01-01T00-00-10_digest_03a_latex_digest",
                   timestamp="2026-01-01T00:00:10+00:00", item="digest_03a", status="success", call_id="c2")
        _call_json(self.logs / "2026-01-01T00-00-20_digest_03b_latex_digest",
                   timestamp="2026-01-01T00:00:20+00:00", item="digest_03b", status="success", call_id="c3")
        _call_json(self.logs / "2026-01-01T00-00-30_fix_01_latex_digest",
                   timestamp="2026-01-01T00:00:30+00:00", item="fix_01", status="error",
                   max_attempts=1, call_id="c4")
        _call_json(self.logs / "2026-01-01T00-00-40_fix_02_latex_digest",
                   timestamp="2026-01-01T00:00:40+00:00", item="fix_02", status="success", call_id="c5")
        self._digest("2026-01-01T00:01:00+00:00")
        bad, resolved = status.failed_calls(PID)
        self.assertEqual(bad, [])
        self.assertEqual(len(resolved), 2)
        self.assertTrue(all("written_at" in r["proof"] for r in resolved))

    def test_across_runs(self):
        _call_json(self.logs / "2026-01-01T00-00-00_fix_01_latex_digest",
                   timestamp="2026-01-01T00:00:00+00:00", item="fix_01", status="error",
                   max_attempts=1, call_id="old")
        (self.dir / "03_latex_digest").mkdir(exist_ok=True)
        (self.dir / "03_latex_digest" / "required_sites.json").write_text("{}", encoding="utf-8")
        bad, resolved = status.failed_calls(PID)
        self.assertTrue(bad)
        self.assertFalse(resolved)
        self._digest("2026-01-02T00:00:00+00:00")
        _call_json(self.logs / "2026-01-02T00-00-00_paper_latex_digest",
                   timestamp="2026-01-02T00:00:00+00:00", item="paper", status="success", call_id="new")
        bad, resolved = status.failed_calls(PID)
        self.assertEqual(bad, [])
        self.assertEqual(len(resolved), 1)

    def test_stays_unresolved_equal_and_older(self):
        _call_json(self.logs / "2026-01-01T00-00-00_paper_latex_digest",
                   timestamp="2026-01-01T00:00:10+00:00", item="paper", status="error",
                   max_attempts=4, attempt=4, call_id="c1")
        self._digest("2026-01-01T00:00:10+00:00")  # equal
        bad, _ = status.failed_calls(PID)
        self.assertTrue(any("exhausted" in x for x in bad))
        self._digest("2026-01-01T00:00:00+00:00")  # older
        bad, _ = status.failed_calls(PID)
        self.assertTrue(bad)

    def test_failed_update_not_cleared_by_unused_interrupted(self):
        self._digest("2026-01-01T00:00:00+00:00")
        _call_json(self.logs / "2026-01-01T00-00-00_paper_ok_latex_digest",
                   timestamp="2026-01-01T00:00:00+00:00", item="paper", status="success", call_id="ok")
        _call_json(self.logs / "2026-01-02T00-00-00_paper_bad_latex_digest",
                   timestamp="2026-01-02T00:00:00+00:00", item="paper", status="error",
                   max_attempts=4, call_id="bad")
        bad, resolved = status.failed_calls(PID)
        self.assertTrue(any("paper" in x for x in bad))
        self.assertFalse(any(r.get("how") == "output kept from an earlier successful call" for r in resolved))

    def test_no_timestamp_unresolved(self):
        folder = self.logs / "2026-01-01T00-00-00_paper_latex_digest"
        folder.mkdir(parents=True)
        (folder / "call.json").write_text(json.dumps({
            "status": "error", "step": "latex_digest", "page_number": "paper",
            "attempt": 4, "max_attempts": 4, "call_id": "x",
        }), encoding="utf-8")
        (folder / "contents_02_text.txt").write_text("p", encoding="utf-8")
        self._digest("2026-01-02T00:00:00+00:00")
        bad, resolved = status.failed_calls(PID)
        self.assertTrue(bad)
        self.assertEqual(resolved, [])

    def test_exhausted_uses_logged_max(self):
        # a call asked once (latex_digest) is reported as such, not as "exhausted 1 attempts"
        _call_json(self.logs / "2026-01-01T00-00-00_fix_01_latex_digest",
                   timestamp="2026-01-01T00:00:00+00:00", item="fix_01", status="error",
                   max_attempts=1, attempt=1, call_id="c1")
        bad, _ = status.failed_calls(PID)
        self.assertFalse(any("exhausted 1 attempts" in x for x in bad), bad)
        self.assertTrue(any("rejected on its only attempt" in x and "1 latex_digest call(s), 1 rejected, "
                            "1 fix round(s)" in x for x in bad), bad)

    def test_single_attempt_message_counts_the_stage_calls_and_fix_rounds(self):
        """rerun6 2106: 17 latex_digest calls, the status said "exhausted 1 attempts"."""
        rows = [("paper", "success"), ("digest_01", "success"), ("digest_02", "success"),
                ("fix_01", "error"), ("fix_02", "error"), ("fix_02a", "success"), ("fix_03", "error")]
        for i, (item, st) in enumerate(rows):
            _call_json(self.logs / f"2026-01-01T00-00-0{i}_{item}_latex_digest",
                       timestamp=f"2026-01-01T00:00:0{i}+00:00", item=item, status=st,
                       max_attempts=1, attempt=1, call_id=f"c{i}")
        bad, _ = status.failed_calls(PID)
        self.assertEqual(len(bad), 3, bad)
        for line in bad:
            self.assertIn("7 latex_digest call(s), 3 rejected, 4 fix round(s)", line)
        self.assertTrue(any(line.endswith("(2026-01-01T00-00-03_fix_01_latex_digest, 1 attempt(s))") for line in bad))

    def test_multi_attempt_message_says_used_of_allowed(self):
        for a in (1, 2, 3, 4):
            _call_json(self.logs / f"2026-01-01T00-00-0{a}_refs_01_references",
                       timestamp=f"2026-01-01T00:00:0{a}+00:00", item="refs_01", status="error",
                       step="references", max_attempts=4, attempt=a, call_id="r1")
        bad, _ = status.failed_calls(PID)
        self.assertEqual(len(bad), 1, bad)
        self.assertIn("model call exhausted 4 of 4 attempts: references refs_01", bad[0])

    def test_structure_not_cleared_by_digest_written_at(self):
        _call_json(self.logs / "2026-01-01T00-00-00_paper_structure",
                   timestamp="2026-01-01T00:00:00+00:00", item="paper", status="error",
                   step="structure", max_attempts=4, call_id="s1")
        self._digest("2026-01-02T00:00:00+00:00")
        bad, resolved = status.failed_calls(PID)
        self.assertTrue(any("structure" in x for x in bad))


if __name__ == "__main__":
    unittest.main()
