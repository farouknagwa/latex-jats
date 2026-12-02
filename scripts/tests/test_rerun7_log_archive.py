"""pipeline --update moves a stage's old call logs to 00_api_call_logs_archive/, never deletes them."""
from __future__ import annotations

import io
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pipeline  # noqa: E402
import status  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402


def make_log(root: Path, name: str, step: str, status_: str = "success") -> Path:
    d = root / "00_api_call_logs" / name
    d.mkdir(parents=True)
    (d / "call.json").write_text(json.dumps({"step": step, "page_number": "paper", "status": status_,
                                             "attempt": 1, "max_attempts": 1, "call_id": name,
                                             "timestamp": "2026-01-01T00:00:00+00:00"}), encoding="utf-8")
    (d / "contents_02_text.txt").write_text("payload " + name, encoding="utf-8")
    return d


class ArchiveInsteadOfDelete(TempPaper):
    def setUp(self):
        super().setUp()
        d = self.dir / "03_latex_digest"
        d.mkdir()
        (d / "latex_digest.json").write_text("{}", encoding="utf-8")

    def run_clear(self, update=True, names=("latex_digest",)):
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            pipeline.clear_logs(self.pid, list(names), update)
        return buf.getvalue()

    def test_update_moves_logs_with_contents_intact(self):
        a = make_log(self.dir, "2026-01-01T00-00-00_paper_latex_digest", "latex_digest")
        b = make_log(self.dir, "2026-01-01T00-01-00_fix_01_latex_digest", "latex_digest", "error")
        other = make_log(self.dir, "2026-01-01T00-02-00_paper_structure", "structure")
        before = {p.name: (p / "call.json").read_bytes() for p in (a, b)}
        text = self.run_clear()
        self.assertFalse(a.exists())
        self.assertFalse(b.exists())
        self.assertTrue(other.exists(), "another stage's logs are untouched")
        archives = list((self.dir / pipeline.LOG_ARCHIVE).iterdir())
        self.assertEqual(len(archives), 1)
        self.assertRegex(archives[0].name, r"^\d{8}T\d{6}Z_latex_digest$")
        for name, data in before.items():
            self.assertEqual((archives[0] / name / "call.json").read_bytes(), data)
            self.assertTrue((archives[0] / name / "contents_02_text.txt").is_file())
        self.assertIn("archived 2 old `latex_digest` call logs", text)
        self.assertIn("nothing deleted", text)

    def test_archived_calls_neither_count_nor_replay(self):
        make_log(self.dir, "2026-01-01T00-01-00_fix_01_latex_digest", "latex_digest", "error")
        self.assertTrue(status.failed_calls(self.pid)[0])
        self.run_clear()
        self.assertEqual(status.failed_calls(self.pid)[0], [], "archived calls are out of the status gate")
        self.assertEqual(list((self.dir / "00_api_call_logs").glob("*/call.json")), [])

    def test_two_updates_in_the_same_second_do_not_collide(self):
        make_log(self.dir, "x1_latex_digest", "latex_digest")
        self.run_clear()
        make_log(self.dir, "x2_latex_digest", "latex_digest")
        with mock.patch.object(pipeline, "datetime") as dt:
            first = sorted((self.dir / pipeline.LOG_ARCHIVE).iterdir())[0].name.split("_")[0]
            dt.now.return_value.strftime.return_value = first
            self.run_clear()
        names = sorted(p.name for p in (self.dir / pipeline.LOG_ARCHIVE).iterdir())
        self.assertEqual(len(names), 2, names)
        self.assertTrue(any(n.endswith("_latex_digest_2") for n in names), names)

    def test_no_update_keeps_logs_in_place(self):
        a = make_log(self.dir, "2026-01-01T00-00-00_paper_latex_digest", "latex_digest")
        text = self.run_clear(update=False)
        self.assertTrue(a.exists())
        self.assertFalse((self.dir / pipeline.LOG_ARCHIVE).exists())
        self.assertIn("folder is not empty", text)


if __name__ == "__main__":
    unittest.main()
