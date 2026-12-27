#!/usr/bin/env python3
"""Show our JATS beside the arXiv PDF, offline, in one page.

The article is drawn by our own renderer (src/jats_html.py) straight from the
XML: formulas from our MathML (typeset by MathJax 3, vendored), figures,
tables, references. The arXiv PDF is drawn by pdf.js (vendored) on the right.
The top bar shows fidelity / schema / PMC / cost; "Review" overlays mark what
needs a human look.

Everything works from file:// with no network: data comes in as <script>
files (no fetch, no module loads from disk, no web fonts). pdf.js 6 is ESM only and
Chrome refuses module loads from file://, so its two module files are shipped as
text in classic scripts (assets/vendor/pdfjs-*.js) and started from blob:/data: URLs.

The article is also re-typeset from the XML with pandoc + LuaLaTeX inside Docker
(18_preview/article.pdf, the "pandoc PDF" button), a cold-reader test of the JATS.
This is the default, in the pipeline's `preview` stage too. A LaTeX error prints a
`warning:` line, the HTML preview is still written without the button, and the
exit code stays 0. If Docker is down, the stage stops (exit 5) and writes
docker_pending.json; it does not compile on the host.
--no-pdf skips it. --pdf is accepted for old command lines and does nothing.

Output: data/output/<paper_id>/18_preview/index.html (+ assets/),
        data/19_overview/index.html (the overview page, scripts/overview.py)
"""

from __future__ import annotations

import argparse
import base64
import copy
import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lxml import etree  # noqa: E402

from src import preview_data  # noqa: E402
from src.common import (
    STAGE_DIRS,
    INPUT_DIR,
    OVERVIEW_DIR,
    VENDOR_DIR,
    need,
    pandoc_bin,
    paper_dir,
    rel,
    stage_dir,
    write_text,
)
from src.jats_html import render  # noqa: E402
from src.preview_assets import CSS, JS, SEARCH_CORE_JS  # noqa: E402
from src.pdf_packages import SourcePackages, isolate, source_packages  # noqa: E402
from src.pdf_prepare import collect_sidecar, prepared_for_pdf, ref_label_mode, write_sidecar  # noqa: E402
from src.pdf_text import build_index, read_words  # noqa: E402
from src.tex_docker import DOCKER_EXIT, DockerRequired, engines_for, run_command  # noqa: E402
from src.texutil import unwrap_tex  # noqa: E402

MML = "http://www.w3.org/1998/Math/MathML"
XLINK = "http://www.w3.org/1999/xlink"
VENDOR_FILES = {"mml-svg.js": "mathjax-3.2.2/mml-svg.js", "pdf.min.mjs": "pdfjs-6.5.438/pdf.min.mjs",
                "pdf.worker.min.mjs": "pdfjs-6.5.438/pdf.worker.min.mjs"}
# ES modules shipped as text in a classic script: vendor name -> (assets/vendor file, window global)
MODULE_TEXT = {"pdf.min.mjs": ("pdfjs-lib.js", "PDFJS_LIB_SRC"),
               "pdf.worker.min.mjs": ("pdfjs-worker.js", "PDFJS_WORKER_SRC")}


def e(text) -> str:
    return html.escape(str(text), quote=True)


def local(el) -> str:
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


# amsmath environments that number their rows: \\tag is only allowed inside them
NUMBERED_ENV_RE = re.compile(r"\s*\\begin\{(equation|align|gather|multline|flalign|alignat)(\*?)\}(.*)\\end\{\1\2\}\s*", re.S)


def with_tag(tex: str, number: str) -> str:
    """The formula's TeX with its printed number as \\tag, for pandoc's PDF only.

    \\tag after \\end{align} is an amsmath error ("\\tag not allowed here", 1409.0473v7):
    a numbered environment becomes its starred form with \\tag before \\end, on the
    last row (the JATS label is one number for the whole formula). Plain math keeps
    \\tag at the end; pandoc wraps it in \\[ \\]."""
    m = NUMBERED_ENV_RE.fullmatch(tex)
    if not m:
        return f"{tex} \\tag{{{number}}}"
    env, inner = m.group(1), m.group(3)
    if f"\\end{{{env}" in inner:  # two environments side by side: keep the old form
        return f"{tex} \\tag{{{number}}}"
    return f"\\begin{{{env}*}}{inner.rstrip()} \\tag{{{number}}}\\end{{{env}*}}"


def prepared(root, keep: str, image_prefix: str):
    """A copy for one renderer: keep only 'mathml' or 'tex' in formula alternatives,
    the web image only, and image paths that resolve from the output folder."""
    doc = copy.deepcopy(root)
    # renderers get the formula's own TeX, not PMC's complete-document wrapper
    for tm in doc.iter("tex-math"):
        tex = unwrap_tex("".join(tm.itertext()))
        for k in list(tm):
            tm.remove(k)
        tm.text = tex
    for alt in list(doc.iter("alternatives")):
        kids = [k for k in alt if isinstance(k.tag, str)]
        has_mml = any(etree.QName(k).namespace == MML for k in kids)
        has_tex = any(local(k) == "tex-math" for k in kids)
        if has_mml and has_tex:
            for k in kids:
                is_mml = etree.QName(k).namespace == MML
                if (keep == "mathml" and not is_mml) or (keep == "tex" and is_mml):
                    alt.remove(k)
        graphics = [k for k in kids if local(k) == "graphic"]
        if len(graphics) > 1:
            for g in graphics:
                if g.get("specific-use") == "original":
                    alt.remove(g)
    # both renderers show sec/label oddly (NLM's after the heading, pandoc not at
    # all): for display only, the number goes in front of the title
    for sec in list(doc.iter("sec")) + list(doc.iter("app")):
        lab = sec.find("label")
        title = sec.find("title")
        if lab is not None and title is not None and lab.text:
            title.text = f"{lab.text} {title.text or ''}"
            sec.remove(lab)
    if keep == "tex":
        # a blank line inside math is a TeX \par error ("Paragraph ended before \align*
        # was complete", 1406.2661v1); the source's blank lines stay in the XML, not here
        for tm in doc.iter("tex-math"):
            if tm.text and "\n" in tm.text:
                tm.text = re.sub(r"\n[ \t]*(?=\n)", "", tm.text)
        # pandoc's JATS reader ignores <label>: for this rendering only, put equation
        # numbers into the TeX (\tag)
        for f in doc.iter("disp-formula"):
            lab = f.find("label")
            tm = f.find(".//tex-math")
            if lab is not None and tm is not None and lab.text:
                tm.text = with_tag(tm.text or "", lab.text.strip().strip("()"))
                f.remove(lab)
    for g in list(doc.iter("graphic")) + list(doc.iter("inline-graphic")):
        href = g.get(f"{{{XLINK}}}href")
        if href and not re.match(r"[a-z]+://", href):
            g.set(f"{{{XLINK}}}href", f"{image_prefix}{href}")
    return doc


HEADER_INCLUDES = (
    r"\usepackage{bm}"
    r"\usepackage{caption}"
    # list=no: the PDF has no list of tables/figures, and the caption package otherwise copies every
    # caption into a list entry (a moving argument) where an internal \hyperlink breaks the build
    # ("Argument of \caption@listentry@ has an extra }", 2106.09685v2 table captions with a link)
    r"\captionsetup{labelformat=empty,font=small,"
    r"justification=raggedright,singlelinecheck=false,list=no}"
    r"\usepackage{graphicx}"
    r"\setkeys{Gin}{keepaspectratio}"
    r"\providecommand{\pandocbounded}[1]{#1}"
    r"\AtBeginDocument{\renewcommand{\pandocbounded}[1]{#1}}"
    r"\usepackage{float}"
    r"\floatplacement{figure}{htbp}"
    r"\floatplacement{table}{htbp}"
    r"\usepackage{placeins}"
    r"\usepackage{needspace}"
    # figures are boxed (\ljfigbox, filled by pdf_filter.lua) and placed whole: on this page when image +
    # caption fit in the space left, otherwise on the next page; a box taller than the text block is scaled
    # to fit one page. Never a float, so it can neither run past the page end nor be split.
    r"\newsavebox{\ljfigbox}"
    r"\newcommand{\ljfitbox}{\par\Needspace*{\dimexpr\ht\ljfigbox+\dp\ljfigbox+2\baselineskip\relax}"
    r"\medskip\noindent\hfill"
    r"\ifdim\dimexpr\ht\ljfigbox+\dp\ljfigbox\relax>0.9\textheight"
    r"\resizebox{!}{0.9\textheight}{\usebox{\ljfigbox}}\else\usebox{\ljfigbox}\fi"
    r"\hfill\null\par\medskip}"
    r"\makeatletter"
    r"\providecommand{\ljdest}[1]{\hypertarget{#1}{\relax}}"
    r"\AtBeginDocument{\@ifundefined{Hy@raisedlink}{}{"
    r"\renewcommand{\ljdest}[1]{\Hy@raisedlink{\hypertarget{#1}{}}}}}"
    r"\makeatother"
)


def pandoc_pdf(root, out_dir: Path, files_dir: Path) -> Path | None:
    """article.pdf, compiled in an empty scratch folder: the container never sees the preview
    folder (its JS runs in the reader's browser), and only the PDF is copied back."""
    with tempfile.TemporaryDirectory(prefix="jats-preview-") as tmp:
        return _pandoc_pdf(root, out_dir, files_dir, Path(tmp))


def _pandoc_pdf(root, out_dir: Path, files_dir: Path, work: Path) -> Path | None:
    flat_path = files_dir.parent / "main_flat.tex"
    flat = flat_path.read_text(encoding="utf-8", errors="replace") if flat_path.is_file() else ""
    engines = engines_for(flat, "preview")
    engine = engines[0]
    meta = collect_sidecar(root, files_dir, flat)
    meta["resource_path"] = "/files"
    write_sidecar(out_dir / "for_pandoc.meta.json", meta)
    doc = prepared(root, "tex", "")
    doc = prepared_for_pdf(doc, ref_label_mode(out_dir.parent / STAGE_DIRS["references"] / "references.json"))
    write_text(out_dir / "for_pandoc.xml", etree.tostring(doc, encoding="unicode"))
    # the container gets copies; out_dir keeps the originals for a human to read
    src, sidecar_path = work / "for_pandoc.xml", work / "for_pandoc.meta.json"
    shutil.copy2(out_dir / "for_pandoc.xml", src)
    shutil.copy2(out_dir / "for_pandoc.meta.json", sidecar_path)
    built = work / "article.pdf"
    out = out_dir / "article.pdf"
    lua = SCRIPT_DIR / "src" / "pdf_filter.lua"
    # packages the paper itself loads (stmaryrd for \llbracket, mathrsfs, ...), minus those that
    # clash with the pandoc template (src/pdf_packages.py). A package that breaks the build is
    # isolated and dropped alone; the rest stay (src/pdf_packages.isolate).
    pkgs = source_packages(flat)

    def command(extra_header: str, fonts: bool) -> list[str]:
        headers = HEADER_INCLUDES + extra_header + r"\graphicspath{{/files/}}"
        cmd = ["pandoc", "-f", "jats", str(src), "-o", str(built), f"--pdf-engine={engine}",
               "--resource-path=/files",
               "--lua-filter", str(lua),
               "-M", f"sidecar={sidecar_path.resolve()}",
               "-V", "geometry:margin=2.2cm", "-V", "colorlinks=true",
               "-V", "header-includes=" + headers]
        if fonts:
            cmd += ["-V", "mainfont=STIX Two Text", "-V", "mathfont=STIX Two Math"]
        return cmd

    run = None
    mounts = [(files_dir.resolve(), "/files"), (lua, "/filters/pdf_filter.lua")]

    def build(extra_header: str, fonts: bool = True) -> tuple[bool, str]:
        nonlocal run
        # a leftover PDF of an earlier build must not pass for this one
        built.unlink(missing_ok=True)
        out.unlink(missing_ok=True)
        run = run_command(
            command(extra_header, fonts), cwd=work, timeout=900,
            env={"LATEX_JATS_SIDECAR": "/work/for_pandoc.meta.json"},
            extra_mounts=mounts, pending_dir=out_dir, stage="preview",
        )
        ok = run.returncode == 0 and built.is_file() and not built.is_symlink()
        if ok:
            shutil.copyfile(built, out)
        return ok, run.stderr or ""

    def with_packages(pkg_list, fonts: bool = True) -> tuple[bool, str]:
        return build(SourcePackages(list(pkg_list), []).header(), fonts=fonts)

    def record(iso, requested) -> None:
        note = {"requested": [list(p) for p in requested], "loaded": [list(p) for p in iso.loaded],
                "dropped": [{"package": n, "why": w} for n, w in iso.dropped],
                "filtered_out": [{"package": n, "why": w} for n, w in pkgs.skipped],
                "outcome": iso.outcome, "builds": iso.builds}
        (out_dir / "pdf_packages.json").write_text(json.dumps(note, indent=2, ensure_ascii=False) + "\n",
                                                   encoding="utf-8")

    iso = None
    try:
        baseline_failed = False
        if pkgs.loaded:
            print(f"  PDF packages from the paper source: {', '.join(pkgs.names())}")
            iso = isolate(pkgs.loaded, lambda pkg_list: with_packages(pkg_list, True))
            record(iso, pkgs.loaded)
            if iso.ok:
                if iso.dropped:
                    print("  note: PDF built without " + ", ".join(n for n, _ in iso.dropped)
                          + " (the build failed with it; see 18_preview/pdf_packages.json)")
                return out
            if iso.baseline_failed:
                # STIX Two (or the template) is what failed, not the paper's packages
                iso = isolate(pkgs.loaded, lambda pkg_list: with_packages(pkg_list, False))
                record(iso, pkgs.loaded)
                if iso.ok:
                    print("  note: PDF built with the paper's packages, without STIX Two fonts")
                    return out
            print(f"  note: {iso.outcome}; building without the paper's packages")
            baseline_failed = iso.baseline_failed
        last = []
        for engine in engines:  # command() reads `engine`: XeLaTeX is the last resort after LuaLaTeX
            for fonts in ((True, False) if not baseline_failed else (False,)):
                ok, log = build("", fonts)
                if ok:
                    if engine != engines[0]:
                        print(f"  note: PDF built with {engine} ({engines[0]} failed)")
                    return out
                last = log.strip().splitlines()[-3:]
    except subprocess.TimeoutExpired:
        print("  warning: PDF rendering timed out; article.pdf not built")
        return None
    print(f"  warning: pandoc could not render a PDF: {' | '.join(last)}")
    if run is not None:
        err = run.stderr or ""
        if iso is not None:
            err += ("\n--- paper packages tried for the PDF: "
                    + (", ".join(n for n, _ in pkgs.loaded) or "none")
                    + "\n" + "".join(f"--- dropped {n}: {w}\n" for n, w in iso.dropped)
                    + f"--- {iso.outcome}\n")
        (out_dir / "pandoc_pdf_error.txt").write_text(err, encoding="utf-8")
    return None


def build_pdf(root, out_dir: Path, files_dir: Path) -> Path | None:
    """article.pdf for the preview, or None with a `warning:` line.

    DockerRequired is not swallowed: the HTML preview does not depend on the PDF,
    but the stage must stop rather than compile on the host. Other errors (a LaTeX
    failure, missing pandoc inside the image) stay warnings. SystemExit is caught
    too for older call sites that used host pandoc_bin()."""
    try:
        pdf = pandoc_pdf(root, out_dir, files_dir)
    except DockerRequired:
        raise
    except (Exception, SystemExit) as ex:  # noqa: BLE001
        reason = ex.code if isinstance(ex, SystemExit) else f"{type(ex).__name__}: {ex}"
        print(f"  warning: article.pdf not built ({str(reason).strip()})")
        pdf = None
    if pdf is None:
        stale = out_dir / "article.pdf"
        if stale.exists():
            stale.unlink()  # no half-written PDF behind a missing button
    return pdf


def js_value(obj) -> str:
    return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")


def image_map(pid: str, root, img_dir: Path) -> dict:
    """XML href -> assets/img/<flat name>. Display only: a .pdf figure shown via the PNG
    the sources stage already converted (01_sources/sources.json converted_figures)."""
    files = stage_dir(pid, "sources", create=False) / "files"
    info = preview_data._load(stage_dir(pid, "sources", create=False) / "sources.json") or {}
    converted = info.get("converted_figures") or {}
    out = {}
    for g in list(root.iter("graphic")) + list(root.iter("inline-graphic")):
        href = g.get(f"{{{XLINK}}}href")
        if not href or href in out or re.match(r"[a-z]+://", href):
            continue
        key = href[2:] if href.startswith("./") else href
        key = converted.get(key, key)
        src = files / key
        if not src.is_file() or ".." in Path(key).parts:
            continue
        flat = key.replace("/", "__")
        shutil.copy2(src, img_dir / flat)
        out[href] = f"assets/img/{flat}"
    return out


def overview_href(pid: str) -> str:
    """data/19_overview/index.html, relative to this paper's preview folder."""
    return Path(os.path.relpath(OVERVIEW_DIR / "index.html", stage_dir(pid, "preview", create=False))).as_posix()


def page(pid: str, body: str, has_pandoc: bool) -> str:
    extra = ' <a class="lnk" href="article.pdf" target="_blank">pandoc PDF</a>' if has_pandoc else ""
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Preview {e(pid)}</title><link rel="stylesheet" href="assets/preview.css"></head>
<body>
<div id="bar"><button id="navbtn" title="show/hide contents">☰</button><span class="pid">{e(pid)}</span><span id="badges"></span>
<button id="ovbtn" title="red marks on what needs a human look">Review overlays: off</button>
<span id="findbar"><input id="q" type="search" placeholder="Find in article and PDF" autocomplete="off" spellcheck="false">
<span id="fcount" aria-live="polite" hidden>0 / 0</span>
<button type="button" id="fprev" title="Previous (Shift+Enter)" aria-label="Previous match" disabled>▲</button>
<button type="button" id="fnext" title="Next (Enter)" aria-label="Next match" disabled>▼</button>
<span id="fwhere" hidden></span></span>{extra}
<a class="lnk" href="../{e(pid)}.xml" target="_blank">XML</a> <a class="lnk" href="{e(overview_href(pid))}">all papers</a></div>
<div id="main"><nav id="nav"></nav>
<div id="left"><details id="review" open><summary>Review</summary></details>
{body}</div>
<div id="right"><div id="pdfbar">arXiv PDF · page <input id="pno" type="number" min="1" value="1"> <span id="pcount"></span>
<button id="zout">−</button><button id="zin">+</button></div><div id="pdf"></div></div></div>
<script src="assets/pdf-data.js"></script>
<script src="assets/pdf-text.js"></script>
<script src="assets/search-core.js"></script>
<script src="assets/data.js"></script>
<script>window.MathJax={{loader:{{load:[]}},options:{{enableMenu:false}},svg:{{fontCache:"global"}},startup:{{typeset:true}}}};</script>
<script src="assets/vendor/mml-svg.js"></script>
<script src="assets/vendor/pdfjs-lib.js"></script>
<script src="assets/vendor/pdfjs-worker.js"></script>
<script src="assets/preview.js"></script>
</body></html>
"""


def write_index() -> Path:
    """data/19_overview/index.html, the one overview page (scripts/overview.py)."""
    from overview import write_overview  # noqa: PLC0415
    return write_overview()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    parser.add_argument("--pdf", action="store_true",
                        help="accepted for old command lines; the pandoc + LuaLaTeX PDF (article.pdf) is built by default")
    parser.add_argument("--no-pdf", action="store_true", help="do not re-typeset the XML with pandoc + LuaLaTeX (no article.pdf)")
    parser.add_argument("--index-only", action="store_true", help="only rebuild data/19_overview/index.html")
    args = parser.parse_args()
    pid = args.paper_id
    if args.index_only:
        print(f"OK: {rel(write_index())}")
        return 0
    pdir = paper_dir(pid)
    final = pdir / f"{pid}.xml"
    if not final.exists():
        final = need(stage_dir(pid, "assemble", create=False) / f"{pid}.xml", "assemble")
    vendor = {name: VENDOR_DIR / path for name, path in VENDOR_FILES.items()}
    if not all(p.is_file() for p in vendor.values()):
        print("FAILED: MathJax/pdf.js missing in vendor/; run python3 -B scripts/setup.py")
        return 1
    root = etree.parse(str(final), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot()

    out_dir = stage_dir(pid, "preview", create=False)
    if out_dir.exists():
        shutil.rmtree(out_dir)
    assets = out_dir / "assets"
    (assets / "img").mkdir(parents=True)
    (assets / "vendor").mkdir()

    images = image_map(pid, root, assets / "img")
    if not any((assets / "img").iterdir()):
        (assets / "img").rmdir()  # no empty folders (Dropbox rejects them)
    result = render(root, images)
    status = preview_data.status(pid)
    review = preview_data.review(pid, root, result.blocks)

    pdf_in = INPUT_DIR / f"{pid}.pdf"
    leftover = out_dir / "anchors.json"
    if leftover.exists():
        leftover.unlink()
    if not pdf_in.exists():
        print(f"  note: no {rel(pdf_in)}; the PDF pane will say so")

    for name, src in vendor.items():
        if name in MODULE_TEXT:
            dest, var = MODULE_TEXT[name]
            write_text(assets / "vendor" / dest, f"window.{var}={json.dumps(src.read_text(encoding='utf-8'))};\n")
        else:
            shutil.copy2(src, assets / "vendor" / name)
    if pdf_in.exists():
        write_text(assets / "pdf-data.js", 'window.PDF_B64="' + base64.b64encode(pdf_in.read_bytes()).decode("ascii") + '";\n')
    else:
        write_text(assets / "pdf-data.js", "window.PDF_B64=null;\n")
    pdf_idx = {"pages": []}
    if pdf_in.exists() and shutil.which("pdftotext"):
        try:
            pdf_idx = build_index(read_words(pdf_in))
        except (OSError, subprocess.SubprocessError, etree.XMLSyntaxError, ValueError) as ex:
            print(f"  note: PDF text index not built ({ex})")
            pdf_idx = {"pages": []}
    elif pdf_in.exists():
        print("  note: pdftotext missing; PDF text not available")
    write_text(assets / "pdf-text.js", "window.PDF_TEXT=" + js_value(pdf_idx) + ";\n")
    if pdf_idx.get("pages"):
        print(f"  PDF text index: {len(pdf_idx['pages'])} pages, {(assets / 'pdf-text.js').stat().st_size} bytes")
    data = {"pid": pid, "status": status, "review": review, "nav": result.nav}
    write_text(assets / "data.js", "window.PREVIEW_DATA=" + js_value(data) + ";\n")
    write_text(assets / "preview.css", CSS)
    write_text(assets / "preview.js", JS)
    write_text(assets / "search-core.js", SEARCH_CORE_JS)

    has_pandoc = False
    docker_failed = None
    if not args.no_pdf:
        files_dir = stage_dir(pid, "sources", create=False) / "files"
        try:
            pdf = build_pdf(root, out_dir, files_dir)
        except DockerRequired as err:
            docker_failed = err
            pdf = None
        if pdf:
            has_pandoc = True
            print(f"  PDF re-typeset from the JATS by pandoc -> {rel(pdf)}")
    write_text(out_dir / "index.html", page(pid, result.html, has_pandoc))

    legacy = pdir / "preview.html"
    if legacy.exists():
        legacy.unlink()
    s = review["summary"]
    print(f"  {len(re.findall(r'<math', result.html))} formulas, {len(result.nav)} nav entries, "
          f"review: {s['red']} red / {s['info']} info")
    print(f"  all papers: {rel(write_index())}")
    if docker_failed is not None:
        print(f"FAILED: {docker_failed}")
        return DOCKER_EXIT
    print(f"OK: open {rel(out_dir / 'index.html')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
