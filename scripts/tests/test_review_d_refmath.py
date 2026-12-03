"""Review 2026-12-02 item 5.1: a reference's $...$ span is placed in a title field, at a whole-word
position, never inside a name ("Mackay" must not become Mac<inline-formula>k</inline-formula>ay)."""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from assemble import mixed_citation  # noqa: E402


def _ref(segments, latex):
    return {"id": "r1", "latex": latex, "text": "".join(s["text"] for s in segments), "segments": segments}


def test_math_not_inside_surname():
    ref = _ref([
        {"text": "D.", "field": "given-names", "person": 1, "role": "author"},
        {"text": " ", "field": "none", "person": 0},
        {"text": "Mackay", "field": "surname", "person": 1, "role": "author"},
        {"text": ". ", "field": "none", "person": 0},
        {"text": "Fast k-means clustering", "field": "article-title", "person": 0},
        {"text": ". ", "field": "none", "person": 0},
        {"text": "2001", "field": "year", "person": 0},
        {"text": ".", "field": "none", "person": 0},
    ], r"D.~Mackay. \newblock Fast $k$-means clustering. \newblock 2001.")
    xml = mixed_citation(ref, {})
    assert "<surname>Mackay</surname>" in xml
    assert '<article-title>Fast <inline-formula id="r1-rm1">' in xml
    assert "<![CDATA[k]]></tex-math></inline-formula>-means clustering</article-title>" in xml


def test_math_not_inside_a_word_of_the_title():
    ref = _ref([{"text": "Tracking k-nearest neighbours", "field": "article-title", "person": 0}],
               r"Tracking $k$-nearest neighbours")
    xml = mixed_citation(ref, {})
    assert xml.count("<inline-formula") == 1
    assert "Tracking <inline-formula" in xml


def test_later_title_math_not_blocked_by_math_outside_titles():
    ref = _ref([
        {"text": "x", "field": "surname", "person": 1, "role": "author"},
        {"text": ". ", "field": "none", "person": 0},
        {"text": "On R^4 maps", "field": "article-title", "person": 0},
    ], r"$x$. On $R^4$ maps")
    xml = mixed_citation(ref, {})
    assert "<surname>x</surname>" in xml
    assert "<![CDATA[R^4]]>" in xml and xml.count("<inline-formula") == 1
