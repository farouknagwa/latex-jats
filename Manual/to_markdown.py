#!/usr/bin/env python3
"""Turn Manual/MANUAL.html into GitHub-readable Markdown under docs/.

GitHub shows an .html file as source, not as a page, so the manual is also published as plain Markdown:
one file per chapter, and one file per stage for the Stage reference chapter. The HTML stays the master (it has the
search, the theme and the pictures of its own); docs/ is generated from it and must not be edited by hand:

    python3 -B Manual/to_markdown.py          # rewrites docs/ from Manual/MANUAL.html (needs pandoc and beautifulsoup4)

Nothing is summarised: every paragraph, table, example and caption of a chapter is carried over. What changes:
the two SVG diagrams become Mermaid diagrams (GitHub draws them), the cards of the overview become a list, the
coloured pills become words, links between chapters point at the right file, and pictures point into Manual/assets/.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import sys
from pathlib import Path

from bs4 import BeautifulSoup, NavigableString, Tag

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "Manual" / "MANUAL.html"
OUT = ROOT / "docs"

PIPELINE_MERMAID = """```mermaid
flowchart LR
  s01["01 sources<br/>unpack and flatten"] --> s02["02 inventory<br/>count and source check"]
  s02 --> s03["03 latex_digest<br/>+ facts, drawings, counters, style"]
  s03 --> s04["04 structure<br/>heading roles"]
  s03 --> s05["05 front<br/>title, authors, abstract"]
  s03 --> s06["06 references<br/>tag the bibliography"]
  s04 --> s07["07 normalize<br/>tokenize LaTeX"]
  s05 --> s07
  s06 --> s07
  s07 --> s08["08 formulas<br/>MathML twins"]
  s08 --> s09["09 body<br/>pandoc AST to JATS"]
  s09 --> s10["10 links<br/>numbers and hand refs"]
  s10 --> s11["11 assemble<br/>one JATS article"]
  s11 --> s12["12 validate<br/>DTD + XSD"]
  s12 --> s13["13 fidelity<br/>prove nothing was lost"]
  s13 --> s14["14 pmc_style<br/>PMC Style Checker"]
  s14 --> s15["15 package<br/>PMC delivery zip"]
  s15 --> s16["16 status<br/>verdict"]
  s16 --> s17["17 cost<br/>price every call"]
  s17 --> s18["18 preview<br/>JATS beside the PDF"]
  s18 --> s19["19 overview<br/>all papers"]
  classDef model fill:#e9f0f8,stroke:#2c5a8c;
  classDef gate fill:#e4f2ef,stroke:#1d7467;
  classDef out fill:#e6f4ec,stroke:#1f7a4d;
  class s03,s04,s05,s06,s08,s09,s10,s12 model;
  class s02,s13,s14,s16 gate;
  class s15,s18,s19 out;
```

*Blue: a model step. Teal: a gate or verdict. Green: a deliverable. White: code only.*"""

CALL_MERMAID = """```mermaid
flowchart TB
  a1["1 payload + prompt<br/>sha256 of the payload"] --> a2["2 replay cache<br/>same step, prompt and payload"]
  a2 --> a3["3 kill switch<br/>LATEX_JATS_NO_MODEL"]
  a3 --> a4["4 priced?<br/>model + date in prices.json"]
  a4 --> a5["5 ledger: start<br/>before anything is sent"]
  a5 --> a6["6 Gemini<br/>JSON schema, thinking level"]
  a6 --> a7["7 parse<br/>pydantic model_validate_json"]
  a7 --> a8["8 check<br/>the step's own rules"]
  a8 --> a9["9 log + ledger: done<br/>00_api_call_logs, usd"]
  a9 --> a10["10 return reply<br/>to the stage"]
```"""


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")


def text_of(tag: Tag) -> str:
    return re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()


# ---------------------------------------------------------------------------------------------- split into files


def split_chapters(soup: BeautifulSoup) -> list[dict]:
    """[{file, title, nodes}]: one per chapter; the stage chapter gets one more entry per stage."""
    files: list[dict] = []
    for sec in soup.select("section.chapter"):
        h2 = sec.find("h2")
        title = re.sub(r"^\s*(\d+|[A-Z])\s*", "", text_of(h2)) if h2 else sec.get("id", "")
        number = h2.find("span", class_="num").get_text(strip=True) if h2 and h2.find("span", class_="num") else ""
        sid = sec.get("id", "")
        base = f"{int(number):02d}-{slug(title)}" if number.isdigit() else slug(title or sid)
        if sid == "ch-appendix":
            base = "appendix-papers-and-runs"
        if sid != "ch-stages":
            files.append({"file": f"{base}.md", "title": (number + " " if number else "") + title, "section": sec,
                          "kind": "chapter", "dir": ""})
            continue
        # the stage chapter: an index file plus one file per h3
        files.append({"file": f"{base}.md", "title": f"{number} {title}", "section": None, "kind": "stage-index",
                      "dir": "", "h2": h2, "stages": []})
        index = files[-1]
        current = None
        for child in list(sec.children):
            if isinstance(child, Tag) and child.name == "h3":
                hid = child.get("id", "")
                lead = re.match(r"\s*(\d+[a-z]?)\s*·", text_of(child))
                num = lead.group(1) if lead else ""
                name = hid[3:] if hid.startswith("st-") else hid
                fname = f"stages/{num + '-' if num else ''}{name}.md"
                current = {"file": fname, "title": text_of(child), "section": None, "kind": "stage", "dir": "stages",
                           "nodes": [child]}
                files.append(current)
                index["stages"].append(current)
            elif current is not None:
                current["nodes"].append(child)
            elif child is not h2:
                index.setdefault("intro", []).append(child)
    return files


# ---------------------------------------------------------------------------------------------- clean the HTML


def clean(nodes: list, soup: BeautifulSoup) -> Tag:
    """Wrap the nodes in a div and rewrite the Manual's own constructs into plain HTML pandoc understands."""
    box = soup.new_tag("div")
    for n in nodes:
        box.append(n.extract() if hasattr(n, "extract") else n)
    for t in box.select("button, script, style, .iconbtn, .copy"):
        t.decompose()
    # pills ("deterministic", "gate") become words
    for p in box.select("span.pill"):
        p.replace_with(NavigableString(" · " + p.get_text(strip=True)))
    for n in box.select("span.num"):
        n.replace_with(NavigableString(n.get_text(strip=True) + " "))
    # diagrams
    for fig in box.select("figure.diagram"):
        svg_text = text_of(fig)
        mer = PIPELINE_MERMAID if "unpack & flatten" in svg_text else CALL_MERMAID if "replay cache" in svg_text else None
        cap = fig.find("figcaption")
        new = soup.new_tag("div")
        if fig.get("id"):
            new.append(anchor(soup, fig["id"]))
        if mer:
            pre = soup.new_tag("pre")
            code = soup.new_tag("code")
            code.string = "\u0001MERMAID" + ("P" if mer is PIPELINE_MERMAID else "C") + "\u0001"
            pre.append(code)
            new.append(pre)
        if cap:
            p = soup.new_tag("p")
            for c in list(cap.children):
                p.append(c.extract())
            new.append(p)
        fig.replace_with(new)
    # screenshots
    for fig in box.select("figure.shot"):
        new = soup.new_tag("div")
        img = fig.find("img")
        if img:
            p = soup.new_tag("p")
            p.append(img.extract())
            new.append(p)
        cap = fig.find("figcaption")
        if cap:
            p = soup.new_tag("p")
            for c in list(cap.children):
                p.append(c.extract())
            new.append(p)
        fig.replace_with(new)
    # code examples: caption line, then the code block
    for fig in box.select("figure.ex"):
        new = soup.new_tag("div")
        cap = fig.find("figcaption")
        if cap:
            t = cap.find("span", class_="t")
            p_ = cap.find("span", class_="p")
            lang = cap.find("span", class_="lang")
            p = soup.new_tag("p")
            b = soup.new_tag("b")
            b.string = t.get_text(" ", strip=True) if t else text_of(cap)
            p.append(b)
            if p_:
                p.append(NavigableString(" — "))
                code = soup.new_tag("code")
                code.string = p_.get_text(" ", strip=True)
                p.append(code)
            new.append(p)
        pre = fig.find("pre")
        if pre:
            new.append(pre.extract())
        fig.replace_with(new)
    # notes -> blockquote
    for n in box.select("div.note"):
        n.name = "blockquote"
        n.attrs = {}
    # the overview cards -> a list
    for grid in box.select("div.grid"):
        ul = soup.new_tag("ul")
        for card in grid.select("div.card"):
            li = soup.new_tag("li")
            k, v = card.find(class_="k"), card.find(class_="v")
            if k:
                b = soup.new_tag("b")
                b.string = k.get_text(" ", strip=True)
                li.append(b)
                li.append(NavigableString(" — "))
            if v:
                for c in list(v.children):
                    li.append(c.extract())
            ul.append(li)
        grid.replace_with(ul)
    # glossary <dl> -> list (gfm has no definition lists)
    for dl in box.select("dl"):
        ul = soup.new_tag("ul")
        for dt in dl.find_all("dt", recursive=False):
            li = soup.new_tag("li")
            if dt.get("id"):
                li.append(anchor(soup, dt["id"]))
            b = soup.new_tag("b")
            b.string = text_of(dt)
            li.append(b)
            dd = dt.find_next_sibling("dd")
            if dd:
                li.append(NavigableString(" — "))
                for c in list(dd.children):
                    li.append(c.extract())
            ul.append(li)
        dl.replace_with(ul)
    # anchors for every element that has an id (headings included), then unwrap layout divs
    for el in box.find_all(id=True):
        if el.name in ("a", "li"):
            continue
        a = anchor(soup, el["id"])
        if el.name in ("h2", "h3", "h4", "p", "div", "figure", "table", "ol", "ul", "pre"):
            el.insert(0, a)
        else:
            el.insert_before(a)
    for d in box.select("div.tw, div.two, div.steps, div.model"):
        d.unwrap()
    return box


def anchor(soup: BeautifulSoup, ident: str) -> Tag:
    a = soup.new_tag("a")
    a["id"] = ident
    return a


# ---------------------------------------------------------------------------------------------- links and output


def render(box: Tag, rel_to_root: str, where: str, id_file: dict[str, str]) -> str:
    """Pandoc: HTML fragment -> GitHub Markdown, with the links of this file rewritten."""
    for a in box.find_all("a", href=True):
        h = a["href"]
        if h.startswith("#") and len(h) > 1:
            target = id_file.get(h[1:])
            if target is None:
                a.replace_with(NavigableString(a.get_text()))
            elif target == where:
                a["href"] = h
            else:
                a["href"] = rel(where, target) + h
        a.attrs.pop("class", None)
    for img in box.find_all("img"):
        src = img.get("src", "")
        if src.startswith("assets/"):
            img["src"] = rel_to_root + "Manual/" + src
        for k in ("width", "height", "loading"):
            img.attrs.pop(k, None)
    html = str(box)
    proc = subprocess.run(
        ["pandoc", "-f", "html-native_divs-native_spans", "-t", "gfm-smart", "--wrap=none", "--no-highlight"],
        input=html, capture_output=True, text=True, check=True)
    md = proc.stdout
    md = md.replace("\u0001MERMAIDP\u0001", "__P__").replace("\u0001MERMAIDC\u0001", "__C__")
    md = re.sub(r"(?:```\w*\n)?(?: {4})?__P__\n(?:```\n)?", lambda _m: PIPELINE_MERMAID + "\n", md)
    md = re.sub(r"(?:```\w*\n)?(?: {4})?__C__\n(?:```\n)?", lambda _m: CALL_MERMAID + "\n", md)
    md = re.sub(r"\n{3,}", "\n\n", md)
    return md.strip() + "\n"


def rel(src_file: str, dst_file: str) -> str:
    sdir = Path(src_file).parent
    return Path(__import__("os").path.relpath(dst_file, sdir or ".")).as_posix()


def main() -> int:
    if shutil.which("pandoc") is None:
        print("pandoc is needed (brew install pandoc)")
        return 1
    soup = BeautifulSoup(SRC.read_text(encoding="utf-8"), "html.parser")
    stamp = soup.select_one(".stamp")
    stamp_text = text_of(stamp) if stamp else ""
    files = split_chapters(soup)
    # pass 1: which file holds which id
    id_file: dict[str, str] = {}
    for f in files:
        if f["kind"] == "chapter":
            nodes = [f["section"]]
        elif f["kind"] == "stage-index":
            nodes = [f["h2"]] + f.get("intro", [])
        else:
            nodes = f["nodes"]
        for n in nodes:
            if isinstance(n, Tag):
                for el in ([n] if n.get("id") else []) + n.find_all(id=True):
                    id_file.setdefault(el["id"], f["file"])
    id_file["top"] = "index.md"
    # a chapter's section id ("ch-x") also lives in its own file
    # pass 2: clean + render
    if OUT.exists():
        shutil.rmtree(OUT)
    (OUT / "stages").mkdir(parents=True)
    written = []
    for f in files:
        if f["kind"] == "chapter":
            nodes = list(f["section"].children)
        elif f["kind"] == "stage-index":
            nodes = [f["h2"]] + f.get("intro", [])
            ul = soup.new_tag("ul")
            for st in f["stages"]:
                li = soup.new_tag("li")
                a = soup.new_tag("a", href="#" + (st["nodes"][0].get("id") or ""))
                a.string = st["title"]
                li.append(a)
                ul.append(li)
            nodes.append(ul)
        else:
            nodes = f["nodes"]
        sec_id = f["section"].get("id") if f["kind"] == "chapter" else None
        box = clean(nodes, soup)
        if sec_id:
            box.insert(0, anchor(soup, sec_id))
        to_root = "../" * (1 + (1 if f["dir"] else 0))
        md = render(box, to_root, f["file"], id_file)
        # headings: one level up (h2 -> #), so each file starts with its own title
        md = re.sub(r"^(#{2,5}) ", lambda m_: "#" * (len(m_.group(1)) - 1) + " ", md, flags=re.M) if f["kind"] != "stage" else \
            re.sub(r"^(#{3,6}) ", lambda m_: "#" * (len(m_.group(1)) - 2) + " ", md, flags=re.M)
        back = "../index.md" if f["dir"] else "index.md"
        head = (f"<!-- Generated from Manual/MANUAL.html by Manual/to_markdown.py. Do not edit this file: edit the "
                f"manual and run the script again. -->\n[← Documentation index]({back}) · "
                f"[Project README]({'../' * (1 + (1 if f['dir'] else 0))}README.md)\n\n")
        path = OUT / f["file"]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(head + md, encoding="utf-8")
        written.append((f["file"], f["title"], len(md)))
    # the index
    lines = ["<!-- Generated from Manual/MANUAL.html by Manual/to_markdown.py. Do not edit. -->",
             "# latex-jats documentation", "",
             "The full manual, one page per chapter and one page per pipeline stage. The same text, with the search,",
             "the theme and the pictures of its own, is `Manual/MANUAL.html` (open it in a browser: GitHub shows an HTML file as source).", "",
             f"> {stamp_text}", "", "| Page | Contents |", "|---|---|"]
    for name, title, size in written:
        lines.append(f"| [{title}]({name}) | {size // 1024} KB |")
    (OUT / "index.md").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"wrote {len(written) + 1} files under {OUT.relative_to(ROOT)}/ ({sum(w[2] for w in written) // 1024} KB)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
