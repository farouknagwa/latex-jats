"""Issue 5: simple macros defined only in a loaded local .sty file."""
from __future__ import annotations

import json
import os
import shutil
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import inventory  # noqa: E402
import latex_digest as digest_stage  # noqa: E402
from fidelity import check_sty_macros  # noqa: E402
from normalize import Tokens, protect  # noqa: E402
from src import stymacros, texutil  # noqa: E402
from src.stymacros import apply_sty_macros, loaded_local_styles, sty_macros  # noqa: E402
from src.texutil import Macro, collect_macros  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402

MYMACROS = r"""
\newcommand{\R}{\mathbb{R}}
\DeclareMathOperator*{\argmin}{arg\,min}
\newcommand{\norm}[1]{\left\lVert#1\right\rVert}
\def\section{\@startsection{section}{1}{\z@}{-2ex}{1ex}{\large}}
\renewcommand\normalsize{\@setsize\normalsize{10pt}}
\def\@foo{x}
\makeatletter
\def\@bar{y}
\makeatother
\newcommand{\unused}{u}
\newcommand{\shadow}{sty}
"""

CVPR_ONEDOT = r"""
\DeclareRobustCommand\onedot{\futurelet\@let@token\@onedot}
\def\@onedot{\ifx\@let@token.\else.\null\fi\xspace}
\def\eg{\emph{e.g}\onedot}
\def\ie{\emph{i.e}\onedot}
\def\vs{\emph{vs}\onedot}
"""

NIPS14 = Path(__file__).resolve().parents[2] / "data/output/1406.2661v1/01_sources/files/nips14submit_e.sty"


def _flat(body: str, pkgs: str = "mymacros") -> str:
    return (
        "\\documentclass{article}\n"
        f"\\usepackage{{{pkgs}}}\n"
        "\\begin{document}\n"
        f"{body}\n"
        "\\end{document}\n"
    )


class StyHelper(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.files = self.tmp / "files"
        self.files.mkdir()
        (self.files / "mymacros.sty").write_text(MYMACROS)
        (self.files / "other.sty").write_text(r"\newcommand{\SECRET}{nope}")
        (self.files / "inner.sty").write_text(r"\newcommand{\Z}{\mathbb{Z}}")
        (self.files / "mymacros.sty").write_text(MYMACROS + "\n\\RequirePackage{inner}\n")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_accepted_and_rejections(self):
        flat = _flat(r"$x \in \R$ $\argmin_x f$ $\norm{v}$ \shadow")
        flat = flat.replace("\\begin{document}", "\\newcommand{\\shadow}{tex}\n\\begin{document}")
        acc, report = sty_macros(flat, self.files)
        self.assertEqual(set(acc), {"R", "argmin", "norm"})
        names = {u["name"]: u for u in report["used"]}
        self.assertNotIn("unused", names)
        self.assertGreaterEqual(report["unused_count"], 1)
        self.assertIn("shadow", names)
        self.assertIn("defined in the paper's .tex", names["shadow"]["reason"])
        self.assertTrue("section" not in acc)
        self.assertTrue("normalsize" not in acc)
        self.assertTrue(not any(n.startswith("@") or n == "@foo" for n in acc))

    def test_unloaded_sty_ignored(self):
        acc, report = sty_macros(_flat(r"$x \in \R$"), self.files)
        self.assertNotIn("SECRET", acc)
        self.assertNotIn("other.sty", report["styles"])

    def test_requirepackage_and_loop(self):
        (self.files / "inner.sty").write_text(r"\newcommand{\Z}{\mathbb{Z}}\RequirePackage{inner}")
        acc, _ = sty_macros(_flat(r"$x \in \Z$"), self.files)
        self.assertIn("Z", acc)

    def test_conflict(self):
        (self.files / "a.sty").write_text(r"\newcommand{\R}{\mathbb{R}}")
        (self.files / "b.sty").write_text(r"\newcommand{\R}{\mathbf{R}}")
        acc, report = sty_macros(_flat(r"$x \in \R$", "a,b"), self.files)
        self.assertNotIn("R", acc)
        reasons = " ".join(u.get("reason", "") for u in report["used"])
        self.assertIn("conflicting", reasons)

    def test_body_with_def_rejected(self):
        (self.files / "mymacros.sty").write_text(r"\newcommand{\bad}{\newcommand{\x}{y}}")
        acc, report = sty_macros(_flat(r"\bad"), self.files)
        self.assertNotIn("bad", acc)
        self.assertTrue(any("defines" in (u.get("reason") or "") for u in report["used"]))


class OnedotCvpr(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.files = self.tmp / "files"
        self.files.mkdir()
        (self.files / "cvpr.sty").write_text(CVPR_ONEDOT)

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def test_eg_ie_vs(self):
        flat = _flat(r"\eg, Caffe. \eg. \eg the", "cvpr")
        acc, report = sty_macros(flat, self.files)
        self.assertIn("eg", acc)
        got = apply_sty_macros(r"\eg, Caffe \eg. \eg the", acc)
        self.assertEqual(got, r"\emph{e.g}., Caffe \emph{e.g}. \emph{e.g}. the")

    def test_modified_onedot_rejected(self):
        (self.files / "cvpr.sty").write_text(
            r"\DeclareRobustCommand\onedot{.}\def\eg{\emph{e.g}\onedot}"
        )
        acc, report = sty_macros(_flat(r"\eg, Caffe", "cvpr"), self.files)
        self.assertNotIn("eg", acc)


class Nips14Empty(unittest.TestCase):
    def test_structural_only(self):
        if not NIPS14.is_file():
            self.skipTest("nips14submit_e.sty not in the 1406 output")
        tmp = Path(tempfile.mkdtemp())
        try:
            files = tmp / "files"
            files.mkdir()
            shutil.copy(NIPS14, files / "nips14submit_e.sty")
            flat = _flat("\\section{Intro} {\\small text}", "nips14submit_e")
            acc, _ = sty_macros(flat, files)
            self.assertEqual(acc, {})
        finally:
            shutil.rmtree(tmp)


class NormalizeSty(unittest.TestCase):
    def test_math_and_tex_wins(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            files = tmp / "files"
            files.mkdir()
            (files / "mymacros.sty").write_text(r"\newcommand{\R}{\mathbb{R}}")
            sty, _ = sty_macros(_flat(r"$x \in \R$"), files)
            tok = Tokens()
            protect(r"$x \in \R$", tok, sty, "body")
            disp = [d for d in tok.items.values() if d["kind"] in ("DISP", "INL")]
            self.assertTrue(any(r"\mathbb{R}" in d["tex"] for d in disp))
            tex_mac = {"R": Macro("R", 0, None, r"\mathbf{R}", "")}
            merged = dict(sty)
            merged.update(tex_mac)  # tex wins when we assign after, or setdefault the other way
            # normalize uses setdefault: tex already in collect_macros
            macros = dict(tex_mac)
            for n, m in sty.items():
                macros.setdefault(n, m)
            tok2 = Tokens()
            protect(r"$x \in \R$", tok2, macros, "body")
            inl = [d for d in tok2.items.values() if d["kind"] == "INL"][0]
            self.assertIn(r"\mathbf{R}", inl["tex"])
        finally:
            shutil.rmtree(tmp)


class MacrosCacheHit(TempPaper):
    def test_cache_hit_records_sty_without_ask(self):
        src = self.dir / "01_sources"
        src.mkdir()
        files = src / "files"
        files.mkdir()
        sty = r"\newcommand{\R}{\mathbb{R}}"
        (files / "mymacros.sty").write_text(sty)
        (src / "main_flat.tex").write_text(_flat(r"$x \in \R$"))
        acc, report = sty_macros(_flat(r"$x \in \R$"), files)
        mac_dir = self.dir / "03_latex_digest"
        mac_dir.mkdir()
        sty_dump = digest_stage._sty_dump(acc, report)
        cached = {
            "schema_version": 4,
            "simple_macros": {n: {"nargs": m.nargs, "default": m.default, "body": m.body} for n, m in acc.items()},
            "sty_macros": sty_dump,
            "sty_report": report,
            # rerun7: a reused digest is re-verified with current code, so the cached digest must be
            # one a fresh run could have written (row located in its .sty; nothing code would not derive)
            "macro_table": [{"name": n, "kind": "newcommand", "source": m.source, "body": m.body,
                             "nargs": m.nargs, "location": "mymacros.sty"}
                            for n, m in acc.items()],
            "complex_macros": [],
            "skipped": [],
            "theorems": [],
            "environments": [],
            "model_macros": [],
            "unresolved": [],
            "external_names": [{"name": "in", "what": "command", "origin": "latex-kernel"}],
            "model": "none",
            "items_marker": "untouched",
        }
        out = mac_dir / "latex_digest.json"
        out.write_text(json.dumps(cached, indent=2) + "\n")
        with mock.patch.object(sys, "argv", ["latex_digest.py", self.pid]), \
                mock.patch("src.llm.ask", side_effect=AssertionError("no ask")):
            self.assertEqual(digest_stage.main(), 0)
        data = json.loads(out.read_text())
        self.assertEqual(data["items_marker"], "untouched")
        mtime = out.stat().st_mtime
        time.sleep(0.05)
        with mock.patch.object(sys, "argv", ["latex_digest.py", self.pid]), \
                mock.patch("src.llm.ask", side_effect=AssertionError("no ask")):
            self.assertEqual(digest_stage.main(), 0)
        self.assertEqual(out.stat().st_mtime, mtime)
        # a changed local .sty is stale and rewrites nothing
        (files / "mymacros.sty").write_text(r"\newcommand{\R}{\mathbf{R}}")
        with mock.patch.object(sys, "argv", ["latex_digest.py", self.pid]), \
                mock.patch("src.llm.ask", side_effect=AssertionError("no ask")):
            self.assertEqual(digest_stage.main(), 1)
        self.assertEqual(json.loads(out.read_text())["items_marker"], "untouched")


class InventoryParity(TempPaper):
    def test_math_and_text_and_cite(self):
        src = self.dir / "01_sources"
        src.mkdir()
        files = src / "files"
        files.mkdir()
        (files / "mymacros.sty").write_text(
            MYMACROS + "\n" + CVPR_ONEDOT + r"\newcommand{\citetwo}{\cite{a}}" + "\n"
        )
        (src / "main_flat.tex").write_text(
            "\\documentclass{article}\\usepackage{mymacros,cvpr}\\begin{document}\n"
            "$x \\in \\R$\n\\eg, Caffe\n\\citetwo\n"
            "\\end{document}\n"
        )
        # cvpr.sty missing: put onedot defs in mymacros instead
        (files / "mymacros.sty").write_text(
            r"\newcommand{\R}{\mathbb{R}}" + "\n" + CVPR_ONEDOT
            + r"\newcommand{\citetwo}{\cite{a}}" + "\n"
        )
        (src / "main_flat.tex").write_text(_flat("$x \\in \\R$\n\\eg, Caffe\n\\citetwo"))
        inv = inventory.build(self.pid)
        self.assertTrue(any(r"\mathbb{R}" in t for t in inv["inline_math"]))
        self.assertIn("e", inv["words"])  # e.g
        self.assertGreaterEqual(len(inv["cites"]), 1)
        tok = Tokens()
        sty, _ = sty_macros((src / "main_flat.tex").read_text(), files)
        protect("$x \\in \\R$", tok, sty, "body")
        inl = [d for d in tok.items.values() if d["kind"] == "INL"][0]
        self.assertIn(r"\mathbb{R}", inl["tex"])

    def test_empty_sty_matches_plain_inventory(self):
        src = self.dir / "01_sources"
        src.mkdir()
        (src / "main_flat.tex").write_text(
            "\\documentclass{article}\\begin{document}Hello world. $x$\\end{document}\n"
        )
        a = inventory.build(self.pid)
        b = inventory.build(self.pid)
        self.assertEqual(a["words"], b["words"])
        self.assertEqual(len(a["inline_math"]), 1)
        self.assertEqual(a["inline_math"], ["x"])


class FidelitySty(unittest.TestCase):
    def test_expanded_passes(self):
        xml = "<article><body><p>x in R</p><tex-math>x \\in \\mathbb{R}</tex-math></body></article>"
        mac = {"sty_macros": {"R": {"body": r"\mathbb{R}"}}, "sty_report": {"used": []}}
        res = check_sty_macros(etree.fromstring(xml), mac, "\\begin{document}x\\end{document}")
        self.assertTrue(res["ok"])

    def test_surviving_control_word_fails(self):
        xml = "<article><body><tex-math>x \\in \\R</tex-math></body></article>"
        mac = {"sty_macros": {"R": {"body": r"\mathbb{R}"}}, "sty_report": {"used": []}}
        res = check_sty_macros(etree.fromstring(xml), mac, "\\begin{document}x\\end{document}")
        self.assertFalse(res["ok"])
        self.assertIn("R", res["data"]["leftovers"])

    def test_also_defined_in_tex_fails(self):
        xml = "<article><body><p>ok</p></body></article>"
        mac = {"sty_macros": {"R": {"body": r"\mathbb{R}"}}, "sty_report": {"used": []}}
        flat = r"\newcommand{\R}{\mathbf{R}}\begin{document}x\end{document}"
        res = check_sty_macros(etree.fromstring(xml), mac, flat)
        self.assertFalse(res["ok"])
        self.assertIn("R", res["data"]["also_defined_in_tex"])

    def test_rejected_nonstructural_is_info(self):
        xml = "<article><body><p>ok</p></body></article>"
        mac = {"sty_macros": {}, "sty_report": {"used": [
            {"name": "foo", "status": "rejected", "reason": "layout or control primitive in body"},
        ]}}
        res = check_sty_macros(etree.fromstring(xml), mac, "\\begin{document}x\\end{document}")
        self.assertTrue(res["ok"])
        self.assertTrue(res["data"]["rejected_used"])


class CtanSkipAndImports(unittest.TestCase):
    def test_cleveref_not_scanned(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            files = tmp / "files"
            files.mkdir()
            (files / "cleveref.sty").write_text(r"\newcommand{\R}{\mathbb{R}}")
            acc, report = sty_macros(_flat(r"$x \in \R$", "cleveref"), files)
            self.assertEqual(acc, {})
            self.assertNotIn("cleveref.sty", report["styles"])
        finally:
            shutil.rmtree(tmp)

    def test_unlisted_standard_copy_scanned_not_accepted_structural(self):
        tmp = Path(tempfile.mkdtemp())
        try:
            files = tmp / "files"
            files.mkdir()
            (files / "obscurepkg.sty").write_text(r"\def\section{\@startsection{section}{1}{0}{0}{0}{}}")
            acc, report = sty_macros(_flat("\\section{X}", "obscurepkg"), files)
            self.assertEqual(acc, {})
            self.assertIn("obscurepkg.sty", report["styles"])
        finally:
            shutil.rmtree(tmp)

    def test_no_stage_imports_and_defining_pin(self):
        src = Path(stymacros.__file__).read_text()
        for line in src.splitlines():
            if line.startswith("import ") or line.startswith("from "):
                self.assertNotIn("scripts.", line)
                self.assertFalse(re_stage(line), line)
        self.assertEqual(digest_stage.DEFINING.pattern, texutil.LOCAL_DEFINING.pattern)


def re_stage(line: str) -> bool:
    return bool(
        ("from latex_digest " in line) or ("import latex_digest" in line)
        or ("from front " in line) or ("import front" in line)
        or ("from inventory " in line) or ("from normalize " in line)
    )


if __name__ == "__main__":
    unittest.main()
