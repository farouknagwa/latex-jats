"""Crossref DOI rules (Task 9): exact normalized title, year +-1, type guard, book titles (no network, no model).

Run from the project root:  python3 -B -m unittest discover -s scripts/tests -v
"""

from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import doi  # noqa: E402
from doi import (  # noqa: E402
    journals_agree, match_key, norm, pick, ref_fields, token_prefix_match, type_ok,
)


def item(title, year, doi_="10.1/x", type_="journal-article", container=None):
    d = {"title": [title], "issued": {"date-parts": [[year]]}, "DOI": doi_, "type": type_}
    if container is not None:
        d["container-title"] = [container]
    return d


def same(a, b):
    return match_key(a) == match_key(b)


class Norm(unittest.TestCase):
    def test_tex_math_and_commands(self):
        self.assertTrue(same("Vanishing topology of codimension 1 multi-germs over R and C",
                             "Vanishing Topology of Codimension 1 Multi-germs over $\\Bbb R$ and $\\Bbb C$"))
        self.assertTrue(same("On the geometry of simple germs of co-rank 1 maps from \\R^3 to \\R^3",
                             "On the geometry of simple germs of co-rank 1 maps from ℝ<sup>3</sup> to ℝ<sup>3</sup>"))
        self.assertTrue(same("Monodromy of the image of the mapping \\C^2\\rightarrow\\C^3",
                             "Monodromy of the image of the mapping C2 → C3"))
        self.assertTrue(same("First order local invariants of stable maps from 3-manifolds to \\mathbb{R}^3",
                             "First-order local invariants of stable maps from 3-manifolds to R3"))
        self.assertEqual(norm("\\mathcal A-equivalence"), "a equivalence")

    def test_greek_and_unicode_math(self):
        self.assertTrue(same("Uniform estimates and blow-up behavior for solutions of -{\\Delta} u={V(x)} e^u in two dimensions",
                             "Uniform estimates and blow–up behavior for solutions of −δ(u)=v(x)e<sup>u</sup>in two dimensions"))
        self.assertEqual(norm("δ"), norm("\\delta"))
        self.assertEqual(norm("Δ"), "delta")
        self.assertEqual(norm("Schrödinger"), norm('Schr\\"{o}dinger'))

    def test_html_tags_entities_and_ampersand(self):
        self.assertTrue(same("Role of W condensation in electroweak string stability.",
                             "Role of<i>W</i>condensation in electroweak string stability"))
        self.assertTrue(same("Finding generalizable evidence by learning to convince q&a models",
                             "Finding Generalizable Evidence by Learning to Convince Q&amp;A Models"))
        self.assertTrue(same("Object detection via a multi-region & semantic segmentation-aware cnn model",
                             "Object Detection via a Multi-region and Semantic Segmentation-Aware CNN Model"))
        self.assertTrue(same("Wide neural networks of any depth evolve as linear models under gradient descent",
                             "Wide neural networks of any depth evolve as linear models under gradient descent\n <sup>*</sup>"))

    def test_hyphen_space_period_case(self):
        self.assertTrue(same("Stringlike configurations in the Weinberg-Salam theory.",
                             "String-like configurations in the Weinberg-Salam theory"))
        self.assertTrue(same("semantic textual similarity-multilingual and cross-lingual focused evaluation",
                             "Semantic Textual Similarity Multilingual and\n Crosslingual Focused Evaluation"))
        self.assertTrue(same("U-Net: Convolutional networks", "U Net convolutional Networks."))

    def test_non_latin_kept(self):
        self.assertEqual(norm("Теория поля"), "теория поля")


class ExactMatch(unittest.TestCase):
    """The wrong DOIs the old 0.85 similarity kept."""
    WRONG = [
        ("Defending against neural fake news", "Defending against fake news", 2019),
        ("The second PASCAL recognising textual entailment challenge", "The third PASCAL recognizing textual entailment challenge", 2006),
        ("U-net: Machine reading comprehension with unanswerable questions",
         "Read + Verify: Machine Reading Comprehension with Unanswerable Questions", 2019),
        ("Albert: A lite bert for self-supervised learning of language representations",
         "Audio Albert: A Lite Bert for Self-Supervised Learning of Audio Representation", 2020),
        ("Rethinking positional encoding in language pre-training", "Rethinking Denoised Auto-Encoding in Language Pre-Training", 2020),
        ("Instabilities of twisted vortices", "Instabilities of twisted strings", 2009),
        ("Instrumental variable identification of dynamic variance decompositions",
         "Reproduction of 'Instrumental Variable Identification of Dynamic Variance Decompositions'", 2022),
        ("A continuum of solutions for the SU(3) Toda system exhibiting partial blow-up",
         "A continuum of solutions for the SU(3) Toda System exhibiting partial blow-up: Figure 1.", 2015),
    ]

    def test_near_titles_rejected(self):
        for ref, cand, year in self.WRONG:
            self.assertIsNone(pick([item(cand, year)], ref, str(year)), ref)

    def test_formatting_only_difference_matches(self):
        got = pick([item("On the geometry of simple germs of co-rank 1 maps from ℝ<sup>3</sup> to ℝ<sup>3</sup>", 1996)],
                   "On the geometry of simple germs of co-rank 1 maps from \\R^3 to \\R^3", "1996")
        self.assertEqual(got["doi"], "10.1/x")
        self.assertEqual(got["similarity"], 1.0)

    def test_year_rule_kept(self):
        self.assertIsNotNone(pick([item("Attention is all you need", 2018)], "Attention Is All You Need", "2017"))
        self.assertIsNone(pick([item("Attention is all you need", 2015)], "Attention Is All You Need", "2009"))

    def test_first_fitting_candidate(self):
        got = pick([item("Defending against fake news", 2019, "10.1/a"), item("Defending against neural fake news", 2019, "10.1/b")],
                   "Defending against neural fake news", "2019")
        self.assertEqual(got["doi"], "10.1/b")

    def test_config_is_exact(self):
        cfg = json.loads((Path(__file__).resolve().parents[1] / "config.json").read_text())
        self.assertEqual(cfg["crossref"]["min_score"], 1.0)
        self.assertTrue(cfg["crossref"]["require_journal"])


class TypeGuard(unittest.TestCase):
    def test_rejected_for_every_ref(self):
        for t in ("component", "peer-review", "other", "journal", "journal-issue", "book-series"):
            self.assertFalse(type_ok(t, False), t)
            self.assertIsNone(pick([item("Attention is all you need", 2017, type_=t)], "Attention is all you need", "2017"), t)

    def test_book_only_matches_book_types(self):
        title = "NIST Handbook of Mathematical Functions"
        review = item(title, 2010, "10.1/review", "journal-article")  # Crossref lists book reviews under the book's title
        book = item(title, 2010, "10.1/book", "book")
        self.assertIsNone(pick([review], title, "2010", book=True))
        self.assertEqual(pick([review, book], title, "2010", book=True)["doi"], "10.1/book")
        for t in ("book", "monograph", "edited-book", "reference-book", "book-set"):
            self.assertTrue(type_ok(t, True), t)
        for t in ("journal-article", "book-chapter", "proceedings-article", "", "dataset"):
            self.assertFalse(type_ok(t, True), t)

    def test_article_may_match_article_or_chapter(self):
        for t in ("journal-article", "proceedings-article", "book-chapter", "posted-content", ""):
            self.assertTrue(type_ok(t, False), t)


def seg_ref(fields, ptype):
    return {"id": "r1", "text": "x", "publication_type": ptype,
            "segments": [{"text": t, "field": f} for f, t in fields]}


class BookPath(unittest.TestCase):
    def test_model_tagged_book_uses_source(self):
        ref = seg_ref([("source", "NIST Handbook of Mathematical Functions"), ("publisher-name", "Cambridge University Press"),
                       ("year", "2010")], "book")
        self.assertEqual(ref_fields(ref), ("NIST Handbook of Mathematical Functions", "2010", False, True))

    def test_structured_book_uses_source(self):
        ref = {"id": "r1", "element": {"publication_type": "book", "article-title": "", "source": "Signals and Systems",
                                       "year": "1997", "doi": ""}}
        self.assertEqual(ref_fields(ref), ("Signals and Systems", "1997", False, True))

    def test_article_title_first_on_both_paths(self):
        seg = seg_ref([("article-title", "A paper title here"), ("source", "Some Journal"), ("year", "2001")], "journal")
        el = {"id": "r1", "element": {"publication_type": "journal", "article-title": "A paper title here",
                                      "source": "Some Journal", "year": 2001}}
        self.assertEqual(ref_fields(seg), ("A paper title here", "2001", False, False))
        self.assertEqual(ref_fields(el), ("A paper title here", "2001", False, False))

    def test_chapter_title(self):
        ref = seg_ref([("chapter-title", "Chapter on things"), ("source", "Big Book"), ("year", "2001")], "chapter")
        self.assertEqual(ref_fields(ref)[0], "Chapter on things")
        self.assertFalse(ref_fields(ref)[3])

    def test_journal_name_is_never_a_title(self):
        seg = seg_ref([("source", "Physical Review Letters"), ("year", "2001")], "journal")
        el = {"id": "r1", "element": {"publication_type": "journal", "article-title": "", "source": "Physical Review Letters"}}
        self.assertEqual(ref_fields(seg)[0], "")
        self.assertEqual(ref_fields(el)[0], "")

    def test_has_doi(self):
        ref = seg_ref([("source", "A long book title"), ("pub-id-doi", "10.1/b")], "book")
        self.assertTrue(ref_fields(ref)[2])


class Cache(unittest.TestCase):
    """Cached Crossref candidates are re-judged by the current rules; old-format entries are asked again."""

    def run_stage(self, refs, cache, answers):
        with tempfile.TemporaryDirectory() as t:
            t = Path(t)
            (t / "refs").mkdir()
            (t / "doi").mkdir()
            (t / "refs" / "references.json").write_text(json.dumps({"refs": refs}))
            (t / "doi" / "doi.json").write_text(json.dumps(cache))
            asked = []

            def fake_query(text):
                asked.append(text)
                return answers[text]

            def fake_stage_dir(pid, name, create=True):
                return t / ("refs" if name == "references" else "doi")

            with mock.patch.object(doi, "stage_dir", fake_stage_dir), mock.patch.object(doi, "query", fake_query), \
                    mock.patch.object(doi, "rel", str), mock.patch.object(sys, "argv", ["doi.py", "x"]), \
                    mock.patch("builtins.print"):
                doi.main()
            return json.loads((t / "doi" / "doi.json").read_text()), asked

    def test_old_085_match_is_asked_again_and_dropped(self):
        refs = [seg_ref([("article-title", "Defending against neural fake news"), ("year", "2019")], "confproc")]
        refs[0]["text"] = "Zellers. Defending against neural fake news. 2019."
        old = {"r1": {"query_title": "Defending against neural fake news", "doi": "10.1/wrong",
                      "title": "Defending against fake news", "year": "2019", "similarity": 0.885}}
        got, asked = self.run_stage(refs, old, {refs[0]["text"]: [item("Defending against fake news", 2019, "10.1/wrong")]})
        self.assertEqual(asked, [refs[0]["text"]])
        self.assertIsNone(got["r1"]["doi"])
        self.assertEqual(got["r1"]["candidates"][0]["doi"], "10.1/wrong")

    def test_format2_without_authors_is_requeried(self):
        refs = [seg_ref([("article-title", "Defending against neural fake news"), ("year", "2019")], "confproc")]
        refs[0]["text"] = "x"
        old = {"r1": {"format": 2, "query_title": "Defending against neural fake news", "query_text": "x",
                      "book": False, "doi": "10.1/x",
                      "candidates": [{"doi": "10.1/x", "title": "Defending against neural fake news",
                                      "year": "2019", "type": "journal-article"}]}}
        got, asked = self.run_stage(refs, old, {"x": [item("Defending against neural fake news", 2019, "10.1/x")]})
        self.assertEqual(asked, ["x"])
        self.assertIn("authors", got["r1"]["candidates"][0])
        self.assertEqual(got["r1"]["format"], doi.CACHE_FORMAT)

    def test_cached_candidates_rejudged_without_query(self):
        refs = [seg_ref([("article-title", "Defending against neural fake news"), ("year", "2019")], "confproc")]
        cached = {"r1": {"format": doi.CACHE_FORMAT, "query_title": "Defending against neural fake news", "query_text": "x",
                         "book": False, "doi": "10.1/wrong", "title": "Defending against fake news", "similarity": 0.885,
                         "candidates": [{"doi": "10.1/wrong", "title": "Defending against fake news", "year": "2019",
                                         "type": "journal-article", "authors": [], "container": ""}]}}
        got, asked = self.run_stage(refs, cached, {})
        self.assertEqual(asked, [])
        self.assertIsNone(got["r1"]["doi"])

    def test_skipped_refs_leave_the_cache(self):
        refs = [seg_ref([("article-title", "Two words"), ("year", "2019")], "journal")]
        got, asked = self.run_stage(refs, {"r1": {"query_title": "Two words", "doi": "10.1/x"}}, {})
        self.assertEqual((got, asked), ({}, []))

    def test_book_found_by_source(self):
        refs = [seg_ref([("source", "NIST Handbook of Mathematical Functions"), ("year", "2010")], "book")]
        text = refs[0]["text"]
        answers = {text: [item("NIST Handbook of Mathematical Functions", 2010, "10.1/review"),
                          item("NIST Handbook of Mathematical Functions", 2010, "10.1/book", "book")]}
        got, _ = self.run_stage(refs, {}, answers)
        self.assertEqual(got["r1"]["doi"], "10.1/book")
        self.assertTrue(got["r1"]["book"])

    def test_disabled_writes_flag_and_does_not_query(self):
        refs = [seg_ref([("article-title", "Defending against neural fake news"), ("year", "2019")], "confproc")]
        stale = {"r1": {"query_title": "Defending against neural fake news", "doi": "10.1/stale"}}
        with mock.patch.object(doi, "CFG", {"enabled": False}):
            got, asked = self.run_stage(refs, stale, {})
        self.assertEqual(asked, [])
        self.assertTrue(got["_disabled"])
        self.assertEqual(got["r1"]["doi"], "10.1/stale")


class AssembleDoiAttach(unittest.TestCase):
    def test_title_mismatch_is_not_attached(self):
        import assemble
        ref = {"id": "r1", "text": "x", "publication_type": "journal",
               "segments": [{"text": "A long enough title here", "field": "article-title"}]}
        ent = {"doi": "10.1/old", "query_title": "A completely different title here"}
        self.assertFalse(assemble.keep_crossref_doi(ref, ent, enabled=True))

    def test_disabled_is_not_attached(self):
        import assemble
        ref = {"id": "r1", "text": "x", "publication_type": "journal",
               "segments": [{"text": "A long enough title here", "field": "article-title"}]}
        ent = {"doi": "10.1/old", "query_title": "A long enough title here"}
        self.assertTrue(assemble.keep_crossref_doi(ref, ent, enabled=True))
        self.assertFalse(assemble.keep_crossref_doi(ref, ent, enabled=False))


class RequireJournal(unittest.TestCase):
    def test_on_by_default_rejects_mismatch(self):
        items = [item("A paper title here", 2001, container="Nature")]
        self.assertIsNone(pick(items, "A paper title here", "2001", journal="Science"))
        self.assertIsNotNone(pick(items, "A paper title here", "2001", journal="Nature"))

    def test_off_ignores_container(self):
        items = [item("A paper title here", 2001, container="Nature")]
        with mock.patch.dict(doi.CFG, {"require_journal": False}):
            self.assertIsNotNone(pick(items, "A paper title here", "2001", journal="Science"))

    def test_on_rejects_mismatch_skips_empty(self):
        items = [item("A paper title here", 2001, container="Nature")]
        with mock.patch.dict(doi.CFG, {"require_journal": True}):
            cands = doi.candidates(items)
            self.assertIsNone(pick(cands, "A paper title here", "2001", journal="Science"))
            self.assertEqual(cands[0].get("rejected_reason"), "journal_mismatch")
            self.assertIsNotNone(pick(items, "A paper title here", "2001", journal="Nature"))
            self.assertIsNotNone(pick(items, "A paper title here", "2001", journal=""))
            self.assertIsNotNone(pick([item("A paper title here", 2001)], "A paper title here", "2001",
                                      journal="Nature"))

    def test_normalized_and_short_and_prefix(self):
        self.assertTrue(journals_agree("Physical Review Letters", "physical review letters")[0])
        self.assertTrue(journals_agree("Phys. Rev. Lett.", "Physical Review Letters")[0])
        self.assertEqual(journals_agree("Phys. Rev. Lett.", "Physical Review Letters")[1], "token_prefix")
        self.assertTrue(token_prefix_match("Phys. Rev. Lett.", "Physical Review Letters"))
        self.assertTrue(journals_agree("PRL", "Physical Review Letters", "PRL")[0])
        self.assertEqual(journals_agree("PRL", "Physical Review Letters", "PRL")[1], "short_container")
        self.assertTrue(journals_agree("A & B Journal", "A and B Journal")[0])
        self.assertFalse(journals_agree("Nature", "Nature Communications")[0])  # one token: no prefix match
        self.assertTrue(journals_agree("arXiv preprint", "Nature")[0])  # preprint venue skips
        self.assertEqual(journals_agree("arXiv preprint", "Nature")[1], "skip_empty")
        self.assertTrue(journals_agree("", "Nature")[0])
        ok, reason = journals_agree("Science", "Nature")
        self.assertFalse(ok)
        self.assertEqual(reason, "journal_mismatch")


if __name__ == "__main__":
    unittest.main()
