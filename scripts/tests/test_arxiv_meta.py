"""S7: arXiv license fetch split, reuse rule, is_arxiv_id, status warnings."""
from __future__ import annotations

import io
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sources  # noqa: E402
import status  # noqa: E402
from src.common import STAGE_DIRS, is_arxiv_id  # noqa: E402

ATOM = (
    b'<?xml version="1.0"?>'
    b'<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom">'
    b"<entry><id>http://arxiv.org/abs/1409.0473v7</id>"
    b"<published>2014-09-01T16:33:02Z</published>"
    b"<updated>2016-05-19T21:53:22Z</updated>"
    b"<title>Neural Machine Translation</title>"
    b"<author><name>Dzmitry Bahdanau</name></author>"
    b'<arxiv:primary_category term="cs.CL"/>'
    b'<category term="cs.CL"/>'
    b"</entry></feed>"
)
OAI_OK = b"<license>http://arxiv.org/licenses/nonexclusive-distrib/1.0/</license>"
OAI_EMPTY = b"<record><metadata><arXiv></arXiv></metadata></record>"
LICENSE = "http://arxiv.org/licenses/nonexclusive-distrib/1.0/"


class IsArxivId(unittest.TestCase):
    def test_ids(self):
        self.assertTrue(is_arxiv_id("1406.2661v1"))
        self.assertTrue(is_arxiv_id("1406.2661v1_tag"))
        self.assertTrue(is_arxiv_id("hep-th/9901001"))
        self.assertFalse(is_arxiv_id("manualdemo_a"))


class FetchTextRetry(unittest.TestCase):
    def test_timeout_then_ok(self):
        calls = {"n": 0}

        def fake_urlopen(request, timeout=60):
            calls["n"] += 1
            if calls["n"] == 1:
                raise TimeoutError("The read operation timed out")
            return mock.MagicMock(__enter__=lambda s: s, __exit__=mock.Mock(return_value=False),
                                  read=lambda: b"ok")

        with mock.patch("urllib.request.urlopen", fake_urlopen), mock.patch("time.sleep"):
            self.assertEqual(sources.fetch_text("https://example.test/x"), b"ok")
        self.assertEqual(calls["n"], 2)


class ArxivMeta(unittest.TestCase):
    def test_atom_ok_oai_timeout(self):
        def fake_fetch(url):
            if "api/query" in url:
                return ATOM
            raise TimeoutError("The read operation timed out")

        with mock.patch.object(sources, "fetch_text", fake_fetch):
            meta = sources.arxiv_metadata("1409.0473v7")
        self.assertEqual(meta.get("published"), "2014-09-01T16:33:02Z")
        self.assertIsNone(meta.get("license"))
        self.assertIn("TimeoutError", meta.get("license_error", ""))
        self.assertNotIn("error", meta)

    def test_reuse_1409_shape_fetches_license_only(self):
        old = {"published": "2014-09-01T16:33:02Z", "title": "NMT",
               "error": "TimeoutError: The read operation timed out"}
        calls = []

        def fake_fetch(url):
            calls.append(url)
            if "oai2" in url:
                return OAI_OK
            raise AssertionError(f"unexpected {url}")

        with mock.patch.object(sources, "fetch_text", fake_fetch):
            meta = sources.refresh_arxiv_meta("1409.0473v7", old)
        self.assertTrue(any("oai2" in u for u in calls))
        self.assertFalse(any("api/query" in u for u in calls))
        self.assertEqual(meta["title"], "NMT")
        self.assertEqual(meta["license"], LICENSE)
        self.assertNotIn("error", meta)
        self.assertNotIn("license_error", meta)

    def test_quiet_empty_body_is_retried(self):
        old = {"published": "2014-09-01T16:33:02Z", "license": None}
        called = {"n": 0}

        def fake_fetch(url):
            called["n"] += 1
            if "oai2" in url:
                return OAI_OK
            raise AssertionError(url)

        with mock.patch.object(sources, "fetch_text", fake_fetch):
            meta = sources.refresh_arxiv_meta("1409.0473v7", old)
        self.assertEqual(called["n"], 1)
        self.assertEqual(meta["license"], LICENSE)

    def test_both_ok_no_fetch(self):
        old = {"published": "2014-06-10T18:58:17Z", "license": LICENSE}

        def boom(url):
            raise AssertionError("must not fetch")

        with mock.patch.object(sources, "fetch_text", boom):
            meta = sources.refresh_arxiv_meta("1406.2661v1", old)
        self.assertIs(meta, old)


class StatusWarnings(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        patches = [
            mock.patch.object(status, "paper_dir", lambda pid: self.root / pid),
            mock.patch.object(status, "final_xml_sha256", lambda pid: "abc"),
            mock.patch("package.verify", lambda pid: []),
            mock.patch.object(status, "failed_calls", lambda pid: ([], [])),
            mock.patch("src.ledger.seed_if_missing", lambda pid: None),
            mock.patch("src.ledger.summary", lambda pid: {
                "usd": 0, "cap_usd": 1, "historical_usd": 0, "corrections_usd": 0,
                "historical_source": None, "new_calls_usd": 0, "calls": 0, "lost_calls": 0,
            }),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def _write(self, pid, arxiv):
        root = self.root / pid
        sha = "abc"
        for stage, name, data in (
            ("fidelity", "fidelity.json", {"passed": True, "checks": [{"ok": True}], "xml_sha256": sha}),
            ("validate", "validation.json", {"valid": True, "xml_sha256": sha}),
            ("pmc_style", "pmc_style.json", {"errors": [], "checker_ran": True, "xml_sha256": sha}),
            ("sources", "arxiv_meta.json", arxiv),
            ("package", "manifest.json", {"problems": []}),
        ):
            path = root / STAGE_DIRS[stage] / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(data))
        (root / f"{pid}.xml").write_text("<article/>")

    def test_arxiv_without_license_warns_keeps_accepted(self):
        pid = "1409.0473v7"
        self._write(pid, {"published": "2014-09-01T16:33:02Z", "license": None,
                          "license_error": "TimeoutError: x"})
        result = status.decide(pid)
        self.assertEqual(result["status"], "ACCEPTED")
        self.assertTrue(result.get("warnings"))
        self.assertTrue(any("no license" in w for w in result["warnings"]))
        self.assertFalse(any("no license" in r for r in result["reasons"]))

    def test_non_arxiv_no_license_warning(self):
        pid = "manualdemo_a"
        self._write(pid, {"source": "local", "published": "2026-11-11"})
        result = status.decide(pid)
        self.assertEqual(result["status"], "ACCEPTED")
        warns = result.get("warnings") or []
        self.assertFalse(any("no license" in w for w in warns))
        self.assertTrue(any("placeholder" in w for w in warns))

    def test_paper_without_warnings_has_no_key(self):
        pid = "1406.2661v1"
        self._write(pid, {"published": "2014-06-10T18:58:17Z", "license": LICENSE})
        result = status.decide(pid)
        self.assertEqual(result["status"], "ACCEPTED")
        self.assertNotIn("warnings", result)

    def test_main_prints_warning(self):
        pid = "1409.0473v7"
        self._write(pid, {"published": "2014-09-01T16:33:02Z"})
        buf = io.StringIO()
        with mock.patch("sys.argv", ["status.py", pid]), mock.patch("sys.stdout", buf), \
                mock.patch.object(status, "write_json"), mock.patch("package.stamp"):
            status.main()
        self.assertIn("WARNING:", buf.getvalue())


if __name__ == "__main__":
    unittest.main()
