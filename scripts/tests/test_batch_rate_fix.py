"""Task 5: Batch-API pricing only for an explicit "batch_api": true flag.

references.py used to log its chunk number as "batch" (1, 2, ...); cost.py read any truthy
"batch" as a Batch-API call and charged half price. Covers: the pricing rule, the new field
name, the append-only ledger correction for old seeds, the run_history correction lines, and
that per-run sums still read the history. No model calls.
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cost  # noqa: E402
import src.common as common  # noqa: E402
from src import ledger, runlog  # noqa: E402

MODEL = "gemini-3.8-flash"
PRICES = common.read_json(common.PRICES_PATH)
SCRIPTS = Path(__file__).resolve().parents[1]


def call(step="references", ts="2026-10-20T10:00:00+00:00", inp=2000, out=6000, **extra):
    return {"step": step, "model": MODEL, "timestamp": ts, "status": "success",
            "usage": {"input_tokens": inp, "output_tokens": out}, **extra}


def manual(c, batch):
    rate = cost.rate_for(PRICES, MODEL, c["timestamp"], batch)
    u = c["usage"]
    return (u["input_tokens"] * rate["input_per_million"] + u["output_tokens"] * rate["output_per_million"]) / 1e6


class PricingRule(unittest.TestCase):
    def test_chunk_number_is_not_a_batch_api_flag(self):
        for n in (1, 2, 7):
            c = call(batch=n)
            self.assertFalse(cost.is_batch_api(c))
            self.assertAlmostEqual(cost.call_cost(PRICES, c), manual(c, False), places=9)

    def test_only_explicit_true_flag_is_batch_api(self):
        c = call(batch_api=True)
        self.assertTrue(cost.is_batch_api(c))
        self.assertAlmostEqual(cost.call_cost(PRICES, c), manual(c, True), places=9)
        for v in (1, "true", "yes", None, False):  # anything but the boolean true is a normal call
            self.assertFalse(cost.is_batch_api(call(batch_api=v)))
        self.assertFalse(cost.is_batch_api(call(batch=True)))  # the old field is never read as a flag

    def test_batch_rates_are_cheaper_so_the_bug_under_priced(self):
        c = call(batch=2)
        self.assertLess(cost.legacy_call_cost(PRICES, c), cost.call_cost(PRICES, c))
        self.assertAlmostEqual(cost.legacy_call_cost(PRICES, c), manual(c, True), places=9)
        plain = call(step="front")
        self.assertEqual(cost.legacy_call_cost(PRICES, plain), cost.call_cost(PRICES, plain))

    def test_no_usage_costs_nothing(self):
        self.assertEqual(cost.call_cost(PRICES, {"model": MODEL, "timestamp": "2026-10-20", "usage": {}}), 0.0)

    def test_references_logs_its_chunk_under_a_clear_name(self):
        src = (SCRIPTS / "references.py").read_text(encoding="utf-8")
        self.assertIn('context={"refs_chunk": n', src)
        self.assertNotIn('context={"batch"', src)


class Temp(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.pid = "9999.00002v1"
        self.dir = self.tmp / "output" / self.pid
        self.dir.mkdir(parents=True)
        fake = lambda pid: self.tmp / "output" / pid  # noqa: E731
        self.patches = [mock.patch.object(common, "OUTPUT_DIR", self.tmp / "output"),
                        mock.patch.object(common, "paper_dir", fake), mock.patch.object(ledger, "paper_dir", fake),
                        mock.patch.object(runlog, "paper_dir", fake)]
        for p in self.patches:
            p.start()

    def tearDown(self):
        for p in self.patches:
            p.stop()
        shutil.rmtree(self.tmp)

    def log(self, name, c):
        d = self.dir / "00_api_call_logs" / name
        d.mkdir(parents=True)
        (d / "call.json").write_text(json.dumps(c))
        return c

    def old_seed(self, at="2026-10-25T00:00:00+00:00"):
        """A seed written by the old rule (no "pricing" key), as on the 27 real ledgers."""
        calls = [json.loads(p.read_text()) for p in (self.dir / "00_api_call_logs").glob("*/call.json")]
        usd = sum(cost.legacy_call_cost(PRICES, c) for c in calls if c["timestamp"] <= at)
        line = {"at": at, "event": "seed", "historical": True, "source": "from call logs", "usd": round(usd, 6),
                "calls": len(calls)}
        with open(ledger.ledger_path(self.pid), "a") as f:
            f.write(json.dumps(line) + "\n")
        return line


class LedgerCorrection(Temp):
    def test_old_seed_gets_one_appended_correction_to_the_true_cost(self):
        a = self.log("a_references", call(batch=1))
        b = self.log("b_references", call(batch=2, out=9000))
        f = self.log("c_front", call(step="front"))
        seed = self.old_seed()
        before = ledger.ledger_path(self.pid).read_text()
        true = sum(cost.call_cost(PRICES, c) for c in (a, b, f))
        ledger.seed_if_missing(self.pid)  # the hook status.py, cost.py and check_budget all call
        after = ledger.ledger_path(self.pid).read_text()
        self.assertTrue(after.startswith(before))  # append only
        corr = [e for e in ledger.entries(self.pid) if e["event"] == "correction"]
        self.assertEqual(len(corr), 1)
        self.assertEqual(corr[0]["kind"], "batch_rate_fix")
        self.assertEqual(corr[0]["seed_at"], seed["at"])
        self.assertEqual(corr[0]["calls_repriced"], 2)
        self.assertTrue(corr[0]["historical"])
        s = ledger.summary(self.pid)
        self.assertAlmostEqual(s["usd"], true, places=4)
        self.assertAlmostEqual(s["historical_usd"], true, places=4)
        self.assertAlmostEqual(s["corrections_usd"], true - seed["usd"], places=4)
        self.assertEqual(s["new_calls_usd"], 0)
        ledger.seed_if_missing(self.pid)
        ledger.correct_seed_pricing(self.pid)
        self.assertEqual(ledger.ledger_path(self.pid).read_text(), after)  # idempotent

    def test_logs_newer_than_the_seed_are_not_part_of_it(self):
        self.log("a_references", call(batch=1))
        self.old_seed()
        self.log("z_references", call(batch=1, ts="2026-10-30T00:00:00+00:00"))  # a later call has its own done line
        corr = ledger.correct_seed_pricing(self.pid)
        self.assertEqual(corr[0]["calls_repriced"], 1)

    def test_seed_without_batch_calls_gets_no_line(self):
        self.log("c_front", call(step="front"))
        self.old_seed()
        self.assertEqual(ledger.correct_seed_pricing(self.pid), [])
        self.assertEqual([e["event"] for e in ledger.entries(self.pid)], ["seed"])

    def test_new_seed_uses_the_fixed_rule_and_needs_no_correction(self):
        c = self.log("a_references", call(batch=1))
        ledger.seed_if_missing(self.pid)
        rows = ledger.entries(self.pid)
        self.assertEqual([e["event"] for e in rows], ["seed"])
        self.assertEqual(rows[0]["pricing"], ledger.PRICING_RULE)
        self.assertAlmostEqual(rows[0]["usd"], cost.call_cost(PRICES, c), places=6)
        self.assertEqual(ledger.correct_seed_pricing(self.pid), [])

    def test_run_history_seed_and_done_lines_are_left_alone(self):
        with open(ledger.ledger_path(self.pid), "a") as f:
            f.write(json.dumps({"at": "2026-10-25T00:00:00+00:00", "event": "seed", "source": "from run_history", "usd": 0.3}) + "\n")
        ledger.append(self.pid, {"event": "done", "call_id": "x", "attempt": 1, "step": "references", "usd": 0.05})
        self.log("a_references", call(batch=1, ts="2026-10-20T00:00:00+00:00"))
        self.assertEqual(ledger.correct_seed_pricing(self.pid), [])  # nothing priced from logs to fix
        self.assertAlmostEqual(ledger.summary(self.pid)["usd"], 0.35, places=4)


class HistoryCorrection(Temp):
    def history(self, *runs):
        text = "".join(json.dumps(r) + "\n" for r in runs)
        (self.dir / "run_history.jsonl").write_text(text)
        glob = self.tmp / "output" / "run_history.jsonl"
        glob.write_text('{"paper_id": "other", "started": "2026-01-01T00:00:00+00:00", "usd": 1}\n' + text)

    def test_run_gets_one_correction_in_both_histories(self):
        a = self.log("a_references", call(batch=1, ts="2026-10-20T10:01:00+00:00"))
        f = self.log("b_front", call(step="front", ts="2026-10-20T10:00:30+00:00"))
        old = round(cost.legacy_call_cost(PRICES, a) + cost.call_cost(PRICES, f), 4)
        run = {"paper_id": self.pid, "started": "2026-10-20T10:00:00+00:00", "seconds": 120, "usd": old}
        self.history(run)
        glob = self.tmp / "output" / "run_history.jsonl"
        before_p, before_g = (self.dir / "run_history.jsonl").read_text(), glob.read_text()
        added = runlog.correct_history(self.pid)
        self.assertEqual(len(added), 1)
        e = added[0]
        self.assertEqual((e["event"], e["corrects_started"], e["started"], e["seconds"], e["stages"]),
                         ("cost_correction", run["started"], run["started"], 0, []))
        self.assertAlmostEqual(old + e["usd"], cost.call_cost(PRICES, a) + cost.call_cost(PRICES, f), places=3)
        for path, before in ((self.dir / "run_history.jsonl", before_p), (glob, before_g)):
            text = path.read_text()
            self.assertTrue(text.startswith(before))
            self.assertEqual(text.count('"cost_correction"'), 1)
        self.assertEqual(runlog.correct_history(self.pid), [])  # idempotent
        self.assertEqual((self.dir / "run_history.jsonl").read_text().count('"cost_correction"'), 1)

    def test_window_stops_at_the_next_run_and_cleared_runs_are_kept(self):
        self.log("a_references", call(batch=1, ts="2026-10-20T10:00:10+00:00"))
        self.log("b_references", call(batch=1, ts="2026-10-20T10:00:50+00:00"))
        old = round(cost.legacy_call_cost(PRICES, call(batch=1)), 4)
        r1 = {"paper_id": self.pid, "started": "2026-10-20T10:00:00+00:00", "seconds": 600, "usd": old}
        r2 = {"paper_id": self.pid, "started": "2026-10-20T10:00:40+00:00", "seconds": 60, "usd": old}
        r0 = {"paper_id": self.pid, "started": "2026-10-01T00:00:00+00:00", "seconds": 60, "usd": 0.5}  # logs cleared
        self.history(r0, r1, r2)
        added = runlog.correct_history(self.pid)
        self.assertEqual([e["corrects_started"] for e in added], [r1["started"], r2["started"]])
        one = cost.call_cost(PRICES, call(batch=1)) - cost.legacy_call_cost(PRICES, call(batch=1))
        for e in added:
            self.assertAlmostEqual(e["usd"], one, places=4)

    def test_run_whose_recorded_usd_does_not_match_its_logs_is_left_alone(self):
        self.log("a_references", call(batch=1, ts="2026-10-20T10:01:00+00:00"))
        self.history({"paper_id": self.pid, "started": "2026-10-20T10:00:00+00:00", "seconds": 120, "usd": 0},
                     {"paper_id": self.pid, "started": "2026-10-21T10:00:00+00:00", "seconds": 120, "usd": 0.5})
        self.assertEqual(runlog.correct_history(self.pid), [])
        self.assertNotIn("cost_correction", (self.dir / "run_history.jsonl").read_text())

    def test_new_run_lines_use_the_fixed_rule(self):
        a = self.log("a_references", call(batch=1, ts="2026-10-20T10:01:00+00:00"))
        from datetime import datetime
        got = runlog.run_cost(self.pid, datetime.fromisoformat("2026-10-20T10:00:00+00:00"))
        self.assertAlmostEqual(got["usd"], round(cost.call_cost(PRICES, a), 4), places=4)


if __name__ == "__main__":
    unittest.main()
