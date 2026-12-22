#!/usr/bin/env python3
"""Tag every bibliography entry into JATS <mixed-citation> fields.

Entries come from `thebibliography` (written by hand, or the inlined .bbl).
Each entry's LaTeX is turned into plain text deterministically (pandoc), a
\\cite inside an entry becoming [[ref:KEY]]. The model then cuts that text into
consecutive segments, each with a field (surname, article-title, source,
year, ...) or none for punctuation.

The check that keeps the reference whole: the segments joined back together
must equal the entry's text **exactly**, character for character. The model
can only *label* the text, never change it.

Entries are sent in batches (default 20) concurrently.

Output: 06_references/references.json
"""

from __future__ import annotations

import argparse
import re
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Literal

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from pydantic import BaseModel, Field  # noqa: E402

from src.common import rel, DEFAULT_MODEL, PROJECT_ROOT, THINKING_LEVELS, need, stage_dir, write_json  # noqa: E402
from src import digest_forms  # noqa: E402
from src.citestyle import (  # noqa: E402
    CiteStyle, alpha_label, detect as detect_cite_style, disambiguate_year_labels,
    format_author_year, labels_from_element, natbib_parts,
)
from src.frontclean import fold_sort_key  # noqa: E402
from src.pandoc_ast import parse_latex, stringify  # noqa: E402
from src.bibtex import ARXIV_IN_TEXT, DOI_IN_TEXT  # noqa: E402
from src.texutil import CITE_COMMANDS, find_bibliography, find_env, read_arg, split_document  # noqa: E402

from src.config import thinking_for, workers_for  # noqa: E402
STEP = "references"
DEFAULT_THINKING = thinking_for(STEP)  # scripts/config.json
BATCH = 20
WORKERS = workers_for("references", 8)  # config.json concurrency.stages.references

FIELDS = (
    "surname", "given-names", "suffix", "prefix", "collab", "etal",
    "article-title", "chapter-title", "source", "trans-title", "trans-source",
    "part-title", "series", "edition", "year", "month", "day", "season", "volume",
    "issue", "fpage", "lpage", "page-range", "size", "elocation-id",
    "publisher-name", "publisher-loc", "conf-name", "conf-date", "conf-loc",
    "institution", "patent", "date-in-citation", "pub-id-doi", "pub-id-arxiv",
    "pub-id-isbn", "pub-id-pmid", "ext-link", "uri", "comment", "xref", "none",
)
PERSON_FIELDS = {"surname", "given-names", "suffix", "prefix"}
CITE_RE = re.compile(r"\\(" + "|".join(CITE_COMMANDS) + r")\*?\s*(?:\[[^\]]*\]\s*)*\{([^}]*)\}")
CITE_TEMPLATE = r"\\(@NAMES@)\*?\s*(?:\[[^\]]*\]\s*)*\{([^}]*)\}"


def cite_re():
    """CITE_RE for this paper: the static cite commands plus the verified model ones (src/facts.py)."""
    from src import facts
    return facts.compile_names(CITE_TEMPLATE, facts.cite_commands())


class Segment(BaseModel):
    text: str
    field: Literal[FIELDS]  # type: ignore[valid-type]
    person: int = Field(default=0, description="for name parts: 1 for the first person, 2 for the second, ...; else 0")
    role: Literal["author", "editor", "translator", "inventor", "none"] = "none"


class TaggedRef(BaseModel):
    key: str
    publication_type: Literal["journal", "book", "chapter", "confproc", "thesis", "preprint", "report", "patent", "webpage", "data", "software", "standard", "other"]
    language: str = Field(default="", description="ISO 639-1 code of the work's language when the entry says so (e.g. '[in Russian]' -> ru); else empty")
    segments: list[Segment]


class RefsReply(BaseModel):
    refs: list[TaggedRef]


def natbib_label(label: str, aysep: str = ", ") -> str:
    """natbib's \\bibitem[Short(Year)Long]: the reader sees "Short, Year", not the raw triple."""
    short, year, _full = natbib_parts(label)
    return format_author_year(short, year, aysep) if year else short


def _ref_label_fields(n: int, item: dict, style: CiteStyle) -> dict:
    author = item.get("author_label", "")
    year = item.get("year_label", "")
    full_author = item.get("full_author_label", "") or author
    printed = format_author_year(author, year, style.aysep) if (author and year) else (item.get("printed_label") or "")
    if style.mode in ("numeric", "super"):
        label = str(n)
    elif style.mode == "alpha":
        # the printed label ([Abe02]); never the raw \\bibitem option, which in natbib form is
        # "Smith(2001)Smith J." and not what the reader sees
        label = (item.get("printed_label") or alpha_label(item.get("element") or {}) or printed or str(n))
    else:
        label = printed or str(n)
    return {
        "label": label,
        "num": str(n),
        "author_label": author,
        "year_label": year,
        "full_author_label": full_author,
    }


def bib_entries(flat: str) -> list[dict]:
    _, body, _ = split_document(flat)
    env = find_bibliography(body)
    if not env:
        return []
    content = body[env[1]:env[2]]
    # drop the {widest-label} argument of \begin{thebibliography}
    _, start = read_arg(content, 0)
    items = []
    marks = list(re.finditer(r"\\bibitem\s*(\[[^\]]*\])?\s*\{([^}]*)\}", content))
    # the .bbl's fallback definitions (\def\burlalt#1#2{\href{#2}{#1}}, \def\urlprefix{URL })
    # print through; pandoc does not know them. \url and \href are hyperref's own.
    from src.texutil import collect_macros, expand_macros
    setup = content[:marks[0].start()] if marks else ""
    # the author's own macros too (\newcommand{\sll}{\it} used inside thebibliography: 1005.3002)
    bbl_macros = {k: v for k, v in {**collect_macros(flat)[0], **collect_macros(setup)[0]}.items()
                  if k not in ("url", "href")}
    for n, m in enumerate(marks):
        end = marks[n + 1].start() if n + 1 < len(marks) else len(content)
        raw_opt = (m.group(1) or "")[1:-1]
        short, year, full_author = natbib_parts(raw_opt)
        items.append({
            "key": m.group(2).strip(),
            "raw_opt": raw_opt,
            "printed_label": natbib_label(raw_opt) or None,
            "author_label": short,
            "year_label": year,
            "full_author_label": full_author,
            "latex": expand_macros(content[m.end():end].strip(), bbl_macros),
        })
    return items


def tight_href(latex: str) -> str:
    """\\href {url} {text} (natbib .bbl line breaks): pandoc fails on the spaces between the arguments."""
    out, pos = [], 0
    for m in re.finditer(r"\\href(?![A-Za-z])", latex):
        if m.start() < pos:
            continue
        url, i = read_arg(latex, m.end())
        text, j = read_arg(latex, i) if url is not None else (None, i)
        if text is None:
            continue
        out.append(latex[pos:m.start()] + "\\href{" + url + "}{" + text + "}")
        pos = j
    out.append(latex[pos:])
    return "".join(out)


def plain_texts(items: list[dict]) -> list[str]:
    """All entries' plain text in one pandoc run, \\cite turned into [[ref:KEY]]."""
    from src.bibtex import strip_tex_residue
    parts = []
    for n, item in enumerate(items):
        latex = cite_re().sub(lambda m: " ".join(f"XJATSREFKEY{k.strip()}XEND" for k in m.group(2).split(",")), item["latex"])
        latex = re.sub(r"\\newblock\b", " ", latex)
        latex = tight_href(latex)
        parts.append(f"XJATSBIBSEP{n:04d}\n\n{latex}\n\n")
    doc = "\\documentclass{article}\n\\begin{document}\n" + "".join(parts) + "\\end{document}\n"
    ast = parse_latex(doc)
    texts: list[list] = []
    for block in ast["blocks"]:
        plain = stringify(block)
        if re.fullmatch(r"XJATSBIBSEP\d{4}", plain.strip()):
            texts.append([])
            continue
        if texts:
            texts[-1].append(plain)
    out = []
    for chunks in texts:
        text = " ".join(" ".join(chunks).split())
        text = text.replace("\u00a0", " ").replace("\u2006", " ")
        text = re.sub(r"XJATSREFKEY(.+?)XEND", r"[[ref:\1]]", text)
        text = " ".join(strip_tex_residue([text])[0].split())  # \penalty0, \begingroup\urlstyle{rm}\Url{..}
        out.append(text)
    if len(out) != len(items):
        raise RuntimeError(f"plain-text split gave {len(out)} entries for {len(items)} bibitems")
    return out


def _bib_sort_key(entry: dict) -> tuple:
    """Author-year bibliography order: first surname, year, remaining surnames, title."""
    from src.bibtex import latex_to_text, split_names
    fields = entry.get("fields") or {}
    people = (entry.get("people") or {}).get("author")
    if people is None:
        people, _ = split_names(fields.get("author") or fields.get("editor") or "")
    surnames = [(p.get("surname") or p.get("collab") or "") for p in people or []]
    surnames = [s for s in surnames if s]
    year = fields.get("year") or (fields.get("date") or "")[:4]
    title = latex_to_text(fields.get("title") or "")
    first = fold_sort_key(surnames[0] if surnames else "")
    rest = tuple(fold_sort_key(s) for s in surnames[1:])
    return (first, str(year), rest, fold_sort_key(title))


def _sortify(text: str) -> str:
    """BibTeX's sortify: accents folded, lower case, hyphens and ties as spaces, other punctuation gone."""
    folded = fold_sort_key(text).replace("-", " ").replace("~", " ")
    return re.sub(r"[^\w\s]|_", "", folded)


def _entry_people(key: str, entry: dict) -> tuple[list[dict], bool]:
    from src.bibtex import element_from
    el = element_from(key, entry)
    return (el.get("authors") or el.get("editors") or []), bool(el.get("etal"))


def _plain_sort_key(key: str, entry: dict, abbreviate: bool = False) -> str:
    """plain.bst / abbrv.bst presort: every name "von Last  First" (abbrv: initials), then year, then
    title without a leading article; no name: the key field, else the citation key."""
    from src.bibtex import latex_to_text
    fields = entry.get("fields") or {}
    people, etal = _entry_people(key, entry)
    names = []
    for p in people:
        if p.get("collab"):
            names.append(_sortify(p["collab"]))
            continue
        given = p.get("given") or ""
        if abbreviate:
            given = " ".join(w[0] for w in re.split(r"[\s.~-]+", given) if w)
        bits = [_sortify(p.get("surname") or "")]
        if given:
            bits.append(_sortify(given))
        if p.get("suffix"):
            bits.append(_sortify(p["suffix"]))
        names.append("  ".join(bits))
    if etal:
        names.append("et al")
    who = "   ".join(names) if names else _sortify(latex_to_text(fields.get("key") or key))
    year = _sortify(fields.get("year") or (fields.get("date") or "")[:4])
    title = re.sub(r"^(?:a|an|the)\s+", "", _sortify(latex_to_text(fields.get("title") or "")))
    return f"{who}    {year}    {title}"


def bib_alpha_label(key: str, entry: dict) -> str:
    """alpha.bst's label: one author -> first three letters of the last name ("Abe"; a von part gives
    its initials, "vdW"); 2-4 authors -> their initials ("AB"); more, or "and others" -> three initials
    and "+"; then the last two digits of the year (Abe02, ABC+10, Alp03 for {Alphabet Collaboration})."""
    from src.bibtex import latex_to_text
    fields = entry.get("fields") or {}
    people, etal = _entry_people(key, entry)

    def initials(p: dict) -> str:
        if p.get("collab"):
            return p["collab"][:1]
        return "".join(w[0] for w in (p.get("surname") or "").split() if w)

    if not people:
        names = latex_to_text(fields.get("key") or key)[:3]
    elif len(people) == 1 and not etal:
        p = people[0]
        names = initials(p)
        if len(names) < 2:
            last = p.get("collab") or " ".join(w for w in (p.get("surname") or "").split() if not w[:1].islower())
            names = (last or p.get("surname") or "")[:3]
    else:
        shown = people[:3] if len(people) > 4 else people
        names = "".join(initials(p) for p in shown) + ("+" if len(people) > 4 or etal else "")
    year = re.sub(r"\W", "", latex_to_text(fields.get("year") or (fields.get("date") or "")[:4]))
    return names + year[-2:]


def bib_order(entries: list[tuple[str, dict]], order: str, bst: str) -> list[tuple[str, dict]]:
    """.bib entries in the order BibTeX prints them for a known style (review 5.5)."""
    if order == "alpha":
        return sorted(entries, key=lambda kv: (_sortify(bib_alpha_label(*kv)), _plain_sort_key(*kv)))
    if order == "sorted":
        from src.citestyle import ABBREVIATED_BST
        return sorted(entries, key=lambda kv: _plain_sort_key(*kv, abbreviate=bst in ABBREVIATED_BST))
    return entries


def alpha_labels(entries: list[tuple[str, dict]]) -> dict[str, str]:
    """key -> printed alpha label, with a, b, ... when two sorted entries get the same label (Abe02a)."""
    base = {k: bib_alpha_label(k, e) for k, e in entries}
    out = {}
    for k, _e in entries:
        same = [k2 for k2, _ in entries if base[k2] == base[k]]
        out[k] = base[k] + (chr(ord("a") + same.index(k)) if len(same) > 1 else "")
    return out


def _structured_ref(n: int, key: str, entry: dict, origin: str, style: CiteStyle,
                    printed: str = "") -> dict:
    from src.bibtex import element_from
    el = element_from(key, entry)
    short, year, full = labels_from_element(el)
    if printed:  # an alpha label is the printed label itself, as for \bibitem[Abe02] (natbib_parts)
        short, year, full = printed, "", ""
    item = {
        "key": key, "id": f"r{n}", "from": origin, "element": el, "raw": entry,
        "author_label": short, "year_label": year, "full_author_label": full,
        "printed_label": printed or (format_author_year(short, year, style.aysep) if (short and year) else ""),
    }
    item.update(_ref_label_fields(n, item, style))
    return item


def structured_refs(pid: str, flat: str, style: CiteStyle | None = None) -> list[dict]:
    """biblatex .bbl (printed order), else .bib (cited keys; author-year styles sorted)."""
    from src.bibtex import parse_bib, parse_biblatex_bbl
    from src.common import read_json

    src = stage_dir(pid, "sources", create=False)
    meta = read_json(src / "sources.json")
    files = src / "files"
    if style is None:
        style = detect_cite_style(flat, files if files.is_dir() else None, [])
    _, body, _ = split_document(flat)
    cited = []
    for m in cite_re().finditer(body):
        for k in m.group(2).split(","):
            k = k.strip()
            if k and k not in cited:
                cited.append(k)
    entries: list[tuple[str, dict]] = []
    origin = ""
    from_bib = False
    for name in meta.get("biblatex_bbl", []):
        entries = parse_biblatex_bbl((files / name).read_text(encoding="utf-8", errors="replace"))
        origin = name
        break
    if not entries and meta.get("bib_files"):
        allbib = {}
        for name in meta["bib_files"]:
            allbib.update(parse_bib((files / name).read_text(encoding="utf-8", errors="replace")))
        nocite_all = re.search(r"\\nocite\s*\{\*\}", body)
        keys = list(allbib) if nocite_all else [k for k in cited if k in allbib]
        entries = [(k, allbib[k]) for k in keys]
        origin = ", ".join(meta["bib_files"])
        from_bib = True
    if not entries:  # amsrefs: \bib{key}{type}{..} in a .bbl/.ltb database (\bibselect) or inline in a biblist
        from src.bibtex import parse_amsrefs
        pool, names = [], []
        for path in sorted(files.glob("*.bbl")) + sorted(files.glob("*.ltb")):
            found = parse_amsrefs(path.read_text(encoding="utf-8", errors="replace"))
            if found:
                pool += found
                names.append(path.name)
        inline = parse_amsrefs(body)
        if inline:
            pool += inline
            names.append("biblist")
        seen = set()
        for key, entry in pool:
            if key in cited and key not in seen:
                seen.add(key)
                entries.append((key, entry))
        origin = ", ".join(names)
    printed: dict[str, str] = {}
    if from_bib and entries:
        from src.citestyle import bib_style, bst_order
        order = bst_order(flat)
        if style.mode == "authoryear" and order != "citation":
            entries = sorted(entries, key=lambda kv: _bib_sort_key(kv[1]))
        elif order in ("alpha", "sorted"):
            entries = bib_order(entries, order, bib_style(flat))
        elif order is None and style.mode == "alpha":
            entries = bib_order(entries, "alpha", "")
        if style.mode == "alpha":
            printed = alpha_labels(entries)
    elif style.mode == "alpha" and entries:
        # biblatex alphabetic: \field{labelalpha}{Abe02} + \field{extraalpha}{1} -> Abe02a
        from src.bibtex import latex_to_text
        for key, entry in entries:
            f = entry.get("fields") or {}
            if f.get("labelalpha"):
                extra = f.get("extraalpha") or ""
                printed[key] = latex_to_text(f["labelalpha"]) + (
                    chr(ord("a") + int(extra) - 1) if extra.isdigit() and int(extra) > 0 else "")
    refs = [_structured_ref(n, key, entry, origin, style, printed.get(key, ""))
            for n, (key, entry) in enumerate(entries, start=1)]
    if style.mode == "authoryear":
        disambiguate_year_labels(refs)
        for n, ref in enumerate(refs, start=1):
            ref.update(_ref_label_fields(n, ref, style))
    return refs


def subset_retry_keys(problems: list[str], batch_keys: set[str]) -> set[str] | None:
    """Keys named by `key: ...` problems only. None = a chunk-level failure (full re-ask).

    Missing, duplicate, and keyed field problems all use `key: …`. An unknown extra
    key is dropped in `make_check` (not a problem). If the subset is the whole batch,
    the caller still re-asks the chunk.
    """
    found: set[str] = set()
    for p in problems:
        if p.startswith("advice:"):
            continue
        # the batch's own keys, not a key pattern: real keys start with digits and hold + & / . :
        # (ADS bibcodes 2019ApJ...882L..12S, 1998A&A...331..L41S; Smith+2019); the longest wins
        # when one key is a prefix of another ("a" and "a: b")
        key = max((k for k in batch_keys if p.startswith(k + ": ")), key=len, default=None)
        if key is None:
            return None
        found.add(key)
    return found or None


# A printed year in an entry's text: 1500-2099, not part of a longer number, a page or year range,
# an arXiv id or a DOI (review 2026-12-14 R12: \d{4} also matched pages "1234-1240", "12345", "1706.03762")
YEAR_IN_TEXT = re.compile(r"(?<![\d.\-\u2013\u2014/])(1[5-9]\d\d|20\d\d)(?!\d|[.\-\u2013\u2014/]\d)")


def make_check(batch: list[dict]):
    texts = {item["key"]: item["text"] for item in batch}

    def check(reply: RefsReply) -> list[str]:
        problems = []
        # Extra keys not in this batch are dropped; missing/duplicate batch keys
        # are `key: …` so subset_retry_keys can retry only those entries.
        got = [r.key for r in reply.refs if r.key in texts]
        for key in texts:
            n = got.count(key)
            if n == 0:
                problems.append(f"{key}: missing from the reply")
            elif n != 1:
                problems.append(f"{key}: appears more than once")
        for r in reply.refs:
            if r.key not in texts:
                continue
            joined = "".join(s.text for s in r.segments)
            if joined != texts[r.key]:
                i = next((k for k, (a, b) in enumerate(zip(joined, texts[r.key])) if a != b), min(len(joined), len(texts[r.key])))
                problems.append(
                    f"{r.key}: segments joined do not equal the entry text; first difference at character {i}: "
                    f"expected {texts[r.key][max(0, i - 20):i + 30]!r}, got {joined[max(0, i - 20):i + 30]!r}"
                )
            for s in r.segments:
                if (s.field in PERSON_FIELDS) != (s.person > 0):
                    if s.person > 0:
                        problems.append(f"{r.key}: segment {s.text!r} has field {s.field} with person {s.person}; only name parts "
                                        f"(surname, given-names, suffix, prefix) carry a person number - give it person 0"
                                        + (" (a collab is a group author and takes person 0)" if s.field == "collab" else ""))
                    else:
                        problems.append(f"{r.key}: segment {s.text!r} is a name part ({s.field}) and needs the person number "
                                        f"(1 for the first name in the list, 2 for the second, ...)")
                if s.field == "xref" and not re.fullmatch(r"\[\[ref:[^\]]+\]\]", s.text):
                    problems.append(f"{r.key}: field xref is only for a whole [[ref:KEY]] segment, not {s.text!r}")
                if "[[ref:" in s.text and s.field != "xref":
                    problems.append(f"{r.key}: [[ref:...]] must be its own segment with field xref")
                if s.field == "surname" and re.search(r"[,;]|\b[A-ZÀ-ÖØ-ÞА-Я]\.", s.text):
                    problems.append(f"{r.key}: surname segment {s.text!r} holds more than the surname; "
                                    "split it into surname, the ', ' between (none) and given-names, all with the same person number")
                if s.field in ("series", "source", "publisher-name", "conf-name", "institution") and \
                        not any(x.field == "publisher-loc" for x in r.segments):
                    tail = re.search(r",\s*([A-ZÀ-ÖØ-ÞА-Я][\w\-]+(?:[ -][A-ZÀ-ÖØ-ÞА-Я][\w\-]+)?)\s*$", s.text)
                    if tail:
                        problems.append(f"advice: {r.key}: {s.field} {s.text!r} ends with {tail.group(1)!r}; if that is "
                                        "a place, make it its own publisher-loc (or conf-loc) segment with the ', ' as none")
                if s.field == "given-names" and re.search(r"[,;]", s.text):
                    problems.append(f"{r.key}: given-names segment {s.text!r} holds more than one name part")
                if s.field == "year" and not re.search(r"\d{4}", s.text):
                    problems.append(f"{r.key}: year segment {s.text!r} has no 4-digit year")
                if s.field == "article-title":
                    t = s.text.strip()
                    if t and re.fullmatch(r"(?:\d{4}[a-z]?|\d+)", t):
                        problems.append(f"{r.key}: article-title segment {s.text!r} is only a year or volume")
                if s.field != "none" and not s.text.strip():
                    problems.append(f"{r.key}: empty {s.field} segment")
            years = YEAR_IN_TEXT.findall(texts[r.key])
            if len(set(years)) == 1:
                year_joined = "".join(s.text for s in r.segments if s.field == "year")
                if year_joined and years[0] not in year_joined:
                    problems.append(
                        f"{r.key}: year segment {year_joined!r} is not the entry's year {years[0]}"
                    )
        return problems

    return check


def clean_segments(segments: list[dict], aliases: dict[str, str] | None = None) -> list[dict]:
    """A tagged entry without the TeX left in its plain text (see strip_tex_residue).

    The pieces are cleaned in order (a brace opened in one is closed in a later
    one), runs of blanks become one blank across pieces as in plain_texts, and a
    piece left empty is dropped, so the pieces still join to the entry's text."""
    from src.bibtex import strip_tex_residue
    texts = strip_tex_residue([s["text"] for s in segments], aliases)
    out: list[dict] = []
    blank = True  # at the start: drop leading blanks
    for seg, text in zip(segments, texts):
        text = re.sub(r"\s+", " ", text)
        if blank:
            text = text.lstrip(" ")
        if not text:
            continue
        blank = text.endswith(" ")
        out.append({**seg, "text": text})
    while out and out[-1]["text"].endswith(" "):
        out[-1] = {**out[-1], "text": out[-1]["text"].rstrip(" ")}
        if not out[-1]["text"]:
            out.pop()
    return out


_ID_FIELDS = {"source", "comment", "none", "elocation-id"}


def _only_punct(text: str) -> bool:
    return bool(text) and not re.search(r"[A-Za-z0-9]", text)


def _extract_prefixed_id(segments: list[dict], pattern, id_field: str, validate=None) -> list[dict]:
    """Split the first prefixed identifier of this type out of source/comment/none/elocation-id."""
    if any(s.get("field") == id_field for s in segments):
        return segments
    for i, seg in enumerate(segments):
        if seg.get("field") not in _ID_FIELDS:
            continue
        m = pattern.search(seg.get("text") or "")
        if not m:
            continue
        ident = m.group(2)
        if validate is not None and not validate(ident):
            continue
        before, prefix, after = seg["text"][:m.start()], m.group(1), seg["text"][m.end():]
        if before.endswith(" ") or before.endswith("\t"):
            stripped = before.rstrip(" ")
            prefix = before[len(stripped):] + prefix
            before = stripped
        extra = {k: v for k, v in seg.items() if k not in ("text", "field")}
        none_extra = {**extra, "person": 0, "role": "none"}
        parts: list[dict] = []
        if before:
            parts.append({**seg, "text": before, "field": "none" if _only_punct(before) else seg["field"]})
        parts.append({**none_extra, "text": prefix, "field": "none"})
        parts.append({**none_extra, "text": ident, "field": id_field})
        if after:
            field = seg["field"] if re.search(r"[A-Za-z]", after) else "none"
            parts.append({**seg, "text": after, "field": field})
        return segments[:i] + parts + segments[i + 1:]
    return segments


# The whole text of a pub-id segment is a prefixed identifier: the model tags the
# printed "https://doi.org/10.1038/x" or "arXiv:1708.01044" as one pub-id, but the
# <pub-id> element holds the bare id (assemble prints a "https://..." value as plain
# text, so the id would stay outside any <pub-id>).
_PUB_ID_PREFIX = {
    "pub-id-doi": re.compile(r"(?i)((?:https?://)?(?:dx\.)?doi\.org/|doi:?\s*)(10\.\d{4,9}/\S+)"),
    "pub-id-arxiv": ARXIV_IN_TEXT,
}


_DOI_SHAPE = re.compile(r"10\.\d{4,9}/")
_TRAILING_DOI = re.compile(r"(10\.\d{4,9}/\S+)$")


def unprefix_pub_ids(segments: list[dict]) -> list[dict]:
    """A pub-id segment whose text is prefix + id becomes a plain prefix + the bare pub-id.

    A pub-id-doi segment that is not a bare DOI but ends with exactly one valid DOI is split the
    same way, whatever the text before it: 1801 rerun6 tagged the paper's own typo
    "https:/doi.org/10.1007/978-3-540-88702-7" (one slash) whole, the known-prefix pattern did not
    match, and assemble printed the DOI outside any <pub-id>. The joined text never changes."""
    from assemble import is_doi
    out: list[dict] = []
    for seg in segments:
        pattern = _PUB_ID_PREFIX.get(seg.get("field"))
        text = seg.get("text") or ""
        m = pattern.fullmatch(text) if pattern is not None else None
        extra = {k: v for k, v in seg.items() if k not in ("text", "field")}
        if m and (seg["field"] != "pub-id-doi" or is_doi(m.group(2))):
            out.append({**extra, "person": 0, "role": "none", "text": m.group(1), "field": "none"})
            out.append({**seg, "text": m.group(2)})
            continue
        if seg.get("field") == "pub-id-doi" and not is_doi(text) and len(_DOI_SHAPE.findall(text)) == 1:
            t = _TRAILING_DOI.search(text)
            if t and t.start() > 0 and is_doi(t.group(1)):
                out.append({**extra, "person": 0, "role": "none", "text": text[:t.start()], "field": "none"})
                out.append({**seg, "text": t.group(1)})
                continue
        out.append(seg)
    return out


def split_identifiers(segments: list[dict]) -> list[dict]:
    """Move a prefixed arXiv id / DOI out of source/comment/none/elocation-id into a pub-id.

    Join of segment texts is unchanged; on any mismatch the input is returned as is.
    Only the first id of each type is split (PMC: one pub-id per type)."""
    original = "".join(s.get("text", "") for s in segments)
    from assemble import is_doi
    out = unprefix_pub_ids([dict(s) for s in segments])
    out = _extract_prefixed_id(out, ARXIV_IN_TEXT, "pub-id-arxiv")
    out = _extract_prefixed_id(out, DOI_IN_TEXT, "pub-id-doi", validate=is_doi)
    if "".join(s.get("text", "") for s in out) != original:
        return segments
    return out


def refresh_cached(pid: str, out: Path) -> tuple[int, int, int]:
    """Re-read what is deterministic in a kept references.json; returns (labels, texts) changed.

    The model only labels pieces of the text. The printed label (read from
    \\bibitem[..]), the citation style and the plain text are ours, so a reply kept
    from an older run must not keep an older reading of them ("Goodfellow \\em et al., 2013c",
    "7\\penalty0 (Nov)"). Rewritten only when the source's entries are the same
    keys in the same order; the pieces still join to the text exactly."""
    from src.bibtex import single_word_aliases
    from src.common import read_json
    from src.texutil import collect_macros
    data = read_json(out)
    refs = data.get("refs") or []
    src_dir = stage_dir(pid, "sources", create=False)
    flat_path = src_dir / "main_flat.tex"
    files_dir = src_dir / "files"
    if not flat_path.exists():
        return 0, 0, 0
    flat = flat_path.read_text(encoding="utf-8")
    if not refs or any(r.get("element") for r in refs):
        style = detect_cite_style(flat, files_dir if files_dir.is_dir() else None, [])
        structured = structured_refs(pid, flat, style)
        changed = int(data.get("cite_style") != style.to_dict())
        data["cite_style"] = style.to_dict()
        if structured and (not refs or {r.get("key") for r in refs} == {s["key"] for s in structured}):
            old = {r.get("key"): r for r in refs}
            labels = 0
            compare = ("id", "label", "num", "author_label", "year_label", "full_author_label", "element")
            for s in structured:
                prev = old.get(s["key"], {})
                changed_fields = [k for k in compare if prev.get(k) != s.get(k)]
                if changed_fields:
                    labels += 1
                    print(
                        f"WARNING: stale references.json for {s['key']}: "
                        f"{', '.join(changed_fields)} changed "
                        f"(re-derived from the source, no model call)",
                        flush=True,
                    )
            if labels or [r.get("key") for r in refs] != [s["key"] for s in structured]:
                data["refs"] = structured
                changed += labels or 1
        else:
            for n, ref in enumerate(refs, start=1):
                if ref.get("num") != str(n):
                    ref["num"] = str(n)
                    changed += 1
        if changed:
            write_json(out, data)
        return changed, 0, 0
    items = bib_entries(flat)
    if [i["key"] for i in items] != [r.get("key") for r in refs]:
        return 0, 0, 0
    style = detect_cite_style(flat, files_dir if files_dir.is_dir() else None, items)
    style_changed = data.get("cite_style") != style.to_dict()
    data["cite_style"] = style.to_dict()
    aliases = single_word_aliases(collect_macros(flat)[0])
    labels = texts = ids = 0
    for n, (item, ref) in enumerate(zip(items, refs), start=1):
        lf = _ref_label_fields(n, item, style)
        if any(ref.get(k) != v for k, v in lf.items()):
            ref.update(lf)
            labels += 1
        segs = ref.get("segments") or []
        if segs and "".join(s["text"] for s in segs) == ref.get("text"):
            cleaned = clean_segments(segs, aliases)
            text = "".join(s["text"] for s in cleaned)
            if text != ref["text"]:
                ref["segments"], ref["text"] = cleaned, text
                texts += 1
                segs = cleaned
            split = split_identifiers(ref.get("segments") or segs)
            if split != (ref.get("segments") or segs):
                ref["segments"] = split
                ids += 1
    if style_changed or labels or texts or ids:
        write_json(out, data)
    return labels + int(style_changed and not labels), texts, ids


TAGGED_FIELDS = ("publication_type", "language", "segments")  # what the model decided for an entry


def reusable_tagged(refs: list[dict], items: list[dict]) -> dict[str, dict]:
    """Earlier tagged entries that may be kept: same key AND same entry text (review 5.7: an edited
    .bbl entry kept its old segments, which no longer spelled its text). Only the model's decisions
    are kept; id, label and text are always today's, so a partial rerun cannot repeat an rN id."""
    texts = {item["key"]: item.get("text") for item in items}
    out = {}
    for r in refs:
        key = r.get("key")
        segs = r.get("segments") or []
        if (not key or r.get("untagged") or key not in texts or r.get("text") != texts[key]
                or "".join(x.get("text", "") for x in segs) != texts[key]):
            continue
        out[key] = {k: r[k] for k in TAGGED_FIELDS if k in r}
    return out


def stale_entries(flat: str, refs: list[dict]) -> list[str]:
    """Keys of today's thebibliography entries a kept references.json cannot answer for (new key, or
    a changed text); ["(entry order)"] when only the order changed. [] for structured references."""
    if any(r.get("element") for r in refs):
        return []
    items = bib_entries(flat)
    if not items:
        return []
    for item, text in zip(items, plain_texts(items)):
        item["text"] = text
    kept = reusable_tagged(refs, items)
    stale = [i["key"] for i in items if i["key"] not in kept]
    if not stale and [r.get("key") for r in refs] != [i["key"] for i in items]:
        stale = ["(entry order)"]
    return stale


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    parser.add_argument("--update", action="store_true")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking-level", default=DEFAULT_THINKING, choices=THINKING_LEVELS)
    parser.add_argument("--batch", type=int, default=BATCH)
    parser.add_argument("--workers", type=int, default=WORKERS)
    args = parser.parse_args()
    digest_forms.register_for_paper(args.paper_id)  # texutil: the document's own code environments are verbatim

    out = stage_dir(args.paper_id, "references") / "references.json"
    src_dir = stage_dir(args.paper_id, "sources", create=False)
    files_dir = src_dir / "files"
    existing_refs: list[dict] = []
    if out.exists() and not args.update:
        from src.common import read_json
        existing_refs = read_json(out).get("refs") or []
        stale: list[str] = []
        if not any(r.get("untagged") for r in existing_refs):
            labels, texts, ids = refresh_cached(args.paper_id, out)
            existing_refs = read_json(out).get("refs") or []
            stale = stale_entries(need(src_dir / "main_flat.tex", "sources").read_text(encoding="utf-8"), existing_refs)
            if stale:
                print(f"note: {len(stale)} bibliography entr{'y' if len(stale) == 1 else 'ies'} changed since the "
                      f"kept reply ({', '.join(stale[:5])}{', ...' if len(stale) > 5 else ''}); tagging again")
        if not stale and not any(r.get("untagged") for r in existing_refs):
            bits = []
            if labels:
                bits.append(f"{labels} printed label(s)")
            if texts:
                bits.append(f"{texts} entry text(s)")
            if ids:
                bits.append(f"{ids} identifier(s)")
            print(f"OK: {rel(out)} exists (use --update to ask again)"
                  + (f"; re-read from the source (no model call): {', '.join(bits)}" if bits else ""))
            return 0
    flat = need(src_dir / "main_flat.tex", "sources").read_text(encoding="utf-8")
    items = bib_entries(flat)
    style = detect_cite_style(flat, files_dir if files_dir.is_dir() else None, items)
    if not items:
        structured = structured_refs(args.paper_id, flat, style)
        if structured:
            write_json(out, {"cite_style": style.to_dict(), "refs": structured})
            print(f"OK: {len(structured)} references read from {structured[0]['from']} (structured; no model call) -> {rel(out)}")
            return 0
        write_json(out, {"cite_style": style.to_dict(), "refs": [], "note": "no thebibliography, .bbl or .bib in the source"})
        print("OK: no bibliography in the source")
        return 0
    for item, text in zip(items, plain_texts(items)):
        item["text"] = text
    existing_tagged = reusable_tagged(existing_refs, items)
    keys = {item["key"] for item in items}

    from src.llm import Degenerate, ModelFailed, ask

    batches = [items[i:i + args.batch] for i in range(0, len(items), args.batch)]
    results: dict[str, dict] = dict(existing_tagged)
    failures = []

    def _payload(entries: list[dict]) -> str:
        return ("Bibliography entries (key, text):\n" + "\n".join(
            f"[{item['key']}] {item['text']}" for item in entries
        ) + "\n\nKeys of all entries in this paper (for [[ref:KEY]]): " + ", ".join(sorted(keys)))

    def run(n: int, batch: list[dict]):
        if all(item["key"] in results for item in batch):
            return None
        batch_keys = {item["key"] for item in batch}

        def only_some_entries(_reply: RefsReply, problems: list[str]) -> bool:
            """A rejected chunk whose problems name only some of its entries: ask those again on
            their own now, not after the whole chunk was re-sent max_attempts times (R10)."""
            bad = subset_retry_keys(problems, batch_keys)
            return bool(bad) and len(bad) < len(batch)

        try:
            return ask(
                args.paper_id, item=f"refs_{n:02d}", step=STEP, prompt_stage="references",
                payload=_payload(batch), schema=RefsReply, check=make_check(batch),
                model=args.model, thinking=args.thinking_level, context={"refs_chunk": n, "entries": len(batch)},
                stop_early=only_some_entries,
            )
        except ModelFailed as error:
            failed = error.reply
            if failed is None:
                raise
            problems = [p for p in make_check(batch)(failed) if not p.startswith("advice:")]
            bad = subset_retry_keys(problems, batch_keys)
            if not bad:
                raise
            subset = [item for item in batch if item["key"] in bad]
            if not subset or len(subset) >= len(batch):
                raise
            fix = ask(
                args.paper_id, item=f"refs_{n:02d}_fix", step=STEP, prompt_stage="references",
                payload=_payload(subset), schema=RefsReply, check=make_check(subset),
                model=args.model, thinking=args.thinking_level,
                context={"refs_chunk": n, "entries": len(subset), "subset_retry": True},
            )
            by_key = {r.key: r for r in failed.refs if r.key in batch_keys}
            for r in fix.refs:
                if r.key in bad:  # the fix answers for its own entries only
                    by_key[r.key] = r
            merged = RefsReply(refs=[by_key[item["key"]] for item in batch if item["key"] in by_key])
            leftover = [p for p in make_check(batch)(merged) if not p.startswith("advice:")]
            if leftover:
                raise ModelFailed(f"refs_{n:02d}: subset retry still has problems: {leftover[0]}")
            return merged

    with ThreadPoolExecutor(max_workers=max(1, args.workers)) as pool:
        futures = {pool.submit(run, n, b): n for n, b in enumerate(batches, start=1)}
        for future in as_completed(futures):
            n = futures[future]
            try:
                reply = future.result()
                if reply is None:
                    continue
                # only this chunk's own keys: make_check ignores a reply's extra keys, so storing them
                # let one chunk overwrite another chunk's entry in as_completed order (R2)
                own = {item["key"] for item in batches[n - 1]}
                mine = [r for r in reply.refs if r.key in own]
                for r in mine:
                    results[r.key] = r.model_dump()
                print(f"  refs_{n:02d}: {len(mine)} entries tagged")
            except Degenerate as error:
                print(f"FAILED: reply degenerated twice in {error.section}.{error.field} (call {error.call_id})", file=sys.stderr)
                return 1
            except ModelFailed as error:
                failures.append(str(error))
                print(f"  refs_{n:02d}: FAILED {error}")

    refs = []
    for n, item in enumerate(items, start=1):
        tagged = results.get(item["key"])
        rec = {
            "key": item["key"], "id": f"r{n}", **_ref_label_fields(n, item, style),
            "latex": item["latex"], "text": item["text"],
            **({k: v for k, v in tagged.items() if k in TAGGED_FIELDS} if tagged else
               {"publication_type": "other", "language": "", "segments": [{"text": item["text"], "field": "none", "person": 0, "role": "none"}], "untagged": True}),
        }
        if rec.get("segments"):
            rec["segments"] = split_identifiers(rec["segments"])
        refs.append(rec)
    write_json(out, {"cite_style": style.to_dict(), "refs": refs})
    print(f"{'OK' if not failures else 'PARTIAL'}: {len(refs)} references, {len(results)} tagged"
          f"{f', {len(refs) - len(results)} kept untagged (text intact)' if failures else ''} -> {rel(out)}")
    return 0 if not failures else 1


if __name__ == "__main__":
    sys.exit(main())
