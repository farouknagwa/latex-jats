import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import front  # noqa: E402
from src.texutil import tex_words  # noqa: E402


class AffMarkers(unittest.TestCase):
    def test_inst_numbers_are_not_front_words(self):
        """Regression (1807.06209): 170 \\inst{..} markers made the model list every number."""
        src = r"\author{N.~Aghanim\inst{54} \and Y.~Akrami\inst{15, 57, 59}}"
        words = tex_words(front.AFF_MARK_RE.sub(" ", src))
        self.assertFalse([w for w in words if w.isdigit()])
        self.assertIn("aghanim", {w.casefold() for w in words})


if __name__ == "__main__":
    unittest.main()
