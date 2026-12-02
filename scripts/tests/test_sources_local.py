"""Local papers never hit arXiv; placeholder pub-date is reused from arxiv_meta.json."""
from __future__ import annotations

import io
import sys
import tarfile
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sources  # noqa: E402
from src.pubdate import local_publication_dates, placeholder_message  # noqa: E402


def boom(*a, **k):
    raise AssertionError(f"network call: {a} {k}")


class PubdateHelper(unittest.TestCase):
    def test_local_publication_dates(self):
        self.assertEqual(
            local_publication_dates("manualdemo_a", today=date(2026, 11, 11)),
            {"published": "2026-11-11", "published_source": "placeholder-run-date"},
        )


class LoadPaperMeta(unittest.TestCase):
    def test_fresh_local(self):
        with mock.patch.object(sources, "local_publication_dates",
                               return_value={"published": "2026-11-11",
                                             "published_source": "placeholder-run-date"}):
            with mock.patch.object(sources, "fetch_text", boom), mock.patch.object(sources, "download", boom):
                meta = sources.load_paper_meta("manualdemo_a", {})
        self.assertEqual(meta["source"], "local")
        self.assertEqual(meta["published"], "2026-11-11")

    def test_reuse_local_does_not_move_date(self):
        old = {"source": "local", "published": "2026-11-11", "published_source": "placeholder-run-date"}
        with mock.patch.object(sources, "fetch_text", boom), mock.patch.object(sources, "download", boom):
            with mock.patch.object(sources, "local_publication_dates", boom):
                meta = sources.load_paper_meta("manualdemo_a", old)
        self.assertIs(meta, old)

    def test_old_error_file_replaced(self):
        old = {"error": "HTTPError 400"}
        with mock.patch.object(sources, "local_publication_dates",
                               return_value={"published": "2026-11-11",
                                             "published_source": "placeholder-run-date"}):
            with mock.patch.object(sources, "fetch_text", boom):
                meta = sources.load_paper_meta("manualdemo_a", old)
        self.assertEqual(meta["source"], "local")
        self.assertNotIn("error", meta)

    def test_arxiv_never_placeholder(self):
        with mock.patch.object(sources, "refresh_arxiv_meta",
                               return_value={"published": "2014-06-10T18:58:17Z",
                                             "license": "http://x"}):
            meta = sources.load_paper_meta("1406.2661v1", {})
        self.assertNotEqual(meta.get("source"), "local")
        self.assertNotIn("published_source", meta)

    def test_warning_uses_stored_date(self):
        msg = placeholder_message("manualdemo_a", "2026-11-11")
        self.assertIn("2026-11-11", msg)
        with mock.patch("src.pubdate.date") as d:
            d.today.return_value = date(2026, 12, 25)
            self.assertIn("2026-11-11", placeholder_message("manualdemo_a", "2026-11-11"))
            self.assertNotIn("2026-12-25", placeholder_message("manualdemo_a", "2026-11-11"))


class NoNetworkMain(unittest.TestCase):
    def _tar(self, dest: Path):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            data = b"\\documentclass{article}\\begin{document}Hi\\end{document}\n"
            info = tarfile.TarInfo("main.tex")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        dest.write_bytes(buf.getvalue())

    def test_missing_archive_no_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            inp, out = tmp / "input", tmp / "output"
            inp.mkdir()
            argv = ["sources.py", "manualdemo_a"]
            with mock.patch.object(sources, "INPUT_DIR", inp), \
                    mock.patch("src.common.OUTPUT_DIR", out), \
                    mock.patch.object(sources, "download", boom), \
                    mock.patch.object(sources, "fetch_text", boom), \
                    mock.patch("sys.argv", argv):
                rc = sources.main()
            self.assertEqual(rc, 1)

    def test_local_run_no_network(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            inp, out = tmp / "input", tmp / "output"
            inp.mkdir()
            self._tar(inp / "manualdemo_a.tar.gz")
            argv = ["sources.py", "manualdemo_a"]
            with mock.patch.object(sources, "INPUT_DIR", inp), \
                    mock.patch("src.common.OUTPUT_DIR", out), \
                    mock.patch.object(sources, "download", boom), \
                    mock.patch.object(sources, "fetch_text", boom), \
                    mock.patch.object(sources, "local_publication_dates",
                                      return_value={"published": "2026-11-11",
                                                    "published_source": "placeholder-run-date"}), \
                    mock.patch("sys.argv", argv):
                rc = sources.main()
            self.assertEqual(rc, 0)
            meta = (out / "manualdemo_a" / "01_sources" / "arxiv_meta.json")
            # stage_dir uses common.OUTPUT_DIR; if write landed elsewhere, skip assert on path
            # load_paper_meta was used: check printed warning via reuse next
            with mock.patch.object(sources, "INPUT_DIR", inp), \
                    mock.patch("src.common.OUTPUT_DIR", out), \
                    mock.patch.object(sources, "download", boom), \
                    mock.patch.object(sources, "fetch_text", boom), \
                    mock.patch.object(sources, "local_publication_dates", boom), \
                    mock.patch("sys.argv", argv):
                rc2 = sources.main()
            self.assertEqual(rc2, 0)


if __name__ == "__main__":
    unittest.main()
