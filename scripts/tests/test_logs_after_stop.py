"""Marker files keep paid logs; a marker alone is not reuse."""
from __future__ import annotations

import io
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pipeline  # noqa: E402
import src.common as common  # noqa: E402
from src import ledger  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402


class ClearLogsMarkers(TempPaper):
    def test_empty_digest_folder_clears(self):
        logs = self.dir / "00_api_call_logs" / "x_latex_digest"
        logs.mkdir(parents=True)
        (self.dir / "03_latex_digest").mkdir()
        pipeline.clear_logs(self.pid, ["latex_digest"], False)
        self.assertFalse(logs.exists())

    def test_marker_keeps_digest_logs(self):
        logs = self.dir / "00_api_call_logs" / "x_latex_digest"
        logs.mkdir(parents=True)
        (logs / "call.json").write_text("{}", encoding="utf-8")
        d = self.dir / "03_latex_digest"
        d.mkdir()
        (d / "required_sites.json").write_text("{}", encoding="utf-8")
        pipeline.clear_logs(self.pid, ["latex_digest"], False)
        self.assertTrue(logs.exists())

    def test_heading_pages_plan_keeps_fidelity_logs(self):
        logs = self.dir / "00_api_call_logs" / "x_heading_pages"
        logs.mkdir(parents=True)
        (logs / "call.json").write_text("{}", encoding="utf-8")
        f = self.dir / "14_fidelity"
        f.mkdir()
        (f / "heading_pages_plan.json").write_text("{}", encoding="utf-8")
        pipeline.clear_logs(self.pid, ["fidelity"], False)
        self.assertTrue(logs.exists())

    def test_update_clears_digest_logs(self):
        logs = self.dir / "00_api_call_logs" / "x_latex_digest"
        logs.mkdir(parents=True)
        d = self.dir / "03_latex_digest"
        d.mkdir()
        (d / "required_sites.json").write_text("{}", encoding="utf-8")
        pipeline.clear_logs(self.pid, ["latex_digest"], True)
        self.assertFalse(logs.exists())

    def test_clear_logs_note_folder_not_empty(self):
        logs = self.dir / "00_api_call_logs" / "x_latex_digest"
        logs.mkdir(parents=True)
        (logs / "call.json").write_text("{}", encoding="utf-8")
        d = self.dir / "03_latex_digest"
        d.mkdir()
        (d / "required_sites.json").write_text("{}", encoding="utf-8")
        buf = io.StringIO()
        with mock.patch("sys.stdout", buf):
            pipeline.clear_logs(self.pid, ["latex_digest"], False)
        self.assertIn("folder is not empty", buf.getvalue())

    def test_marker_alone_is_not_reuse(self):
        src = self.dir / "01_sources"
        src.mkdir()
        (src / "main_flat.tex").write_text(
            r"\documentclass{article}\newcommand{\x}{y}\begin{document}x\end{document}",
            encoding="utf-8",
        )
        d = self.dir / "03_latex_digest"
        d.mkdir()
        (d / "required_sites.json").write_text("{}", encoding="utf-8")
        asked = []

        def fake_ask(*a, **k):
            asked.append(k.get("item") or (a[1] if len(a) > 1 else "?"))
            raise AssertionError("asked")

        import latex_digest as digest_stage
        with mock.patch.object(sys, "argv", ["latex_digest.py", self.pid]), \
                mock.patch("src.llm.ask", fake_ask):
            with self.assertRaises(AssertionError):
                digest_stage.main()
        self.assertTrue(asked)


if __name__ == "__main__":
    unittest.main()
