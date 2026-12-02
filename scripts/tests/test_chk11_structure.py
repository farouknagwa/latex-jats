"""CHK-11 structure.json oracle: titles, walker stream/kind/depth, xref-safe titles."""
from __future__ import annotations

import unittest

from lxml import etree

from src.integrity import check_sec_membership


def H(hid, title, role="section", level=1, title_latex=None, **kw):
    d = {"id": hid, "title": title, "title_latex": title_latex if title_latex is not None else title,
         "role": role, "level": level, "label": "", "printed_label": ""}
    d.update(kw)
    return d


def st(*heads):
    return {"headings": list(heads)}


def parse(xml: str):
    return etree.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)


MATCHING = """\
<article>
  <body>
    <sec id="s1"><title>Intro</title><p>x</p>
      <sec id="s1a"><title>Sub</title><p>y</p></sec>
    </sec>
  </body>
  <back>
    <ack id="a1"><title>Thanks</title><p>z</p></ack>
    <app-group>
      <app id="ap1"><title>Appendix</title>
        <sec id="ap1a"><title>Details</title><p>w</p></sec>
      </app>
    </app-group>
  </back>
</article>
"""
MATCHING_ST = st(
    H("h1", "Intro", level=1),
    H("h2", "Sub", level=2),
    H("h3", "Thanks", role="ack", level=1),
    H("h4", "Appendix", role="appendix", level=1),
    H("h5", "Details", role="appendix", level=2),
)


class TestChk11Structure(unittest.TestCase):
    def test_matching(self):
        r = check_sec_membership("", parse(MATCHING), structure=MATCHING_ST)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["level"], "info")
        self.assertEqual(r["data"]["missing_n"], 0)
        self.assertEqual(r["data"]["extra_n"], 0)

    def test_ack_without_title(self):
        xml = """<article><body><sec><title>Intro</title></sec></body>
                 <back><ack id="a1"><p>z</p></ack></back></article>"""
        s = st(H("h1", "Intro"), H("h2", "", role="ack", title_latex=""))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_nested_ack_under_section_is_sec(self):
        xml = """<article><body>
          <sec><title>Statements and Declarations</title>
            <sec><title>Funding.</title><p>x</p></sec>
          </sec></body></article>"""
        s = st(H("h1", "Statements and Declarations", level=1),
               H("h2", "Funding.", role="ack", level=2))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_section_under_ack(self):
        xml = """<article><body><sec><title>Intro</title></sec></body>
          <back><ack><title>Thanks</title>
            <sec><title>Note</title><p>n</p></sec>
          </ack></back></article>"""
        s = st(H("h1", "Intro"), H("h2", "Thanks", role="ack"),
               H("h3", "Note", role="section", level=2))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_level_skipping(self):
        xml = """<article><body>
          <sec><title>Intro</title>
            <sec><title>Deep</title><p>x</p></sec>
          </sec></body></article>"""
        s = st(H("h1", "Intro", level=1), H("h2", "Deep", level=3))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)
        self.assertEqual(r["data"]["misplaced_n"], 0)

    def test_post_appendix_in_back_ok(self):
        xml = """<article><body><sec><title>Intro</title></sec></body>
          <back>
            <app-group><app><title>App</title></app></app-group>
            <sec><title>Declarations</title></sec>
          </back></article>"""
        s = st(H("h1", "Intro"), H("h2", "App", role="appendix"),
               H("h3", "Declarations", role="section", level=1))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_post_appendix_left_in_body_misplaced(self):
        xml = """<article><body>
            <sec><title>Intro</title></sec>
            <sec><title>Declarations</title></sec>
          </body>
          <back><app-group><app><title>App</title></app></app-group></back>
          </article>"""
        s = st(H("h1", "Intro"), H("h2", "App", role="appendix"),
               H("h3", "Declarations", role="section", level=1))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["level"], "error")
        self.assertGreaterEqual(r["data"]["misplaced_n"], 1)

    def test_missing_title(self):
        xml = """<article><body><sec><title>Intro</title></sec></body></article>"""
        s = st(H("h1", "Intro"), H("h2", "Methods"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertFalse(r["ok"])
        self.assertTrue(r["data"]["missing"])

    def test_extra_title(self):
        xml = """<article><body><sec><title>Intro</title></sec>
                 <sec><title>Invented</title></sec></body></article>"""
        s = st(H("h1", "Intro"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertFalse(r["ok"])
        self.assertTrue(r["data"]["extra"])

    def test_renamed(self):
        xml = """<article><body><sec><title>Intro</title></sec>
                 <sec><title>Methodz</title></sec></body></article>"""
        s = st(H("h1", "Intro"), H("h2", "Methods"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertFalse(r["ok"])
        self.assertTrue(r["data"]["missing"])
        self.assertTrue(r["data"]["extra"])

    def test_appendix_as_body_sec_misplaced(self):
        xml = """<article><body><sec><title>Intro</title></sec>
                 <sec><title>App</title></sec></body></article>"""
        s = st(H("h1", "Intro"), H("h2", "App", role="appendix"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertFalse(r["ok"])
        self.assertGreaterEqual(r["data"]["misplaced_n"], 1)

    def test_reorder_siblings_order(self):
        xml = """<article><body>
          <sec><title>B</title></sec>
          <sec><title>A</title></sec>
        </body></article>"""
        s = st(H("h1", "A"), H("h2", "B"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertFalse(r["ok"])
        self.assertGreaterEqual(r["data"]["order_n"], 1)

    def test_cross_stream_order_ok(self):
        xml = """<article><body><sec><title>Intro</title></sec></body>
          <back>
            <app-group><app><title>App</title></app></app-group>
            <ack><title>Thanks</title></ack>
          </back></article>"""
        s = st(H("h1", "Intro"), H("h2", "Thanks", role="ack"),
               H("h3", "App", role="appendix"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_duplicate_titles_paired_in_order(self):
        xml = """<article><body>
          <sec><title>Introduction</title></sec>
          <sec><title>Introduction</title></sec>
        </body></article>"""
        s = st(H("h1", "Introduction"), H("h2", "Introduction"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_duplicate_titles_swapped_with_distinct_pair_is_order(self):
        xml = """<article><body>
          <sec><title>Proof</title></sec>
          <sec><title>Intro</title></sec>
          <sec><title>Proof</title></sec>
        </body></article>"""
        s = st(H("h1", "Intro"), H("h2", "Proof"), H("h3", "Proof"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertFalse(r["ok"])
        self.assertGreaterEqual(r["data"]["order_n"], 1)

    def test_drop_heading_is_extra_in_xml(self):
        xml = """<article><body><sec><title>Intro</title></sec>
                 <sec><title>Dead</title></sec></body></article>"""
        s = st(H("h1", "Intro"), H("h2", "Dead", role="drop"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertFalse(r["ok"])
        self.assertEqual(r["data"]["dropped_n"], 1)
        self.assertTrue(r["data"]["extra"])

    def test_ref_in_title_vs_xref(self):
        xml = """<article><body><sec><title>Convergence of Algorithm """ \
              """<xref ref-type="statement" rid="a">1</xref></title></sec></body></article>"""
        s = st(H("h1", "Convergence of Algorithm 1",
                 title_latex=r"Convergence of Algorithm~\ref{alg:AGF}"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_section_ref_in_title(self):
        xml = """<article><body><sec><title>Lemmas and proofs for Section """ \
              """<xref ref-type="sec" rid="s">3</xref></title></sec></body></article>"""
        s = st(H("h1", "Lemmas and proofs for Section 3",
                 title_latex=r"Lemmas and proofs for Section \ref{x}"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_texorpdfstring_footnote_linebreak_nbsp(self):
        xml = """<article><body>
          <sec><title>Alpha part</title></sec>
          <sec><title>Results</title></sec>
          <sec><title>Line break</title></sec>
        </body></article>"""
        s = st(
            H("h1", "Alpha part", title_latex=r"\texorpdfstring{Alpha}{A} part"),
            H("h2", "Results", title_latex=r"Results\footnote{see appendix}"),
            H("h3", "Line break", title_latex=r"Line\\ break"),
        )
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_printed_label_and_s_prefix_uses_title_latex(self):
        xml = """<article><body><sec><title>General Axioms</title></sec></body></article>"""
        s = st(H("h1", r"\S\,1. General Axioms", title_latex="General Axioms",
                 printed_label="1"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_appendix_a_not_stripped(self):
        xml = """<article><body><sec><title>Intro</title></sec></body>
          <back><app-group><app><title>Appendix A</title></app></app-group></back></article>"""
        s = st(H("h1", "Intro"), H("h2", "Appendix A", role="appendix"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_no_structure(self):
        r = check_sec_membership("", parse(MATCHING), structure=None)
        self.assertFalse(r["ok"])
        self.assertIn("NOT CHECKED", r["detail"])
        self.assertEqual(r["data"]["level"], "error")

    def test_empty_structure_empty_xml(self):
        xml = """<article><body><p>hi</p></body></article>"""
        r = check_sec_membership("", parse(xml), structure={"headings": []})
        self.assertTrue(r["ok"], r)

    def test_shadow_none(self):
        r = check_sec_membership("", parse(MATCHING), structure=None, shadow=True)
        self.assertTrue(r["ok"])
        self.assertEqual(r["data"]["level"], "info")

    def test_footnote_in_title(self):
        xml = """<article><body><sec><title>Results<xref ref-type="fn" rid="fn1">1</xref></title></sec></body></article>"""
        s = st(H("h1", "Results", title_latex=r"Results\footnote{see appendix}"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_footnotemark_and_thanks(self):
        xml = """<article><body>
          <sec><title>Results<xref ref-type="fn" rid="fn1">2</xref> and more</title></sec>
          <sec><title>Thanks<xref ref-type="fn" rid="f">*</xref> here</title></sec>
        </body></article>"""
        s = st(
            H("h1", "Results and more", title_latex=r"Results\footnotemark[2] and more"),
            H("h2", "Thanks here", title_latex=r"Thanks\thanks{to X} here"),
        )
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_math_only_untitled(self):
        xml = """<article><body><sec><title><tex-math>\\ell_1</tex-math></title></sec></body></article>"""
        s = st(H("h1", r"$\ell_1$", title_latex=r"$\ell_1$"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)
        self.assertGreaterEqual(r["data"]["untitled"], 1)

    def test_empty_section(self):
        xml = """<article><body><sec></sec></body></article>"""
        s = st(H("h1", "", title_latex=""))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_texorpdfstring_first_arg_only(self):
        xml = """<article><body>
          <sec><title>Alpha part</title></sec>
          <sec><title><tex-math>\\ell_1</tex-math> part</title></sec>
        </body></article>"""
        s = st(
            H("h1", "Alpha part", title_latex=r"\texorpdfstring{Alpha}{A} part"),
            H("h2", "part", title_latex=r"\texorpdfstring{$\ell_1$}{L1} part"),
        )
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_level_6_capped(self):
        xml = """<article><body>
          <sec><title>Intro</title>
            <sec><title>Deep</title></sec>
          </sec></body></article>"""
        s = st(H("h1", "Intro", level=1), H("h2", "Deep", level=6))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)

    def test_shadow_mismatch_ok_info(self):
        xml = """<article><body><sec><title>Intro</title></sec>
                 <sec><title>Methodz</title></sec></body></article>"""
        s = st(H("h1", "Intro"), H("h2", "Methods"))
        r = check_sec_membership("", parse(xml), structure=s, shadow=True)
        self.assertTrue(r["ok"])
        self.assertEqual(r["data"]["level"], "info")
        self.assertTrue(r["data"]["missing_n"] or r["data"]["extra_n"])
        self.assertTrue(r["detail"].startswith("shadow:"))

    def test_nbsp_tilde(self):
        xml = """<article><body><sec><title>Foo bar</title></sec></body></article>"""
        s = st(H("h1", "Foo bar", title_latex=r"Foo~bar"))
        r = check_sec_membership("", parse(xml), structure=s)
        self.assertTrue(r["ok"], r)


if __name__ == "__main__":
    unittest.main()
