"""CP1: FIX-01 / N-01 / N-02 / N-12 / N-13 for bibtex.latex_to_text and element_from."""
from __future__ import annotations

import io
import shutil
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.bibtex import element_from, latex_to_text, parse_bib, parse_biblatex_bbl, split_names  # noqa: E402


class BibtexLatexToTextTest(unittest.TestCase):
    def test_biblatex_punct_pages(self):
        self.assertEqual(latex_to_text(r"123\bibrangedash 133"), "123–133")

    def test_biblatex_punct_namedelim(self):
        self.assertEqual(latex_to_text(r"Lloyd\bibnamedelima S."), "Lloyd S.")

    def test_textendash(self):
        self.assertEqual(latex_to_text(r"pp. 1\textendash{}9"), "pp. 1–9")

    def test_textemdash(self):
        self.assertEqual(latex_to_text(r"a\textemdash{}b"), "a—b")

    def test_unknown_macro_space(self):
        self.assertEqual(latex_to_text(r"a\foo b"), "a b")

    def test_cite_to_ref_markers(self):
        self.assertEqual(latex_to_text(r"see \cite{a,b}"), "see [[ref:a]], [[ref:b]]")

    def test_citep_options(self):
        self.assertEqual(
            latex_to_text(r"see \citep[p.~3]{a,b}"),
            "see [[ref:a]], [[ref:b]]",
        )

    def test_nocite_dropped(self):
        self.assertEqual(latex_to_text(r"x \nocite{a,b} y"), "x y")

    def test_accents_space_form(self):
        self.assertEqual(latex_to_text(r"Fran{\c c}ois"), "François")
        self.assertEqual(latex_to_text(r"Fran\c{c}ois"), "François")
        self.assertEqual(latex_to_text(r"\c{c}"), "ç")

    def test_accents_ring_ogonek_dotbelow(self):
        self.assertEqual(latex_to_text(r"{\r a}"), "å")
        self.assertEqual(latex_to_text(r"\k{e}"), "ę")

    def test_ae_ligature(self):
        self.assertEqual(latex_to_text(r"{\ae}"), "æ")
        self.assertEqual(latex_to_text(r"P{\ae}stgaard"), "Pæstgaard")

    def test_math_aware_strip(self):
        # N-13: strip outside $...$ only; keep math intact
        self.assertEqual(
            latex_to_text(r"\emph{On} $\alpha$-\textsc{nets}"),
            r"On $\alpha$-nets",
        )


class BiblatexElementFromTest(unittest.TestCase):
    def test_bbl_pages_and_given(self):
        bbl = r"""
\entry{k}{article}{}
  \name{author}{1}{}{%
    {{hash=x}{%
       family={Shapley},
       given={Lloyd\bibnamedelima S.}}}%
  }
  \field{pages}{123\bibrangedash 133}
\endentry
"""
        key, entry = parse_biblatex_bbl(bbl)[0]
        rec = element_from(key, entry)
        self.assertEqual(rec["fpage"], "123")
        self.assertEqual(rec["lpage"], "133")
        self.assertEqual(rec["authors"][0]["given"], "Lloyd S.")
        self.assertEqual(rec["authors"][0]["surname"], "Shapley")


class BibElementFromAccentsTest(unittest.TestCase):
    def test_first_last_space_form_cedilla(self):
        e = parse_bib(
            r"@article{k, author={Fran{\c c}ois Briol and P{\ae}stgaard, J.}, "
            r"pages={123--133}, title={T}, year={1993}}"
        )["k"]
        rec = element_from("k", e)
        self.assertEqual(rec["authors"][0]["given"], "François")
        self.assertEqual(rec["authors"][0]["surname"], "Briol")
        self.assertEqual(rec["authors"][1]["surname"], "Pæstgaard")
        self.assertEqual(rec["fpage"], "123")
        self.assertEqual(rec["lpage"], "133")

    def test_r11_author_keeps_francois_xavier(self):
        raw = (
            r"Matsubara, Takuo and Knoblauch, Jeremias and "
            r"Briol, Fran{\c c}ois-Xavier and Oates, Chris J."
        )
        names, etal = split_names(latex_to_text(raw))
        self.assertFalse(etal)
        self.assertEqual(names[2]["surname"], "Briol")
        self.assertEqual(names[2]["given"], "François-Xavier")
        rec = element_from("matsubara2024generalized", {
            "type": "article",
            "fields": {"author": raw, "title": "T", "year": "2024", "journal": "J"},
        })
        self.assertEqual(rec["authors"][2]["given"], "François-Xavier")

    def test_double_braced_atlas_is_collab(self):
        rec = element_from("atlas", {
            "type": "article",
            "fields": {"author": "{{ATLAS Collaboration}}", "title": "T", "year": "2012", "journal": "J"},
        })
        self.assertEqual(rec["authors"], [{"collab": "ATLAS Collaboration"}])
        names, etal = split_names("{{ATLAS Collaboration}}")
        self.assertFalse(etal)
        self.assertEqual(names, [{"collab": "ATLAS Collaboration"}])


class RefreshCachedStaleWarning(unittest.TestCase):
    def test_stale_element_warns_then_fresh_is_silent(self):
        pid = "2610.35187v1"
        src = ROOT.parent / "data" / "output" / pid
        if not (src / "06_references" / "references.json").is_file():
            self.skipTest("2610 references.json missing")
        tmp = Path(tempfile.mkdtemp())
        try:
            dst = tmp / pid
            shutil.copytree(src / "01_sources", dst / "01_sources")
            shutil.copytree(src / "06_references", dst / "06_references")
            out = dst / "06_references" / "references.json"
            import json
            data = json.loads(out.read_text(encoding="utf-8"))
            for r in data.get("refs") or []:
                if r.get("key") != "matsubara2024generalized":
                    continue
                for a in (r.get("element") or {}).get("authors") or []:
                    if str(a.get("given") or "").startswith("Fran"):
                        a["given"] = "Francois-Xavier"
            out.write_text(json.dumps(data), encoding="utf-8")
            from src import common
            import references as refs_mod
            with mock.patch.object(common, "OUTPUT_DIR", tmp):
                buf = io.StringIO()
                with redirect_stdout(buf):
                    n = refs_mod.refresh_cached(pid, out)
                text = buf.getvalue()
            self.assertIn("WARNING: stale references.json for", text)
            self.assertIn("matsubara2024generalized", text)
            self.assertIn("element changed", text)
            self.assertIn("no model call", text)
            self.assertGreater(n[0], 0)
            with mock.patch.object(common, "OUTPUT_DIR", tmp):
                buf2 = io.StringIO()
                with redirect_stdout(buf2):
                    n2 = refs_mod.refresh_cached(pid, out)
                self.assertEqual(buf2.getvalue(), "")
                self.assertEqual(n2, (0, 0, 0))
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()
