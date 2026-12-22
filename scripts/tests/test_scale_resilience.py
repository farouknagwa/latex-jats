"""Tests for Phase 3 at-scale resilience fixes:
- historical budget cap rule in status.py (0 new calls is not flagged as budget cap reached)
- transient 5xx/timeout retries in src/llm.py generate()
- single-pass macro argument substitution in src/texutil.py
- dead-code and macro-parameterized \\input guard in sources.py / src/source_check.py
"""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sources  # noqa: E402
import src.common as common  # noqa: E402
import status  # noqa: E402
from src import ledger, llm  # noqa: E402
from src.source_check import check as source_check  # noqa: E402
from src.texutil import Macro, expand_macros  # noqa: E402

import pytest  # noqa: E402

# these tests stub the network call: the kill switch is lifted per test (conftest), never for the session
pytestmark = pytest.mark.usefixtures("model_calls_allowed")


class HistoricalBudgetRuleTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.pid = "2005.14165v4"
        self.dir = self.tmp / self.pid
        self.dir.mkdir()
        fake = lambda pid: self.tmp / pid  # noqa: E731
        self.patches = [
            mock.patch.object(common, "OUTPUT_DIR", self.tmp),
            mock.patch.object(common, "paper_dir", fake),
            mock.patch.object(ledger, "paper_dir", fake),
            mock.patch.object(status, "paper_dir", fake),
        ]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp)

    def test_historical_seed_over_cap_with_zero_new_calls_is_not_a_budget_reason(self):
        ledger.append(self.pid, {"event": "seed", "historical": True, "source": "from call logs", "usd": 2.3294, "calls": 10})
        res = status.decide(self.pid)
        self.assertEqual(res["status"], "QUARANTINED")
        self.assertFalse(any("budget cap reached" in r for r in res["reasons"]), res["reasons"])

    def test_new_calls_over_two_dollars_add_no_budget_reason(self):
        """No spending cap: a paper that cost more than the old $2.00 limit is judged on its checks only."""
        ledger.append(self.pid, {"event": "done", "call_id": "c1", "attempt": 1, "step": "front", "usd": 2.05})
        res = status.decide(self.pid)
        self.assertFalse(any("budget" in r for r in res["reasons"]), res["reasons"])


class TransientServerRetryTest(unittest.TestCase):
    def test_503_and_timeout_are_transient_and_retried_in_generate(self):
        self.assertTrue(llm.is_transient_api_error(RuntimeError("503 UNAVAILABLE")))
        self.assertTrue(llm.is_transient_api_error(RuntimeError("504 DEADLINE_EXCEEDED")))
        self.assertTrue(llm.is_transient_api_error(TimeoutError("read timed out")))
        self.assertFalse(llm.is_transient_api_error(ValueError("Invalid JSON")))

        calls = []

        class Models:
            def generate_content(self, **kw):
                calls.append(1)
                if len(calls) == 1:
                    raise RuntimeError("503 ServerError UNAVAILABLE")
                if len(calls) == 2:
                    raise TimeoutError("timed out")
                return "ok"

        class Client:
            models = Models()

        old_client, old_sleep = llm._client, llm.time.sleep
        try:
            llm._client = Client()
            llm.time.sleep = lambda s: None
            self.assertEqual(llm.generate("m", ["x"], None), "ok")
            self.assertEqual(len(calls), 3)
        finally:
            llm._client, llm.time.sleep = old_client, old_sleep


class SinglePassMacroArgsTest(unittest.TestCase):
    def test_arg1_containing_hash2_is_not_corrupted_by_arg2(self):
        macros = {"pair": Macro("pair", 2, None, "[#1 / #2]", r"\newcommand{\pair}[2]{[#1 / #2]}")}
        out = expand_macros(r"\pair{literal #2 here}{SECOND}", macros)
        self.assertEqual(out, "[literal #2 here / SECOND]")


class DeadCodeInputGuardTest(unittest.TestCase):
    def test_input_inside_iffalse_or_macro_does_not_log_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            main = root / "main.tex"
            main.write_text(
                "\\documentclass{article}\n"
                "\\newcommand{\\loadsec}[1]{\\input{#1}}\n"
                "\\begin{document}\n"
                "\\iffalse\n\\input{old_removed_draft}\n\\fi\n"
                "Hello world.\n"
                "\\end{document}\n",
                encoding="utf-8",
            )
            log: list[str] = []
            flat = sources.flatten(main, root, {main.resolve()}, log)
            self.assertEqual(log, [])
            errors, _ = source_check(flat, ["main.tex"], log)
            self.assertEqual(errors, [])


if __name__ == "__main__":
    unittest.main()
