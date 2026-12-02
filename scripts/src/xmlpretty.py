"""Indent JATS for people to read, without changing what any renderer shows.

Whitespace is text wherever text and elements mix (a <p>, a <title>, a
<mixed-citation>): an extra newline there becomes a visible space. So:

* element-only content (front, article-meta, sec, ref-list, ref, fig,
  table rows, ...) is indented;
* inside mixed content nothing is touched — except *within* block elements
  that sit in it (disp-formula, fig, table-wrap, list, ...), whose insides are
  element-only again;
* MathML stays on one line per formula (compact and easy to scan), and inline
  wrappers (inline-formula and its alternatives), <tex-math> and <preformat>
  are never touched.
"""

from __future__ import annotations

from lxml import etree

MML = "http://www.w3.org/1998/Math/MathML"
NEVER = {"math", "tex-math", "mi", "mn", "mo", "mtext", "ms", "mspace", "preformat", "code", "annotation"}
BLOCKS_IN_TEXT = {"disp-formula", "fig", "fig-group", "table-wrap", "list", "list-item", "disp-quote",
                  "boxed-text", "def-list", "def-item", "statement", "alternatives", "caption"}


def _element_only(el) -> bool:
    if el.text and el.text.strip():
        return False
    for child in el:
        if not isinstance(child.tag, str):
            return False
        if child.tail and child.tail.strip():
            return False
    return len(el) > 0


def _local(el) -> str:
    return etree.QName(el).localname


def indent(root, step: str = "  ") -> None:
    def walk(el, depth: int, in_text: bool) -> None:
        local = _local(el)
        is_mml = etree.QName(el).namespace == MML
        parent = el.getparent()
        inline_wrapper = local == "alternatives" and parent is not None and _local(parent) == "inline-formula"
        allowed = not is_mml and (not in_text or (local in BLOCKS_IN_TEXT and not inline_wrapper))
        if local not in NEVER and allowed and _element_only(el):
            pad = "\n" + step * (depth + 1)
            el.text = pad
            for child in el:
                child.tail = pad
            el[-1].tail = "\n" + step * depth
            children_in_text = False
        else:
            children_in_text = in_text or not _element_only(el)
        for child in el:
            if isinstance(child.tag, str):
                walk(child, depth + 1, children_in_text)

    walk(root, 0, False)


XLINK = "http://www.w3.org/1999/xlink"
_WRAP_OPEN = f'<xmlpretty-wrap xmlns:xlink="{XLINK}" xmlns:mml="{MML}">'
_WRAP_CLOSE = "</xmlpretty-wrap>"


def pretty_fragment(xml: str, step: str = "  ") -> str:
    """Indent a stage fragment (e.g. ``<body>...</body>`` written by body / links).

    Stage fragments use the mml: / xlink: prefixes without declaring them (the
    final article declares them on <article>), so they are parsed inside a
    wrapper that declares both, indented with the same rules as the article
    (:func:`indent`), and written back without the wrapper.  Text is never
    changed: only whitespace-only gaps between children of element-only
    content are set; CDATA sections are kept as
    CDATA.  A fragment that does not parse is returned unchanged.
    """
    try:
        wrap = etree.fromstring(_WRAP_OPEN + xml + _WRAP_CLOSE,
                                etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True,
                                                strip_cdata=False))
    except etree.XMLSyntaxError:
        return xml
    for child in wrap:
        if isinstance(child.tag, str):
            indent(child, step)
    out = etree.tostring(wrap, encoding="unicode")
    if not (out.startswith(_WRAP_OPEN) and out.endswith(_WRAP_CLOSE)):
        return xml  # unexpected serialisation: keep the original rather than guess
    out = out[len(_WRAP_OPEN):-len(_WRAP_CLOSE)]
    return out if out.endswith("\n") else out + "\n"
