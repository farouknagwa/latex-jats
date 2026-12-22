"""Preview-only XML rewrite and sidecar for `preview.py --pdf`. Never touches the real XML."""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path

from lxml import etree

from .pdf_sizes import match_stem, parse_includegraphics

XLINK = "http://www.w3.org/1999/xlink"
HT = "LJHT:"
BIBR_NEUTRAL = "custom"


def local(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def _text(el) -> str:
    return " ".join("".join(el.itertext()).split()) if el is not None else ""


def _contrib_name(c) -> str:
    nm = c.find(".//name")
    if nm is not None:
        given = "".join(nm.findtext("given-names") or "").strip()
        sur = "".join(nm.findtext("surname") or "").strip()
        return " ".join(x for x in (given, sur) if x)
    sn = c.find(".//string-name")
    if sn is not None:
        return _text(sn)
    return _text(c)


def _text_no_math(el) -> str:
    parts: list[str] = []
    if el is None:
        return ""
    if el.text:
        parts.append(el.text)
    for k in el:
        if not isinstance(k.tag, str):
            continue
        ns = etree.QName(k).namespace or ""
        if local(k) == "tex-math" or "MathML" in ns:
            if k.tail:
                parts.append(k.tail)
            continue
        parts.append(_text_no_math(k))
        if k.tail:
            parts.append(k.tail)
    return " ".join("".join(parts).split())


def _text_skip_label(el) -> str:
    parts: list[str] = []
    if el is None:
        return ""
    if el.text:
        parts.append(el.text)
    for k in el:
        if local(k) == "label":
            if k.tail:
                parts.append(k.tail)
            continue
        parts.append(_text(k))
        if k.tail:
            parts.append(k.tail)
    return " ".join("".join(parts).split())


def _label_of(el) -> str:
    lab = el.find("label") if el is not None else None
    return _text(lab) if lab is not None else ""


def _by_id(root, rid: str):
    if not rid:
        return None
    found = root.xpath(f'//*[@id="{rid}"]')
    return found[0] if found else None


def _panel_labels_from_table(fig) -> list[str]:
    """Labels from a graphic-row / label-row table inside a figure (1406 Fig 1)."""
    labs: list[str] = []
    for tw in fig:
        if local(tw) != "table-wrap":
            continue
        rows = [tr for tr in tw.iter("tr")]
        if len(rows) < 2:
            continue
        for row in reversed(rows):
            tds = [td for td in row if local(td) == "td"]
            if not tds:
                continue
            if any(list(td.iter("graphic")) or list(td.iter("inline-graphic")) for td in tds):
                continue
            texts = [_text(td) for td in tds]
            if any(texts):
                labs.extend(t for t in texts if t)
                return labs
    return labs


def collect_sidecar(root, files_dir: Path | None = None, flat_tex: str = "") -> dict:
    authors, notes, affs = [], [], []
    am = root.find(".//article-meta")
    if am is None:
        am = root
    for c in am.findall(".//contrib"):
        if (c.get("contrib-type") or "author") != "author":
            continue
        marks = []
        for x in c.findall("xref"):
            if x.get("ref-type") not in ("aff", "author-notes", "corresp"):
                continue
            tgt = _by_id(root, (x.get("rid") or "").split()[0])
            lab = _label_of(tgt) or _text(x)
            if lab:
                marks.append(lab)
        authors.append({"name": _contrib_name(c), "marks": marks, "surname": (c.findtext(".//surname") or "").strip()})
    for fn in am.findall(".//author-notes/fn") + am.findall(".//author-notes/corresp"):
        notes.append({"id": fn.get("id") or "", "label": _label_of(fn), "text": _text(fn.find("p")) or _text(fn)})
    seen_aff = set()
    for aff in list(am.findall(".//aff")) + list(root.findall(".//aff")):
        aid = aff.get("id") or id(aff)
        if aid in seen_aff:
            continue
        seen_aff.add(aid)
        affs.append({"id": aff.get("id") or "", "label": _label_of(aff), "text": _text_skip_label(aff)})
    labels = {}
    captions = {}
    statements = {}
    for el in root.iter("fig", "table-wrap", "table-wrap-group", "fig-group", "disp-formula", "statement", "sec", "app", "ref"):
        i = el.get("id")
        if not i:
            continue
        lab = _label_of(el)
        if lab:
            labels[i] = lab
        cap = el.find("caption")
        if cap is not None:
            captions[i] = _text_no_math(cap) or _text(cap)
        if local(el) == "statement":
            statements[i] = {"type": el.get("content-type") or "", "label": lab, "title": _text(el.find("title"))}
    images = {}
    panels: dict[str, list[str]] = {}
    for g in root.iter("fig-group"):
        gid = g.get("id") or ""
        labs = [_label_of(f) for f in g if local(f) == "fig"]
        if gid and any(labs):
            panels[gid] = labs
    for fig in root.iter("fig"):
        parent = fig.getparent()
        if parent is not None and local(parent) == "fig-group":
            continue
        fid = fig.get("id") or ""
        if not fid:
            continue
        labs = _panel_labels_from_table(fig)
        if labs:
            panels[fid] = labs
    table = parse_includegraphics(flat_tex) if flat_tex else {}
    order = list(table.pop("_order", []) or [])
    used = set()
    for g in list(root.iter("graphic")) + list(root.iter("inline-graphic")):
        href = g.get(f"{{{XLINK}}}href") or ""
        spec = match_stem(href, table)
        stem = Path(href.split("/")[-1]).stem if href else ""
        if spec is None and order:
            # document-order fallback for ambiguous stems
            while order and order[0] in used:
                order.pop(0)
            if order:
                spec = table.get(order.pop(0))
        if spec and stem:
            images[stem] = {k: v for k, v in spec.items() if k != "_order"}
            used.add(stem)
    return {
        "authors": authors,
        "notes": notes,
        "affs": affs,
        "labels": labels,
        "captions": captions,
        "caption_items": [{"id": k, "text": v} for k, v in captions.items()],
        "label_items": [{"id": k, "text": v} for k, v in labels.items()],
        "statements": statements,
        "images": images,
        "panels": panels,
        "resource_path": str(files_dir.resolve()) if files_dir is not None else "",
    }


_HT_SKIP = {"tex-math", "graphic", "inline-graphic", "alternatives"}


def _ensure_ht(el, eid: str) -> None:
    """Prefix a LJHT:id token so the Lua filter can emit \\hypertarget{id}{}."""
    if not eid:
        return
    token = HT + eid
    blob = _text(el)
    if token in blob:
        return
    for child in el:
        if not isinstance(child.tag, str):
            continue
        ln = local(child)
        ns = etree.QName(child).namespace
        if ln in _HT_SKIP or (ns and "MathML" in ns):
            continue
        if child.text and child.text.strip():
            if not child.text.lstrip().startswith(HT):
                child.text = token + " " + child.text
            return
        for gc in child:
            if not isinstance(gc.tag, str):
                continue
            gln = local(gc)
            gns = etree.QName(gc).namespace
            if gln in _HT_SKIP or (gns and "MathML" in gns):
                continue
            if gc.text and gc.text.strip() and not gc.text.lstrip().startswith(HT):
                gc.text = token + " " + gc.text
                return
            break
    p = etree.Element("p")
    p.text = token
    el.insert(0, p)


def _convert_pubids(el) -> None:
    for pid in list(el.iter("pub-id")):
        kind = (pid.get("pub-id-type") or "").lower()
        ident = _text(pid)
        if not ident:
            continue
        href = None
        if kind == "doi":
            doi = ident.replace("https://doi.org/", "").replace("http://dx.doi.org/", "")
            href = "https://doi.org/" + doi.split()[0]
        elif kind == "arxiv":
            # the id only: the pub-id may carry the printed category ("1308.0850 [cs.NE]")
            arx = ident.replace("arXiv:", "").replace("https://arxiv.org/abs/", "")
            href = "https://arxiv.org/abs/" + arx.split()[0]
        if href is None:
            continue
        link = etree.Element("ext-link")
        link.set("ext-link-type", "uri")
        link.set(f"{{{XLINK}}}href", href)
        link.text = ident
        parent = pid.getparent()
        if parent is None:
            continue
        # lxml's remove() takes the element's tail with it: carry the text that follows
        # the pub-id ("arXiv:<id> [cs], December 2020", ", https://doi.org/") onto the link.
        link.tail = pid.tail
        parent.replace(pid, link)
    for uri in list(el.iter("uri")):
        href = uri.get(f"{{{XLINK}}}href") or _text(uri)
        if href.startswith("http"):
            uri.tag = "ext-link"
            uri.set(f"{{{XLINK}}}href", href)


_URL = re.compile(r"(https?://[^\s<>]+)")


def _linkify_bare_urls(el) -> None:
    for node in el.iter():
        if not isinstance(node.tag, str) or local(node) in ("ext-link", "uri"):
            continue
        if node.text and _URL.search(node.text):
            _split_urls(node, "text")
        if node.tail and _URL.search(node.tail):
            _split_urls(node, "tail")


def _dangling_resolver(node, attr: str, url: str) -> bool:
    """`url` ends the text and the next element is the link that completes it
    ("https://doi.org/" + <ext-link>10.1137/..</ext-link>): it is a prefix, not a link."""
    nxt = node.getnext() if attr == "tail" else (node[0] if len(node) else None)
    if nxt is None or not isinstance(nxt.tag, str) or local(nxt) != "ext-link":
        return False
    href = nxt.get(f"{{{XLINK}}}href") or ""
    return href.startswith(url) or bool(re.fullmatch(r"https?://[^/\s]+/?", url))


def _split_urls(node, attr: str) -> None:
    raw = getattr(node, attr) or ""
    parts = _URL.split(raw)
    if len(parts) >= 3 and parts[-1] == "" and _dangling_resolver(node, attr, parts[-2]):
        parts = parts[:-3] + [parts[-3] + parts[-2]]
    if len(parts) == 1:
        return

    def link_el(url: str, rest: str):
        a = etree.Element("ext-link")
        a.set(f"{{{XLINK}}}href", url.rstrip(".,;"))
        a.text = url.rstrip(".,;")
        a.tail = rest
        return a

    if attr == "tail":
        parent = node.getparent()
        if parent is None:
            return
        node.tail = parts[0]
        insert_at = list(parent).index(node) + 1
        i = 1
        while i < len(parts):
            url, rest = parts[i], parts[i + 1] if i + 1 < len(parts) else ""
            parent.insert(insert_at, link_el(url, rest))
            insert_at += 1
            i += 2
        return
    # attr == text: URL pieces go before existing children (REVIEW 6.5)
    node.text = parts[0]
    insert_at = 0
    i = 1
    while i < len(parts):
        url, rest = parts[i], parts[i + 1] if i + 1 < len(parts) else ""
        node.insert(insert_at, link_el(url, rest))
        insert_at += 1
        i += 2


def _format_person_name(el) -> str:
    sur = _text(el.find("surname"))
    given = _text(el.find("given-names"))
    suffix = _text(el.find("suffix"))
    if sur and given:
        s = f"{sur}, {given}"
    else:
        s = sur or given or _text(el)
    if suffix:
        s = f"{s} {suffix}"
    return s


def _format_people(cit) -> str:
    names: list[str] = []
    etal = False
    for pg in cit.findall("person-group"):
        role = pg.get("person-group-type") or "author"
        if role not in ("author", "allauthors", ""):
            continue
        for k in pg:
            ln = local(k)
            if ln in ("name", "string-name"):
                names.append(_format_person_name(k))
            elif ln == "collab":
                names.append(_text(k))
            elif ln == "etal":
                etal = True
    for k in cit:
        if local(k) == "collab":
            names.append(_text(k))
    names = [n for n in names if n]
    if not names:
        return ""
    if etal:
        return ", ".join(names) + " et al."
    if len(names) == 1:
        return names[0]
    if len(names) == 2:
        return f"{names[0]} and {names[1]}"
    return ", ".join(names[:-1]) + ", and " + names[-1]


def _pages_of(cit) -> str:
    fpage = _text(cit.find("fpage"))
    lpage = _text(cit.find("lpage"))
    eloc = _text(cit.find("elocation-id"))
    if fpage and lpage:
        return f"{fpage}–{lpage}"
    return fpage or eloc


def _element_citation_as_mixed(cit):
    """Punctuated mixed-citation: authors, (year). title. italic source volume(issue): pages."""
    mixed = etree.Element("mixed-citation")
    for k, v in cit.attrib.items():
        mixed.set(k, v)
    people = _format_people(cit)
    year = _text(cit.find("year"))
    title = _text(cit.find("article-title")) or _text(cit.find("chapter-title")) or _text(cit.find("data-title"))
    source = _text(cit.find("source"))
    conf = _text(cit.find("conf-name"))
    vol = _text(cit.find("volume"))
    iss = _text(cit.find("issue"))
    pages = _pages_of(cit)
    pub = _text(cit.find("publisher-name"))
    loc = _text(cit.find("publisher-loc"))
    comment = _text(cit.find("comment"))
    bits: list[str] = []
    if people:
        bits.append(people)
    if year:
        bits.append(f"({year}).")
    elif people:
        bits[-1] = bits[-1].rstrip(".") + "."
    if title:
        bits.append(title.rstrip(".") + ".")
    head = " ".join(bits)
    src_text = source or conf
    mixed.text = (head + " ") if head else None
    if src_text:
        it = etree.SubElement(mixed, "italic")
        it.text = src_text
        tail = ""
        if vol and iss:
            tail += f" {vol}({iss})"
        elif vol:
            tail += f" {vol}"
        if pages:
            tail += f": {pages}" if vol else f" {pages}"
        if pub:
            tail += f". {pub}"
            if loc:
                tail += f", {loc}"
        if comment:
            tail += f" {comment}"
        tail += "."
        it.tail = tail
    else:
        extra = ""
        if pages:
            extra += f" {pages}."
        if pub:
            extra += f" {pub}."
        if mixed.text:
            mixed.text = mixed.text.rstrip() + extra
        else:
            mixed.text = extra.lstrip()
    links = list(cit.iter("ext-link"))
    if links:
        if len(mixed) and mixed[-1].tail is not None:
            mixed[-1].tail = (mixed[-1].tail or "").rstrip(".") + ". "
        elif mixed.text:
            mixed.text = mixed.text.rstrip(".") + ". "
        for i, link in enumerate(links):
            a = copy.deepcopy(link)
            a.tail = "." if i == len(links) - 1 else "; "
            mixed.append(a)
    return mixed


LABELLED_MODES = ("numeric", "super", "alpha")


def prints_ref_label(label: str, label_mode: str | None) -> bool:
    """Does the paper's own reference list print `label` in front of each entry?

    numeric / super / alpha styles print it ([1], [BDF21]). author-year styles do not: the
    JATS <label> there ("Axelrod et al., 2011") is only the in-text citation key. With no
    known style, only a purely numeric label is printed.
    """
    if not label:
        return False
    mode = (label_mode or "").strip().lower()
    if mode in LABELLED_MODES:
        return True
    if mode == "authoryear":
        return False
    return label.isdigit()


def ref_label_mode(references_json: Path) -> str | None:
    """cite_style.mode from the references stage; None when missing or unreadable."""
    try:
        data = json.loads(Path(references_json).read_text(encoding="utf-8"))
        mode = ((data or {}).get("cite_style") or {}).get("mode")
        return mode if isinstance(mode, str) and mode else None
    except (OSError, ValueError, AttributeError):
        return None


def _flatten_refs(doc, label_mode: str | None = None) -> None:
    for rl in list(doc.iter("ref-list")):
        parent = rl.getparent()
        if parent is None:
            continue
        sec = etree.Element("sec")
        sec.set("id", rl.get("id") or "ljrefs")
        title = etree.SubElement(sec, "title")
        title.text = "References"
        for ref in [r for r in rl if local(r) == "ref"]:
            _convert_pubids(ref)
            _linkify_bare_urls(ref)
            rid = ref.get("id") or ""
            lab = _label_of(ref)
            p = etree.Element("p")
            if rid:
                p.set("id", rid)
            cit = ref.find("mixed-citation")
            if cit is None:
                raw = ref.find("element-citation")
                cit = _element_citation_as_mixed(raw) if raw is not None else None
            prefix = (HT + rid + " ") if rid else ""
            if prints_ref_label(lab, label_mode):
                prefix += f"[{lab}] "
            if cit is not None:
                p.append(copy.deepcopy(cit))
                if p[0].text:
                    p[0].text = prefix + p[0].text
                else:
                    p.text = prefix
            else:
                p.text = prefix + _text(ref)
            sec.append(p)
        parent.replace(rl, sec)


def _flatten_fig_tables(doc) -> None:
    for fig in list(doc.iter("fig")):
        tws = [t for t in fig if local(t) == "table-wrap"]
        if not tws:
            continue
        for tw in tws:
            graphics = list(tw.iter("inline-graphic")) + list(tw.iter("graphic"))
            at = list(fig).index(tw)
            if graphics:
                row = etree.Element("p")
                for g in graphics:
                    ig = etree.Element("inline-graphic")
                    for k, v in g.attrib.items():
                        ig.set(k, v)
                    row.append(ig)
                fig.insert(at, row)
            fig.remove(tw)


def _flatten_fig_groups(doc) -> None:
    """Pandoc's JATS reader does not emit a Figure for <fig-group>; fold it into one <fig>."""
    for g in list(doc.iter("fig-group")):
        parent = g.getparent()
        if parent is None:
            continue
        fig = etree.Element("fig")
        if g.get("id"):
            fig.set("id", g.get("id"))
        lab = g.find("label")
        if lab is not None:
            fig.append(copy.deepcopy(lab))
        cap = g.find("caption")
        if cap is not None:
            fig.append(copy.deepcopy(cap))
        row = etree.Element("p")
        for sub in [c for c in g if local(c) == "fig"]:
            for gr in list(sub.iter("graphic")) + list(sub.iter("inline-graphic")):
                ig = etree.Element("inline-graphic")
                for k, v in gr.attrib.items():
                    ig.set(k, v)
                row.append(ig)
        if len(row):
            fig.append(row)
        at = list(parent).index(g)
        for k, el in enumerate(_anchor_paragraphs([s.get("id") for s in g if local(s) == "fig" and s.get("id")])):
            parent.insert(at + k, el)   # a reference to a panel (`Figure 1a`) lands on the folded figure
        parent.replace(g, fig)


def _anchor_paragraphs(ids: list[str]) -> list:
    """One marker paragraph (`LJHT:<id>`, which src/pdf_filter.lua turns into a \\hypertarget) for each id. A float that is
    folded into one keeps its own id on the float itself (pandoc gives the Table / Figure an identifier); the ids of its
    panels would be dropped with the panels, and a reference to a panel (`Table 1a`) then points nowhere in the PDF. The
    markers stand in their own paragraphs in front of the folded float, never in a caption (a \\hypertarget in a moving
    argument crashes hyperref)."""
    out = []
    for i in ids:
        p = etree.Element("p")
        p.text = HT + i
        out.append(p)
    return out


def _flatten_table_groups(doc) -> None:
    """Pandoc's JATS reader does not know <table-wrap-group> (it drops the group's label and the panels' labels); fold it
    into one <table-wrap>: the group's label and caption, each panel's "(a) caption" as a caption paragraph (a panel's own
    footer words after it), all the panels' tables in order (pandoc keeps every <table> of a table-wrap; pdf_filter.lua
    puts the caption on the first and lets the others follow; a panel after the first has its label as a paragraph in
    front of its table). The panels' ids stay as anchors in front of the float
    (`_anchor_paragraphs`) and a panel that shows pictures instead of a table keeps them, as a paragraph of pictures in
    front of the float."""
    for g in list(doc.iter("table-wrap-group")):
        parent = g.getparent()
        if parent is None:
            continue
        tw = etree.Element("table-wrap")
        if g.get("id"):
            tw.set("id", g.get("id"))
        lab = g.find("label")
        if lab is not None:
            tw.append(copy.deepcopy(lab))
        cap = etree.SubElement(tw, "caption")
        gcap = g.find("caption")
        for p in (list(gcap) if gcap is not None else []):
            cap.append(copy.deepcopy(p))
        panels = [c for c in g if local(c) == "table-wrap"]
        for sub in panels:
            sl, sc = sub.find("label"), sub.find("caption")
            para = etree.SubElement(cap, "p")
            para.text = (_text(sl) + " " if sl is not None and _text(sl) else "")
            if sc is not None:
                _append_mixed(para, sc.find("p") if sc.find("p") is not None else sc)
            foot = sub.find("table-wrap-foot")
            for fp in (foot.findall("p") if foot is not None else []):
                if len(para):
                    para[-1].tail = (para[-1].tail or "") + " "
                else:
                    para.text = (para.text or "") + " "
                _append_mixed(para, fp)
        # every panel's table stays (the Lua filter puts the caption on the first one and keeps the others after it);
        # a panel after the first is announced by its own label in front of its table, as the caption's "(b) ..." line
        # names it (the first panel's letter is the caption's first line, right above its table)
        first_table = True
        for sub in panels:
            tables = list(sub.iter("table"))
            if tables and not first_table and sub.find("label") is not None and _text(sub.find("label")):
                mark = etree.SubElement(tw, "p")
                mark.text = _text(sub.find("label"))
            for t in tables:
                tw.append(copy.deepcopy(t))
            first_table = first_table and not tables
        before = _anchor_paragraphs([s.get("id") for s in panels if s.get("id")])
        pics = [gr for sub in panels if sub.find(".//table") is None for gr in list(sub.iter("graphic")) + list(sub.iter("inline-graphic"))]
        if pics:
            row = etree.Element("p")
            for gr in pics:
                ig = etree.SubElement(row, "inline-graphic")
                for k, v in gr.attrib.items():
                    ig.set(k, v)
            before.append(row)
        at = list(parent).index(g)
        for k, el in enumerate(before):
            parent.insert(at + k, el)
        parent.replace(g, tw)


def _append_mixed(dst, src) -> None:
    """Copy src's mixed content (text + children, including math) onto dst."""
    if src is None:
        return
    if src.text:
        if len(dst):
            last = dst[-1]
            last.tail = (last.tail or "") + src.text
        else:
            dst.text = (dst.text or "") + src.text
    for k in list(src):
        dst.append(copy.deepcopy(k))


def _rewrite_statements(doc) -> None:
    for st in list(doc.iter("statement")):
        eid = st.get("id") or ""
        lab = _label_of(st)
        title = st.find("title")
        boxed = etree.Element("boxed-text")
        if eid:
            boxed.set("id", eid)
        boxed.set("content-type", st.get("content-type") or "statement")
        head = etree.SubElement(boxed, "p")
        if eid:
            head.text = HT + eid + " "
        if lab:
            b = etree.SubElement(head, "bold")
            b.text = lab if lab.endswith(".") else lab + "."
            b.tail = " "
        _append_mixed(head, title)
        for k in list(st):
            if local(k) in ("label", "title"):
                continue
            boxed.append(copy.deepcopy(k))
        parent = st.getparent()
        if parent is not None:
            parent.replace(st, boxed)


def _unmark_simple_lists(doc) -> None:
    """JATS simple and order both become OrderedList in pandoc; map simple to bullet.

    HTML keeps list-item labels on simple lists (jats_html skip_tags is empty),
    so fold <label> into the first paragraph rather than dropping it.
    """
    for lst in doc.iter("list"):
        if (lst.get("list-type") or "") != "simple":
            continue
        lst.set("list-type", "bullet")
        for item in lst:
            if local(item) != "list-item":
                continue
            lab_el = item.find("label")
            if lab_el is None:
                continue
            lab = _text(lab_el)
            item.remove(lab_el)
            if not lab:
                continue
            p = next((k for k in item if local(k) == "p"), None)
            if p is None:
                p = etree.Element("p")
                p.text = lab
                item.insert(0, p)
            elif p.text:
                p.text = lab + " " + p.text
            else:
                p.text = lab + " "


def _neutral_bibr(doc) -> None:
    for x in doc.iter("xref"):
        if x.get("ref-type") == "bibr":
            x.set("ref-type", BIBR_NEUTRAL)


def _mark_targets(doc) -> None:
    # sec/app/fig/table-wrap already become Header/Figure/Table with identifiers
    # (\\label). Injecting LJHT into titles/captions puts \\hypertarget in a
    # moving argument and crashes hyperref. Only mark dropped ids here.
    for el in list(doc.iter("disp-formula")):
        eid = el.get("id")
        if not eid:
            continue
        parent = el.getparent()
        if parent is None:
            continue
        p = etree.Element("p")
        p.text = HT + eid
        # In lxml the text after an element is that element's tail, so inserting right after
        # the element puts the marker AFTER its tail: the anchor landed behind the next
        # sentence (mid-paragraph, on the next page when the paragraph broke there). The tail
        # moves to the marker, so the marker sits right behind the formula.
        p.tail, el.tail = el.tail, None
        parent.insert(list(parent).index(el) + 1, p)
    for el in doc.iter("boxed-text"):
        eid = el.get("id")
        if eid:
            _ensure_ht(el, eid)


def prepared_for_pdf(doc, label_mode: str | None = None):
    """Mutate a preview copy (already `prepared(..., "tex", ...)`). Returns the same tree.

    label_mode is the paper's cite_style.mode (references.json); it decides whether each
    reference starts with its [label] (see prints_ref_label)."""
    _convert_pubids(doc)
    _linkify_bare_urls(doc)
    _flatten_refs(doc, label_mode)
    _flatten_fig_groups(doc)
    _flatten_table_groups(doc)
    _flatten_fig_tables(doc)
    _rewrite_statements(doc)
    _unmark_simple_lists(doc)
    _neutral_bibr(doc)
    _mark_targets(doc)
    return doc


def write_sidecar(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
