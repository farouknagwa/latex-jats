"""Stage 19 loads the packages the paper's own preamble loads (src/pdf_packages.py).

2610.35037v1 uses \\llbracket (stmaryrd): pandoc's template does not load that package, so
the PDF failed. Pure tests: extraction, filtering, fallback order. The LuaLaTeX test is
opt-in with the other PDF tests (LATEX_JATS_PDF_TESTS=1).
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from lxml import etree

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import preview  # noqa: E402
from src import pdf_packages as pp  # noqa: E402

ALL = lambda name: True  # noqa: E731  every package "installed"

SRC = r"""\documentclass[11pt]{article}
\usepackage[utf8]{inputenc}
\usepackage[margin=2.5cm]{geometry}   % layout
%\usepackage{tikz}
\usepackage{amsmath, amssymb, amsthm, stmaryrd}
\usepackage[numbers]{natbib} \RequirePackage{mathrsfs}
\usepackage{times}
\usepackage{iclr2015,nips14submit_e}
\usepackage{stmaryrd}
\usepackage[a=1,
   b=2]{xspace}
\begin{document}
\usepackage{bbm}
text 50\% \usepackage{dsfont}
\end{document}
"""


class ExtractionTest(unittest.TestCase):
    def test_reads_preamble_packages_in_order_with_options(self):
        got = pp.declared_packages(SRC)
        names = [n for n, _ in got]
        self.assertEqual(names, ["inputenc", "geometry", "amsmath", "amssymb", "amsthm", "stmaryrd", "natbib",
                                 "mathrsfs", "times", "iclr2015", "nips14submit_e", "stmaryrd", "xspace"])
        self.assertEqual(dict(got)["geometry"], "margin=2.5cm")
        self.assertEqual(dict(got)["xspace"], "a=1, b=2")  # options wrapped over two lines
        self.assertEqual(dict(got)["natbib"], "numbers")

    def test_commented_and_body_packages_are_ignored(self):
        names = [n for n, _ in pp.declared_packages(SRC)]
        for gone in ("tikz", "bbm", "dsfont"):
            self.assertNotIn(gone, names)

    def test_no_begin_document_means_no_packages(self):
        self.assertEqual(pp.declared_packages(r"\usepackage{stmaryrd}"), [])


class FilterTest(unittest.TestCase):
    def test_keeps_math_symbol_packages_drops_conflicting_ones(self):
        got = pp.source_packages(SRC, is_installed=ALL)
        self.assertEqual(got.loaded, [("stmaryrd", ""), ("mathrsfs", ""), ("xspace", "a=1, b=2")])
        skipped = dict(got.skipped)
        for name in ("inputenc", "geometry", "amsmath", "amssymb", "amsthm", "natbib", "times", "iclr2015",
                     "nips14submit_e"):
            self.assertIn(name, skipped, name)
        self.assertNotIn("stmaryrd", skipped)  # the second \usepackage{stmaryrd} is a duplicate, not a skip

    def test_not_installed_is_skipped_with_reason(self):
        got = pp.source_packages(r"\usepackage{stmaryrd}\usepackage{mypaperpkg}\begin{document}\end{document}",
                                 is_installed=lambda n: n == "stmaryrd")
        self.assertEqual(got.loaded, [("stmaryrd", "")])
        self.assertIn("not installed", dict(got.skipped)["mypaperpkg"])

    def test_header_text_and_determinism(self):
        got = pp.source_packages(SRC, is_installed=ALL)
        self.assertEqual(got.header(), r"\usepackage{stmaryrd}\usepackage{mathrsfs}\usepackage[a=1, b=2]{xspace}")
        self.assertEqual(got, pp.source_packages(SRC, is_installed=ALL))

    def test_odd_names_are_not_injected(self):
        got = pp.source_packages("\\usepackage{a#b}\\usepackage{ok}\\begin{document}\\end{document}", is_installed=ALL)
        self.assertEqual(got.names(), ["ok"])

    def test_sample_papers_with_installed_tex(self):
        if not shutil.which("kpsewhich"):
            self.skipTest("no kpsewhich")
        flat = ROOT / "data" / "output" / "2610.35037v1" / "01_sources" / "main_flat.tex"
        if not flat.is_file():
            self.skipTest("no data/output/2610.35037v1")
        got = pp.source_packages(flat.read_text(encoding="utf-8", errors="replace"))
        self.assertIn("stmaryrd", got.names())
        for gone in ("hyperref", "geometry", "frcursive", "tikz", "amsmath"):
            self.assertNotIn(gone, got.names())


def P(*names):
    return [(n, "") for n in names]


class FakeBuild:
    """A build that fails whenever a package of `bad` is in the list; logs `log_for(bad pkg)`."""

    def __init__(self, bad, log_for=lambda name: "! Undefined control sequence."):
        self.bad, self.log_for, self.calls = set(bad), log_for, []

    def __call__(self, pkgs):
        names = [n for n, _ in pkgs]
        self.calls.append(names)
        for n in names:
            if n in self.bad:
                return False, self.log_for(n)
        return True, ""


class LogNamedDropTest(unittest.TestCase):
    def test_log_shapes_that_name_a_package(self):
        cases = {
            "! LaTeX Error: File `frcursive.sty' not found.": "frcursive",
            "! LaTeX Error: Option clash for package mathrsfs.": None,  # "Option clash for package" needs the name
            "! Package stmaryrd Error: no such symbol": "stmaryrd",
            "! LaTeX Error: Unknown option `foo' for package `xspace'.": "xspace",
            "/usr/texlive/tex/latex/bbm/bbm.sty:12: Undefined control sequence.": "bbm",
        }
        for log, name in cases.items():
            for pkg in (name or "mathrsfs",):
                got = pp.mentions(log, pkg)
                self.assertTrue(got, (log, pkg))
        self.assertIsNone(pp.mentions("! Undefined control sequence.\nl.5 \\llbracket", "stmaryrd"))
        self.assertIsNone(pp.mentions("! Package amsmath Error: x", "ams"))  # whole names only

    def test_named_package_is_dropped_alone_and_the_rest_stay(self):
        build = FakeBuild({"b"}, lambda n: f"! LaTeX Error: File `{n}.sty' not found.")
        got = pp.isolate(P("a", "b", "c"), build)
        self.assertTrue(got.ok)
        self.assertEqual([n for n, _ in got.loaded], ["a", "c"])
        self.assertEqual([n for n, _ in got.dropped], ["b"])
        self.assertIn("not found", got.dropped[0][1])
        self.assertEqual(build.calls, [["a", "b", "c"], ["a", "c"]])  # 1 failed build + 1 retry

    def test_two_named_packages_in_one_log_both_go(self):
        build = FakeBuild({"a", "c"}, lambda n: f"! Package {n} Error: boom")
        # the fake reports the first bad package only; the second is named on the next round
        got = pp.isolate(P("a", "b", "c"), build)
        self.assertEqual([n for n, _ in got.loaded], ["b"])
        self.assertEqual(sorted(n for n, _ in got.dropped), ["a", "c"])

    def test_package_named_in_log_but_not_in_list_is_ignored(self):
        build = FakeBuild({"b"}, lambda n: "! Package amsmath Error: x")
        got = pp.isolate(P("a", "b", "c"), build)  # amsmath is not injected: one-by-one testing takes over
        self.assertTrue(got.ok)
        self.assertEqual([n for n, _ in got.dropped], ["b"])
        self.assertIn("fails when added", got.dropped[0][1])


class OneByOneTest(unittest.TestCase):
    def test_unnamed_failure_drops_only_the_culprit(self):
        for culprit in ("p0", "p3", "p5", "p7"):
            build = FakeBuild({culprit})
            names = [f"p{i}" for i in range(8)]
            got = pp.isolate(P(*names), build)
            self.assertTrue(got.ok, culprit)
            self.assertEqual([n for n, _ in got.dropped], [culprit])
            self.assertEqual([n for n, _ in got.loaded], [n for n in names if n != culprit])
            self.assertLessEqual(got.builds, pp.build_cap(8))

    def test_several_culprits_are_all_found_and_nothing_else_goes(self):
        names = [f"p{i}" for i in range(12)]
        bad = {"p1", "p6", "p7", "p11"}
        got = pp.isolate(P(*names), FakeBuild(bad))
        self.assertTrue(got.ok)
        self.assertEqual(sorted(n for n, _ in got.dropped), sorted(bad))
        self.assertEqual([n for n, _ in got.loaded], [n for n in names if n not in bad])

    def test_every_package_but_one_culprit_is_kept_even_with_many_packages(self):
        names = [f"p{i}" for i in range(30)]
        got = pp.isolate(P(*names), FakeBuild({"p17"}))
        self.assertEqual(len(got.loaded), 29)

    def test_single_package_culprit(self):
        got = pp.isolate(P("only"), FakeBuild({"only"}))
        self.assertTrue(got.ok)
        self.assertEqual(got.loaded, [])
        self.assertEqual([n for n, _ in got.dropped], ["only"])

    def test_needed_package_does_not_hide_the_culprit(self):
        """A paper needs stmaryrd (\\llbracket) and another package breaks the build: the empty
        list fails too, but with another error, so the culprit is still found."""
        class Build:
            def __call__(self, pkgs):
                names = [n for n, _ in pkgs]
                if "mathabx" in names:
                    return False, "! LaTeX Error: Command \\\\mathbb already defined.\nl.3 x"
                if "stmaryrd" not in names:
                    return False, "! Undefined control sequence.\nl.471 \\\\llbracket"
                return True, ""

        got = pp.isolate(P("amsxtra", "stmaryrd", "mathrsfs", "mathabx", "bbm"), Build())
        self.assertTrue(got.ok)
        self.assertEqual([n for n, _ in got.dropped], ["mathabx"])
        self.assertEqual([n for n, _ in got.loaded], ["amsxtra", "stmaryrd", "mathrsfs", "bbm"])

    def test_two_needed_packages_each_exposing_the_next_error_all_stay(self):
        """A fixes error e1 and exposes e2, B fixes e2: A looks guilty alone (new error) but
        the re-add pass brings it back, so nothing that works is lost."""
        class Build:
            def __call__(self, pkgs):
                names = {n for n, _ in pkgs}
                if "A" not in names:
                    return False, "! Undefined control sequence.\nl.1 \\\\e1"
                if "B" not in names:
                    return False, "! Undefined control sequence.\nl.2 \\\\e2"
                return True, ""

        got = pp.isolate(P("A", "B", "C"), Build())
        self.assertTrue(got.ok)
        self.assertEqual([n for n, _ in got.loaded], ["A", "B", "C"])
        self.assertEqual(got.dropped, [])

    def test_wrongly_blamed_package_returns_in_original_order(self):
        class Build:
            def __call__(self, pkgs):
                names = {n for n, _ in pkgs}
                if "bad" in names:
                    return False, "! LaTeX Error: boom.\nl.9 x"
                if "need1" not in names:
                    return False, "! Undefined control sequence.\nl.1 \\\\e1"
                return True, ""

        got = pp.isolate(P("z", "need1", "bad", "y"), Build())
        self.assertEqual([n for n, _ in got.loaded], ["z", "need1", "y"])
        self.assertEqual([n for n, _ in got.dropped], ["bad"])

    def test_failure_unrelated_to_packages_blames_none(self):
        class Always:
            calls = 0

            def __call__(self, pkgs):
                Always.calls += 1
                return False, "! Undefined control sequence."

        got = pp.isolate(P("a", "b", "c"), Always())
        self.assertFalse(got.ok)
        self.assertTrue(got.baseline_failed)
        self.assertEqual(got.dropped, [])
        self.assertEqual(Always.calls, 2)  # the full list, then the empty one: same first error

    def test_no_package_list_builds_gives_up_cleanly(self):
        class Build:  # every list fails, each with a different error: nothing to keep
            def __call__(self, pkgs):
                return False, f"! Error {len(pkgs)}.\nl.1 x"

        got = pp.isolate(P("a", "b"), Build())
        self.assertFalse(got.ok)
        self.assertEqual(got.loaded, [])


class BuildCapTest(unittest.TestCase):
    def test_cap_is_generous(self):
        self.assertGreaterEqual(pp.build_cap(10), 10 + 5)

    def test_cap_stops_the_isolation(self):
        build = FakeBuild({f"p{i}" for i in range(0, 20, 2)})
        got = pp.isolate(P(*[f"p{i}" for i in range(20)]), build, max_builds=7)
        self.assertFalse(got.ok)
        self.assertIn("build cap (7)", got.outcome)
        self.assertEqual(len(build.calls), 7)

    def test_default_cap_still_finds_half_of_twenty_packages_bad(self):
        build = FakeBuild({f"p{i}" for i in range(0, 20, 2)})
        got = pp.isolate(P(*[f"p{i}" for i in range(20)]), build)
        self.assertTrue(got.ok)
        self.assertEqual(len(got.loaded), 10)
        self.assertLessEqual(len(build.calls), pp.build_cap(20))


class PandocPdfIntegrationTest(unittest.TestCase):
    """preview.pandoc_pdf with a faked pandoc: packages first, isolation, then the old build."""

    def _run(self, fail_when, packages=("stmaryrd", "mathrsfs"), log="! Undefined control sequence."):
        src = ROOT / "data" / "output" / "1406.2661v1"
        if not (src / "1406.2661v1.xml").is_file():
            raise unittest.SkipTest("no data/output/1406.2661v1")
        seen = []
        with tempfile.TemporaryDirectory() as tmp:
            out_dir = Path(tmp) / "19_preview"
            out_dir.mkdir()
            files = src / "01_sources" / "files"
            root = etree.parse(str(src / "1406.2661v1.xml"),
                               etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot()

            def fake_run(cmd, *, cwd=None, timeout=None, env=None, extra_mounts=None,
                         pending_dir=None, stage=None, paper_id=None):
                header = next(c for c in cmd if c.startswith("header-includes="))
                have = tuple(n for n in packages if "\\usepackage{" + n + "}" in header)
                fonts = "mainfont=STIX Two Text" in cmd
                seen.append((have, fonts))
                if fail_when(have, fonts):
                    return subprocess.CompletedProcess(cmd, 1, "", log)
                # the build runs in an empty scratch folder, never in the preview folder (S1)
                self.assertNotEqual(Path(cwd).resolve(), out_dir.resolve())
                (Path(cwd) / "article.pdf").write_bytes(b"%PDF fake")
                return subprocess.CompletedProcess(cmd, 0, "", "")

            fixed = pp.SourcePackages(P(*packages), [("geometry", "layout")])
            buf = StringIO()
            with mock.patch.object(preview, "source_packages", return_value=fixed), \
                    mock.patch.object(preview, "run_command", side_effect=fake_run), redirect_stdout(buf):
                got = preview.build_pdf(root, out_dir, files)
            note = out_dir / "pdf_packages.json"
            return (got, seen, buf.getvalue(), json.loads(note.read_text()) if note.exists() else None,
                    (out_dir / "pandoc_pdf_error.txt").read_text() if (out_dir / "pandoc_pdf_error.txt").exists() else None)

    def test_all_packages_load(self):
        got, seen, text, note, err = self._run(lambda have, fonts: False)
        self.assertIsNotNone(got)
        self.assertEqual(seen, [(("stmaryrd", "mathrsfs"), True)])
        self.assertEqual(note["dropped"], [])
        self.assertEqual(note["filtered_out"][0]["package"], "geometry")
        self.assertNotIn("warning:", text)
        self.assertIsNone(err)

    def test_log_named_package_is_dropped_the_other_stays(self):
        got, seen, text, note, _err = self._run(
            lambda have, fonts: "mathrsfs" in have, log="! LaTeX Error: File `mathrsfs.sty' not found.")
        self.assertIsNotNone(got)
        self.assertEqual(seen, [(("stmaryrd", "mathrsfs"), True), (("stmaryrd",), True)])
        self.assertEqual([d["package"] for d in note["dropped"]], ["mathrsfs"])
        self.assertEqual([p[0] for p in note["loaded"]], ["stmaryrd"])
        self.assertIn("note: PDF built without mathrsfs", text)
        self.assertNotIn("warning:", text)

    def test_unnamed_failure_is_bisected(self):
        got, seen, _text, note, _err = self._run(lambda have, fonts: "stmaryrd" in have)
        self.assertIsNotNone(got)
        self.assertEqual([d["package"] for d in note["dropped"]], ["stmaryrd"])
        self.assertEqual([p[0] for p in note["loaded"]], ["mathrsfs"])

    def test_cap_then_old_build_without_packages(self):
        names = tuple(f"p{i}" for i in range(4))
        with mock.patch.object(pp, "build_cap", return_value=3):
            got, seen, text, note, _err = self._run(lambda have, fonts: bool(have), packages=names)
        self.assertIsNotNone(got)  # the old build, no packages, succeeds
        self.assertEqual(seen[-1], ((), True))
        self.assertIn("build cap", text)
        self.assertNotIn("warning:", text)
        self.assertFalse(note["loaded"])

    def test_packages_are_tried_without_stix(self):
        got, seen, text, note, _err = self._run(lambda have, fonts: fonts)
        self.assertIsNotNone(got)
        self.assertIn((("stmaryrd", "mathrsfs"), False), seen)
        self.assertTrue(note["loaded"])
        self.assertIn("without STIX Two", text)

    def test_everything_fails_ends_in_the_warning_path(self):
        got, seen, text, note, err = self._run(lambda have, fonts: True)
        self.assertIsNone(got)
        self.assertIn("warning: pandoc could not render", text)
        self.assertIn("fails the same way without the injected packages", err)
        self.assertIn("stmaryrd", err)  # the packages that were tried are recorded
        self.assertEqual(seen[-1], ((), False))  # last resort: no packages, no STIX fonts

    def test_no_stale_pdf_passes_for_a_failed_build(self):
        got, _seen, _text, _note, _err = self._run(lambda have, fonts: True)
        self.assertIsNone(got)


class LuaLatexTest(unittest.TestCase):
    def test_llbracket_builds_with_the_source_package(self):
        from src.tex_docker import daemon_available, run_command
        if os.environ.get("LATEX_JATS_PDF_TESTS") != "1" or not daemon_available():
            raise unittest.SkipTest("set LATEX_JATS_PDF_TESTS=1 (needs Docker TeX image)")
        flat = r"\usepackage{stmaryrd}\begin{document}\end{document}"
        header = preview.HEADER_INCLUDES + pp.source_packages(flat).header()
        with tempfile.TemporaryDirectory() as tmp:
            T = Path(tmp)
            (T / "m.md").write_text("Range $(i,j)\\in \\llbracket 1,k\\rrbracket^2$.\n", encoding="utf-8")
            run = run_command(
                ["pandoc", str(T / "m.md"), "-o", str(T / "m.pdf"),
                 "--pdf-engine=lualatex", "-V", "header-includes=" + header],
                cwd=T, timeout=300,
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            self.assertEqual((T / "m.pdf").read_bytes()[:4], b"%PDF")
            without = run_command(
                ["pandoc", str(T / "m.md"), "-o", str(T / "n.pdf"),
                 "--pdf-engine=lualatex", "-V", "header-includes=" + preview.HEADER_INCLUDES],
                cwd=T, timeout=300,
            )
            self.assertNotEqual(without.returncode, 0, "without the package the formula must fail (the bug)")


if __name__ == "__main__":
    unittest.main()
