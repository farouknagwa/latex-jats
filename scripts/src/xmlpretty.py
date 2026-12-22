"""Indent JATS for people to read, without changing what any renderer shows.

Whitespace is text wherever text and elements mix (a <p>, a <title>, a
<mixed-citation>): an extra newline there becomes a visible space. So:

* element-only content (front, article-meta, sec, ref-list, ref, fig,
  table rows, ...) is indented; "element-only" is the JATS content model (``MIXED``
  below, from the DTD), not what an element happens to hold: a <td> or <p> that holds
  only <bold> and <sub> is still mixed content and is left on one line;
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
BLOCKS_IN_TEXT = {"disp-formula", "fig", "fig-group", "table-wrap", "table-wrap-group", "list", "list-item", "disp-quote",
                  "boxed-text", "def-list", "def-item", "statement", "alternatives", "caption"}

# Elements whose JATS 1.4 content model is mixed (#PCDATA allowed: Publishing and Archiving DTDs,
# tests/test_xml_pretty.py checks this list against the vendored DTDs). Whitespace between their
# children is text a renderer shows, so their children are never indented, whatever they hold now:
# <td><bold>90.6</bold><sub>±.2</sub></td> must not become "90.6 ±.2" (2106.09685v2, before 2 Dec 2026).
MIXED = frozenset("""
    abbrev abbrev-journal-title access-date addr-line aff alt-text alt-title anonymous article-id
    article-title article-version attrib award-desc award-id award-name bold chapter-title
    chem-struct city code collab collab-name collab-name-alternatives comment compound-kwd-part
    compound-subject-part conf-acronym conf-date conf-loc conf-name conf-num conf-sponsor conf-theme
    content-language contrib-id copyright-holder copyright-statement copyright-year corresp country
    data-title date-in-citation day def-head degrees disp-formula edition elocation-id email era
    etal event-desc ext-link extended-by fax fixed-case fpage funding-source funding-statement
    given-names glyph-data gov history inline-formula inline-media inline-supplementary-material
    institution institution-id isbn issn issn-l issue issue-id issue-part issue-sponsor
    issue-subtitle issue-title italic journal-id journal-subtitle journal-title kwd label license-p
    long-desc lpage meta-name meta-value mixed-citation monospace month named-content object-id
    on-behalf-of overline p page-range part-title patent person-group phone postal-code prefix
    preformat price principal-award-recipient principal-investigator product pub-id publisher-loc
    publisher-name rb related-article related-object resource-id resource-name restricted-by role
    roman rp rt sans-serif sc season see see-also self-uri series series-text series-title sig
    sig-block size source speaker state std std-organization strike string-conf string-date
    string-name styled-content sub subject subtitle suffix sup supplement support-source surname
    target td term term-head tex-math textual-form th time-stamp title trans-source trans-subtitle
    trans-title underline unstructured-kwd-group uri verse-line version volume volume-id
    volume-series x xref year
""".split())
# disp-formula is mixed in the DTD, but its children (label, alternatives, math) are set as blocks,
# so the whitespace between them is never shown: it keeps its indented insides.
INDENTABLE_MIXED = {"disp-formula"}
# An element-citation is structured data that a renderer formats itself (it supplies the
# punctuation between <name>s, <year>, <volume>): its mixed descendants (person-group, ...)
# keep their indented insides, as before 2 Dec 2026 (the reference word checks read them so).
STRUCTURED = {"element-citation"}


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
    def walk(el, depth: int, in_text: bool, in_struct: bool = False) -> None:
        local = _local(el)
        in_struct = in_struct or local in STRUCTURED
        is_mml = etree.QName(el).namespace == MML
        parent = el.getparent()
        inline_wrapper = local == "alternatives" and parent is not None and _local(parent) == "inline-formula"
        allowed = not is_mml and (not in_text or (local in BLOCKS_IN_TEXT and not inline_wrapper))
        mixed = local in MIXED and local not in INDENTABLE_MIXED and not is_mml and not in_struct
        if local not in NEVER and allowed and not mixed and _element_only(el):
            pad = "\n" + step * (depth + 1)
            el.text = pad
            for child in el:
                child.tail = pad
            el[-1].tail = "\n" + step * depth
            children_in_text = False
        else:
            children_in_text = in_text or mixed or not _element_only(el)
        for child in el:
            if isinstance(child.tag, str):
                walk(child, depth + 1, children_in_text, in_struct)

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
