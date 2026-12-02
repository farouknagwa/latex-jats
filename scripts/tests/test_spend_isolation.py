"""P10c C: tests never write the real spend report."""
from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import unittest
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.common import PROJECT_ROOT  # noqa: E402
from src import ledger  # noqa: E402

SPEND_ROOT = PROJECT_ROOT / "data" / "spend"


def _hashes_under(root: Path) -> dict[str, str]:
    if not root.is_dir():
        return {}
    out = {}
    for p in sorted(root.rglob("*")):
        if p.is_file():
            out[str(p.relative_to(root))] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


class TestSpendIsolation(unittest.TestCase):
    def test_run_id_unset_spend_dir_outside_data_and_append_stays_temporary(self):
        before = _hashes_under(SPEND_ROOT)
        today = SPEND_ROOT / date.today().isoformat()
        hashes_today_before = _hashes_under(today) if today.is_dir() else None

        self.assertNotIn("LATEX_JATS_RUN_ID", os.environ)
        spend_dir = ledger.spend_report_dir()
        data_dir = PROJECT_ROOT / "data"
        self.assertFalse(str(spend_dir).startswith(str(data_dir) + os.sep))
        self.assertNotEqual(spend_dir, data_dir)
        self.assertTrue(Path(os.environ["LATEX_JATS_SPEND_DIR"]).resolve() == spend_dir.resolve())

        ledger.append_spend_report({
            "run_id": "test_isolation",
            "usd": 0.01,
            "paper": "x",
            "item": "paper",
            "call_id": "cid-test",
        })
        written = spend_dir / "spend_report.jsonl"
        self.assertTrue(written.is_file(), written)
        self.assertIn("test_isolation", written.read_text(encoding="utf-8"))
        self.assertFalse(str(written).startswith(str(data_dir) + os.sep))

        sub = subprocess.run(
            [sys.executable, "-c", "import os; print(os.environ.get('LATEX_JATS_SPEND_DIR',''))"],
            capture_output=True, text=True, check=True,
        )
        self.assertEqual(sub.stdout.strip(), os.environ["LATEX_JATS_SPEND_DIR"])

        after = _hashes_under(SPEND_ROOT)
        self.assertEqual(before, after)
        hashes_today_after = _hashes_under(today) if today.is_dir() else None
        self.assertEqual(hashes_today_before, hashes_today_after)


if __name__ == "__main__":
    unittest.main()
