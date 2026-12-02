"""rerun7: a stored latex_digest.json is reused only if current code accepts it ($0, no model).

Reuse runs the same row checks and derives the same tables as a fresh run; a digest current code
would reject (rerun6 2610.35037: counter 'theorem' for [dummy]; 1409: \\vect marked "not in body")
fails loudly and is never silently reused. No model call is made on the reuse path."""
from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import latex_digest as ld  # noqa: E402
from latex_digest import DigestReply, MacroDef, TheoremDef  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402
from test_latex_digest_calls import FakeAsk  # noqa: E402

PRE = (
    "\\documentclass{article}\n"
    "\\newtheorem{dummy}{***}\n"
    "\\newtheorem{theorem}[dummy]{Theorem}\n"
    "\\newcommand{\\vv}[1]{\\mathbf{#1}}\n"
    "\\newcommand{\\ww}{\\vv{w}}\n"
)
BODY = "\\begin{document}\nText $\\ww$.\n\\begin{theorem}A.\\end{theorem}\n\\end{document}\n"


class NoAsk:
    calls = 0

    def __call__(self, *a, **k):
        NoAsk.calls += 1
        raise AssertionError("reuse path must not call the model")


class DigestReuse(TempPaper):
    def setUp(self):
        super().setUp()
        src = self.dir / "01_sources"
        src.mkdir()
        (src / "main_flat.tex").write_text(PRE + BODY, encoding="utf-8")
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply(
            macros=[
                MacroDef(name="vv", kind="newcommand", nargs=1, body="\\mathbf{#1}",
                         source="\\newcommand{\\vv}[1]{\\mathbf{#1}}", location="main_flat.tex preamble"),
                MacroDef(name="ww", kind="newcommand", nargs=0, body="\\vv{w}",
                         source="\\newcommand{\\ww}{\\vv{w}}", location="main_flat.tex preamble"),
            ],
            theorems=[
                TheoremDef(env="dummy", printed_name="***", counter="dummy", source="\\newtheorem{dummy}{***}"),
                TheoremDef(env="theorem", printed_name="Theorem", counter="dummy",
                           source="\\newtheorem{theorem}[dummy]{Theorem}"),
            ],
        )
        with mock.patch("src.llm.ask", fake), redirect_stdout(io.StringIO()):
            self.assertEqual(ld.run_digest(self.pid, "m", "medium", True), 0)
        self.path = self.dir / "03_latex_digest" / "latex_digest.json"
        self.good = json.loads(self.path.read_text(encoding="utf-8"))
        NoAsk.calls = 0

    def reuse(self, stored: dict | None = None) -> tuple[int, str]:
        if stored is not None:
            self.path.write_text(json.dumps(stored), encoding="utf-8")
        before = self.path.read_bytes()
        err, out = io.StringIO(), io.StringIO()
        with mock.patch("src.llm.ask", NoAsk()), redirect_stderr(err), redirect_stdout(out):
            rc = ld.run_digest(self.pid, "m", "medium", False)
        self.assertEqual(NoAsk.calls, 0)
        self.assertEqual(self.path.read_bytes(), before, "reuse never rewrites the stored digest")
        return rc, err.getvalue() + out.getvalue()

    def test_good_digest_is_reused_after_reverification(self):
        self.assertIn("vv", self.good["simple_macros"])
        rc, text = self.reuse()
        self.assertEqual(rc, 0, text)
        self.assertIn("re-verified with current code", text)

    def test_wrong_shared_counter_is_rejected_on_reuse(self):
        bad = json.loads(json.dumps(self.good))
        for t in bad["theorems"]:
            if t["env"] == "theorem":
                t["counter"] = "theorem"
        bad["preamble"] = ld.standard_preamble(bad["theorems"])
        rc, text = self.reuse(bad)
        self.assertEqual(rc, 1)
        self.assertIn("no longer verifies", text)
        self.assertIn("counter model='theorem' code='dummy'", text)

    def test_name_reached_through_a_macro_marked_unused_is_rejected_on_reuse(self):
        bad = json.loads(json.dumps(self.good))
        bad["not_expanded"] = list(bad.get("not_expanded") or []) + [
            {"name": "vv", "reason": "name does not occur in the document body"}]
        rc, text = self.reuse(bad)
        self.assertEqual(rc, 1)
        self.assertIn("not_expanded", text)
        self.assertIn('only stored: {"name": "vv"', text)

    def test_row_the_schema_rejects_fails_loudly(self):
        bad = json.loads(json.dumps(self.good))
        del bad["theorems"][0]["printed_name"]
        rc, text = self.reuse(bad)
        self.assertEqual(rc, 1)
        self.assertIn("does not fit the current schema", text)

    def test_key_added_later_agrees_when_empty(self):
        old = json.loads(json.dumps(self.good))
        self.assertEqual(old.pop("superseded_rows"), [])
        rc, text = self.reuse(old)
        self.assertEqual(rc, 0, text)

    def test_update_still_asks_again(self):
        fake = FakeAsk()
        with mock.patch("src.llm.ask", fake), redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            try:
                ld.run_digest(self.pid, "m", "medium", True)
            except Exception:  # noqa: BLE001  (empty fake replies end in ModelFailed; only the asking matters)
                pass
        self.assertEqual(fake.calls[0]["item"], "paper")


if __name__ == "__main__":
    unittest.main()
