"""Output layout: one folder per pipeline stage, numbered in pipeline order; old folders are renamed on first use."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pipeline  # noqa: E402
from src import common  # noqa: E402


class LayoutTest(unittest.TestCase):
    def test_numbered_in_pipeline_order(self):
        names = [s[0] for s in pipeline.STAGES]
        self.assertEqual(names[-1], "overview")
        self.assertEqual(list(common.STAGE_DIRS), names[:-1])
        for i, name in enumerate(names[:-1], 1):
            self.assertEqual(common.STAGE_DIRS[name], f"{i:02d}_{name}")
        self.assertEqual(common.OVERVIEW_DIR.name, "20_overview")

    def test_legacy_folders_migrate(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(common, "OUTPUT_DIR", Path(tmp)):
            old = Path(tmp) / "p" / "05b_doi"
            old.mkdir(parents=True)
            (old / "doi.json").write_text("{}")
            (Path(tmp) / "p" / "status.json").write_text("{}")
            self.assertTrue((common.stage_dir("p", "doi") / "doi.json").is_file())
            self.assertFalse(old.exists())
            self.assertEqual(common.status_file("p"), Path(tmp) / "p" / "17_status" / "status.json")
            self.assertTrue(common.status_file("p").is_file())

    def test_legacy_macros_folder_and_file_migrate(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(common, "OUTPUT_DIR", Path(tmp)):
            old = Path(tmp) / "p" / "03_macros"
            old.mkdir(parents=True)
            (old / "macros.json").write_text('{"theorems": []}\n')
            dest = common.stage_dir("p", "latex_digest", create=False)
            self.assertEqual(dest, Path(tmp) / "p" / "03_latex_digest")
            self.assertTrue((dest / "latex_digest.json").is_file())
            self.assertFalse(old.exists())
            self.assertFalse((dest / "macros.json").exists())

    def test_overview_dir_follows_scratch_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "scratch" / "output"
            env = {"LATEX_JATS_OUTPUT": str(out), "LATEX_JATS_OVERVIEW": ""}
            with mock.patch.dict("os.environ", env, clear=False):
                self.assertEqual(common.overview_dir(), Path(tmp) / "scratch" / "20_overview")
            with mock.patch.dict("os.environ", {"LATEX_JATS_OVERVIEW": str(Path(tmp) / "ov")}, clear=False):
                self.assertEqual(common.overview_dir(), Path(tmp) / "ov")

    def test_relative_output_is_made_absolute(self):  # S10: "." put 20_overview inside the output folder
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp).resolve() / "out"
            out.mkdir()
            code = ("import sys; sys.path.insert(0, sys.argv[1]); from src import common; "
                    "print(common.OUTPUT_DIR); print(common.OVERVIEW_DIR)")
            run = subprocess.run([sys.executable, "-B", "-c", code, str(Path(__file__).resolve().parents[1])],
                                 cwd=out, capture_output=True, text=True, timeout=60,
                                 env={**os.environ, "LATEX_JATS_OUTPUT": ".", "LATEX_JATS_OVERVIEW": ""})
            self.assertEqual(run.returncode, 0, run.stderr)
            output, overview = map(Path, run.stdout.split())
            self.assertEqual(output.resolve(), out)
            self.assertTrue(output.is_absolute() and overview.is_absolute())
            self.assertEqual(overview.resolve(), Path(tmp).resolve() / "20_overview")


if __name__ == "__main__":
    unittest.main()
