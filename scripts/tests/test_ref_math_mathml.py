"""Review 2026-12-14 R13b: formulas in reference titles get MathML like the body's.

`formulas` converts every $...$ span of the reference fields (src/refmath.py lists them) with the
body's converters, once per distinct TeX, and `assemble` places tex-math + mml:math in
<alternatives>. A span no engine converts stays tex-math alone."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest
from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from assemble import element_citation, formula_ids, mixed_citation  # noqa: E402
from fidelity import mixed_citation_compare_text  # noqa: E402
from formulas import convert_ref_math  # noqa: E402
from src.refmath import ref_math_texts  # noqa: E402

MML = "http://www.w3.org/1998/Math/MathML"
needs_pandoc = pytest.mark.skipif(shutil.which("pandoc") is None, reason="pandoc not installed")


def _element_ref(title: str, rid: str = "r1") -> dict:
    return {"id": rid, "element": {"publication_type": "journal", "article-title": title, "year": "2020"}}


def _mixed_ref(title: str, rid: str = "r1") -> dict:
    return {"id": rid, "latex": rf"\bibitem{{k}} A. B. \newblock {title}. \newblock 2020.", "text": f"A. B. {title}. 2020.",
            "segments": [{"text": "A. B. ", "field": "none", "person": 0},
                         {"text": title, "field": "article-title", "person": 0},
                         {"text": ". 2020.", "field": "none", "person": 0}]}


def _parse(xml: str, ref: str = "ref"):
    """The assembled fragment as the final article sees it: ids and the PMC tex wrapper added."""
    wrapped = formula_ids(xml)
    return etree.fromstring(f'<{ref} xmlns:mml="{MML}">{wrapped}</{ref}>'.encode("utf-8"))


# ---- which spans are listed ---------------------------------------------------------------

def test_math_in_a_title_is_listed_once():
    refs = [_element_ref(r"The $\alpha$-stable law"), _element_ref(r"More on $\alpha$ again", "r2"),
            _element_ref("No math here", "r3")]
    assert ref_math_texts(refs) == [r"\alpha"]


def test_math_only_title_is_listed():
    assert ref_math_texts([_element_ref(r"$E=mc^2$")]) == ["E=mc^2"]
    assert ref_math_texts([_mixed_ref(r"$E=mc^2$")]) == ["E=mc^2"]


def test_names_and_years_do_not_list_math():
    ref = {"id": "r1", "element": {"article-title": "T", "year": "$2020$"}}
    assert ref_math_texts([ref]) == []


# ---- conversion -----------------------------------------------------------------------------

@needs_pandoc
def test_title_with_alpha_converts_to_mathml():
    got = convert_ref_math([_element_ref(r"The $\alpha$-stable law")], {}, {})
    assert got[r"\alpha"]["engine"] == "pandoc"
    el = etree.fromstring(got[r"\alpha"]["mathml"])
    assert el.tag == f"{{{MML}}}math"
    assert "α" in "".join(el.itertext())


@needs_pandoc
def test_math_only_title_converts():
    got = convert_ref_math([_element_ref(r"$\sin^2\theta_W$")], {}, {})
    assert got[r"\sin^2\theta_W"]["mathml"] and "mml:msup" in got[r"\sin^2\theta_W"]["mathml"]


@needs_pandoc
def test_title_with_a_macro_command():
    refs = [_element_ref(r"Measurement of $\mathbb{R}^4$ and $\Zprimeunknown$ at LEP")]
    got = convert_ref_math(refs, {}, {})
    assert got[r"\mathbb{R}^4"]["mathml"]  # a standard macro converts
    # a command no engine knows keeps tex-math alone: recorded, no MathML, nothing raised
    assert got[r"\Zprimeunknown"] == {"mathml": None, "engine": None}


def test_a_tex_already_converted_in_the_body_is_not_converted_again():
    body_mml = f'<mml:math xmlns:mml="{MML}"><mml:mi>α</mml:mi></mml:math>'
    tokens = {"XJATSINL0001X": {"kind": "INL", "tex": r" \alpha "},
              "XJATSDISP0002X": {"kind": "DISP", "tex": r"\beta"}}
    body = {"XJATSINL0001X": {"mathml": body_mml, "engine": "model"},
            "XJATSDISP0002X": {"mathml": "<mml:math/>", "engine": "pandoc"}}
    got = convert_ref_math([_element_ref(r"The $\alpha$-stable law")], body, tokens)
    assert got == {r"\alpha": {"mathml": body_mml, "engine": "model"}}  # no pandoc run: none installed needed


# ---- placement -------------------------------------------------------------------------------

MATHML_ALPHA = {r"\alpha": {"mathml": f'<mml:math xmlns:mml="{MML}" display="inline"><mml:mi>α</mml:mi></mml:math>', "engine": "pandoc"}}


def test_element_citation_places_tex_math_and_mathml():
    xml = element_citation(_element_ref(r"The $\alpha$-stable law"), MATHML_ALPHA)
    root = _parse(xml)
    formulas = root.findall(".//inline-formula")
    assert len(formulas) == 1
    alt = formulas[0].find("alternatives")
    assert [etree.QName(k).localname for k in alt] == ["tex-math", "math"]
    assert alt.find("tex-math").get("id") == "r1-rm1-tex"
    assert alt.find(f"{{{MML}}}math").get("id") == "r1-rm1-mml"
    assert root.find(".//article-title").text == "The "
    assert formulas[0].tail == "-stable law"


def test_mixed_citation_places_tex_math_and_mathml():
    xml = mixed_citation(_mixed_ref(r"The $\alpha$-stable law"), {}, ref_mathml=MATHML_ALPHA)
    root = _parse(xml)
    alt = root.find(".//inline-formula/alternatives")
    assert alt is not None and alt.find(f"{{{MML}}}math") is not None
    # fidelity reads the same printed text as without MathML: the MathML twin adds no words
    plain = _parse(mixed_citation(_mixed_ref(r"The $\alpha$-stable law"), {}))
    assert mixed_citation_compare_text(root) == mixed_citation_compare_text(plain)
    assert r"\alpha" in mixed_citation_compare_text(root)


def test_no_mathml_leaves_tex_math_alone():
    for xml in (element_citation(_element_ref(r"The $\alpha$-stable law")),
                element_citation(_element_ref(r"The $\alpha$-stable law"), {r"\alpha": {"mathml": None, "engine": None}}),
                element_citation(_element_ref(r"The $\alpha$-stable law"), {})):
        assert "alternatives" not in xml and "mml:math" not in xml
        assert "<tex-math id=\"r1-rm1-tex\"><![CDATA[\\alpha]]></tex-math>" in xml


def test_two_formulas_get_unique_stable_ids():
    ref = _element_ref(r"From $\alpha$ to $\alpha$")
    first = element_citation(ref, MATHML_ALPHA)
    assert first == element_citation(ref, MATHML_ALPHA)  # stable
    root = _parse(first)
    ids = [e.get("id") for e in root.iter() if e.get("id")]
    assert len(ids) == len(set(ids)) == 6  # 2 x (inline-formula, tex-math, mml:math)
