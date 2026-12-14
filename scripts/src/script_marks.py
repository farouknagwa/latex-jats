"""An inline formula that is only a raised or lowered mark is text, not mathematics.

The rule (one for every mark, so 1-9 and 10+ look the same): a lone ^ or _ with an empty or
absent base (`$^{12}$`, `${}^{13}$C`, `$_{10}$`) whose script is a short run of
  - marks: digits, Latin letters and `*`, separated by commas (`1`, `1,2`, `a`, `1a`, `a,b`), or
  - a charge: digits then + or - (`+`, `2+`, `-`), or
  - one known symbol command (`\\dagger`, `\\star`, ...)
becomes JATS <sup>/<sub>. Letters keep their math italic (<sup><italic>a</italic></sup>); - prints
as the minus sign math mode gives it. A symbol command's glyph comes from the formula-stage
MathML; without it the formula stays a formula. Anything else (`$x^2$`, `$^{a+b}$`,
`$^{\\alpha}$`) is mathematics and stays MathML.
"""

from __future__ import annotations

import re
from xml.sax.saxutils import escape

from lxml import etree

# Walker ids are prefix + "inl" + digits (XJATSINL0124X → inl0124).
INL_MARK_ID_RE = re.compile(r"inl\d+$", re.I)

# Symbol commands a footnote / affiliation mark is made of.
SYMBOL_COMMANDS = frozenset({
    "star", "ast", "dagger", "dag", "ddagger", "ddag", "S", "P", "circ", "bullet", "prime",
    "sharp", "flat", "natural", "diamond", "|",
})
_MARK = r"[0-9A-Za-z*]+"
_RUN = rf"{_MARK}(?:\s*,\s*{_MARK})*|[0-9]*[+-]"
_SYMBOL = r"\\(?:" + "|".join(sorted((re.escape(c) for c in SYMBOL_COMMANDS), key=len, reverse=True)) + r")(?![A-Za-z])"
_SCRIPT_ONLY = re.compile(
    r"^\s*(?:\{\s*\})?\s*(?P<script>[\^_])\s*"
    rf"(?:\{{\s*(?P<braced>{_RUN}|{_SYMBOL})\s*}}|(?P<bare>[0-9A-Za-z*+-]|{_SYMBOL}))\s*$"
)


def parse_script_only(tex: str) -> tuple[str, str] | None:
    """('sup'|'sub', script TeX) if `tex` is only a mark script by the rule above; else None."""
    m = _SCRIPT_ONLY.fullmatch(tex or "")
    if not m:
        return None
    inner = m.group("braced") or m.group("bare")
    return ("sup" if m.group("script") == "^" else "sub"), inner


def _mathml_text(mathml: str | None) -> str | None:
    if not mathml or not str(mathml).strip():
        return None
    try:
        el = etree.fromstring(str(mathml).encode("utf-8"))
    except etree.XMLSyntaxError:
        return None
    text = "".join(el.itertext()).strip()
    return text or None


def _run_xml(inner: str) -> str:
    """Script TeX as JATS inline XML: letters in <italic>, - as the math minus, no spaces."""
    out = []
    for m in re.finditer(r"[A-Za-z]+|[^A-Za-z\s]", inner):
        tok = m.group(0)
        if tok[0].isalpha():
            out.append(f"<italic>{tok}</italic>")
        else:
            out.append(escape("−" if tok == "-" else tok))
    return "".join(out)


def script_only_mark(tex: str, mathml: str | None = None) -> tuple[str, str] | None:
    """('sup'|'sub', inner XML) when the formula should become a JATS mark, else None.

    A symbol command needs the formula-stage MathML for its glyph; without it None.
    """
    parsed = parse_script_only(tex)
    if not parsed:
        return None
    kind, inner = parsed
    if inner.startswith("\\"):
        visible = _mathml_text(mathml)
        return (kind, escape(visible)) if visible else None
    return kind, _run_xml(inner)


def is_jats_script_mark(el) -> bool:
    """True for a <sup>/<sub> that stands in for a script-only inline formula."""
    if el is None or not isinstance(getattr(el, "tag", None), str):
        return False
    name = el.tag.rsplit("}", 1)[-1]
    return name in ("sup", "sub") and bool(INL_MARK_ID_RE.search(el.get("id") or ""))
