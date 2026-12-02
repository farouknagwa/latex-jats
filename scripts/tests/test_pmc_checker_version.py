"""pmc_style.json recorded "checker_version": "" for every paper: the version was looked for in
vendor/nlm-style/ file names ("nlm-style-5.49"), but setup.py unpacks the archive without that
folder name. It is read from the "NLM STYLECHECKER / Version x.yy" header of nlm-stylechecker.xsl."""
import re
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import pmc_style  # noqa: E402

HEADER = ("<?xml version=\"1.0\"?>\n<!-- NLM STYLECHECKER\n                    Version 5.49\n"
          "   Revision notes: Cut release branch for Version 5.48. -->\n<xsl:stylesheet/>\n")


class CheckerVersion(unittest.TestCase):
    def test_from_xsl_header(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "nlm-stylechecker.xsl").write_text(HEADER, encoding="utf-8")
            self.assertEqual(pmc_style.checker_version(Path(d)), "5.49")  # not 5.48 from the notes

    def test_from_file_name(self):
        with tempfile.TemporaryDirectory() as d:
            (Path(d) / "nlm-style-5.50").mkdir()
            self.assertEqual(pmc_style.checker_version(Path(d)), "5.50")

    def test_unknown_is_empty(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(pmc_style.checker_version(Path(d)), "")
            self.assertEqual(pmc_style.checker_version(Path(d) / "missing"), "")

    def test_vendored_matches_setup(self):
        if not (pmc_style.STYLE_DIR / "nlm-stylechecker.xsl").exists():
            self.skipTest("Style Checker not vendored; run scripts/setup.py")
        setup = (Path(pmc_style.SCRIPT_DIR) / "setup.py").read_text(encoding="utf-8")
        url = re.search(r'PMC_STYLE_URL\s*=\s*"[^"]*nlm-style-(\d+(?:\.\d+)+)\.tar', setup)
        version = pmc_style.checker_version()
        self.assertRegex(version, r"^\d+\.\d+$")
        if url:
            self.assertEqual(version, url.group(1))


if __name__ == "__main__":
    unittest.main()
