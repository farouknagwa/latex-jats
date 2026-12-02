"""Deterministic clean-up of front-matter LaTeX before it becomes JATS.

The model must copy title_latex from the source. These helpers then strip a
font command wrapped around the *whole* title, and replace \\today with the
date the arXiv PDF actually printed — never the clock, which would invent a
date the reader never saw.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import unicodedata

from src.common import INPUT_DIR
from src.texutil import match_brace

TODAY_RE = re.compile(r"\\today(?![A-Za-z])")
RAW_TEX_RE = re.compile(r"\\[A-Za-z@]+")

_FONT_SWITCH = (
    r"bf|bfseries|it|itshape|em|sl|slshape|sc|scshape|rm|rmfamily|sf|sffamily|"
    r"tt|ttfamily|mdseries|normalfont|upshape"
)
_FONT_CMD = (
    r"textbf|textit|textrm|textsf|texttt|textsc|emph|bfseries|mdseries|"
    r"textnormal|textmd|textup|textsl"
)
_FONT_CMD_RE = re.compile(rf"^\\(?:{_FONT_CMD})\s*\{{")
_FONT_SWITCH_RE = re.compile(rf"^\\(?:{_FONT_SWITCH})\s+")
_ONLY_FOOTNOTES_RE = re.compile(
    r"^(?:\s*\\footnote(?:text)?\s*(?:\[[^\]]*\])?\s*\{.*\}\s*)+$", re.S
)

_MONTHS_FULL = (
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
)
_MONTH_NUM = {name.casefold(): i for i, name in enumerate(_MONTHS_FULL, 1)}
_FULL_MDY = re.compile(
    r"\b(" + "|".join(_MONTHS_FULL) + r")\s+(\d{1,2})(?:st|nd|rd|th)?,?\s+(\d{4})\b", re.I
)
_FULL_DMY = re.compile(
    r"\b(\d{1,2})(?:st|nd|rd|th)?\s+(" + "|".join(_MONTHS_FULL) + r")\s+(\d{4})\b", re.I
)


def strip_wrapping_font(tex: str) -> str:
    """Drop a font command / switch that wraps the whole title, keep a trailing \\footnote."""
    t = (tex or "").strip()
    if not t:
        return tex or ""

    def leftover_ok(rest: str) -> bool:
        rest = rest.strip()
        return not rest or bool(_ONLY_FOOTNOTES_RE.match(rest))

    m = _FONT_CMD_RE.match(t)
    if m:
        end = match_brace(t, m.end() - 1)
        if end >= 0 and leftover_ok(t[end + 1:]):
            inner = t[m.end():end]
            rest = t[end + 1:].lstrip()
            return inner + rest

    if t.startswith("{"):
        end = match_brace(t, 0)
        if end >= 0 and leftover_ok(t[end + 1:]):
            inner = t[1:end].strip()
            sw = _FONT_SWITCH_RE.match(inner)
            if sw:
                rest = t[end + 1:].lstrip()
                return inner[sw.end():] + rest
    return tex


def replace_today(text: str, printed: str) -> str:
    """Swap \\today for the PDF's printed date, or drop it so pandoc cannot invent today."""
    if not text:
        return text
    if printed:
        return TODAY_RE.sub(printed, text)
    text = re.sub(r"\\footnote(?:text)?\s*(?:\[[^\]]*\])?\s*\{\s*\\today\s*\}", "", text)
    return TODAY_RE.sub("", text)


def iso_from_date_text(text: str) -> str:
    """YYYY-MM-DD from a month-name date; empty when the wording is not a calendar day."""
    text = " ".join((text or "").split())
    m = _FULL_MDY.fullmatch(text) or _FULL_MDY.search(text)
    if m:
        month, day, year = m.group(1), m.group(2), m.group(3)
        return f"{year}-{_MONTH_NUM[month.casefold()]:02d}-{int(day):02d}"
    m = _FULL_DMY.fullmatch(text) or _FULL_DMY.search(text)
    if m:
        day, month, year = m.group(1), m.group(2), m.group(3)
        return f"{year}-{_MONTH_NUM[month.casefold()]:02d}-{int(day):02d}"
    m = re.fullmatch(r"(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?", text)
    return text if m else ""


def printed_date_from_pdf(pid: str) -> tuple[str, str]:
    """(date_text, date_iso) printed on page 1 of the arXiv PDF; empty if unknown.

    Skips the arXiv stamp line so '26 Oct 2026' is not taken as the title date.
    Never uses the clock.
    """
    pdf = INPUT_DIR / f"{pid}.pdf"
    if not pid or not pdf.is_file() or not shutil.which("pdftotext"):
        return "", ""
    txt = subprocess.run(
        ["pdftotext", "-layout", "-f", "1", "-l", "1", str(pdf), "-"],
        capture_output=True, text=True,
    ).stdout or ""
    lines = [ln for ln in txt.splitlines() if not re.search(r"arxiv:", ln, re.I)]
    page = "\n".join(lines)
    found: list[tuple[int, str, str]] = []
    for m in _FULL_MDY.finditer(page):
        month, day, year = m.group(1), m.group(2), m.group(3)
        text = f"{month} {int(day)}, {year}"
        iso = f"{year}-{_MONTH_NUM[month.casefold()]:02d}-{int(day):02d}"
        line_start = page.rfind("\n", 0, m.start()) + 1
        line_end = page.find("\n", m.end())
        line = page[line_start:line_end if line_end >= 0 else None]
        leftover = re.sub(r"[\s*†‡§¶•·.,;:()\[\]{}]+", "", line[:m.start() - line_start] + line[m.end() - line_start:])
        score = 0 if leftover else 1
        found.append((score, text, iso))
    for m in _FULL_DMY.finditer(page):
        day, month, year = m.group(1), m.group(2), m.group(3)
        text = f"{int(day)} {month} {year}"
        iso = f"{year}-{_MONTH_NUM[month.casefold()]:02d}-{int(day):02d}"
        found.append((0, text, iso))
    if not found:
        return "", ""
    found.sort(key=lambda x: -x[0])
    return found[0][1], found[0][2]


def resolve_front_date(front: dict, pid: str | None = None) -> tuple[str, str]:
    """(iso, printed text) for date_xml: resolve \\today from the PDF, drop leftover TeX."""
    iso = (front.get("date_iso") or "").strip()
    text = " ".join((front.get("date_text") or "").split())
    title = front.get("title_latex") or ""
    had_today = bool(TODAY_RE.search(text))
    needs_pdf = bool(had_today or TODAY_RE.search(title) or RAW_TEX_RE.search(text))
    printed_text, printed_iso = printed_date_from_pdf(pid) if (pid and needs_pdf) else ("", "")
    if had_today:
        text = replace_today(text, printed_text)
        if not iso:
            iso = printed_iso or iso_from_date_text(text)
        if not printed_text and not re.search(r"\d{4}", text):
            text = ""
    if RAW_TEX_RE.search(text):
        text = ""
    if not iso:
        iso = iso_from_date_text(text)
    return iso, text


def fold_sort_key(s: str) -> str:
    """Accent-folded lowercase key (Grünwald -> grunwald, Præstgaard -> praestgaard)."""
    trans = str.maketrans({
        "æ": "ae", "Æ": "ae", "ø": "o", "Ø": "o", "ł": "l", "Ł": "l",
        "ß": "ss", "œ": "oe", "Œ": "oe",
    })
    s = unicodedata.normalize("NFKD", (s or "").translate(trans))
    return "".join(c for c in s if not unicodedata.combining(c)).casefold()
