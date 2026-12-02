"""Digest call loop (fake llm.ask, no model)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from latex_digest import DigestMacrosReply, DigestReply, MacroDef, ROWS_PER_CALL, Unresolved  # noqa: E402
from src.llm import ModelFailed, Truncated  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402


def _src(n: int) -> str:
    defs = "\n".join(rf"\newcommand{{\m{i:03d}}}{{x{i}}}" for i in range(n))
    return rf"\documentclass{{article}}{defs}\begin{{document}}x\end{{document}}"


class FakeAsk:
    def __init__(self):
        self.calls = []
        self.by_item = {}
        self.raise_for = {}
        self.thinking = []

    def __call__(self, pid, *, item, step, prompt_stage, payload, schema, check, model, thinking,
                 on_truncation="lower_thinking", max_attempts=None, attachments=(), **kw):
        self.calls.append({"item": item, "schema": schema.__name__, "payload": payload,
                           "max_attempts": max_attempts, "thinking": thinking,
                           "on_truncation": on_truncation, "attachments": attachments})
        self.thinking.append((item, thinking, max_attempts))
        if item in self.raise_for:
            err = self.raise_for[item]
            if isinstance(err, list):
                nxt = err.pop(0)
                if not err:
                    self.raise_for.pop(item)
                raise nxt
            raise err
        if item in self.by_item:
            reply = self.by_item[item]
            problems = list(check(reply) or [])
            hard = [p for p in problems if not p.startswith("advice:")]
            if hard:
                raise ModelFailed(f"{item}: {hard[0]}", call_id="cid-" + item)
            return reply
        # default: empty DigestReply / DigestMacrosReply
        return schema()


class DigestCalls(TempPaper):
    def _write_src(self, n=5):
        src = self.dir / "01_sources"
        src.mkdir(exist_ok=True)
        (src / "main_flat.tex").write_text(_src(n), encoding="utf-8")

    def test_split_300_sites(self):
        self._write_src(300)
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply()  # A without a 300-row slice: empty macros ok if >100
        # 300 > 100 so A has no macro slice
        for i in range(3):
            item = f"digest_{i+1:02d}"
            start = i * 100
            rows = [MacroDef(name=f"m{j:03d}", source=rf"\newcommand{{\m{j:03d}}}{{x{j}}}",
                             body=f"x{j}", location="main_flat.tex preamble")
                    for j in range(start, start + 100)]
            fake.by_item[item] = DigestMacrosReply(macros=rows)
        with mock.patch("src.llm.ask", fake):
            import latex_digest as d
            rc = d.run_digest(self.pid, "m", "medium", True)
        self.assertEqual(rc, 0)
        items = [c["item"] for c in fake.calls]
        self.assertEqual(items[0], "paper")
        self.assertEqual(fake.calls[0]["schema"], "DigestReply")
        b = [c for c in fake.calls if c["item"].startswith("digest_")]
        self.assertEqual(len(b), 3)
        self.assertTrue(all(c["schema"] == "DigestMacrosReply" for c in b))
        # whole paper every call (only the answer slice differs)
        paper_payload = fake.calls[0]["payload"]
        # rerun6: call A without a macro slice adds the "macros must be empty" line after the shared payload
        self.assertTrue(paper_payload.endswith("\n\n" + d.NO_MACROS_EXTRA))
        paper_payload = paper_payload[: -len("\n\n" + d.NO_MACROS_EXTRA)]
        self.assertTrue(all(c["payload"].startswith(paper_payload) for c in fake.calls))

    def test_empty_macros_on_a_without_slice(self):
        self._write_src(150)
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply(macros=[])
        for i in range(2):
            start = i * 100
            end = min(150, start + 100)
            rows = [MacroDef(name=f"m{j:03d}", source=rf"\newcommand{{\m{j:03d}}}{{x{j}}}",
                             body=f"x{j}", location="main_flat.tex preamble")
                    for j in range(start, end)]
            fake.by_item[f"digest_{i+1:02d}"] = DigestMacrosReply(macros=rows)
        with mock.patch("src.llm.ask", fake):
            import latex_digest as d
            self.assertEqual(d.run_digest(self.pid, "m", "medium", True), 0)

    def test_truncated_b_resplit(self):
        self._write_src(150)
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply()
        fake.raise_for["digest_01"] = Truncated("cut", call_id="t1")
        rows_a = [MacroDef(name=f"m{j:03d}", source=rf"\newcommand{{\m{j:03d}}}{{x{j}}}",
                           body=f"x{j}", location="main_flat.tex preamble") for j in range(50)]
        rows_b = [MacroDef(name=f"m{j:03d}", source=rf"\newcommand{{\m{j:03d}}}{{x{j}}}",
                           body=f"x{j}", location="main_flat.tex preamble") for j in range(50, 100)]
        rows2 = [MacroDef(name=f"m{j:03d}", source=rf"\newcommand{{\m{j:03d}}}{{x{j}}}",
                          body=f"x{j}", location="main_flat.tex preamble") for j in range(100, 150)]
        fake.by_item["digest_01a"] = DigestMacrosReply(macros=rows_a)
        fake.by_item["digest_01b"] = DigestMacrosReply(macros=rows_b)
        fake.by_item["digest_02"] = DigestMacrosReply(macros=rows2)
        with mock.patch("src.llm.ask", fake):
            import latex_digest as d
            rc = d.run_digest(self.pid, "m", "medium", True)
        items = [c["item"] for c in fake.calls]
        self.assertIn("digest_01a", items)
        self.assertIn("digest_01b", items)

    def test_truncated_not_caught_as_model_failed(self):
        self.assertFalse(issubclass(Truncated, ModelFailed))
        self.assertTrue(issubclass(Truncated, RuntimeError))
        self.assertTrue(issubclass(ModelFailed, RuntimeError))
        t = Truncated("x", call_id="abc")
        self.assertEqual(t.call_id, "abc")
        f = ModelFailed("y", call_id="def", no_response=True)
        self.assertEqual(f.call_id, "def")
        self.assertTrue(f.no_response)
        caught = None
        try:
            raise Truncated("z")
        except ModelFailed:
            caught = "failed"
        except Truncated:
            caught = "truncated"
        self.assertEqual(caught, "truncated")

    def test_no_response_stops(self):
        self._write_src(5)
        fake = FakeAsk()
        fake.raise_for["paper"] = ModelFailed("api", call_id="c1", no_response=True)
        with mock.patch("src.llm.ask", fake):
            import latex_digest as d
            rc = d.run_digest(self.pid, "m", "medium", True)
        self.assertEqual(rc, 1)

    def test_halved_item_aa(self):
        import latex_digest as d
        self.assertEqual(d._halved_item("digest_03a", "a"), "digest_03aa")
        self.assertEqual(d._halved_item("digest_03a", "b"), "digest_03ab")

    def test_truncated_a_with_slice_calls_sections_and_b_and_no_unresolved_file(self):
        from latex_digest import HeadingCommand
        defs = [r"\newcommand{\mysection}[1]{\section{#1}}"] + [rf"\newcommand{{\m{i:03d}}}{{x{i}}}" for i in range(5)]
        tex = "\\documentclass{article}\n" + "\n".join(defs) + "\n\\begin{document}\\mysection{T} \\m000\\end{document}"
        src = self.dir / "01_sources"
        src.mkdir(exist_ok=True)
        (src / "main_flat.tex").write_text(tex, encoding="utf-8")
        fake = FakeAsk()
        fake.raise_for["paper"] = Truncated("cut", call_id="c-a")
        fake.by_item["sections"] = DigestReply(
            heading_commands=[
                HeadingCommand(
                    name="mysection", produces="section", nargs=1, title_arg=True, star_from_call=False,
                    source=r"\newcommand{\mysection}[1]{\section{#1}}", location="main_flat.tex preamble",
                )
            ]
        )
        fake.by_item["digest_01"] = DigestMacrosReply(
            macros=[
                MacroDef(name="mysection", kind="newcommand", nargs=1, body=r"\section{#1}",
                         source=r"\newcommand{\mysection}[1]{\section{#1}}", location="main_flat.tex preamble"),
            ] + [
                MacroDef(name=f"m{i:03d}", kind="newcommand", nargs=0, body=f"x{i}",
                         source=rf"\newcommand{{\m{i:03d}}}{{x{i}}}", location="main_flat.tex preamble")
                for i in range(5)
            ]
        )
        with mock.patch("src.llm.ask", fake):
            import latex_digest as d
            self.assertEqual(d.run_digest(self.pid, "m", "medium", True), 0)
        items = [c["item"] for c in fake.calls]
        self.assertEqual(items, ["paper", "sections", "digest_01"])
        self.assertFalse(any(it.startswith("unresolved_") for it in items))
        stored = json.loads((self.dir / "03_latex_digest" / "latex_digest.json").read_text(encoding="utf-8"))
        self.assertEqual([h["name"] for h in stored["heading_commands"]], ["mysection"])


if __name__ == "__main__":
    unittest.main()
