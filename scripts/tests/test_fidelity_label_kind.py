"""Tests for fidelity's label_kind check and shared src.layout identity."""
import sys
import unittest
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import body  # noqa: E402
from fidelity import check_label_kind  # noqa: E402
from src import layout  # noqa: E402
from src.jats_walk import label_kinds  # noqa: E402


class SharedLayoutModule(unittest.TestCase):
    def test_single_definition(self):
        self.assertIs(body.layout_only, layout.layout_only)
        self.assertIs(body.LAYOUT, layout.LAYOUT)


class LabelKindCheck(unittest.TestCase):
    def test_table_label_registered_as_sec_fails(self):
        tex = "\\begin{document}\\section{S}\\begin{table}\\caption{T}\\label{tab:bleu}\\end{table}\\end{document}"
        walk_labels = {"tab:bleu": {"id": "sec1", "type": "sec", "text": "1"}}
        res = check_label_kind(tex, walk_labels)
        self.assertFalse(res["ok"])
        self.assertEqual(res["data"]["level"], "error")
        self.assertTrue(any("tab:bleu" in m for m in res["data"]["mismatches"]))

    def test_matching_float_labels_pass(self):
        tex = ("\\begin{document}\\begin{table}\\caption{T}\\label{tab:a}\\end{table}"
               "\\begin{figure}\\caption{F}\\label{fig:b}\\end{figure}\\end{document}")
        walk_labels = {"tab:a": {"id": "tab1", "type": "table", "text": "1"},
                       "fig:b": {"id": "fig1", "type": "fig", "text": "1"}}
        res = check_label_kind(tex, walk_labels)
        self.assertTrue(res["ok"])
        self.assertEqual(res["data"]["mismatches"], [])

    def test_deliberate_section_label_with_table_word_passes_with_note(self):
        tex = "\\begin{document}\\section{Overview}\\label{sec:ov}\\end{document}"
        walk_labels = {"sec:ov": {"id": "sec1", "type": "sec", "text": "1"}}
        root = etree.fromstring('<article><body><p>See Table <xref ref-type="sec" rid="sec1">1</xref>.</p></body></article>')
        res = check_label_kind(tex, walk_labels, root)
        self.assertTrue(res["ok"])
        self.assertEqual(res["data"]["level"], "info")
        self.assertTrue(any("Table before" in n for n in res["data"]["notes"]))

    def test_missing_walk_labels_fails_not_checked(self):
        res = check_label_kind("\\begin{document}\\end{document}", None)
        self.assertFalse(res["ok"])
        self.assertIn("NOT CHECKED", res["detail"])

    def test_dead_code_labels_ignored(self):
        tex = ("\\begin{document}\\iffalse\\begin{figure}\\label{fig:dead}\\end{figure}\\fi"
               "\\section{S}\\label{fig:dead}\\end{document}")
        self.assertEqual(label_kinds(tex).get("fig:dead"), None)


if __name__ == "__main__":
    unittest.main()
