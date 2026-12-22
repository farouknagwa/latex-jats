"""Simulation papers of round 3 (sim_build.py: _alg2, _alg2p, _lang, _marks, _lists): they build, their one-line docstrings fit
the `%` header, their source carries what the sim is for, and the readers that exist today read it (script marks, the
generated-list set-aside of pdf_words calibrated on the _lists PDF)."""
from __future__ import annotations

import re
import shutil
import sys
import tarfile
import unittest
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sim_build  # noqa: E402
from src.script_marks import is_jats_script_mark, parse_script_only, script_only_mark  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
INPUT = ROOT / "data" / "input"
OUTPUT = ROOT / "data" / "output"
NEW = ("1406.2661v1_alg2", "1406.2661v1_alg2p", "1406.2661v1_lang", "1406.2661v1_marks", "1406.2661v1_lists")


def sim_source(name: str) -> str:
    """The main .tex of a built sim archive in data/input ('' when the archive is missing)."""
    path = INPUT / f"{name}.tar.gz"
    if not path.exists():
        return ""
    with tarfile.open(path) as tf:
        return tf.extractfile("adversarial.tex").read().decode("utf-8")


class Variants(unittest.TestCase):
    def test_every_variant_docstring_is_one_line(self):
        """The docstring goes into a `%` comment header: a second line would be live LaTeX."""
        for name, (_base, _main, fn, _extra) in sim_build.VARIANTS.items():
            self.assertTrue(fn.__doc__ and "\n" not in fn.__doc__.strip(), name)

    def test_the_new_variants_are_registered(self):
        for name in NEW:
            self.assertIn(name, sim_build.VARIANTS)

    def test_the_variants_apply_to_the_base_source(self):
        """Every edit lands (sim_build.rep raises on a missing anchor)."""
        base = INPUT / "1406.2661v1.tar.gz"
        if not base.exists():
            self.skipTest("no base archive in data/input")
        with tarfile.open(base) as tf:
            src = tf.extractfile("adversarial.tex").read().decode("utf-8")
        for name in NEW:
            out = sim_build.VARIANTS[name][2](src)
            self.assertNotEqual(out, src, name)

    def test_archives_are_in_input(self):
        for name in NEW:
            self.assertTrue((INPUT / f"{name}.tar.gz").exists() and (INPUT / f"{name}.pdf").exists(), name)


class Alg2Sources(unittest.TestCase):
    def test_algorithm2e_keywords_are_in_the_source(self):
        src = sim_source("1406.2661v1_alg2")
        if not src:
            self.skipTest("no archive")
        for want in (r"\usepackage[ruled,vlined]{algorithm2e}", r"\SetKwInOut{KwIn}{Given}", r"\SetKw{KwRet}{give back}", r"\KwData"):
            self.assertIn(want, src)

    def test_algpseudocode_changes_are_in_the_source(self):
        src = sim_source("1406.2661v1_alg2p")
        if not src:
            self.skipTest("no archive")
        for want in (r"\algrenewcommand\algorithmicrequire", r"\algorithmicend", r"\EndFor", r"\Require"):
            self.assertIn(want, src)

    def test_style_stage_reads_the_alg2_sims(self):
        """digest_style measures the sim's keyword definitions (the paid call is not needed for this)."""
        import digest_style as DS  # noqa: PLC0415
        from src import style as S  # noqa: PLC0415
        src = sim_source("1406.2661v1_alg2")
        if not src:
            self.skipTest("no archive")
        self.assertEqual(DS.measure_alg2e(src, "KwIn").value, "Given")
        self.assertEqual(DS.measure_alg2e(src, "KwRet").value, "give back")
        self.assertEqual(DS.measure_alg2e(src, "KwData").status, "default")
        self.assertIn("KwData", DS.alg2e_names(src, src))
        src2 = sim_source("1406.2661v1_alg2p")
        self.assertEqual(DS.measure_composed(src2, "algorithmicendfor").value, "Ende for")
        self.assertEqual(S.static_word("algorithmicendfor"), "end for")


class LangSource(unittest.TestCase):
    def test_german_is_selected_and_read(self):
        from src import style as S  # noqa: PLC0415
        src = sim_source("1406.2661v1_lang")
        if not src:
            self.skipTest("no archive")
        self.assertEqual(S.language_reading(src)["main"], "german")
        for want in (r"\cref{fig:visuals1,fig:visuals3}", r"\Cref{table:parzen}", r"\autoref{sec:theory}"):
            self.assertIn(want, src)


class MarksSim(unittest.TestCase):
    """m1: the sim's title and authors carry script-only marks; the existing reader (src/script_marks.py, walker, fidelity) reads them."""
    SRC = sim_source("1406.2661v1_marks")

    def spans(self):
        return re.findall(r"\$([^$]+)\$", "\n".join(ln for ln in self.SRC.splitlines() if "Goodfellow$" in ln or "Mirza$" in ln
                                                    or "\\title" in ln or "$^{1}$" in ln))

    def test_the_marks_are_in_the_source(self):
        if not self.SRC:
            self.skipTest("no archive")
        spans = self.spans()
        for want in ("{}^{13}", "_2", "^{1,2}", "^{12}", "^{1}"):
            self.assertIn(want, spans)

    def test_each_mark_is_a_script_only_mark(self):
        if not self.SRC:
            self.skipTest("no archive")
        want = {"{}^{13}": ("sup", "13"), "_2": ("sub", "2"), "^{1,2}": ("sup", "1,2"), "^{12}": ("sup", "12"), "^{1}": ("sup", "1")}
        for tex, kind in want.items():
            self.assertEqual(parse_script_only(tex), kind, tex)
            self.assertEqual(script_only_mark(tex), kind, tex)

    def test_the_walker_emits_marks_not_formulas(self):
        if not self.SRC:
            self.skipTest("no archive")
        from test_script_only_marks import walk_inl  # noqa: PLC0415
        self.assertEqual(walk_inl("{}^{13}"), '<sup id="inl0001">13</sup>')
        self.assertEqual(walk_inl("_2"), '<sub id="inl0001">2</sub>')
        self.assertEqual(walk_inl("^{1,2}"), '<sup id="inl0001">1,2</sup>')
        self.assertEqual(walk_inl("^{12}"), '<sup id="inl0001">12</sup>')

    def test_fidelity_places_them_and_counts_the_title_mark(self):
        if not self.SRC:
            self.skipTest("no archive")
        import fidelity  # noqa: PLC0415
        title = etree.fromstring('<title>Nets for <sup id="inl0001">13</sup>C Tracing and CO<sub id="inl0002">2</sub> Capture</title>')
        self.assertTrue(all(is_jats_script_mark(el) for el in title.iter("sup", "sub")))
        self.assertEqual(fidelity.title_formula_count(title), 2)      # both marks of the title are script marks, each counts as one
        root = etree.fromstring('<article><body><p><sup id="inl0001">13</sup>C CO<sub id="inl0002">2</sub></p></body></article>')
        tokens = {"XJATSINL0001X": {"kind": "INL", "tex": "{}^{13}"}, "XJATSINL0002X": {"kind": "INL", "tex": "_2"}}
        self.assertEqual(fidelity.formula_placement(root, tokens), ([], [], [], 0))


class ListsCalibration(unittest.TestCase):
    """a9: the PDF of _lists prints non-empty \\tableofcontents, \\listoffigures, \\listoftables. pdf_words sets such copies aside
    (COPY_SHARE 0.9) when the source calls a generated-list command. The calibration on this PDF against the base paper's XML
    (2026-12-22): without `generated` 11 clusters; with it 7 are set aside with shares 0.94-1.00 and 4 stay (title-block noise at
    0.68, the base paper's own 2 noise clusters, and one list-tail stretch at 0.89 that two footnote words pull under the
    threshold: advisory, kept). The sim does not prove 0.9 wrong, so the threshold stays."""
    PDF = INPUT / "1406.2661v1_lists.pdf"
    XML = OUTPUT / "1406.2661v1" / "1406.2661v1.xml"
    GENERATED = ["tableofcontents", "listoffigures", "listoftables"]

    def run_compare(self, generated):
        if not self.PDF.exists() or not self.XML.exists() or not shutil.which("pdftotext"):
            self.skipTest("needs the _lists PDF, the base paper's XML in data/output and pdftotext")
        from src import pdf_words  # noqa: PLC0415
        root = etree.parse(str(self.XML)).getroot()
        return pdf_words.compare(root, self.PDF, generated)

    def test_without_the_list_commands_the_copies_are_clusters(self):
        res = self.run_compare(None)
        self.assertGreaterEqual(len(res["clusters"]), 8)

    @staticmethod
    def share(cluster, xml_count) -> float:
        distinct = set(cluster["words"])
        return sum(1 for w in distinct if xml_count.get(w, 0) > 0) / len(distinct)

    def test_with_the_list_commands_the_copies_are_set_aside(self):
        from src import pdf_words  # noqa: PLC0415
        res = self.run_compare(self.GENERATED)
        xml_count = pdf_words.xml_counter(etree.parse(str(self.XML)).getroot())
        copies = [self.share(c, xml_count) for c in res["generated_list_copies"]]
        self.assertGreaterEqual(len(copies), 5)
        self.assertGreaterEqual(min(copies), pdf_words.COPY_SHARE)     # measured 0.92-1.00 on this PDF
        self.assertEqual(pdf_words.COPY_SHARE, 0.9)

    def test_what_stays_is_not_a_copy(self):
        """The title block (new words), the base paper's two noise clusters and one list tail that two footnote words pull
        just under the threshold (0.89) stay clusters: the sim does not show the threshold too strict or too loose."""
        from src import pdf_words  # noqa: PLC0415
        res = self.run_compare(self.GENERATED)
        xml_count = pdf_words.xml_counter(etree.parse(str(self.XML)).getroot())
        rest = sorted(self.share(c, xml_count) for c in res["clusters"])
        self.assertLessEqual(len(rest), 5)
        self.assertTrue(all(r < pdf_words.COPY_SHARE for r in rest), rest)
        self.assertGreaterEqual(rest[-1], 0.85)      # the near miss is documented, not hidden


if __name__ == "__main__":
    unittest.main()
