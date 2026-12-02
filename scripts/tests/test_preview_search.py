"""Node parity of PreviewSearch.letters / find / block extraction."""

from __future__ import annotations

import json
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from src.pdf_text import build_index, hit_source_range, index_text, letters  # noqa: E402
from src.preview_assets import SEARCH_CORE_JS  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
from search_cases import COUNTER_CASES, HASH_CASES, LETTERS_CASES, NAV_CASES, QUERY_CASES  # noqa: E402
from test_pdf_text_index import synthetic_pages  # noqa: E402


def node_eval(expr: str) -> str:
    node = shutil.which("node")
    if not node:
        raise unittest.SkipTest("node not installed")
    script = SEARCH_CORE_JS + "\n" + expr
    run = subprocess.run([node, "-e", script], capture_output=True, text=True, timeout=20)
    if run.returncode != 0:
        raise AssertionError(run.stderr or run.stdout)
    return run.stdout


class NodeLettersTest(unittest.TestCase):
    def test_same_as_python(self):
        payload = json.dumps([s for s, _ in LETTERS_CASES], ensure_ascii=False)
        out = node_eval(
            "const cases = " + payload + ";\n"
            "process.stdout.write(JSON.stringify(cases.map(function(s){ return PreviewSearch.letters(s); })));\n"
        )
        got = json.loads(out)
        self.assertEqual(len(got), len(LETTERS_CASES))
        for (src, want), g in zip(LETTERS_CASES, got, strict=True):
            self.assertEqual(g, want, src)
            self.assertEqual(g, letters(src), src)


class NodeFindTest(unittest.TestCase):
    def test_query_cases(self):
        idx = build_index(synthetic_pages())
        page = idx["pages"][0]
        payload = json.dumps({"page": page, "queries": QUERY_CASES}, ensure_ascii=False)
        out = node_eval(
            "const D = " + payload + ";\n"
            "const rows = D.queries.map(function(row){\n"
            "  const q = row[0], hits = PreviewSearch.find(D.page, q);\n"
            "  return [q, hits.length > 0, hits];\n"
            "});\n"
            "process.stdout.write(JSON.stringify(rows));\n"
        )
        rows = json.loads(out)
        for (q, should), row in zip(QUERY_CASES, rows, strict=True):
            self.assertEqual(row[0], q)
            self.assertEqual(bool(row[1]), should, q)
            py = letters(q)
            if len(py) < 3:
                self.assertFalse(row[1], q)
            elif should:
                self.assertTrue(any(page["t"][h["start"]:h["end"]] == py for h in row[2]), q)

    def test_block_extraction_maps(self):
        samples = ["ﬁrst word", "hello 𝒜 world", "cafe\u0301 au lait", "encoder-decoder"]
        payload = json.dumps(samples, ensure_ascii=False)
        out = node_eval(
            "const samples = " + payload + ";\n"
            "const rows = samples.map(function(s){\n"
            "  const ix = PreviewSearch.indexBlock(s);\n"
            "  const hits = PreviewSearch.findBlock(ix, ix.t.slice(0, Math.min(4, ix.t.length)) || 'xxx');\n"
            "  const mapped = hits.map(function(h){ return PreviewSearch.hitSourceRange(ix, h.start, h.end); });\n"
            "  return {t: ix.t, s: ix.s, src: ix.src, hits: hits, mapped: mapped};\n"
            "});\n"
            "process.stdout.write(JSON.stringify(rows));\n"
        )
        rows = json.loads(out)
        for src, row in zip(samples, rows, strict=True):
            py = index_text(src)
            self.assertEqual(row["t"], py["t"], src)
            self.assertEqual(row["s"], py["s"], src)
            self.assertEqual(row["src"], py["src"], src)
            if row["hits"]:
                h = row["hits"][0]
                rng = hit_source_range(py, h["start"], h["end"])
                self.assertEqual(tuple(row["mapped"][0]), rng)

    def test_mathml_block_no_hit(self):
        out = node_eval(
            "const ix = PreviewSearch.indexBlock('<math><mi>introduction</mi></math>');\n"
            "process.stdout.write(JSON.stringify({t: ix.t, hits: PreviewSearch.findBlock(ix, 'introduction')}));\n"
        )
        data = json.loads(out)
        self.assertEqual(data["t"], "")
        self.assertEqual(data["hits"], [])


class NodeFindBarHelpersTest(unittest.TestCase):
    def test_nav_step(self):
        payload = json.dumps(NAV_CASES)
        out = node_eval(
            "const cases = " + payload + ";\n"
            "process.stdout.write(JSON.stringify(cases.map(function(r){\n"
            "  return PreviewSearch.navStep(r[0], r[1], r[2]);\n"
            "})));\n"
        )
        got = json.loads(out)
        for row, g in zip(NAV_CASES, got, strict=True):
            self.assertEqual(g, row[3], row)

    def test_counter_text(self):
        payload = json.dumps(COUNTER_CASES)
        out = node_eval(
            "const cases = " + payload + ";\n"
            "process.stdout.write(JSON.stringify(cases.map(function(r){\n"
            "  return PreviewSearch.counterText(r[0], r[1]);\n"
            "})));\n"
        )
        got = json.loads(out)
        for row, g in zip(COUNTER_CASES, got, strict=True):
            self.assertEqual(g, row[2], row)

    def test_parse_hash(self):
        payload = json.dumps([h for h, _, _ in HASH_CASES])
        out = node_eval(
            "const cases = " + payload + ";\n"
            "process.stdout.write(JSON.stringify(cases.map(function(h){\n"
            "  return PreviewSearch.parseHash(h);\n"
            "})));\n"
        )
        got = json.loads(out)
        for (src, q, hit), g in zip(HASH_CASES, got, strict=True):
            self.assertEqual(g["q"], q, src)
            self.assertEqual(g["hit"], hit, src)

    def test_order_hits(self):
        out = node_eval(
            "const a = [{kind:'article', start:1},{kind:'article', start:0}];\n"
            "const p = [{kind:'pdf', page:2, start:5},{kind:'pdf', page:1, start:9},"
            "{kind:'pdf', page:1, start:3}];\n"
            "const o = PreviewSearch.orderHits(a, p);\n"
            "process.stdout.write(JSON.stringify(o.map(function(h){"
            " return [h.kind, h.page || 0, h.start]; })));\n"
        )
        got = json.loads(out)
        self.assertEqual(got, [
            ["article", 0, 1],
            ["article", 0, 0],
            ["pdf", 1, 3],
            ["pdf", 1, 9],
            ["pdf", 2, 5],
        ])


if __name__ == "__main__":
    unittest.main()
