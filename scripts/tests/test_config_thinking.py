"""S9: latex_digest thinking medium; validate_fix prompt matches config tag_set."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.config import CONFIG, thinking_for  # noqa: E402

PROMPTS = Path(__file__).resolve().parents[2] / "prompts"


class ConfigThinking(unittest.TestCase):
    def test_macros_medium(self):
        self.assertEqual(thinking_for("latex_digest"), "medium")
        self.assertEqual(thinking_for("heading_pages"), "medium")

    def test_escalation_unchanged(self):
        t = CONFIG["thinking"]
        self.assertEqual(t["escalate_after_rejections"], 2)
        self.assertEqual(t["escalate_to"], "high")

    def test_validate_fix_prompt(self):
        text = (PROMPTS / "validate_fix" / "core.md").read_text(encoding="utf-8")
        if CONFIG.get("tag_set") == "publishing":
            self.assertNotIn("Archiving", text)


if __name__ == "__main__":
    unittest.main()
