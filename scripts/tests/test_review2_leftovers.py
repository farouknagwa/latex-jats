"""REVIEW 2 leftovers after B/C1: 1.7 author-note marks, 6.1 kill-switch restore.

1.8 enumerator source_counts, 1.9 element-citation join, and 2.13 not-compared are
already tested in test_review2_fidelity.py.
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from lxml import etree

import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import assemble  # noqa: E402
import fidelity  # noqa: E402
from src.float_counters import footnote_label_plan  # noqa: E402


def xml(s: str):
    return etree.fromstring(s.encode("utf-8"))


class AuthorNoteMarks(unittest.TestCase):
    def test_class_without_footnotemark_has_no_title_labels(self):
        with tempfile.TemporaryDirectory() as tmp:
            cls = Path(tmp) / "n.cls"
            cls.write_text(
                r"\NeedsTeXFormat{LaTeX2e}\ProvidesClass{n}"
                r"\renewcommand{\thanks}[1]{\@addthanks{#1}}"
                r"\def\@addthanks#1{#1}"
                r"\LoadClass{article}",
                encoding="utf-8")
            tex = (rf"\documentclass{{{cls.as_posix()}}}"
                   r"\author{A}\thanks{note}\begin{document}\maketitle\end{document}")
            pl = footnote_label_plan(tex)
            self.assertFalse(pl.thanks_prints_mark)
            self.assertEqual(pl.title_labels, [])

    def test_article_thanks_still_star(self):
        tex = (r"\documentclass{article}\author{A\thanks{note}}"
               r"\begin{document}\maketitle\end{document}")
        pl = footnote_label_plan(tex)
        self.assertTrue(pl.thanks_prints_mark)
        self.assertEqual(pl.title_labels, ["*"])

    def test_next_fn_mark_does_not_invent(self):
        labels = ["*"]
        self.assertEqual(assemble.next_fn_mark(labels), "*")
        self.assertEqual(assemble.next_fn_mark(labels), "")
        self.assertEqual(assemble.next_fn_mark([]), "")

    def test_pdf_rejects_star_not_next_to_name(self):
        root = xml(
            "<article><front><contrib-group><contrib contrib-type=\"author\">"
            "<name><surname>Preskill</surname><given-names>John</given-names></name>"
            "<xref ref-type=\"author-notes\" rid=\"an1\">*</xref></contrib></contrib-group>"
            "<author-notes><fn id=\"an1\"><label>*</label><p>Keynote.</p></fn></author-notes>"
            "</front><body/></article>")
        pdf = "Quantum Computing in the NISQ era and beyond John Preskill Institute for Quantum"
        r = fidelity.check_author_note_marks(root, pdf)
        self.assertFalse(r["ok"], r)

    def test_empty_mark_passes_when_pdf_has_none(self):
        root = xml(
            "<article><front><contrib-group><contrib contrib-type=\"author\">"
            "<name><surname>Preskill</surname></name>"
            "<xref ref-type=\"author-notes\" rid=\"an1\"></xref></contrib></contrib-group>"
            "<author-notes><fn id=\"an1\"><p>Keynote.</p></fn></author-notes>"
            "</front><body/></article>")
        pdf = "John Preskill Institute for Quantum Information"
        r = fidelity.check_author_note_marks(root, pdf)
        self.assertTrue(r["ok"], r)

    def test_empty_xml_label_matches_empty_plan(self):
        root = xml(
            "<article><front><author-notes><fn id=\"an1\"><p>Keynote.</p></fn>"
            "</author-notes></front><body/></article>")
        got = fidelity.check_footnotes_identity(
            {"footnotes": 0, "footnote_texts": []}, root, {},
            flat_tex=r"\documentclass{article}\begin{document}x\end{document}")
        self.assertTrue(got["ok"], got)
        self.assertFalse(got["data"].get("label_mismatches"), got)

    def test_star_next_to_name_passes(self):
        root = xml(
            "<article><front><contrib-group><contrib contrib-type=\"author\">"
            "<name><surname>Bengio</surname></name>"
            "<xref ref-type=\"author-notes\" rid=\"an1\">*</xref></contrib></contrib-group>"
            "</front><body/></article>")
        r = fidelity.check_author_note_marks(root, "Yoshua Bengio* CIFAR Senior Fellow")
        self.assertTrue(r["ok"], r)


if __name__ == "__main__":
    unittest.main()
