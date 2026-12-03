#!/usr/bin/env python3
"""Count everything the reader of the source would see, before any conversion.

This inventory is the yardstick for `fidelity`: every count here must be found
again in the final JATS. It reads the flattened source only, with no model and
no knowledge of what later stages will do.

Output: 02_inventory/source_inventory.json
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from src.common import rel, PROJECT_ROOT, need, stage_dir, write_json  # noqa: E402
from src.latexfix import algorithms, includesvg, mhchem  # noqa: E402
from src.stymacros import apply_sty_macros, sty_macros as load_sty_macros  # noqa: E402
from src.texutil import (  # noqa: E402
    CITE_COMMANDS, HEADING_COMMANDS, collect_macros, drop_dead_code, drop_gobbled, expand_delim_macros, find_env, norm_tex, read_arg, scan_math,
    split_document, tex_words, render_logos,
)

CITE_RE = re.compile(r"\\(" + "|".join(CITE_COMMANDS) + r")\*?(?![A-Za-z])")
HEADING_RE = re.compile(r"\\(" + "|".join(HEADING_COMMANDS) + r")(\*?)(?![A-Za-z])")


def merge_spans(spans) -> list[tuple[int, int]]:
    """Sorted, overlapping or touching spans joined: deleting overlapping spans one by one
    (a \\def inside a \\newcommand's span) would cut text after them."""
    out: list[list[int]] = []
    for start, end in sorted(spans):
        if out and start <= out[-1][1]:
            out[-1][1] = max(out[-1][1], end)
        else:
            out.append([start, end])
    return [(a, b) for a, b in out]


def cite_keys(body: str) -> list[str]:
    keys = []
    for m in CITE_RE.finditer(body):
        if m.group(1) == "nocite":
            continue
        i = m.end()
        while True:
            opt, j = read_arg(body, i, optional=True)
            if opt is None:
                break
            i = j
        arg, _ = read_arg(body, i)
        if arg:
            keys += [k.strip() for k in arg.split(",") if k.strip()]
    return keys


BBL_SETUP = re.compile(r"(\\begin\s*\{thebibliography\}\s*\{[^{}]*\})(.*?)(?=\\bibitem)", re.S)


def bibitems(body: str) -> list[dict]:
    env = find_env(body, "thebibliography")
    if not env:
        return []
    content = body[env[1]:env[2]]
    items = []
    for m in re.finditer(r"\\bibitem\s*(\[[^\]]*\])?\s*\{([^}]*)\}", content):
        items.append({"key": m.group(2).strip(), "label": (m.group(1) or "")[1:-1] or None})
    return items


def drop_short_captions(body: str) -> str:
    """\\caption[short]{long}: the short text prints only in a list of figures/tables, never in the body."""
    out, pos = [], 0
    for m in re.finditer(r"\\caption\*?(?![A-Za-z])", body):
        if m.start() < pos:
            continue
        _, i = read_arg(body, m.end(), optional=True)
        out.append(body[pos:m.end()])
        pos = i
    return "".join(out) + body[pos:]


def count_captions(body: str) -> int:
    """Captions that print something (an empty \\caption{} only numbers the float)."""
    n = 0
    for m in re.finditer(r"\\caption\*?(?![A-Za-z])", body):
        _, i = read_arg(body, m.end(), optional=True)
        arg, _ = read_arg(body, i)
        if arg and re.sub(r"\\label\s*\{[^}]*\}", "", arg).strip():  # {\label{x}} alone prints nothing
            n += 1
    return n


def bbl_fallback_macros(body: str) -> dict:
    """A .bbl's own fallback definitions before the first \\bibitem (\\burlalt, \\doi, \\urlprefix); hyperref's \\url/\\href stay."""
    setup = BBL_SETUP.search(body)
    if not setup:
        return {}
    return {k: v for k, v in collect_macros(setup.group(2))[0].items() if k not in ("url", "href")}


def expand_bbl(body: str, macros: dict) -> str:
    """The entries as they print (as references.py expands them), so a URL argument is not counted as words."""
    setup = BBL_SETUP.search(body)
    if not setup or not macros:
        return body
    from src.texutil import expand_macros
    return body[:setup.end()] + expand_macros(body[setup.end():], macros)



def footnote_texts(body: str) -> list[str]:
    """The printed text of each \\footnote / \\footnotetext (whitespace-normalised)."""
    from src.texutil import read_arg, tex_text
    out = []
    for m in re.finditer(r"\\footnote(?:text)?(?![A-Za-z])\s*(?:\[[^\]]*\])?", body):
        arg, _ = read_arg(body, m.end())
        out.append(" ".join(tex_text(arg or "", keep_urls=True).split()))
    return out


def build(paper_id: str) -> dict:
    flat = need(stage_dir(paper_id, "sources", create=False) / "main_flat.tex", "sources").read_text(encoding="utf-8")
    preamble, body, _ = split_document(flat)
    bbl_macros = bbl_fallback_macros(body)
    # a \newcommand in the body ({\etalchar}[1]{$^{#1}$} in a .bbl) defines, prints nothing: normalize drops it
    for start, end in reversed(merge_spans(collect_macros(body)[2])):
        body = body[:start] + body[end:]
    # \be ... \ee, \blocka{..}: as normalize expands them; not in the references (\etalchar{+} -> $^{+}$),
    # which normalize hands to the references stage unexpanded
    tex_macros = collect_macros(flat)[0]
    files_dir = stage_dir(paper_id, "sources", create=False) / "files"
    sty_acc, _ = load_sty_macros(flat, files_dir if files_dir.is_dir() else None)
    for name in tex_macros:
        sty_acc.pop(name, None)
    gobble = {**sty_acc, **tex_macros}
    body = drop_gobbled(drop_dead_code(body), gobble)
    bib = find_env(body, "thebibliography")
    cut, bib_end = (bib[0], bib[3]) if bib else (len(body), len(body))
    delim = gobble
    head = expand_delim_macros(body[:cut], delim)
    head = apply_sty_macros(head, sty_acc)
    # an appendix after the bibliography is body text too (normalize keeps it)
    tail = expand_delim_macros(body[bib_end:], delim) if bib_end < len(body) else ""
    tail = apply_sty_macros(tail, sty_acc) if tail else tail
    # \includesvg counts as a graphic, as normalize writes it; per part, so `cut` and `bib_end` stay true
    head, tail = includesvg(head), includesvg(tail) if tail else tail
    body = head + includesvg(body[cut:bib_end]) + tail
    cut, bib_end = len(head), len(body) - len(tail)
    # formulas in the references are the references stage's (normalize drops thebibliography)
    spans = scan_math(algorithms(body[:cut]))  # algorithm steps get $...$ around conditions, as normalize writes them
    if bib_end < len(body):
        spans += scan_math(algorithms(body[bib_end:]))
    display = [s for s in spans if s.display]
    inline = [s for s in spans if not s.display]
    headings = []
    for m in HEADING_RE.finditer(body):
        _, i = read_arg(body, m.end(), optional=True)  # short title [..], if any
        arg, _ = read_arg(body, i)
        headings.append({"command": m.group(1), "starred": bool(m.group(2)), "title": (arg or "").strip()})
    # \title / \subtitle in the preamble: their formulas are tokenized by normalize too;
    # a \\footnote inside \\title is a real printed note (2610.35187: \\footnote{\\today})
    preamble_math = 0
    title_fn_texts: list[str] = []
    for m in re.finditer(r"\\(?:title|subtitle)(?![A-Za-z])", preamble):
        _, i = read_arg(preamble, m.end(), optional=True)
        arg, _ = read_arg(preamble, i)
        preamble_math += len(scan_math(arg or ""))
        title_fn_texts.extend(footnote_texts(arg or ""))
    # a .bbl's set-up lines before the first \bibitem (\providecommand, \ifx\csname urlstyle...) print nothing
    # ... but their fallback definitions (\def\burlalt#1#2{\href{#2}{#1}}, read above before the
    # definitions were dropped) decide what the entries print: expanded as references.py does
    body = expand_bbl(body, bbl_macros)
    body_words = drop_short_captions(BBL_SETUP.sub(r"\1", body))
    words = tex_words(render_logos(mhchem(body_words)))  # \ce{H2O} is printed H<sub>2</sub>O, as normalize writes it
    return {
        "paper_id": paper_id,
        "words_total": sum(words.values()),
        "words": dict(sorted(words.items())),
        "display_math": [{"tex": norm_tex(s.inner), "env": s.env, "tags": s.tags, "labels": s.labels} for s in display],
        "inline_math": [norm_tex(s.inner) for s in inline],
        "preamble_title_math": preamble_math,
        "cites": cite_keys(body),
        "bibitems": bibitems(body),
        "figures": len(re.findall(r"\\begin\s*\{(?:wrap)?figure\*?\}", body)),  # wrapfigure becomes a <fig> too
        "graphics": re.findall(r"\\includegraphics\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}", body),
        "captions": count_captions(body),
        # captions printed inside figure floats only (tables excluded), sub-figure captions included
        "figure_captions": sum(count_captions(m.group(0)) + len(re.findall(r"\\subcaptionbox\s*\{|\\subfloat\s*\[\s*[^\]\s]", m.group(0)))
                               for m in re.finditer(r"\\begin\s*\{((?:wrap)?figure\*?)\}.*?\\end\s*\{\1\}", body, re.S)),
        "subfigures": len(re.findall(r"\\begin\s*\{subfigure\}|\\subfloat(?![A-Za-z])|\\subcaptionbox(?![A-Za-z])", body)),
        "tables": len(re.findall(r"\\begin\s*\{table\*?\}", body)),
        "tabulars": len(re.findall(r"\\begin\s*\{(?:tabular|tabularx|tabular\*|longtable|tabulary)\}", body)),
        "footnotes": len(re.findall(r"\\footnote(?:text)?(?![A-Za-z])", body)) + len(title_fn_texts),
        "footnote_texts": footnote_texts(body) + title_fn_texts,
        "headings": headings,
        "labels": re.findall(r"\\label\s*\{([^}]*)\}", body),
        "refs": re.findall(r"\\(?:eq|auto|c|C|page|name|v)?ref\s*\{([^}]*)\}", body),
        "urls": re.findall(r"\\(?:url|href)\s*\{([^}]*)\}", body),
    }


def no_text(inv: dict) -> str:
    """A source with no printed words (e.g. \\includepdf of a ready PDF) cannot become JATS:
    stop before any model call is paid for."""
    if inv["words_total"] == 0:
        return "the LaTeX source prints no words (a PDF-only source, e.g. \\includepdf?); nothing to convert"
    return ""


def run_source_check(pid: str) -> list[str]:
    """02_inventory/source_check.json: errors in the input LaTeX itself (see src/source_check.py)."""
    import json  # noqa: PLC0415
    from src.common import paper_dir  # noqa: PLC0415
    from src.source_check import check, sha256  # noqa: PLC0415
    src = paper_dir(pid) / "01_sources"
    flat = (src / "main_flat.tex").read_text(encoding="utf-8", errors="replace")
    meta = json.loads((src / "sources.json").read_text(encoding="utf-8")) if (src / "sources.json").exists() else {}
    files = sorted(str(p.relative_to(src / "files")) for p in (src / "files").rglob("*") if p.is_file()) \
        if (src / "files").is_dir() else list(meta.get("files", []))
    errors, warnings = check(flat, files, meta.get("log"))
    write_json(stage_dir(pid, "inventory") / "source_check.json",
               {"ok": not errors, "errors": errors, "warnings": warnings, "main_flat_sha256": sha256(flat)})
    for w in warnings:
        print(f"  source warning: {w}")
    return errors


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    args = parser.parse_args()
    inv = build(args.paper_id)
    problem = no_text(inv)
    if problem:
        print(f"FAILED: {problem}")
        return 1
    out = stage_dir(args.paper_id, "inventory") / "source_inventory.json"
    write_json(out, inv)
    source_errors = run_source_check(args.paper_id)
    if source_errors:
        print("SOURCE_ERROR: the input LaTeX has errors (not a tool bug); fix the source, then rerun from `sources`:")
        for e in source_errors:
            print(f"  - {e}")
        return 4
    print(
        f"OK: {inv['words_total']} words, {len(inv['display_math'])} display + {len(inv['inline_math'])} inline formulas, "
        f"{len(inv['cites'])} citations, {len(inv['bibitems'])} references, {inv['figures']} figures, "
        f"{inv['tabulars']} tables, {inv['footnotes']} footnotes, {len(inv['headings'])} headings "
        f"-> {rel(out)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
