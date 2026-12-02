"""Run pandoc as a LaTeX *parser* and read its JSON AST.

pandoc's own JATS writer is never used: our walker (jats_walk.py) writes every
element. `+raw_tex` makes pandoc keep anything it does not understand as a
RawInline/RawBlock node instead of dropping it.
"""

from __future__ import annotations

import json

from src.common import run_pandoc

READER = "latex+raw_tex"


def parse_latex(latex_document: str) -> dict:
    result = run_pandoc(["-f", READER, "-t", "json"], stdin=latex_document)
    if result.returncode != 0:
        raise RuntimeError(f"pandoc failed: {result.stderr.strip()[:2000]}")
    ast = json.loads(result.stdout)
    ast["_warnings"] = [line for line in result.stderr.splitlines() if line.strip()]
    return ast


def stringify(node) -> str:
    """Plain text of inlines/blocks, close to what a reader sees."""
    if isinstance(node, list):
        return "".join(stringify(n) for n in node)
    if not isinstance(node, dict):
        return ""
    t = node.get("t")
    c = node.get("c")
    if t == "Str":
        return c
    if t in ("Space", "SoftBreak", "LineBreak"):
        return " "
    if t in ("Emph", "Strong", "Underline", "Strikeout", "Superscript", "Subscript", "SmallCaps", "Para", "Plain"):
        return stringify(c)
    if t == "Quoted":
        q = ("“", "”") if c[0]["t"] == "DoubleQuote" else ("‘", "’")
        return q[0] + stringify(c[1]) + q[1]
    if t in ("Span", "Div"):
        return stringify(c[1])
    if t == "Link":
        return stringify(c[1])
    if t == "Image":
        return stringify(c[1])
    if t == "Code":
        return c[1]
    if t == "Math":
        return c[1]
    if t == "RawInline":
        return c[1]
    if t == "Cite":
        return stringify(c[1])
    if t == "Note":
        return ""
    return ""
