"""Regression (1609.02907v4): `--tar data/input/<id>.tar.gz` is the destination itself;
sources.py crashed with shutil.SameFileError instead of using it.

Also: macOS AppleDouble `._*` / `.DS_Store` / `__MACOSX` members are skipped on extract.
"""
import io
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sources import copy_archive, is_macos_metadata, safe_extract  # noqa: E402


class CopyArchive(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        (self.d / "input").mkdir()
        self.archive = self.d / "input" / "x.tar.gz"

    def tearDown(self):
        self.tmp.cleanup()

    def test_same_file_is_not_copied(self):
        self.archive.write_bytes(b"data")
        self.assertFalse(copy_archive(self.archive, self.archive))
        self.assertEqual(self.archive.read_bytes(), b"data")

    def test_same_file_by_other_spelling(self):
        self.archive.write_bytes(b"data")
        other = self.d / "input" / ".." / "input" / "x.tar.gz"
        self.assertFalse(copy_archive(other, self.archive))
        self.assertEqual(self.archive.read_bytes(), b"data")

    def test_same_file_via_symlink(self):
        self.archive.write_bytes(b"data")
        link = self.d / "link.tar.gz"
        link.symlink_to(self.archive)
        self.assertFalse(copy_archive(link, self.archive))
        self.assertEqual(self.archive.read_bytes(), b"data")

    def test_other_file_is_copied(self):
        src = self.d / "elsewhere.tar.gz"
        src.write_bytes(b"new")
        self.archive.write_bytes(b"old")
        self.assertTrue(copy_archive(src, self.archive))
        self.assertEqual(self.archive.read_bytes(), b"new")

    def test_copied_when_destination_missing(self):
        src = self.d / "elsewhere.tar.gz"
        src.write_bytes(b"new")
        self.assertTrue(copy_archive(src, self.archive))
        self.assertEqual(self.archive.read_bytes(), b"new")

    def test_missing_source_still_fails(self):
        with self.assertRaises(FileNotFoundError):
            copy_archive(self.d / "nope.tar.gz", self.archive)


class MacOSMetadata(unittest.TestCase):
    def test_is_macos_metadata(self):
        self.assertTrue(is_macos_metadata("._fig.png"))
        self.assertTrue(is_macos_metadata("._main.tex"))
        self.assertTrue(is_macos_metadata(".DS_Store"))
        self.assertTrue(is_macos_metadata("__MACOSX"))
        self.assertTrue(is_macos_metadata("__MACOSX/x"))
        self.assertTrue(is_macos_metadata("figs/._a.png"))
        self.assertFalse(is_macos_metadata("main.tex"))
        self.assertFalse(is_macos_metadata("fig.png"))
        self.assertFalse(is_macos_metadata(".hidden.tex"))

    def test_safe_extract_skips_macos(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            def add(name: str, data: bytes | None, directory: bool = False):
                info = tarfile.TarInfo(name)
                if directory:
                    info.type = tarfile.DIRTYPE
                    info.mode = 0o755
                    tar.addfile(info)
                    return
                payload = io.BytesIO(data or b"")
                info.size = len(data or b"")
                tar.addfile(info, payload)

            add("main.tex", b"\\documentclass{article}\\begin{document}x\\end{document}")
            add("fig.png", b"\x89PNG")
            add("._fig.png", b"appledouble")
            add("._main.tex", b"appledouble")
            add(".DS_Store", b"ds")
            add("__MACOSX", None, directory=True)
            add("__MACOSX/x", b"junk")
        buf.seek(0)
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "paper.tar.gz"
            archive.write_bytes(buf.getvalue())
            dest = Path(tmp) / "out"
            dest.mkdir()
            names = safe_extract(archive, dest)
            self.assertEqual(sorted(names), ["fig.png", "main.tex"])
            on_disk = sorted(p.relative_to(dest).as_posix() for p in dest.rglob("*") if p.is_file())
            self.assertEqual(on_disk, ["fig.png", "main.tex"])
            self.assertFalse((dest / "__MACOSX").exists())

class UnpackLimitFromConfigTests(unittest.TestCase):
    def test_limit_comes_from_config_json(self):
        import json
        import sources
        from src.config import CONFIG_PATH
        mb = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))["max_unpacked_mb"]
        self.assertEqual(sources.MAX_UNPACKED_BYTES, mb << 20)
        self.assertEqual(mb, 2048)


if __name__ == "__main__":
    unittest.main()


