"""Issue 2: prefixed arXiv/DOI identifiers become pub-ids; fidelity ref_ids."""
from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import references  # noqa: E402
from fidelity import check_ref_ids  # noqa: E402
from src.bibtex import element_from  # noqa: E402


def _segs(*pairs):
    return [{"text": t, "field": f, "person": 0, "role": "none"} for t, f in pairs]


class SplitIdentifiers(unittest.TestCase):
    def test_arxiv_preprint_source(self):
        got = references.split_identifiers(_segs(("arXiv preprint arXiv:1308.4214", "source")))
        self.assertEqual([(s["text"], s["field"]) for s in got],
                         [("arXiv preprint", "source"), (" arXiv:", "none"), ("1308.4214", "pub-id-arxiv")])
        self.assertEqual("".join(s["text"] for s in got), "arXiv preprint arXiv:1308.4214")

    def test_arxiv_comment_with_category(self):
        got = references.split_identifiers(_segs(("arXiv:2108.06473 [econ.EM]", "comment")))
        self.assertEqual([(s["text"], s["field"]) for s in got],
                         [("arXiv:", "none"), ("2108.06473", "pub-id-arxiv"), (" [econ.EM]", "comment")])

    def test_already_split_unchanged(self):
        segs = _segs(("arXiv preprint arXiv:", "none"), ("1308.4214", "pub-id-arxiv"))
        self.assertEqual(references.split_identifiers(segs), segs)

    def test_two_ids_only_first(self):
        got = references.split_identifiers(_segs(("arXiv:1111.11111 and arXiv:2222.22222", "comment")))
        fields = [s["field"] for s in got]
        self.assertEqual(fields.count("pub-id-arxiv"), 1)
        self.assertEqual("".join(s["text"] for s in got), "arXiv:1111.11111 and arXiv:2222.22222")
        self.assertIn("2222.22222", "".join(s["text"] for s in got if s["field"] != "pub-id-arxiv"))

    def test_old_style_id(self):
        got = references.split_identifiers(_segs(("arXiv:hep-th/9901001v2", "source")))
        self.assertEqual([(s["text"], s["field"]) for s in got],
                         [("arXiv:", "none"), ("hep-th/9901001v2", "pub-id-arxiv")])

    def test_corr_abs_not_split(self):
        segs = _segs(("CoRR, abs/1409.0473", "source"))
        self.assertEqual(references.split_identifiers(segs), segs)

    def test_doi_comment(self):
        got = references.split_identifiers(_segs(("doi:10.1000/xyz123.", "comment")))
        self.assertEqual([(s["text"], s["field"]) for s in got],
                         [("doi:", "none"), ("10.1000/xyz123", "pub-id-doi"), (".", "none")])

    def test_article_title_not_split(self):
        segs = _segs(("See arXiv:1308.4214", "article-title"))
        self.assertEqual(references.split_identifiers(segs), segs)


class StructuredArxiv(unittest.TestCase):
    def test_journal_arxiv_without_eprint(self):
        rec = element_from("k", {"type": "article", "fields": {
            "author": "A, B", "title": "T", "journal": "arXiv preprint arXiv:2606.26478", "year": "2026",
        }})
        self.assertEqual(rec["arxiv"], "2606.26478")
        self.assertEqual(rec["source"], "arXiv preprint")

    def test_eprint_unchanged(self):
        rec = element_from("k", {"type": "article", "fields": {
            "author": "A, B", "title": "T", "journal": "arXiv preprint arXiv:2606.26478",
            "year": "2026", "eprint": "2606.26478", "eprinttype": "arxiv",
        }})
        self.assertEqual(rec["arxiv"], "2606.26478")
        self.assertEqual(rec["source"], "arXiv preprint arXiv:2606.26478")


class CachedIdentifierRefresh(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        (self.tmp / "sources").mkdir()
        (self.tmp / "references").mkdir()
        (self.tmp / "sources" / "main_flat.tex").write_text(
            "\\documentclass{article}\\begin{document}\n"
            "\\begin{thebibliography}{1}\n"
            "\\bibitem{g13} Pylearn2. {\\em arXiv preprint arXiv:1308.4214\\/}.\n"
            "\\end{thebibliography}\\end{document}\n",
            encoding="utf-8")
        self.out = self.tmp / "references" / "references.json"
        text = "Pylearn2. arXiv preprint arXiv:1308.4214."
        refs = [{"key": "g13", "id": "r1", "label": "1", "num": "1", "text": text,
                 "segments": _segs(("Pylearn2. ", "article-title"),
                                   ("arXiv preprint arXiv:1308.4214", "source"),
                                   (".", "none"))}]
        self.out.write_text(json.dumps({"refs": refs}), encoding="utf-8")

    def tearDown(self):
        shutil.rmtree(self.tmp)

    def stage(self, pid, name, create=True):
        return self.tmp / name

    def test_refresh_splits_at_zero_cost(self):
        with mock.patch.object(references, "stage_dir", self.stage), \
                mock.patch("src.llm.generate", side_effect=AssertionError("no model")):
            labels, texts, ids = references.refresh_cached("p", self.out)
        self.assertGreaterEqual(ids, 1)
        data = json.loads(self.out.read_text(encoding="utf-8"))
        segs = data["refs"][0]["segments"]
        self.assertEqual("".join(s["text"] for s in segs), data["refs"][0]["text"])
        self.assertTrue(any(s["field"] == "pub-id-arxiv" and s["text"] == "1308.4214" for s in segs))
        with mock.patch.object(references, "stage_dir", self.stage):
            self.assertEqual(references.refresh_cached("p", self.out)[2], 0)


class RefIdsFidelity(unittest.TestCase):
    def test_source_arxiv_without_pubid_fails(self):
        xml = """<article><back><ref-list>
          <ref id="r12"><mixed-citation><source>arXiv preprint arXiv:1308.4214</source></mixed-citation></ref>
        </ref-list></back></article>"""
        res = check_ref_ids(etree.fromstring(xml))
        self.assertFalse(res["ok"])
        self.assertTrue(any("1308.4214" in x for x in res["data"]["leaks"]))

    def test_pubid_form_passes(self):
        xml = """<article><back><ref-list>
          <ref id="r12"><mixed-citation>
            <source>arXiv preprint</source> arXiv:<pub-id pub-id-type="arxiv">1308.4214</pub-id>
          </mixed-citation></ref>
        </ref-list></back></article>"""
        res = check_ref_ids(etree.fromstring(xml))
        self.assertTrue(res["ok"])
        self.assertEqual(res["data"]["leaks"], [])

    def test_ext_link_only_passes(self):
        xml = """<article><back><ref-list>
          <ref id="r1"><mixed-citation>
            <ext-link ext-link-type="uri">https://arxiv.org/abs/2108.06473</ext-link>
          </mixed-citation></ref>
        </ref-list></back></article>"""
        res = check_ref_ids(etree.fromstring(xml))
        self.assertTrue(res["ok"])

    def test_second_id_beside_pubid_passes(self):
        xml = """<article><back><ref-list>
          <ref id="r1"><mixed-citation>
            arXiv:<pub-id pub-id-type="arxiv">1111.11111</pub-id> and arXiv:2222.22222
          </mixed-citation></ref>
        </ref-list></back></article>"""
        res = check_ref_ids(etree.fromstring(xml))
        self.assertTrue(res["ok"])


if __name__ == "__main__":
    unittest.main()
