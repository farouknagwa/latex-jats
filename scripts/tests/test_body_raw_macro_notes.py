"""body_raw payload: digest macro_table[].meaning for the author macros a raw node uses (hint only, no new call)."""
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import body  # noqa: E402
from src.jats_walk import Context  # noqa: E402

NOTES = {"fix": "Places a FIX margin note", "sectioncolor": "Sets the colour of section titles"}


class MacroNoteLines(unittest.TestCase):
    def test_only_macros_the_node_uses(self):
        self.assertEqual(body.macro_note_lines("\\fix and \\textbf{x}", NOTES),
                         "MACRO \\fix (digest's note, a hint only): Places a FIX margin note\n")
        self.assertEqual(body.macro_note_lines("plain \\textbf{x}", NOTES), "")
        self.assertEqual(body.macro_note_lines("\\fixed", NOTES), "")  # a longer name is another macro
        self.assertEqual(body.macro_note_lines("\\fix", {}), "")

    def test_limit(self):
        notes = {f"m{c}": "n" for c in "abcdefg"}
        text = " ".join(f"\\m{c}" for c in "abcdefg")
        self.assertEqual(body.macro_note_lines(text, notes).count("MACRO"), 4)


class PayloadReachesTheModel(unittest.TestCase):
    def test_decide_raw_payload_has_the_note_and_no_extra_call(self):
        import src.llm as llm
        seen = []

        def fake_ask(pid, **kw):
            seen.append(kw["payload"])
            return body.RawReply(decisions=[body.RawDecision(key="k1", action="drop", value="", reason="layout")])
        ctx = Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={}, macro_notes=NOTES)
        raw = [{"key": "k1", "kind": "inline", "text": "\\fix", "before": "a", "after": "b"},
               {"key": "k2", "kind": "inline", "text": "\\other", "before": "", "after": ""}]
        with mock.patch.object(llm, "ask", fake_ask), mock.patch.object(body, "decision_problems", lambda *a, **k: []):
            body.decide_raw("p", raw[:1], ctx, "m", "low")
        self.assertEqual(len(seen), 1)
        self.assertIn("LATEX: \\fix\nMACRO \\fix (digest's note, a hint only): Places a FIX margin note\nBEFORE: …a", seen[0])

    def test_payload_is_unchanged_without_a_matching_macro(self):
        import src.llm as llm
        seen = []

        def fake_ask(pid, **kw):
            seen.append(kw["payload"])
            return body.RawReply(decisions=[body.RawDecision(key="k2", action="drop", value="", reason="layout")])
        ctx = Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={}, macro_notes=NOTES)
        raw = [{"key": "k2", "kind": "inline", "text": "\\other", "before": "x", "after": "y"}]
        with mock.patch.object(llm, "ask", fake_ask), mock.patch.object(body, "decision_problems", lambda *a, **k: []):
            body.decide_raw("p", raw, ctx, "m", "low")
        self.assertNotIn("MACRO", seen[0])
        self.assertIn("[k2] inline\nLATEX: \\other\nBEFORE: …x\nAFTER: y…", seen[0])


if __name__ == "__main__":
    unittest.main()
