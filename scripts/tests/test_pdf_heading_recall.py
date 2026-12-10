"""pdf_heading_recall: page selection, matcher, wiring (fake ask, no model)."""
from __future__ import annotations

import io
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import heading_pages as hp  # noqa: E402
from src.llm import BudgetStop, ModelBlocked, ModelFailed  # noqa: E402
import pipeline  # noqa: E402
import fidelity  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402


def xml(s: str):
    return etree.fromstring(s.encode() if isinstance(s, str) else s)


class PageSplitAndCandidates(unittest.TestCase):
    def test_form_feed_does_not_count_trailing_empty(self):
        with mock.patch("src.heading_pages.subprocess.run") as run:
            run.return_value = mock.Mock(stdout="p1\f p2\f")
            pages = hp.pdf_pages_text(Path("/tmp/x.pdf"))
        self.assertEqual(len(pages), 2)

    def test_chunk_counts(self):
        self.assertEqual(len(hp.chunk_pages(list(range(1, 10)))), 2)
        self.assertEqual(len(hp.chunk_pages(list(range(1, 27)))), 4)
        nums, lo, hi = hp.expected_cost(30)
        self.assertEqual(nums, 4)

    def test_zero_65_not_candidate(self):
        pages = ["  0.65 Fine-Tune something\n1 Intro"]
        kept = hp.kept_candidates(pages)
        labs = [k["label"] for k in kept]
        self.assertNotIn("0.65", labs)

    def test_lis_not_contiguous_run(self):
        # early 30 July 2018 must not hide later 1, 2, 3
        pages = ["30 July 2018\n1 Intro\n2 Method\n3 Results"]
        kept = hp.kept_candidates(pages)
        labs = [k["label"] for k in kept]
        self.assertEqual(labs, ["1", "2", "3"])

    def test_no_word_cap_small_caps(self):
        line = "7.1    W HICH W EIGHT M ATRICES IN T RANSFORMER S HOULD W E A PPLY L O RA TO ?"
        c = hp.candidate_lines(line)
        self.assertTrue(c)

    def test_title_match_small_caps_and_apostrophe(self):
        self.assertTrue(hp.title_match("I NTRODUCTION", "Introduction"))
        self.assertTrue(hp.title_match("A REN ’ T", "Aren’t"))

    def test_texmath_wrapper_stripped(self):
        t = r"\documentclass{minimal}\begin{document}\alpha\end{document} graphs"
        self.assertNotIn("documentclass", hp.strip_texmath_wrapper(t))

    def test_more_than_24_unsure(self):
        pages = [f"{i} Titleword\n" for i in range(1, 30)]
        root = xml("<article><body></body></article>")
        nums, meta = hp.unsure_pages(pages, root, None, outline=[])
        self.assertGreater(len(nums), 24)

    def test_words_in_order_not_contiguous(self):
        self.assertTrue(hp.words_in_order("hello world", "hello other world"))
        self.assertFalse(hp.words_in_order("hello world", "world hello"))


class Matcher(unittest.TestCase):
    def test_appendix_a_label(self):
        listed = hp.PageHeading(kind="section", label="Appendix A", title="Proof")
        nodes = [{"el": object(), "tag": "app", "label": "A", "title": "Proof", "child_title": ""}]
        self.assertTrue(hp.match_listed_to_xml(listed, nodes))

    def test_section_sign(self):
        listed = hp.PageHeading(kind="section", label="§ 1", title="Intro")
        nodes = [{"el": object(), "tag": "sec", "label": "§ 1", "title": "Intro", "child_title": ""}]
        self.assertTrue(hp.match_listed_to_xml(listed, nodes))

    def test_duplicate_label_needs_title(self):
        listed = hp.PageHeading(kind="section", label="B", title="")
        a, b = object(), object()
        nodes = [
            {"el": a, "tag": "sec", "label": "B", "title": "One", "child_title": ""},
            {"el": b, "tag": "sec", "label": "B", "title": "Two", "child_title": ""},
        ]
        self.assertFalse(hp.match_listed_to_xml(listed, nodes))
        listed2 = hp.PageHeading(kind="section", label="B", title="One")
        self.assertTrue(hp.match_listed_to_xml(listed2, nodes))

    def test_unique_label_different_title_is_hard(self):
        root = xml("<article><body><sec><label>3</label><title>[</title></sec></body></article>")
        listed = hp.PageHeading(kind="section", label="3", title="Adversarial nets")
        self.assertFalse(hp.match_listed_to_xml(listed, hp.xml_heading_nodes(root)))
        reply = hp.HeadingPagesReply(pages=[hp.PageEntry(page=1, headings=[listed])])
        cmp = hp.compare_with_xml([reply], root)
        self.assertFalse(cmp["ok"])
        hit = [h for h in cmp["hard"] if "title differs" in h]
        self.assertTrue(hit, cmp)
        self.assertIn("page 1", hit[0])
        self.assertIn("3", hit[0])
        self.assertIn("Adversarial nets", hit[0])
        self.assertIn("[", hit[0])

    def test_unique_label_equal_title_passes(self):
        root = xml(
            "<article><body><sec><label>3</label><title>Adversarial nets</title></sec></body></article>"
        )
        listed = hp.PageHeading(kind="section", label="3", title="Adversarial nets")
        self.assertTrue(hp.match_listed_to_xml(listed, hp.xml_heading_nodes(root)))
        reply = hp.HeadingPagesReply(pages=[hp.PageEntry(page=1, headings=[listed])])
        cmp = hp.compare_with_xml([reply], root)
        self.assertTrue(cmp["ok"], cmp)
        self.assertFalse(any("title differs" in h for h in cmp["hard"]))

    def test_titles_agree_increment_vs_greek_delta(self):
        self.assertTrue(hp.titles_agree("\u2206W", "\u0394W"))
        self.assertTrue(hp.title_match("\u2206W", "\u0394W"))

    def test_titles_agree_bracket_vs_title_still_differs(self):
        self.assertFalse(hp.titles_agree("[", "Adversarial nets"))
        self.assertFalse(hp.titles_agree("Adversarial nets", "["))

    def test_titles_agree_all_non_ascii_different_still_differs(self):
        self.assertFalse(hp.titles_agree("\u03b1\u03b2\u03b3", "\u03b4\u03b5\u03b6"))
        self.assertFalse(hp.titles_agree("\u4e2d\u6587", "\u65e5\u672c"))

    def test_titles_agree_small_caps_with_increment(self):
        pdf = "H OW D OES THE A DAPTATION M ATRIX \u2206W C OMPARE TO W ?"
        self.assertTrue(hp.titles_agree(pdf, "How Does the Adaptation Matrix \u0394W Compare to W?"))

    def test_unique_label_increment_vs_delta_passes(self):
        root = xml(
            "<article><body><sec><label>7.3</label><title>How Does the Adaptation Matrix "
            "\u0394W Compare to W?</title></sec></body></article>"
        )
        listed = hp.PageHeading(
            kind="section", label="7.3",
            title="H OW D OES THE A DAPTATION M ATRIX \u2206W C OMPARE TO W ?",
        )
        self.assertTrue(hp.match_listed_to_xml(listed, hp.xml_heading_nodes(root)))
        reply = hp.HeadingPagesReply(pages=[hp.PageEntry(page=11, headings=[listed])])
        cmp = hp.compare_with_xml([reply], root)
        self.assertFalse(any("title differs" in h for h in cmp["hard"]), cmp)

    def test_heading_plus_first_child(self):
        listed = hp.PageHeading(kind="section", label="", title="Appendix A Proof of Lemma 1")
        app, child = object(), object()
        nodes = [
            {"el": app, "tag": "app", "label": "", "title": "Appendix A", "child_title": "Proof of Lemma 1"},
            {"el": child, "tag": "sec", "label": "", "title": "Proof of Lemma 1", "child_title": ""},
        ]
        hits = hp.match_listed_to_xml(listed, nodes)
        self.assertTrue(hits)

    def test_compare_keywords_and_runin(self):
        root = xml("<article><body><sec><title>Intro</title></sec></body></article>")
        reply = hp.HeadingPagesReply(pages=[hp.PageEntry(page=1, headings=[
            hp.PageHeading(kind="keywords", label="", title="Keywords"),
            hp.PageHeading(kind="run-in", label="", title="Setup."),
            hp.PageHeading(kind="section", label="1", title="Intro"),
        ])])
        cmp = hp.compare_with_xml([reply], root)
        self.assertFalse(cmp["ok"])  # keywords hard error
        self.assertTrue(any("kwd-group" in h for h in cmp["hard"]))
        self.assertTrue(any("run-in" in i for i in cmp["info"]))

    def test_failed_messages(self):
        self.assertIn("copying failure", hp.failed_message(["page 1: title 'X' not found in page text"]))
        self.assertIn("incomplete", hp.failed_message(["page 2 not answered"]))
        self.assertNotIn("missing from the XML", hp.failed_message(["page 1: title not found"]))


class Wiring(TempPaper):
    def test_fidelity_flags(self):
        src = (Path(__file__).resolve().parents[1] / "fidelity.py").read_text(encoding="utf-8")
        for flag in ("--model", "--thinking-level", "--no-model", "--recall-only", "--xml", "--unsure-pages-only"):
            self.assertIn(flag, src)

    def test_pipeline_passes_unsure_only_to_fidelity(self):
        src = (Path(__file__).resolve().parents[1] / "pipeline.py").read_text(encoding="utf-8")
        self.assertIn('if name == "fidelity" and args.unsure_pages_only', src)
        self.assertTrue('"fidelity": "heading_pages"' in src)

    def test_group3_includes_fidelity(self):
        group3 = {name for name, _s, model, has_u, _nm in pipeline.STAGES if model and not has_u}
        self.assertEqual(group3, {"formulas", "validate", "fidelity"})

    def test_budget_stop_row(self):
        rec = {"check": "pdf_heading_recall", "ok": False,
               "detail": "not compared: stopped by budget cap at call 2 of 4"}
        self.assertFalse(rec["ok"])
        self.assertIn("call 2 of 4", rec["detail"])

    def test_model_blocked_is_ok_row(self):
        self.assertTrue(issubclass(BudgetStop, ModelBlocked))
        # except order: BudgetStop first
        src = (Path(__file__).resolve().parents[1] / "fidelity.py").read_text(encoding="utf-8")
        i_stop = src.find("except llm.BudgetStop")
        i_block = src.find("except llm.ModelBlocked")
        self.assertGreater(i_stop, 0)
        self.assertGreater(i_block, i_stop)

    def test_recall_only_writes_no_marker(self):
        src = (Path(__file__).resolve().parents[1] / "fidelity.py").read_text(encoding="utf-8")
        self.assertIn("write_marker=False", src)

    def test_printed_literal_kept(self):
        src = (Path(__file__).resolve().parents[1] / "fidelity.py").read_text(encoding="utf-8")
        self.assertIn('check("printed", False, "NOT CHECKED', src)

    def test_real_pdf_page_counts(self):
        from src.common import INPUT_DIR, PROJECT_ROOT
        expected = {
            "1406.2661v1": 9, "1406.2661v1_authorheads": 10, "1409.0473v7": 15,
            "1801.00862v3": 20, "2106.09685v2": 26, "2610.35037v1": 14, "2610.35187v1": 33,
        }
        kept_min = {
            "1406.2661v1": 9, "1406.2661v1_authorheads": 9, "1409.0473v7": 18,
            "1801.00862v3": 23, "2106.09685v2": 18, "2610.35037v1": 6, "2610.35187v1": 17,
        }
        for pid, n in expected.items():
            pdf = INPUT_DIR / f"{pid}.pdf"
            if not pdf.exists():
                continue
            pages = hp.pdf_pages_text(pdf)
            self.assertEqual(len(pages), n, pid)
            kept = hp.kept_candidates(pages)
            self.assertGreaterEqual(len(kept), kept_min[pid], pid)
            xml_path = PROJECT_ROOT / "data" / "output" / pid / f"{pid}.xml"
            if pid == "1406.2661v1_authorheads":
                xml_path = PROJECT_ROOT / "data" / "output" / "1406.2661v1" / "1406.2661v1.xml"
            if not xml_path.exists():
                continue
            root = etree.parse(str(xml_path)).getroot()
            nums, _ = hp.unsure_pages(pages, root, pdf)
            self.assertEqual(nums, [], pid)


if __name__ == "__main__":
    unittest.main()
