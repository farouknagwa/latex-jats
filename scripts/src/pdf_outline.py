"""Compare heading levels with the arXiv PDF's outline (bookmarks). Informational only.

hyperref writes a PDF outline from the same \\section commands, so where it exists it
shows how the author's LaTeX nested the headings. A heading whose level differs from
its outline entry by another offset than the paper's usual one is listed as a note;
the comparison never fails a paper (outlines are often missing, partial, or hand-made).
"""

from __future__ import annotations

import re
from collections import Counter
from pathlib import Path

from .texutil import tex_text


def _words(text: str) -> list[str]:
    return re.sub(r"[\W_\d]+", " ", text.casefold()).split()


def read_outline(pdf: Path) -> list[tuple[int, str]] | None:
    """[(level, title)] of the PDF's outline; None when it cannot be read."""
    pages = read_outline_pages(pdf)
    if pages is None:
        return None
    return [(lv, title) for lv, title, _page in pages]


def read_outline_pages(pdf: Path) -> list[tuple[int, str, int]] | None:
    """[(level, title, page)] from PyMuPDF get_toc(); pages are 1-based. None when unreadable."""
    try:
        import pymupdf as fitz
    except ImportError:
        try:
            import fitz
        except ImportError:
            return None
    try:
        with fitz.open(str(pdf)) as doc:
            return [(lv, title, page) for lv, title, page in doc.get_toc()]
    except Exception:  # a damaged PDF is not this check's business
        return None


def compare(headings: list[dict], outline: list[tuple[int, str]] | None) -> dict:
    """Match headings (in order) to outline entries by their first title words."""
    heads = [h for h in headings if h.get("role") != "drop"]
    if outline is None:
        return {"compared": False, "detail": "not compared: PDF outline unreadable (no PyMuPDF or no PDF)", "notes": []}
    if not outline:
        return {"compared": False, "detail": f"not compared: the PDF has no outline ({len(heads)} headings)", "notes": []}
    used: set[int] = set()
    pairs = []
    for h in heads:
        w = _words(tex_text(h.get("title_latex") or h.get("title", "")))[:6]
        if not w:
            continue
        for i, (lv, t) in enumerate(outline):
            if i in used:
                continue
            tw = _words(t)
            if tw[:len(w)] == w or (len(tw) >= 3 and w[:len(tw)] == tw):
                used.add(i)
                pairs.append((h, lv, t))
                break
    offsets = Counter(h["level"] - lv for h, lv, _ in pairs)
    main = offsets.most_common(1)[0][0] if offsets else 0
    notes = [f"{h['id']} level {h['level']} but outline level {lv} (+{main}): {t[:60]!r}"
             for h, lv, t in pairs if h["level"] - lv != main]
    return {"compared": True, "matched": len(pairs), "headings": len(heads), "outline_entries": len(outline),
            "offsets": dict(offsets), "notes": notes,
            "detail": f"{len(pairs)}/{len(heads)} headings matched to {len(outline)} PDF outline entries; "
                      f"{len(notes)} level difference(s) (informational)"}
