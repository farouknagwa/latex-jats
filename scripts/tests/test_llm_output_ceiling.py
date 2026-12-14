"""Tests for digest_output_ceiling, llm.ask(max_output_tokens=), and est_in // 3 ($0, no model)."""
from __future__ import annotations

import os
import sys
import types as pytypes
import unittest
from pathlib import Path
from unittest import mock

from pydantic import BaseModel

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from latex_digest import digest_output_ceiling  # noqa: E402
from src import ledger, llm  # noqa: E402
from test_handover_fixes import MODEL, TempPaper  # noqa: E402

import pytest  # noqa: E402

# these tests stub the network call: the kill switch is lifted per test (conftest), never for the session
pytestmark = pytest.mark.usefixtures("model_calls_allowed")


class _ToyReply(BaseModel):
    answer: str


class TestDigestOutputCeiling(unittest.TestCase):
    def test_ceiling_formula(self):
        # 1406.2661v1_authorheads: 25 required sites -> n_rows = 45 -> 24000 + 300*45 + 2000 = 39500
        self.assertEqual(digest_output_ceiling("medium", 25 + 20), 39500)
        self.assertEqual(digest_output_ceiling("high", 25 + 20), 65536)
        self.assertEqual(digest_output_ceiling("low", 10), 17000)
        self.assertEqual(digest_output_ceiling("minimal", 5), 11500)


class TestAskOutputCeilingAndEstIn(TempPaper):
    def test_custom_max_output_tokens_passed_to_config_projection_and_log(self):
        captured = {}

        def gen(model, contents, config, report):
            captured["cfg"] = config
            captured["contents"] = contents
            return pytypes.SimpleNamespace(text='{"answer": "ok"}', finish="STOP")

        orig_proj = ledger.project_call_usd

        def spy_proj(model, est_in, max_output_tokens):
            captured["est_in"] = est_in
            captured["proj_max_out"] = max_output_tokens
            return orig_proj(model, est_in, max_output_tokens)

        def spy_log(*args, **kwargs):
            captured["log_kwargs"] = kwargs
            return {"pricing": {"estimated_cost_usd": 0.01}}

        with mock.patch.dict(os.environ, {"LATEX_JATS_NO_MODEL": ""}), \
             mock.patch.object(llm, "generate", gen), \
             mock.patch.object(llm, "genai_answer_text", lambda r: r.text), \
             mock.patch.object(llm, "finish_reason", lambda r: r.finish), \
             mock.patch.object(llm, "safe_log", spy_log), \
             mock.patch.object(ledger, "project_call_usd", spy_proj):
            out = llm.ask(
                self.pid,
                item="paper",
                step="latex_digest",
                prompt_stage="latex_digest",
                payload="X" * 3000,
                schema=_ToyReply,
                check=lambda _r: [],
                model=MODEL,
                thinking="medium",
                on_truncation="raise",
                max_output_tokens=39500,
                report=None,
            )
        self.assertEqual(out.answer, "ok")
        self.assertEqual(captured["cfg"].max_output_tokens, 39500)
        self.assertEqual(captured["proj_max_out"], 39500)
        expected_est_in = sum(len(p) for p in captured["contents"] if isinstance(p, str)) // 3
        self.assertEqual(captured["est_in"], expected_est_in)
        self.assertEqual(captured["log_kwargs"]["extra"]["max_output_tokens"], 39500)

    def test_default_max_output_tokens_follows_thinking_level_and_input(self):
        captured = {}

        def gen(model, contents, config, report):
            captured["cfg"] = config
            return pytypes.SimpleNamespace(text='{"answer": "ok"}', finish="STOP")

        with mock.patch.dict(os.environ, {"LATEX_JATS_NO_MODEL": ""}), \
             mock.patch.object(llm, "generate", gen), \
             mock.patch.object(llm, "genai_answer_text", lambda r: r.text), \
             mock.patch.object(llm, "finish_reason", lambda r: r.finish), \
             mock.patch.object(llm, "safe_log", lambda *a, **k: {"pricing": {"estimated_cost_usd": 0.01}}):
            llm.ask(
                self.pid,
                item="paper",
                step="structure",
                prompt_stage="structure",
                payload="hello",
                schema=_ToyReply,
                check=lambda _r: [],
                model=MODEL,
                thinking="medium",
                report=None,
            )
        # B1 (review 2026-12-14): no flat 65536; thinking allowance of the level plus room for the answer
        got = captured["cfg"].max_output_tokens
        self.assertGreaterEqual(got, llm.THINK_ALLOWANCE["medium"])
        self.assertLess(got, 65536)


if __name__ == "__main__":
    unittest.main()
