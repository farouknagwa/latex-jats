"""setup.py -h exits before any download; --check is a known argument."""
import subprocess
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from setup import check_args  # noqa: E402

SETUP = Path(__file__).resolve().parents[1] / "setup.py"


class SetupHelp(unittest.TestCase):
    def test_import_has_no_side_effects(self):
        self.assertTrue(callable(check_args))

    def test_check_args_known(self):
        self.assertIsNone(check_args(["--check"]))
        self.assertIsNone(check_args([]))

    def test_check_args_help_exits_0(self):
        with self.assertRaises(SystemExit) as ctx:
            check_args(["-h"])
        self.assertEqual(ctx.exception.code, 0)

    def test_check_args_bogus_exits_2(self):
        with self.assertRaises(SystemExit) as ctx:
            check_args(["--bogus"])
        self.assertEqual(ctx.exception.code, 2)

    def test_subprocess_help(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(SETUP), "-h"],
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(proc.returncode, 0)
        self.assertIn("One-time setup", proc.stdout)
        # work prints "downloading <url>"; the docstring mentions fetch/download in prose
        self.assertNotIn("downloading ", proc.stdout)
        self.assertNotIn("FAILED:", proc.stdout)
        self.assertNotIn("OK:", proc.stdout)

    def test_help_mentions_no_pdf_not_the_old_flag(self):
        src = SETUP.read_text(encoding="utf-8")
        self.assertIn("article.pdf; --no-pdf skips it", src)
        self.assertNotIn("preview --pdf", src)

    def test_subprocess_bogus(self):
        proc = subprocess.run(
            [sys.executable, "-B", str(SETUP), "--bogus"],
            capture_output=True, text=True, timeout=20,
        )
        self.assertEqual(proc.returncode, 2)
        self.assertIn("usage:", proc.stdout)


if __name__ == "__main__":
    unittest.main()
