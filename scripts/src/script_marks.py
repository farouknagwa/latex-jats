"""An inline formula that is only ^/_ of one token is a text mark, not mathematics.

Detection is the shape of the TeX (caret/underscore plus one token or one
brace group of one token). Printing uses the formula-stage MathML when the
token is a command (\\star); a single character does not need MathML.
"""

from __future__ import annotations

import re

from lxml import etree

# Walker ids are prefix + "inl" + digits (XJATSINL0124X → inl0124).
INL_MARK_ID_RE = re.compile(r"inl\d+$", re.I)

# One TeX token: a control word, a single-character command, or one non-special char.
_TOKEN = r"(?:\\[A-Za-z]+\*?|\\[^A-Za-z\s]|[^\s\\{}^_$&%#])"
_SCRIPT_ONLY = re.compile(
    rf"^\s*(?P<script>[\^_])\s*(?:\{{\s*(?P<braced>{_TOKEN})\s*}}|(?P<bare>{_TOKEN}))\s*$"
)


def parse_script_only(tex: str) -> tuple[str, str] | None:
    """('sup'|'sub', inner TeX) if `tex` is only a simple script; else None."""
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


def script_only_mark(tex: str, mathml: str | None = None) -> tuple[str, str] | None:
    """('sup'|'sub', visible text) when the formula should become a JATS mark.

    A command token (\\star) needs MathML for the glyph; a one-character token
    (a, 2, *) is used as-is. Unprintable commands return None (stay a formula).
    """
    parsed = parse_script_only(tex)
    if not parsed:
        return None
    kind, inner = parsed
    visible = _mathml_text(mathml)
    if visible is None:
        if inner.startswith("\\"):
            return None
        visible = inner
    return kind, visible


def is_jats_script_mark(el) -> bool:
    """True for a <sup>/<sub> that stands in for a script-only inline formula."""
    if el is None or not isinstance(getattr(el, "tag", None), str):
        return False
    name = el.tag.rsplit("}", 1)[-1]
    return name in ("sup", "sub") and bool(INL_MARK_ID_RE.search(el.get("id") or ""))
