"""PDF search index: letters(), build_index, real PDFs."""

from __future__ import annotations

import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from src.pdf_text import build_index, index_text, letters, read_words  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from search_cases import LETTERS_CASES  # noqa: E402

INPUT = ROOT / "data" / "input"


def synthetic_pages():
    return [
        {
            "w": 612.0, "h": 792.0,
            "words": [
                ("Introduction", "introduction", 72.0, 80.0, 160.0, 94.0, True),
                ("Generative", "generative", 72.0, 120.0, 140.0, 134.0, True),
                ("Adversarial", "adversarial", 142.0, 120.0, 210.0, 134.0, False),
                ("encoder-decoder", "encoder-decoder", 72.0, 160.0, 180.0, 174.0, True),
                ("ﬁrst", "first", 72.0, 200.0, 100.0, 214.0, True),
                ("(", "(", 10.0, 10.0, 14.0, 20.0, True),
                (".", ".", 15.0, 10.0, 18.0, 20.0, False),
            ],
        },
        {"w": 612.0, "h": 792.0, "words": []},
        {"w": 612.0, "h": 792.0, "words": [("—", "—", 1, 1, 2, 2, True), ("()", "()", 3, 1, 8, 2, False)]},
    ]


class LettersTest(unittest.TestCase):
    def test_case_table(self):
        for src, want in LETTERS_CASES:
            with self.subTest(src=src):
                self.assertEqual(letters(src), want)


class BuildIndexTest(unittest.TestCase):
    def test_synthetic(self):
        idx = build_index(synthetic_pages())
        pages = idx["pages"]
        self.assertEqual(len(pages), 3)
        p0 = pages[0]
        self.assertEqual(len(p0["e"]), len(p0["r"]))
        self.assertEqual(len(p0["e"]), len(p0["b"]) // 4)
        self.assertEqual(p0["e"], sorted(p0["e"]))
        self.assertTrue(all(p0["e"][i] < p0["e"][i + 1] for i in range(len(p0["e"]) - 1)))
        self.assertEqual(p0["e"][-1], len(p0["t"]))
        self.assertEqual(p0["s"], sorted(p0["s"]))
        self.assertTrue(all(p0["t"][s:s + 1] for s in p0["s"]))
        self.assertNotIn("(", p0["r"])
        self.assertIn("encoder-decoder", p0["r"])
        self.assertEqual(p0["t"], "".join(letters(w) for w in p0["r"]))
        self.assertEqual(p0["b"][0], 72.0)
        self.assertEqual(pages[1]["t"], "")
        self.assertEqual(pages[1]["r"], [])
        self.assertEqual(pages[2]["r"], [])
        self.assertIn("introduction", p0["t"])
        self.assertIn("generativeadversarial", p0["t"])
        self.assertIn("encoderdecoder", p0["t"])
        info = index_text("encoder-decoder")
        self.assertIn(len("encoder"), info["s"])

    def test_hyphen_and_ligature_starts(self):
        h = index_text("encoder-decoder")
        self.assertEqual(h["t"], "encoderdecoder")
        self.assertEqual(h["s"][0], 0)
        self.assertIn(len("encoder"), h["s"])
        lig = index_text("ﬁrst")
        self.assertEqual(lig["t"], "first")
        self.assertEqual(lig["s"], [0])


class RealPdfTest(unittest.TestCase):
    def _index(self, pid: str):
        pdf = INPUT / f"{pid}.pdf"
        if not pdf.is_file():
            self.skipTest(f"no {pdf}")
        if not shutil.which("pdftotext"):
            self.skipTest("pdftotext missing")
        pages = read_words(pdf)
        self.assertTrue(pages)
        return build_index(pages)

    def test_1406_introduction(self):
        idx = self._index("1406.2661v1")
        joined = " ".join(p["t"] for p in idx["pages"])
        self.assertIn("introduction", joined)
        for p in idx["pages"]:
            self.assertEqual(p["t"], "".join(letters(w) for w in p["r"]))
            self.assertEqual(len(p["e"]), len(p["r"]))
            if p["e"]:
                self.assertEqual(p["e"][-1], len(p["t"]))

    def test_1409_small_caps_introduction(self):
        idx = self._index("1409.0473v7")
        found = any("introduction" in p["t"] for p in idx["pages"])
        self.assertTrue(found, "small-caps I NTRODUCTION should letters()-match introduction")
        if shutil.which("pdftotext"):
            raw = subprocess.run(
                ["pdftotext", str(INPUT / "1409.0473v7.pdf"), "-"],
                capture_output=True, text=True, timeout=60,
            )
            self.assertIn("I NTRODUCTION", raw.stdout.replace("\n", " ") + raw.stdout)


if __name__ == "__main__":
    unittest.main()
