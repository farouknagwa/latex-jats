"""TeX math inside bibliography fields (a .bib / .bbl title with `$\\alpha$-stable`).

Two stages share this module so they agree on which spans are math:

* `formulas` (08) converts every span listed by `ref_math_texts(refs)` to MathML with the same
  engines as the body formulas and writes 08_formulas/ref_formulas.json {tex: {mathml, engine}};
* `assemble` (11) places each span as inline-formula/alternatives (tex-math + mml:math) and finds
  the MathML here by the span's TeX (`ref_mathml_for`).

A span with no MathML (no engine converts it) stays tex-math alone, as in the body.
"""

from __future__ import annotations

import re

from src.texutil import scan_math

# A $...$ span of a reference is placed only inside a title field: a name or a year never holds
# math, and a one-letter inner ("k") found inside a word ("Mackay") is not that formula (review 5.1).
REF_MATH_FIELDS = ("article-title", "chapter-title", "source", "trans-title", "trans-source", "part-title")


def ref_math_inners(latex: str) -> list[str]:
    """Inner TeX of each $...$ span in a bibliography entry's latex (source order)."""
    if not latex or "$" not in latex:
        return []
    return [s.inner for s in scan_math(latex) if s.env == "$" and s.inner]


def field_math_spans(text: str) -> list:
    """The $...$ / \\(...\\) spans of a structured reference field that hold something."""
    return [m for m in scan_math(text or "") if m.env in ("$", "\\(") and m.inner.strip()] \
        if ("$" in (text or "") or "\\(" in (text or "")) else []


def ref_math_texts(refs: list[dict]) -> list[str]:
    """Every distinct TeX (stripped) a reference could place as a formula, in first-seen order:
    the $...$ spans of a mixed-citation's entry latex and of an element-citation's title fields.
    More than assemble places (an unplaced span stays pending there); converting it costs nothing."""
    seen: dict[str, None] = {}
    for ref in refs or []:
        for inner in ref_math_inners(ref.get("latex") or ""):
            if inner.strip():
                seen.setdefault(inner.strip())
        element = ref.get("element") or {}
        for field in REF_MATH_FIELDS:
            for span in field_math_spans(element.get(field) or ""):
                seen.setdefault(span.inner.strip())
    return list(seen)


def ref_mathml_for(ref_mathml: dict | None, tex: str) -> str | None:
    """The stored MathML (mml:-prefixed, as the body's) for a reference span's TeX, or None."""
    if not ref_mathml:
        return None
    entry = ref_mathml.get(tex.strip())
    mathml = entry.get("mathml") if isinstance(entry, dict) else None
    return mathml or None


def formula_xml(fid: str, tex: str, mathml: str | None) -> str:
    """<inline-formula> for one reference span: tex-math, in <alternatives> with the MathML when there
    is one. CDATA keeps backslashes; assemble's formula_ids wraps the TeX as a minimal document."""
    body = tex.replace("]]>", "]]]]><![CDATA[>")
    tex_math = f'<tex-math id="{fid}-tex"><![CDATA[{body}]]></tex-math>'
    inner = f"<alternatives>{tex_math}{mathml}</alternatives>" if mathml else tex_math
    return f'<inline-formula id="{fid}">{inner}</inline-formula>'
