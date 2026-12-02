import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from structure import refresh_offsets

class StaleOffsets(unittest.TestCase):
    def test_same_headings_new_offsets(self):
        cached = {"headings": [{"command": "section", "title": "Intro", "start": 10, "end": 25, "role": "section"}]}
        ok = refresh_offsets(cached, [{"command": "section", "title": "Intro", "start": 4, "end": 19}])
        self.assertTrue(ok)
        self.assertEqual((cached["headings"][0]["start"], cached["headings"][0]["end"]), (4, 19))
        self.assertEqual(cached["headings"][0]["role"], "section")

    def test_changed_headings_ask_again(self):
        cached = {"headings": [{"command": "section", "title": "Intro", "start": 10, "end": 25}]}
        self.assertFalse(refresh_offsets(cached, [{"command": "section", "title": "Other", "start": 4, "end": 19}]))

if __name__ == "__main__":
    unittest.main()
