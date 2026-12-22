"""Our own JATS -> HTML renderer for the `preview` stage.

Pure function: never writes files, never changes the tree it is given.
Every element that has a JATS @id keeps it as its HTML id (plus data-kind),
so the preview can attach review overlays.
Formulas are shown from the shipped MathML (rendered later by MathJax).
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field

from lxml import etree

from .texutil import unwrap_tex

MML = "http://www.w3.org/1998/Math/MathML"
XLINK = "http://www.w3.org/1999/xlink"


@dataclass
class RenderResult:
    html: str
    nav: list = field(default_factory=list)
    blocks: dict = field(default_factory=dict)


def esc(text) -> str:
    return html.escape(text or "", quote=True)


def safe_href(href: str) -> str:
    """http(s)/mailto/ftp/# paths only; javascript: and data: stay visible text, not a link."""
    h = (href or "").strip()
    if not h:
        return ""
    low = h.casefold()
    if low.startswith(("javascript:", "data:", "vbscript:")):
        return ""
    if h.startswith("#") or re.match(r"^(?:https?|mailto|ftp):", h, re.I):
        return h
    if re.match(r"^[A-Za-z][A-Za-z0-9+.-]*:", h):
        return ""
    return h


def local(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


def ns(el) -> str:
    return etree.QName(el).namespace or "" if isinstance(el.tag, str) else ""


INLINE = {"bold": ("b", ""), "italic": ("i", ""), "sc": ("span", "sc"), "monospace": ("code", ""),
          "sup": ("sup", ""), "sub": ("sub", ""), "underline": ("u", ""), "overline": ("span", "ovl"),
          "strike": ("s", ""), "roman": ("span", "rom"), "sans-serif": ("span", "sans"),
          "styled-content": ("span", "styled"), "named-content": ("span", "named"), "abbrev": ("abbr", ""),
          "inline-supplementary-material": ("span", "supp"), "x": ("span", "x")}
TRANSPARENT = {"alternatives", "article-meta", "front", "body", "back", "title-group", "contrib-group",
               "caption", "fig-group", "app-group", "kwd-group", "ref-list",
               "fn-group", "notes", "list-item", "pub-history", "permissions", "abstract", "trans-abstract",
               "named-content-group", "sec-meta", "processing-meta", "custom-meta-group", "journal-meta"}
SKIP = {"journal-meta", "processing-meta", "custom-meta-group",
        "self-uri", "counts", "issn", "publisher", "journal-title-group", "journal-id", "object-id"}


class Renderer:
    def __init__(self, image_map: dict):
        self.image_map = image_map
        self.nav: list = []
        self.blocks: dict = {"_unknown": [], "_tex_only": [], "_xrefs": {}, "_missing_images": []}
        self.xref_n = 0
        self.depth = 0

    # ---- helpers
    def attrs(self, el, kind=None, extra="") -> str:
        out = ""
        i = el.get("id")
        if i:
            out += f' id="{esc(i)}"'
            self.blocks.setdefault(i, {"kind": kind or local(el), "label": self.label_of(el)})
        out += f' data-kind="{esc(kind or local(el))}"'
        return out + extra

    @staticmethod
    def label_of(el) -> str:
        lab = el.find("label")
        return "".join(lab.itertext()).strip() if lab is not None else ""

    def text(self, el) -> str:
        return esc(el.text)

    def tail(self, el) -> str:
        return esc(el.tail)

    def children(self, el, skip=()) -> str:
        out = self.text(el)
        for k in el:
            if not isinstance(k.tag, str):
                out += esc(k.tail)
                continue
            if local(k) in skip:
                out += esc(k.tail)
                continue
            out += self.node(k) + esc(k.tail)
        return out

    # ---- math
    def mathml(self, m) -> str:
        def ser(e) -> str:
            name = local(e)
            a = "".join(f' {esc(etree.QName(k).localname)}="{esc(v)}"' for k, v in e.attrib.items()
                        if not etree.QName(k).namespace)
            inner = esc(e.text) + "".join(ser(c) + esc(c.tail) for c in e if isinstance(c.tag, str))
            return f"<{name}{a}>{inner}</{name}>"
        out = ser(m)
        return out.replace("<math", '<math xmlns="http://www.w3.org/1998/Math/MathML"', 1)

    def formula_body(self, el) -> str:
        m = next((x for x in el.iter() if ns(x) == MML and local(x) == "math"), None)
        if m is not None:
            return self.mathml(m)
        tm = next(iter(el.iter("tex-math")), None)
        if tm is not None:
            self.blocks["_tex_only"].append(el.get("id"))
            return f'<code class="tex-only">{esc(unwrap_tex("".join(tm.itertext())))}</code>'
        return self.children(el, skip=("label",))

    # ---- graphics
    def graphic(self, g, alt="") -> str:
        href = g.get(f"{{{XLINK}}}href") or ""
        src = self.image_map.get(href)
        if src is None:
            self.blocks["_missing_images"].append(href)
            return f'<div class="missing-img">missing image: {esc(href)}</div>'
        tag = "img" if local(g) == "graphic" else "img"
        cls = "graphic" if local(g) == "graphic" else "inline-graphic"
        return f'<{tag} class="{cls}" loading="lazy" src="{esc(src)}" alt="{esc(alt)}">'

    def graphics_in(self, el, alt) -> str:
        out = ""
        for alt_el in [el]:
            for k in alt_el:
                if local(k) == "graphic":
                    out += self.graphic(k, alt)
                elif local(k) == "alternatives":
                    gs = [g for g in k if local(g) == "graphic"]
                    web = [g for g in gs if g.get("specific-use") == "web"]
                    pick = web[:1] or [g for g in gs if g.get("specific-use") != "original"][:1] or gs[:1]
                    for g in pick:
                        out += self.graphic(g, alt)
        return out

    # ---- nodes
    def node(self, el) -> str:  # noqa: C901
        name = local(el)
        if ns(el) == MML:
            return self.mathml(el)
        if name in SKIP:
            return ""
        if name in INLINE:
            tag, cls = INLINE[name]
            c = f' class="{cls}"' if cls else ""
            return f"<{tag}{c}>{self.children(el)}</{tag}>"
        if name == "article":
            return self.children(el, skip=("sub-article", "response", "floats-group")) + \
                "".join(self.node(k) for k in el if local(k) == "floats-group")
        if name == "article-meta":
            return self.front_meta(el)
        if name in ("sec", "app", "ack", "glossary", "bio"):
            return self.section(el)
        if name == "title":
            return f'<p class="title">{self.children(el)}</p>'
        if name == "label":
            return f'<span class="label">{self.children(el)}</span> '
        if name == "p":
            return f"<p{self.attrs(el) if el.get('id') else ''}>{self.children(el)}</p>"
        if name == "list":
            ltype = el.get("list-type") or ""
            tag = "ol" if ltype in ("order", "alpha-lower", "alpha-upper", "roman-lower", "roman-upper") else "ul"
            extra = ' style="list-style:none"' if ltype == "simple" else ""
            skip_tags = () if ltype == "simple" else ("label",)
            items = "".join(f"<li>{self.children(k, skip=skip_tags)}</li>" if local(k) == "list-item"
                            else self.node(k) for k in el if isinstance(k.tag, str))
            return f"<{tag}{self.attrs(el) if el.get('id') else ''}{extra}>{items}</{tag}>"
        if name == "inline-formula":
            return f'<span class="inl"{self.attrs(el)}>{self.formula_body(el)}</span>'
        if name == "disp-formula":
            lab = self.label_of(el)
            return (f'<div class="disp"{self.attrs(el)}><div class="eq">{self.formula_body(el)}</div>'
                    f'<span class="eqlabel">{esc(lab)}</span></div>')
        if name == "disp-formula-group":
            return f'<div class="dfg"{self.attrs(el)}>{self.children(el)}</div>'
        if name == "tex-math":
            return f'<code class="tex-only">{esc(unwrap_tex("".join(el.itertext())))}</code>'
        if name == "fig":
            return self.figure(el)
        if name == "fig-group":
            return self.fig_group(el)
        if name == "table-wrap":
            return self.table_wrap(el)
        if name == "table-wrap-group":
            return self.table_group(el)
        if name in ("table", "thead", "tbody", "tfoot", "tr", "th", "td", "col", "colgroup"):
            keep = "".join(f' {k}="{esc(v)}"' for k, v in el.attrib.items()
                           if k in ("rowspan", "colspan", "align", "valign", "span", "width", "style"))
            return f"<{name}{keep}>{self.children(el)}</{name}>"
        if name in ("graphic", "inline-graphic"):
            return self.graphic(el)
        if name == "xref":
            self.xref_n += 1
            xid = f"xref-{self.xref_n}"
            self.blocks["_xrefs"][xid] = {"rid": el.get("rid", ""), "ref_type": el.get("ref-type", "")}
            first = (el.get("rid") or "").split()[0] if el.get("rid") else ""
            return (f'<a class="xref" id="{xid}" href="#{esc(first)}" data-rid="{esc(el.get("rid"))}" '
                    f'data-ref-type="{esc(el.get("ref-type"))}">{self.children(el)}</a>')
        if name in ("ext-link", "uri"):
            href = el.get(f"{{{XLINK}}}href") or "".join(el.itertext())
            safe = safe_href(href)
            inner = self.children(el)
            if not safe:
                return f'<span class="ext">{inner}</span>'
            return f'<a class="ext" href="{esc(safe)}" rel="noreferrer" target="_blank">{inner}</a>'
        if name == "funding-group":
            return self.funding_group(el)
        if name == "award-group":
            return self.award_group(el)
        if name == "funding-statement":
            return self.funding_statement(el)
        if name == "fn":
            return f'<div class="fn"{self.attrs(el)}>{self.children(el)}</div>'
        if name == "ref":
            return f'<li class="ref"{self.attrs(el)}>{self.children(el)}</li>'
        if name in ("mixed-citation", "element-citation", "citation-alternatives"):
            return f'<span class="cit">{self.children(el)}</span>'
        if name in ("disp-quote", "boxed-text", "statement", "verse-group", "def-list", "def-item", "term", "def",
                    "supplementary-material", "media", "address", "attrib", "speech", "chem-struct-wrap",
                    "array", "code", "preformat", "fig-group", "table-wrap-foot", "floats-group", "notes",
                    "fn-group", "glossary"):
            if name in ("code", "preformat"):
                return f'<pre class="{name}"{self.attrs(el) if el.get("id") else ""}>{esc("".join(el.itertext()))}</pre>'
            return f'<div class="{name}"{self.attrs(el) if el.get("id") else ""}>{self.children(el)}</div>'
        if name == "ref-list":
            title = el.find("title")
            items = "".join(self.node(k) for k in el if local(k) == "ref")
            other = "".join(self.node(k) for k in el if isinstance(k.tag, str) and local(k) not in ("ref", "title"))
            h = f"<h2>{self.children(title)}</h2>" if title is not None else "<h2>References</h2>"
            return f'<section class="ref-list"{self.attrs(el) if el.get("id") else ""}>{h}{other}<ol class="refs">{items}</ol></section>'
        if name == "isbn":  # inside a reference: the number only, the text around it already says "ISBN"
            return f'<span class="isbn">{self.children(el)}</span>'
        if name in ("break",):
            return "<br>"
        if name in ("hr",):
            return "<hr>"
        if name in TRANSPARENT or name in ("front", "body", "back", "caption", "string-name", "name",
                                           "given-names", "surname", "suffix", "prefix", "person-group",
                                           "source", "year", "volume", "fpage", "lpage", "issue", "pub-id",
                                           "article-title", "etal", "collab", "publisher-name", "publisher-loc",
                                           "edition", "month", "day", "comment", "date-in-citation", "size",
                                           "elocation-id", "chapter-title", "part-title", "series", "conf-name",
                                           "conf-loc", "conf-date", "trans-title", "data-title", "version",
                                           "institution", "country", "city", "state", "addr-line", "email",
                                           "phone", "fax", "role", "degrees", "on-behalf-of", "gov", "patent",
                                           "std", "date", "season", "page-range", "issue-title", "volume-series",
                                           "annotation", "license-p", "copyright-statement", "copyright-year",
                                           "copyright-holder", "ali:free_to_read", "ali:license_ref", "kwd",
                                           "compound-kwd", "subject", "related-article", "related-object",
                                           "funding-source", "award-id", "principal-award-recipient", "license",
                                           "license_ref", "free_to_read", "postal-code", "trans-source",
                                           "subj-group", "alt-text", "long-desc", "object-id", "named-content"):
            return self.children(el)
        self.blocks["_unknown"].append(name)
        return f'<span class="unknown" data-tag="{esc(name)}">{self.children(el)}</span>'

    def section(self, el) -> str:
        name = local(el)
        self.depth += 1
        lab = self.label_of(el)
        title = el.find("title")
        level = min(self.depth + 1, 6)
        tid = f"{el.get('id')}-title" if el.get("id") else ""
        ttext = "".join(title.itertext()).strip() if title is not None else ("Acknowledgments" if name == "ack" else "")
        head = ""
        if title is not None or name == "ack":
            inner = self.children(title) if title is not None else "Acknowledgments"
            head = (f'<h{level} class="sec-title"{f" id={chr(34)}{esc(tid)}{chr(34)}" if tid else ""}>'
                    f'{f"<span class={chr(34)}label{chr(34)}>{esc(lab)}</span> " if lab else ""}{inner}</h{level}>')
            if el.get("id"):
                self.nav.append({"id": el.get("id"), "kind": "sec", "label": lab, "title": ttext, "level": self.depth})
        body = self.children(el, skip=("label", "title"))
        self.depth -= 1
        return f'<section class="{name}"{self.attrs(el)}>{head}{body}</section>'

    def figure(self, el) -> str:
        lab = self.label_of(el)
        cap = el.find("caption")
        imgs = self.graphics_in(el, lab)
        other = "".join(self.node(k) + esc(k.tail) for k in el if isinstance(k.tag, str)
                        and local(k) not in ("label", "caption", "graphic", "alternatives"))
        capt = self.children(cap) if cap is not None else ""
        if el.get("id"):
            self.nav.append({"id": el.get("id"), "kind": "fig", "label": lab,
                             "title": " ".join("".join(cap.itertext()).split())[:80] if cap is not None else "", "level": 0})
        return (f'<figure class="fig"{self.attrs(el)}>{imgs}{other}<figcaption><span class="label">{esc(lab)}</span> '
                f'{capt}</figcaption></figure>')

    def fig_group(self, el) -> str:
        """Sub-figures side by side under one numbered caption."""
        lab = self.label_of(el)
        cap = el.find("caption")
        capt = self.children(cap) if cap is not None else ""
        panels = ""
        for f in (x for x in el if isinstance(x.tag, str) and local(x) == "fig"):
            sub = self.label_of(f)
            scap = f.find("caption")
            lab_html = f'<span class="label">{esc(sub)}</span> ' if sub else ""
            panels += (f'<figure class="subfig"{self.attrs(f)}>{self.graphics_in(f, sub)}<figcaption>'
                       f'{lab_html}{self.children(scap) if scap is not None else ""}</figcaption></figure>')
        if el.get("id"):
            self.nav.append({"id": el.get("id"), "kind": "fig", "label": lab,
                             "title": " ".join("".join(cap.itertext()).split())[:80] if cap is not None else "", "level": 0})
        return (f'<figure class="fig fig-group"{self.attrs(el)}><div class="panels">{panels}</div>'
                f'<figcaption><span class="label">{esc(lab)}</span> {capt}</figcaption></figure>')

    def table_group(self, el) -> str:
        """Sub-tables under one numbered caption: the group is the numbered table, its panels are not entries of their own."""
        lab = self.label_of(el)
        cap = el.find("caption")
        capt = self.children(cap) if cap is not None else ""
        panels = "".join(self.table_wrap(x, nav=False) for x in el if isinstance(x.tag, str) and local(x) == "table-wrap")
        if el.get("id"):
            self.nav.append({"id": el.get("id"), "kind": "table", "label": lab,
                             "title": " ".join("".join(cap.itertext()).split())[:80] if cap is not None else "", "level": 0})
        return (f'<div class="table-wrap table-group"{self.attrs(el)}><div class="tcap"><span class="label">{esc(lab)}</span> {capt}</div>'
                f'<div class="tpanels">{panels}</div></div>')

    def table_wrap(self, el, nav: bool = True) -> str:
        lab = self.label_of(el)
        cap = el.find("caption")
        capt = self.children(cap) if cap is not None else ""
        rest = ""
        for k in el:
            if not isinstance(k.tag, str) or local(k) in ("label", "caption"):
                continue
            if local(k) == "alternatives":
                tables = [t for t in k if local(t) == "table"]
                rest += self.node(tables[0]) if tables else self.graphics_in(k.getparent(), lab)
            elif local(k) == "graphic":
                rest += self.graphic(k, lab)
            else:
                rest += self.node(k)
        if el.get("id") and nav:
            self.nav.append({"id": el.get("id"), "kind": "table", "label": lab,
                             "title": " ".join("".join(cap.itertext()).split())[:80] if cap is not None else "", "level": 0})
        return (f'<div class="table-wrap"{self.attrs(el)}><div class="tcap"><span class="label">{esc(lab)}</span> {capt}</div>'
                f'<div class="tscroll">{rest}</div></div>')

    def _alloc_html_id(self, el, base: str = "ljfunding") -> str:
        if not hasattr(self, "_html_ids"):
            root = el.getroottree().getroot()
            self._html_ids = {e.get("id") for e in root.iter() if isinstance(e.tag, str) and e.get("id")}
        cand, n = base, 1
        while cand in self._html_ids:
            cand = f"{base}-{n}"
            n += 1
        self._html_ids.add(cand)
        return cand

    @staticmethod
    def _funding_source_text(source) -> str:
        """Funder name; institution-wrap/institution is read through, institution-id is not shown."""
        wrap = source.find("institution-wrap")
        if wrap is not None:
            inst = wrap.find("institution")
            if inst is not None:
                return " ".join("".join(inst.itertext()).split())
            parts = []
            for k in wrap:
                if isinstance(k.tag, str) and local(k) != "institution-id":
                    parts.append(" ".join("".join(k.itertext()).split()))
            return " ".join(p for p in parts if p)
        return " ".join("".join(source.itertext()).split())

    def award_group(self, el) -> str:
        source = el.find("funding-source")
        funder = self._funding_source_text(source) if source is not None else ""
        ids = [" ".join("".join(a.itertext()).split()) for a in el.findall("award-id")]
        ids = [i for i in ids if i]
        recips = [" ".join("".join(r.itertext()).split()) for r in el.findall("principal-award-recipient")]
        recips = [r for r in recips if r]
        bits = []
        if funder:
            bits.append(esc(funder))
        if ids:
            bits.append("Award " + ", ".join(esc(i) for i in ids))
        if recips:
            bits.append(esc(", ".join(recips)))
        skip = {"funding-source", "award-id", "principal-award-recipient"}
        extra = "".join(self.node(k) for k in el if isinstance(k.tag, str) and local(k) not in skip)
        body = ". ".join(bits) + extra
        return f'<li class="award"{self.attrs(el)}>{body}</li>'

    def funding_statement(self, el) -> str:
        return f'<p class="funding-statement"{self.attrs(el) if el.get("id") else ""}>{self.children(el)}</p>'

    def funding_group(self, el) -> str:
        fid = self._alloc_html_id(el, "ljfunding")
        items = "".join(self.award_group(k) for k in el if isinstance(k.tag, str) and local(k) == "award-group")
        stmts = "".join(self.funding_statement(k) for k in el if isinstance(k.tag, str) and local(k) == "funding-statement")
        extra = "".join(self.node(k) for k in el if isinstance(k.tag, str) and local(k) not in ("award-group", "funding-statement"))
        inner = (f'<ul class="awards">{items}</ul>' if items else "") + stmts + extra
        return f'<section class="funding" id="{esc(fid)}" data-kind="funding-group"><h2>Funding</h2>{inner}</section>'

    def front_meta(self, am) -> str:
        out = ""
        meta = [f'{esc(i.get("pub-id-type") or "id")}: {esc("".join(i.itertext()).strip())}' for i in am.findall("article-id")]
        meta += [esc(" ".join("".join(x.itertext()).split())) for x in am.findall("article-categories/subj-group/subject")]
        if meta:
            out += f'<p class="meta">{" · ".join(meta)}</p>'
        tg = am.find("title-group")
        if tg is not None:
            t = tg.find("article-title")
            if t is not None:
                out += f'<h1 class="article-title">{self.children(t)}</h1>'
            for st in tg.findall("subtitle"):
                out += f'<p class="subtitle">{self.children(st)}</p>'
            for fg in tg.findall("fn-group"):
                out += f'<div class="title-fn-group"{self.attrs(fg)}>{self.children(fg)}</div>'
        for cg in am.findall("contrib-group"):
            names = []
            for c in cg.findall("contrib"):
                nm = c.find(".//name")
                if nm is not None:
                    n = " ".join(x for x in ["".join(nm.findtext("given-names") or ""), nm.findtext("surname") or ""] if x)
                else:
                    sn = c.find(".//string-name")
                    n = "".join(sn.itertext()) if sn is not None else "".join(c.itertext()).strip()
                marks = "".join(self.node(x) for x in c.findall("xref"))
                mails = "".join(f' <span class="email">{esc("".join(m.itertext()))}</span>' for m in c.findall("email"))
                names.append(f'<span class="contrib">{esc(n)}<sup>{marks}</sup>{mails}</span>')
            out += f'<p class="contribs">{", ".join(names)}</p>'
            for aff in cg.findall("aff"):
                out += f'<p class="aff"{self.attrs(aff)}>{self.children(aff)}</p>'
        for aff in am.findall("aff"):
            out += f'<p class="aff"{self.attrs(aff)}>{self.children(aff)}</p>'
        an = am.find("author-notes")
        if an is not None:
            out += f'<div class="author-notes"{self.attrs(an)}>{self.children(an)}</div>'
        for av in am.findall("article-version"):  # e.g. "preprint": the status of this version
            kind = av.get("article-version-type") or ""
            out += (f'<p class="meta article-version" data-kind="article-version">Version{f" ({esc(kind)})" if kind else ""}: '
                    f'{esc(" ".join("".join(av.itertext()).split()))}</p>')
        for d in am.findall("pub-date"):
            out += f'<p class="date">pub-date ({esc(d.get("date-type") or d.get("pub-type") or "")}): {esc(" ".join("".join(d.itertext()).split()))}</p>'
        for ph in am.findall("pub-history"):
            for ev in ph.iter("event"):
                out += f'<p class="date">{esc(" ".join("".join(ev.itertext()).split()))}</p>'
        hist = am.find("history")
        if hist is not None:
            for d in hist.findall("date"):
                out += f'<p class="date">{esc(d.get("date-type") or "")}: {esc(" ".join("".join(d.itertext()).split()))}</p>'
        perm = am.find("permissions")
        if perm is not None:
            out += f'<div class="permissions">{self.children(perm)}</div>'
        for ab in am.findall("abstract") + am.findall("trans-abstract"):
            out += f'<section class="abstract"{self.attrs(ab)}><h2>Abstract</h2>{self.children(ab, skip=("title",))}</section>'
        for kg in am.findall("kwd-group"):
            title = kg.find("title")
            head = " ".join("".join(title.itertext()).split()) if title is not None else "Keywords"
            kws = [" ".join("".join(k.itertext()).split()) for k in kg.findall("kwd")]
            out += f'<p class="kwd"><b>{esc(head)}:</b> {esc("; ".join(kws))}</p>'
        for ra in am.findall("related-article"):
            href = ra.get(f"{{{XLINK}}}href") or ra.get("href") or ""
            inner = self.children(ra) or esc(" ".join("".join(ra.itertext()).split()) or href)
            safe = safe_href(href)
            body = f'<a class="ext" href="{esc(safe)}" rel="noreferrer" target="_blank">{inner}</a>' if safe else inner
            out += f'<p class="related-article"{self.attrs(ra)}>{body}</p>'
        for fg in am.findall("funding-group"):
            out += self.funding_group(fg)
        known = {"title-group", "contrib-group", "aff", "author-notes", "pub-date", "pub-history", "history",
                 "permissions", "abstract", "trans-abstract", "kwd-group", "funding-group", "article-id",
                 "article-categories", "self-uri", "counts", "custom-meta-group", "elocation-id", "volume",
                 "issue", "fpage", "lpage", "related-article", "related-object", "article-version"}
        for k in am:
            if isinstance(k.tag, str) and local(k) not in known:
                out += self.node(k)
        return f'<header class="front">{out}</header>'


def _collapse_blank_outside_pre(text: str) -> str:
    """Drop extra blank lines in HTML, but keep them inside <pre>."""
    parts = re.split(r"(<pre\b[^>]*>.*?</pre>)", text, flags=re.I | re.S)
    return "".join(p if p[:4].lower() == "<pre" else re.sub(r"\n\s*\n", "\n", p) for p in parts)


def render(root, image_map: dict) -> RenderResult:
    r = Renderer(image_map)
    body = _collapse_blank_outside_pre(r.node(root))
    return RenderResult(html=f'<article id="jats">{body}</article>', nav=r.nav, blocks=r.blocks)
