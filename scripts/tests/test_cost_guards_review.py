"""Code review 2 Dec 2026, track A (money, caps, call logs, status): one test per defect.

3.1 parallel calls and the caps, 3.2 unpriced model, 3.3 run cap at midnight, 3.4 ledger reset,
3.5 cut call.json / status crash / killed run, 3.6 advice, 3.7 replay key, 3.8 nan caps,
3.9 pipeline after a failure, 3.10 backoff and leftovers, 2.13 heading recall not compared,
6.1 kill switch in tests, and the small design fixes (seed race, atomic write_text, lost-call
estimate, overview </script>). No model call and no network: llm.generate is stubbed and the
NTP lookup is off; everything is written under temporary folders.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

import pytest
from pydantic import BaseModel

SCRIPTS = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(SCRIPTS))

import src.common as common  # noqa: E402
from src import ledger, llm  # noqa: E402
from src.api_logger import ApiLogger  # noqa: E402

MODEL = "gemini-3.8-flash"


# ---------------------------------------------------------------- fakes for llm.generate
class _Part:
    def __init__(self, text):
        self.text, self.thought, self.inline_data = text, False, None


class _Content:
    def __init__(self, parts):
        self.parts = parts


class _Cand:
    def __init__(self, text):
        self.content, self.finish_reason = _Content([_Part(text)]), "STOP"


class _Usage:
    def __init__(self, i, o, t):
        self.prompt_token_count, self.candidates_token_count, self.thoughts_token_count = i, o, t
        self.cached_content_token_count, self.total_token_count = None, i + o + t


class Resp:
    def __init__(self, text, i=10, o=100, t=0):
        self.candidates, self.usage_metadata, self.text = [_Cand(text)], _Usage(i, o, t), text

    def model_dump(self, **_k):
        return {"candidates": []}


class Reply(BaseModel):
    answer: str


class Paper(unittest.TestCase):
    """A throw-away output folder; model calls allowed but generate() always stubbed."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.pid = "9999.10001v1"
        self.dir = self.tmp / self.pid
        self.dir.mkdir()
        self.env = mock.patch.dict(os.environ, {"LATEX_JATS_NO_MODEL": "", "LATEX_JATS_SPEND_DIR": str(self.tmp / "spend")})
        self.env.start()
        for k in ("LATEX_JATS_RUN_ID", "LATEX_JATS_MAX_USD_PER_PAPER", "LATEX_JATS_MAX_USD_PER_PAPER_RUN",
                  "LATEX_JATS_MAX_USD_RUN"):
            os.environ.pop(k, None)
        self.patches = [mock.patch.object(common, "OUTPUT_DIR", self.tmp),
                        mock.patch.object(ApiLogger, "_ntp_cache", 0.0),
                        mock.patch.object(llm, "client", mock.Mock(side_effect=AssertionError("no network client")))]
        for p in self.patches:
            p.start()
        llm._loggers.clear()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        self.env.stop()
        llm._loggers.clear()
        shutil.rmtree(self.tmp, ignore_errors=True)

    def ask(self, n=1, pid=None, model=MODEL, check=lambda r: [], **kw):
        return llm.ask(pid or self.pid, item=f"refs_{n:02d}", step="references", prompt_stage="references",
                       payload=f"chunk {n}", schema=Reply, check=check, model=model, thinking="medium",
                       report=None, **kw)

    def log(self, name, call, **files):
        d = self.dir / "00_api_call_logs" / name
        d.mkdir(parents=True)
        (d / "call.json").write_text(json.dumps(call) if isinstance(call, dict) else call)
        for k, v in files.items():
            (d / k).write_text(v)
        return d


def stub(text='{"answer": "x"}', sleep=0.0, **usage):
    def gen(model, contents, config, report=None):
        time.sleep(sleep)
        return Resp(text, **usage)
    return mock.patch.object(llm, "generate", gen)


def run_parallel(fn, n):
    errors = []

    def one(i):
        try:
            fn(i)
        except llm.BudgetStop as e:
            errors.append(e)
    threads = [threading.Thread(target=one, args=(i,)) for i in range(1, n + 1)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    return errors


# ---------------------------------------------------------------- 3.1
class ParallelCallsRespectTheCaps(Paper):
    MAX_OUT = 8192

    def projection(self):
        return ledger.project_call_usd(MODEL, 1000, self.MAX_OUT)

    def test_lifetime_cap_overshoots_by_at_most_one_projection(self):
        os.environ["LATEX_JATS_MAX_USD_PER_PAPER"] = "0.10"
        with stub(sleep=0.3, o=self.MAX_OUT):  # each reply uses its whole output budget
            refused = run_parallel(lambda i: self.ask(i, max_output_tokens=self.MAX_OUT), 15)
        s = ledger.summary(self.pid)
        self.assertTrue(refused)
        self.assertLess(s["calls"], 15)
        self.assertLessEqual(s["usd"], 0.10 + self.projection() + 1e-6, s)

    def test_run_caps_count_calls_in_flight(self):
        os.environ.update({"LATEX_JATS_RUN_ID": "run-a", "LATEX_JATS_MAX_USD_PER_PAPER_RUN": "0.10",
                           "LATEX_JATS_MAX_USD_RUN": "100"})
        with stub(sleep=0.3, o=self.MAX_OUT // 2):
            refused = run_parallel(lambda i: self.ask(i, max_output_tokens=self.MAX_OUT), 15)
        self.assertTrue(refused)
        self.assertLessEqual(ledger.run_spend_from_ledger(self.pid, "run-a"), 0.10 + 1e-9)

    def test_run_wide_cap_over_two_papers(self):
        os.environ.update({"LATEX_JATS_RUN_ID": "run-b", "LATEX_JATS_MAX_USD_PER_PAPER_RUN": "100",
                           "LATEX_JATS_MAX_USD_RUN": "0.10"})
        other = "9999.10002v1"
        (self.tmp / other).mkdir()
        with stub(sleep=0.3, o=self.MAX_OUT // 2):
            refused = run_parallel(lambda i: self.ask(i, pid=(self.pid if i % 2 else other),
                                                      max_output_tokens=self.MAX_OUT), 16)
        self.assertTrue(refused)
        self.assertLessEqual(ledger.run_total_usd("run-b"), 0.10 + 1e-9)
        done = [r for r in ledger._spend_rows() if r.get("event") == "done"]
        starts = [r for r in ledger._spend_rows() if r.get("event") == "start"]
        self.assertEqual(len(done), len(starts))  # every reservation ends with its done line

    def test_lock_is_shared_with_other_processes(self):
        child = subprocess.Popen(
            [sys.executable, "-B", "-c",
             "import sys, time; sys.path.insert(0, sys.argv[1]); from src import ledger\n"
             "with ledger._locked(ledger._paper_lock(sys.argv[2])):\n"
             "    print('locked', flush=True); time.sleep(1.5)\n", str(SCRIPTS), self.pid],
            stdout=subprocess.PIPE, text=True, env={**os.environ, "LATEX_JATS_OUTPUT": str(self.tmp)})
        try:
            self.assertEqual(child.stdout.readline().strip(), "locked")
            t0 = time.time()
            ledger.check_budget(self.pid, projected=0.01)
            self.assertGreater(time.time() - t0, 0.8)  # waited for the other process
        finally:
            child.wait(timeout=20)
            child.stdout.close()


# ---------------------------------------------------------------- 3.2
class UnpricedModel(Paper):
    def test_refused_before_sending_and_never_recorded_as_zero(self):
        with mock.patch.object(llm, "generate") as gen:
            with self.assertRaises(llm.BudgetStop) as ctx:
                self.ask(model="gemini-9-pro")
        gen.assert_not_called()
        self.assertIn("no price for model 'gemini-9-pro'", str(ctx.exception))
        self.assertEqual(ledger.entries(self.pid), [])

    def test_cost_and_overview_report_unpriced_logs(self):
        import cost
        import overview
        self.log("2026-12-01T10-00-00.000Z_paper_front", {"step": "front", "model": "gemini-9-pro",
                 "timestamp": "2026-12-01T10:00:00+00:00", "status": "success", "usage": {"input_tokens": 5}})
        steps, total, skipped = cost.summarize_logs(self.pid, ledger._prices())
        self.assertEqual(total, 0.0)
        self.assertEqual(len(skipped), 1)
        self.assertIn("not priced", skipped[0])
        with mock.patch.object(overview, "OUTPUT_DIR", self.tmp):
            row = overview.row(self.pid, ledger._prices())
        self.assertEqual(len(row["cost_skipped"]), 1)


# ---------------------------------------------------------------- 3.3
class RunCapAcrossMidnight(Paper):
    def test_spend_file_is_keyed_by_run_id(self):
        import datetime as dt
        os.environ.pop("LATEX_JATS_SPEND_DIR")
        os.environ.update({"LATEX_JATS_RUN_ID": "batch-1", "LATEX_JATS_MAX_USD_RUN": "5.00"})
        real_date = dt.date

        class Day1(real_date):
            @classmethod
            def today(cls):
                return real_date(2026, 12, 2)

        class Day2(real_date):
            @classmethod
            def today(cls):
                return real_date(2026, 12, 3)
        with mock.patch.object(common, "PROJECT_ROOT", self.tmp):
            with mock.patch.object(dt, "date", Day1):
                ledger.append_spend_report({"run_id": "batch-1", "paper": "a", "usd": 4.99})
                before = ledger.spend_report_path()
            with mock.patch.object(dt, "date", Day2):
                self.assertEqual(ledger.spend_report_path(), before)
                self.assertAlmostEqual(ledger.run_total_usd(), 4.99)
                with self.assertRaises(ledger.BudgetExceeded):
                    ledger.check_budget(self.pid, projected=0.10)
        self.assertEqual(before.parent.name, "batch-1")


# ---------------------------------------------------------------- 3.4
class LedgerReset(Paper):
    def test_deleting_the_ledger_starts_from_zero(self):
        with stub(o=4000):
            for n in range(3):
                self.ask(n)
        self.assertGreater(ledger.total_usd(self.pid), 0)
        ledger.ledger_path(self.pid).unlink()
        ledger.check_budget(self.pid, projected=0.0)
        self.assertEqual(ledger.total_usd(self.pid), 0.0)
        self.assertEqual(ledger.entries(self.pid), [])

    def test_logs_from_before_the_ledger_are_still_seeded(self):
        self.log("old_front", {"step": "front", "model": MODEL, "timestamp": "2026-10-29T10:00:00Z",
                               "usage": {"input_tokens": 100000, "output_tokens": 2000}})
        self.log("new_front", {"step": "front", "model": MODEL, "timestamp": "2026-12-01T10:00:00Z",
                               "usage": {"input_tokens": 100000, "output_tokens": 2000}})
        ledger.seed_if_missing(self.pid)
        seed = [r for r in ledger.entries(self.pid) if r["event"] == "seed"]
        self.assertEqual(seed[0]["calls"], 1)


# ---------------------------------------------------------------- 3.5
class CutCallLog(Paper):
    def test_readers_skip_and_report_a_cut_call_json(self):
        import cost
        import status
        from src import runlog
        self.log("2026-12-01T10-00-00.000Z_refs_01_references", '{"timest')
        with mock.patch.object(status, "paper_dir", lambda pid: self.tmp / pid):
            self.assertEqual(status.call_chains(self.pid), [])
            reasons = status.unreadable_logs(self.pid)
        self.assertEqual(len(reasons), 1)
        self.assertIn("unreadable", reasons[0])
        self.assertEqual(len(cost.summarize_logs(self.pid, ledger._prices())[2]), 1)
        since = datetime(2026, 1, 1, tzinfo=timezone.utc)
        self.assertEqual(len(runlog.run_cost(self.pid, since)["skipped_logs"]), 1)
        ledger.seed_if_missing(self.pid)  # no crash

    def test_logger_never_leaves_a_cut_call_json(self):
        logger = ApiLogger(self.dir)

        def dying_dump(obj, fh, **kw):
            fh.write('{"timest')
            raise KeyboardInterrupt  # killed mid-write
        with mock.patch("src.api_logger.json.dump", dying_dump), self.assertRaises(KeyboardInterrupt):
            logger.log("refs_01", "references", 1, "gemini", MODEL, {}, 1.0, "success", files={"a.txt": "x"})
        self.assertEqual(list(self.dir.glob("00_api_call_logs/*/call.json")), [])


class PipelineDriver(unittest.TestCase):
    """pipeline.main() on fake stage scripts in a temporary folder (the KilledRunIsRecorded pattern)."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.out = self.tmp / "out"
        self.pid = "9999.10003v1"
        (self.out / self.pid / "16_status").mkdir(parents=True)
        self.status = self.out / self.pid / "16_status" / "status.json"

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def script(self, name, body):
        (self.tmp / name).write_text("import json, os, sys, pathlib\n" + body)

    def write_status(self, verdict):
        return (f"pathlib.Path({str(self.status)!r}).write_text(json.dumps({{'status': {verdict!r}}}))\n"
                f"open({str(self.tmp / 'status_calls.txt')!r}, 'a').write(' '.join(sys.argv[1:]) + '\\n')\n")

    def run_pipeline(self, stages):
        driver = self.tmp / "driver.py"
        driver.write_text(
            "import sys\n"
            f"sys.path.insert(0, {str(SCRIPTS)!r})\n"
            "import pipeline\n"
            f"pipeline.SCRIPT_DIR = __import__('pathlib').Path({str(self.tmp)!r})\n"
            f"pipeline.STAGES = {stages!r}\n"
            "pipeline.NAMES = [s[0] for s in pipeline.STAGES]\n"
            "pipeline.finish = lambda *a: None\n"
            f"sys.argv = ['pipeline.py', {self.pid!r}, '--no-model']\n"
            "sys.exit(pipeline.main())\n")
        env = {**os.environ, "LATEX_JATS_OUTPUT": str(self.out), "LATEX_JATS_NO_MODEL": "1"}
        proc = subprocess.run([sys.executable, "-B", str(driver)], capture_output=True, text=True, env=env, timeout=120)
        return proc.returncode, proc.stdout + proc.stderr

    def test_status_crash_is_not_done_and_leaves_no_old_verdict(self):
        self.status.write_text(json.dumps({"status": "ACCEPTED"}))
        old = time.time() - 3600
        os.utime(self.status, (old, old))
        self.script("status.py", "raise RuntimeError('boom')\n")
        code, out = self.run_pipeline([("status", "status.py", False, False, False)])
        self.assertNotEqual(code, 0)
        self.assertNotIn("DONE", out)
        data = json.loads(self.status.read_text())
        self.assertEqual(data["status"], "QUARANTINED")
        self.assertIn("status.py did not decide", data["reasons"][0])

    def test_after_status_failure_keeps_the_verdict(self):  # 3.9
        self.script("status.py", self.write_status("ACCEPTED"))
        self.script("cost.py", "sys.exit(1)\n")
        self.script("overview.py", f"pathlib.Path({str(self.tmp / 'overview_ran')!r}).write_text('1')\n")
        code, out = self.run_pipeline([("status", "status.py", False, False, False),
                                       ("cost", "cost.py", False, False, False),
                                       ("overview", "overview.py", False, False, False)])
        self.assertEqual(json.loads(self.status.read_text())["status"], "ACCEPTED")
        self.assertNotIn("--stopped", (self.tmp / "status_calls.txt").read_text())
        self.assertTrue((self.tmp / "overview_ran").exists())
        self.assertEqual(code, 1)
        self.assertIn("failed after `status`: cost", out)

    def test_docker_down_at_preview_keeps_the_verdict(self):  # S3: exit 5 re-ran status with --stopped
        self.script("status.py", self.write_status("ACCEPTED"))
        self.script("preview.py", "print('FAILED: Docker is required'); sys.exit(5)\n")
        self.script("overview.py", f"pathlib.Path({str(self.tmp / 'overview_ran')!r}).write_text('1')\n")
        code, out = self.run_pipeline([("status", "status.py", False, False, False),
                                       ("preview", "preview.py", False, False, False),
                                       ("overview", "overview.py", False, False, False)])
        self.assertEqual(json.loads(self.status.read_text())["status"], "ACCEPTED")
        self.assertNotIn("--stopped", (self.tmp / "status_calls.txt").read_text())
        self.assertTrue((self.tmp / "overview_ran").exists())
        self.assertEqual(code, 5)
        self.assertIn("FAILED: `preview` needs Docker", out)
        self.assertIn("failed after `status`: preview (Docker required)", out)

    def test_docker_down_at_sources_still_stops(self):
        self.script("sources.py", "sys.exit(5)\n")
        self.script("status.py", self.write_status("QUARANTINED") + "sys.exit(1)\n")
        self.script("overview.py", f"pathlib.Path({str(self.tmp / 'overview_ran')!r}).write_text('1')\n")
        code, out = self.run_pipeline([("sources", "sources.py", False, False, False),
                                       ("status", "status.py", False, False, False),
                                       ("overview", "overview.py", False, False, False)])
        self.assertEqual(code, 5)
        self.assertIn("--stopped sources (Docker required)", (self.tmp / "status_calls.txt").read_text())
        self.assertFalse((self.tmp / "overview_ran").exists())

    def test_references_output_is_shown_when_front_fails(self):  # 3.9
        self.script("front.py", "sys.exit(1)\n")
        self.script("references.py", "print('REFERENCES SAID THIS')\n")
        self.script("status.py", self.write_status("QUARANTINED") + "sys.exit(1)\n")
        code, out = self.run_pipeline([("front", "front.py", True, True, False),
                                       ("references", "references.py", True, True, False),
                                       ("status", "status.py", False, False, False)])
        self.assertEqual(code, 1)
        self.assertIn("REFERENCES SAID THIS", out)
        self.assertIn("STOPPED at `front`", out)


class KilledRunHistory(unittest.TestCase):
    def test_old_verdict_is_not_copied_into_run_history(self):
        import pipeline
        tmp = Path(tempfile.mkdtemp())
        try:
            pid = "9999.10004v1"
            st = tmp / pid / "16_status" / "status.json"
            st.parent.mkdir(parents=True)
            st.write_text(json.dumps({"status": "ACCEPTED"}))
            old = time.time() - 3600
            os.utime(st, (old, old))
            with mock.patch.object(common, "OUTPUT_DIR", tmp):
                pipeline.finish(pid, datetime.now(timezone.utc), ["body", "status"], 3.0, "body (killed by SIGTERM)")
            line = json.loads((tmp / pid / "run_history.jsonl").read_text().splitlines()[-1])
            self.assertIsNone(line["status"])
        finally:
            shutil.rmtree(tmp)


# ---------------------------------------------------------------- 3.6
class AdviceMustHaveBeenSeen(Paper):
    def test_new_advice_is_not_accepted_unseen(self):
        replies = iter(['{"answer": "missing-word"}', '{"answer": "city"}', '{"answer": "city"}'])
        sent = []

        def gen(model, contents, config, report=None):
            sent.append(contents[-1] if len(contents) > 2 else None)
            return Resp(next(replies))

        def check(r):
            return {"missing-word": ["word 'Paris' missing"], "city": ["advice: city looks like a postal code"]}[r.answer]
        with mock.patch.object(llm, "generate", gen):
            out = self.ask(check=check)
        self.assertEqual(out.answer, "city")
        self.assertEqual(len(sent), 3)  # attempt 2's advice was new: asked once more
        self.assertIn("advice: city looks like a postal code", sent[2])


# ---------------------------------------------------------------- 3.7
class ReplayKey(Paper):
    def logged(self, payload, prompt, model=MODEL):
        import hashlib
        sha = hashlib.sha256(payload.encode()).hexdigest()[:16]
        self.log("2026-12-01T10-00-00.000Z_refs_01_x-a1_references",
                 {"status": "success", "model": model, "payload_sha256": sha},
                 **{"contents_01_prompt.txt": prompt + "\n", "contents_02_text.txt": payload + "\n",
                    "response_text.txt": '{"answer": "old"}'})
        return sha

    def test_another_model_is_not_replayed(self):
        prompt = llm.assemble("references").text
        sha = self.logged("P", prompt, model="gemini-3.6-flash")
        self.assertIsNone(llm.replay(self.pid, "references", sha, prompt, Reply, lambda r: [], model=MODEL))
        self.assertIsNotNone(llm.replay(self.pid, "references", sha, prompt, Reply, lambda r: [],
                                        model="gemini-3.6-flash"))

    def test_same_payload_other_prompt_is_not_replayed_even_with_renumber(self):
        sha = self.logged("P", "an older prompt")
        got = llm.replay(self.pid, "references", sha, "today's prompt", Reply, lambda r: [], payload="P",
                         renumber=re.compile(r"tab\d+"), model=MODEL)
        self.assertIsNone(got)


# ---------------------------------------------------------------- 3.8
class InvalidCaps(Paper):
    def test_nan_inf_negative_caps_refuse(self):
        for var in ("LATEX_JATS_MAX_USD_PER_PAPER", "LATEX_JATS_MAX_USD_PER_PAPER_RUN", "LATEX_JATS_MAX_USD_RUN"):
            for bad in ("nan", "inf", "-1", "lots"):
                with self.subTest(var=var, bad=bad), mock.patch.dict(os.environ, {var: bad, "LATEX_JATS_RUN_ID": "r"}):
                    with self.assertRaises(ledger.BudgetExceeded):
                        ledger.check_budget(self.pid, projected=0.01)

    def test_max_usd_flag(self):
        import argparse
        import pipeline
        self.assertEqual(pipeline._usd("3.0"), 3.0)
        for bad in ("nan", "inf", "-0.5"):
            with self.assertRaises(argparse.ArgumentTypeError):
                pipeline._usd(bad)


# ---------------------------------------------------------------- 3.10
class BackoffAndLeftovers(Paper):
    def test_no_sleep_after_the_last_attempt(self):
        def gen(model, contents, config, report=None):
            raise ValueError("bad request")  # not transient: no retry inside generate()
        with mock.patch.object(llm, "generate", gen), mock.patch.object(llm.time, "sleep") as sleep, \
                self.assertRaises(llm.ModelFailed):
            self.ask(max_attempts=3)
        self.assertEqual(sleep.call_count, 2)

    def test_unused_names_are_gone(self):
        import inspect
        self.assertFalse(hasattr(ledger, "DEFAULT_PAPER_RUN_CAP"))
        self.assertFalse(hasattr(ledger, "DEFAULT_RUN_CAP"))
        self.assertNotIn("model", inspect.signature(ledger.check_budget).parameters)

    def test_prices_schema_matches_the_code(self):
        schema = json.loads((SCRIPTS / "prices.json").read_text())["schema"]
        text = json.dumps(schema)
        self.assertNotIn("refuses to", text)
        self.assertNotIn("fails loudly", text)
        self.assertIn("batch_api", schema["models.<model>.batch_periods"])


# ---------------------------------------------------------------- 2.13
class HeadingRecallNotCompared(unittest.TestCase):
    def test_not_compared_is_a_reason(self):
        import status
        fid = {"checks": [{"check": "pdf_heading_recall", "ok": True,
                           "detail": "not compared: model calls off (9 pages, 2 calls)"}]}
        self.assertEqual(len(status.not_compared(fid)), 1)
        fid["checks"][0]["detail"] = "12 listed headings compared with the XML"
        self.assertEqual(status.not_compared(fid), [])

    @unittest.skipUnless((common.DATA_DIR / "output" / "2610.35037v1" / "16_status" / "status.json").exists(),
                         "sample paper not in data/output")
    def test_status_quarantines_a_paper_whose_recall_did_not_run(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            pid = "2610.35037v1"
            shutil.copytree(common.DATA_DIR / "output" / pid, tmp / pid)
            env = {**os.environ, "LATEX_JATS_OUTPUT": str(tmp), "LATEX_JATS_NO_MODEL": "1"}
            fpath = tmp / pid / "13_fidelity" / "fidelity.json"
            fid = json.loads(fpath.read_text())
            for c in fid["checks"]:
                if c["check"] == "pdf_heading_recall":
                    c["detail"] = "not compared: model calls off (9 pages, 2 calls)"
            fpath.write_text(json.dumps(fid))
            subprocess.run([sys.executable, "-B", str(SCRIPTS / "status.py"), pid], env=env,
                           capture_output=True, text=True, timeout=300)
            got = json.loads((tmp / pid / "16_status" / "status.json").read_text())
            self.assertEqual(got["status"], "QUARANTINED")
            self.assertTrue(any("pdf_heading_recall could not run" in r for r in got["reasons"]), got["reasons"])
        finally:
            shutil.rmtree(tmp)


# ---------------------------------------------------------------- 6.1
class KillSwitchInTests(unittest.TestCase):
    def test_no_module_pops_the_kill_switch_at_import(self):
        bad = [p.name for p in (SCRIPTS / "tests").glob("test_*.py")
               if re.search(r'os\.environ\.pop\(\s*["\']LATEX_JATS_NO_MODEL', p.read_text(encoding="utf-8"))]
        self.assertEqual(bad, [])


# ---------------------------------------------------------------- small design fixes
class SmallFixes(Paper):
    def test_two_threads_seed_once(self):
        self.log("old_front", {"step": "front", "model": MODEL, "timestamp": "2026-10-29T10:00:00Z",
                               "usage": {"input_tokens": 1000, "output_tokens": 20}})
        real = ledger.usd_for

        def slow(call, prices=None):
            time.sleep(0.2)
            return real(call, prices)
        with mock.patch.object(ledger, "usd_for", slow):
            threads = [threading.Thread(target=ledger.seed_if_missing, args=(self.pid,)) for _ in range(2)]
            for t in threads:
                t.start()
            for t in threads:
                t.join()
        self.assertEqual(sum(r["event"] == "seed" for r in ledger.entries(self.pid)), 1)

    def test_write_text_is_atomic(self):
        path = self.tmp / "report.html"
        common.write_text(path, "old")
        with self.assertRaises(UnicodeEncodeError):
            common.write_text(path, "new \ud800")  # fails while writing
        self.assertEqual(path.read_text(), "old")
        self.assertEqual([p.name for p in self.tmp.iterdir() if p.name.endswith(".tmp")], [])

    def test_interrupted_call_is_charged_its_projection(self):
        start = {"event": "start", "call_id": "k", "attempt": 1, "step": "front", "model": MODEL,
                 "est_input_tokens": 1000, "max_output_tokens": 65536, "at": "2026-12-01T10:00:00+00:00"}
        self.assertAlmostEqual(ledger.lost_estimate(start), (1000 * 0.75 + 65536 * 3.75) / 1e6, places=6)
        old = {k: v for k, v in start.items() if k != "max_output_tokens"}
        self.assertAlmostEqual(ledger.lost_estimate(old), (1000 * 0.75 + 4000 * 3.75) / 1e6, places=6)

    def test_overview_escapes_script_end(self):
        import overview
        st = self.dir / "16_status" / "status.json"
        st.parent.mkdir(parents=True)
        st.write_text(json.dumps({"status": "QUARANTINED", "reasons": ["bad </script><b>x"]}))
        (self.dir / f"{self.pid}.xml").write_text("<article/>")
        with mock.patch.object(overview, "OUTPUT_DIR", self.tmp), \
                mock.patch.object(overview, "OVERVIEW_DIR", self.tmp / "ov"), \
                mock.patch.object(overview, "status_file", lambda pid: self.tmp / pid / "16_status" / "status.json"):
            page = overview.write_overview().read_text()
        script = page.split("<script>", 1)[1]
        self.assertEqual(script.count("</script>"), 1)


if __name__ == "__main__":
    pytest.main([__file__])


class DefaultOutputCeiling(unittest.TestCase):
    """B1 (review 2026-12-14): a call without an explicit ceiling gets one from its thinking level and
    input size, so an in-flight small call is not charged as 65536 output tokens."""

    def test_small_call_is_far_below_the_global_maximum(self):
        from src import llm
        self.assertEqual(llm.default_output_ceiling("medium", 864), 24000 + 4096)
        self.assertLess(llm.default_output_ceiling("medium", 864), llm.MAX_OUTPUT_TOKENS // 2)

    def test_large_input_gets_room_and_high_thinking_keeps_the_maximum(self):
        from src import llm
        self.assertEqual(llm.default_output_ceiling("low", 20000), llm.MAX_OUTPUT_TOKENS)  # 12000 + 60000 is capped
        self.assertEqual(llm.default_output_ceiling("low", 10000), 12000 + 30000)
        self.assertEqual(llm.default_output_ceiling("high", 100), llm.MAX_OUTPUT_TOKENS)
