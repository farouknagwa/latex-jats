"""doi.query: bounded retry with backoff for Crossref 429 / 5xx / timeouts (mocked HTTP, no network)."""
from __future__ import annotations

import io
import json
import socket
import sys
import time
import unittest
import urllib.error
from concurrent.futures import ThreadPoolExecutor
from email.message import Message
from email.utils import format_datetime
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import doi  # noqa: E402

ITEMS = [{"DOI": "10.1000/x", "title": ["T"]}]


class _Resp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def ok():
    return _Resp(json.dumps({"message": {"items": ITEMS}}).encode())


def http(code, retry_after=None):
    hdrs = Message()
    if retry_after is not None:
        hdrs["Retry-After"] = retry_after
    return urllib.error.HTTPError("https://api.crossref.org/works", code, "x", hdrs, None)


class FakeNet:
    def __init__(self, *events):
        self.events = list(events)
        self.calls = 0

    def __call__(self, req, timeout=None):
        self.calls += 1
        ev = self.events.pop(0)
        if isinstance(ev, BaseException):
            raise ev
        return ev()


class QueryRetry(unittest.TestCase):
    def run_query(self, *events, cfg=None):
        net, sleeps = FakeNet(*events), []
        with mock.patch.object(doi.urllib.request, "urlopen", net), \
                mock.patch.object(doi.time, "sleep", sleeps.append), \
                mock.patch.object(doi.random, "uniform", lambda a, b: 0.0), \
                mock.patch.dict(doi.CFG, cfg or {}, clear=False):
            try:
                return doi.query("Some title"), net, sleeps, None
            except Exception as error:  # noqa: BLE001
                return None, net, sleeps, error

    def test_429_then_success_backs_off_exponentially(self):
        items, net, sleeps, err = self.run_query(http(429), http(429), ok)
        self.assertIsNone(err)
        self.assertEqual(items, ITEMS)
        self.assertEqual(net.calls, 3)
        self.assertEqual(sleeps, [2.0, 4.0])

    def test_retry_after_seconds_is_honoured(self):
        items, _net, sleeps, err = self.run_query(http(429, "7"), ok)
        self.assertEqual(items, ITEMS)
        self.assertEqual(sleeps, [7.0])

    def test_retry_after_http_date_is_honoured(self):
        when = format_datetime(datetime.now(timezone.utc) + timedelta(seconds=30), usegmt=True)
        _items, _net, sleeps, _err = self.run_query(http(503, when), ok)
        self.assertEqual(len(sleeps), 1)
        self.assertTrue(25 <= sleeps[0] <= 30, sleeps)

    def test_wait_is_capped(self):
        _items, _net, sleeps, _err = self.run_query(http(429, "999"), ok, cfg={"max_wait_seconds": 60})
        self.assertEqual(sleeps, [60.0])

    def test_5xx_and_timeouts_are_retried(self):
        items, net, sleeps, err = self.run_query(
            http(502), urllib.error.URLError(socket.timeout("timed out")), TimeoutError("slow"), ok)
        self.assertIsNone(err)
        self.assertEqual(items, ITEMS)
        self.assertEqual(net.calls, 4)
        self.assertEqual(sleeps, [2.0, 4.0, 8.0])

    def test_other_4xx_is_not_retried(self):
        _items, net, sleeps, err = self.run_query(http(404), ok)
        self.assertIsInstance(err, urllib.error.HTTPError)
        self.assertEqual(net.calls, 1)
        self.assertEqual(sleeps, [])

    def test_bounded_then_raises_with_attempt_count(self):
        _items, net, sleeps, err = self.run_query(*[http(429)] * 6, cfg={"max_attempts": 6})
        self.assertIsInstance(err, urllib.error.HTTPError)
        self.assertEqual(err.code, 429)
        self.assertEqual(net.calls, 6)
        self.assertEqual(len(sleeps), 5)
        self.assertEqual(getattr(err, "crossref_attempts", None), 6)

    def test_query_serializes_across_threads(self):
        order = []

        def urlopen(req, timeout=None):
            order.append("in")
            time.sleep(0.05)
            order.append("out")
            return ok()

        with mock.patch.object(doi.urllib.request, "urlopen", urlopen), \
                mock.patch.object(doi.time, "sleep"):
            with ThreadPoolExecutor(max_workers=2) as pool:
                f1 = pool.submit(doi.query, "one")
                f2 = pool.submit(doi.query, "two")
                f1.result()
                f2.result()
        self.assertEqual(order, ["in", "out", "in", "out"])


if __name__ == "__main__":
    unittest.main()
