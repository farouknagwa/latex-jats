"""Tests of the ACCEPTED gates: model-call chains, exhausted -> quarantine, resolution proofs,
package verify (no network, no model).

Run from the project root:  python3 -B -m unittest discover -s scripts/tests -v
"""
import json, sys, tempfile, unittest
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import package  # noqa: E402
import status  # noqa: E402
from src.common import STAGE_DIRS  # noqa: E402

PID = "test.00001"


def log(root, ts, step, item, attempt, ok, payload, call_id=None):
    d = root / PID / "00_api_call_logs" / f"{ts}_{item}_{step}_{attempt}"
    d.mkdir(parents=True)
    call = {"timestamp": ts, "step": step, "page_number": item, "attempt": attempt,
            "status": "success" if ok else "error", "max_attempts": 4}
    if call_id:
        call["call_id"] = call_id
    (d / "call.json").write_text(json.dumps(call))
    (d / "contents_02_text.txt").write_text(payload)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        p = mock.patch.object(status, "paper_dir", lambda pid: self.root / pid)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(self.tmp.cleanup)

    def exhaust(self, t0, item="formulas_01", payload="[XJATSDISP0001X]", step="formulas", cid=None):
        for a in range(1, 5):
            log(self.root, f"{t0}-{a}", step, item, a, False, payload, cid)

    def formulas(self, engine):
        out = self.root / PID
        (out / STAGE_DIRS["normalize"]).mkdir(parents=True, exist_ok=True)
        (out / STAGE_DIRS["formulas"]).mkdir(parents=True, exist_ok=True)
        (out / STAGE_DIRS["normalize"] / "tokens.json").write_text(json.dumps({"XJATSDISP0001X": {"tex": "x^2"}}))
        (out / STAGE_DIRS["formulas"] / "formulas.json").write_text(json.dumps(
            {"XJATSDISP0001X": {"mathml": "<math/>", "engine": engine, "source_tex": "x^2"}}))


class Chains(Base):
    def test_same_item_name_runs_not_collapsed(self):
        self.exhaust("2026-01-01T01")
        self.exhaust("2026-01-01T02")
        log(self.root, "2026-01-01T03", "formulas", "formulas_01", 1, True, "[XJATSDISP0001X]")
        chains = status.call_chains(PID)
        self.assertEqual(len(chains), 3)
        self.assertEqual([c["exhausted"] for c in chains], [True, True, False])

    def test_call_id_separates_interleaved_calls(self):
        log(self.root, "2026-01-01T01", "refs", "r1", 1, False, "same", "a")
        log(self.root, "2026-01-01T02", "refs", "r1", 1, True, "same", "b")
        log(self.root, "2026-01-01T03", "refs", "r1", 2, False, "same", "a")
        self.assertEqual(sorted(len(c["attempts"]) for c in status.call_chains(PID)), [1, 2])

    def test_exhausted_quarantines(self):
        self.exhaust("2026-01-01T01", step="refs", item="refs_01", payload="abc")
        bad, resolved = status.failed_calls(PID)
        self.assertEqual(len(bad), 1)
        self.assertIn("exhausted", bad[0])
        self.assertEqual(resolved, [])

    def test_unfinished_chain_is_failure(self):
        log(self.root, "2026-01-01T01", "refs", "refs_01", 1, False, "abc")
        self.assertIn("never succeeded", status.failed_calls(PID)[0][0])

    def test_success_with_other_payload_does_not_resolve(self):
        self.exhaust("2026-01-01T01", step="refs", item="refs_01", payload="abc")
        log(self.root, "2026-01-01T02", "refs", "refs_01", 1, True, "different")
        self.assertEqual(len(status.failed_calls(PID)[0]), 1)

    def test_same_request_later_succeeded_resolves(self):
        self.exhaust("2026-01-01T01", step="refs", item="refs_01", payload="abc")
        log(self.root, "2026-01-01T02", "refs", "refs_01", 1, True, "abc")
        bad, resolved = status.failed_calls(PID)
        self.assertEqual(bad, [])
        self.assertEqual(resolved[0]["how"], "same request later succeeded")


class FormulaResolution(Base):
    def test_rule_fallback_resolves(self):
        self.exhaust("2026-01-01T01")
        self.formulas("rule")
        bad, resolved = status.failed_calls(PID)
        self.assertEqual(bad, [])
        self.assertEqual(resolved[0]["how"], "deterministic fallback")

    def test_model_answer_without_later_success_does_not_resolve(self):
        self.exhaust("2026-01-01T01")
        self.formulas("model")
        self.assertEqual(len(status.failed_calls(PID)[0]), 1)

    def test_model_answer_with_later_success_is_labelled(self):
        self.exhaust("2026-01-01T01")
        log(self.root, "2026-01-01T02", "formulas", "formulas_01", 1, True, "[XJATSDISP0001X]")
        self.formulas("model")
        bad, resolved = status.failed_calls(PID)
        self.assertEqual(bad, [])
        self.assertEqual(resolved[0]["how"], "later validated model call")

    def test_missing_mathml_does_not_resolve(self):
        self.exhaust("2026-01-01T01")
        self.formulas("rule")
        f = self.root / PID / STAGE_DIRS["formulas"] / "formulas.json"
        f.write_text(json.dumps({"XJATSDISP0001X": {"mathml": "", "engine": "rule", "source_tex": "x^2"}}))
        self.assertEqual(len(status.failed_calls(PID)[0]), 1)

    def test_stale_source_tex_does_not_resolve(self):
        self.exhaust("2026-01-01T01")
        self.formulas("rule")
        (self.root / PID / STAGE_DIRS["normalize"] / "tokens.json").write_text(json.dumps({"XJATSDISP0001X": {"tex": "y"}}))
        self.assertEqual(len(status.failed_calls(PID)[0]), 1)


class PackageVerify(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.out = self.root / PID / "package"
        self.out.mkdir(parents=True)
        for name, fn in (("paper_dir", lambda pid: self.root / pid),
                         ("stage_dir", lambda pid, name, create=True: self.root / pid / "package"),
                         ("final_xml_sha256", lambda pid: "h")):
            p = mock.patch.object(package, name, fn)
            p.start()
            self.addCleanup(p.stop)
        self.build('<article><graphic xlink:href="f1.png"/></article>')

    def build(self, xml):
        (self.out / f"{PID}.xml").write_text(xml)
        (self.out / "f1.png").write_bytes(b"png")
        files = [f"{PID}.xml", "f1.png"]
        (self.out / "checksums.sha256").write_text("".join(f"{package.sha256(self.out / f)}  {f}\n" for f in files))
        (self.out / "manifest.json").write_text(json.dumps({"xml_sha256": "h", "files": [], "problems": []}))
        package.write_zip(PID)

    def test_sound_package(self):
        self.assertEqual(package.verify(PID), [])

    def test_checksum_mismatch(self):
        (self.out / "f1.png").write_bytes(b"changed")
        self.assertTrue(any("checksum mismatch: f1.png" in p for p in package.verify(PID)))

    def test_bad_href(self):
        self.build('<article><graphic xlink:href="figs/f2.pdf"/></article>')
        self.assertTrue(any("does not resolve" in p for p in package.verify(PID)))

    def test_non_pmc_format(self):
        (self.out / "f1.pdf").write_bytes(b"pdf")
        self.build('<article><graphic xlink:href="f1.pdf"/></article>')
        probs = package.verify(PID)
        self.assertTrue(any("not a PMC image format" in p for p in probs) or any("not in checksums" in p for p in probs))

    def test_stale_xml(self):
        with mock.patch.object(package, "final_xml_sha256", lambda pid: "other"):
            self.assertIn("package built from a different XML than the current one", package.verify(PID))

    def test_zip_missing(self):
        (self.root / PID / f"{PID}.zip").unlink()
        self.assertIn("zip missing", package.verify(PID))


class FidelityPrinted(unittest.TestCase):
    def test_not_checked_is_not_passed(self):
        src = (Path(__file__).resolve().parents[1] / "fidelity.py").read_text(encoding="utf-8")
        self.assertIn('check("printed", False, "NOT CHECKED', src)


if __name__ == "__main__":
    unittest.main()


class ObsoleteRaw(Base):
    PAY = "Raw LaTeX nodes:\n\n[aaaaaaaaaaaaaaaa] inline\nLATEX: \\x\n\n[bbbbbbbbbbbbbbbb] block\nLATEX: \\y\n"

    def body(self, keys, decided, unresolved=()):
        d = self.root / PID / STAGE_DIRS["body"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "walk_report.json").write_text(json.dumps({"raw_keys": keys, "unresolved_raw": list(unresolved)}))
        (d / "raw_decisions.json").write_text(json.dumps({k: {"action": "drop"} for k in decided}))

    def test_gone_or_decided_resolves(self):
        self.exhaust("2026-01-01T01", step="body_raw", item="raw_01", payload=self.PAY)
        self.body(["bbbbbbbbbbbbbbbb", "cccccccccccccccc"], ["bbbbbbbbbbbbbbbb"])
        bad, resolved = status.failed_calls(PID)
        self.assertEqual(bad, [])
        self.assertEqual(resolved[0]["how"], "obsolete raw nodes")

    def test_current_undecided_node_quarantines(self):
        self.exhaust("2026-01-01T01", step="body_raw", item="raw_01", payload=self.PAY)
        self.body(["bbbbbbbbbbbbbbbb"], [])
        self.assertEqual(len(status.failed_calls(PID)[0]), 1)

    def test_old_walk_report_without_keys_quarantines(self):
        self.exhaust("2026-01-01T01", step="body_raw", item="raw_01", payload=self.PAY)
        d = self.root / PID / STAGE_DIRS["body"]
        d.mkdir(parents=True, exist_ok=True)
        (d / "walk_report.json").write_text(json.dumps({"unresolved_raw": []}))
        (d / "raw_decisions.json").write_text("{}")
        self.assertEqual(len(status.failed_calls(PID)[0]), 1)
