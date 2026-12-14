"""CHK-11 on a directory of outputs (opt-in via LATEX_JATS_CHK11_CORPUS)."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from lxml import etree

from src.integrity import check_sec_membership

SCRIPTS = Path(__file__).resolve().parents[1]
TOOL = SCRIPTS.parent
OUTPUT = TOOL / "data" / "output"
PIDS = ("1406.2661v1", "1409.0473v7", "2610.35187v1", "2610.35037v1", "2106.09685v2", "1801.00862v3")


def _check_dir(d: Path, xml_path: Path | None = None):
    xml = xml_path or (d / f"{d.name}.xml")
    st = json.loads((d / "04_structure" / "structure.json").read_text(encoding="utf-8"))
    flat = (d / "01_sources" / "main_flat.tex").read_text(encoding="utf-8")
    root = etree.parse(str(xml), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot()
    return check_sec_membership(flat, root, structure=st)


class TestChk11LivePapers(unittest.TestCase):
    def test_sample_papers(self):
        ran = 0
        for pid in PIDS:
            d = OUTPUT / pid
            if not (d / f"{pid}.xml").is_file():
                continue
            r = _check_dir(d)
            self.assertTrue(r["ok"], f"{pid}: {r}")
            ran += 1
        if not ran:
            self.skipTest("no papers in data/output")


class TestChk11Corpus(unittest.TestCase):
    def test_corpus(self):
        base = os.environ.get("LATEX_JATS_CHK11_CORPUS")
        if not base:
            self.skipTest("set LATEX_JATS_CHK11_CORPUS to a directory of outputs")
        root = Path(base)
        dirs = [d for d in sorted(root.iterdir()) if d.is_dir()
                and (d / f"{d.name}.xml").is_file()
                and (d / "04_structure" / "structure.json").is_file()
                and (d / "01_sources" / "main_flat.tex").is_file()]
        self.assertTrue(dirs, "no complete outputs")
        fail = []
        for d in dirs:
            r = _check_dir(d)
            if r.get("ok"):
                continue
            assembled, why = self._refresh_assemble(d)
            if assembled is None:
                fail.append(f"{d.name} fail and refresh failed: {r['detail']}\n{why}")
                continue
            r2 = _check_dir(d, xml_path=assembled)
            if not r2.get("ok"):
                fail.append(f"{d.name} refreshed, judged at assemble level STILL FAIL: {r2['detail']}")
        self.assertFalse(fail, "\n".join(fail))

    def _refresh_assemble(self, src: Path) -> tuple[Path | None, str]:
        tmp = Path(tempfile.mkdtemp(prefix="chk11-refresh-"))
        dest = tmp / src.name
        shutil.copytree(src, dest, ignore=shutil.ignore_patterns("18_preview", "19_preview", "*.zip"))
        env = os.environ.copy()
        env["LATEX_JATS_OUTPUT"] = str(tmp)
        env["LATEX_JATS_OVERVIEW"] = str(tmp / "_ov")
        env["LATEX_JATS_NO_MODEL"] = "1"
        env["LATEX_JATS_INPUT"] = str(TOOL / "data" / "input")
        run = subprocess.run(
            [sys.executable, "-B", str(SCRIPTS / "pipeline.py"), src.name, "--no-model",
             "--only", "body", "links", "assemble"],
            cwd=str(TOOL), env=env, capture_output=True, text=True, timeout=300,
        )
        assembled = dest / "11_assemble" / f"{src.name}.xml"
        if run.returncode != 0 or not assembled.is_file():
            log = ((run.stdout or "") + (run.stderr or "")).strip() or f"exit {run.returncode}, no assemble xml"
            shutil.rmtree(tmp, ignore_errors=True)
            return None, log[-4000:]
        # keep tmp until process ends; tests don't need to delete (OS tmp)
        return assembled, ""


if __name__ == "__main__":
    unittest.main()
