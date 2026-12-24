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
from src import typeset  # noqa: E402
from src.layout import strip_generated_list_args  # noqa: E402
from src.stymacros import apply_sty_macros, sty_macros as load_sty_macros  # noqa: E402
from src.texutil import (  # noqa: E402
    CITE_COMMANDS, HEADING_COMMANDS, collect_macros, drop_dead_code, drop_gobbled, drop_unprinted_args, expand_delim_macros, find_bibliography, find_env, norm_tex, read_arg, scan_math,
    split_document, tex_words, render_logos,
)

CITE_RE = re.compile(r"\\(" + "|".join(CITE_COMMANDS) + r")\*?(?![A-Za-z])")
CITE_TEMPLATE = r"\\(@NAMES@)\*?(?![A-Za-z])"


def cite_re():
    """CITE_RE for this paper: the static cite commands plus the verified model ones (src/facts.py)."""
    from src import facts
    return facts.compile_names(CITE_TEMPLATE, facts.cite_commands())


def cite_equivalent(name: str) -> str:
    from src import facts
    return facts.cite_equivalent(name)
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
    for m in cite_re().finditer(body):
        if cite_equivalent(m.group(1)) == "nocite":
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
    env = find_bibliography(body)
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


_FIG_BEGIN_RE = re.compile(r"\\begin\s*\{((?:wrap|sideways)?figure\*?)\}")
_PKG_SUBFIG_RE = re.compile(r"\\begin\s*\{subfigure\}|\\subfloat(?![A-Za-z])|\\subcaptionbox(?![A-Za-z])")
_TABULAR_BEGIN_RE = re.compile(r"\\begin\s*\{(tabular\*?|tabularx|tabulary|array)\}")
_INCLUDEGRAPHICS_RE = re.compile(r"\\includegraphics\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
_WORD3_RE = re.compile(r"[A-Za-z]{3,}")


def _env_inner(text: str, env: str, start: int) -> tuple[str, int]:
    """(inner, index after \\end{env}) for the environment that begins at/after start."""
    depth = 0
    content_start = None
    pat = re.compile(r"\\(begin|end)\s*\{" + re.escape(env) + r"\}")
    for m in pat.finditer(text, start):
        if m.group(1) == "begin":
            depth += 1
            if depth == 1:
                content_start = m.end()
        else:
            depth -= 1
            if depth == 0:
                return text[content_start:m.start()], m.end()
    return text[content_start or start:], len(text)


def figure_bodies(body: str) -> list[str]:
    """Inner text of each figure/wrapfigure/sidewaysfigure, nested-aware."""
    out = []
    i = 0
    while True:
        m = _FIG_BEGIN_RE.search(body, i)
        if not m:
            break
        inner, i = _env_inner(body, m.group(1), m.start())
        out.append(inner)
    return out


def _image_boxes(fig_body: str) -> list[str]:
    """Minipage/parbox bodies that contain \\includegraphics."""
    boxes = []
    for m in re.finditer(r"\\begin\s*\{minipage\}", fig_body):
        env_inner, _ = _env_inner(fig_body, "minipage", m.start())
        j = 0
        _, j = read_arg(env_inner, j, optional=True)
        width, j = read_arg(env_inner, j)
        if width is None:
            continue
        inner = env_inner[j:]
        if _INCLUDEGRAPHICS_RE.search(inner):
            boxes.append(inner)
    for m in re.finditer(r"\\parbox\*?(?![A-Za-z])", fig_body):
        j = m.end()
        for _ in range(3):
            opt, k = read_arg(fig_body, j, optional=True)
            if opt is None:
                break
            j = k
        width, j = read_arg(fig_body, j)
        if width is None:
            continue
        inner, j = read_arg(fig_body, j)
        if inner is None:
            continue
        if _INCLUDEGRAPHICS_RE.search(inner):
            boxes.append(inner)
    return boxes


def _tabular_grid_in_figure(fig_body: str) -> tuple[int, int]:
    """(n_grid_tabulars, n_images) when a figure tabular is only images + panel markers + dots."""
    n_tabs = 0
    n_imgs = 0
    i = 0
    while True:
        m = _TABULAR_BEGIN_RE.search(fig_body, i)
        if not m:
            break
        env = m.group(1)
        rest, i = _env_inner(fig_body, env, m.start())
        k = 0
        opt, k2 = read_arg(rest, 0, optional=True)
        if opt is not None:
            k = k2
        col, k2 = read_arg(rest, k)
        if col is not None:
            rest = rest[k2:]
        imgs = _INCLUDEGRAPHICS_RE.findall(rest)
        leftover = _INCLUDEGRAPHICS_RE.sub(" ", rest)
        leftover = re.sub(r"\\(?:l?dots|cdots|ldots|dotsb|dotsc|dotsi|dotsm)(?![A-Za-z])", " ", leftover)
        leftover = re.sub(
            r"\\(?:centering|hfill|hline|toprule|midrule|bottomrule|quad|qquad|vspace|hspace"
            r"|small|large|Large)\*?(?:\s*\[[^\]]*\])?(?:\s*\{[^}]*\})?",
            " ", leftover,
        )
        leftover = re.sub(r"\\(?:caption|label)\s*\{[^}]*\}", " ", leftover)
        leftover = re.sub(r"\\(?:multicolumn|multirow)\s*\{[^}]*\}\s*\{[^}]*\}\s*\{([^}]*)\}", r" \1 ", leftover)
        leftover = re.sub(r"[&\\\\]+", " ", leftover)
        leftover = re.sub(r"\([A-Za-z]\)|[A-Za-z]\)|\.{3}|…", " ", leftover)
        leftover = re.sub(r"[{}|*@!<>=\[\]]+", " ", leftover)
        leftover = re.sub(r"\s+", " ", leftover).strip()
        if len(imgs) >= 2 and not _WORD3_RE.findall(leftover):
            n_imgs += len(imgs)
            if env != "array":
                n_tabs += 1
    return n_tabs, n_imgs


_TABLE_FLOAT_RE = re.compile(r"\\begin\s*\{(table\*?)\}.*?\\end\s*\{\1\}", re.S)


def package_subfigures(body: str) -> int:
    """Package sub-figure commands (subfigure, \\subfloat, \\subcaptionbox) of the body, outside table floats: inside a
    `table` they are table panels (latexfix.table_panels: <table-wrap> of a <table-wrap-group>), not sub-figures; counted
    here, `figures` expected sub-figures the XML correctly does not have (found by the first paid simsubfl run)."""
    return len(_PKG_SUBFIG_RE.findall(_TABLE_FLOAT_RE.sub(" ", body)))


def walker_style_panels(body: str) -> tuple[int, int]:
    """Extra sub-figures the walker builds (minipage/parbox or tabular image grids), plus
    how many tabulars those grids used (so they are not counted as data tables).

    Package subfigure/subfloat/subcaptionbox in a figure are left to the global package count.
    """
    extra = 0
    grid_tabs = 0
    for fig in figure_bodies(body):
        if _PKG_SUBFIG_RE.search(fig):
            continue
        boxes = _image_boxes(fig)
        if len(boxes) >= 2:
            extra += len(boxes)
            continue
        n_tabs, n_imgs = _tabular_grid_in_figure(fig)
        if n_imgs >= 2:
            extra += n_imgs
            grid_tabs += n_tabs
    return extra, grid_tabs


def count_subfigures(body: str) -> int:
    """Inventory subfigures: package commands plus walker-style minipage/tabular panels."""
    extra, _grid = walker_style_panels(body)
    return package_subfigures(body) + extra


def register_facts(paper_id: str) -> None:
    """The model's verified cite commands (03_latex_digest/facts.json) count as citations here too, when the
    digest and facts already exist (a rerun, or digest_facts.py rebuilding this stage). No facts: the static
    table only. The verbatim and generated-list registries are set by `digest_forms.register_registries`, the
    very function `digest_forms.register_for_paper` uses (digest rows UNION verified facts rows), so this stage
    reads the same registry as every later one. A first run has no digest yet: nothing to add."""
    import json  # noqa: PLC0415
    from src import facts  # noqa: PLC0415
    path = stage_dir(paper_id, "latex_digest", create=False) / "latex_digest.json"
    digest = None
    if path.exists():
        try:
            digest = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            digest = None
    facts.register_for_paper(paper_id, digest if isinstance(digest, dict) else None)
    from src import digest_forms  # noqa: PLC0415
    digest_forms.register_registries(digest if isinstance(digest, dict) else None)
    # the digest's macro rules decide which macros the source view expands (src/typeset.py)
    typeset.register_digest(digest if isinstance(digest, dict) else None)
    from src import counters  # noqa: PLC0415  (known conditional values decide which branch is counted)
    counters.register_for_paper(paper_id, digest if isinstance(digest, dict) else None)


def facts_registries() -> dict:
    """{verbatim: [...], generated_lists: [...]}: the model's verified names (src/facts.py) that widen the
    verbatim and generated-list registries; empty without such rows. Stored in the inventory so a rerun after the
    facts stage can tell whether this count was made with the same registries."""
    from src import facts  # noqa: PLC0415
    out = {"verbatim": sorted(facts.verbatim_envs()), "generated_lists": sorted(facts.generated_list_commands())}
    return {k: v for k, v in out.items() if v}


def paper_macros(paper_id: str, flat: str) -> tuple[dict, dict]:
    """(macros of the loaded local .sty files, the paper's own macros): a name the paper defines itself is not
    taken from a .sty. Every stage that reads a macro call as the paper's reader would (the words, the order
    check) takes its table from here."""
    tex_macros = collect_macros(flat)[0]
    files_dir = stage_dir(paper_id, "sources", create=False) / "files"
    sty_acc, _ = load_sty_macros(flat, files_dir if files_dir.is_dir() else None)
    for name in tex_macros:
        sty_acc.pop(name, None)
    return sty_acc, tex_macros


def build(paper_id: str) -> dict:
    register_facts(paper_id)
    flat = need(stage_dir(paper_id, "sources", create=False) / "main_flat.tex", "sources").read_text(encoding="utf-8")
    preamble, body, _ = split_document(flat)
    bbl_macros = bbl_fallback_macros(body)
    # a \newcommand in the body ({\etalchar}[1]{$^{#1}$} in a .bbl) defines, prints nothing: normalize drops it
    for start, end in reversed(merge_spans(collect_macros(body)[2])):
        body = body[:start] + body[end:]
    # \be ... \ee, \blocka{..}: as normalize expands them; not in the references (\etalchar{+} -> $^{+}$),
    # which normalize hands to the references stage unexpanded
    sty_acc, tex_macros = paper_macros(paper_id, flat)
    gobble = {**sty_acc, **tex_macros}
    body = strip_generated_list_args(drop_gobbled(drop_dead_code(body), gobble))   # \\listof{suppfigure}{List of ...}: the list's words are the PDF's
    # \newcommand{\topicx}[3]{\section{#2}\label{#3}}: #1 is never printed; normalize's expansion drops it
    body = drop_unprinted_args(body, gobble, keys=False, defs_text=flat)
    bib = find_bibliography(body)
    cut, bib_end = (bib[0], bib[3]) if bib else (len(body), len(body))
    delim = gobble
    # the paper's own macros and environments that PRINT content (\myfig -> \includegraphics, an environment's
    # "Proof sketch." and $\square$): the text as a typesetter prints it, expanded as normalize expands it
    # (src/typeset.py; identity when the body calls none)
    printing_macros, printing_envs = typeset.paper_table(flat)
    head = typeset.printed_body(body[:cut], printing_macros, printing_envs, defs_text=flat)
    head = expand_delim_macros(head, delim)
    head = apply_sty_macros(head, sty_acc)
    # an appendix after the bibliography is body text too (normalize keeps it)
    tail = typeset.printed_body(body[bib_end:], printing_macros, printing_envs, defs_text=flat) if bib_end < len(body) else ""
    tail = expand_delim_macros(tail, delim) if tail else tail
    tail = apply_sty_macros(tail, sty_acc) if tail else tail
    # \includesvg counts as a graphic, as normalize writes it; per part, so `cut` and `bib_end` stay true
    head, tail = includesvg(head), includesvg(tail) if tail else tail
    body = head + includesvg(body[cut:bib_end]) + tail
    cut, bib_end = len(head), len(body) - len(tail)
    # formulas in the references are the references stage's (normalize drops thebibliography)
    spans = scan_math(algorithms(body[:cut], flat))  # algorithm steps get $...$ around conditions, as normalize writes them
    if bib_end < len(body):
        spans += scan_math(algorithms(body[bib_end:], flat))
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
    # the notes a title prints, read from the typeset view of the title block: `\title{\mytitle}` with
    # `\newcommand{\mytitle}{T\footnote{..}}` prints a note the written argument does not show (src/typeset.py; the
    # same text as written when the title calls no printing macro)
    title_pre = split_document(typeset.printed_title_block(flat, macros=printing_macros, envs=printing_envs))[0]
    for m in re.finditer(r"\\(?:title|subtitle)(?![A-Za-z])", title_pre):
        _, i = read_arg(title_pre, m.end(), optional=True)
        arg, _ = read_arg(title_pre, i)
        title_fn_texts.extend(footnote_texts(arg or ""))
    # a .bbl's set-up lines before the first \bibitem (\providecommand, \ifx\csname urlstyle...) print nothing
    # ... but their fallback definitions (\def\burlalt#1#2{\href{#2}{#1}}, read above before the
    # definitions were dropped) decide what the entries print: expanded as references.py does
    body = expand_bbl(body, bbl_macros)
    body_words = drop_short_captions(BBL_SETUP.sub(r"\1", body))
    # a macro that only uses an argument as a \label / \ref key (#3 above) does not print it either; the
    # \label list and the formulas keep reading the call as written
    body_words = drop_unprinted_args(body_words, gobble, keys=True, defs_text=flat)
    words = tex_words(render_logos(mhchem(body_words)))  # \ce{H2O} is printed H<sub>2</sub>O, as normalize writes it
    # \\tag{ProbeA} / \\eqno sit inside math, so tex_words on the body never sees them; they print
    # as the formula <label> and must be in the source bag (CHK-01).
    for s in display:
        for t in s.tags:
            words += tex_words(t)
    extra_subs, grid_tabs = walker_style_panels(body)
    n_tab = len(re.findall(r"\\begin\s*\{(?:tabular|tabularx|tabular\*|longtable|tabulary)\}", body))
    from src import facts as _facts  # noqa: PLC0415
    extra_cites = [n for n in _facts.cite_commands() if n not in CITE_COMMANDS]
    from src import conditionals as _cond  # noqa: PLC0415
    cond_sig = sorted(f"{g}:{n}={'true' if v else 'false'}" for g, d in _cond.values().items() for n, v in d.items())
    # the verified verbatim / generated-list names this count read (digest_facts.refresh_inventory compares them)
    registries = facts_registries()
    return {
        "paper_id": paper_id,
        **({"facts_cite_commands": extra_cites} if extra_cites else {}),  # only with facts: no change without them
        **({"facts_registries": registries} if registries else {}),
        **({"counters_conditionals": cond_sig} if cond_sig else {}),  # only with known conditional values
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
        "subfigures": package_subfigures(body) + extra_subs,
        "tables": len(re.findall(r"\\begin\s*\{table\*?\}", body)),
        "tabulars": n_tab - grid_tabs,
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
