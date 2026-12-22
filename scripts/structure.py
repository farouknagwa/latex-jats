#!/usr/bin/env python3
"""Decide what each heading of the paper is: its level, its printed number, its role.

LaTeX headings say little about structure in arXiv sources: a \\section may be a
chapter, a \\subsection* may carry its own hand-typed number ("\\S 1."), counters
are restyled in the preamble. One model call reads the list of headings (with
the preamble's counter redefinitions and the first words under each heading)
and returns, per heading:

* role: section | appendix | ack | drop (a heading that is not part of the
  article structure, e.g. a hand-made "Contents"),
* level (1 = top),
* label: the number the reader sees ("I", "§ 1.", "4.1"), or "" for none,
* title_latex: the title without that number, copied from the source.

Checks (a reply failing any is asked again with the problems):
* every heading answered exactly once;
* for a heading with a hand-typed number, label + title hold exactly the words
  of the source title — nothing dropped, nothing invented;
* otherwise title_latex is the source title itself;
* level minus label depth is one number for the whole paper, appendices included
  ("A.1" at the level of "2.1").
A skipped level (level 4 straight under level 2) is not asked again: it is closed to
previous + 1, together with the headings under it (also for a cached structure.json).

Output: 04_structure/structure.json
"""

from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path
from typing import Literal

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from pydantic import BaseModel, Field  # noqa: E402

from src.common import rel, DEFAULT_MODEL, PROJECT_ROOT, THINKING_LEVELS, need, read_json, stage_dir, write_json  # noqa: E402
from src import digest_forms  # noqa: E402
from src.headings import find_headings as finder_headings  # noqa: E402
from src.texutil import (  # noqa: E402
    HEADING_COMMANDS, match_brace, read_arg, scan_math, skip_ws, split_document,
    strip_comments, tex_text, tex_words,
)

from src.config import thinking_for  # noqa: E402
STEP = "structure"
DEFAULT_THINKING = thinking_for(STEP)  # scripts/config.json
HEADING_RE = re.compile(r"\\(" + "|".join(HEADING_COMMANDS) + r")(\*?)(?![A-Za-z])")
OTHER_MARKERS = re.compile(r"\\(appendix|maketitle|tableofcontents|listoffigures|listoftables|@starttoc"
                           r"|begin\s*\{(?:abstract|thebibliography|acknowledg\w*)\}|(?:begin|end)\s*\{appendices\})")


def other_markers(digest: dict | None):
    """OTHER_MARKERS plus the document's own generated-list commands (digest non_heading_commands, reason
    generated_list, verified in src/digest_forms): \\listofalgorithms, \\printnomenclature, ... are shown to the
    structure model as markers the same way \\tableofcontents is. Without such rows it is OTHER_MARKERS itself."""
    from src import facts  # the model's verified `generated_list` commands from packages/classes (none without facts.json)
    names = tuple(dict.fromkeys(digest_forms.generated_list_commands(digest or {}) + facts.generated_list_commands()))
    names = tuple(n for n in names if not OTHER_MARKERS.fullmatch("\\" + n))  # \tableofcontents is already a marker
    # a heading-less acknowledgements / funding environment (the model's verified `back_block`, a package's or
    # class's, or the paper's own once code verified it: src/ackblocks.py) is a marker like \begin{acknowledgments}
    from src import ackblocks  # noqa: PLC0415
    envs = tuple(dict.fromkeys(n for n in facts.back_block_names()["environment"] + ackblocks.verified_envs()
                               if not OTHER_MARKERS.fullmatch("\\begin{" + n + "}")))
    if not names and not envs:
        return OTHER_MARKERS
    extra = "|".join([re.escape(n) + r"(?![A-Za-z@])" for n in names]
                     + ([r"begin\s*\{(?:" + "|".join(re.escape(n) for n in envs) + r")\}"] if envs else []))
    return re.compile(OTHER_MARKERS.pattern[:-1] + "|" + extra + ")")


class HeadingDecision(BaseModel):
    id: str = Field(description="The heading id exactly as given (h01, h02, ...)")
    role: Literal["section", "appendix", "ack", "drop"]
    level: int = Field(description="1 for top-level, 2 for its subsections, ...")
    printed_label: str = Field(description="The number exactly as the PDF prints it, e.g. 'VI', '§ 1.', '4.1'; empty when none")
    label: str = Field(description="The printed number for JATS, without a trailing full stop (skips and repeats follow the PDF: printed 'I','II','VI' stay those values); empty when none")
    title_latex: str = Field(description="The title without its number, copied character for character from the source title")
    reason: str = Field(default="", description="Why, for role 'drop' or anything unusual; else empty")


class StructureReply(BaseModel):
    headings: list[HeadingDecision]
    first_body_heading: str = Field(description="Id of the heading where the article body starts")
    notes: str = Field(default="", description="Anything a later stage should know; else empty")


def find_headings(body: str, digest: dict | None = None, *, flat: str | None = None) -> list[dict]:
    return finder_headings(body, digest, flat=flat)


HEADING_COUNTERS = frozenset({
    "section", "subsection", "subsubsection", "paragraph", "subparagraph",
    "chapter", "part", "appendix", "secnumdepth",
})
THE_HEADING = frozenset({f"the{c}" for c in HEADING_COUNTERS if c != "secnumdepth"} | {"@seccntformat"})
_SETTING_CMD_RE = re.compile(
    r"\\(renewcommand|providecommand|newcommand|def|gdef|edef|xdef|let|"
    r"setcounter|addtocounter|stepcounter|refstepcounter|"
    r"numberwithin|counterwithin|counterwithout|titleformat|@addtoreset|@removefromreset)\*?(?![A-Za-z@])"
)
# Definitions (or additions) whose body runs only when the macro is used: \renewcommand\appendix{..}
_WRAPPER_RE = re.compile(
    r"\\(?:(?:re)?newcommand|providecommand|DeclareRobustCommand|[gex]?def|g@addto@macro|appto|gappto)\*?(?![A-Za-z@])"
    r"|\\(?:apptocmd|pretocmd|patchcmd)(?![A-Za-z@])"
)
WRAPPER_SHOWN = 1500  # characters of a wrapper definition shown to the model
_USEPKG_RE = re.compile(r"\\usepackage\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")


def _read_cs(text: str, i: int) -> tuple[str, int]:
    """Control sequence name after i, or empty."""
    j = skip_ws(text, i)
    if j < len(text) and text[j] == "\\":
        m = re.match(r"\\([A-Za-z@]+|.)", text[j:])
        if m:
            return m.group(1), j + len(m.group(0))
    if j < len(text) and text[j] == "{":
        arg, end = read_arg(text, j)
        name = (arg or "").strip()
        return (name[1:] if name.startswith("\\") else name), end
    return "", i


def _take_braced(text: str, i: int, n: int) -> int:
    """Advance past up to n {groups}; an unbraced token is not taken (it is the next command)."""
    for _ in range(n):
        j = skip_ws(text, i)
        if j >= len(text) or text[j] != "{":
            return i
        close = match_brace(text, j)
        if close < 0:
            return i
        i = close + 1
    return i


def _wrapper_end(src: str, m: re.Match) -> int | None:
    """End of a macro definition / addition starting at m (its last {body} group), or None."""
    i = m.end()
    if m.group(0).lstrip("\\").startswith(("apptocmd", "pretocmd", "patchcmd")):
        return _take_braced(src, i, 4 if "patchcmd" in m.group(0) else 2) or None
    name, i = _read_cs(src, i)
    if not name:
        return None
    j = i
    while j < len(src) and src[j] not in "{\n":  # [n][default] or #1#2 parameter text
        j += 1
    j = skip_ws(src, j)
    if j >= len(src) or src[j] != "{":
        return None
    close = match_brace(src, j)
    return close + 1 if close >= 0 else None


def _take_args(text: str, i: int, n: int) -> int:
    """Advance past up to n mandatory groups (or unbraced tokens)."""
    for _ in range(n):
        arg, i2 = read_arg(text, i)
        if arg is None:
            return i
        i = i2
    return i


def collect_heading_number_settings(tex: str) -> list[tuple[int, str]]:
    """Whole heading-number commands (brace-matched), in source order.

    Targets: heading counters, secnumdepth, \\the<counter>, \\@seccntformat.
    Setters: renewcommand/def/let/setcounter/numberwithin/titleformat (not a printed-number engine).
    """
    src = strip_comments(tex or "")
    out: list[tuple[int, str]] = []
    covered: list[tuple[int, int]] = []
    for m in _WRAPPER_RE.finditer(src):
        if any(a <= m.start() < b for a, b in covered):
            continue
        end = _wrapper_end(src, m)
        if end is None:
            continue
        name, _ = _read_cs(src, m.end())
        if name in THE_HEADING:
            continue  # a \the<counter> definition is itself a setting (below)
        body = src[m.end():end]
        if collect_heading_number_settings(body):
            whole = src[m.start():end].strip()
            if len(whole) > WRAPPER_SHOWN:
                whole = whole[:WRAPPER_SHOWN] + " ...[cut]"
            out.append((m.start(), whole))
            covered.append((m.start(), end))
    for m in _SETTING_CMD_RE.finditer(src):
        if any(a <= m.start() < b for a, b in covered):
            continue  # inside a wrapper shown whole: applies only where the wrapper runs
        cmd = m.group(1)
        start, i = m.start(), m.end()
        end = None
        if cmd in ("setcounter", "addtocounter", "@addtoreset", "@removefromreset"):
            name, i = read_arg(src, i)
            if (name or "").strip() not in HEADING_COUNTERS:
                continue
            end = _take_args(src, i, 1)
        elif cmd in ("stepcounter", "refstepcounter"):
            name, end = read_arg(src, i)
            if (name or "").strip() not in HEADING_COUNTERS:
                continue
        elif cmd in ("numberwithin", "counterwithin", "counterwithout"):
            name, i = read_arg(src, i)
            if (name or "").strip() not in HEADING_COUNTERS:
                continue
            end = _take_args(src, i, 1)
        elif cmd == "titleformat":
            name, i = read_arg(src, i)
            n = (name or "").strip().lstrip("\\")
            if n not in HEADING_COMMANDS:
                continue
            if m.group(0).endswith("*"):  # \titleformat*{cmd}{format}
                end = _take_braced(src, i, 1)
            else:  # \titleformat{cmd}[shape]{format}{label}{sep}{before}[after]
                _opt, i = read_arg(src, i, optional=True)
                i = _take_braced(src, i, 4)
                _opt, end = read_arg(src, i, optional=True)
        elif cmd == "let":
            n1, i = _read_cs(src, i)
            if n1 not in THE_HEADING:
                continue
            _n2, end = _read_cs(src, i)
        elif cmd in ("def", "gdef", "edef", "xdef"):
            n1, i = _read_cs(src, i)
            if n1 not in THE_HEADING:
                continue
            j = i
            while j < len(src) and src[j] not in "{\n":
                j += 1
            j = skip_ws(src, j)
            if j < len(src) and src[j] == "{":
                close = match_brace(src, j)
                end = close + 1 if close >= 0 else j
            else:
                end = j
        else:
            n1, i = _read_cs(src, i)
            if n1 not in THE_HEADING:
                continue
            _opt, i = read_arg(src, i, optional=True)
            end = _take_args(src, i, 1)
        if end and end > start:
            out.append((start, src[start:end].strip()))
    for m in _USEPKG_RE.finditer(src):
        pkgs = {p.strip() for p in (m.group(1) or "").split(",")}
        if pkgs & {"titlesec", "appendix"}:
            out.append((m.start(), m.group(0).strip()))
    out.sort(key=lambda x: x[0])
    return out


def _format_settings(rows: list[tuple[int, str]]) -> list[str]:
    if not rows:
        return ["(none)"]
    return [f"  at character {pos}: {snip}" for pos, snip in rows]


def payload(preamble: str, body: str, headings: list[dict],
            local_files: dict[str, str] | None = None, digest: dict | None = None) -> str:
    """Settings the structure model needs for printed heading numbers (whole commands)."""
    pre_set = collect_heading_number_settings(preamble)
    body_set = collect_heading_number_settings(body)
    lines = ["HEADING-NUMBER SETTINGS (whole commands, document order):"]
    lines += _format_settings(pre_set)
    lines.append("\nHEADING-NUMBER SETTINGS IN THE BODY (position = character offset in the body):")
    lines += _format_settings(body_set)
    if local_files:
        lines.append("\nHEADING-NUMBER SETTINGS IN LOCAL CLASS/STYLE FILES:")
        local_rows = []
        for name in sorted(local_files):
            for pos, snip in collect_heading_number_settings(local_files[name]):
                local_rows.append((name, pos, snip))
        if local_rows:
            for name, pos, snip in local_rows:
                lines.append(f"  {name} at character {pos}: {snip}")
        else:
            lines.append("(none)")
    doc_class = re.search(r"\\documentclass\s*(\[[^]]*\])?\s*\{([^}]*)\}", preamble)
    lines.append("\nDOCUMENT CLASS: " + (doc_class.group(2) if doc_class else "unknown"))
    markers = [f"- {m.group(0)} at character {m.start()}" for m in other_markers(digest).finditer(body)]
    for h in headings:
        if h.get("runs_appendix"):
            markers.append(f"- \\appendix at character {h['start']}")
    lines.append("\nOTHER STRUCTURAL MARKERS IN THE BODY (position = character offset):")
    lines += markers or ["(none)"]
    lines.append("\nHEADINGS IN ORDER:")
    for h in headings:
        after = body[h["end"]:h["end"] + 900]
        via = h.get("via")
        written = f"  (written as \\{via}{{{h['title']}}})" if via else ""
        lines.append(
            f"\n[{h['id']}] position {h['start']}: \\{h['command']}{'*' if h['starred'] else ''}"
            f"{{{h['title']}}}"
            + written
            + f"\n  first words under it: {tex_text(after)[:220]}"
        )
    return "\n".join(lines)


def normalize_ws(text: str) -> str:
    return " ".join(text.split())


ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def counter_value(part: str) -> int | None:
    """'6' -> 6, 'VI' -> 6, 'C' -> 3 (a single letter counts A=1), else None."""
    part = part.strip()
    if part.isdigit():
        return int(part)
    if part and all(c in ROMAN for c in part.upper()) and len(part) > 1 or part.upper() in ("I", "V", "X"):
        total = 0
        vals = [ROMAN[c] for c in part.upper()]
        for i, v in enumerate(vals):
            total += -v if i + 1 < len(vals) and vals[i + 1] > v else v
        return total
    if len(part) == 1 and part.isalpha():
        return ord(part.upper()) - 64
    return None


_ROMAN = r"M{0,3}(?:CM|CD|D?C{0,3})(?:XC|XL|L?X{0,3})(?:IX|IV|V?I{0,3})"
_PART = (r"(?:\d+|(?=[IVXLCDM])" + _ROMAN + r"(?![A-Za-z])|(?=[ivxlcdm])" + _ROMAN.lower()
         + r"(?![A-Za-z])|[A-Za-z](?![A-Za-z])|[A-Z]\d+)")
# a hand-typed number: "3", "4.1.", "IV", "A.2", "§ 1.", "\\S2", "(a)", "Appendix B", "S1"
LABEL_LIKE_RE = re.compile(
    r"^\(?\s*(?:(?:§|\\S|¶)\s*)*(?:(?:Appendix|Chapter|Part|Section|Annex|Supplement(?:ary)?)\s+)?"
    + _PART + r"(?:\s*[.\-–]\s*" + _PART + r")*\s*[.:)]?\s*$")


def label_like(label: str) -> bool:
    """True when a printed label looks like a number (digits, roman, a letter, §, 'Appendix X'):
    title words moved into the label of a starred heading are not a number."""
    return bool(LABEL_LIKE_RE.match(" ".join(label.split())))


def clean_label(label: str) -> str:
    return " ".join(label.split()).rstrip(". ").strip()


def label_parts(label: str) -> list[int] | None:
    core = re.sub(r"^[^\w]+", "", clean_label(label)).strip()  # drop a leading §, ¶ ...
    values = [counter_value(p) for p in core.split(".")] if core else []
    return values if values and all(v is not None for v in values) else None


def sequence_problems(decisions) -> list[str]:
    """A dotted label must start with its parent's number. At a given level, labels must
    either match `printed_label` verbatim (preserving an author's counter skip) or count
    1, 2, 3 ... without gaps."""
    problems = []
    rows = [d for d in decisions if d.role in ("section", "appendix") and clean_label(d.label)]
    parent_of = {}
    stack = []
    for d in decisions:
        while stack and stack[-1].level >= d.level:
            stack.pop()
        parent_of[d.id] = stack[-1] if stack else None
        stack.append(d)
    for d in rows:
        parts = label_parts(d.label)
        parent = parent_of.get(d.id)
        if parts and len(parts) > 1 and parent is not None:
            pparts = label_parts(parent.label)
            if pparts and parts[:-1] != pparts[-(len(parts) - 1):]:
                problems.append(f"{d.id}: label {d.label!r} does not start with its parent's number {parent.label!r}")
    by_level: dict[int, list] = {}
    for d in rows:
        if d.role == "section":
            by_level.setdefault(d.level, []).append(d)
    for level, items in by_level.items():
        if all(clean_label(d.printed_label) and clean_label(d.label) == clean_label(d.printed_label) for d in items):
            continue  # verbatim printed labels from the source are always accepted
        values = [(d, label_parts(d.label)) for d in items]
        values = [(d, p[-1]) for d, p in values if p]
        if len(values) < 2:
            continue
        whole = [v for _, v in values]
        whole_ok = all(b == a + 1 for a, b in zip(whole, whole[1:]))
        groups: dict = {}
        for d, v in values:
            groups.setdefault(id(parent_of.get(d.id)), []).append(v)
        grouped_ok = all(all(b == a + 1 for a, b in zip(g, g[1:])) for g in groups.values())
        if not (whole_ok or grouped_ok):
            problems.append(
                f"level-{level} labels {[d.label for d, _ in values]} do not count without gaps; "
                "give `label` the exact `printed_label` (without trailing stop) or an unbroken sequence")
    return problems


def _get(d, key):
    return d[key] if isinstance(d, dict) else getattr(d, key)


def _set(d, key, value):
    if isinstance(d, dict):
        d[key] = value
    else:
        setattr(d, key, value)


# Switches an author puts inside a heading to place it (\\section*{\\centering Proof of Lemma 1}):
# they print nothing, and JATS places titles itself.
TITLE_LAYOUT_RE = re.compile(
    r"^(?:\s*\\(?:centering|raggedright|raggedleft|noindent|normalsize|small|footnotesize|large|Large|LARGE|huge|Huge)"
    r"(?![A-Za-z])|\s*\\[vh]space\*?\s*\{[^{}]*\})+\s*")
TITLE_LAYOUT_END_RE = re.compile(r"(?:\s*\\(?:centering|raggedright|raggedleft|hfill|newline)(?![A-Za-z])|\s*\\[vh]space\*?\s*\{[^{}]*\})+\s*$")


def strip_title_layout(title: str) -> str:
    return TITLE_LAYOUT_END_RE.sub("", TITLE_LAYOUT_RE.sub("", title))


def verbatim_labels(decisions) -> list[str]:
    """Keep the author's printed section number verbatim in `label` (trailing stop removed)."""
    changed = []
    for d in decisions:
        pl = clean_label(_get(d, "printed_label"))
        if pl and _get(d, "label") != pl:
            changed.append(f"{_get(d, 'id')}: label {_get(d, 'label')!r} -> {pl!r}")
            _set(d, "label", pl)
    return changed


def clean_titles(decisions) -> list[str]:
    """Drop layout switches at the two ends of each title_latex; returns the ids changed."""
    changed = []
    for d in decisions:
        t = _get(d, "title_latex")
        new = strip_title_layout(t)
        if new != t and new.strip():
            _set(d, "title_latex", new)
            changed.append(_get(d, "id"))
    return changed


def repair_levels(decisions) -> list[str]:
    """Close skipped levels: a heading is at most one level below the heading it sits under
    (a \\paragraph straight under a \\section is level 3, not 4), and so are its own
    subheadings, shifted with it. Dropped headings are ignored. Mutates; returns what moved."""
    moved = []
    stack: list[tuple[int, int]] = []  # (level as given, level repaired)
    for d in decisions:
        if _get(d, "role") == "drop":
            continue
        given = _get(d, "level")
        while stack and stack[-1][0] >= given:
            stack.pop()
        fixed = stack[-1][1] + 1 if stack else 1
        fixed = min(given, fixed)
        if fixed != given:
            moved.append(f"{_get(d, 'id')}: level {given} -> {fixed}")
            _set(d, "level", fixed)
        stack.append((given, fixed))
    return moved


def level_depth_problems(decisions) -> list[str]:
    """A hierarchical label ("2.1", "A.3.2") has as many parts as levels below the top it
    sits at, so level minus label depth is one number for the whole paper, appendices
    included ("A.1" sits at the level of "2.1"). Counted on dotted labels and the headings
    they extend; a label that restarts under its parent ("I" / "A", chapter / "§ 1")
    says nothing about depth and is not counted."""
    rows = [d for d in decisions if _get(d, "role") in ("section", "appendix")]
    parts = {_get(d, "id"): label_parts(_get(d, "label")) if clean_label(_get(d, "label")) else None for d in rows}
    parent_of, stack = {}, []
    for d in decisions:
        if _get(d, "role") == "drop":
            continue
        while stack and _get(stack[-1], "level") >= _get(d, "level"):
            stack.pop()
        parent_of[_get(d, "id")] = stack[-1] if stack else None
        stack.append(d)
    counted = {}
    for d in rows:
        p = parts[_get(d, "id")]
        if not p or len(p) < 2:
            continue
        counted[_get(d, "id")] = d
        e = parent_of.get(_get(d, "id"))  # the heading this label extends: "2" over "2.1"
        q = parts.get(_get(e, "id")) if e is not None else None
        if q and len(q) < len(p) and q == p[:len(q)]:
            counted[_get(e, "id")] = e
    offsets: dict[int, list] = {}
    for i, d in counted.items():
        offsets.setdefault(_get(d, "level") - len(parts[i]), []).append(d)
    if len(offsets) < 2:
        return []
    main = max(offsets, key=lambda k: len(offsets[k]))
    odd = [f"{_get(d, 'id')} {_get(d, 'label')!r} at level {_get(d, 'level')}" for k, v in offsets.items() if k != main for d in v]
    return [f"heading levels do not match label depth: most labels sit at level = parts + {main} "
            f"(\"2.1\" at level {2 + main}), but {', '.join(odd)}; appendices count like sections "
            "(\"A.1\" at the level of \"2.1\"); give each heading the level its label shows"]


def make_check(headings: list[dict]):
    by_id = {h["id"]: h for h in headings}

    def check(reply: StructureReply) -> list[str]:
        problems = []
        for d in reply.headings:  # one style for every label: no trailing full stop
            d.label = clean_label(d.label)
        seen = [d.id for d in reply.headings]
        missing = [i for i in by_id if i not in seen]
        extra = [i for i in seen if i not in by_id]
        dup = sorted({i for i in seen if seen.count(i) > 1})
        if missing:
            problems.append(f"headings not answered: {', '.join(missing)}")
        if extra:
            problems.append(f"unknown heading ids: {', '.join(extra)}")
        if dup:
            problems.append(f"headings answered twice: {', '.join(dup)}")
        for d in reply.headings:
            h = by_id.get(d.id)
            if not h:
                continue
            if not 1 <= d.level <= 6:
                problems.append(f"{d.id}: level {d.level} outside 1..6")
            src_words = tex_words(h["title"])
            got_words = tex_words(d.printed_label) + tex_words(d.title_latex)
            if normalize_ws(d.title_latex) not in normalize_ws(h["title"]):
                problems.append(f"{d.id}: title_latex must be copied from the source title {h['title']!r}; got {d.title_latex!r}")
            # A hand-typed number is part of the source title, so label + title
            # must give back its words exactly. A generated number (\section)
            # is not, so the title alone must.
            expected = got_words if (h["starred"] or not d.printed_label.strip()) else tex_words(d.title_latex)
            if expected != src_words:
                lost = src_words - expected
                added = expected - src_words
                problems.append(
                    f"{d.id}: {'printed_label + title_latex' if h['starred'] else 'title_latex'} must hold exactly "
                    f"the words of the source title {h['title']!r}"
                    + (f"; missing {sorted(lost.elements())}" if lost else "")
                    + (f"; not in the source {sorted(added.elements())}" if added else "")
                )
            # words ignore math, so check the formulas separately: "$3$-graphs" must keep its $3$
            got_math = " ".join(d.printed_label.split() + d.title_latex.split())
            lost_math = [m.inner for m in scan_math(h["title"])
                         if normalize_ws(h["title"][m.start:m.end]) not in normalize_ws(got_math)]
            if lost_math and d.role != "drop":
                problems.append(f"{d.id}: title_latex dropped the formula(s) {lost_math} of the source title "
                                f"{h['title']!r}; keep every $...$ of the title")
            if h["starred"] and d.printed_label.strip() and not label_like(d.printed_label):
                problems.append(f"{d.id}: printed_label {d.printed_label!r} is not a number (digits, roman numeral, "
                                "letter, §, 'Appendix X'); title words belong in title_latex")
            if d.role == "drop" and not d.reason.strip():
                problems.append(f"{d.id}: role 'drop' needs a reason")
        repair_levels(reply.headings)  # a skipped level is repaired, not asked again
        verbatim_labels(reply.headings)  # preserve the author's printed section numbers verbatim
        problems += level_depth_problems(reply.headings)
        problems += sequence_problems(reply.headings)
        if reply.first_body_heading not in by_id:
            problems.append(f"first_body_heading {reply.first_body_heading!r} is not a heading id")
        else:
            role = {d.id: d.role for d in reply.headings}.get(reply.first_body_heading)
            if role == "drop":
                problems.append("first_body_heading cannot be a dropped heading")
        return problems

    return check



def refresh_offsets(cached: dict, headings: list[dict]) -> bool:
    """A cached reply stays valid when the source still has the same headings in the same order;
    their offsets are refreshed (`sources` may have changed the text before them, e.g. a TikZ
    drawing replaced by \\includegraphics). False: the headings changed, ask again."""
    old = cached.get("headings", [])
    if len(old) != len(headings):
        return False
    for o, h in zip(old, headings):
        if (o.get("command"), o.get("title")) != (h["command"], h["title"]):
            return False
        if "via" in o and "via" in h and o.get("via") != h.get("via"):
            return False
    for o, h in zip(old, headings):
        o["start"], o["end"] = h["start"], h["end"]
        for k in ("via", "prefix", "suffix", "runs_appendix"):
            if h.get(k):
                o[k] = h[k]
            else:
                o.pop(k, None)
    return True

def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    parser.add_argument("--update", action="store_true", help="ask again even if structure.json exists")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking-level", default=DEFAULT_THINKING, choices=THINKING_LEVELS)
    args = parser.parse_args()

    out = stage_dir(args.paper_id, "structure") / "structure.json"
    flat = need(stage_dir(args.paper_id, "sources", create=False) / "main_flat.tex", "sources").read_text(encoding="utf-8")
    digest = digest_forms.register_for_paper(args.paper_id)  # also: the document's code environments are verbatim
    preamble, body, _ = split_document(flat)
    found = find_headings(body, digest, flat=flat)
    unlocated = []
    unused = []
    headings = [h for h in found if "command" in h]
    for h in found:
        if "unlocated" in h:
            unlocated.extend(h["unlocated"])
    used_via = {h.get("via") for h in headings if h.get("via")}
    for row in (digest or {}).get("heading_commands") or []:
        name = row.get("name")
        if name and name not in used_via:
            unused.append(name)
    if out.exists() and not args.update:
        cached = read_json(out)
        if refresh_offsets(cached, headings):
            for m in repair_levels(cached.get("headings", [])):  # outputs written before the repair existed
                print(f"note: skipped heading level closed: {m}")
            for m in verbatim_labels(cached.get("headings", [])):
                print(f"note: section label restored to printed_label: {m}")
            for i in clean_titles(cached.get("headings", [])):
                print(f"note: layout switch removed from the title of {i}")
            write_json(out, cached)
            print(f"OK: {rel(out)} exists (use --update to ask again)")
            return 0
        print("note: the cached headings no longer match the source; asking again")
    if not headings:
        empty = {"headings": [], "first_body_heading": None, "notes": "no headings", "source_headings": []}
        if unlocated:
            empty["unlocated_heading_commands"] = unlocated
        if unused:
            empty["unused_heading_commands"] = unused
        write_json(out, empty)
        print("OK: no headings; the whole body is one section")
        return 0

    from src.llm import Degenerate, ModelFailed, ask

    from latex_digest import file_texts

    files_dir = stage_dir(args.paper_id, "sources", create=False) / "files"
    local_files = file_texts(flat, files_dir if files_dir.is_dir() else None)
    text = payload(preamble, body, headings, local_files=local_files or None, digest=digest)
    try:
        reply = ask(
            args.paper_id, item="paper", step=STEP, prompt_stage="structure",
            payload=text, schema=StructureReply, check=make_check(headings),
            model=args.model, thinking=args.thinking_level,
        )
    except Degenerate as error:
        print(f"FAILED: reply degenerated twice in {error.section}.{error.field} (call {error.call_id})", file=sys.stderr)
        return 1
    except ModelFailed as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    clean_titles(reply.headings)
    decisions = {d.id: d.model_dump() for d in reply.headings}
    payload_out = {
        "first_body_heading": reply.first_body_heading,
        "notes": reply.notes,
        "headings": [{**h, **decisions[h["id"]]} for h in headings],
    }
    if unlocated:
        payload_out["unlocated_heading_commands"] = unlocated
    if unused:
        payload_out["unused_heading_commands"] = unused
    write_json(out, payload_out)
    roles = {}
    for d in reply.headings:
        roles[d.role] = roles.get(d.role, 0) + 1
    print(f"OK: {len(headings)} headings ({', '.join(f'{v} {k}' for k, v in roles.items())}), "
          f"body starts at {reply.first_body_heading} -> {rel(out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
