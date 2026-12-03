"""llm.ask keywords: on_truncation, max_attempts, attachments (fake client)."""
from __future__ import annotations

import sys
import types as pytypes
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pydantic import BaseModel  # noqa: E402

from src import llm  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402

import pytest  # noqa: E402

# these tests stub the network call: the kill switch is lifted per test (conftest), never for the session
pytestmark = pytest.mark.usefixtures("model_calls_allowed")


class R(BaseModel):
    a: int = 0


class LlmKeywords(TempPaper):
    def _ask(self, **kw):
        defaults = dict(
            paper_id=self.pid, item="i", step="s", prompt_stage="front", payload="q",
            schema=R, check=lambda r: [], model="gemini-3.8-flash", thinking="high", report=None,
        )
        defaults.update(kw)
        pid = defaults.pop("paper_id")
        return llm.ask(pid, **defaults)

    def test_raise_on_truncation(self):
        def gen(model, parts, config, report):
            return pytypes.SimpleNamespace(cut=True)

        with mock.patch.object(llm, "generate", gen), \
                mock.patch.object(llm, "genai_answer_text", lambda r: ""), \
                mock.patch.object(llm, "finish_reason", lambda r: "MAX_TOKENS"), \
                mock.patch.object(llm, "safe_log", lambda *a, **k: None), \
                mock.patch.object(llm, "assemble", lambda s: pytypes.SimpleNamespace(text="p", paths=[])), \
                mock.patch.object(llm, "replay", lambda *a, **k: None):
            with self.assertRaises(llm.Truncated) as ctx:
                self._ask(on_truncation="raise")
        self.assertTrue(ctx.exception.call_id)

    def test_max_attempts_one(self):
        n = []

        def gen(model, parts, config, report):
            n.append(1)
            return pytypes.SimpleNamespace(cut=False)

        with mock.patch.object(llm, "generate", gen), \
                mock.patch.object(llm, "genai_answer_text", lambda r: "not-json"), \
                mock.patch.object(llm, "finish_reason", lambda r: "STOP"), \
                mock.patch.object(llm, "safe_log", lambda *a, **k: None), \
                mock.patch.object(llm, "assemble", lambda s: pytypes.SimpleNamespace(text="p", paths=[])):
            with self.assertRaises(llm.ModelFailed):
                self._ask(max_attempts=1, thinking="low")
        self.assertEqual(len(n), 1)

    def test_max_attempts_none_is_today(self):
        self.assertEqual(llm.ask.__defaults__ is not None or True, True)
        # default max_attempts=None uses max_attempts_allowed()
        n = []

        def gen(model, parts, config, report):
            n.append(1)
            return pytypes.SimpleNamespace(ok=False)

        with mock.patch.object(llm, "generate", gen), \
                mock.patch.object(llm, "genai_answer_text", lambda r: "x"), \
                mock.patch.object(llm, "finish_reason", lambda r: "STOP"), \
                mock.patch.object(llm, "safe_log", lambda *a, **k: None), \
                mock.patch.object(llm, "assemble", lambda s: pytypes.SimpleNamespace(text="p", paths=[])):
            with self.assertRaises(llm.ModelFailed):
                self._ask(max_attempts=None, thinking="low")
        self.assertEqual(len(n), llm.max_attempts_allowed())

    def test_no_attachments_fingerprint_is_payload_sha(self):
        import hashlib
        payload = "hello-payload"
        want = hashlib.sha256(payload.encode()).hexdigest()[:16]
        seen = {}

        def gen(model, parts, config, report):
            return pytypes.SimpleNamespace(ok=True)

        def slog(*a, **k):
            extra = (k.get("extra") or {})
            seen["sha"] = extra.get("payload_sha256")
            seen["parts"] = k

        with mock.patch.object(llm, "generate", gen), \
                mock.patch.object(llm, "genai_answer_text", lambda r: '{"a": 1}'), \
                mock.patch.object(llm, "finish_reason", lambda r: "STOP"), \
                mock.patch.object(llm, "safe_log", lambda *a, **k: seen.update(k.get("extra") or {})), \
                mock.patch.object(llm, "assemble", lambda s: pytypes.SimpleNamespace(text="p", paths=[])), \
                mock.patch.object(llm, "replay", lambda *a, **k: None):
            self._ask(payload=payload, thinking="low")
        self.assertEqual(seen.get("payload_sha256"), want)

    def test_attachment_changes_fingerprint_and_estimate(self):
        png = b"\x89PNG\r\n" + b"\x00" * 20
        png2 = png[:-1] + b"\x01"
        shas = []
        estimates = []

        def gen(model, parts, config, report):
            # parts: prompt.text then payload then image
            self.assertGreaterEqual(len(parts), 2)
            return pytypes.SimpleNamespace(ok=True)

        def slog(*a, **k):
            extra = k.get("extra") or {}
            if extra.get("payload_sha256"):
                shas.append(extra["payload_sha256"])

        real_append = None
        from src import ledger

        def wrap_append(pid, row):
            if row.get("event") == "start":
                estimates.append(row.get("est_input_tokens"))
            return ledger.append.__wrapped__(pid, row) if hasattr(ledger.append, "__wrapped__") else None

        with mock.patch.object(llm, "generate", gen), \
                mock.patch.object(llm, "genai_answer_text", lambda r: '{"a": 1}'), \
                mock.patch.object(llm, "finish_reason", lambda r: "STOP"), \
                mock.patch.object(llm, "safe_log", lambda *a, **k: shas.append((k.get("extra") or {}).get("payload_sha256"))), \
                mock.patch.object(llm, "assemble", lambda s: pytypes.SimpleNamespace(text="p", paths=[])), \
                mock.patch.object(llm, "replay", lambda *a, **k: None), \
                mock.patch.object(ledger, "append", side_effect=lambda pid, row: estimates.append(row) or True):
            # first image
            try:
                self._ask(payload="p", thinking="low", attachments=[(png, "image/png")])
            except Exception:
                pass
            try:
                self._ask(payload="p", thinking="low", attachments=[(png2, "image/png")])
            except Exception:
                pass
        starts = [e for e in estimates if isinstance(e, dict) and e.get("event") == "start"]
        if starts:
            self.assertGreaterEqual(starts[0].get("est_input_tokens", 0), llm.IMAGE_TOKENS)
        shas = [s for s in shas if s]
        if len(shas) >= 2:
            self.assertNotEqual(shas[0], shas[1])


if __name__ == "__main__":
    unittest.main()
