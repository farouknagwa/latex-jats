"""16_status: a pdf_words cluster in 13_fidelity is a note (shown in status.json and the overview), never a reason."""
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import src.common as common  # noqa: E402
import status  # noqa: E402
from src import ledger  # noqa: E402


class PdfWordsNote(unittest.TestCase):
    def test_cluster_becomes_a_note(self):
        tmp = Path(tempfile.mkdtemp())
        pid = "9999.words"
        (tmp / pid / common.STAGE_DIRS["fidelity"]).mkdir(parents=True)
        fake = lambda p: tmp / p  # noqa: E731
        patches = [mock.patch.object(common, "OUTPUT_DIR", tmp), mock.patch.object(common, "paper_dir", fake),
                   mock.patch.object(ledger, "paper_dir", fake), mock.patch.object(status, "paper_dir", fake)]
        for p in patches:
            p.start()
        try:
            before = status.decide(pid)
            self.assertFalse([n for n in before.get("notes", []) if n.startswith("pdf_words")])
            (tmp / pid / common.STAGE_DIRS["fidelity"] / "fidelity.json").write_text(json.dumps({"passed": True, "checks": [
                {"check": "pdf_words", "ok": True, "data": {"clusters": [{"page": 1, "words": ["corresponding", "author", "funding"]}]}}]}),
                encoding="utf-8")
            after = status.decide(pid)
            self.assertTrue(any(n.startswith("pdf_words: 1 stretch") for n in after["notes"]))
            self.assertFalse([r for r in after["reasons"] if "pdf_words" in r])
        finally:
            for p in patches:
                p.stop()


if __name__ == "__main__":
    unittest.main()
