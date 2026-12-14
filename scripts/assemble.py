#!/usr/bin/env python3
"""Put the pieces together into one JATS 1.4 article (Publishing by default, see config.json).

Deterministic. <front> from `front` + the converted title/abstract, <body> and
the back matter (acknowledgements, appendices, footnotes) from `links`, and the
<ref-list> built from the tagged segments of `references` — every reference is
a <mixed-citation> whose text is the entry's text exactly.

Output: 12_assemble/<paper_id>.xml
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lxml import etree  # noqa: E402

from src.common import is_arxiv_id, rel, need, read_json, stage_dir, write_text  # noqa: E402
from src.pubdate import placeholder_message  # noqa: E402
from src.bibtex import strip_tex_residue  # noqa: E402
from src.jats_walk import attr, esc, resolve_refs  # noqa: E402
from src.affparts import valid_parts  # noqa: E402
from src.texutil import TEX_DOC_HEAD, TEX_DOC_TAIL, scan_math, tex_delims  # noqa: E402
from src.xmlpretty import indent  # noqa: E402
from src.config import CONFIG, JOURNAL, SCHEMA  # noqa: E402
from src.float_counters import footnote_label_plan  # noqa: E402

DOCTYPE = f'<!DOCTYPE article PUBLIC "{SCHEMA["public"]}" "{SCHEMA["dtd"]}">'
PLAIN_FIELDS = {
    "article-title", "chapter-title", "source", "trans-title", "trans-source", "part-title",
    "series", "edition", "year", "month", "day", "season", "volume", "issue", "fpage", "lpage",
    "page-range", "elocation-id", "publisher-name", "publisher-loc", "conf-name", "conf-date",
    "conf-loc", "institution", "patent", "date-in-citation", "comment", "collab", "etal", "isbn", "uri",
}
PUB_ID = {"pub-id-doi": "doi", "pub-id-arxiv": "arxiv", "pub-id-pmid": "pmid"}
# PMC "doi format check": a report number in a doi field (ATL-LARG-PUB-2008-002) is not a DOI
DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")


def is_doi(text: str) -> bool:
    return bool(DOI_RE.match(text.strip()))


def keep_crossref_doi(ref: dict, ent: dict, enabled: bool = True) -> bool:
    """Attach a cached Crossref DOI only when lookup is on and the title still matches."""
    if not enabled or not ent.get("doi"):
        return False
    from doi import norm as _doi_norm, ref_fields as _doi_fields  # noqa: PLC0415
    title, _year, _has, _book = _doi_fields(ref)
    return _doi_norm(ent.get("query_title") or "") == _doi_norm(title or "")


def journal_names(jm: dict) -> tuple[str, str, str]:
    """(journal title, abbreviated title, publisher) from config.json `journal`.

    config.json uses journal_title / abbrev_title / publisher_name; the short
    names title / abbrev / publisher are accepted too. "arXiv" only if none is set."""
    title = jm.get("journal_title") or jm.get("title") or "arXiv"
    abbrev = jm.get("abbrev_title") or jm.get("abbrev") or ""
    publisher = jm.get("publisher_name") or jm.get("publisher") or "arXiv"
    return title, abbrev, publisher


NAME_FIELDS = {"surname", "given-names", "suffix", "prefix"}


def merge_given_names(segs: list[dict]) -> list[dict]:
    """given-names, a blank, given-names of one person -> one given-names (PMC allows one per name)."""
    out: list[dict] = []
    for s in segs:
        if s["field"] == "given-names" and len(out) >= 2 and out[-1]["field"] == "none" \
                and not out[-1]["text"].strip() and out[-2]["field"] == "given-names" \
                and out[-2].get("person") == s.get("person"):
            gap = out.pop()
            out[-1] = {**out[-1], "text": out[-1]["text"] + gap["text"] + s["text"]}
            continue
        out.append(s)
    return out


REF_CMD_RE = re.compile(r"\\(ref|cref|Cref|autoref|nameref|eqref|vref|pageref)\*?\s*\{([^{}]*)\}")


def front_text_xml(text: str, labels: dict | None = None, problems: list[str] | None = None) -> str:
    """A front-matter string the model copied from LaTeX (an author note, an e-mail) as JATS text.

    Escapes and typesetting commands go (toru\\_kitagawa -> toru_kitagawa) and a
    \\ref/\\cref to a label of the body becomes its <xref> as in the body
    ("described in \\cref{sec:contributions}" -> <xref ref-type="sec">A</xref>)."""
    text = strip_tex_residue([text])[0]
    if labels is not None:
        parts = REF_CMD_RE.split(text)  # text, command, key, text, ...
        xml = "".join(esc(p) if i % 3 == 0 else (f"\x00REF:{parts[i + 1]}:{p}\x00" if i % 3 == 1 else "")
                      for i, p in enumerate(parts))
        return resolve_refs(xml, labels, problems if problems is not None else [])
    return esc(text)



def ref_math_inners(latex: str) -> list[str]:
    """Inner TeX of each $...$ span in a bibliography entry's latex (source order)."""
    if not latex or "$" not in latex:
        return []
    return [s.inner for s in scan_math(latex) if s.env == "$" and s.inner]


def _math_inner_index(text: str, inner: str, pos: int) -> int:
    """Index of a TeX math inner as a whole token at/after pos, not a substring of a word.

    `$k$` must not match the `k` in Mackay (REVIEW 5.1).
    """
    start = pos
    n = len(inner)
    while True:
        i = text.find(inner, start)
        if i < 0:
            return -1
        before = text[i - 1] if i else ""
        after = text[i + n] if i + n < len(text) else ""
        if before.isalnum() or after.isalnum():
            start = i + 1
            continue
        return i


# A $...$ span of a reference is placed only inside a title field: a name or a year never holds
# math, and a one-letter inner ("k") found inside a word ("Mackay") is not that formula (review 5.1).
REF_MATH_FIELDS = {"article-title", "chapter-title", "source", "trans-title", "trans-source", "part-title"}


def emit_with_ref_math(text: str, inners: list[str], id_prefix: str, counter: list[int],
                       used: set[int] | None = None) -> str:
    """Replace pending math inners (in source order, whole-word positions) with inline-formula/tex-math.

    N-14: tex-math only (no MathML). counter is a one-element list mutated for unique ids; the
    index of each inner placed is added to `used` (an inner not found here stays pending).
    """
    if not text or not inners:
        return esc(text)
    used = set() if used is None else used
    out: list[str] = []
    pos = 0
    for k, inner in enumerate(inners):
        if not inner or k in used:
            continue
        i = _math_inner_index(text, inner, pos)
        if i < 0:
            continue
        used.add(k)
        out.append(esc(text[pos:i]))
        counter[0] += 1
        fid = f"{id_prefix}-rm{counter[0]}"
        # CDATA keeps backslashes; formula_ids wraps as a minimal document
        body = inner.replace("]]>", "]]]]><![CDATA[>")
        out.append(
            f'<inline-formula id="{fid}"><tex-math id="{fid}-tex">'
            f"<![CDATA[{body}]]></tex-math></inline-formula>"
        )
        pos = i + len(inner)
    out.append(esc(text[pos:]))
    return "".join(out)


def _href_display_matches(display: str, text: str) -> bool:
    def norm(s: str) -> str:
        s = (s or "").replace("\u2019", "'").replace("\u2018", "'")
        s = s.replace("\u201c", '"').replace("\u201d", '"')
        return " ".join(s.split()).casefold()
    a, b = norm(display), norm(text)
    return bool(a and b and (a in b or b in a))


def _wrap_children_in_ext_link(el, url: str) -> None:
    link = etree.Element("ext-link")
    link.set("ext-link-type", "uri")
    link.set("{http://www.w3.org/1999/xlink}href", url)
    link.text = el.text
    el.text = None
    for child in list(el):
        link.append(child)
    el.append(link)


def _apply_source_hrefs(inner: str, latex: str, segs: list | None = None) -> str:
    """REVIEW 2.8: a .bbl \\href{url}{title} is an ext-link on that title.

    pandoc stringify keeps the title and drops the URL, so the model never tags it.
    Wrapping adds no visible words."""
    from src.integrity import canonical_url, source_hrefs  # noqa: PLC0415
    hrefs = source_hrefs(latex)
    if not hrefs or not inner:
        return inner
    have: set[str] = set()
    for s in segs or []:
        if s.get("field") == "ext-link":
            have.add(canonical_url(s.get("text") or ""))
        elif s.get("field") in PUB_ID:
            typ = PUB_ID[s["field"]]
            val = (s.get("text") or "").strip()
            have.add(f"{typ}:{val.lower() if typ == 'doi' else val}")
    pending = [(u, d) for u, d in hrefs if canonical_url(u) not in have]
    if not pending:
        return inner
    try:
        root = etree.fromstring(
            f'<r xmlns:xlink="http://www.w3.org/1999/xlink">{inner}</r>'.encode("utf-8"))
    except etree.XMLSyntaxError:
        return inner
    xl = "{http://www.w3.org/1999/xlink}href"
    for e in root.iter("ext-link", "uri"):
        have.add(canonical_url(e.get(xl) or "".join(e.itertext())))
    for e in root.iter("pub-id"):
        typ = e.get("pub-id-type")
        if typ in ("doi", "arxiv"):
            val = "".join(e.itertext()).strip()
            have.add(f"{typ}:{val.lower() if typ == 'doi' else val}")
    pending = [(u, d) for u, d in hrefs if canonical_url(u) not in have]
    for el in root.iter("article-title", "chapter-title", "source"):
        if el.find("ext-link") is not None or not pending:
            continue
        text = " ".join("".join(el.itertext()).split())
        for i, (url, display) in enumerate(pending):
            if _href_display_matches(display, text):
                pending.pop(i)
                _wrap_children_in_ext_link(el, url)
                break
    return (root.text or "") + "".join(etree.tostring(child, encoding="unicode") for child in root)


def mixed_citation(ref: dict, ref_ids: dict, cite_open: str = "[", cite_close: str = "]") -> str:
    segs = ref.get("segments") or [{"text": ref["text"], "field": "none", "person": 0}]
    segs = merge_given_names(segs)
    seen_ids: set[str] = set()
    out: list[str] = []
    group_open = None   # role of the open person-group
    name_open = None    # person index of the open string-name
    pending_none: list[str] = []
    # N-14: $...$ spans from the entry latex, consumed in order across segments
    math_inners = ref_math_inners(ref.get("latex") or "")
    math_used: set[int] = set()  # indices of math_inners already placed
    math_counter = [0]
    rid = ref.get("id") or "r"

    def emit_text(t: str, field: str = "none") -> str:
        if not math_inners or field not in REF_MATH_FIELDS:
            return esc(t)
        return emit_with_ref_math(t, math_inners, rid, math_counter, math_used)

    def close_name():
        nonlocal name_open
        if name_open is not None:
            out.append("</string-name>")
            name_open = None

    def close_group():
        nonlocal group_open
        close_name()
        if group_open is not None:
            out.append("</person-group>")
            group_open = None

    for n, s in enumerate(segs):
        field, text, person = s["field"], s["text"], s.get("person", 0)
        if field == "none":
            pending_none.append(emit_text(text))
            continue
        if field in NAME_FIELDS:
            role = s.get("role") or "author"
            role = "author" if role == "none" else role
            if group_open is not None and group_open != role:
                close_group()
            if group_open is None:
                out.extend(pending_none)
                pending_none = []
                out.append(f"<person-group person-group-type={attr(role)}>")
                group_open = role
            if name_open is not None and name_open != person:
                close_name()
                out.extend(pending_none)
                pending_none = []
            if name_open is None:
                out.extend(pending_none)
                pending_none = []
                out.append("<string-name>")
                name_open = person
            out.extend(pending_none)
            pending_none = []
            out.append(f"<{field}>{emit_text(text)}</{field}>")
            continue
        if field in ("collab", "etal") and group_open is not None:
            close_name()
            out.extend(pending_none)
            pending_none = []
            out.append(f"<{field}>{emit_text(text, field)}</{field}>")
            continue
        close_group()
        out.extend(pending_none)
        pending_none = []
        if field in PUB_ID and (field in seen_ids or (PUB_ID[field] == "doi" and not is_doi(text))):
            out.append(emit_text(text))  # PMC: one pub-id of each type per citation; a non-DOI stays as text
        elif field in PUB_ID:
            seen_ids.add(field)
            out.append(f"<pub-id pub-id-type=\"{PUB_ID[field]}\">{esc(text)}</pub-id>")
        elif field == "pub-id-isbn":
            out.append(f"<isbn>{esc(text)}</isbn>")
        elif field == "ext-link":
            out.append(f"<ext-link ext-link-type=\"uri\" xlink:href={attr(text.strip())}>{esc(text)}</ext-link>")
        elif field == "size":
            out.append(f"<size units=\"pages\">{esc(text)}</size>")
        elif field == "xref":
            key = re.fullmatch(r"\[\[ref:(.+)\]\]", text)
            target = ref_ids.get(key.group(1)) if key else None
            if target:
                # printed as text: PMC does not allow <xref> inside <mixed-citation>
                out.append(f"{esc(cite_open)}{esc(target['label'])}{esc(cite_close)}")
            else:
                out.append(emit_text(text))
        elif field in PLAIN_FIELDS:
            out.append(f"<{field}>{emit_text(text, field)}</{field}>")
        else:
            out.append(emit_text(text))
    close_group()
    out.extend(pending_none)
    if ref.get("crossref_doi"):  # found by the doi stage, not printed in the source
        out.append(f" <pub-id pub-id-type=\"doi\" assigning-authority=\"crossref\">{esc(ref['crossref_doi'])}</pub-id>")
    lang = f" xml:lang={attr(ref['language'])}" if ref.get("language") else ""
    ptype = ref.get("publication_type") or "other"
    inner = _apply_source_hrefs("".join(out), ref.get("latex") or "", segs)
    return f"<mixed-citation publication-type={attr(ptype)}{lang}>{inner}</mixed-citation>"


def _field_math_spans(text: str) -> list:
    return [m for m in scan_math(text or "") if m.env in ("$", "\\(") and m.inner.strip()] \
        if ("$" in (text or "") or "\\(" in (text or "")) else []


def emit_field_math(text: str, id_prefix: str, counter: list[int], source_spans: int | None = None) -> str:
    """A structured reference field whose text keeps TeX math (element_from: latex_to_text leaves
    `$\\sin^2\\theta_W$` as written): each $...$ / \\(...\\) span becomes inline-formula/tex-math,
    the rest is escaped text (review 2026-12-14 R13: raw TeX in <article-title>). tex-math only, as
    emit_with_ref_math (N-14).

    `source_spans`: how many math spans the .bib field itself has. latex_to_text also turns `\\$5`
    into `$5`, so the text's spans are math only when they are as many as the source's (an escaped
    dollar is never a span in the source); otherwise the text is left as it is."""
    spans = _field_math_spans(text)
    if not spans or (source_spans is not None and source_spans != len(spans)):
        return esc(text)
    out, pos = [], 0
    for span in spans:
        out.append(esc(text[pos:span.start]))
        counter[0] += 1
        fid = f"{id_prefix}-rm{counter[0]}"
        body = span.inner.strip().replace("]]>", "]]]]><![CDATA[>")
        out.append(f'<inline-formula id="{fid}"><tex-math id="{fid}-tex"><![CDATA[{body}]]></tex-math></inline-formula>')
        pos = span.end
    out.append(esc(text[pos:]))
    return "".join(out)


def _source_math_counts(ref: dict) -> dict:
    """Math spans in the .bib fields element_from read article-title and source from (ref["raw"]);
    {} when the entry is not at hand (every span of the text is then taken as math)."""
    raw = ref.get("raw") or {}
    fields = raw.get("fields") if isinstance(raw, dict) else None
    if not isinstance(fields, dict):
        return {}
    e = ref.get("element") or {}
    book = e.get("publication_type") == "book"
    title = fields.get("title") or ""
    source = title if book else (fields.get("journal") or fields.get("journaltitle") or fields.get("booktitle") or "")
    return {"article-title": 0 if book else len(_field_math_spans(title)), "source": len(_field_math_spans(source))}


def element_citation(ref: dict) -> str:
    """A structured entry (.bib / biblatex) as <element-citation>."""
    e = ref["element"]
    out = []
    math_counter = [0]
    rid = ref.get("id") or "r"
    source_math = _source_math_counts(ref)

    def people(rows, role, etal=False):
        if not rows and not etal:
            return ""
        parts = []
        for p in rows:
            if p.get("collab"):
                parts.append(f"<collab>{esc(p['collab'])}</collab>")
                continue
            name = f"<surname>{esc(p['surname'] or p.get('given', ''))}</surname>"
            if p.get("given") and p.get("surname"):
                name += f"<given-names>{esc(p['given'])}</given-names>"
            if p.get("suffix"):
                name += f"<suffix>{esc(p['suffix'])}</suffix>"
            parts.append(f"<name>{name}</name>")
        if etal:
            parts.append("<etal/>")
        return f"<person-group person-group-type=\"{role}\">{''.join(parts)}</person-group>"

    out.append(people(e.get("authors") or [], "author", e.get("etal", False)))
    out.append(people(e.get("editors") or [], "editor"))
    for field in ("article-title", "source", "edition", "publisher-loc", "publisher-name", "year",
                  "volume", "issue", "fpage", "lpage"):
        if e.get(field):
            text = (emit_field_math(e[field], rid, math_counter, source_math.get(field))
                    if field in REF_MATH_FIELDS else esc(e[field]))
            out.append(f"<{field}>{text}</{field}>")
    if e.get("doi") and is_doi(e["doi"]):
        out.append(f"<pub-id pub-id-type=\"doi\">{esc(e['doi'])}</pub-id>")
    elif e.get("doi"):
        out.append(f"<comment>{esc(e['doi'])}</comment>")
    if not (e.get("doi") and is_doi(e["doi"])) and ref.get("crossref_doi"):
        out.append(f"<pub-id pub-id-type=\"doi\" assigning-authority=\"crossref\">{esc(ref['crossref_doi'])}</pub-id>")
    if e.get("arxiv"):
        out.append(f"<pub-id pub-id-type=\"arxiv\">{esc(e['arxiv'])}</pub-id>")
    if e.get("url"):
        out.append(f"<ext-link ext-link-type=\"uri\" xlink:href={attr(e['url'])}>{esc(e['url'])}</ext-link>")
    if e.get("comment"):
        out.append(f"<comment>{esc(e['comment'])}</comment>")
    inner = _apply_source_hrefs("".join(out), ref.get("latex") or "")
    return f"<element-citation publication-type={attr(e.get('publication_type') or 'other')}>{inner}</element-citation>"


def aff_xml(aff: dict, label: str | None = None) -> str:
    """The affiliation's printed text, with the parts the model found tagged in place. A misfiled part
    (src/affparts.py, the same gate `front` applies) is not tagged; its words stay as plain text."""
    aff = valid_parts(aff)
    text = aff["text"]
    spans = []
    for key, tag in (("department", "institution content-type=\"dept\""), ("institution", "institution"),
                     ("city", "city"), ("postal_code", "postal-code"), ("country", "country")):
        value = (aff.get(key) or "").strip()
        if not value:
            continue
        # whole words only ("US" is not tagged inside "Russia"); an address part (city, postal code,
        # country) is its last printed occurrence, an organisation its first: 1406.2661v1 prints
        # "Université de Montréal Montréal, QC": the city is the second "Montréal", not the one in the name
        hits = [m.start() for m in re.finditer(r"(?<!\w)" + re.escape(value) + r"(?!\w)", text)]
        free = [i for i in hits if not any(s < i + len(value) and i < e for s, e, _ in spans)]
        if not free:
            continue
        i = free[-1] if key in ("city", "postal_code", "country") else free[0]
        spans.append((i, i + len(value), tag))
    out = []
    pos = 0
    for s, e, tag in sorted(spans):
        out.append(esc(text[pos:s]))
        name = tag.split()[0]
        out.append(f"<{tag}>{esc(text[s:e])}</{name}>")
        pos = e
    out.append(esc(text[pos:]))
    lab = f"<label>{esc(label)}</label>" if label else ""
    return f"<aff id={attr(aff['id'])}>{lab}{''.join(out)}</aff>"


def date_xml(front: dict, pid: str | None = None) -> str:
    from src.frontclean import resolve_front_date
    iso, text = resolve_front_date(front, pid)
    desc = "Date printed in the paper" + (f": {esc(text)}" if text else "")
    m = re.fullmatch(r"(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?", iso)
    if not m:
        return f"<pub-history><event><event-desc>{desc}</event-desc></event></pub-history>" if text else ""
    y, mo, d = m.groups()
    parts = (f"<day>{d}</day>" if d else "") + (f"<month>{mo}</month>" if mo else "") + f"<year>{y}</year>"
    # PMC accepts no pub-date or history date-type for a bare date printed on the
    # paper (every history type asserts received/accepted/...): record it as a
    # publication-history event that says exactly what it is, keeping the
    # printed wording (month names are text the reader saw)
    return (f"<pub-history><event><event-desc>{desc}</event-desc>"
            f"<date iso-8601-date={attr(iso)}>{parts}</date></event></pub-history>")


def wrap_tex_xml(t, display: bool) -> str:
    """PMC: tex-math must be a complete LaTeX document. The original TeX (text or
    CDATA) is kept byte for byte between the wrapper's head and tail, which are
    plain text with no XML-special characters; texutil.unwrap_tex() recovers it."""
    original = t.group(2)
    if TEX_DOC_HEAD in original:
        return t.group(0)
    tex = re.sub(r"<!\[CDATA\[(.*?)\]\]>", lambda c: c.group(1), original, flags=re.S)
    tex = tex.replace("&lt;", "<").replace("&gt;", ">").replace("&amp;", "&") if "<![CDATA[" not in original else tex
    d = tex_delims(tex, display)
    return f"{t.group(1)}{TEX_DOC_HEAD}{d}{original}{d}{TEX_DOC_TAIL}{t.group(3)}"


def formula_ids(xml: str) -> str:
    """PMC: every tex-math and mml:math needs an id; derive it from the formula's."""
    def one(m):
        fid, inner = m.group(2), m.group(3)
        inner = re.sub(r"<tex-math(?![^>]*\bid=)", f'<tex-math id="{fid}-tex"', inner, count=1)
        inner = re.sub(r"<mml:math(?![^>]*\bid=)", f'<mml:math id="{fid}-mml"', inner, count=1)
        inner = re.sub(r"(<tex-math\b[^>]*>)(.*?)(</tex-math>)",
                       lambda t: wrap_tex_xml(t, m.group(1).startswith("<disp")), inner, count=1, flags=re.S)
        return m.group(1) + inner
    return re.sub(r'(<(?:inline|disp)-formula id="([^"]+)"[^>]*>)(.*?)(?=</(?:inline|disp)-formula>)', one, xml, flags=re.S)



def _is_custom_meta_prose(val: str) -> bool:
    """CHK-03 / N-11: custom-meta must not hold prose (≥8 words + verb or sentence end)."""
    toks = re.findall(r"[A-Za-z]+", val or "")
    if len(toks) < 8:
        return False
    if re.search(r"[.!?]\s*$", (val or "").strip()):
        return True
    return bool(re.search(
        r"\b(?:is|are|was|were|be|been|being|have|has|had|do|does|did|"
        r"will|would|shall|should|can|could|may|might|must|"
        r"thank|propose|present|show|provide|describe|include|includes)\b",
        val or "", re.I))


def meta_label(text: str, reason: str = "") -> str:
    """Closed vocabulary label for other_metadata (FIX-14c). Model reason never reaches XML."""
    blob = f"{reason} {text}".casefold()
    if re.search(r"\bmsc\b|mathematics subject|ams subject", blob):
        return "MSC"
    if re.search(r"\bpacs\b", blob):
        return "PACS"
    if re.search(r"running\s*(title|head)", blob):
        return "Running title"
    if re.search(r"running\s*author", blob):
        return "Running author"
    if re.fullmatch(r"[\w.+\-]+@[\w.\-]+(?:\s*[,;]\s*[\w.+\-]+@[\w.\-]+)*", text.strip()):
        return "Email"
    if re.search(r"\bemail\b", reason.casefold()):
        return "Email"
    if re.search(r"https?://|www\.|\burl\b|\brepository\b|\bwebsite\b", blob):
        return "URL"
    if re.search(r"\beditor\b", reason.casefold()):
        return "Editor"
    if re.search(r"\bversion\b", blob):
        return "Version"
    return "Front-matter note"


_EDITOR_LABEL = re.compile(
    r"^\s*(?:(?:handling|action|associate|guest|area)\s+)?(?:editors?|edited\s+by|communicated\s+by)\s*(?:[:\-\u2013\u2014]|by\b)?\s*"
    r"|\s*[,;(]?\s*\(?(?:eds?\.?|editors?)\)?\s*$", re.I)
_NAME_PARTICLES = {"van", "von", "der", "den", "de", "del", "della", "di", "da", "du", "la", "le", "dos", "das", "ter", "ten"}
_NAME_TOKEN = re.compile(r"[A-Z\u00C0-\u00D6\u00D8-\u00DE\u0100-\u024F][\w'\u2019.\-]*")


def editor_names(text: str) -> list[tuple[str, str]]:
    """(given, surname) of each editor when the note minus its label ("Editor:", "Edited by",
    "(eds.)") is only person names split on "and" / "&" / commas; else [] (review 5.4: a note that
    merely mentions an editor, "Submitted to the Editor 2020", is kept as custom-meta)."""
    rest = _EDITOR_LABEL.sub("", text or "").strip().rstrip(".").strip()
    if not rest:
        return []
    names = []
    for part in re.split(r"\s*(?:,|;|&|\band\b)\s*", rest):
        if not part:
            continue
        tokens = part.split()
        if not 2 <= len(tokens) <= 5:
            return []
        if not all(_NAME_TOKEN.fullmatch(t) or t in _NAME_PARTICLES for t in tokens):
            return []
        if not _NAME_TOKEN.fullmatch(tokens[-1]) or tokens[0] in _NAME_PARTICLES:
            return []
        k = len(tokens) - 1
        while k > 1 and tokens[k - 1] in _NAME_PARTICLES:
            k -= 1
        names.append((" ".join(tokens[:k]), " ".join(tokens[k:])))
    return names


_CLASS_LABEL = re.compile(
    r"^\s*((?:\d{4}\s+)?(?:PACS(?:\s+(?:numbers?|codes?|nos?\.?))?|MSC"
    r"|(?:AMS\s+)?Mathematics\s+Subject\s+Classifications?|AMS\s+subject\s+classifications?)"
    r"(?:\s*\(?\d{4}\)?)?)\s*[:.–—-]?\s*", re.I)


def class_kwd_group(kind: str, text: str) -> str:
    """An MSC/PACS note as a kwd-group: its printed label ("PACS numbers:") is the group's
    <title>, the codes are the kwds (review 5.8: the label used to stay inside the first kwd)."""
    m = _CLASS_LABEL.match(text)
    title, codes = (m.group(1).strip(), text[m.end():]) if m and text[m.end():].strip() else ("", text)
    kt = f"<title>{esc(title)}</title>" if title else ""
    return (f"<kwd-group kwd-group-type={attr(kind)}>{kt}"
            + "".join(f"<kwd>{esc(k)}</kwd>" for k in _split_kwds(codes)) + "</kwd-group>")


_MSC_HEAD = re.compile(
    r"^(?:(?:\d{4}\s+)?(?:mathematics subject classification|msc)(?:\s*\d{4})?\s*:?\s*)", re.I)
_PACS_HEAD = re.compile(r"^(?:pacs(?:\s+numbers)?\s*:?\s*)", re.I)


def _split_kwds(text: str, kind: str = "") -> list[str]:
    t = text.strip()
    if kind == "MSC":
        t = _MSC_HEAD.sub("", t, count=1)
    elif kind == "PACS":
        t = _PACS_HEAD.sub("", t, count=1)
    parts = re.split(r"\s*[,;]\s*", t)
    return [p for p in parts if p]


_FUNDING_WORDS = re.compile(
    r"\b(?:fund|grant|award|nsf|nih|erc|horizon|fellowship|supported by|financed)\b", re.I)


def next_fn_mark(labels: list[str]) -> str:
    """Next planned title/thanks mark, or empty when the source prints none (REVIEW 1.7).
    Never invent '1' or '*'."""
    return str(labels.pop(0)) if labels else ""


def _fn_with_label(label: str) -> str:
    return f"<label>{esc(str(label))}</label>" if str(label).strip() else ""


def _title_fn_type(text: str) -> str:
    return "financial-disclosure" if _FUNDING_WORDS.search(text) else "other"


def funding_statement_mode() -> str:
    from src.config import CONFIG
    mode = (CONFIG.get("funding_statement") or "keep").strip()
    return mode if mode in ("keep", "drop_if_in_ack") else "keep"


def identifiers_and_pubdate(pid: str, arxiv: dict) -> tuple[list[str], str, str]:
    """article-id list, pub-date xml, self-uri xml. Local ids: publisher-id, date-type=pub, no arXiv self-uri."""
    arxiv = arxiv or {}
    if is_arxiv_id(pid):
        base_id = re.sub(r"v\d+$", "", pid)
        ids = [f"<article-id pub-id-type=\"arxiv\">{esc(pid)}</article-id>"]
        if re.fullmatch(r"\d{4}\.\d{4,5}", base_id):
            ids.append(f"<article-id pub-id-type=\"doi\">10.48550/arXiv.{esc(base_id)}</article-id>")
        self_uri = f"<self-uri xlink:href={attr('https://arxiv.org/abs/' + pid)}/>"
    else:
        ids = [f"<article-id pub-id-type=\"publisher-id\">{esc(pid)}</article-id>"]
        self_uri = ""
    if arxiv.get("published_doi"):
        self_uri += (f"<related-article id=\"ra-published\" related-article-type=\"published-article\" ext-link-type=\"doi\" "
                     f"xlink:href={attr(arxiv['published_doi'])}>{esc(arxiv['published_doi'])}</related-article>")
    posted = ""
    if arxiv.get("published"):
        day = arxiv["published"][:10]
        y, mo, d = day.split("-")
        date_type = "pub" if arxiv.get("source") == "local" else "preprint"
        posted = (f"<pub-date publication-format=\"electronic\" date-type=\"{date_type}\" iso-8601-date={attr(day)}>"
                  f"<day>{d}</day><month>{mo}</month><year>{y}</year></pub-date>")
    return ids, posted, self_uri


def build(pid: str) -> str:
    front = read_json(need(stage_dir(pid, "front", create=False) / "front.json", "front"))
    # N-11: cached mature front.json may predate title_notes; extract deterministically.
    if not front.get("title_notes"):
        flat_path = stage_dir(pid, "sources", create=False) / "main_flat.tex"
        struct_path = stage_dir(pid, "structure", create=False) / "structure.json"
        if flat_path.exists() and struct_path.exists():
            from front import front_source
            src = front_source(flat_path.read_text(encoding="utf-8"), read_json(struct_path),
                               apply_deadcode=True, apply_held=False)
            front["title_notes"] = [{"text": n["text"]} for n in (src.get("title_notes") or [])]
    ldir = stage_dir(pid, "links", create=False)
    body = need(ldir / "body.xml", "links").read_text(encoding="utf-8")
    fparts = read_json(ldir / "front_parts.json")
    bparts = read_json(ldir / "back_parts.json")
    refs_data = read_json(stage_dir(pid, "references", create=False) / "references.json")
    refs = refs_data["refs"]
    cstyle = refs_data.get("cite_style") or {}
    cite_open = cstyle.get("open") or "["
    cite_close = cstyle.get("close") or "]"
    doi_file = stage_dir(pid, "doi", create=False) / "doi.json"
    found = read_json(doi_file) if doi_file.exists() else {}
    cr = CONFIG.get("crossref") or {}
    enabled = bool(cr.get("enabled", True)) and not found.get("_disabled")
    for r in refs:
        ent = found.get(r["id"]) or {}
        if keep_crossref_doi(r, ent, enabled=enabled):
            r["crossref_doi"] = ent["doi"]
    ref_ids = {r["key"]: {"id": r["id"], "label": r["label"]} for r in refs}
    walk_path = stage_dir(pid, "body", create=False) / "walk_report.json"
    body_labels = (read_json(walk_path).get("labels") or {}) if walk_path.exists() else {}

    arxiv_path = stage_dir(pid, "sources", create=False) / "arxiv_meta.json"
    arxiv = read_json(arxiv_path) if arxiv_path.exists() else {}
    ids, posted, self_uri = identifiers_and_pubdate(pid, arxiv)
    if not is_arxiv_id(pid) and arxiv.get("published"):
        print("WARNING: " + placeholder_message(pid, arxiv["published"]))
    # PMC wants a "heading" subject group; it matches article-type below
    categories = "<subj-group subj-group-type=\"heading\"><subject>Research Article</subject></subj-group>"
    if arxiv.get("primary_category"):
        categories += ("<subj-group subj-group-type=\"arxiv-primary-category\">"
                       f"<subject>{esc(arxiv['primary_category'])}</subject></subj-group>")
    categories = f"<article-categories>{categories}</article-categories>"
    if arxiv.get("published_doi"):
        # a related published-article marks this as a preprint; PMC then requires the status
        categories = "<article-version article-version-type=\"status\">preprint</article-version>" + categories
    # <permissions>: notices printed in the paper (verbatim, from `front`), then the
    # licence arXiv records for it; JATS order is copyright-statement*, license*
    notices = front.get("permissions", [])
    perm = "".join(f"<copyright-statement>{esc(n['text'])}</copyright-statement>"
                   for n in notices if n.get("kind") == "copyright")
    perm += "".join(f"<license><license-p>{esc(n['text'])}</license-p></license>"
                    for n in notices if n.get("kind") != "copyright")
    if arxiv.get("license"):
        perm += (f"<license xlink:href={attr(arxiv['license'])}>"
                 f"<ali:license_ref>{esc(arxiv['license'])}</ali:license_ref></license>")
    permissions = f"<permissions>{perm}</permissions>" if perm else ""

    title = f"<article-title>{fparts.get('title', '')}</article-title>"
    if fparts.get("subtitle"):
        title += f"<subtitle>{fparts['subtitle']}</subtitle>"
    # N-11: title \thanks -> title-group/fn-group/fn (DTD: fn only inside fn-group)
    # N-10: labels from document footnote plan (fnsymbol in maketitle scope when class says so)
    title_fn_labels = []
    try:
        flat_tex = (stage_dir(pid, "sources", create=False) / "main_flat.tex").read_text(encoding="utf-8")
        title_fn_labels = list(footnote_label_plan(flat_tex).title_labels)
    except Exception as error:  # noqa: BLE001  (the notes are still written, with no invented mark)
        print(f"WARNING: footnote label plan failed ({type(error).__name__}: {error}); "
              "title and author notes get no printed mark", file=sys.stderr)
        title_fn_labels = []
    title_fns = []
    # A note the model already gave an author is printed there once: a revtex \thanks after
    # \author is that author's note, not a title note (1801.00862v3 printed it twice before 2 Dec 2026).
    from src.bibtex import latex_to_text as _note_text

    def _note_norm(s: str) -> str:
        return re.sub(r"\s+", " ", _note_text(s or "")).strip().casefold()

    author_note_norms = {_note_norm(n) for a in front.get("authors", []) for n in (a.get("notes") or [])}
    for i, note in enumerate(front.get("title_notes") or [], start=1):
        text = note if isinstance(note, str) else note.get("text", "")
        if not text.strip() or _note_norm(text) in author_note_norms:
            continue
        fn_id = f"title-note{i}"
        if isinstance(note, dict) and note.get("label"):
            label = note["label"]
        else:
            label = next_fn_mark(title_fn_labels)
        title_fns.append(
            f"<fn id={attr(fn_id)} fn-type={attr(_title_fn_type(text))}>"
            f"{_fn_with_label(label)}<p>{front_text_xml(text, body_labels)}</p></fn>")

    contribs = []
    author_notes = []
    note_ids: dict[str, str] = {}
    note_labels: dict[str, str] = {}
    affiliations = front.get("affiliations", [])
    multi_aff = len(affiliations) > 1
    # the source prints no affiliation marks we could copy: number them in order
    aff_labels = {a["id"]: str(n) for n, a in enumerate(affiliations, start=1)}
    for n, a in enumerate(front.get("authors", []), start=1):
        parts = []
        if a.get("orcid"):
            orcid = a["orcid"] if a["orcid"].startswith("http") else f"https://orcid.org/{a['orcid']}"
            parts.append(f"<contrib-id contrib-id-type=\"orcid\">{esc(orcid)}</contrib-id>")
        name = f"<surname>{esc(a['surname'])}</surname>"
        if a.get("given_names"):
            name += f"<given-names>{esc(a['given_names'])}</given-names>"
        if a.get("prefix"):
            name += f"<prefix>{esc(a['prefix'])}</prefix>"
        if a.get("suffix"):
            name += f"<suffix>{esc(a['suffix'])}</suffix>"
        parts.append(f"<name>{name}</name>")
        for email in a.get("emails", []):
            parts.append(f"<email>{front_text_xml(email)}</email>")
        if multi_aff:  # one affiliation for everyone needs no link (JATS4R)
            for aff in a.get("aff_ids", []):
                parts.append(f"<xref ref-type=\"aff\" rid={attr(aff)}>{aff_labels.get(aff, '')}</xref>")
        for note in a.get("notes", []):
            # one footnote per distinct note, shared by every author it belongs to
            # N-10: maketitle-scope \thanks uses remaining title_fn_labels (fnsymbol when class says so)
            key = " ".join(note.split())
            if key not in note_ids:
                note_ids[key] = f"an{len(note_ids) + 1}"
                note_labels[key] = next_fn_mark(title_fn_labels)
                author_notes.append(
                    f"<fn id={attr(note_ids[key])}>{_fn_with_label(note_labels[key])}"
                    f"<p>{front_text_xml(note, body_labels)}</p></fn>")
            parts.append(
                f"<xref ref-type=\"author-notes\" rid={attr(note_ids[key])}>"
                f"{esc(note_labels[key])}</xref>")
        corresp = " corresp=\"yes\"" if a.get("corresponding") else ""
        contribs.append(f"<contrib contrib-type=\"author\"{corresp}>{''.join(parts)}</contrib>")
    affs_xml = "".join(aff_xml(a, aff_labels.get(a["id"]) if multi_aff else None) for a in front.get("affiliations", []))
    # affiliations sit inside the contrib-group they belong to (editors inserted later, before affs)
    contrib_group = f"<contrib-group>{''.join(contribs)}{affs_xml}</contrib-group>" if contribs else ""
    affs = "" if contribs else affs_xml
    notes = f"<author-notes>{''.join(author_notes)}</author-notes>" if author_notes else ""
    abstract = f"<abstract>{fparts['abstract']}</abstract>" if fparts.get("abstract", "").strip() else ""
    kwds = ""
    if front.get("keywords"):
        kt = f"<title>{esc(front['keywords_title'])}</title>" if front.get("keywords_title") else ""
        kwds = f"<kwd-group kwd-group-type=\"author\">{kt}{''.join(f'<kwd>{esc(k)}</kwd>' for k in front['keywords'])}</kwd-group>"
    funding = ""
    fund = front.get("funding") or {}
    if fund.get("statement") or fund.get("awards"):
        lead_art = re.compile(r"^(?:the|a|an)\s+", re.I)
        groups = "".join(
            f"<award-group id=\"award{n}\"><funding-source>{esc(lead_art.sub('', aw['funder'].strip()))}</funding-source>"
            + "".join(f"<award-id>{esc(i)}</award-id>" for i in aw.get("award_ids", [])) + "</award-group>"
            for n, aw in enumerate(fund.get("awards", []), start=1))
        statement_text = (fund.get("statement") or "").strip()
        emit_statement = bool(statement_text)
        if emit_statement and funding_statement_mode() == "drop_if_in_ack":
            ack_xml = "".join(bparts.get("ack") or [])
            ack_plain = re.sub(r"<[^>]+>", " ", ack_xml)
            ack_plain = re.sub(r"\s+", " ", ack_plain).casefold()
            stmt_plain = re.sub(r"\s+", " ", statement_text).casefold()
            if stmt_plain and stmt_plain in ack_plain:
                emit_statement = False
        statement = f"<funding-statement>{esc(statement_text)}</funding-statement>" if emit_statement else ""
        if groups or statement:
            funding = f"<funding-group>{groups}{statement}</funding-group>"
    # FIX-14c: closed vocabulary + structural homes; drop values that duplicate held fields
    from src.bibtex import latex_to_text as _latex_to_text

    def _held_norm(s: str) -> str:
        return re.sub(r"\s+", " ", _latex_to_text(s or "")).casefold()

    held_plain = set()
    for a in front.get("authors", []):
        for e in a.get("emails", []) or []:
            held_plain.add(_held_norm(e))
        for n in a.get("notes", []) or []:
            held_plain.add(_held_norm(n))
    for tn in front.get("title_notes") or []:
        note_t = tn if isinstance(tn, str) else tn.get("text", "")
        held_plain.add(_held_norm(note_t))
    # Printed corpus for de-dupe (FIX-14c): held notes/emails + body + abstract/title XML.
    # Drop only contacts that are already emitted in those places (2106 github URL in
    # abstract). Do not use the raw front source — a brace-group email that appears only
    # there is NOT yet printed (1512) and must stay as custom-meta Email.
    printed_parts = [body]
    # a \footnotetext between the abstract and the first heading is a body footnote already
    # (back fn-group); the front model may copy it into other_metadata too (2106.09685v2)
    printed_parts.extend(bparts.get("footnotes") or [])
    for part in (fparts.get("abstract"), fparts.get("title"), fparts.get("subtitle")):
        if part:
            printed_parts.append(part)
    printed_parts.extend(sorted(held_plain))
    printed_plain = _held_norm(re.sub(r"<[^>]+>", " ", " ".join(printed_parts)))
    held_emails = []
    for a in front.get("authors", []):
        for e in a.get("emails", []) or []:
            held_emails.append(_held_norm(e))

    def _already_printed(norm: str, raw: str = "") -> bool:
        if not norm.strip():
            return True
        if norm in held_plain:
            return True
        if len(norm) >= 12 and norm in printed_plain:
            return True
        # Brace-group email: drop when any local-part is already a held author email
        # (2106: yuanzhil in {edwardhu,…,yuanzhil,…}@microsoft.com plus held
        # yuanzhil@andrew.cmu.edu). Keep when no local is held (1512).
        gm = re.match(r"^\{([^}]+)\}@([\w.\-]+)$", raw.strip())
        if gm:
            locals_ = [p.strip().casefold() for p in re.split(r"[,;]", gm.group(1)) if p.strip()]
            if locals_ and any(
                any(le.split("@")[0] == loc or le.startswith(loc + "@")
                    for le in held_emails)
                for loc in locals_
            ):
                return True
        return False

    alt_titles = []
    editor_contribs = []
    extra_kwds = []
    custom_items = []
    for m in front.get("other_metadata") or []:
        text = (m.get("text") or "").strip()
        reason = m.get("reason") or ""
        if not text:
            continue
        norm = _held_norm(text)
        if _already_printed(norm, text):
            continue  # duplicate of held field / already-printed text
        label = meta_label(text, reason)
        if label == "MSC":
            extra_kwds.append(class_kwd_group("MSC", text))
        elif label == "PACS":
            extra_kwds.append(class_kwd_group("PACS", text))
        elif label == "Running title":
            alt_titles.append(f"<alt-title alt-title-type=\"running-head\">{esc(text)}</alt-title>")
        elif label == "Running author":
            alt_titles.append(f"<alt-title alt-title-type=\"running-author\">{esc(text)}</alt-title>")
        elif label == "Editor" and editor_names(text):
            # PMC style: contrib needs name/collab/anonymous; one structured <name> per editor
            for given, surname in editor_names(text):
                editor_contribs.append(
                    f"<contrib contrib-type=\"editor\"><name><surname>{esc(surname)}</surname>"
                    f"<given-names>{esc(given)}</given-names></name></contrib>")
        elif _is_custom_meta_prose(text):
            # N-11 / CHK-03: prose belongs in a footnote, not custom-meta
            # (2106 Version note from \footnotetext).
            fn_i = len(title_fns) + 1
            fn_id = f"title-note{fn_i}"
            label_txt = next_fn_mark(title_fn_labels)
            title_fns.append(
                f"<fn id={attr(fn_id)} fn-type={attr(_title_fn_type(text))}>"
                f"{_fn_with_label(label_txt)}"
                f"<p>{front_text_xml(text, body_labels)}</p></fn>")
        else:
            custom_items.append(
                f"<custom-meta><meta-name>{esc(label)}</meta-name>"
                f"<meta-value>{esc(text)}</meta-value></custom-meta>")
    if alt_titles:
        title += "".join(alt_titles)
    if title_fns:
        title += "<fn-group>" + "".join(title_fns) + "</fn-group>"
    custom = ("<custom-meta-group>" + "".join(custom_items) + "</custom-meta-group>") if custom_items else ""
    if extra_kwds:
        kwds = (kwds or "") + "".join(extra_kwds)
    if editor_contribs:
        # DTD: contrib-group is contrib+ then aff*; editors must precede affiliations.
        if contribs:
            contrib_group = (
                f"<contrib-group>{''.join(contribs)}{''.join(editor_contribs)}{affs_xml}</contrib-group>"
            )
            affs = ""
        else:
            contrib_group = f"<contrib-group>{''.join(editor_contribs)}</contrib-group>"

    jm = JOURNAL  # scripts/config.json; issn_is_placeholder marks a temporary ISSN
    issn = f"<issn pub-type=\"epub\">{esc(jm['issn_epub'])}</issn>" if jm.get("issn_epub") else ""
    journal_title, abbrev, publisher = journal_names(jm)
    journal_meta = (f"<journal-meta><journal-id journal-id-type=\"publisher-id\">{esc(jm.get('journal_id', 'arXiv'))}</journal-id>"
                    f"<journal-title-group><journal-title>{esc(journal_title)}</journal-title>"
                    + (f"<abbrev-journal-title abbrev-type=\"publisher\">{esc(abbrev)}</abbrev-journal-title>" if abbrev else "")
                    + f"</journal-title-group>{issn}"
                    f"<publisher><publisher-name>{esc(publisher)}</publisher-name></publisher></journal-meta>")
    article_meta = ("<article-meta>" + "".join(ids) + categories + f"<title-group>{title}</title-group>"
                    + contrib_group + affs + notes + posted
                    + f"<elocation-id>{esc(pid)}</elocation-id>" + date_xml(front, pid) + permissions + self_uri
                    + abstract + kwds + funding + custom + "</article-meta>")

    back = []
    back += bparts.get("ack", [])
    if bparts.get("app"):
        back.append("<app-group>" + "".join(bparts["app"]) + "</app-group>")
    # FIX-07: post-appendix declaration sections
    back += bparts.get("sec") or []
    if bparts.get("footnotes"):
        back.append("<fn-group>" + "".join(bparts["footnotes"]) + "</fn-group>")
    if refs:
        items = "".join(
            f"<ref id={attr(r['id'])}><label>{esc(r['label'])}</label>"
            f"{element_citation(r) if r.get('element') else mixed_citation(r, ref_ids, cite_open, cite_close)}</ref>" for r in refs
        )
        back.append(f"<ref-list><title>References</title>{items}</ref-list>")
    back_xml = f"<back>{''.join(back)}</back>" if back else ""

    # namespaces are declared once, on <article>
    inner = f"<front>{journal_meta}{article_meta}</front>{body}{back_xml}"
    inner = re.sub(r' xmlns:(mml|xlink)="[^"]*"', "", inner)
    inner = formula_ids(inner)
    # a translated title is in the article's language (PMC: trans-* needs xml:lang)
    inner = re.sub(r"<(trans-source|trans-title)(?![^>]*xml:lang)", r'<\1 xml:lang="en"', inner)
    return (
        "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n" + DOCTYPE + "\n"
        "<article xmlns:mml=\"http://www.w3.org/1998/Math/MathML\" xmlns:xlink=\"http://www.w3.org/1999/xlink\" "
        "xmlns:ali=\"http://www.niso.org/schemas/ali/1.0/\" article-type=\"research-article\" dtd-version=\"1.4\" xml:lang=\"en\">"
        f"{inner}</article>\n"
    )


XLINK_NS = "http://www.w3.org/1999/xlink"
INLINE_STYLES = ("underline", "monospace", "bold", "italic", "sc", "overline", "strike", "sup", "sub", "roman", "sans-serif")
BARE_DOMAIN = re.compile(r"[A-Za-z0-9-]+(\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}(/\S*)?")


def drop_empty_rows(root) -> None:
    """A <tr> with no cell (every column held by a rowspan from above, as multirow leaves it)
    is invalid JATS: drop it and shorten the rowspans that crossed it. The table reads the same."""
    for group in list(root.iter("thead", "tbody", "tfoot", "table")):
        rows = [r for r in group if r.tag == "tr"]
        for i, row in enumerate(rows):
            if len(row) or (row.text or "").strip():
                continue
            for above in rows[:i]:
                if above.getparent() is None:
                    continue
                k = rows.index(above)
                for cell in above:
                    span = int(cell.get("rowspan", "1") or 1) if (cell.get("rowspan") or "1").isdigit() else 1
                    if k + span > i:
                        if span - 1 > 1:
                            cell.set("rowspan", str(span - 1))
                        else:
                            cell.attrib.pop("rowspan", None)
            row.getparent().remove(row)


LOOSE_HOSTS = ("sec", "body", "app", "list-item", "boxed-text")
LOOSE_INLINE = {"named-content", "inline-formula", "bold", "italic", "xref", "ext-link", "sup", "sub",
                "monospace", "sc", "underline", "uri", "styled-content", "inline-graphic"}


def wrap_loose_text(root) -> None:
    """Text or inline elements sitting directly in an element-only container (<sec>, <body>,
    <list-item>: a leaked argument, an unread command) are wrapped in a <p>, so no word is lost
    and the XML stays valid."""
    for host in list(root.iter(*LOOSE_HOSTS)):
        children = list(host)
        if not ((host.text or "").strip() or any(c.tag in LOOSE_INLINE or (c.tail or "").strip() for c in children)):
            continue
        p = None

        def new_p(index):
            el = etree.Element("p")
            host.insert(index, el)
            return el
        if (host.text or "").strip():
            heads = [c for c in children[:3] if c.tag in ("sec-meta", "label", "title")]
            p = new_p(host.index(heads[-1]) + 1 if heads else 0)
            p.text, host.text = host.text.strip(), None
        for c in children:
            if c.tag in LOOSE_INLINE:
                if p is None:
                    p = new_p(host.index(c))
                tail, c.tail = c.tail, None
                p.append(c)
                c.tail = tail
                continue
            p = None
            if (c.tail or "").strip():
                p = new_p(host.index(c) + 1)
                p.text, c.tail = c.tail.strip(), None

def lift_displays(root) -> None:
    """A display formula inside a style element (\\textit{.. \\[x\\] ..}: the DTD allows no
    <disp-formula> in <italic>) is moved out by splitting the style element around it:
    <italic>a<disp-formula/>b</italic> -> <italic>a</italic><disp-formula/><italic>b</italic>."""
    while True:
        d = next((d for d in root.iter("disp-formula")
                  if d.getparent() is not None and d.getparent().tag in INLINE_STYLES
                  and d.getparent().getparent() is not None), None)
        if d is None:
            return
        par = d.getparent()
        gp = par.getparent()
        after = etree.Element(par.tag, dict(par.attrib))
        after.text, d.tail = d.tail, None
        for sib in list(d.itersiblings()):
            after.append(sib)
        after.tail, par.tail = par.tail, None
        par.remove(d)
        i = gp.index(par)
        gp.insert(i + 1, d)
        gp.insert(i + 2, after)


def pmc_tidy(root) -> None:
    """PMC style rules no model should have to fix: an empty style element (<underline/>, a
    <monospace> holding only a space) is dropped, keeping its whitespace; an ext-link to a bare
    domain (newser.com) gets http://; a whitespace-only <p> is dropped."""
    lift_displays(root)  # before the empty-style cleanup: a split can leave <italic/> behind
    for el in list(root.iter(*INLINE_STYLES)):
        if len(el) == 0 and not (el.text or "").strip() and el.getparent() is not None:
            parent, keep = el.getparent(), (el.text or "") + (el.tail or "")
            prev = el.getprevious()
            if prev is not None:
                prev.tail = (prev.tail or "") + keep
            else:
                parent.text = (parent.text or "") + keep
            parent.remove(el)
    drop_empty_rows(root)
    wrap_loose_text(root)
    # a <p> holding only whitespace (a blank line between a float's parts) carries no words
    for el in list(root.iter("p")):
        if len(el) == 0 and not (el.text or "").strip() and el.getparent() is not None:
            parent, prev = el.getparent(), el.getprevious()
            if el.tail:
                if prev is not None:
                    prev.tail = (prev.tail or "") + el.tail
                else:
                    parent.text = (parent.text or "") + el.tail
            parent.remove(el)
    key = f"{{{XLINK_NS}}}href"
    for el in root.iter("ext-link", "uri"):
        href = el.get(key) or ""
        if BARE_DOMAIN.fullmatch(href):
            el.set(key, "http://" + href)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    args = parser.parse_args()
    xml = build(args.paper_id)
    out = stage_dir(args.paper_id, "assemble") / f"{args.paper_id}.xml"
    try:
        root = etree.fromstring(xml.encode("utf-8"), etree.XMLParser(resolve_entities=False, load_dtd=False, no_network=True))
    except etree.XMLSyntaxError as error:
        write_text(out, xml)
        print(f"FAILED: not well-formed XML: {error} (written for inspection: {rel(out)})", file=sys.stderr)
        return 1
    pmc_tidy(root)
    indent(root)
    pretty = etree.tostring(root, encoding="unicode")
    write_text(out, "<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n" + DOCTYPE + "\n" + pretty + "\n")
    print(f"OK: well-formed JATS, {len(pretty) // 1024} KB -> {rel(out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
