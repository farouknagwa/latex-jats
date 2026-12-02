import sys, unittest
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


class StructuredRefsTest(unittest.TestCase):
    def test_fidelity_reads_refs_without_text(self):
        # entries parsed from a structured .bbl/.bib carry `element`, not `text`
        src = (ROOT / "fidelity.py").read_text()
        self.assertNotIn('r["text"]', src)

    def test_person_message_says_what_to_do(self):
        src = (ROOT / "references.py").read_text()
        self.assertIn("give it person 0", src)
        self.assertIn("needs the person number", src)


    def test_cites_inside_formula_counted(self):
        from fidelity import cite_keys_in
        self.assertEqual(cite_keys_in(r"\approx E & \text{as in \cite{a,b, c}} \citep[p.~2]{d}"), ["a", "b", "c", "d"])

    def test_structured_bib_authoryear_labels_and_sort(self):
        """A .bib with no .bbl must still get author-year labels and alphabetical order."""
        import json
        import tempfile
        from unittest import mock
        from references import structured_refs
        from src.citestyle import CiteStyle

        bib = """
@article{jiang2008gibbs,
  title={Gibbs Posterior},
  author={Jiang, Wenxin and Tanner, Martin A},
  year={2008}
}
@article{bissiri2016general,
  title={A general framework},
  author={Bissiri, Pier Giovanni and Holmes, Chris and Walker, Stephen G.},
  year={2016}
}
@article{syring2019calibrating,
  title={Calibrating},
  author={Syring, Nicholas and Martin, Ryan},
  year={2019}
}
"""
        tex = (
            r"\documentclass{article}\usepackage{natbib}"
            r"\begin{document}\citep{jiang2008gibbs,bissiri2016general}"
            r"\citet{syring2019calibrating}\end{document}"
        )
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            files = root / "files"
            files.mkdir()
            (files / "ref.bib").write_text(bib, encoding="utf-8")
            (root / "sources.json").write_text(json.dumps({
                "bib_files": ["ref.bib"], "biblatex_bbl": [],
            }), encoding="utf-8")
            with mock.patch("references.stage_dir", lambda *a, **k: root):
                refs = structured_refs("x", tex, CiteStyle(mode="authoryear", aysep=", "))
        self.assertEqual([r["key"] for r in refs],
                         ["bissiri2016general", "jiang2008gibbs", "syring2019calibrating"])
        by_key = {r["key"]: r for r in refs}
        self.assertEqual(by_key["jiang2008gibbs"]["author_label"], "Jiang and Tanner")
        self.assertEqual(by_key["jiang2008gibbs"]["year_label"], "2008")
        self.assertEqual(by_key["jiang2008gibbs"]["label"], "Jiang and Tanner, 2008")
        self.assertEqual(by_key["bissiri2016general"]["author_label"], "Bissiri et al.")
        self.assertEqual(by_key["bissiri2016general"]["full_author_label"],
                         "Bissiri, Holmes, and Walker")
        self.assertEqual(by_key["syring2019calibrating"]["author_label"], "Syring and Martin")
        self.assertEqual(by_key["jiang2008gibbs"]["id"], "r2")


if __name__ == "__main__":
    unittest.main()
