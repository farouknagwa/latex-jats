"""Tests for llm.degenerate_loop and Degenerate handling in llm.ask and stage callers ($0, no model)."""
from __future__ import annotations

import io
import json
import os
import sys
import types as pytypes
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import ledger, llm  # noqa: E402
from src.llm import Degenerate, ModelFailed, Truncated, degenerate_loop  # noqa: E402
from test_handover_fixes import MODEL, TempPaper  # noqa: E402

import pytest  # noqa: E402

# these tests stub the network call: the kill switch is lifted per test (conftest), never for the session
pytestmark = pytest.mark.usefixtures("model_calls_allowed")

FIXTURE_55CA = (
    Path(__file__).resolve().parent / "fixtures" / "latex_digest" / "degenerate_reply_55cad0cabdaa.txt"
)


class _ToyReply(BaseModel):
    answer: str


class TestDegenerateLoopDetector(unittest.TestCase):
    def test_real_55cad0cabdaa_reply_detected(self):
        text = FIXTURE_55CA.read_text(encoding="utf-8")
        self.assertEqual(len(text.encode("utf-8")), 292532)
        loop = degenerate_loop(text)
        self.assertIsNotNone(loop)
        self.assertEqual(loop["section"], "unresolved")
        self.assertEqual(loop["field"], "kind")
        self.assertIn("safely in names array", loop["unit"])
        self.assertGreaterEqual(loop["repeats"], 20)

    def test_short_valid_json_returns_none(self):
        text = json.dumps({"macros": [], "heading_commands": [], "unresolved": []})
        self.assertIsNone(degenerate_loop(text))

    def test_interior_math_alignment_does_not_trigger(self):
        # 25 identical 6-char alignment cells in the middle, followed by valid closing JSON
        cells = "&     " * 25
        text = json.dumps({"macros": [{"name": "a", "body": cells}], "unresolved": []})
        self.assertIsNone(degenerate_loop(text))

    def test_cut_mid_token_without_loop_returns_none(self):
        text = '{"macros": [{"name": "mysection", "kind": "newcommand", "body": "\\\\section{#1'
        self.assertIsNone(degenerate_loop(text))


class TestAskDegenerateHandling(TempPaper):
    def _loop_text(self) -> str:
        return '{"macros": [{"name": "x", "meaning": "' + ("repeat words here " * 30)

    def _fake_resp(self, text: str, finish: str = "MAX_TOKENS"):
        return pytypes.SimpleNamespace(text=text, finish=finish)

    def test_loop_once_then_valid_retries_at_same_thinking_and_ceiling(self):
        calls_seen = []
        resps = [
            self._fake_resp(self._loop_text(), "MAX_TOKENS"),
            self._fake_resp('{"answer": "ok"}', "STOP"),
        ]

        def gen(model, contents, config, report):
            calls_seen.append({"model": model, "contents": contents, "cfg": config})
            return resps.pop(0)

        with mock.patch.dict(os.environ, {"LATEX_JATS_NO_MODEL": ""}), \
             mock.patch.object(llm, "generate", gen), \
             mock.patch.object(llm, "genai_answer_text", lambda r: r.text), \
             mock.patch.object(llm, "finish_reason", lambda r: r.finish), \
             mock.patch.object(llm, "genai_usage", lambda r: {"input_tokens": 1000, "output_tokens": 2000, "thinking_tokens": 500}), \
             mock.patch.object(llm, "safe_log", lambda *a, **k: None):
            out = llm.ask(
                self.pid,
                item="paper",
                step="latex_digest",
                prompt_stage="latex_digest",
                payload="PAYLOAD",
                schema=_ToyReply,
                check=lambda _r: [],
                model=MODEL,
                thinking="medium",
                on_truncation="raise",
                max_output_tokens=39500,
                report=None,
            )
        self.assertEqual(out.answer, "ok")
        self.assertEqual(len(calls_seen), 2)
        # Attempt 2 stays at the same thinking level ("medium") and same max_output_tokens (39500)
        self.assertEqual(calls_seen[0]["cfg"].max_output_tokens, 39500)
        self.assertEqual(calls_seen[1]["cfg"].max_output_tokens, 39500)
        self.assertEqual(
            str(calls_seen[0]["cfg"].thinking_config.thinking_level),
            str(calls_seen[1]["cfg"].thinking_config.thinking_level),
        )
        # Attempt 2 includes cumulative feedback mentioning the degenerate loop
        a2_texts = "\n".join(str(x) for x in calls_seen[1]["contents"] if isinstance(x, str))
        self.assertIn("reply degenerated: in macros -> meaning", a2_texts)
        self.assertIn("Give each free-text field one short line (at most 200 characters)", a2_texts)
        # Both attempts logged and charged in ledger
        s = ledger.summary(self.pid)
        self.assertEqual(s["calls"], 2)
        self.assertGreater(s["usd"], 0.0)

    def test_loop_twice_raises_degenerate_after_two_attempts(self):
        calls_seen = []
        resps = [
            self._fake_resp(self._loop_text(), "MAX_TOKENS"),
            self._fake_resp(self._loop_text(), "MAX_TOKENS"),
            self._fake_resp('{"answer": "never reached"}', "STOP"),
        ]

        def gen(model, contents, config, report):
            calls_seen.append(config)
            return resps.pop(0)

        with mock.patch.dict(os.environ, {"LATEX_JATS_NO_MODEL": ""}), \
             mock.patch.object(llm, "generate", gen), \
             mock.patch.object(llm, "genai_answer_text", lambda r: r.text), \
             mock.patch.object(llm, "finish_reason", lambda r: r.finish), \
             mock.patch.object(llm, "genai_usage", lambda r: {"input_tokens": 1000, "output_tokens": 2000, "thinking_tokens": 500}), \
             mock.patch.object(llm, "safe_log", lambda *a, **k: None):
            with self.assertRaises(Degenerate) as ctx:
                llm.ask(
                    self.pid,
                    item="paper",
                    step="latex_digest",
                    prompt_stage="latex_digest",
                    payload="PAYLOAD",
                    schema=_ToyReply,
                    check=lambda _r: [],
                    model=MODEL,
                    thinking="medium",
                    on_truncation="raise",
                    report=None,
                )
        err = ctx.exception
        self.assertNotIsInstance(err, Truncated)
        self.assertNotIsInstance(err, ModelFailed)
        self.assertIsInstance(err, RuntimeError)
        self.assertEqual(err.section, "macros")
        self.assertEqual(err.field, "meaning")
        self.assertGreaterEqual(err.repeats, 20)
        self.assertEqual(len(err.call_id), 12)
        # Only 2 attempts sent, both logged and charged
        self.assertEqual(len(calls_seen), 2)
        s = ledger.summary(self.pid)
        self.assertEqual(s["calls"], 2)
        self.assertGreater(s["usd"], 0.0)

    def test_loop_with_max_attempts_one_raises_degenerate_immediately(self):
        resps = [self._fake_resp(self._loop_text(), "MAX_TOKENS")]
        with mock.patch.dict(os.environ, {"LATEX_JATS_NO_MODEL": ""}), \
             mock.patch.object(llm, "generate", lambda *a, **k: resps.pop(0)), \
             mock.patch.object(llm, "genai_answer_text", lambda r: r.text), \
             mock.patch.object(llm, "finish_reason", lambda r: r.finish), \
             mock.patch.object(llm, "genai_usage", lambda r: {"input_tokens": 1000, "output_tokens": 2000, "thinking_tokens": 500}), \
             mock.patch.object(llm, "safe_log", lambda *a, **k: None):
            with self.assertRaises(Degenerate) as ctx:
                llm.ask(
                    self.pid,
                    item="fix_01",
                    step="latex_digest",
                    prompt_stage="latex_digest",
                    payload="PAYLOAD",
                    schema=_ToyReply,
                    check=lambda _r: [],
                    model=MODEL,
                    thinking="medium",
                    on_truncation="raise",
                    max_attempts=1,
                    report=None,
                )
        self.assertEqual(len(ctx.exception.call_id), 12)
        self.assertEqual(ledger.summary(self.pid)["calls"], 1)

    def test_non_loop_max_tokens_still_follows_on_truncation(self):
        cut_text = '{"answer": "cut mid token without repeating'
        resps = [self._fake_resp(cut_text, "MAX_TOKENS")]
        with mock.patch.dict(os.environ, {"LATEX_JATS_NO_MODEL": ""}), \
             mock.patch.object(llm, "generate", lambda *a, **k: resps.pop(0)), \
             mock.patch.object(llm, "genai_answer_text", lambda r: r.text), \
             mock.patch.object(llm, "finish_reason", lambda r: r.finish), \
             mock.patch.object(llm, "safe_log", lambda *a, **k: {"pricing": {"estimated_cost_usd": 0.05}}):
            with self.assertRaises(Truncated):
                llm.ask(
                    self.pid,
                    item="paper",
                    step="latex_digest",
                    prompt_stage="latex_digest",
                    payload="PAYLOAD",
                    schema=_ToyReply,
                    check=lambda _r: [],
                    model=MODEL,
                    thinking="medium",
                    on_truncation="raise",
                    report=None,
                )

    def test_stage_caller_prints_loud_degenerate_error(self):
        import latex_digest  # noqa: PLC0415

        err = Degenerate(
            "reply degenerated",
            call_id="paper_abc-a2",
            section="unresolved",
            field="kind",
            unit="safely in names array ",
            repeats=484,
        )
        buf = io.StringIO()
        with mock.patch("latex_digest.run_digest", side_effect=err), \
             mock.patch.object(sys, "argv", ["latex_digest.py", self.pid, "--update"]), \
             redirect_stderr(buf):
            rc = latex_digest.main()
        self.assertEqual(rc, 1)
        self.assertIn("FAILED: reply degenerated twice in unresolved.kind (call paper_abc-a2)", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
