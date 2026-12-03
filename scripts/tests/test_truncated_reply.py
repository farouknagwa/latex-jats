"""Regression (1807.06209): at thinking=high the front reply was cut at MAX_TOKENS
(55k thinking tokens); the retry must think less, never more."""
import sys
import types as pytypes
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pydantic import BaseModel  # noqa: E402

from src import llm  # noqa: E402
import pytest  # noqa: E402

# these tests stub the network call: the kill switch is lifted per test (conftest), never for the session
pytestmark = pytest.mark.usefixtures("model_calls_allowed")


_OUT = None


def setUpModule():  # the ledger and call logs of the fake papers go to a temp folder, never data/output
    global _OUT
    import shutil as _sh  # noqa: F401
    import tempfile as _tf
    import src.common as _c
    from unittest import mock as _m
    _OUT = (_m.patch.object(_c, "OUTPUT_DIR", __import__("pathlib").Path(_tf.mkdtemp(prefix="ljtest_"))))
    _OUT.start()


def tearDownModule():
    import shutil as _sh
    import src.common as _c
    _sh.rmtree(_c.OUTPUT_DIR, ignore_errors=True)
    _OUT.stop()


class R(BaseModel):
    a: int


class Truncated(unittest.TestCase):
    def test_lower_thinking(self):
        self.assertEqual(llm.lower_thinking("high"), "medium")
        self.assertEqual(llm.lower_thinking("low"), "low")

    def test_retry_thinks_less(self):
        levels = []

        def gen(model, parts, config, report):
            levels.append(config.thinking_config.thinking_level)
            return pytypes.SimpleNamespace(cut=len(levels) == 1)

        with mock.patch.object(llm, "generate", gen), \
             mock.patch.object(llm, "genai_answer_text", lambda r: '{"a": ' if r.cut else '{"a": 1}'), \
             mock.patch.object(llm, "finish_reason", lambda r: "MAX_TOKENS" if r is not None and r.cut else "STOP"), \
             mock.patch.object(llm, "safe_log", lambda *a, **k: None), \
             mock.patch.object(llm, "logger_for", lambda p: None), \
             mock.patch.object(llm, "assemble", lambda s: pytypes.SimpleNamespace(text="p", paths=[])):
            out = llm.ask("x", item="i", step="s", prompt_stage="front", payload="q", schema=R,
                          check=lambda r: [], model="gemini-3.8-flash", thinking="high", report=None)
        self.assertEqual(out.a, 1)
        self.assertEqual(str(levels[0]).lower().split(".")[-1], "high")
        self.assertEqual(str(levels[1]).lower().split(".")[-1], "medium")


if __name__ == "__main__":
    unittest.main()
