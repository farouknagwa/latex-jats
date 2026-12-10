"""REVIEW 2 (Track B): fidelity checks that a content change must fail.

Each test builds a small source / XML pair, checks that the faithful XML passes and that the
changed XML (the reviewer's mutation) fails."""
from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
import zipfile
from collections import Counter
from pathlib import Path
from unittest import mock

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import fidelity  # noqa: E402
import package  # noqa: E402
import validate  # noqa: E402
from src import integrity as I  # noqa: E402

MML = "http://www.w3.org/1998/Math/MathML"


def xml(s: str):
    return etree.fromstring(s.encode("utf-8"))


def math(body: str) -> str:
    return f'<math xmlns="{MML}">{body}</math>'


# ---- 2.1 MathML -----------------------------------------------------------------------------

class FormulaMathml(unittest.TestCase):
    TOK = "XJATSINL0001X"
    GOOD = "<mi>a</mi><mo>+</mo><mn>2</mn>"

    def run_check(self, xml_math: str | None, engine: str = "pandoc", **kw):
        inner = math(xml_math) if xml_math is not None else ""
        root = xml(f'<article><body><p>Let <inline-formula id="inl0001"><tex-math>a+2</tex-math>{inner}'
                   f'</inline-formula>.</p></body></article>')
        tokens = {self.TOK: {"kind": "INL", "tex": "a+2"}}
        formulas = {self.TOK: {"mathml": math(self.GOOD), "engine": engine, **kw}}
        return I.check_formula_mathml(root, tokens, formulas)

    def test_faithful_passes(self):
        r = self.run_check(self.GOOD)
        self.assertTrue(r["ok"], r)

    def test_sign_changed_fails(self):
        r = self.run_check("<mi>a</mi><mo>-</mo><mn>2</mn>")
        self.assertFalse(r["ok"], r)

    def test_lost_mn_fails(self):
        r = self.run_check("<mi>a</mi><mo>+</mo>")
        self.assertFalse(r["ok"], r)

    def test_lost_mathml_fails(self):
        r = self.run_check(None)
        self.assertFalse(r["ok"], r)
        self.assertIn("lost", r["detail"])

    def test_model_rewrite_without_accepted_call_fails(self):
        r = self.run_check(self.GOOD, engine="model", source_tex="a+2", tex_for_mathml="a+2")
        self.assertFalse(r["ok"], r)

    def test_model_rewrite_with_accepted_call_passes(self):
        with tempfile.TemporaryDirectory() as d:
            call = Path(d) / "x_formulas_1"
            call.mkdir()
            (call / "call.json").write_text(json.dumps({"step": "formulas", "status": "success"}))
            (call / "response_text.txt").write_text(json.dumps(
                {"formulas": [{"token": self.TOK, "tex_for_mathml": "a+2"}]}))
            inner = math(self.GOOD)
            root = xml(f'<article><body><p><inline-formula id="inl0001"><tex-math>a+2</tex-math>{inner}'
                       f'</inline-formula></p></body></article>')
            r = I.check_formula_mathml(
                root, {self.TOK: {"kind": "INL", "tex": "a+2"}},
                {self.TOK: {"mathml": math(self.GOOD), "engine": "model", "source_tex": "a+2",
                            "tex_for_mathml": "a+2"}},
                call_logs_dir=Path(d))
            self.assertTrue(r["ok"], r)

    def test_tokens_independent_of_engine(self):
        self.assertEqual(I.tex_math_tokens(r"\frac{x}{2} \leq \sin y"),
                         I.mathml_tokens(xml(math("<mfrac><mi>x</mi><mn>2</mn></mfrac><mo>≤</mo>"
                                                  "<mi>sin</mi><mi>y</mi>"))))


# ---- 2.2 citation / reference targets --------------------------------------------------------

DOC = "\\begin{document}\n%s\n\\end{document}\n"
REFS = [{"key": "k1", "id": "bib1"}, {"key": "k2", "id": "bib2"}]


class XrefTargets(unittest.TestCase):
    SRC = DOC % r"First \cite{k1} then \cite{k2}."

    def body(self, r1: str, r2: str):
        return xml(f'<article><body><p>First <xref ref-type="bibr" rid="{r1}">1</xref> then '
                   f'<xref ref-type="bibr" rid="{r2}">2</xref>.</p></body></article>')

    def test_faithful_passes(self):
        r = I.check_xref_targets(self.body("bib1", "bib2"), self.SRC, REFS, {})
        self.assertTrue(r["ok"], r)

    def test_retargeted_cite_fails(self):
        r = I.check_xref_targets(self.body("bib1", "bib1"), self.SRC, REFS, {})
        self.assertFalse(r["ok"], r)
        self.assertEqual(r["data"]["lost"], {"bib2": 1})

    def test_retargeted_ref_fails(self):
        src = DOC % r"See Figure \ref{fig:a} and Figure \ref{fig:b}."
        labels = {"fig:a": {"id": "fig1"}, "fig:b": {"id": "fig2"}}
        root = xml('<article><body><p>See Figure <xref ref-type="fig" rid="fig1">1</xref> and Figure '
                   '<xref ref-type="fig" rid="fig1">2</xref>.</p></body></article>')
        r = I.check_xref_targets(root, src, [], labels)
        self.assertFalse(r["ok"], r)

    def test_swapped_cites_fail_order(self):
        """Both targets still linked once, but in the other order: CHK-02 sees it (qqx tokens)."""
        ok = I.check_order(self.body("bib1", "bib2"), self.SRC, refs=REFS)
        bad = I.check_order(self.body("bib2", "bib1"), self.SRC, refs=REFS)
        self.assertTrue(ok["ok"], ok)
        self.assertFalse(bad["ok"], bad)


# ---- 2.12 / 2.5 / 2.6 order ------------------------------------------------------------------

class OrderCheck(unittest.TestCase):
    def test_crash_is_a_failure(self):
        root = xml("<article><body><p>Hello.</p></body></article>")
        with mock.patch.object(I, "_body_main_order_deletions", side_effect=RuntimeError("boom")):
            for shadow in (True, False):
                r = I.check_order(root, "Hello.", shadow=shadow, as_error=False)
                self.assertFalse(r["ok"], r)
                self.assertIn("boom", r["data"]["crashed"])

    def test_swapped_inline_formulas_fail(self):
        src = DOC % r"Let $x$ and $y$ be given."
        good = xml('<article><body><p>Let <inline-formula id="inl0001"><tex-math>x</tex-math></inline-formula>'
                   ' and <inline-formula id="inl0002"><tex-math>y</tex-math></inline-formula> be given.</p>'
                   '</body></article>')
        bad = xml('<article><body><p>Let <inline-formula id="inl0002"><tex-math>y</tex-math></inline-formula>'
                  ' and <inline-formula id="inl0001"><tex-math>x</tex-math></inline-formula> be given.</p>'
                  '</body></article>')
        self.assertTrue(I.check_order(good, src, refs=[])["ok"])
        r = I.check_order(bad, src, refs=[])
        self.assertFalse(r["ok"], r)
        self.assertGreater(r["data"]["order_by_segment"].get("formula_order", 0), 0)

    def test_formulas_swapped_between_theorems_fail(self):
        """A theorem stays in place (only floats and algorithms move): its formulas are main stream."""
        src = DOC % (r"\begin{theorem}Let $x$ hold.\end{theorem} \begin{theorem}Let $y$ hold.\end{theorem}")

        def thm(a, b):
            return xml('<article><body>'
                       f'<statement id="st1"><p>Let <inline-formula id="inl{a}"><tex-math>x</tex-math>'
                       '</inline-formula> hold.</p></statement>'
                       f'<statement id="st2"><p>Let <inline-formula id="inl{b}"><tex-math>y</tex-math>'
                       '</inline-formula> hold.</p></statement></body></article>')
        self.assertEqual(I.check_order(thm("0001", "0002"), src, refs=[])["data"]["order_by_segment"]
                         .get("formula_order", 0), 0)
        r = I.check_order(thm("0002", "0001"), src, refs=[])
        self.assertGreater(r["data"]["order_by_segment"].get("formula_order", 0), 0, r)

    def test_swapped_algorithm_steps_fail(self):
        src = DOC % (r"\begin{algorithm}\begin{algorithmic}\STATE Sample the noise"
                     r"\STATE Update the weights\end{algorithmic}\end{algorithm}")

        def alg(a, b):
            return xml('<article><body><statement content-type="algorithm"><list>'
                       f'<list-item><p>{a}</p></list-item><list-item><p>{b}</p></list-item>'
                       '</list></statement></body></article>')
        good = alg("Sample the noise", "Update the weights")
        bad = alg("Update the weights", "Sample the noise")
        self.assertEqual(I.algorithm_order_deletions(src, good), 0)
        self.assertGreater(I.algorithm_order_deletions(src, bad), 0)


class DispLabels(unittest.TestCase):
    TOKENS = {"XJATSDISP0001X": {"kind": "DISP", "tags": ["(1)"], "auto_number": True},
              "XJATSDISP0002X": {"kind": "DISP", "tags": ["(2)"], "auto_number": True}}
    SRC = DOC % r"\begin{equation}a\end{equation} \begin{equation}b\end{equation}"

    def root(self, l1, l2):
        return xml(f'<article><body><disp-formula id="disp0001"><label>{l1}</label></disp-formula>'
                   f'<disp-formula id="disp0002"><label>{l2}</label></disp-formula></body></article>')

    def test_faithful_passes(self):
        r = I.check_disp_labels(self.root("(1)", "(2)"), self.TOKENS, self.SRC)
        self.assertTrue(r["ok"], r)

    def test_swapped_labels_fail(self):
        r = I.check_disp_labels(self.root("(2)", "(1)"), self.TOKENS, self.SRC)
        self.assertFalse(r["ok"], r)

    def test_label_count_against_source(self):
        r = I.check_disp_labels(self.root("(1)", "(2)"), self.TOKENS,
                                DOC % r"\begin{equation}a\end{equation} \[b\]")
        self.assertFalse(r["ok"], r)


# ---- 2.3 table cells in order ----------------------------------------------------------------

class TableCellOrder(unittest.TestCase):
    def table(self, rows):
        body = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in row) + "</tr>" for row in rows)
        return xml(f'<article><body><table-wrap id="tab1"><table>{body}</table></table-wrap></body></article>')

    def test_swapped_numbers_fail(self):
        src = r"\begin{table}\begin{tabular}{cc} 0.91 & 0.87 \\ 0.75 & 0.66 \end{tabular}\end{table}"
        good = I.check_float_units(self.table([["0.91", "0.87"], ["0.75", "0.66"]]), src)
        bad = I.check_float_units(self.table([["0.87", "0.91"], ["0.75", "0.66"]]), src)
        self.assertTrue(good["ok"], good)
        self.assertFalse(bad["ok"], bad)

    def test_swapped_image_rows_fail(self):
        src = (r"\begin{table}\begin{tabular}{cc} \includegraphics{a.png} & \includegraphics{b.png} \\"
               r" (a) & (b) \end{tabular}\end{table}")
        img = '<graphic xmlns:xlink="http://www.w3.org/1999/xlink" xlink:href="{}"/>'
        rows = [[img.format("a.png"), img.format("b.png")], ["(a)", "(b)"]]
        self.assertTrue(I.check_float_units(self.table(rows), src)["ok"])
        r = I.check_float_units(self.table(rows[::-1]), src)
        self.assertFalse(r["ok"], r)


# ---- 2.4 front prose; bibliography words ------------------------------------------------------

class FrontOrder(unittest.TestCase):
    SRC = DOC % r"\begin{abstract}We study cats and not dogs.\end{abstract}"
    FRONT = {"abstract_latex": "We study cats and not dogs."}

    def root(self, text):
        return xml(f"<article><front><article-meta><abstract><p>{text}</p></abstract>"
                   "</article-meta></front><body/></article>")

    def test_faithful_passes(self):
        self.assertTrue(I.check_front_order(self.root("We study cats and not dogs."), self.FRONT, self.SRC)["ok"])

    def test_swapped_words_fail(self):
        self.assertFalse(I.check_front_order(self.root("We study dogs and not cats."), self.FRONT, self.SRC)["ok"])

    def test_dropped_word_fails(self):
        self.assertFalse(I.check_front_order(self.root("We study cats and dogs."), self.FRONT, self.SRC)["ok"])


class BibliographyAllowance(unittest.TestCase):
    def test_bibliography_word_inserted_into_body_is_extra(self):
        root = xml('<article><front/><body><p>Hi zebra.</p></body><back><ref-list>'
                   '<ref id="bib1"><mixed-citation>Zebra quasars.</mixed-citation></ref></ref-list>'
                   '</back></article>')
        r = I.check_words_extras("testpid", root, {"words": {"hi": 1, "zebra": 1, "quasars": 1}},
                                 r"Hi. \begin{thebibliography}{1}\bibitem{k1} Zebra quasars.\end{thebibliography}",
                                 macros={}, refs=[{"key": "k1", "id": "bib1", "text": "Zebra quasars."}],
                                 config={}, drops=[], shadow=True)
        self.assertGreaterEqual(r["data"]["extras_total"], 1, r)


# ---- 2.7 / 1.9 references --------------------------------------------------------------------

class StructuredRefs(unittest.TestCase):
    ENTRY = {"fields": {"author": "Smith, John and Jones, Kate", "year": "2001", "volume": "3",
                        "pages": "10--20"}}

    def ref(self, a, b, year="2001", vol="3"):
        return xml(f'<ref id="bib1"><element-citation><person-group person-group-type="author">'
                   f'<name><surname>{a}</surname></name><name><surname>{b}</surname></name></person-group>'
                   f'<year>{year}</year><volume>{vol}</volume><fpage>10</fpage><lpage>20</lpage>'
                   f'</element-citation></ref>')

    def test_faithful_passes(self):
        self.assertEqual(I.structured_ref_field_problems(self.ENTRY, self.ref("Smith", "Jones")), [])

    def test_swapped_authors_fail(self):
        self.assertTrue(I.structured_ref_field_problems(self.ENTRY, self.ref("Jones", "Smith")))

    def test_swapped_year_volume_fail(self):
        self.assertTrue(I.structured_ref_field_problems(self.ENTRY, self.ref("Smith", "Jones", "3", "2001")))

    def test_article_title_and_source_match(self):
        entry = {"type": "article", "fields": {"author": "Smith, John", "title": "On nets",
                                              "journal": "Nature", "year": "2001"}}
        el = xml('<ref id="bib1"><element-citation><article-title>On nets</article-title>'
                 '<source>Nature</source><year>2001</year></element-citation></ref>')
        self.assertEqual(I.structured_ref_field_problems(entry, el), [])

    def test_swapped_title_fails(self):
        entry = {"type": "article", "fields": {"title": "On nets", "journal": "Nature", "year": "2001"}}
        el = xml('<ref id="bib1"><element-citation><article-title>Nature</article-title>'
                 '<source>On nets</source><year>2001</year></element-citation></ref>')
        probs = I.structured_ref_field_problems(entry, el)
        self.assertTrue(any("article-title" in p for p in probs), probs)
        self.assertTrue(any(p.startswith("source ") for p in probs), probs)

    def test_arxiv_id_stripped_from_journal_still_matches(self):
        entry = {"type": "article",
                 "fields": {"title": "Learning", "journal": "arXiv preprint arXiv:2606.26478", "year": "2026"}}
        el = xml('<ref id="bib1"><element-citation><article-title>Learning</article-title>'
                 '<source>arXiv preprint</source><year>2026</year></element-citation></ref>')
        self.assertEqual(I.structured_ref_field_problems(entry, el), [])

    def test_empty_title_either_side_skips(self):
        entry = {"type": "article", "fields": {"title": "On nets", "journal": "Nature"}}
        el = xml('<ref id="bib1"><element-citation><source>Nature</source></element-citation></ref>')
        self.assertEqual(I.structured_ref_field_problems(entry, el), [])

    def test_live_2610_structured_xml_passes_title_source(self):
        root = Path(__file__).resolve().parents[2] / "data" / "output" / "2610.35187v1"
        xml_path = root / "2610.35187v1.xml"
        refs_path = root / "06_references" / "references.json"
        if not xml_path.is_file() or not refs_path.is_file():
            self.skipTest("no live 2610.35187v1 output")
        tree = etree.parse(str(xml_path))
        refs = json.loads(refs_path.read_text(encoding="utf-8"))["refs"]
        n = 0
        for r in refs:
            if not r.get("element"):
                continue
            el = tree.find(f".//ref[@id='{r['id']}']")
            self.assertIsNotNone(el, r.get("key"))
            probs = I.structured_ref_field_problems(r.get("raw"), el)
            self.assertEqual(probs, [], f"{r.get('key')}: {probs}")
            n += 1
        self.assertGreater(n, 0)

    def test_element_citation_parts_joined_with_space(self):
        root = xml('<article><back><ref-list><ref id="bib1"><element-citation><person-group>'
                   '<name><surname>Smith</surname><given-names>J</given-names></name></person-group>'
                   '<source>Nature</source></element-citation></ref></ref-list></back></article>')
        bags = I.xml_zone_bags(root)
        ref = next(c for z, c in bags.items() if z.startswith("ref:"))
        self.assertIn("smith", ref)
        self.assertIn("nature", ref)
        cite = root.find(".//element-citation")
        self.assertIn("Smith J", " ".join(fidelity._citation_text_outside_ids(cite).split()))


# ---- 2.8 links; 2.9 graphics -----------------------------------------------------------------

class Urls(unittest.TestCase):
    SRC = DOC % r"Code at \url{https://example.org/code}."

    def root(self, href):
        return xml('<article xmlns:xlink="http://www.w3.org/1999/xlink"><body><p>Code at '
                   f'<ext-link ext-link-type="uri" xlink:href="{href}">{href}</ext-link>.</p></body></article>')

    def test_faithful_passes(self):
        self.assertTrue(I.check_urls(self.root("https://example.org/code"), self.SRC)["ok"])

    def test_changed_href_fails(self):
        self.assertFalse(I.check_urls(self.root("https://example.org/other"), self.SRC)["ok"])

    def test_dropped_link_fails(self):
        root = xml("<article><body><p>Code at https://example.org/code.</p></body></article>")
        self.assertFalse(I.check_urls(root, self.SRC)["ok"])


class Graphics(unittest.TestCase):
    SRC = DOC % r"\includegraphics{a.pdf} \includegraphics{b.pdf}"

    def root(self, *hrefs):
        g = "".join(f'<graphic xlink:href="{h}"/>' for h in hrefs)
        return xml(f'<article xmlns:xlink="http://www.w3.org/1999/xlink"><body>{g}</body></article>')

    def test_faithful_passes(self):
        self.assertTrue(I.check_graphics(self.root("a.pdf", "b.pdf"), self.SRC)["ok"])

    def test_swapped_graphics_fail(self):
        self.assertFalse(I.check_graphics(self.root("b.pdf", "a.pdf"), self.SRC)["ok"])


# ---- footnotes (2.8 shortcut, 2.10 marks) ----------------------------------------------------

class Footnotes(unittest.TestCase):
    def test_truncated_note_is_not_a_match(self):
        self.assertFalse(fidelity._fn_soft_match("a long note with words", "a long note"))
        self.assertTrue(fidelity._fn_soft_match("a long note", "a long note with words"))

    def test_truncated_author_note_fails(self):
        inv = {"footnotes": 1, "footnote_texts": ["equal contribution and more"]}
        front = {"authors": [{"notes": ["equal contribution and more"]}]}
        good = xml('<article><front><author-notes><fn id="an1"><p>equal contribution and more</p></fn>'
                   '</author-notes></front><body/></article>')
        bad = xml('<article><front><author-notes><fn id="an1"><p>equal contribution and</p></fn>'
                  '</author-notes></front><body/></article>')
        self.assertTrue(fidelity.check_footnotes_identity(inv, good, front)["ok"])
        r = fidelity.check_footnotes_identity(inv, bad, front)
        self.assertFalse(r["ok"], r)

    def test_mark_opening_other_label_fails(self):
        root = xml('<article><body><p>A<xref ref-type="fn" rid="fn1">2</xref> and'
                   '<xref ref-type="fn" rid="fn2">1</xref>.</p><fn-group>'
                   '<fn id="fn1"><label>1</label><p>First note.</p></fn>'
                   '<fn id="fn2"><label>2</label><p>Second note.</p></fn></fn-group></body></article>')
        inv = {"footnotes": 2, "footnote_texts": ["First note.", "Second note."]}
        r = fidelity.check_footnotes_identity(inv, root, {})
        self.assertFalse(r["ok"], r)
        self.assertTrue(r["data"]["mark_label_mismatches"])


# ---- 1.8 CHK-10 ------------------------------------------------------------------------------

class EnumeratorSourceLinks(unittest.TestCase):
    def test_source_eqref_not_judged(self):
        root = xml('<article><body><p>We use either <xref ref-type="disp-formula" rid="disp1">(1)</xref>'
                   ' the top vectors or (2) the bottom vectors.</p>'
                   '<disp-formula id="disp1"><label>(1)</label></disp-formula></body></article>')
        self.assertEqual(fidelity.check_enumerator_xrefs(root)["data"]["bad"], ["(1) -> disp1"])
        r = fidelity.check_enumerator_xrefs(root, source_counts={"disp1": 1})
        self.assertFalse(r["data"].get("bad"), r)


# ---- 2.11 validate fix fingerprint -----------------------------------------------------------

class ValidateFingerprint(unittest.TestCase):
    def test_link_graphic_and_mathml_changes_are_seen(self):
        base = ('<p xmlns:xlink="http://www.w3.org/1999/xlink">See <xref ref-type="fig" rid="{rid}">1</xref>'
                '{g}<inline-formula>' + math("<mi>x</mi><mo>{op}</mo><mn>1</mn>") + '</inline-formula></p>')
        g = '<graphic xlink:href="a.png"/>'
        ref = validate.structure_fingerprint(xml(base.format(rid="fig1", g=g, op="+")))
        self.assertEqual(ref, validate.structure_fingerprint(xml(base.format(rid="fig1", g=g, op="+"))))
        self.assertNotEqual(ref, validate.structure_fingerprint(xml(base.format(rid="fig2", g=g, op="+"))))
        self.assertNotEqual(ref, validate.structure_fingerprint(xml(base.format(rid="fig1", g="", op="+"))))
        self.assertNotEqual(ref, validate.structure_fingerprint(xml(base.format(rid="fig1", g=g, op="-"))))
        # the word fingerprint alone does not see a re-pointed link
        self.assertEqual(validate.fingerprint(xml(base.format(rid="fig1", g=g, op="+")))[0],
                         validate.fingerprint(xml(base.format(rid="fig2", g=g, op="+")))[0])


# ---- 2.14 package verify ---------------------------------------------------------------------

class PackageVerify(unittest.TestCase):
    PID = "9999.00001v1"

    def build(self, d: Path, member_bytes: bytes | None = None, extra_member: bool = False) -> list[str]:
        pkg = d / "15_package"
        pkg.mkdir()
        xml_bytes = b"<article/>"
        (pkg / f"{self.PID}.xml").write_bytes(xml_bytes)
        sha = hashlib.sha256(xml_bytes).hexdigest()
        (pkg / "manifest.json").write_text(json.dumps({"xml_sha256": sha, "files": []}))
        (pkg / "checksums.sha256").write_text(f"{sha}  {self.PID}.xml\n")
        with zipfile.ZipFile(d / f"{self.PID}.zip", "w") as z:
            for name in ("manifest.json", "checksums.sha256", f"{self.PID}.xml"):
                data = (pkg / name).read_bytes()
                if name.endswith(".xml") and member_bytes is not None:
                    data = member_bytes
                z.writestr(f"{self.PID}/{name}", data)
            if extra_member:
                z.writestr(f"{self.PID}/stray.txt", b"x")
        with mock.patch.object(package, "stage_dir", lambda pid, stage, create=True: pkg), \
             mock.patch.object(package, "paper_dir", lambda pid: d), \
             mock.patch.object(package, "final_xml_sha256", lambda pid: sha):
            return package.verify(self.PID)

    def test_sound_package(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(self.build(Path(d)), [])

    def test_zip_member_content_differs(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(self.build(Path(d), member_bytes=b"<article>changed</article>"))

    def test_zip_extra_member(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(self.build(Path(d), extra_member=True))


# ---- 2.13 a check that could not run is not a pass -------------------------------------------

class NotComparedFails(unittest.TestCase):
    def test_heading_pages_model_off_fails(self):
        src = (Path(__file__).resolve().parents[1] / "src" / "heading_pages.py").read_text(encoding="utf-8")
        self.assertIn('"ok": False', src)
        self.assertIn("not compared: model calls off", src)
        self.assertNotRegex(src, r'"ok": True,\s*\n\s*"detail": "not compared: model calls off')

    def test_fidelity_pdf_checks_fail_without_pdf(self):
        src = (Path(__file__).resolve().parents[1] / "fidelity.py").read_text(encoding="utf-8")
        self.assertIn('check("pdf_labels", False, "NOT CHECKED:', src)
        self.assertIn('check("xref_form", False, "NOT CHECKED:', src)
        self.assertIn('check("pdf_heading_recall", False', src)

    def test_status_not_compared_regardless_of_ok(self):
        import status
        for ok in (True, False):
            fid = {"checks": [{"check": "pdf_heading_recall", "ok": ok,
                               "detail": "not compared: model calls off (9 pages, 2 calls)"}]}
            self.assertEqual(len(status.not_compared(fid)), 1, ok)


# ---- 2.15 CHK-15 report ----------------------------------------------------------------------

class IntegrityReportFields(unittest.TestCase):
    def test_fields_read_from_checks(self):
        checks = [
            {"check": "references", "ok": False, "data": {"mismatched": ["bib3"],
                                                          "field_problems": {"bib3": ["year"]}}},
            {"check": "unicode", "ok": False, "data": {"lost": ["é"]}},
            {"check": "enumerator_xrefs", "ok": True, "data": {"level": "warn", "bad": ["(1)->disp1"]}},
            {"check": "formula_mathml", "ok": False, "data": {"problems": ["inl1: sign"]}},
        ]
        root = xml("<article><body><p>x</p></body></article>")
        rep = I.build_integrity_report("p", root, "x", checks, excused=[{"word": "w"}])
        s = rep["summary"]
        self.assertEqual(s["refs_failed"], ["bib3"])
        self.assertEqual(s["ref_field_problems"], {"bib3": ["year"]})
        self.assertEqual(s["unicode_failed"], ["é"])
        self.assertEqual(s["enumerator_xrefs"], ["(1)->disp1"])
        self.assertEqual(s["excuses"], [{"word": "w"}])
        self.assertEqual(s["formula_mathml_failed"], ["inl1: sign"])


if __name__ == "__main__":
    unittest.main()
