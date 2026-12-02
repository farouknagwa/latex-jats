"""PDF text words and the preview search index (`pdftotext -bbox-layout`)."""

from __future__ import annotations

import json
import re
import subprocess
import unicodedata
from pathlib import Path

from lxml import etree


def letters(s: str) -> str:
    """Letters-only stream: NFKD, drop marks, lower once, keep L/N. Same as JS PreviewSearch.letters."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(ch for ch in s if unicodedata.category(ch)[0] != "M")
    s = s.lower()
    return "".join(ch for ch in s if unicodedata.category(ch)[0] in "LN")


def index_text(text: str) -> dict:
    """Letters stream, word-start offsets in t, and per-output-offset source code-point index.

    A letter/number is a word start when it is the first letter of the text (or of a PDF word,
    when this is called on one word) or the preceding source character is not a letter/number.
    Ligature/NFKD expansions count as one source character: only their first output letter can be a start.
    """
    text = text or ""
    pieces: list[tuple[int, str]] = []
    for i, ch in enumerate(text):
        nfkd = unicodedata.normalize("NFKD", ch)
        nfkd = "".join(c for c in nfkd if unicodedata.category(c)[0] != "M")
        pieces.append((i, nfkd))
    concat = "".join(p for _, p in pieces)
    lowered = concat.lower()
    one_to_one = len(lowered) == len(concat)
    t_chars: list[str] = []
    starts: list[int] = []
    src: list[int] = []
    pos = 0
    prev_ln = False
    at_begin = True
    for src_i, piece in pieces:
        n = len(piece)
        low = lowered[pos:pos + n] if one_to_one else piece.lower()
        pos += n
        kept = [c for c in low if unicodedata.category(c)[0] in "LN"]
        if kept:
            if at_begin or not prev_ln:
                starts.append(len(t_chars))
            t_chars.extend(kept)
            src.extend([src_i] * len(kept))
            prev_ln = True
            at_begin = False
        else:
            prev_ln = False
    return {"t": "".join(t_chars), "s": starts, "src": src}


def hit_source_range(indexed: dict, start: int, end: int) -> tuple[int, int]:
    """Map a hit [start, end) in t to a [from, to) range of source code points."""
    src = indexed.get("src") or []
    if start >= end or not src or start >= len(src):
        return (0, 0)
    last = src[min(end, len(src)) - 1]
    return (src[start], last + 1)


def norm(word: str) -> str:
    w = unicodedata.normalize("NFKC", word or "").casefold()
    w = w.replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")
    return re.sub(r"[^\w.()\-§]", "", w)


def read_words(pdf: Path) -> list[dict]:
    """[{w, h, words:[(raw, norm, xMin, yMin, xMax, yMax, line_start)]}] per page."""
    run = subprocess.run(["pdftotext", "-bbox-layout", str(pdf), "-"], capture_output=True, timeout=120)
    if run.returncode != 0 or not (run.stdout or b"").strip():
        return []
    root = etree.fromstring(run.stdout, etree.XMLParser(recover=True, huge_tree=True))
    pages = []
    for page in root.iter("{*}page"):
        words = []
        for line in page.iter("{*}line"):
            for n, w in enumerate(line.iter("{*}word")):
                raw = "".join(w.itertext())
                t = norm(raw)
                if t:
                    words.append((raw, t, float(w.get("xMin")), float(w.get("yMin")),
                                  float(w.get("xMax")), float(w.get("yMax")), n == 0))
        pages.append({"w": float(page.get("width")), "h": float(page.get("height")), "words": words})
    return pages


def build_index(pages: list[dict]) -> dict:
    """Compact PDF_TEXT index: pages of t/e/s/r/b. Words with no letters are dropped."""
    out = []
    for page in pages:
        r: list[str] = []
        e: list[int] = []
        s: list[int] = []
        b: list[float] = []
        t_parts: list[str] = []
        t_len = 0
        for raw, _n, x0, y0, x1, y1, _ls in page.get("words") or []:
            info = index_text(raw)
            if not info["t"]:
                continue
            r.append(raw)
            s.extend(t_len + x for x in info["s"])
            t_parts.append(info["t"])
            t_len += len(info["t"])
            e.append(t_len)
            b.extend([round(float(x0), 1), round(float(y0), 1),
                      round(float(x1), 1), round(float(y1), 1)])
        out.append({
            "w": round(float(page.get("w") or 0), 1),
            "h": round(float(page.get("h") or 0), 1),
            "t": "".join(t_parts),
            "e": e,
            "s": s,
            "r": r,
            "b": b,
        })
    return {"pages": out}


def write_index(pdf: Path, out_dir: Path) -> dict:
    """Write assets/pdf-text.js (`window.PDF_TEXT={...};`). Empty pages on failure."""
    try:
        idx = build_index(read_words(pdf))
    except (OSError, subprocess.SubprocessError, etree.XMLSyntaxError, ValueError):
        idx = {"pages": []}
    payload = "window.PDF_TEXT=" + json.dumps(idx, ensure_ascii=False, separators=(",", ":")) + ";\n"
    payload = payload.replace("</", "<\\/")
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "pdf-text.js").write_text(payload, encoding="utf-8")
    return idx
