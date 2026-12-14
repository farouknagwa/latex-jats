"""Output layout: one folder per pipeline stage, numbered in pipeline order; old folders are renamed on first use."""

from __future__ import annotations

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))
import pipeline  # noqa: E402
from src import common  # noqa: E402

# the layout before 2026-12-14, when 07_doi sat between references and normalize
OLD_NAMES = {"normalize": "08_normalize", "formulas": "09_formulas", "body": "10_body", "links": "11_links",
             "assemble": "12_assemble", "validate": "13_validate", "fidelity": "14_fidelity",
             "pmc_style": "15_pmc_style", "package": "16_package", "status": "17_status", "cost": "18_cost",
             "preview": "19_preview"}


class LayoutTest(unittest.TestCase):
    def test_numbered_in_pipeline_order(self):
        names = [s[0] for s in pipeline.STAGES]
        self.assertEqual(names[-1], "overview")
        self.assertEqual(list(common.STAGE_DIRS), names[:-1])
        for i, name in enumerate(names[:-1], 1):
            self.assertEqual(common.STAGE_DIRS[name], f"{i:02d}_{name}")
        self.assertEqual(common.OVERVIEW_DIR.name, f"{len(names):02d}_overview")
        self.assertEqual(common.OVERVIEW_NAME, "19_overview")

    def test_no_doi_stage(self):
        """07_doi (Crossref lookups) was removed on 2026-12-14: no step, no folder, no script, no flag."""
        self.assertNotIn("doi", [s[0] for s in pipeline.STAGES])
        self.assertNotIn("doi.py", [s[1] for s in pipeline.STAGES])
        self.assertNotIn("doi", common.STAGE_DIRS)
        self.assertNotIn("doi", common.LEGACY_DIRS)
        self.assertFalse((SCRIPTS / "doi.py").exists())
        self.assertNotIn("crossref", common._CONFIG)
        self.assertNotIn("doi", (common._CONFIG.get("concurrency") or {}).get("stages", {}))
        out = subprocess.run([sys.executable, "-B", str(SCRIPTS / "pipeline.py"), "--help"],
                             capture_output=True, text=True, check=True).stdout
        self.assertNotIn("require-journal", out)
        self.assertNotIn("doi", out.split("--from")[1].split("}")[0].split(","))
        old = subprocess.run([sys.executable, "-B", str(SCRIPTS / "pipeline.py"), "x", "--from", "doi"],
                             capture_output=True, text=True)
        self.assertEqual(old.returncode, 2)
        self.assertIn("stage removed: doi", old.stderr)

    def test_legacy_names_never_hit_another_stage(self):
        """A legacy name is never another stage's current folder, so a rename cannot collide."""
        current = set(common.STAGE_DIRS.values())
        for stage, names in common.LEGACY_DIRS.items():
            self.assertIn(stage, common.STAGE_DIRS)
            for name in names:
                self.assertTrue(name not in current or name == common.STAGE_DIRS[stage], (stage, name))
        self.assertEqual({s: common.LEGACY_DIRS[s][0] for s in OLD_NAMES}, OLD_NAMES)

    def test_pre_20261214_folders_migrate_and_07_doi_stays(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(common, "OUTPUT_DIR", Path(tmp)):
            paper = Path(tmp) / "p"
            for stage, old in OLD_NAMES.items():
                (paper / old).mkdir(parents=True)
                (paper / old / f"{stage}.marker").write_text(old)
            for keep in ("01_sources", "06_references"):
                (paper / keep).mkdir()
            (paper / "07_doi").mkdir()
            (paper / "07_doi" / "doi.json").write_text('{"r1": {"doi": "10.1/x"}}')
            # first use of any one stage renames every folder of the paper
            self.assertEqual(common.stage_dir("p", "sources", create=False), paper / "01_sources")
            for stage, old in OLD_NAMES.items():
                new = paper / common.STAGE_DIRS[stage]
                self.assertFalse((paper / old).exists(), old)
                self.assertEqual((new / f"{stage}.marker").read_text(), old)
            self.assertEqual((paper / "07_doi" / "doi.json").read_text(), '{"r1": {"doi": "10.1/x"}}')
            self.assertEqual(sorted(p.name for p in paper.iterdir()),
                             sorted(["01_sources", "06_references", "07_doi", *(common.STAGE_DIRS[s] for s in OLD_NAMES)]))
            # a second use changes nothing
            self.assertEqual(common.stage_dir("p", "preview"), paper / "18_preview")
            self.assertEqual(common.status_file("p"), paper / "16_status" / "status.json")

    def test_existing_new_folder_wins(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(common, "OUTPUT_DIR", Path(tmp)):
            paper = Path(tmp) / "p"
            (paper / "08_normalize").mkdir(parents=True)
            (paper / "07_normalize").mkdir()
            (paper / "07_normalize" / "tokens.json").write_text("{}")
            self.assertEqual(common.stage_dir("p", "normalize"), paper / "07_normalize")
            self.assertTrue((paper / "08_normalize").is_dir())  # left alone, never merged or deleted
            self.assertTrue((paper / "07_normalize" / "tokens.json").is_file())

    def test_first_layout_folders_migrate(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.object(common, "OUTPUT_DIR", Path(tmp)):
            paper = Path(tmp) / "p"
            for old in ("05b_doi", "06_normalize", "07_formulas", "13_preview", "14_pmc_style", "package"):
                (paper / old).mkdir(parents=True)
            (paper / "status.json").write_text("{}")
            self.assertEqual(common.status_file("p"), paper / "16_status" / "status.json")
            self.assertTrue(common.status_file("p").is_file())
            names = sorted(p.name for p in paper.iterdir())
            self.assertEqual(names, ["05b_doi", "07_normalize", "08_formulas", "14_pmc_style", "15_package",
                                     "16_status", "18_preview"])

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
                self.assertEqual(common.overview_dir(), Path(tmp) / "scratch" / "19_overview")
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
            self.assertEqual(overview.resolve(), Path(tmp).resolve() / "19_overview")

    def test_old_overview_folder_migrates(self):
        with tempfile.TemporaryDirectory() as tmp:
            old = Path(tmp) / "20_overview"
            old.mkdir()
            (old / "index.html").write_text("x")
            common.migrate_overview(Path(tmp) / "19_overview")
            self.assertFalse(old.exists())
            self.assertEqual((Path(tmp) / "19_overview" / "index.html").read_text(), "x")
            other = Path(tmp) / "ov"  # a folder named by LATEX_JATS_OVERVIEW never takes another's content
            (Path(tmp) / "20_overview").mkdir()
            common.migrate_overview(other)
            self.assertFalse(other.exists())
            self.assertTrue((Path(tmp) / "20_overview").is_dir())


if __name__ == "__main__":
    unittest.main()
