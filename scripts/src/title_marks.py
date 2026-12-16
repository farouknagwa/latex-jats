"""The mark the PDF prints for the title / author note (\\thanks, \\footnote in \\title or \\author).

The class decides what a title note looks like: `article` prints *, dagger, ... (\\maketitle sets \\fnsymbol),
`report` and `book` print 1, 2 (their titlepage \\maketitle does not). Code reads that from the class file
(src/class_maketitle.py) and the model may state it in a counters row, but the PDF is the evidence for what the
class really printed. This module measures it, from two places that must agree:

  A. what follows the word in front of the note, in the title block: "Ada Example1" (anchor = "Example");
  B. what stands in front of the note's own text: "1 Example University." (the first words of the note).

A mark counts only when both places show the same style (a digit, one of * dagger ddagger section pilcrow
double-bar, or a single letter); a word followed by an affiliation digit and a star, a note whose text is
laid out far from its mark, a title with no note: no answer (None), and the caller keeps the class / model
reading. The measurement never decides alone what the class prints, it confirms or contradicts it.

The PDF is registered per paper like the other digest-derived registries (`counters.register_for_paper` calls
`register_pdf`); with none registered, or no pdftotext, every measurement answers None.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from src.texutil import match_brace, read_arg

SYMBOLS = "*\u2217\u2020\u2021\u00a7\u00b6\u2016"      # * asterisk-operator dagger ddagger section pilcrow double-bar
_MARK = r"(?P<mark>\d{1,2}|[" + re.escape(SYMBOLS) + r"]{1,3}|[a-hA-H])"
HEAD_CHARS = 6000

_PDF: Path | None = None


@dataclass(frozen=True)
class TitleMark:
    style: str       # arabic | fnsymbol | alph | Alph
    mark: str        # as the PDF prints it (the first note's)
    witness: str     # what code saw, for the log


def register_pdf(path: Path | str | None) -> None:
    global _PDF
    _PDF = Path(path) if path else None


def registered_pdf() -> Path | None:
    return _PDF


def register_for_paper(paper_id: str) -> None:
    """Register data/input/<paper_id>.pdf (when it exists) as the evidence for the title mark."""
    from src.common import INPUT_DIR
    pdf = INPUT_DIR / f"{paper_id}.pdf"
    register_pdf(pdf if pdf.is_file() else None)


def style_of(mark: str) -> str | None:
    if mark.isdigit():
        return "arabic"
    if mark and all(ch in SYMBOLS for ch in mark):
        return "fnsymbol"
    if len(mark) == 1 and mark.isalpha():
        return "alph" if mark.islower() else "Alph"
    return None


@lru_cache(maxsize=8)
def _first_page(path: str, mtime: float) -> str:
    if not shutil.which("pdftotext"):
        return ""
    try:
        run = subprocess.run(["pdftotext", "-f", "1", "-l", "1", path, "-"], capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ""
    return unicodedata.normalize("NFKC", run.stdout[:HEAD_CHARS]) if run.returncode == 0 else ""


def first_page_text(pdf: Path) -> str:
    try:
        return _first_page(str(pdf), pdf.stat().st_mtime)
    except OSError:
        return ""


# ---------------------------------------------------------------------------
# What the source says stands next to the note
# ---------------------------------------------------------------------------

_WORD = re.compile(r"[^\W\d_]{2,}", re.UNICODE)


def _plain_words(tex: str) -> list[str]:
    """Letter words of a piece of LaTeX, commands and their options dropped."""
    tex = re.sub(r"\\[A-Za-z@]+\*?(\s*\[[^\]]*\])?", " ", tex)
    return _WORD.findall(tex.replace("~", " "))


def note_context(src: str, pos: int) -> tuple[str, list[str]] | None:
    """(the word right before the note at `pos`, the first words of the note's text), or None when the source gives no
    word to look for. `src` is the flattened source with comments and dead code already dropped."""
    m = re.compile(r"\\(?:thanks|footnote(?:text)?)(?![A-Za-z@])\s*(?:\[[^\]]*\])?\s*").match(src, pos)
    if not m or m.end() >= len(src) or src[m.end()] != "{":
        return None
    arg, _end = read_arg(src, m.end())
    note_words = _plain_words(arg or "")[:3]
    # the text of the \title / \author argument that holds the note, up to the note
    start = max(0, pos - 160)
    for t in re.finditer(r"\\(?:title|author)(?![A-Za-z@])\s*(?:\[[^\]]*\])?\s*\{", src[:pos]):
        close = match_brace(src, t.end() - 1)
        if t.end() <= pos and (close < 0 or close >= pos):
            start = t.end()
    before = _plain_words(src[start:pos])
    if not before or not note_words:
        return None
    return before[-1], note_words


# ---------------------------------------------------------------------------
# What the PDF prints there
# ---------------------------------------------------------------------------

def _marks_after(page: str, anchor: str) -> set[str]:
    anchor = unicodedata.normalize("NFKC", anchor)
    rx = re.compile(r"(?<![^\W\d_])" + re.escape(anchor) + _MARK + r"(?![^\W_])", re.UNICODE)
    return {m.group("mark") for m in rx.finditer(page)}


def _marks_before(page: str, words: list[str]) -> set[str]:
    words = [unicodedata.normalize("NFKC", w) for w in words]
    rx = re.compile(r"(?<![^\W_])" + _MARK + r"\s*" + r"\s+".join(re.escape(w) for w in words), re.UNICODE)
    return {m.group("mark") for m in rx.finditer(page)}


def measure(page: str, anchor: str, note_words: list[str]) -> TitleMark | None:
    """The title-note mark style two places of the page agree on, else None."""
    a = _marks_after(page, anchor)
    b = _marks_before(page, note_words)
    if not a or not b:
        return None
    common = {s for s in ({style_of(x) for x in a} & {style_of(x) for x in b}) if s}
    if len(common) != 1:
        return None
    style = common.pop()
    mark = sorted(x for x in a if style_of(x) == style)[0]
    return TitleMark(style, mark, f"{anchor}{mark} ... {mark} {' '.join(note_words)}")


def measure_title_mark(pdf: Path | None, src: str, pos: int) -> TitleMark | None:
    """Style of the mark the PDF prints for the title note whose command stands at `pos` of `src`; None when there is no
    PDF, no pdftotext, no recognizable mark, or the two places disagree."""
    if pdf is None:
        return None
    ctx = note_context(src, pos)
    if ctx is None:
        return None
    page = first_page_text(pdf)
    if not page.strip():
        return None
    return measure(page, ctx[0], ctx[1])
