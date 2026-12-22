"""Regressions for the release-v1 fixes (handover report): cost guards, source errors, stale
status, and the deterministic conversion fixes found on 1005, 1512, 1910, 2610.*.
No model calls: every test that reaches src/llm.py replaces the network call first.
"""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import src.common as common  # noqa: E402
from src import ledger  # noqa: E402
import src.llm  # noqa: E402,F401  imported before any patch: it must bind the real paper_dir (reads OUTPUT_DIR at call time), not one test's fake
import pytest  # noqa: E402

# these tests stub the network call: the kill switch is lifted per test (conftest), never for the session
pytestmark = pytest.mark.usefixtures("model_calls_allowed")


class TempPaper(unittest.TestCase):
    """A throw-away data/output/<id> folder (paper_dir patched everywhere it is imported)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.pid = "9999.00001v1"
        self.dir = self.tmp / self.pid
        self.dir.mkdir()
        fake = lambda pid: self.tmp / pid  # noqa: E731
        # OUTPUT_DIR too: modules that did "from src.common import paper_dir" (llm) read it at call time
        self.patches = [mock.patch.object(common, "OUTPUT_DIR", self.tmp),
                        mock.patch.object(common, "paper_dir", fake), mock.patch.object(ledger, "paper_dir", fake)]
        for p in self.patches:
            p.start()
        os.environ.pop("LATEX_JATS_MAX_USD_PER_PAPER", None)

    def tearDown(self):
        for p in self.patches:
            p.stop()
        os.environ.pop("LATEX_JATS_MAX_USD_PER_PAPER", None)
        shutil.rmtree(self.tmp)


MODEL = "gemini-3.8-flash"


class CostLedger(TempPaper):
    def test_done_calls_are_summed_and_never_reset(self):
        ledger.append(self.pid, {"event": "start", "call_id": "a", "attempt": 1, "step": "front", "model": MODEL, "est_input_tokens": 10})
        ledger.append(self.pid, {"event": "done", "call_id": "a", "attempt": 1, "step": "front", "usd": 0.12})
        ledger.append(self.pid, {"event": "start", "call_id": "b", "attempt": 1, "step": "body_raw", "model": MODEL, "est_input_tokens": 10})
        ledger.append(self.pid, {"event": "done", "call_id": "b", "attempt": 1, "step": "body_raw", "usd": 0.03})
        s = ledger.summary(self.pid)
        self.assertAlmostEqual(s["usd"], 0.15, places=4)
        self.assertEqual(s["calls"], 2)
        self.assertEqual(s["lost_calls"], 0)

    def test_killed_call_is_charged_an_estimate(self):
        ledger.append(self.pid, {"event": "start", "call_id": "k", "attempt": 1, "step": "body_raw", "model": MODEL,
                                 "est_input_tokens": 100000})
        s = ledger.summary(self.pid)
        self.assertEqual(s["lost_calls"], 1)
        self.assertGreater(s["usd"], 0)

    def test_seed_from_run_history(self):
        (self.dir / "run_history.jsonl").write_text(json.dumps({"usd": 0.2}) + "\n" + json.dumps({"usd": 0.1}) + "\n")
        ledger.seed_if_missing(self.pid)
        self.assertAlmostEqual(ledger.total_usd(self.pid), 0.3, places=4)
        ledger.seed_if_missing(self.pid)  # only once
        self.assertAlmostEqual(ledger.total_usd(self.pid), 0.3, places=4)

    def test_seed_from_call_logs_is_marked_historical(self):
        (self.dir / "run_history.jsonl").write_text(json.dumps({"usd": 5.0}) + "\n")  # e.g. cleared logs: not the record
        log = self.dir / "00_api_call_logs" / "x_front"
        log.mkdir(parents=True)
        call = {"step": "front", "model": MODEL, "timestamp": "2026-10-29T10:00:00Z",
                "usage": {"input_tokens": 100000, "output_tokens": 2000}}
        (log / "call.json").write_text(json.dumps(call))
        want = round(ledger.usd_for(call), 4)
        self.assertGreater(want, 0)
        ledger.seed_if_missing(self.pid)
        s = ledger.summary(self.pid)
        self.assertAlmostEqual(s["usd"], want, places=4)
        self.assertEqual(s["historical_source"], "from call logs")
        self.assertAlmostEqual(s["historical_usd"], want, places=4)
        self.assertEqual(s["new_calls_usd"], 0)
        seed = [e for e in ledger.entries(self.pid) if e["event"] == "seed"]
        self.assertEqual(len(seed), 1)
        self.assertTrue(seed[0]["historical"])
        self.assertEqual(seed[0]["calls"], 1)
        self.assertAlmostEqual(seed[0]["run_history_usd"], 5.0)
        # a new call is appended on top; the seed line is never rewritten
        ledger.append(self.pid, {"event": "done", "call_id": "n", "attempt": 1, "step": "body_raw", "usd": 0.01})
        ledger.seed_if_missing(self.pid)
        s = ledger.summary(self.pid)
        self.assertAlmostEqual(s["usd"], want + 0.01, places=4)
        self.assertAlmostEqual(s["new_calls_usd"], 0.01, places=4)
        self.assertEqual(ledger.entries(self.pid)[0], seed[0])

    def test_no_cap_whatever_the_total(self):
        ledger.append(self.pid, {"event": "done", "call_id": "a", "attempt": 1, "step": "x", "usd": 2.01})
        self.assertAlmostEqual(ledger.summary(self.pid)["usd"], 2.01, places=4)
        self.assertNotIn("cap_usd", ledger.summary(self.pid))

    def test_clear_logs_keeps_the_ledger(self):
        import pipeline
        logs = self.dir / "00_api_call_logs" / "x_validate_fix"
        logs.mkdir(parents=True)
        ledger.append(self.pid, {"event": "done", "call_id": "a", "attempt": 1, "step": "validate_fix", "usd": 0.07})
        with mock.patch.object(pipeline, "SCRIPT_DIR", self.tmp / "scripts"):
            (self.tmp / "data" / "output").mkdir(parents=True)
            (self.tmp / "data" / "output" / self.pid).symlink_to(self.dir)
            pipeline.clear_logs(self.pid, ["validate"], False)
        self.assertFalse(logs.exists())
        self.assertAlmostEqual(ledger.total_usd(self.pid), 0.07, places=4)

    def test_clear_logs_uses_the_output_dir_not_the_default_data_output(self):
        import pipeline
        scratch = self.dir / "00_api_call_logs" / "x_front"  # LATEX_JATS_OUTPUT folder (self.tmp)
        scratch.mkdir(parents=True)
        real = self.tmp / "tool" / "data" / "output" / self.pid / "00_api_call_logs" / "x_front"
        real.mkdir(parents=True)  # the default data/output: must stay untouched
        with mock.patch.object(pipeline, "SCRIPT_DIR", self.tmp / "tool" / "scripts"):
            pipeline.clear_logs(self.pid, ["front"], True)
        self.assertFalse(scratch.exists())
        self.assertTrue(real.exists())


class AskIgnoresSpend(TempPaper):
    def test_a_paper_over_two_dollars_is_still_sent(self):
        from src import llm
        from pydantic import BaseModel

        class R(BaseModel):
            x: int = 0
        ledger.append(self.pid, {"event": "done", "call_id": "a", "attempt": 1, "step": "x", "usd": 2.10})  # the old default cap
        reached = []

        def gen(*a, **k):
            reached.append(1)
            raise RuntimeError("network reached (stub)")
        with mock.patch.object(llm, "generate", side_effect=gen), mock.patch.object(llm, "logger_for"), \
                mock.patch.object(llm.time, "sleep"):
            with self.assertRaises(Exception) as ctx:
                llm.ask(self.pid, item="t", step="references", prompt_stage="references", payload="p",
                        schema=R, check=lambda r: [], model=MODEL, thinking="low", report=None, max_attempts=1)
        self.assertTrue(reached)  # the call went out: no spending cap
        self.assertNotIsInstance(ctx.exception, llm.BudgetStop)

    def test_every_attempt_is_written_before_and_after(self):
        from src import llm
        from pydantic import BaseModel

        class R(BaseModel):
            x: int = 0

        class Resp:
            text = '{"x": 1}'
            usage_metadata = type("U", (), {"prompt_token_count": 1000, "cached_content_token_count": None,
                                            "thoughts_token_count": 0, "candidates_token_count": 10, "total_token_count": 1010})()
            candidates = []
        with mock.patch.object(llm, "generate", return_value=Resp()), mock.patch.object(llm, "safe_log"), \
                mock.patch.object(llm, "genai_answer_text", return_value='{"x": 1}'):
            llm.ask(self.pid, item="t", step="references", prompt_stage="references", payload="p",
                    schema=R, check=lambda r: [], model=MODEL, thinking="low", report=None)
        events = [e["event"] for e in ledger.entries(self.pid)]
        self.assertEqual(events, ["start", "done"])
        self.assertGreater(ledger.total_usd(self.pid), 0)


class ReplayIdenticalRequest(TempPaper):
    """An accepted reply to the same step + prompt + payload is reused for $0 (validate's cache)."""

    def _log(self, payload, prompt, reply, status="success"):
        import hashlib  # noqa: PLC0415
        d = self.dir / "00_api_call_logs" / "2026-10-29T13-44-40.071Z_round1_abc-a1_validate_fix"
        d.mkdir(parents=True)
        (d / "call.json").write_text(json.dumps({"status": status, "model": MODEL,
                                               "payload_sha256": hashlib.sha256(payload.encode()).hexdigest()[:16]}))
        (d / "contents_01_prompt.txt").write_text(prompt + "\n")  # as src/api_logger writes it
        (d / "contents_02_text.txt").write_text(payload + "\n")
        (d / "response_text.txt").write_text(reply)

    def test_replay_without_model_and_rules_still_apply(self):
        from pydantic import BaseModel  # noqa: PLC0415
        from src import llm  # noqa: PLC0415

        class R(BaseModel):
            x: int
        prompt = llm.assemble("validate_fix").text
        self._log("BLOCK", prompt, '{"x": 7}')
        with mock.patch.dict(os.environ, {"LATEX_JATS_NO_MODEL": "1"}), mock.patch.object(llm, "generate") as gen:
            got = llm.ask(self.pid, item="round1", step="validate_fix", prompt_stage="validate_fix", payload="BLOCK",
                          schema=R, check=lambda r: [], model=MODEL, thinking="low", report=None)
            self.assertEqual(got.x, 7)
            gen.assert_not_called()
            # a different block, or a reply today's checks reject, is not reused (kill switch then refuses)
            with self.assertRaises(llm.ModelBlocked):
                llm.ask(self.pid, item="round1", step="validate_fix", prompt_stage="validate_fix", payload="OTHER",
                        schema=R, check=lambda r: [], model=MODEL, thinking="low", report=None)
            with self.assertRaises(llm.ModelBlocked):
                llm.ask(self.pid, item="round1", step="validate_fix", prompt_stage="validate_fix", payload="BLOCK",
                        schema=R, check=lambda r: ["text changed"], model=MODEL, thinking="low", report=None)
        self.assertFalse((self.dir / "cost_ledger.jsonl").exists())  # nothing was spent or started

    def test_prompt_change_or_failed_call_is_not_reused(self):
        from pydantic import BaseModel  # noqa: PLC0415
        from src import llm  # noqa: PLC0415

        class R(BaseModel):
            x: int
        self._log("BLOCK", "an older prompt", '{"x": 7}')
        self.assertIsNone(llm.replay(self.pid, "validate_fix", __import__("hashlib").sha256(b"BLOCK").hexdigest()[:16],
                                     llm.assemble("validate_fix").text, R, lambda r: []))

    def test_same_block_under_shifted_ids_is_reused_renamed(self):
        """2005.14165: one table fewer upstream renumbers tab/fig ids; validate's earlier fix of the same
        block is reused with the new ids. Any other difference, or an inconsistent renaming, is not."""
        from pydantic import BaseModel  # noqa: PLC0415
        from src import llm  # noqa: PLC0415
        from validate import GENERATED_ID  # noqa: PLC0415

        class Fix(BaseModel):
            block_id: str
            fixed_xml: str

        class R(BaseModel):
            fixes: list[Fix]
        old = '[tab17] errors:\n- DTD: tbody empty\nXML:\n<table-wrap id="tab17"><label>Table H.4</label><xref rid="fig80"/></table-wrap>'
        new = old.replace("tab17", "tab16").replace("fig80", "fig79")
        reply = json.dumps({"fixes": [{"block_id": "tab17", "fixed_xml": '<table-wrap id="tab17"><tbody/><xref rid="fig80"/></table-wrap>'}]})
        self._log(old, llm.assemble("validate_fix").text, reply)
        seen = []

        def check(r):
            seen.append(r)
            return [] if r.fixes[0].block_id == "tab16" and 'id="tab16"' in r.fixes[0].fixed_xml else ["ids changed"]
        with mock.patch.dict(os.environ, {"LATEX_JATS_NO_MODEL": "1"}), mock.patch.object(llm, "generate") as gen:
            got = llm.ask(self.pid, item="round1", step="validate_fix", prompt_stage="validate_fix", payload=new,
                          schema=R, check=check, model=MODEL, thinking="low", report=None, renumber=GENERATED_ID)
            gen.assert_not_called()
        self.assertEqual(got.fixes[0].block_id, "tab16")
        self.assertIn('rid="fig79"', got.fixes[0].fixed_xml)
        self.assertNotIn("tab17", got.fixes[0].fixed_xml)
        for other in (new.replace("Table H.4", "Table H.5"),   # different content
                      old.replace("tab17", "tab16", 1),          # tab17 -> both tab16 and tab17: not one to one
                      new):                                       # without renumber: exact match only
            with mock.patch.dict(os.environ, {"LATEX_JATS_NO_MODEL": "1"}), self.assertRaises(llm.ModelBlocked):
                llm.ask(self.pid, item="round1", step="validate_fix", prompt_stage="validate_fix", payload=other,
                        schema=R, check=check, model=MODEL, thinking="low", report=None,
                        renumber=None if other is new else GENERATED_ID)
        self.assertIsNone(llm.id_mapping("a tab1 b", "a tab2 c", GENERATED_ID))
        self.assertEqual(llm.id_mapping('x="tab1" [vfix2]', 'x="tab3" [vfix9]', GENERATED_ID), {"tab1": "tab3", "vfix2": "vfix9"})
        self.assertFalse((self.dir / "cost_ledger.jsonl").exists())


class GuardsBeatOnError(unittest.TestCase):
    def test_model_blocked_is_not_swallowed(self):
        from src.llm import ModelBlocked
        from src.parallel import ordered_map

        def fn(x):
            raise ModelBlocked("cap")
        for workers in (1, 4):
            with self.assertRaises(ModelBlocked):
                ordered_map(fn, [1, 2], workers=workers, on_error=lambda x, e: None)


class ValidatePlateau(unittest.TestCase):
    def test_no_progress(self):
        from validate import no_progress
        self.assertFalse(no_progress([{"errors": 5}]))
        self.assertFalse(no_progress([{"errors": 5}, {"errors": 2}]))
        self.assertTrue(no_progress([{"errors": 5}, {"errors": 5}]))
        self.assertTrue(no_progress([{"errors": 5}, {"errors": 7}]))


DOC = "\\documentclass{article}\n\\begin{document}\n%s\n\\end{document}\n"


class SourceCheck(unittest.TestCase):
    def check(self, body, files=(), log=None, pre=""):
        from src.source_check import check
        text = DOC % body
        if pre:
            text = text.replace("\\begin{document}", pre + "\n\\begin{document}")
        return check(text, list(files), log)

    def test_clean_source_passes(self):
        e, w = self.check("Hello {world}. \\{ \\} \\verb|{| \\includegraphics[width=1cm]{fig1}", ["fig1.pdf"])
        self.assertEqual(e, [])

    def test_unclosed_environment(self):
        e, _ = self.check("\\begin{figure} x")
        self.assertTrue(any("figure" in x for x in e))

    def test_macro_opening_an_environment_is_not_an_error(self):
        e, _ = self.check("\\beq x \\end{equation}", pre="\\newcommand{\\beq}{\\begin{equation}}")
        self.assertEqual(e, [])

    def test_unbalanced_braces(self):
        e, _ = self.check("Text bold} more")
        self.assertTrue(any("braces" in x for x in e))

    def test_unclosed_brace_is_only_a_warning(self):  # 1801.00862: LaTeX still compiles it
        e, w = self.check("Text ({\\textit{i.e.}, more")
        self.assertEqual(e, [])
        self.assertTrue(any("braces" in x for x in w))

    def test_missing_figure_and_input(self):
        e, _ = self.check("\\includegraphics{plots/a}", ["plots/b.png"], ["input not found, kept as is: sec2"])
        self.assertTrue(any("plots/a" in x for x in e))
        self.assertTrue(any("sec2" in x for x in e))

    def test_no_document(self):
        from src.source_check import check
        e, _ = check("\\section{x}", [], [])
        self.assertTrue(e and "begin{document}" in e[0])

    def test_missing_bbl_is_only_a_warning(self):
        e, w = self.check("x", [], ["\\bibliography found but no .bbl in the archive"])
        self.assertEqual(e, [])
        self.assertEqual(len(w), 1)


class SourceErrorStatusAndGate(TempPaper):
    def setUp(self):
        super().setUp()
        (self.dir / "01_sources").mkdir()
        (self.dir / "01_sources" / "main_flat.tex").write_text("BROKEN")
        (self.dir / "02_inventory").mkdir()
        from src.source_check import sha256
        (self.dir / "02_inventory" / "source_check.json").write_text(json.dumps(
            {"ok": False, "errors": ["no \\end{document}"], "warnings": [], "main_flat_sha256": sha256("BROKEN")}))

    def test_status_is_source_error(self):
        import status
        with mock.patch.object(status, "paper_dir", lambda pid: self.tmp / pid), \
                mock.patch.object(status, "final_xml_sha256", lambda pid: None), \
                mock.patch.object(status, "failed_calls", lambda pid: ([], [])):
            result = status.decide(self.pid, "inventory (SOURCE_ERROR)")
        self.assertEqual(result["status"], "SOURCE_ERROR")
        self.assertTrue(result["reasons"][0].startswith("source error: no \\end{document}"))

    def test_pipeline_refuses_until_source_changes(self):
        import pipeline
        self.assertEqual(pipeline.source_error(self.pid), ["no \\end{document}"])
        (self.dir / "01_sources" / "main_flat.tex").write_text("FIXED")
        self.assertEqual(pipeline.source_error(self.pid), [])


class TexTextFixes(unittest.TestCase):
    def test_split_case_protection_joins(self):  # 2610.36548: {I}{I.} prints "II."
        from src.texutil import tex_text
        self.assertIn("II.", tex_text("system: {I}{I.} bubbling"))
        self.assertEqual(tex_text("\\rule{0pt}{2ex}Hi").strip(), "Hi")

    def test_user_macro_layout_argument_is_not_a_word(self):  # 1512: \tabincell{c}{LOC}
        from src.texutil import tex_text
        self.assertEqual(tex_text("\\tabincell{c}{LOC}").split(), ["LOC"])
        self.assertIn("B", tex_text("\\mbox{B}").split())

    def test_makebox_keeps_content_not_options(self):  # 1910: "l×33, r×20"
        from src.texutil import tex_words
        self.assertEqual(sorted(tex_words("\\makebox[0pt][l]{word}")), ["word"])

    def test_footnoteref_rewrites_to_textsuperscript_ref(self):  # 1910 FIX-02
        """Was test_footnoteref_prints_nothing (pinned old drop). After FIX-02 the
        protected@xdef/@footnotemark idiom rewrites to \\textsuperscript{\\ref{#1}}."""
        from src.texutil import collect_macros, tex_words
        # Bare unknown \footnoteref still contributes no words
        self.assertEqual(list(tex_words("a\\footnoteref{fn:x} b")), ["a", "b"])
        src = r"\newcommand{\footnoteref}[1]{\protected@xdef\@thefnmark{\ref{#1}}\@footnotemark}"
        macros, skipped, _ = collect_macros(src)
        self.assertIn("footnoteref", macros)
        self.assertEqual(macros["footnoteref"].body, r"\textsuperscript{\ref{#1}}")
        self.assertEqual(skipped, [])



class GraphicsAndBodyGuards(unittest.TestCase):
    def test_resizebox_around_graphic_is_unwrapped(self):
        from src.latexfix import unwrap_boxes
        out = unwrap_boxes("\\resizebox{\\linewidth}{!}{\\includegraphics{x}}")
        self.assertIn("\\includegraphics", out)
        self.assertNotIn("resizebox", out)

    def test_graphic_argument_on_next_line(self):  # pandoc 3 failed on \includegraphics\n{
        from src.latexfix import compact_graphics
        self.assertEqual(compact_graphics("\\includegraphics[width=2cm]\n{a.png}"), "\\includegraphics[width=2cm]{a.png}")

    def test_drop_guard_sees_images(self):
        from body import GRAPHIC_CMD, box_content
        self.assertTrue(GRAPHIC_CMD.search("\\centering\\includegraphics{a}"))
        self.assertEqual(box_content("\\makebox[0pt][l]{word}"), "word")


class MathAndWalker(unittest.TestCase):
    def test_operator_attributes_force_mo(self):  # 1910: <mi stretchy> is schema-invalid
        from formulas import MML, fix_operator_tokens
        m = etree.fromstring(f'<math xmlns="{MML}"><mi stretchy="false">/</mi><mi>x</mi></math>')
        self.assertEqual(fix_operator_tokens(m), 1)
        self.assertEqual(etree.QName(m[0]).localname, "mo")

    def test_definition_list_items_are_paragraphs(self):  # 1910: <def> needs <p>
        from src.jats_walk import Context, WalkResult, Walker
        from src.pandoc_ast import parse_latex
        ast = parse_latex("\\begin{document}\\begin{description}\\item[A] text\n\n"
                          "\\begin{itemize}\\item y\\end{itemize}\\end{description}\\end{document}")
        blocks = ast["blocks"] if isinstance(ast, dict) else ast
        xml = Walker(Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={}), WalkResult()).blocks(blocks)
        for d in etree.fromstring(f"<w>{xml}</w>").iter("def"):
            self.assertTrue(all(k.tag == "p" for k in d), etree.tostring(d))


class FrontAndFidelity(unittest.TestCase):
    def test_journal_names_from_config(self):
        from assemble import journal_names
        self.assertEqual(journal_names({"journal_title": "J", "abbrev_title": "A", "publisher_name": "P"}), ("J", "A", "P"))
        self.assertEqual(journal_names({})[0], "arXiv")

    def test_reference_words_are_read_as_printed(self):  # 1910: <year>2018</year>a
        from fidelity import xml_words
        root = etree.fromstring("<article><ref-list><ref><mixed-citation><year>2018</year>a</mixed-citation></ref></ref-list></article>")
        self.assertIn("2018a", xml_words(root))


class PmcParserEntities(unittest.TestCase):
    def test_parser_resolves_entities(self):  # lxml 6.1 default broke the PMC DTD
        import pmc_style
        src = Path(pmc_style.__file__).read_text(encoding="utf-8")
        self.assertIn("resolve_entities=True", src)


class OverviewStale(TempPaper):
    def test_accepted_without_xml_shows_stale(self):
        import overview
        (self.dir / "16_status").mkdir()
        with mock.patch.object(overview, "OUTPUT_DIR", self.tmp), \
                mock.patch.object(overview, "status_file", lambda pid: self.tmp / pid / "16_status" / "status.json"), \
                mock.patch("src.common.final_xml_sha256", lambda pid: None), \
                mock.patch.object(overview, "summarize_logs", lambda pid, prices: ({}, 0.0, [])):
            (self.dir / "16_status" / "status.json").write_text(json.dumps({"status": "ACCEPTED", "reasons": []}))
            row = overview.row(self.pid, {})
        self.assertEqual(row["status"], "STALE")

    def test_math_count_includes_script_marks(self):
        """REVIEW_2026-12-14 N7: CO$_2$ emitted as a script-mark <sub> is still one formula."""
        import overview
        (self.dir / f"{self.pid}.xml").write_text(
            '<article><body><p>CO<sub id="inl0001">2</sub> and <sup>x</sup> '
            '<inline-formula id="inl0002"/></p></body></article>', encoding="utf-8")
        with mock.patch.object(overview, "OUTPUT_DIR", self.tmp), \
                mock.patch.object(overview, "status_file", lambda pid: self.tmp / pid / "status.json"), \
                mock.patch.object(overview, "summarize_logs", lambda pid, prices: ({}, 0.0, [])):
            row = overview.row(self.pid, {})
        self.assertEqual(row["math"], 2)


if __name__ == "__main__":
    unittest.main()


class KilledRunIsRecorded(unittest.TestCase):
    """SIGTERM on pipeline.py: the stage is stopped, the run is still recorded, exit 130, no hang."""

    def test_sigterm_during_a_stage(self):
        import signal
        import subprocess
        import time
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "slow.py").write_text("import time\ntime.sleep(60)\n")
            driver = tmp / "driver.py"
            driver.write_text(
                "import sys, json\n"
                f"sys.path.insert(0, {str(Path(__file__).resolve().parents[1])!r})\n"
                "import pipeline\n"
                f"pipeline.SCRIPT_DIR = __import__('pathlib').Path({str(tmp)!r})\n"
                "pipeline.STAGES = [('normalize', 'slow.py', False, False, True)]\n"
                "pipeline.NAMES = ['normalize']\n"
                f"pipeline.finish = lambda pid, a, n, s, stopped: open({str(tmp / 'rec.json')!r}, 'w').write(json.dumps(stopped))\n"
                "sys.argv = ['pipeline.py', '9999.00001v1', '--no-model']\n"
                "sys.exit(pipeline.main())\n")
            with subprocess.Popen([sys.executable, "-B", str(driver)], stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as proc:
                time.sleep(2)
                proc.send_signal(signal.SIGTERM)
                code = proc.wait(timeout=20)  # the old handler deadlocked here
            self.assertEqual(code, 130)
            self.assertIn("killed by SIGTERM", json.loads((tmp / "rec.json").read_text()))
        finally:
            shutil.rmtree(tmp)
