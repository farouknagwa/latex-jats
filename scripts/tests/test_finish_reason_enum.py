"""Regression (2106.09685v2 rerun6): google-genai returns finish_reason as an enum
(types.FinishReason). str() of it is "FinishReason.MAX_TOKENS" on Python 3.11+, so
llm.ask never saw "MAX_TOKENS" and Truncated never fired in real runs. These tests use
real SDK response objects and do NOT mock finish_reason (the old tests mocked it and
hid the bug)."""
import os
import sys
import types as pytypes
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from google.genai import types  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from src import llm  # noqa: E402
from src.common import DEFAULT_MODEL  # noqa: E402
from src.api_logger import finish_reason  # noqa: E402

_OUT = None


def setUpModule():  # ledger and call logs of the fake paper go to a temp folder, never data/output
    global _OUT
    import tempfile as _tf
    import src.common as _c
    _OUT = mock.patch.object(_c, "OUTPUT_DIR", Path(_tf.mkdtemp(prefix="ljtest_")))
    _OUT.start()


def tearDownModule():
    import shutil as _sh
    import src.common as _c
    _sh.rmtree(_c.OUTPUT_DIR, ignore_errors=True)
    _OUT.stop()


def sdk_response(text: str, reason) -> types.GenerateContentResponse:
    return types.GenerateContentResponse(candidates=[types.Candidate(
        content=types.Content(role="model", parts=[types.Part(text=text)]),
        finish_reason=reason,
    )])


class R(BaseModel):
    a: int


class FinishReasonName(unittest.TestCase):
    def test_enum_gives_bare_name(self):
        self.assertEqual(finish_reason(sdk_response('{"a": ', types.FinishReason.MAX_TOKENS)), "MAX_TOKENS")
        self.assertEqual(finish_reason(sdk_response('{"a": 1}', types.FinishReason.STOP)), "STOP")

    def test_plain_strings_and_missing(self):
        self.assertEqual(finish_reason(pytypes.SimpleNamespace(candidates=[pytypes.SimpleNamespace(
            finish_reason="FinishReason.MAX_TOKENS")])), "MAX_TOKENS")
        self.assertEqual(finish_reason(pytypes.SimpleNamespace(candidates=[pytypes.SimpleNamespace(
            finish_reason="MAX_TOKENS")])), "MAX_TOKENS")
        self.assertIsNone(finish_reason(None))
        self.assertIsNone(finish_reason(pytypes.SimpleNamespace(candidates=[])))
        self.assertIsNone(finish_reason(pytypes.SimpleNamespace(candidates=[pytypes.SimpleNamespace(finish_reason=None)])))


class AskSeesRealTruncation(unittest.TestCase):
    def _ask(self, replies, on_truncation):
        levels = []

        def gen(model, parts, config, report):
            levels.append(str(config.thinking_config.thinking_level).lower().split(".")[-1])
            return replies[len(levels) - 1]

        with mock.patch.dict(os.environ, {"LATEX_JATS_NO_MODEL": ""}), \
             mock.patch.object(llm, "generate", gen), \
             mock.patch.object(llm, "replay", lambda *a, **k: None), \
             mock.patch.object(llm, "safe_log", lambda *a, **k: None), \
             mock.patch.object(llm, "assemble", lambda s: pytypes.SimpleNamespace(text="p", paths=[])):
            out = llm.ask("x", item="i", step="s", prompt_stage="front", payload="q", schema=R,
                          check=lambda r: [], model=DEFAULT_MODEL, thinking="high",
                          report=None, on_truncation=on_truncation)
        return out, levels

    def test_raise_mode_raises_truncated(self):
        with self.assertRaises(llm.Truncated):
            self._ask([sdk_response('{"a": ', types.FinishReason.MAX_TOKENS)], "raise")

    def test_default_mode_thinks_less_after_cut(self):
        out, levels = self._ask([sdk_response('{"a": ', types.FinishReason.MAX_TOKENS),
                                 sdk_response('{"a": 1}', types.FinishReason.STOP)], "lower_thinking")
        self.assertEqual(out.a, 1)
        self.assertEqual(levels, ["high", "medium"])

    def test_json_error_with_stop_is_not_truncation(self):
        out, levels = self._ask([sdk_response('{"a": ', types.FinishReason.STOP),
                                 sdk_response('{"a": 2}', types.FinishReason.STOP)], "raise")
        self.assertEqual(out.a, 2)


if __name__ == "__main__":
    unittest.main()
