"""run_history.jsonl follows LATEX_JATS_OUTPUT / common.OUTPUT_DIR at call time."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import common, runlog  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]


class RunHistoryFollowsOutputDir(unittest.TestCase):
    def test_record_with_env_does_not_touch_data(self):
        tmp = Path(tempfile.mkdtemp())
        data_rh = ROOT / "data" / "run_history.jsonl"
        data_out_rh = ROOT / "data" / "output" / "run_history.jsonl"
        before = {}
        for p in (data_rh, data_out_rh):
            before[p] = hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
        pid = "9999.00099v1"
        (tmp / pid).mkdir(parents=True)
        with mock.patch.object(common, "OUTPUT_DIR", tmp):
            runlog.record(
                pid, datetime.now(timezone.utc), ["fidelity"], 0.0, "ACCEPTED", None, ["--no-model"],
            )
        self.assertTrue((tmp / pid / "run_history.jsonl").is_file())
        self.assertTrue((tmp / "run_history.jsonl").is_file())
        for p, h in before.items():
            now = hashlib.sha256(p.read_bytes()).hexdigest() if p.exists() else None
            self.assertEqual(now, h, p)
        line = json.loads((tmp / "run_history.jsonl").read_text().splitlines()[-1])
        self.assertEqual(line["paper_id"], pid)


if __name__ == "__main__":
    unittest.main()
