"""16_status: digest `unresolved` names are a note, never a reason; the verdict does not change."""
import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import src.common as common  # noqa: E402
import status  # noqa: E402
from src import digest_forms, ledger  # noqa: E402

UNRESOLVED = [{"file": "a.sty", "names": ["@x", "y", "@x"], "reason": "internal, not reached by user-level names", "by": "code"},
              {"file": "b.sty", "names": [f"n{i}" for i in range(12)], "reason": "", "by": "model"}]


class Notes(unittest.TestCase):
    def test_unresolved_notes_dedupe_and_cap(self):
        notes = digest_forms.unresolved_notes({"unresolved": UNRESOLVED}, per_file=3)
        self.assertEqual(notes[0], "latex_digest left 2 name(s) unresolved in a.sty (internal, not reached by user-level names): @x, y")
        self.assertEqual(notes[1], "latex_digest left 12 name(s) unresolved in b.sty: n0, n1, n2, ... (+9 more)")
        self.assertEqual(digest_forms.unresolved_notes({}), [])

    def test_status_carries_the_note_and_the_verdict_is_unchanged(self):
        tmp = Path(tempfile.mkdtemp())
        pid = "9999.note"
        (tmp / pid / common.STAGE_DIRS["latex_digest"]).mkdir(parents=True)
        fake = lambda p: tmp / p  # noqa: E731
        patches = [mock.patch.object(common, "OUTPUT_DIR", tmp), mock.patch.object(common, "paper_dir", fake),
                   mock.patch.object(ledger, "paper_dir", fake), mock.patch.object(status, "paper_dir", fake)]
        for p in patches:
            p.start()
        try:
            before = status.decide(pid)
            self.assertNotIn("notes", before)
            (tmp / pid / common.STAGE_DIRS["latex_digest"] / "latex_digest.json").write_text(
                json.dumps({"unresolved": UNRESOLVED}), encoding="utf-8")
            after = status.decide(pid)
        finally:
            for p in patches:
                p.stop()
            shutil.rmtree(tmp)
        self.assertEqual(after["reasons"], before["reasons"])
        self.assertEqual(after["status"], before["status"])
        self.assertEqual(len(after["notes"]), 2)
        self.assertFalse(any("unresolved" in r for r in after["reasons"]))


if __name__ == "__main__":
    unittest.main()
