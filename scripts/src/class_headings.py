"""Which name does the document class print as the heading of the reference list: `\\refname` or `\\bibname`?

`article` prints `\\section*{\\refname}` ("References"), `report` and `book` print `\\chapter*{\\bibname}`
("Bibliography"). The style stage (digest_style.py) asks the model for the printed heading of the paper's
reference list and must name the macro: `refname` or `bibname`. It used to choose by a short list of class names;
this module reads the class file itself instead (the paper's own archive copy first, the TeX tree otherwise, and the
class it loads with `\\LoadClass`): a heading command that holds `\\refname` or `\\bibname` (`\\section*{\\refname}`,
`\\@xp\\section\\@xp*\\@xp{\\refname}`, `\\bibliography@heading{\\bibname}`, `\\chapter*{\\bibname}`) is the class's own
evidence. The list of names stays only as the fallback when no class file can be read or its text decides nothing.

Pure: reads files, no model, no network.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Callable

# the classes that print `\bibname` (chapters): the fallback when the class file cannot be read or says nothing
STATIC_CHAPTER_CLASSES = ("book", "report", "memoir", "scrbook", "scrreprt", "amsbook")

_LOAD_RE = re.compile(r"\\LoadClass(?:WithOptions)?\*?\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}")
# a heading command whose title is \refname / \bibname (a few characters of macro plumbing between them are allowed)
_HEADING_RE = re.compile(
    r"\\(?:section|chapter|part|subsection|[A-Za-z@]*heading|[A-Za-z@]*bibsection)\b[^\n{}]{0,24}\{\s*\\(refname|bibname)\b"
    r"|\\(?:section|chapter)\*?\s*\{\s*\\(refname|bibname)\b")
MAX_DEPTH = 4


def _archive_class(files_dir: Path | None, name: str) -> str | None:
    if files_dir is None or not Path(files_dir).is_dir() or "/" in name:
        return None
    try:
        own = sorted(Path(files_dir).rglob(f"{name}.cls"))
    except OSError:
        return None
    return own[0].read_text(encoding="utf-8", errors="replace") if own else None


def class_chain(documentclass: str, files_dir: Path | None = None,
                read_class: Callable[[str], str | None] | None = None) -> list[tuple[str, str]]:
    """[(class name, text)] of the class and every class it loads with \\LoadClass (unreadable ones are left out)."""
    if read_class is None:
        from src.float_counters import _class_file_text  # noqa: PLC0415
        read_class = _class_file_text
    out: list[tuple[str, str]] = []
    seen: set[str] = set()

    def walk(name: str, depth: int) -> None:
        name = (name or "").strip()
        if not name or name in seen or depth > MAX_DEPTH:
            return
        seen.add(name)
        text = _archive_class(files_dir, name)
        if text is None:
            text = read_class(name)
        if text is None:
            return
        out.append((name, text))
        for m in _LOAD_RE.finditer(re.sub(r"(?m)(?<!\\)%.*$", "", text)):
            walk(m.group(1), depth + 1)

    walk(documentclass, 0)
    return out


def reference_heading_name(documentclass: str, options=(), files_dir: Path | None = None,
                           read_class: Callable[[str], str | None] | None = None) -> tuple[str | None, str]:
    """("refname" | "bibname" | None, why): the macro the class prints as the reference-list heading, read from the class
    file chain. None when no class text can be read or its heading commands name both or neither; memoir with its
    `article` option answers refname."""
    chain = class_chain(documentclass, files_dir, read_class)
    if not chain:
        return None, f"{(documentclass or 'article').strip()}.cls cannot be read"
    names: dict[str, str] = {}
    for cname, text in chain:
        clean = re.sub(r"(?m)(?<!\\)%.*$", "", text)
        for m in _HEADING_RE.finditer(clean):
            names.setdefault(m.group(1) or m.group(2), cname)
    opts = {o.strip() for o in (options.split(",") if isinstance(options, str) else map(str, options))}
    if "memoir" in {c for c, _t in chain} and "article" in opts:   # memoir's `article` option switches its chapters off: \refname
        return "refname", "memoir's `article` option makes the reference list an unnumbered section headed \\refname"
    if len(names) == 1:
        (name, cname), = names.items()
        return name, f"{cname}.cls prints \\{name} as the heading of the reference list"
    if len(names) == 2:
        return None, "the class file names both \\refname and \\bibname"
    return None, "no heading command of the class file names \\refname or \\bibname"


def uses_bibname(documentclass: str, options=(), files_dir: Path | None = None,
                 read_class: Callable[[str], str | None] | None = None) -> tuple[bool, str]:
    """(True when the reference list is headed by \\bibname, the evidence). The class file decides; when it cannot, the
    short list of chapter classes."""
    name, why = reference_heading_name(documentclass, options, files_dir, read_class)
    if name is not None:
        return name == "bibname", why
    static = (documentclass or "").strip().lower() in STATIC_CHAPTER_CLASSES
    return static, f"{why}; the list of chapter classes says {'bibname' if static else 'refname'}"
