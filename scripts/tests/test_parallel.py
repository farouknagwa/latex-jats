"""Concurrency: parallel merges equal sequential ones, the shared limiter, backoff, log names, pixel cap."""

from __future__ import annotations

import random
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.parallel import ordered_map  # noqa: E402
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


class OrderedMap(unittest.TestCase):
    def test_parallel_merge_equals_sequential(self):
        batches = [[f"t{b}_{i}" for i in range(random.randint(1, 10))] for b in range(23)]

        def one(job):
            n, batch = job
            time.sleep(random.uniform(0, 0.01))  # finish out of order
            return {t: {"batch": n, "value": t.upper()} for t in batch}

        def merged(workers):
            out = {}
            for part in ordered_map(one, list(enumerate(batches, start=1)), workers=workers):
                out.update(part)
            return out

        seq = merged(1)
        for _ in range(3):
            par = merged(15)
            self.assertEqual(list(par.items()), list(seq.items()))  # same keys, values and order

    def test_results_follow_input_order_and_errors(self):
        self.assertEqual(ordered_map(lambda x: x * 2, [3, 1, 2], workers=3), [6, 2, 4])
        with self.assertRaises(ZeroDivisionError):
            ordered_map(lambda x: 1 // (x - 2), [1, 2], workers=2)
        self.assertEqual(ordered_map(lambda x: 1 // (x - 2), [1, 2], workers=2, on_error=lambda x, e: "err"), [-1, "err"])


class LimiterAndBackoff(unittest.TestCase):
    def test_limiter_caps_in_flight_and_adapts(self):
        from src.llm import Limiter
        lim = Limiter(3)
        peak, active, lock = [0], [0], threading.Lock()

        def job(_):
            with lim:
                with lock:
                    active[0] += 1
                    peak[0] = max(peak[0], active[0])
                time.sleep(0.01)
                with lock:
                    active[0] -= 1

        ordered_map(job, range(20), workers=10)
        self.assertLessEqual(peak[0], 3)
        lim.throttled()
        self.assertEqual(lim.limit, 1)
        lim.recovered()
        lim.recovered()
        lim.recovered()
        self.assertEqual(lim.limit, 3)

    def test_rate_limit_detection_and_jitter(self):
        from src.llm import backoff_seconds, is_rate_limited
        self.assertTrue(is_rate_limited(RuntimeError("429 RESOURCE_EXHAUSTED quota")))
        self.assertFalse(is_rate_limited(ValueError("bad json")))
        waits = {backoff_seconds(3, 2, 60) for _ in range(20)}
        self.assertTrue(all(1 <= w <= 16 for w in waits))
        self.assertGreater(len(waits), 1)
        self.assertLessEqual(max(backoff_seconds(20, 2, 60) for _ in range(20)), 60)

    def test_generate_retries_rate_limits(self):
        from src import llm
        calls = []

        class Models:
            def generate_content(self, **kw):
                calls.append(1)
                if len(calls) < 3:
                    raise RuntimeError("429 RESOURCE_EXHAUSTED")
                return "ok"

        class Client:
            models = Models()

        old_client, old_sleep, old_conc = llm._client, llm.time.sleep, dict(llm._CONC)
        try:
            llm._client = Client()
            llm.time.sleep = lambda s: None
            self.assertEqual(llm.generate("m", ["x"], None), "ok")
            self.assertEqual(len(calls), 3)
        finally:
            llm._client, llm.time.sleep = old_client, old_sleep
            llm._CONC.update(old_conc)
            llm.LIMITER.limit = llm.LIMITER.maximum


class LogFolderNames(unittest.TestCase):
    def test_call_id_in_folder_and_step_last(self):
        from src.api_logger import ApiLogger
        with tempfile.TemporaryDirectory() as t:
            logger = ApiLogger(t)
            for attempt in (1, 1):
                logger.log("refs_01", "references", attempt, "gemini", "m", {}, 0.1, "success",
                           files={"a.txt": "x"}, extra={"call_id": "abc123"})
            names = sorted(p.name for p in (Path(t) / "00_api_call_logs").iterdir())
            self.assertEqual(len(names), 2)
            self.assertTrue(all("abc123-a1" in n and n.endswith("_references") for n in names), names)


class PixelCap(unittest.TestCase):
    def test_dpi_capped_below_pillow_limit(self):
        from package import MAX_PIXELS, capped_dpi
        self.assertEqual(capped_dpi(8.5, 11, 1200), 1200)
        for w, h in [(16, 16), (40, 30), (100, 100)]:
            d = capped_dpi(w, h, 1200)
            self.assertLessEqual(w * h * d * d, MAX_PIXELS * 1.01)
        from PIL import Image
        self.assertGreaterEqual(Image.MAX_IMAGE_PIXELS * 2, MAX_PIXELS)



class PackageFigurePool(unittest.TestCase):
    def test_parallel_conversion_equals_sequential(self):
        import tempfile
        from pathlib import Path
        from PIL import Image
        import package
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            for n in range(5):
                Image.new("RGB", (40 + n, 30), (n * 40, 0, 0)).save(d / f"f{n}.png")
            def run(tag, workers):
                jobs = [(i, f"f{i}.png", str(d / f"f{i}.png"), str(d / tag / f"{i:04d}")) for i in range(5)]
                res = package.convert_all(jobs, workers)
                return [(k, Path(r[0]).name, r[1], package.sha256(Path(r[0]))) for k, r in res.items()]
            self.assertEqual(run("seq", 1), run("par", 4))



class OneItemPerCall(unittest.TestCase):
    def test_batch_size_defaults_to_one(self):
        import body, formulas, validate
        from src.config import batch_size
        self.assertEqual((body.BATCH, formulas.BATCH, validate.GROUP), (1, 1, 1))
        self.assertEqual(batch_size("unknown_stage"), 1)

    def test_decide_raw_one_call_per_item_retry_alone_ordered(self):
        import random, threading, time
        from unittest import mock
        import body
        import src.llm as llm
        raw = [{"key": f"k{n:02d}", "kind": "inline", "text": f"word{n}"} for n in range(12)]
        calls, lock = [], threading.Lock()

        def fake_ask(pid, item, step, prompt_stage, payload, schema, check, model, thinking):
            keys = [r["key"] for r in raw if f"[{r['key']}]" in payload]
            time.sleep(random.random() / 50)  # finish out of order
            for attempt in (1, 2):
                text = "wrong" if keys == ["k05"] and attempt == 1 else f"word{int(keys[0][1:])}"
                reply = schema(decisions=[body.RawDecision(key=keys[0], action="text", value=text)])
                with lock:
                    calls.append((keys[0], attempt))
                if not check(reply):
                    return reply
            raise llm.ModelFailed("rejected twice")

        with mock.patch.object(llm, "ask", fake_ask):
            out = body.decide_raw("p", raw, ctx=None, model="gemini-3.8-flash", thinking="low")
        self.assertEqual(list(out), [r["key"] for r in raw])            # merged in item order
        self.assertEqual(sorted(k for k, a in calls if a == 2), ["k05"])  # only the rejected item retried
        self.assertEqual(len(calls), 13)


if __name__ == "__main__":
    unittest.main()
