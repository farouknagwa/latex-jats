"""pipeline.py -h and README describe the three --update groups (parse, do not hard-code)."""

from __future__ import annotations

import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import pipeline  # noqa: E402

OLD_DOC = "Stages that call the model skip work already on disk unless --update is given"
OLD_UPDATE = "model stages ask again even if their output exists"
OLD_README = "Model stages skip work already on disk; `--update` asks again (and pays again)."


def _mod_source(name: str) -> str:
    return (ROOT / "scripts" / f"{name}.py").read_text(encoding="utf-8")


class PipelineHelpTest(unittest.TestCase):
    def test_three_groups_and_help_text(self):
        update_set = {name for name, _s, _m, has_u, _nm in pipeline.STAGES if has_u}
        group1 = {n for n in update_set if "out.exists() and not args.update" in _mod_source(n)}
        group2 = {n for n in update_set if "cache = {} if args.update or not cache_path.exists()" in _mod_source(n)}
        self.assertTrue(group1)
        self.assertTrue(group2)
        self.assertFalse(group1 & group2)
        self.assertEqual(group1 | group2, update_set)
        group3 = {name for name, _s, model, has_u, _nm in pipeline.STAGES if model and not has_u}
        self.assertEqual(group3, {"formulas", "validate", "fidelity"})

        run = subprocess.run(
            [sys.executable, "-B", str(ROOT / "scripts" / "pipeline.py"), "-h"],
            cwd=ROOT, capture_output=True, text=True, timeout=30,
        )
        self.assertEqual(run.returncode, 0, run.stderr)
        h = run.stdout
        flat = re.sub(r"\s+", " ", h)
        self.assertNotIn(OLD_DOC, h)
        self.assertNotIn(OLD_UPDATE, h)
        skip_bit = flat.split("body and links always run")[0]
        for n in sorted(group1):
            self.assertIn(n, skip_bit)
        self.assertIn("body and links always run", flat)
        self.assertIn("formulas, validate and fidelity take no --update", flat)
        self.assertIn("replay", flat.lower())
        self.assertTrue(
            ("missing or empty" in flat) or ("empty" in flat and "missing" in flat),
            "log clearing condition missing",
        )
        self.assertIn("--update", h)
        self.assertIn("formulas, validate and fidelity ignore it", flat)

        readme = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertNotIn(OLD_README, readme)
        self.assertIn("latex_digest", readme)
        self.assertIn("structure", readme)
        self.assertIn("front", readme)
        self.assertIn("references", readme)
        self.assertIn("body", readme)
        self.assertIn("links", readme)
        self.assertIn("formulas", readme)
        self.assertIn("validate", readme)
        self.assertIn("replay", readme.lower())


if __name__ == "__main__":
    unittest.main()
