"""Content-integrity helpers.

CP1 ships a small reference oracle for CHK-05 / FIX-14h / CHK-13, plus the
Excuse-reason literals that later checkpoints (FIX-14a / CHK-00) will grow into
the full source_stream module. CP3b adds Tok/Excuse/Report, source_stream (S-1..S-6), xml_stream, allowlist (Table A), diff.
"""

from __future__ import annotations

import copy
import functools
import re
import unicodedata
from collections import Counter
from enum import Enum
from pathlib import Path
from typing import Iterable

from src.float_counters import subfloat_continues, subfloat_style
from src.script_marks import is_jats_script_mark
from src.texutil import LOGOS, WORD_RE, grouped_emails, render_logos, skip_ws, tex_text, words
from src.typeset import printed_flat

# Fields whose TeX contributes source words for a structured bibliography entry.
REF_SOURCE_FIELDS = (
    "author", "editor", "title", "journal", "journaltitle", "booktitle",
    "volume", "number", "pages", "year", "publisher",
)


class ExcuseReason(str, Enum):
    """Closed reason set: FIX-14a unused classes + Table A allowlist rows (CHK-00/01/03)."""

    # FIX-14a / CHK-03 (removal / unused)
    DEAD_CODE = "dead-code"
    LAYOUT_ARG = "layout-arg"
    HEADING_WORD = "heading-word"
    MARKER = "marker"
    COMMAND = "command"
    HELD_DUPLICATE = "held-duplicate"
    FLOAT_CAPTION = "float-caption"
    # Table A (CHK-01 allowlist; equality / closed list against named artefact)
    LABEL_WORD = "label-word"
    REF_LABEL = "ref-label"
    XREF_LABEL = "xref-label"
    AUTOREF_NAME = "autoref-name"
    CITET_AUTHOR = "citet-author"
    STATEMENT_LABEL = "statement-label"
    ALGORITHMIC_KEYWORD = "algorithmic-keyword"
    GENERATED_HEADING = "generated-heading"
    META_NAME = "meta-name"
    PRINTED_DATE = "printed-date"
    ORCID_URI = "orcid-uri"
    JOURNAL_META = "journal-meta"
    FUNDING_FROM_ACK = "funding-from-ack"
    REF_IDENTIFIER = "ref-identifier"
    STRUCTURED_COPY = "structured-copy"
    DEDUP_FRONT = "dedup-front"
    MACRO_EXPANSION = "macro-expansion"


# Closed heading-word set for FIX-14a / CHK-03 (≤2 tokens, all members).
HEADING_WORDS = {
    "abstract", "contents", "keywords", "and", "orcid", "references",
    "acknowledgements", "acknowledgment", "acknowledgments", "appendix",
    "bibliography", "introduction", "conclusion", "conclusions",
}

# Layout commands whose arguments are never content (layout-arg class).
LAYOUT_CMDS = {
    "spacingset", "vspace", "hspace", "vskip", "hskip", "kern", "mkern", "mskip",
    "setlength", "addtolength", "settowidth", "settoheight", "settodepth",
    "enlargethispage", "linespread", "fontsize", "selectfont", "bstctlcite",
    "setcounter", "addtocounter", "stepcounter", "newpage", "clearpage",
    "pagebreak", "linebreak", "nolinebreak", "bigskip", "medskip", "smallskip",
}

MARKER_RE = re.compile(
    r"^[\d\s,;:.*†‡§¶\|/\-–—\*′″]+$"
)
COMMAND_RE = re.compile(r"^\\[A-Za-z@]+(?:\s*(?:\[[^\]]*\]|\{[^{}]*\}))*$")
NUMERIC_LAYOUT_RE = re.compile(r"^[\d.]+$")


def _norm_ws(s: str) -> str:
    return " ".join((s or "").split())


def source_captions(flat: str) -> list[str]:
    r"""Printed text of every source \caption{...} argument (body floats)."""
    from src.texutil import read_arg, tex_text  # local: avoid import cycle at module load

    out: list[str] = []
    for m in re.finditer(r"\\caption\s*(?:\[[^\]]*\])?\s*\{", flat or ""):
        arg, _ = read_arg(flat, m.end() - 1)
        if arg is None:
            continue
        plain = _norm_ws(tex_text(arg))
        if plain:
            out.append(plain)
    return out


def _generated_list_argument(plain_cf: str, region: str) -> bool:
    """True when `plain_cf` (case folded printed text) is, or is part of, an argument (optional or mandatory, up to 3) of a call
    of a command whose verified `facts` row says `generated_list`."""
    from src import facts  # noqa: PLC0415
    from src.texutil import read_arg, tex_text  # noqa: PLC0415
    for name in facts.names_with("generated_list", "command"):
        for m in re.finditer(r"\\" + re.escape(name) + r"(?![A-Za-z@])\*?", region):
            j = m.end()
            for _ in range(3):
                arg, k = read_arg(region, j, optional=True)
                if arg is None:
                    arg, k = read_arg(region, j)
                if arg is None:
                    break
                got = _norm_ws(tex_text(arg)).casefold()
                if got and plain_cf in got:
                    return True
                j = k
    return False


_LIST_TITLE_NAMES = {"tableofcontents": "contentsname", "listoffigures": "listfigurename", "listoftables": "listtablename"}


def _generated_list_title(plain_cf: str, region: str) -> bool:
    """True when `plain_cf` is the title that a generated-list command called in `region` prints."""
    from src import style  # noqa: PLC0415
    for cmd, name in _LIST_TITLE_NAMES.items():
        if re.search(r"\\" + cmd + r"(?![A-Za-z@])", region):
            title = _norm_ws(style.printed(name) or "").casefold()
            if title and plain_cf == title:
                return True
    return False


def classify_unused(text: str, reason: str = "", region: str = "",
                    structure: dict | None = None, xml_texts: Iterable[str] | None = None,
                    *, held_texts: Iterable[str] | None = None,
                    captions: Iterable[str] | None = None):
    r"""Shared unused classifier (FIX-14a / CHK-03). Returns ExcuseReason or None.

    Front gate: match float-caption against source \caption only (pass captions=
    or structure['_source_captions']). Fidelity may pass xml_texts for later
    confirmation; classification itself never decides float-caption from XML alone.
    """
    from src.texutil import drop_dead_code, tex_text, words  # noqa: PLC0415

    raw = text or ""
    has_bs = "\\" in raw
    plain = _norm_ws(tex_text(raw) if has_bs else raw)
    plain_cf = plain.casefold()
    toks = list(words(plain).elements()) if plain else []
    # empty leftovers are not content
    if not plain and not raw.strip():
        return ExcuseReason.MARKER

    # command: residual control word (e.g. \bstctlcite{...})
    if COMMAND_RE.fullmatch(raw.strip()) or (raw.strip().startswith("\\") and not plain):
        return ExcuseReason.COMMAND

    # marker: only digits / footnote symbols / affiliation indices
    if MARKER_RE.fullmatch(plain):
        if not any(ch.isalpha() for ch in plain):
            return ExcuseReason.MARKER

    # heading-word: ≤2 tokens from the closed list
    if 1 <= len(toks) <= 2 and all(t.casefold() in HEADING_WORDS for t in toks):
        return ExcuseReason.HEADING_WORD

    # layout-arg: short numeric / known layout-command argument in region
    if NUMERIC_LAYOUT_RE.fullmatch(plain) and len(plain) <= 12:
        return ExcuseReason.LAYOUT_ARG
    region_s = region or ""
    if region_s and plain:
        for cmd in LAYOUT_CMDS:
            for m in re.finditer(r"\\" + cmd + r"(?![A-Za-z@])\s*", region_s):
                window = region_s[m.end(): m.end() + 80]
                if plain in window or plain_cf in window.casefold():
                    return ExcuseReason.LAYOUT_ARG
                if re.match(r"[\d.]+", window) and plain in re.findall(r"[\d.]+", window[:40]):
                    return ExcuseReason.LAYOUT_ARG

    # a verified generated list's own arguments (`\listof{suppfigure}{List of Supplementary Figures}`): the command prints
    # the list, its arguments name the float and the list's title: not text the paper holds (the model's `generated_list` row)
    if region_s and plain and _generated_list_argument(plain_cf, region_s):
        return ExcuseReason.COMMAND

    # the title a generated list prints (`\\listoffigures` -> "List of Figures", `\\tableofcontents` -> "Contents"): words of
    # the command, not text the paper holds; the paper's own words come from the verified style rows (\\listfigurename ...)
    if region_s and plain and _generated_list_title(plain_cf, region_s):
        return ExcuseReason.COMMAND

    # dead-code: text only in drop_dead_code-removed spans
    if region_s and plain:
        cleaned = drop_dead_code(region_s)
        if plain_cf in region_s.casefold() and plain_cf not in cleaned.casefold():
            return ExcuseReason.DEAD_CODE
        if "comment" in (reason or "").casefold() and re.search(
                r"\\begin\s*\{comment\}.*?\\end\s*\{comment\}", region_s, re.S | re.I):
            for cm in re.finditer(r"\\begin\s*\{comment\}(.*?)\\end\s*\{comment\}", region_s, re.S | re.I):
                if plain_cf in cm.group(1).casefold():
                    return ExcuseReason.DEAD_CODE

    # held-duplicate: verbatim in another held field
    held = list(held_texts or [])
    if structure and structure.get("_held_texts"):
        held += list(structure["_held_texts"])
    if xml_texts:
        held += list(xml_texts)
    for h in held:
        hplain = _norm_ws(h or "")
        if not hplain:
            continue
        if plain_cf and (plain_cf == hplain.casefold() or plain_cf in hplain.casefold()):
            return ExcuseReason.HELD_DUPLICATE

    # float-caption: prefix or whole of a source \caption argument
    caps = list(captions or [])
    if structure and structure.get("_source_captions"):
        caps += list(structure["_source_captions"])
    for cap in caps:
        cplain = _norm_ws(cap or "")
        if not cplain or not plain:
            continue
        if plain_cf == cplain.casefold() or cplain.casefold().startswith(plain_cf):
            return ExcuseReason.FLOAT_CAPTION

    return None



def normalize_word(s: str) -> str:
    """NFC, casefold, ı→i — identical on both sides of a bag compare."""
    s = unicodedata.normalize("NFC", s or "")
    s = s.replace("ı", "i").replace("ȷ", "j")
    # Recompose after ı→i so Martı́n (ı+acute) becomes martín, not marti + combining.
    s = unicodedata.normalize("NFC", s)
    return s.casefold()


def _bag(text: str) -> Counter:
    return Counter(normalize_word(w) for w in WORD_RE.findall(text or ""))


def ref_source_words(entry: dict) -> Counter:
    """Independent source-word bag for one structured bib entry.

    Uses texutil.tex_text on the listed fields (not bibtex.latex_to_text) so a
    converter bug cannot hide itself. Name parts in entry['people'] are counted
    as already-decoded strings (parse stores them that way); .bib author/editor
    fields still go through tex_text.
    """
    from src.bibtex import TYPE_MAP, arxiv_moved_from, latex_to_text, split_arxiv_id  # element_from's rule

    fields = entry.get("fields") or {}
    people = entry.get("people") or {}
    need: Counter = Counter()
    # the field element_from prints as <source>, and whether it moves that field's arXiv id to pub-id
    book = TYPE_MAP.get(entry.get("type") or "", "other") == "book"
    source_key = "title" if book else next(
        (k for k in ("journal", "journaltitle", "booktitle") if fields.get(k)), "")
    strip_source = bool(source_key) and arxiv_moved_from(
        fields, latex_to_text(fields.get(source_key) or ""),
        latex_to_text(fields.get("note", "") or fields.get("howpublished", ""))) == "source"
    for key in REF_SOURCE_FIELDS:
        raw = fields.get(key) or ""
        if not raw:
            continue
        # Skip author/editor fields when structured people lists exist — those
        # lists are the printed names; the field may be absent (biblatex) or a
        # duplicate (.bib rarely has both).
        if key in ("author", "editor") and people.get(key):
            continue
        text = tex_text(render_logos(raw))
        # element_from moves arXiv:NNNN into pub-id and strips it from the source text (only
        # with no arXiv eprint, R6); mirror that so id digits are not "lost".
        if key == source_key and strip_source:
            text = split_arxiv_id(text)[1]
        bag = _bag(text)
        if key in ("author", "editor"):
            bag.pop("and", None)
            bag.pop("others", None)
        need += bag
    for role in ("author", "editor"):
        for person in people.get(role) or []:
            for part in ("given", "surname", "prefix", "suffix", "collab"):
                val = person.get(part) or ""
                if val:
                    need += _bag(val)
    return need


def xml_ref_words(ref_el, drop_arxiv_token: bool = False) -> Counter:
    """Word bag of a <ref> element; pub-id / ext-link / uri text excluded."""
    if ref_el is None:
        return Counter()
    skip = {"pub-id", "ext-link", "uri"}
    chunks: list[str] = []
    for node in ref_el.iter():
        tag = node.tag.split("}")[-1] if isinstance(node.tag, str) else ""
        if tag in skip:
            continue
        if node.text:
            chunks.append(node.text)
        if node.tail and tag not in skip:
            # tails of skipped children still belong to the parent prose
            pass
    # Simpler: walk text excluding descendants of pub-id/ext-link/uri
    texts = ref_el.xpath(
        ".//text()[not(ancestor::*[local-name()='pub-id' or local-name()='ext-link'"
        " or local-name()='uri' or local-name()='tex-math'])]"
    )
    bag = _bag(" ".join(str(t) for t in texts))
    if drop_arxiv_token:
        bag.pop("arxiv", None)
    return bag


def structured_ref_lost(ref: dict, entry: dict | None, ref_el) -> list[str]:
    """Source words missing from the XML <ref>. Empty list = ok."""
    if entry is None:
        return ["(no-source-entry)"]
    need = ref_source_words(entry)
    has_arxiv = False
    if ref_el is not None:
        has_arxiv = ref_el.find(".//{*}pub-id[@pub-id-type='arxiv']") is not None \
            or ref_el.find(".//pub-id[@pub-id-type='arxiv']") is not None
    # journal-field 'arxiv' token is moved into pub-id by element_from
    if has_arxiv:
        need.pop("arxiv", None)
    got = xml_ref_words(ref_el, drop_arxiv_token=has_arxiv)
    lost = need - got
    return sorted(lost.elements())


def _fold_name(s: str) -> str:
    s = unicodedata.normalize("NFKD", tex_text(s or ""))
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", s.casefold())


def _fold_plain(s: str) -> str:
    """Letter-and-digit fold of already-plain text (titles, journal names). No TeX pass.

    Letters of every script are kept (accents dropped): a CJK, Cyrillic or Greek title must not
    fold to "" on both sides, and a Greek-only difference must show (review 2026-12-14 R11)."""
    s = unicodedata.normalize("NFKD", s or "")
    s = "".join(ch for ch in s if not unicodedata.combining(ch))
    return re.sub(r"[\W_]+", "", s.casefold())


def _fold_ref_field(s: str) -> str:
    """The one fold of a reference title / source on both sides (R1): math stays, as its letters
    and command names ($\\sin^2\\theta_W$ -> sin2thetaW), with $ and backslashes dropped. Source side:
    _tex_text_keep_math(field); XML side: the element's text (element_from keeps math as TeX)."""
    s = re.sub(r"\\([A-Za-z]+)", r" \1 ", s or "")
    return _fold_plain(s.replace("$", " "))


def _tex_text_keep_math(raw: str) -> str:
    """tex_text of a .bib field with each math span kept as written: tex_text drops math, but the
    converter prints it, so `Measurement of $\\sin^2\\theta_W$ at LEP` lost words on one side only."""
    from src.texutil import scan_math  # noqa: PLC0415
    raw = raw or ""
    spans = scan_math(raw)
    if not spans:
        return tex_text(raw)
    parts, kept, pos = [], [], 0
    for k, span in enumerate(spans):
        parts.append(raw[pos:span.start])
        parts.append(f" JATSKEEPMATH{k}X ")
        kept.append(raw[span.start:span.end])
        pos = span.end
    parts.append(raw[pos:])
    text = tex_text("".join(parts))
    return re.sub(r"JATSKEEPMATH(\d+)X", lambda m: kept[int(m.group(1))], text)


def _split_bib_names(field: str) -> tuple[list[str], bool]:
    """Folded surnames of a .bib author/editor field, in order, and whether it ends in "and others".

    Read here from the raw field ("Last, First and First Last"), not from the converter's people."""
    names, depth, cur, i, s = [], 0, [], 0, field or ""
    while i < len(s):
        c = s[i]
        depth += c == "{"
        depth -= c == "}"
        if depth == 0 and re.match(r"\s+and\s+", s[i:]) and s[i].isspace():
            m = re.match(r"\s+and\s+", s[i:])
            names.append("".join(cur))
            cur = []
            i += m.end()
            continue
        cur.append(c)
        i += 1
    names.append("".join(cur))
    names = [n.strip() for n in names if n.strip()]
    etal = bool(names) and names[-1].strip().lower() == "others"
    if etal:
        names = names[:-1]
    out = []
    for n in names:
        if "," in n:
            out.append(_fold_name(n.split(",", 1)[0]))
        else:
            toks = re.findall(r"\{[^{}]*\}|\S+", n)
            out.append(_fold_name(toks[-1] if toks else n))
    return out, etal


def structured_ref_field_problems(entry: dict | None, ref_el) -> list[str]:
    """REVIEW 2.7: a structured (.bib / biblatex) reference field by field against its source entry:
    author / editor surnames in order, year, volume, issue, first and last page, and
    article-title / source when both sides are non-empty (folded text, no punctuation oracle).
    A word bag cannot see two surnames swapped or the year and volume exchanged."""
    if entry is None or ref_el is None:
        return []
    fields = entry.get("fields") or {}
    people = entry.get("people") or {}
    problems: list[str] = []

    def xml_text(tag: str) -> str | None:
        el = ref_el.find(f".//{{*}}{tag}")
        if el is None:
            el = ref_el.find(f".//{tag}")
        return None if el is None else " ".join("".join(el.itertext()).split())

    from src.texutil import unwrap_tex  # noqa: PLC0415

    def xml_field_text(tag: str) -> str | None:
        """A title / source with each inline-formula written back as $tex-math$ (R13: assemble emits
        a .bib field's math as inline-formula/tex-math), so _fold_ref_field sees the same math on
        both sides; MathML (none in element-citation today) adds nothing."""
        el = ref_el.find(f".//{{*}}{tag}")
        if el is None:
            el = ref_el.find(f".//{tag}")
        if el is None:
            return None
        parts: list[str] = [el.text or ""]

        def walk(node):
            for child in node:
                name = child.tag.split("}")[-1] if isinstance(child.tag, str) else ""
                if name == "inline-formula":
                    tex = next((t for t in child.iter() if isinstance(t.tag, str)
                                and t.tag.split("}")[-1] == "tex-math"), None)
                    # package wraps every tex-math as a PMC minimal document: the formula is inside
                    inner = unwrap_tex("".join(tex.itertext())).strip() if tex is not None else ""
                    parts.append(f" ${inner}$ " if inner else " ")
                else:
                    parts.append(child.text or "")
                    walk(child)
                parts.append(child.tail or "")
        walk(el)
        return " ".join("".join(parts).split())

    for role in ("author", "editor"):
        if people.get(role):
            src = [_fold_name(p.get("surname") or p.get("collab") or "") for p in people[role]]
            etal = False
        elif fields.get(role):
            src, etal = _split_bib_names(fields[role])
        else:
            continue
        groups = [g for g in ref_el.iter("{*}person-group", "person-group")
                  if (g.get("person-group-type") or "author") == role]
        got = [_fold_name("".join(n.itertext())) for g in groups
               for n in g.iter("{*}surname", "surname")]
        if not got:
            continue
        n = min(len(src), len(got))
        if not etal and len(got) != len(src) or any(
                not (g == s or (s and g.endswith(s))) for g, s in zip(got[:n], src[:n])):
            problems.append(f"{role} surnames {got} vs source {src}")
    year = re.sub(r"[^0-9A-Za-z]", "", tex_text(fields.get("year") or ""))
    got_year = xml_text("year")
    if year and got_year is not None and not re.fullmatch(re.escape(year) + r"[a-z]?",
                                                          re.sub(r"[^0-9A-Za-z]", "", got_year)):
        problems.append(f"year {got_year!r} vs source {year!r}")
    for tag, key in (("volume", "volume"), ("issue", "number"), ("issue", "issue")):
        val = " ".join(tex_text(fields.get(key) or "").split())
        got = xml_text(tag)
        if val and got is not None and got != val:
            problems.append(f"{tag} {got!r} vs source {key} {val!r}")
    pages = [p for p in re.split(r"\s*(?:-+|–|—)\s*", tex_text(fields.get("pages") or "").strip()) if p]
    for tag, val in zip(("fpage", "lpage"), pages):
        got = xml_text(tag)
        if got is not None and got != val:
            problems.append(f"{tag} {got!r} vs source pages {fields.get('pages')!r}")
    src_title = _tex_text_keep_math(fields.get("title") or "")
    got_title = xml_field_text("article-title")
    if src_title.strip() and got_title:
        if _fold_ref_field(src_title) != _fold_ref_field(got_title):
            problems.append(f"article-title {got_title!r} vs source title {src_title!r}")
    src_source = _tex_text_keep_math(
        fields.get("journal") or fields.get("journaltitle") or fields.get("booktitle") or ""
    )
    kind = (entry.get("type") or "").lower()
    if not src_source.strip() and kind in ("book", "mvbook", "booklet"):
        src_source = src_title
    # element_from's own rule: the printed arXiv id leaves the source only with no arXiv eprint (R6)
    from src.bibtex import arxiv_moved_from, split_arxiv_id  # noqa: PLC0415
    note = _tex_text_keep_math(fields.get("note", "") or fields.get("howpublished", ""))
    if arxiv_moved_from(fields, src_source, note) == "source":
        src_source = split_arxiv_id(src_source)[1]
    got_source = xml_field_text("source")
    if src_source.strip() and got_source:
        if _fold_ref_field(src_source) != _fold_ref_field(got_source):
            problems.append(f"source {got_source!r} vs bibliography {src_source!r}")
    return problems


def load_structured_entries(pid: str, refs: list[dict] | None = None) -> dict[str, dict]:
    """Re-parse .bib / biblatex .bbl from 01_sources (independent of element_from)."""
    from src.bibtex import parse_bib, parse_biblatex_bbl
    from src.common import read_json, stage_dir

    src = stage_dir(pid, "sources", create=False)
    files = src / "files"
    out: dict[str, dict] = {}
    meta: dict = {}
    try:
        meta = read_json(src / "sources.json")
    except Exception:
        meta = {}
    for name in meta.get("biblatex_bbl") or []:
        path = files / name
        if path.exists():
            for key, entry in parse_biblatex_bbl(path.read_text(encoding="utf-8", errors="replace")):
                out[key] = entry
    for name in meta.get("bib_files") or []:
        path = files / name
        if path.exists():
            out.update(parse_bib(path.read_text(encoding="utf-8", errors="replace")))
    if out or not refs:
        return out
    origins = {r.get("from") for r in refs if r.get("element") and r.get("from")}
    for name in origins:
        path = files / name
        if not path.exists():
            continue
        raw = path.read_text(encoding="utf-8", errors="replace")
        if str(name).endswith(".bib"):
            out.update(parse_bib(raw))
        else:
            for key, entry in parse_biblatex_bbl(raw):
                out[key] = entry
    return out



def non_ascii_letters(text: str) -> set[str]:
    """NFC letters with ord > 127 (for CHK-13)."""
    text = unicodedata.normalize("NFC", text or "")
    return {ch for ch in text if ord(ch) > 127 and (ch.isalpha() or unicodedata.category(ch).startswith("L"))}


def fold_dotless_chars(text: str) -> str:
    return (text or "").replace("\u0131", "i").replace("\u0237", "j")


# ---------------------------------------------------------------------------
# CHK-00 / CHK-01 — streams, allowlist (Table A), extras diff (CP3b)
# ---------------------------------------------------------------------------

from dataclasses import dataclass, field
from typing import Any, NamedTuple

MML_NS = "http://www.w3.org/1998/Math/MathML"

TokKind = str  # word | formula | cite | ref | fnmark | cell
TokSegment = str  # front | main | float:<id> | fn:<n> | ack | back | ref:<id>


class Tok(NamedTuple):
    kind: TokKind
    text: str
    segment: TokSegment
    src_offset: int = -1


@dataclass
class Excuse:
    stage: str
    reason: ExcuseReason
    zone: str
    words: list[str] = field(default_factory=list)
    artefact: str = ""


@dataclass
class Report:
    missing: dict = field(default_factory=dict)
    extras: dict = field(default_factory=dict)  # zone -> Counter/dict
    order_deletions: int = 0
    units: dict = field(default_factory=dict)
    zones: dict = field(default_factory=dict)
    leaks: list = field(default_factory=list)
    mathml: list = field(default_factory=list)
    refs: list = field(default_factory=list)
    authors: list = field(default_factory=list)
    footnotes: list = field(default_factory=list)
    xrefs: list = field(default_factory=list)
    placement: list = field(default_factory=list)
    unicode: list = field(default_factory=list)
    blocking: list = field(default_factory=list)  # visible owner-blocking extras
    extras_total: int = 0
    shadow: bool = True


# Generated section titles (Table A generated-heading). Exact-match only.
GENERATED_HEADINGS = {
    "references", "bibliography", "acknowledgments", "acknowledgements",
    "acknowledgment", "acknowledgement", "abstract", "appendix", "appendices",
    "notes", "footnote", "footnotes", "supplementary material",
    "supplementary materials", "supporting information",
    "keywords", "key words", "index terms",
}

# algorithmic / algpseudocode bold keywords (Table A algorithmic-keyword)
ALGORITHMIC_KEYWORDS = frozenset(
    "require ensure input output for forall all do end while if then else elseif "
    "elsif return repeat until loop procedure function call each to in parallel "
    "downto and or not true false break continue goto assert "
    "foreach forpar data result".split()     # algorithm2e: \\ForEach, \\ForPar, \\KwData, \\KwResult
)

def generated_headings() -> set:
    """GENERATED_HEADINGS plus the headings the paper's class / babel language prints for what it generates
    (03_latex_digest/style.json: \\abstractname, \\refname / \\bibname, \\contentsname, \\appendixname)."""
    from src import style  # noqa: PLC0415
    extra = {style.printed(n) for n in ("abstractname", "refname", "bibname", "contentsname", "appendixname") if style.has_printed(n)}
    return GENERATED_HEADINGS | extra if extra else GENERATED_HEADINGS


def algorithmic_keywords() -> frozenset:
    """The built-in keyword set plus the words of the algorithmic keywords the paper prints
    (03_latex_digest/style.json `printed_text`: "Input:" for \\algorithmicrequire, a language's "falls"/"dann"), so a
    redefined keyword is excused like a default one. Without style rows: ALGORITHMIC_KEYWORDS itself."""
    from src import style  # noqa: PLC0415
    extra = {normalize_word(w) for w in style.keyword_words()}
    return ALGORITHMIC_KEYWORDS | extra if extra else ALGORITHMIC_KEYWORDS


# FIX-14c meta-name closed vocabulary (subset; front also enforces)
META_NAME_VOCAB = frozenset({
    "msc", "pacs", "running-title", "running-head", "editor", "version",
    "email", "url", "orcid", "keywords", "funding", "doi", "arxiv",
})

LABEL_WORD_RE = re.compile(
    r"^(?:(?:figure|fig\.?|table|algorithm|appendix|section|sec\.?|theorem|lemma|"
    r"corollary|proposition|definition|remark|example|assumption|conjecture|claim|"
    r"equation|eq\.?|step|note|notes|footnote|proof)\s*)?"
    r"[\[(]?[a-z]?\d*(?:\.\d+)*[a-z]?[\])]?[.:]?$",
    re.I,
)
LABEL_SYMBOL_RE = re.compile(r"^[*†‡§¶‖]+$")


def custom_float_label_re():
    """Label words of the document's own float environments ("Supplementary Figure 1"): the printed name
    comes from the digest (src/digest_forms.float_envs, registered by the stage), so it is a label word
    here exactly as "Figure" is. None when the digest declares none."""
    from src import style  # the words the paper's \\figurename / \\tablename print (style.json), a label word too
    from src.digest_forms import registered_float_envs
    labels = sorted({v["label"] for v in registered_float_envs().values() if v.get("label")}
                    | set(style.label_words("figure")) | set(style.label_words("table")) | set(style.custom_float_words()),
                    key=len, reverse=True)
    if not labels:
        return None
    return re.compile(r"^(?:" + "|".join(re.escape(x) for x in labels) + r")\s*[\[(]?[a-z]?\d*(?:\.\d+)*[a-z]?[\])]?[.:]?$", re.I)


def word_list(text: str) -> list[str]:
    """Normalized word tokens (same rules as normalize_word + WORD_RE).

    Precompose on the full string before WORD_RE so Martı́n (dotless-ı + combining
    acute) becomes Martín and is not split into marti + n.
    """
    s = unicodedata.normalize("NFC", text or "")
    s = s.replace("ı", "i").replace("ȷ", "j")
    s = unicodedata.normalize("NFC", s)
    return [normalize_word(w) for w in WORD_RE.findall(s)]


def bag_from_text(text: str, *, latex: bool = False) -> Counter:
    """Word bag. latex=True runs tex_text first (accents, macros); XML text stays raw."""
    if latex:
        text = tex_text(text or "", keep_urls=True)
    return Counter(word_list(text))


def _local(tag) -> str:
    """Local name of an etree element or tag string (strips Clark {...} ns)."""
    if tag is None:
        return ""
    if not isinstance(tag, str):
        tag = getattr(tag, "tag", "") or ""
        if not isinstance(tag, str):
            return ""
    return tag.rsplit("}", 1)[-1]


def _theorem_env_names(macros: dict | None) -> set[str]:
    names: set[str] = set()
    if not macros:
        return names
    for t in macros.get("theorems") or []:
        env = (t.get("env") or "").strip()
        if env:
            names.add(env)
        # proof-like companions
    for e in macros.get("environments") or []:
        name = (e.get("name") or e.get("env") or "").strip()
        if name and ("proof" in name.lower() or name.lower() in {"proof", "customproof", "boldproof"}):
            names.add(name)
    # always recognize standard proof
    names.update({"proof", "customproof", "boldproof"})
    return names


def _statement_label_names(macros: dict | None) -> set[str]:
    """Printed theorem/proof names allowed as statement-label (Table A)."""
    out = {"proof", "proof.", "qed"}
    from src import style  # noqa: PLC0415  (the word the paper prints for \\proofname: "Beweis")
    if style.has_printed("proofname"):
        out |= {style.proof_name().casefold(), style.proof_name().casefold().rstrip("."), " ".join(word_list(style.proof_name()))}
    if not macros:
        return out
    for t in macros.get("theorems") or []:
        pn = (t.get("printed_name") or t.get("env") or "").strip()
        if pn:
            out.add(pn.casefold())
            out.add(pn.casefold().rstrip("."))
    return out


# ---- S-1..S-6 helpers (source-stream completeness) ----

def s1_optional_theorem_titles(flat: str, macros: dict | None) -> Counter:
    """S-1: first optional arg of theorem-like \\begin{env}[...] and \\customproof{...}."""
    from src.texutil import read_arg

    bag: Counter = Counter()
    envs = _theorem_env_names(macros)
    if not envs:
        return bag
    # \\begin{env}[optional title]
    alt = "|".join(re.escape(e) for e in sorted(envs, key=len, reverse=True))
    for m in re.finditer(rf"\\begin\s*\{{({alt})\}}\s*\[", flat or ""):
        arg, _ = read_arg(flat, m.end() - 1, optional=True)
        if arg:
            bag += bag_from_text(tex_text(arg))
    # \\customproof{label} / \\customproof[opt]{label}
    for m in re.finditer(r"\\customproof(?![A-Za-z])\s*", flat or ""):
        j = m.end()
        opt, j2 = read_arg(flat, j, optional=True)
        if j2 != j and opt:
            bag += bag_from_text(tex_text(opt))
            j = j2
        arg, _ = read_arg(flat, j)
        if arg:
            bag += bag_from_text(tex_text(arg))
    return bag


def s2_url_href_email_words(flat: str) -> Counter:
    """S-2: \\url/\\href/\\nolinkurl printed text + e-mail addresses (keep_urls generalised)."""
    from src.texutil import read_arg

    bag: Counter = Counter()
    # Prefer tex_text keep_urls on spans that contain these commands
    text = flat or ""
    # Also walk commands explicitly so URL hosts count when printed as link text
    for m in re.finditer(r"\\(url|nolinkurl|href)(?![A-Za-z])\s*", text):
        name = m.group(1)
        i = m.end()
        while True:
            _, j = read_arg(text, i, optional=True)
            if j == i:
                break
            i = j
        if name == "href":
            url_arg, j = read_arg(text, i)
            if url_arg is None:
                continue
            i = j
            link_text, j = read_arg(text, i)
            if link_text is None:
                continue
            bag += bag_from_text(tex_text(link_text, keep_urls=True))
            # URL words also count when XML prints the URL (ext-link); include host tokens
            bag += bag_from_text(url_arg.replace("/", " ").replace(".", " ").replace(":", " ").replace("-", " "))
        else:
            arg, j = read_arg(text, i)
            if arg is None:
                continue
            bag += bag_from_text(arg.replace("/", " ").replace(".", " ").replace(":", " ").replace("-", " "))
            bag += bag_from_text(arg)
    # e-mail: \email{x}, \mailto{x}, bare emails in \thanks
    for m in re.finditer(r"\\(?:email|Email|mailto)(?![A-Za-z])\s*\{", text):
        arg, _ = read_arg(text, m.end() - 1)
        if arg:
            bag += bag_from_text(arg.replace("@", " ").replace(".", " "))
            bag += bag_from_text(arg)
    for m in re.finditer(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", text):
        bag += bag_from_text(m.group(0).replace("@", " ").replace(".", " "))
    # a grouped list prints one address per name: "\\{a, b\\}@x.org" is a@x.org and b@x.org,
    # so each address's words count once (the front check reads the source the same way)
    for addr in grouped_emails(text):
        bag += bag_from_text(addr.replace("@", " ").replace(".", " "))
    return bag


_LOGO_MAP = tuple(
    (re.compile(r"\\" + re.escape(name) + r"(?![A-Za-z])"), printed)
    for name, printed in LOGOS.items()
)


def s3_tex_logos(flat: str) -> Counter:
    """S-3: \\LaTeX / \\TeX logos print as words (and the model's PDF-proven fixed_text commands, src/facts.py)."""
    from src.texutil import printed_names  # noqa: PLC0415
    extra = tuple((re.compile(r"\\" + re.escape(n) + r"(?![A-Za-z])"), t) for n, t in printed_names().items() if n not in LOGOS)
    bag: Counter = Counter()
    for rx, word in _LOGO_MAP + extra:
        n = len(rx.findall(flat or ""))
        if n:
            for w in word.split():  # "et al." is two words
                bag += Counter({normalize_word(w): n})
    return bag


def _facts_deny() -> frozenset[str]:
    from src import facts  # noqa: PLC0415
    return facts.known_names("citation", "reference", "front")


def s4_accepted_sty_macro_words(flat: str, files_dir: Path | None) -> Counter:
    """S-4: literal printed text of ACCEPTED local .sty macros only (stymacros path)."""
    from src.stymacros import sty_macros, NAME_DENY, BODY_FORBIDDEN, ALLOWED_KINDS
    from src.texutil import Macro

    accepted, _report = sty_macros(flat or "", files_dir)
    bag: Counter = Counter()
    for name, mac in (accepted or {}).items():
        if name in NAME_DENY or name in _facts_deny():
            continue
        body = getattr(mac, "body", "") or ""
        if BODY_FORBIDDEN.search(body):
            continue
        # Only count textual residue of the definition (no control words)
        plain = tex_text(body)
        if plain.strip():
            # Count once per definition; expansion multiplicity is handled by apply_sty_macros
            # in inventory — here we add the definition's printed words so CHK-01 source sees them
            # when inventory missed expansion. Safer: add words of body as available source.
            bag += bag_from_text(plain)
    return bag


def s5_today_printed_date(pid: str | None, flat: str) -> Counter:
    """S-5: \\today → PDF-resolved printed date words."""
    if not pid or not re.search(r"\\today(?![A-Za-z])", flat or ""):
        return Counter()
    try:
        from src.frontclean import printed_date_from_pdf
        text, _iso = printed_date_from_pdf(pid)
    except Exception:
        text = ""
    if not text:
        return Counter()
    return bag_from_text(text)


def s6_ref_people_words(refs: list[dict] | None) -> Counter:
    """S-6: bibliography names held in raw.people (biblatex)."""
    bag: Counter = Counter()
    for r in refs or []:
        raw = r.get("raw") or {}
        people = raw.get("people") or {}
        for role in people.values():
            for p in role or []:
                if not isinstance(p, dict):
                    continue
                for part in ("given", "surname", "prefix", "suffix", "collab"):
                    val = p.get(part) or ""
                    if val:
                        bag += bag_from_text(val)
    return bag


def source_completeness_bag(
    flat: str,
    *,
    pid: str | None = None,
    macros: dict | None = None,
    refs: list[dict] | None = None,
    files_dir: Path | None = None,
) -> dict[str, Counter]:
    """Return per-S-item bags (for tests / report) and combine."""
    parts = {
        "S-1": s1_optional_theorem_titles(flat, macros),
        "S-2": s2_url_href_email_words(flat),
        "S-3": s3_tex_logos(flat),
        "S-4": s4_accepted_sty_macro_words(flat, files_dir),
        "S-5": s5_today_printed_date(pid, flat),
        "S-6": s6_ref_people_words(refs),
    }
    return parts


def front_preamble_words(flat: str, structure: dict | None = None) -> Counter:
    """Words printed from front/preamble commands (authors, affs, thanks) — not in inventory body bag."""
    bag: Counter = Counter()
    try:
        import front as front_mod
        fs = front_mod.front_source(flat or "", structure or {"headings": []})
    except Exception:
        return bag
    for c in fs.get("preamble_commands") or []:
        bag += bag_from_text(c, latex=True)
    joined = " ".join(fs.get("preamble_commands") or [])
    for u in re.findall(r"\\url\s*\{([^{}]*)\}", joined):
        bag += bag_from_text(u)
    for key in ("region",):
        chunk = fs.get(key) or ""
        if isinstance(chunk, str) and chunk.strip():
            bag += bag_from_text(chunk, latex=True)
    return bag


def enrich_source_bag(
    base: Counter,
    flat: str,
    *,
    pid: str | None = None,
    macros: dict | None = None,
    refs: list[dict] | None = None,
    files_dir: Path | None = None,
    structure: dict | None = None,
) -> Counter:
    """Inventory/base source bag + S-1..S-6 completeness words + front preamble."""
    out = Counter(base)
    for key, bag in source_completeness_bag(
        flat, pid=pid, macros=macros, refs=refs, files_dir=files_dir
    ).items():
        if key == "S-3":
            # manual-findings-fix S3: inventory already counted body logos via
            # render_logos; keep preamble/front logos as the excess over base
            # (CHK-01 extras only). Do not skip S-3: s3_tex_logos scans the full flat.
            bag = Counter({w: n - base.get(w, 0) for w, n in bag.items() if n > base.get(w, 0)})
        out += bag
    out += front_preamble_words(flat, structure)
    for r in refs or []:
        if not r.get("element"):
            continue
        fields = (r.get("raw") or {}).get("fields") or {}
        for v in fields.values():
            if isinstance(v, str) and v.strip():
                try:
                    from src.bibtex import latex_to_text
                    out += bag_from_text(latex_to_text(v))
                except Exception:
                    out += bag_from_text(v, latex=True)
    return out


# ---- XML zone bags (CHK-01 got side) ----

_FRONT_ZONES = {
    "title-group", "contrib-group", "aff", "author-notes", "abstract",
    "kwd-group", "custom-meta-group", "custom-meta", "funding-group",
    "journal-meta", "article-categories", "pub-date", "permissions",
}


def _zone_for_text_node(t) -> str:
    """Classify a text node into a CHK-01 zone."""
    par = t.getparent()
    if par is None:
        return "body"
    # tail text: belongs with parent's parent context
    chain = [_local(par)] + [_local(a) for a in par.iterancestors()]
    own = _local(par)
    if "mixed-citation" in chain or "element-citation" in chain:
        # per-ref zone
        for a in [par, *list(par.iterancestors())]:
            if _local(a) == "ref" and a.get("id"):
                return f"ref:{a.get('id')}"
        return "ref:?"
    if "journal-meta" in chain:
        return "journal-meta"
    if "permissions" in chain:
        return "permissions"
    if "pub-date" in chain:
        return "pub-date"
    if "article-categories" in chain:
        return "article-categories"
    if "custom-meta" in chain:
        return "custom-meta/meta-name" if "meta-name" in chain else "custom-meta"
    if "funding-group" in chain:
        return "funding-statement" if "funding-statement" in chain else "funding-group"
    if own == "label":
        return f"label@{next((c for c in chain if c in ('fig','fig-group','table-wrap','table-wrap-group','disp-formula','sec','app','fn','aff','statement','list-item','ref')), '?')}"
    if own == "xref":
        return f"xref@{par.get('ref-type') or '?'}"
    if own == "title":
        cont = next((c for c in chain[1:] if c in (
            "ack", "ref-list", "app", "sec", "abstract", "fn-group", "app-group",
            "kwd-group", "caption", "statement", "boxed-text")), "?")
        return f"title@{cont}"
    if "author-notes" in chain:
        return "author-notes"
    if "contrib-group" in chain or own in ("contrib", "aff", "email", "contrib-id"):
        if own == "email" or "email" in chain:
            return "contrib/email"
        if own == "aff" or "aff" in chain:
            return "aff"
        if own == "contrib-id":
            return "contrib-id"
        return "contrib"
    if "abstract" in chain:
        return "abstract"
    if "title-group" in chain:
        return "title-group"
    if "kwd-group" in chain:
        return "kwd"
    if "ack" in chain:
        return "ack"
    if "fn" in chain and "author-notes" not in chain:
        # footnote body
        for a in [par, *list(par.iterancestors())]:
            if _local(a) == "fn" and a.get("id"):
                return f"fn:{a.get('id')}"
        return "fn"
    if "table-wrap" in chain or "fig" in chain:
        for a in [par, *list(par.iterancestors())]:
            if _local(a) in ("table-wrap", "fig") and a.get("id"):
                return f"float:{a.get('id')}"
        return "float"
    if own in ("td", "th") or "td" in chain or "th" in chain:
        return "table-cell"
    if "back" in chain and "ref-list" not in chain:
        return "back"
    if "front" in chain:
        return "front-other"
    return "body"


def xml_zone_bags(root) -> dict[str, Counter]:
    """Per-zone word bags from article XML (tex-math/MathML excluded; refs joined)."""
    from collections import defaultdict
    from lxml import etree

    zw: dict[str, Counter] = defaultdict(Counter)
    # non-ref text nodes
    for t in root.xpath(
        "//text()[not(ancestor::*[local-name()='tex-math'])"
        " and not(ancestor::*[namespace-uri()=$m])"
        " and not(ancestor::*[local-name()='mixed-citation' or local-name()='element-citation'])]",
        m=MML_NS,
    ):
        # skip identifier element text (checked by ref-identifier / orcid rows)
        par = t.getparent()
        if par is not None and _local(par) in ("pub-id", "ext-link", "uri", "contrib-id"):
            continue
        if _ancestor_script_mark(t):
            continue
        # alt-text placeholder handled by N-15; still count for extras detection
        raw = str(t)
        # Expand residual TeX accents/macros left in front notes (e.g. {\o})
        if "\\" in raw or re.search(r"\{[\\^_]|\$[A-Za-z]\$", raw):
            try:
                raw = tex_text(raw)
            except Exception:
                pass
        zw[_zone_for_text_node(t)].update(word_list(raw))
    # per-ref: join citation text (identifiers stripped)
    for ref in root.xpath("//*[local-name()='ref']"):
        rid = ref.get("id") or "?"
        cite = None
        for child in ref:
            if _local(child) in ("mixed-citation", "element-citation"):
                cite = child
                break
        if cite is None:
            continue
        # <comment> is printed reference text (the model's `comment` segment, e.g. "[in Russian]",
        # "Oral Presentation", or the natbib year letter in "2020<comment>a</comment>"), so it is
        # counted like every other printed field; only identifier elements are left out. Leaving it
        # out split "2020a" into an extra "2020" (rerun7 2106 r3/r4/r12/r13) and hid any word the
        # model put in a comment from this check.
        texts = cite.xpath(
            ".//text()[not(ancestor::*[local-name()='pub-id' or local-name()='ext-link'"
            " or local-name()='uri' or local-name()='tex-math'])"
            " and not(ancestor::*[namespace-uri()=$m])]",
            m=MML_NS,
        )
        # mixed-citation is printed text: a tag inside it splits no word ("2018<comment>a</comment>").
        # element-citation has no printed text between its fields: each field is its own words, so
        # join with a separator, never rely on the indent between <surname> and <given-names> (REVIEW 1.9).
        sep = " " if _local(cite.tag) == "element-citation" else ""
        joined = sep.join(str(x) for x in texts)
        if (chr(92) in joined) or ("$" in joined):
            try:
                joined = tex_text(joined)
            except Exception:
                pass
        zw[f"ref:{rid}"].update(word_list(joined))
    return dict(zw)


def xml_stream(article) -> list[Tok]:
    """Document-order token stream (CHK-00). Words + formula placeholders."""
    toks: list[Tok] = []
    # Walk in document order roughly via zone bags expanded — keep formula tokens
    for el in article.iter():
        tag = _local(el.tag)
        if tag in ("tex-math",):
            fid = el.get("id") or ""
            parent = el.getparent()
            seg = "main"
            for a in el.iterancestors():
                if _local(a) == "ref" and a.get("id"):
                    seg = f"ref:{a.get('id')}"; break
                if _local(a) in ("fig", "table-wrap") and a.get("id"):
                    seg = f"float:{a.get('id')}"; break
                if _local(a) == "fn" and a.get("id"):
                    seg = f"fn:{a.get('id')}"; break
                if _local(a) == "ack":
                    seg = "ack"; break
            toks.append(Tok("formula", fid or (el.text or "")[:40], seg))
            continue
        if tag in ("td", "th"):
            # cell signature token
            words = word_list("".join(el.xpath(
                ".//text()[not(ancestor::*[local-name()='tex-math'])]"
            )))
            texes = ["".join((tm.text or "")) for tm in el.xpath(".//*[local-name()='tex-math']")]
            sig = "W:" + " ".join(words) + "|F:" + "|".join(re.sub(r"\s+", "", t)[:80] for t in texes)
            toks.append(Tok("cell", sig, "table-cell"))
    # Also emit words from zone bags in a stable zone order for bag checks
    # (order check uses a richer path in CHK-02)
    return toks


def source_stream(
    flat_tex: str,
    inventory: dict | None = None,
    drops: list | None = None,
    *,
    pid: str | None = None,
    macros: dict | None = None,
    refs: list[dict] | None = None,
    files_dir: Path | None = None,
    segment: str = "main",
) -> list[Tok]:
    """Reading-order-ish source tokens after dead-code filter + S-1..S-6.

    For CHK-01 bag compare, prefer `enrich_source_bag` / `source_zone_bags`.
    This stream emits word tokens from the enriched plain text.
    """
    from src.texutil import drop_dead_code

    text = drop_dead_code(printed_flat(flat_tex or ""))
    text = render_logos(text)
    plain = tex_text(text, keep_urls=True)
    toks = [Tok("word", w, segment, i) for i, w in enumerate(word_list(plain))]
    # Append S-1 optional titles as words (tex_text drops begin optionals)
    for w, n in s1_optional_theorem_titles(flat_tex, macros).items():
        for _ in range(n):
            toks.append(Tok("word", w, segment))
    # S-5
    for w, n in s5_today_printed_date(pid, flat_tex).items():
        for _ in range(n):
            toks.append(Tok("word", w, "front"))
    # S-6 as ref segment words
    if refs:
        for r in refs:
            rid = r.get("id") or r.get("key") or "?"
            raw = r.get("raw") or {}
            people = raw.get("people") or {}
            for role in people.values():
                for p in role or []:
                    if not isinstance(p, dict):
                        continue
                    for part in ("given", "surname", "prefix", "suffix", "collab"):
                        for w in word_list(p.get(part) or ""):
                            toks.append(Tok("word", w, f"ref:{rid}"))
    return toks


# ---- Table A allowlist ----

def _names_of_cited_refs(root, rid: str) -> Counter:
    """Words of the author names (surnames, given names, collab, "et al") of the <ref> elements `rid` points to.
    An xref whose text is made only of these words prints the cited authors (\\citeauthor*), nothing else."""
    bag: Counter = Counter()
    for one in (rid or "").split():
        for ref in root.xpath("//*[local-name()='ref'][@id=$i]", i=one):
            for pg in ref.xpath(".//*[local-name()='person-group' or local-name()='collab' or local-name()='etal']"):
                bag.update(word_list(" ".join(pg.itertext())))
            if ref.xpath(".//*[local-name()='etal']"):
                bag.update(["et", "al"])
    if bag:
        bag.update(["and"] * 2)  # "Hinton, Osindero and Teh": the joiner is printed with the names
    return bag


def allowlist(
    article,
    stage_outputs: dict | None = None,
    *,
    macros: dict | None = None,
    refs: list[dict] | None = None,
    config: dict | None = None,
    printed_date: str = "",
    funding_mode: str = "keep",
) -> list[Excuse]:
    """Compute Table A excuses with exact equality / closed-list checks."""
    from lxml import etree

    stage_outputs = stage_outputs or {}
    excuses: list[Excuse] = []
    root = article
    stmt_names = _statement_label_names(macros)
    ref_by_id = {r.get("id"): r for r in (refs or []) if r.get("id")}

    # generated-heading: titles of ref-list/ack/abstract/app
    for title in root.xpath(
        "//*[local-name()='ref-list' or local-name()='ack' or local-name()='abstract'"
        " or local-name()='app' or local-name()='app-group']"
        "/*[local-name()='title']"
    ):
        words = word_list("".join(title.itertext()))
        joined = " ".join(words)
        if joined in {normalize_word(h) for h in generated_headings()} or all(
            w in {normalize_word(h) for h in generated_headings()} for w in words
        ):
            parent = _local(title.getparent())
            excuses.append(Excuse("assemble", ExcuseReason.GENERATED_HEADING, f"title@{parent}", words))

    # Also match single-token Acknowledgments etc. even if multi-word heading set
    for title in root.xpath("//*[local-name()='title']"):
        words = word_list("".join(title.itertext()))
        joined = " ".join(words)
        if len(words) <= 3 and joined in {normalize_word(h) for h in generated_headings()}:
            parent = _local(title.getparent()) if title.getparent() is not None else "?"
            zone = f"title@{parent}"
            if not any(e.zone == zone and e.reason == ExcuseReason.GENERATED_HEADING for e in excuses):
                excuses.append(Excuse("assemble", ExcuseReason.GENERATED_HEADING, zone, words))
            # Also apply to body when a section title is the generated heading (1910 Acknowledgments)
            if joined in {"acknowledgments", "acknowledgements", "acknowledgment", "keywords"}:
                excuses.append(Excuse("assemble", ExcuseReason.GENERATED_HEADING, "body", words))

    # Denied \acks / generated section names printed as a lone paragraph (1910)
    for p_el in root.xpath("//*[local-name()='p']"):
        words = word_list("".join(p_el.itertext()))
        if len(words) <= 2 and " ".join(words) in {normalize_word(h) for h in generated_headings()}:
            excuses.append(Excuse("assemble", ExcuseReason.GENERATED_HEADING, "body", words))

    # label-word
    for lab in root.xpath("//*[local-name()='label']"):
        text = "".join(lab.itertext()).strip()
        words = word_list(text)
        if not words:
            continue
        cont = "?"
        for a in lab.iterancestors():
            if _local(a) in ("fig", "table-wrap", "disp-formula", "sec", "app", "fn", "aff", "statement", "ref", "list-item", "fig-group", "table-wrap-group"):
                cont = _local(a)
                break
        ok = bool(LABEL_WORD_RE.match(text.strip()) or LABEL_SYMBOL_RE.match(text.strip()))
        if not ok and cont == "statement" and text.strip().casefold().rstrip(".") in stmt_names:
            ok = True   # the proof head as the paper prints it (style.json \\proofname)
        if not ok and cont in ("fig", "table-wrap", "fig-group", "table-wrap-group"):   # a group's label is the float's: the same words
            custom_re = custom_float_label_re()
            ok = bool(custom_re and custom_re.match(text.strip()))
        if re.fullmatch(r"\(\d+[a-z]?\)", text.strip()):
            ok = True
        # Multi-eq labels: "(9), (10), (11), (12)"
        if re.fullmatch(r"(?:\(\d+[a-z]?\)\s*,\s*)+\(\d+[a-z]?\)", text.strip()):
            ok = True
        # Pure counters in list/equation/sec/statement labels
        if not ok and cont in ("list-item", "disp-formula", "sec", "statement") and re.fullmatch(r"\d+[a-z]?", text.strip()):
            ok = True
        if ok:
            excuses.append(Excuse("assemble", ExcuseReason.LABEL_WORD, f"label@{cont}", words, text))

    # ref-label (XML <ref><label> may be author-year; compare to label/author_label/year_label)
    for ref in root.xpath("//*[local-name()='ref']"):
        rid = ref.get("id")
        # namespaced-safe label child
        lab_el = None
        for ch in ref:
            if _local(ch) == "label":
                lab_el = ch
                break
        if lab_el is None:
            continue
        words = word_list("".join(lab_el.itertext()))
        if not words:
            continue
        src = ref_by_id.get(rid) or {}
        candidates = []
        for k in ("label", "author_label", "year_label", "full_author_label"):
            v = (src.get(k) or "").strip()
            if v:
                candidates.append(v)
        # Combined author-year forms
        al = (src.get("author_label") or "").strip()
        yl = (src.get("year_label") or "").strip()
        if al and yl:
            candidates.append(f"{al}, {yl}")
            candidates.append(f"{al} {yl}")
            candidates.append(f"{al} ({yl})")
        matched = False
        for cand in candidates:
            cw = word_list(cand)
            if not cw:
                continue
            if cw == words or Counter(cw) == Counter(words) or Counter(words) <= Counter(cw) or Counter(cw) <= Counter(words):
                matched = True
                break
        if matched or (src.get("label") and word_list(str(src.get("label"))) and set(words) <= set(word_list(" ".join(candidates)))):
            # Zone must match xml_zone_bags label@ref (and per-ref)
            excuses.append(Excuse("references", ExcuseReason.REF_LABEL, "label@ref", words, al or src.get("label")))
            if rid:
                excuses.append(Excuse("references", ExcuseReason.REF_LABEL, f"ref:{rid}", words, al or src.get("label")))

    # xref-label: xref text equals target label, or is a contiguous subset (e.g. "5" of "Theorem 5")
    labels_by_id = {}
    for el in root.xpath("//*[@id]"):
        lab = None
        for ch in el:
            if _local(ch) == "label":
                lab = ch
                break
        if lab is not None:
            labels_by_id[el.get("id")] = word_list("".join(lab.itertext())) + [
                w for w in _panel_numbers("".join(lab.itertext()), el) if w]   # a link to a panel prints "3d"
    for xref in root.xpath("//*[local-name()='xref']"):
        rid = xref.get("rid") or ""
        rid0 = rid.split()[0] if rid else ""
        words = word_list("".join(xref.itertext()))
        if words and xref.get("specific-use") == "cite-alias":  # \\citetalias prints the \\defcitealias text
            excuses.append(Excuse("links", ExcuseReason.XREF_LABEL, f"xref@{xref.get('ref-type') or '?'}", words, rid0))
            continue
        if words and xref.get("ref-type") == "bibr" and _names_of_cited_refs(root, rid) and \
                Counter(words) <= _names_of_cited_refs(root, rid):
            # \citeauthor*{key} in numeric mode prints the cited authors' names inside the xref (R15): the words are
            # names of the very reference the xref points to, so they are the printed citation, not extras
            excuses.append(Excuse("links", ExcuseReason.XREF_LABEL, "xref@bibr", words, rid0))
            continue
        if not words or rid0 not in labels_by_id:
            continue
        target = labels_by_id[rid0]
        if words == target or Counter(words) <= Counter(target):
            excuses.append(Excuse("links", ExcuseReason.XREF_LABEL, f"xref@{xref.get('ref-type') or '?'}", words, rid0))

    # statement-label
    for lab in root.xpath("//*[local-name()='statement']/*[local-name()='label']"
                          "|//*[local-name()='statement']/*[local-name()='title']"):
        words = word_list("".join(lab.itertext()))
        # strip trailing numbers for name match
        name = " ".join(w for w in words if not w.isdigit())
        if name and name in stmt_names or any(w in stmt_names for w in words):
            excuses.append(Excuse("body", ExcuseReason.STATEMENT_LABEL, "statement/label", words))

    # algorithmic-keyword: bold inside algorithm statement
    for bold in root.xpath("//*[local-name()='statement']//*[local-name()='bold']"):
        # only inside algorithm-ish statements
        stmt = None
        for a in bold.iterancestors():
            if _local(a) == "statement":
                stmt = a; break
        if stmt is None:
            continue
        st = (stmt.get("content-type") or stmt.get("sec-type") or "").lower()
        title = ""
        tel = stmt.find("title")
        if tel is not None:
            title = "".join(tel.itertext()).casefold()
        if "algorithm" not in st and "algorithm" not in title and stmt.get("id", "").startswith("alg") is False:
            # still allow if parent fig/boxed is algorithm — keep permissive on content-type empty
            if "algorithm" not in (stmt.get("id") or "").lower():
                # check ancestor
                if not any("algorithm" in (_local(a) + (a.get("id") or "")).lower() for a in bold.iterancestors()):
                    # Heuristic: statement with bold keywords from closed list
                    pass
        words = word_list("".join(bold.itertext()))
        if words and all(w in algorithmic_keywords() for w in words):
            excuses.append(Excuse("body", ExcuseReason.ALGORITHMIC_KEYWORD, "algorithm/bold", words))

    # meta-name
    for mn in root.xpath("//*[local-name()='meta-name']"):
        words = word_list("".join(mn.itertext()))
        raw = "".join(mn.itertext()).strip().casefold().replace(" ", "-")
        # a meta-name is a metadata label the front model chooses ("Front-matter note"), never printed paper text
        if raw in META_NAME_VOCAB or " ".join(words) in META_NAME_VOCAB or 1 <= len(words) <= 4:
            excuses.append(Excuse("front", ExcuseReason.META_NAME, "custom-meta/meta-name", words))

    # printed-date (title fn / event-desc / pub-history)
    # Assemble always emits event-desc "Date printed in the paper[: <text>]".
    # Allow that fixed template whenever the artefact is present; date tokens
    # come from printed_date (PDF/\today) or, failing that, the event-desc text.
    _MONTH_TO_NUM = {
        "january": "1", "february": "2", "march": "3", "april": "4",
        "may": "5", "june": "6", "july": "7", "august": "8",
        "september": "9", "october": "10", "november": "11", "december": "12",
    }
    event_descs = [
        "".join(el.itertext()).strip()
        for el in root.xpath("//*[local-name()='event-desc']")
    ]
    template = word_list("Date printed in the paper")
    if any(ed.lower().startswith("date printed in the paper") for ed in event_descs):
        for zone in ("front-other", "title-group", "body", "pub-history"):
            excuses.append(Excuse("normalize", ExcuseReason.PRINTED_DATE, zone, template, "event-desc-template"))

    pd = printed_date
    if not pd:
        for ed in event_descs:
            # "Date printed in the paper: October 27, 2026" → take trailing date text
            m = re.match(r"(?i)date printed in the paper:\s*(.+)$", ed.strip())
            if m:
                pd = m.group(1).strip()
                break
    if pd:
        pd_words = word_list(pd)
        pd_set = set(pd_words)
        for mname, mnum in _MONTH_TO_NUM.items():
            if mname in pd_set:
                pd_words = list(pd_words) + [mnum, mnum.zfill(2)]
                break
        extra = []
        for w in pd_words:
            if w.isdigit() and len(w) == 1:
                extra.append(w.zfill(2))
            om = re.match(r"^(\d{1,2})(st|nd|rd|th)$", w)
            if om:
                extra.append(om.group(1))
                extra.append(om.group(1).zfill(2))
        pd_words = list(pd_words) + extra
        # Multiplicity: date may appear in fn + event-desc + day/month/year elements
        pd_words_x3 = list(pd_words) * 3
        for zone in (
            "title-group", "front-other", "body", "pub-date", "pub-history",
        ):
            excuses.append(Excuse("normalize", ExcuseReason.PRINTED_DATE, zone, pd_words_x3, pd))
        for fn in root.xpath("//*[local-name()='fn']"):
            excuses.append(Excuse(
                "normalize", ExcuseReason.PRINTED_DATE,
                f"fn:{fn.get('id') or '?'}", pd_words_x3, pd,
            ))

    # orcid-uri prefix
    for cid in root.xpath("//*[local-name()='contrib-id'][@contrib-id-type='orcid']"):
        text = "".join(cid.itertext())
        if "orcid.org" in text.casefold():
            words = word_list(text.replace("/", " ").replace(":", " ").replace(".", " ").replace("-", " "))
            # only allow the prefix tokens https orcid org — digits of id must match source (not excused as extras from prefix alone)
            prefix_words = [w for w in words if w in ("https", "orcid", "org")]
            if prefix_words:
                excuses.append(Excuse("front", ExcuseReason.ORCID_URI, "contrib-id", prefix_words, "https://orcid.org/"))

    # journal-meta from config
    if config:
        jm = config.get("journal") or config.get("journal_meta") or {}
        # flatten string values
        allowed_vals = []
        def walk(o):
            if isinstance(o, dict):
                for v in o.values(): walk(v)
            elif isinstance(o, list):
                for v in o: walk(v)
            elif isinstance(o, str) and o.strip():
                allowed_vals.append(o)
        walk(jm)
        walk({k: config[k] for k in ("publisher", "journal-id", "issn", "license") if k in config})
        cfg_bag = Counter()
        for v in allowed_vals:
            cfg_bag += bag_from_text(v)
        if cfg_bag:
            excuses.append(Excuse("config", ExcuseReason.JOURNAL_META, "journal-meta", list(cfg_bag.elements()), "config.json"))


    # article-id / license / categories equal to named artefacts (arxiv_meta, config, pid)
    arxiv_meta = (stage_outputs or {}).get("arxiv_meta") or {}
    aid = (arxiv_meta.get("id") or arxiv_meta.get("arxiv_id")
           or (stage_outputs or {}).get("pid") or "")
    if aid:
        excuses.append(Excuse(
            "assemble", ExcuseReason.JOURNAL_META, "front-other",
            list(bag_from_text(str(aid)).elements()), "arxiv_meta/pid",
        ))
        excuses.append(Excuse(
            "assemble", ExcuseReason.JOURNAL_META, "front-other",
            list(bag_from_text(str(aid).replace(".", " ")).elements()), "arxiv_meta/pid",
        ))
    # pub-date day/month/year from arxiv published/updated
    for key in ("published", "updated", "date"):
        raw = arxiv_meta.get(key) or ""
        if not raw:
            continue
        # ISO: 2014-09-01T16:33:02Z → 2014, 09, 01, 9, 1
        m = re.match(r"(\d{4})-(\d{2})-(\d{2})", str(raw))
        if not m:
            continue
        y, mo, d = m.group(1), m.group(2), m.group(3)
        parts = [y, mo, d, str(int(mo)), str(int(d)), mo.lstrip("0") or "0", d.lstrip("0") or "0"]
        excuses.append(Excuse(
            "assemble", ExcuseReason.JOURNAL_META, "pub-date", parts, f"arxiv_meta.{key}",
        ))
        excuses.append(Excuse(
            "assemble", ExcuseReason.JOURNAL_META, "front-other", parts, f"arxiv_meta.{key}",
        ))
    lic = arxiv_meta.get("license") or ""
    if not lic and config:
        lic = config.get("license_url") or config.get("license") or ""
        if isinstance(lic, dict):
            lic = lic.get("url") or lic.get("href") or ""
    if isinstance(lic, str) and lic.strip():
        excuses.append(Excuse(
            "assemble", ExcuseReason.JOURNAL_META, "permissions",
            list(bag_from_text(lic).elements()), "arxiv_meta.license",
        ))
    # DOI article-id (10.48550/arXiv.... or the published DOI) from arxiv_meta / XML equality
    doi_vals = []
    if arxiv_meta.get("published_doi"):
        doi_vals.append(str(arxiv_meta["published_doi"]))
    # arxiv mirror DOI
    if aid:
        doi_vals.append(f"10.48550/arXiv.{aid}")
        # strip version suffix for DOI
        base_id = re.sub(r"v\d+$", "", str(aid))
        doi_vals.append(f"10.48550/arXiv.{base_id}")
    for dv in doi_vals:
        excuses.append(Excuse(
            "assemble", ExcuseReason.JOURNAL_META, "front-other",
            list(bag_from_text(dv.replace("/", " ").replace(".", " ")).elements()),
            "doi",
        ))
    for key in ("categories", "category", "primary_category"):
        val = arxiv_meta.get(key)
        vals = val if isinstance(val, list) else ([val] if isinstance(val, str) and val.strip() else [])
        for v in vals:
            excuses.append(Excuse(
                "assemble", ExcuseReason.JOURNAL_META, "article-categories",
                list(bag_from_text(str(v).replace(".", " ")).elements()), "arxiv_meta",
            ))
    # Fixed journal subject headings (not from the paper body)
    for fixed in ("Research Article", "research article"):
        excuses.append(Excuse(
            "assemble", ExcuseReason.JOURNAL_META, "article-categories",
            list(bag_from_text(fixed).elements()), "journal-subject",
        ))
    if arxiv_meta.get("published_doi"):
        # assemble marks a paper with a published version as a preprint:
        # <article-version article-version-type="status">preprint</article-version>
        excuses.append(Excuse(
            "assemble", ExcuseReason.JOURNAL_META, "front-other", ["preprint"], "article-version",
        ))
    for key in ("published", "updated", "pub_date", "date"):
        val = arxiv_meta.get(key)
        if isinstance(val, str) and val.strip():
            excuses.append(Excuse(
                "assemble", ExcuseReason.JOURNAL_META, "pub-date",
                list(bag_from_text(val.replace("-", " ")).elements()), "arxiv_meta",
            ))

    # funding-from-ack (only keep mode): statement and award-group words ⊆ ack∪front
    if funding_mode == "keep":
        ack_text = " ".join("".join(a.itertext()) for a in root.xpath("//*[local-name()='ack']"))
        # also front funding prose often lives in author thanks / acknowledgements body
        front_fund = " ".join(
            "".join(a.itertext()) for a in root.xpath(
                "//*[local-name()='funding-statement' or local-name()='ack']"
            )
        )
        ack_bag = bag_from_text(ack_text) + bag_from_text(front_fund)
        for fs in root.xpath("//*[local-name()='funding-statement']"):
            words = word_list("".join(fs.itertext()))
            if words and Counter(words) <= ack_bag:
                excuses.append(Excuse("assemble", ExcuseReason.FUNDING_FROM_ACK, "funding-statement", words))
        # award institutions / award-id that appear in the statement or ack
        for fs in root.xpath(
            "//*[local-name()='funding-group']//*[local-name()='funding-source'"
            " or local-name()='award-id' or local-name()='principal-award-recipient']"
        ):
            words = word_list("".join(fs.itertext()))
            if words and Counter(words) <= ack_bag:
                excuses.append(Excuse("assemble", ExcuseReason.FUNDING_FROM_ACK, "funding-group", words))

    # ref-identifier: pub-id / ext-link / uri values equal to a source field of the reference
    for ref in root.xpath("//*[local-name()='ref']"):
        rid = ref.get("id") or "?"
        src = ref_by_id.get(rid) or {}
        raw = (src.get("raw") or {})
        fields = raw.get("fields") or src.get("fields") or {}
        allowed_ids = set()
        for k, v in {**fields, **{kk: vv for kk, vv in src.items() if isinstance(vv, str)}}.items():
            if v:
                allowed_ids.add(str(v).strip())
        for el in ref.xpath(".//*[local-name()='pub-id' or local-name()='ext-link' or local-name()='uri']"):
            val = "".join(el.itertext()).strip()
            if not val:
                continue
            # equality against allowed artefact values (or substring for URL wrappers)
            ok = val in allowed_ids or any(val in a or a in val for a in allowed_ids if a)
            if ok:
                words = word_list(val.replace("/", " ").replace(".", " ").replace(":", " ").replace("-", " "))
                excuses.append(Excuse("references", ExcuseReason.REF_IDENTIFIER, f"ref:{rid}", words, val))

    # structured-copy: email/aff exact substring of same-contrib author-notes
    for contrib in root.xpath("//*[local-name()='contrib']"):
        notes = []
        # author-notes linked via rid/xref or following
        for xref in contrib.xpath(".//*[local-name()='xref'][@ref-type='author-notes' or @ref-type='fn']"):
            rid = xref.get("rid") or ""
            for fn in root.xpath(f"//*[@id='{rid}']"):
                notes.append("".join(fn.itertext()))
        # also emails inside contrib
        note_joined = " ".join(notes)
        for email in contrib.xpath(".//*[local-name()='email']"):
            val = "".join(email.itertext()).strip()
            if val and note_joined and val in note_joined:
                excuses.append(Excuse("front", ExcuseReason.STRUCTURED_COPY, "contrib/email", word_list(val.replace("@", " ").replace(".", " ")), val))
        # aff via xref
        for xref in contrib.xpath(".//*[local-name()='xref'][@ref-type='aff']"):
            rid = xref.get("rid") or ""
            for aff in root.xpath(f"//*[@id='{rid}']"):
                val = "".join(aff.itertext())
                # structured-copy only when note holds the same text
                if notes and any(val.strip() and val.strip() in n for n in notes):
                    excuses.append(Excuse("front", ExcuseReason.STRUCTURED_COPY, "aff", word_list(val), val[:80]))

    # citet-author: harder — mark words immediately before bibr xref when source used citet
    # Deferred exact check: excuse author-year label prefix when references.json has natbib label
    for xref in root.xpath("//*[local-name()='xref'][@ref-type='bibr']"):
        rid = (xref.get("rid") or "").split()[0]
        # look at preceding text sibling
        prev = xref.getprevious()
        prev_text = ""
        if xref.getparent() is not None and xref.getparent().text and xref.getparent()[0] is xref:
            prev_text = xref.getparent().text or ""
        if xref.prefix is None and (xref.getprevious() is not None):
            prev = xref.getprevious()
            prev_text = (prev.tail or "") if prev is not None else prev_text
        # Actually: text immediately before = xref's previous tail or parent text
        # Use xpath preceding text
        # Simpler heuristic: if xref text looks like year "(2020)" and preceding sibling text has capitalized words
        pass  # filled in extras pass via citet detection below

    return excuses


def allowed_bag_for_zone(excuses: list[Excuse], zone: str) -> Counter:
    bag: Counter = Counter()
    for e in excuses:
        if e.zone == zone or (zone.startswith("ref:") and e.zone == zone) or (
            zone.startswith("label@") and e.zone == zone
        ) or (zone.startswith("xref@") and e.zone.startswith("xref@")):
            bag += Counter(e.words)
        # generated headings apply to title@*
        if e.reason == ExcuseReason.GENERATED_HEADING and zone.startswith("title@"):
            bag += Counter(e.words)
        if e.reason == ExcuseReason.JOURNAL_META and zone in (
            "journal-meta", "permissions", "pub-date", "article-categories", "front-other"
        ):
            bag += Counter(e.words)
        if e.reason == ExcuseReason.FUNDING_FROM_ACK and zone in ("funding-statement", "funding-group"):
            bag += Counter(e.words)
        if e.reason == ExcuseReason.STRUCTURED_COPY and zone in ("contrib/email", "aff", "author-notes"):
            bag += Counter(e.words)
        if e.reason == ExcuseReason.PRINTED_DATE and (zone.startswith("fn:") or zone in ("title-group", "front-other", "body", "pub-date", "pub-history", e.zone)):
            bag += Counter(e.words)
        if e.reason == ExcuseReason.ORCID_URI and zone == "contrib-id":
            bag += Counter(e.words)
        if e.reason == ExcuseReason.ALGORITHMIC_KEYWORD and (zone in ("body", "float", "back") or zone.startswith("float:")):
            bag += Counter(e.words)
        if e.reason == ExcuseReason.STATEMENT_LABEL and zone in ("body", "label@statement"):
            bag += Counter(e.words)
        if e.reason == ExcuseReason.META_NAME and zone.startswith("custom-meta"):
            bag += Counter(e.words)
        if e.reason == ExcuseReason.REF_IDENTIFIER and zone == e.zone:
            bag += Counter(e.words)
        if e.reason == ExcuseReason.REF_LABEL and zone == e.zone:
            bag += Counter(e.words)
        if e.reason == ExcuseReason.LABEL_WORD and zone == e.zone:
            bag += Counter(e.words)
        if e.reason == ExcuseReason.XREF_LABEL and zone.startswith("xref@"):
            bag += Counter(e.words)
        if e.reason == ExcuseReason.REF_LABEL and zone in ("label@ref", e.zone):
            bag += Counter(e.words)
    return bag


_NAMED_REF_RE = re.compile(r"\\(autoref|cref|Cref|nameref)\*?\s*\{([^{}]*)\}")


def autoref_name_excuses(root, flat: str) -> list[Excuse]:
    """Table A autoref-name: \\autoref and cleveref's \\cref / \\Cref print the counter's name
    before the number ("Section 2", "eq. (3)", "Figs. 2 and 3"), so the xref holds a name word
    its target's <label> lacks. Excused only when the xref text is exactly one of the paper's
    names (src/refnames.py: hyperref autoref names when the source uses \\autoref; cleveref names
    with the package options and the source's \\crefname / \\Crefname when it uses \\cref) followed
    by words of the target's label, and never for more xrefs than the source has \\autoref /
    \\cref / \\Cref keys. \\nameref prints the target's title: excused only when the xref text is
    that title word for word, and never for more xrefs than the source has \\nameref keys."""
    from src.refnames import autoref_names, cleveref_names  # noqa: PLC0415

    keys: Counter = Counter()
    for m in _NAMED_REF_RE.finditer(flat or ""):
        kind = {"cref": "cref", "Cref": "cref", "nameref": "nameref"}.get(m.group(1), "autoref")
        keys[kind] += len([k for k in m.group(2).split(",") if k.strip()])
    budget, title_budget = keys["autoref"] + keys["cref"], keys["nameref"]
    if not budget and not title_budget:
        return []
    raw: set[str] = set(autoref_names(flat).values()) if keys["autoref"] else set()
    if keys["cref"]:
        for forms in cleveref_names(flat).values():
            for pair in forms.values():
                raw.update(pair)
    names = sorted({tuple(word_list(v)) for v in raw if word_list(v)}, key=len, reverse=True)
    labels_by_id: dict[str, list[str]] = {}
    titles_by_id: dict[str, list[str]] = {}
    for el in root.xpath("//*[@id]"):
        lab = next((ch for ch in el if _local(ch) == "label"), None)
        if lab is not None:
            labels_by_id[el.get("id")] = word_list("".join(lab.itertext()))
        title = next((ch for ch in el if _local(ch) == "title"), None)
        if title is None:
            cap = next((ch for ch in el if _local(ch) == "caption"), None)
            title = next((ch for ch in cap if _local(ch) == "title"), None) if cap is not None else None
        if title is not None:
            titles_by_id[el.get("id")] = word_list("".join(title.itertext()))
    out: list[Excuse] = []
    n_name = n_title = 0
    for xref in root.xpath("//*[local-name()='xref']"):
        if n_name >= budget and n_title >= title_budget:
            break
        rid0 = (xref.get("rid") or "").split()[0] if xref.get("rid") else ""
        words = word_list("".join(xref.itertext()))
        if not words:
            continue
        if n_title < title_budget and titles_by_id.get(rid0) == words:
            out.append(Excuse("body", ExcuseReason.AUTOREF_NAME, f"xref@{xref.get('ref-type') or '?'}",
                              words, f"\\nameref: title of {rid0}"))
            n_title += 1
            continue
        target = labels_by_id.get(rid0)
        if n_name >= budget or target is None:
            continue
        for name in names:
            rest = words[len(name):]
            if tuple(words[:len(name)]) == name and rest and Counter(rest) <= Counter(target):
                out.append(Excuse("body", ExcuseReason.AUTOREF_NAME, f"xref@{xref.get('ref-type') or '?'}",
                                  words, f"{' '.join(name)} + label of {rid0}"))
                n_name += 1
                break
    return out


def citet_author_excuses(root, refs: list[dict] | None, flat: str) -> list[Excuse]:
    """Table A citet-author: author part before bibr xref when source has \\citet/\\citeauthor."""
    excuses: list[Excuse] = []
    if not re.search(r"\\(?:citet|citeauthor|Citeauthor|Citet)(?![A-Za-z])", flat or ""):
        return excuses
    # Build natbib author-part from references labels like "Breuleux et al.(2010)Breuleux, Bengio..."
    by_id = {r.get("id"): r for r in (refs or []) if r.get("id")}
    for xref in root.xpath("//*[local-name()='xref'][@ref-type='bibr']"):
        rid = (xref.get("rid") or "").split()[0]
        src = by_id.get(rid) or {}
        # Prefer author_label (numeric + author-year); else parse natbib label
        author_part = (src.get("author_label") or "").strip()
        if not author_part:
            label = src.get("label") or ""
            m = re.match(r"^(.+?)\s*\(\d", label)
            author_part = m.group(1).strip() if m else ""
        if not author_part:
            continue
        author_part = author_part.replace(r"{\em et~al.}", "et al.").replace("et~al.", "et al.")
        author_part = re.sub(r"\{\\em\s+([^}]*)\}", r"\1", author_part)
        author_part = re.sub(r"\\em\s+", "", author_part)
        # preceding text words
        parent = xref.getparent()
        if parent is None:
            continue
        # Get text immediately before this xref within parent
        pieces = []
        if parent.text and len(parent) and parent[0] is xref:
            pieces.append(parent.text)
        for child in parent:
            if child is xref:
                break
            if child.tail:
                pieces.append(child.tail)
        prev = "".join(pieces)
        prev_words = word_list(prev)
        auth_words = word_list(author_part)
        xref_words = word_list("".join(xref.itertext()))
        # allow if author words appear at end of prev (classic citet rendering)
        if auth_words and prev_words[-len(auth_words):] == auth_words:
            excuses.append(Excuse("links", ExcuseReason.CITET_AUTHOR, "body", auth_words, author_part))
        elif auth_words and Counter(auth_words) <= Counter(prev_words):
            excuses.append(Excuse("links", ExcuseReason.CITET_AUTHOR, "body", auth_words, author_part))
        # links stage often wraps the whole author-year label inside the xref
        if auth_words and (
            xref_words == auth_words
            or (len(auth_words) <= len(xref_words) and xref_words[:len(auth_words)] == auth_words)
            or Counter(auth_words) <= Counter(xref_words)
        ):
            excuses.append(Excuse("links", ExcuseReason.CITET_AUTHOR, "xref@bibr", auth_words, author_part))
    return excuses


def diff(
    src_bag: Counter,
    got_zones: dict[str, Counter],
    allow: list[Excuse],
    *,
    per_ref_src: dict[str, Counter] | None = None,
) -> Report:
    """CHK-01 extras: per-zone got − source − allowed. Global source bag used for body/front;
    per-ref source bags when provided.
    """
    report = Report()
    # Global non-ref got
    global_got = Counter()
    ref_got = {}
    for z, c in got_zones.items():
        if z.startswith("ref:"):
            ref_got[z] = c
        else:
            global_got += c

    # Allowed words total (for non-ref zones)
    extras_by_zone: dict[str, Counter] = {}
    for z, c in got_zones.items():
        if z.startswith("ref:"):
            continue
        allowed = allowed_bag_for_zone(allow, z)
        # For global compare: zone extras relative to global source is wrong;
        # plan wants per-zone source spans. Approximation: extras = zone_got - src - allowed
        # using global src (conservative: may under-count extras that cancel across zones).
        # Better: extras_zone = zone_got - allowed; then subtract src once globally.
        extras_by_zone[z] = c - allowed

    # Subtract source from the sum of zone extras
    pooled = Counter()
    for c in extras_by_zone.values():
        pooled += c
    residual = pooled - src_bag

    # Attribute residual back to zones that hold the words
    attributed: dict[str, Counter] = {}
    for w, n in residual.items():
        left = n
        holders = sorted(
            ((z, extras_by_zone[z][w]) for z in extras_by_zone if extras_by_zone[z][w]),
            key=lambda x: -x[1],
        )
        for z, avail in holders:
            take = min(left, avail)
            if take:
                attributed.setdefault(z, Counter())[w] += take
                left -= take
            if not left:
                break

    # Per-ref extras
    per_ref_src = per_ref_src or {}
    for z, c in ref_got.items():
        rid = z.split(":", 1)[1]
        src = per_ref_src.get(rid) or per_ref_src.get(z) or Counter()
        allowed = allowed_bag_for_zone(allow, z)
        # also label words from ref-label excuses
        extra = c - src - allowed
        if extra:
            attributed[z] = extra

    report.extras = {z: dict(c) for z, c in sorted(attributed.items(), key=lambda kv: -sum(kv[1].values()))}
    report.extras_total = sum(sum(c.values()) for c in attributed.values())
    report.zones = {z: sum(c.values()) for z, c in attributed.items()}
    return report


def check_words_extras(
    pid: str,
    root,
    inv: dict,
    flat_tex: str,
    *,
    macros: dict | None = None,
    refs: list[dict] | None = None,
    config: dict | None = None,
    drops: list | None = None,
    shadow: bool = True,
    funding_mode: str = "keep",
) -> dict:
    """Run CHK-01; return fidelity-check-shaped dict.

    shadow=True → ok always True but data carries residual (warn/report).
    shadow=False → ok False when extras_total > 0 (error), unless only known
    Paid-FIX-14d papers' N-07 residuals (caller decides promotion).
    """
    from src.common import stage_dir

    files_dir = stage_dir(pid, "sources", create=False) / "files"
    if not files_dir.is_dir():
        files_dir = None

    from src.common import read_json
    structure = {}
    try:
        structure = read_json(stage_dir(pid, "structure", create=False) / "structure.json")
    except Exception:
        structure = {}
    arxiv_meta = {}
    try:
        arxiv_meta = read_json(stage_dir(pid, "sources", create=False) / "arxiv_meta.json")
    except Exception:
        arxiv_meta = {}

    base = Counter({normalize_word(k): v for k, v in (inv.get("words") or {}).items()})
    # drops already removed from inventory typically; still
    src = enrich_source_bag(
        base, flat_tex, pid=pid, macros=macros, refs=refs, files_dir=files_dir,
        structure=structure,
    )

    printed = ""
    try:
        import src.frontclean as _frontclean
        from src.common import INPUT_DIR as _INPUT_DIR
        _frontclean.INPUT_DIR = _INPUT_DIR
        if re.search(r"\\today(?![A-Za-z])", flat_tex or ""):
            printed, _ = _frontclean.printed_date_from_pdf(pid)
        if not printed:
            # Assemble may still emit event-desc via resolve_front_date (no \today)
            from src.common import read_json as _rj
            from src.common import stage_dir as _sd
            try:
                _front = _rj(_sd(pid, "front", create=False) / "front.json")
            except Exception:
                _front = {}
            _iso, _text = _frontclean.resolve_front_date(_front, pid)
            printed = _text or ""
    except Exception:
        printed = ""

    allow = allowlist(
        root,
        {"pid": pid, "arxiv_meta": arxiv_meta},
        macros=macros,
        refs=refs,
        config=config,
        printed_date=printed,
        funding_mode=funding_mode,
    )
    allow.extend(citet_author_excuses(root, refs, flat_tex))
    allow.extend(autoref_name_excuses(root, flat_tex))

    got_zones = xml_zone_bags(root)

    # per-ref source bags
    per_ref_src: dict[str, Counter] = {}
    for r in refs or []:
        rid = r.get("id")
        if not rid:
            continue
        if r.get("element"):
            # structured: fields + people (S-6 already in global; per-ref for extras)
            entry = (r.get("raw") or {})
            # reuse ref_source_words when we have a parse entry
            bag = Counter()
            fields = entry.get("fields") or {}
            for k, v in fields.items():
                bag += bag_from_text(tex_text(v or ""))
            for role in (entry.get("people") or {}).values():
                for p in role or []:
                    if isinstance(p, dict):
                        for part in ("given", "surname", "prefix", "suffix", "collab"):
                            bag += bag_from_text(p.get(part) or "")
            # also unstructured text
            per_ref_src[rid] = bag
        else:
            per_ref_src[rid] = bag_from_text(re.sub(r"\[\[ref:[^\]]+\]\]", " ", r.get("text") or ""))

    # REVIEW 2.4: the bibliography's words are its own references' (per-ref zones below); they are
    # no allowance for words inserted into the body, abstract or notes.
    bib_bag: Counter = Counter()
    for bag in per_ref_src.values():
        bib_bag += bag
    report = diff(src - bib_bag, got_zones, allow, per_ref_src=per_ref_src)
    report.shadow = shadow

    # Build first-50 sample
    samples = {}
    for z, words in report.extras.items():
        samples[z] = list(Counter(words).elements())[:50]

    blocking = []
    if report.extras_total and not shadow:
        for z, words in report.extras.items():
            for w, n in Counter(words).items():
                blocking.append({"zone": z, "word": w, "n": n, "why": "unexplained extra"})
    report.blocking = blocking

    ok = True if shadow else (report.extras_total == 0)
    detail = (
        f"CHK-01 extras_total={report.extras_total} zones={report.zones}"
        + (" [shadow]" if shadow else "")
    )
    return {
        "check": "words_extras",
        "ok": ok,
        "detail": detail,
        "data": {
            "level": "info" if shadow else ("error" if report.extras_total else "info"),
            "extras_total": report.extras_total,
            "zones": report.zones,
            "extras": {z: dict(Counter(ws).most_common(40)) for z, ws in report.extras.items()},
            "samples": samples,
            "blocking": blocking,
            "shadow": shadow,
            "s_parts": {k: sum(v.values()) for k, v in source_completeness_bag(
                flat_tex, pid=pid, macros=macros, refs=refs, files_dir=files_dir
            ).items()},
        },
    }



# =====================================================================
# CP3c/CP4: CHK-02 / CHK-04 / CHK-07 / CHK-11 membership / CHK-12 helpers / CHK-14 / CHK-15
# =====================================================================

_MML_NS = "http://www.w3.org/1998/Math/MathML"
_FLOAT_ENV_RE = re.compile(
    r"\\begin\{((?:wrap|sideways)?(?:figure|table)\*?|algorithm\*?)\}"
)


def float_env_re():
    """_FLOAT_ENV_RE plus the document's own float environments (digest_forms.registered_float_envs)."""
    from src.digest_forms import registered_float_envs
    extra = tuple(sorted(registered_float_envs()))
    return _float_env_re_for(extra) if extra else _FLOAT_ENV_RE


@functools.lru_cache(maxsize=8)
def _float_env_re_for(extra: tuple[str, ...]):
    alt = "|".join(re.escape(e) + r"\*?" for e in extra)
    return re.compile(r"\\begin\{((?:wrap|sideways)?(?:figure|table)\*?|algorithm\*?|" + alt + r")\}")
_FIGURE_PANEL_ENV_RE = re.compile(r"^(?:wrap|sideways)?figure\*?$")
_TABLE_PANEL_ENV_RE = re.compile(r"^(?:wrap|sideways)?table\*?$")
_LAYOUT_CELL_RE = re.compile(r"^[lcrp|@{}!\s\[\]0-9.]*$", re.I)


def _seq_source_deletions(src_toks: list[str], got_toks: list[str]) -> int:
    """Count source-side deletions (delete + source side of replace) via SequenceMatcher."""
    import difflib
    sm = difflib.SequenceMatcher(None, src_toks, got_toks, autojunk=False)
    n = 0
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "delete":
            n += i2 - i1
        elif tag == "replace":
            n += i2 - i1
    return n


def _find_env_end(text: str, env: str, start: int) -> int:
    depth = 0
    pat = re.compile(r"\\(begin|end)\s*\{" + re.escape(env) + r"\}")
    for m in pat.finditer(text, start):
        depth += 1 if m.group(1) == "begin" else -1
        if depth == 0:
            return m.end()
    return len(text)


def _minipage_bodies(text: str) -> list[tuple[int, str]]:
    """(start, inner) of each minipage in document order; inner is after optional pos + width."""
    from src.texutil import read_arg

    out = []
    for m in re.finditer(r"\\begin\s*\{minipage\}", text):
        e = _find_env_end(text, "minipage", m.start())
        j = m.end()
        _, j = read_arg(text, j, optional=True)
        width, j = read_arg(text, j)
        if width is None:
            continue
        inner = re.sub(r"\\end\s*\{minipage\}\s*$", "", text[j:e])
        out.append((m.start(), inner))
    return out


def _parbox_bodies(text: str) -> list[tuple[int, str]]:
    """(start, body) of each \\parbox[..][..][..]{width}{body}, parsed with read_arg."""
    from src.texutil import read_arg

    out = []
    for m in re.finditer(r"\\parbox\*?(?![A-Za-z])", text):
        j = m.end()
        for _ in range(3):
            opt, k = read_arg(text, j, optional=True)
            if opt is None:
                break
            j = k
        width, j = read_arg(text, j)
        if width is None:
            continue
        body, j = read_arg(text, j)
        if body is None:
            continue
        out.append((m.start(), body))
    return out


_SUBFLOAT_TOKEN_RE = re.compile(
    r"\\begin\s*\{(sub(?:figure|table))\}|\\subfloat(?![A-Za-z@])|\\subcaptionbox(?![A-Za-z@])(\*?)")
# a table float: a `\subcaption` of a minipage is a panel of the `subtable` counter as well (latexfix._minipage_panels)
_SUBFLOAT_TOKEN_TABLE_RE = re.compile(_SUBFLOAT_TOKEN_RE.pattern + r"|(?P<minisub>\\subcaption(?![A-Za-z@*]))")


def _captioned_panel_kinds(unit_body: str, default_kind: str = "figure") -> list[str]:
    """The kind (figure / table) of each captioned panel of a float unit, source order. Only a captioned panel prints
    a letter and steps its own counter: subfigure / subtable environment with a \\caption (also an empty one; not
    \\caption*), \\subfloat[..]{..} (no optional argument: no label), \\subcaptionbox (not *). The package commands
    step the counter of the float they stand in (`default_kind`: a `\\subfloat` in a table float is a subtable); in a
    table float a `\\subcaption` is a panel too."""
    kinds, i = [], 0
    token_re = _SUBFLOAT_TOKEN_TABLE_RE if default_kind == "table" else _SUBFLOAT_TOKEN_RE
    while True:
        m = token_re.search(unit_body, i)
        if not m:
            return kinds
        i = m.end()
        if m.group(1):
            kind, depth, j = m.group(1)[3:], 1, m.end()
            for e in re.finditer(r"\\(begin|end)\s*\{" + m.group(1) + r"\}", unit_body[m.end():]):
                depth += 1 if e.group(1) == "begin" else -1
                if depth == 0:
                    j = m.end() + e.start()
                    i = m.end() + e.end()
                    break
            captioned = bool(re.search(r"\\caption(?![A-Za-z@])(?!\s*\*)", unit_body[m.end():j]))
        elif m.groupdict().get("minisub"):
            kind, captioned = "table", True
        else:
            kind = default_kind
            captioned = (m.group(2) == "" if m.group(2) is not None
                         else unit_body[skip_ws(unit_body, m.end()):].startswith("["))
        if captioned:
            kinds.append(kind)


def _source_subfloat_labels(unit_body: str, styles: dict, start: dict | None = None, default_kind: str = "figure") -> list[str]:
    """Letters the sub-caption packages print in a figure unit, read from the source here (not the
    walker's rule, which counts captions in the pandoc tree). `start` is how many captioned panels of each kind
    the counter has already stepped when the unit begins: 0, or the previous floats' panels when the unit holds
    \\ContinuedFloat (the caption package does not restart the panel counter there: (c), (d)); see
    `_panel_chain_starts`. [] when a needed style is unknown: the walker leaves those labels out too."""
    from src.float_counters import format_panel_letter
    labels, count = [], {"figure": 0, "table": 0, **(start or {})}
    for kind in _captioned_panel_kinds(unit_body, default_kind):
        count[kind] += 1
        lab = format_panel_letter(count[kind], styles.get(kind, "unknown"))
        if not lab:
            return []
        labels.append(lab)
    return labels


def _unit_float_kind(env: str) -> str | None:
    """figure / table for a float environment name the panel counters follow, else None."""
    from src.float_counters import FIGURE_ENVS, TABLE_ENVS
    base = (env or "")
    return "figure" if base in FIGURE_ENVS else "table" if base in TABLE_ENVS else None


def _panel_chain_starts(units: list[dict], continues: dict | None) -> list[dict]:
    """Per source float unit, how many captioned panels each kind's counter has already stepped when the unit begins.
    A float restarts its kind's panel counter, unless it holds \\ContinuedFloat and the continuation is read
    (`continues[kind]`, float_counters.subfloat_continues: the plain caption-package form, the verified style): then
    the letters go on from the previous float's last panel, down a chain of continued floats. Units split out of one
    float environment (more than one \\caption) are one float: only the first of them is a new float."""
    starts, run = [], {"figure": 0, "table": 0}
    for u in units:
        fkind = _unit_float_kind(u.get("kind") or "")
        if fkind is not None and u.get("part", 0) == 0:
            continued = bool((continues or {}).get(fkind)) and re.search(r"\\ContinuedFloat(?![A-Za-z@])", u.get("body") or "")
            if not continued:
                run[fkind] = 0
        starts.append(dict(run))
        for kind in _captioned_panel_kinds(u.get("body") or "", fkind or "figure"):
            run[kind] += 1
    return starts


# what makes a table float a group of panels (latexfix.table_panels): subtable, \\subfloat, \\subcaptionbox, a minipage's \\subcaption
_TABLE_PANEL_RE = re.compile(r"\\begin\s*\{subtable\}|\\subfloat(?![A-Za-z@])|\\subcaptionbox(?![A-Za-z@])|\\subcaption(?![A-Za-z@*])")


def _source_panel_labels(unit_body: str, env: str = "", style: str | dict = "alph", start: dict | None = None) -> list[str]:
    """Panel markers in a figure/wrapfigure/sidewaysfigure unit, source order.

    Hand-typed minipage/parbox/tabular markers win. Otherwise the sub-caption package letters
    (_source_subfloat_labels; `style` is the \\thesubfigure style or {kind: style}).
    Table/algorithm units and minipage candidates containing \\includegraphics are ignored.
    """
    from src.layout import canonical_panel, is_panel_marker, panel_plain

    if _TABLE_PANEL_ENV_RE.fullmatch(env or ""):   # a table float: only the caption package's letters of its subtables
        styles = style if isinstance(style, dict) else {"figure": style, "table": style}
        if not _TABLE_PANEL_RE.search(unit_body):
            return []
        return _source_subfloat_labels(unit_body, styles, start, "table")
    if not _FIGURE_PANEL_ENV_RE.fullmatch(env or ""):
        return []
    cands = _minipage_bodies(unit_body) + _parbox_bodies(unit_body)
    cands.sort(key=lambda x: x[0])
    labels = []
    for _, inner in cands:
        if re.search(r"\\includegraphics\b", inner):
            continue
        mark = canonical_panel(panel_plain(inner))
        if is_panel_marker(mark):
            labels.append(mark)
    if labels:
        return labels
    tab = _source_tabular_panel_labels(unit_body)
    if tab:
        return tab
    styles = style if isinstance(style, dict) else {"figure": style, "table": style}
    return _source_subfloat_labels(unit_body, styles, start)


_DOTS_CELL_RE = re.compile(r"^\\(?:l?dots|cdots|ldots|dotsb|dotsc|dotsi|dotsm)\*?$|^\.{2,}$|^…$")
_TABULAR_ENV_RE = re.compile(r"\\begin\{(tabular\*?|tabularx|longtable|tabulary)\}")
_FIGURE_ENV_AT_RE = re.compile(r"\\begin\{((?:wrap|sideways)?figure\*?)\}")
_WORD3_RE = re.compile(r"[A-Za-z]{3,}")


def _pos_in_figure(text: str, pos: int) -> bool:
    for m in _FIGURE_ENV_AT_RE.finditer(text):
        e = _find_env_end(text, m.group(1), m.start())
        if m.start() <= pos < e:
            return True
    return False


def _is_panel_grid_inner(inner: str) -> bool:
    """True when a tabular body (colspec already stripped) is only images + markers + dots."""
    imgs = re.findall(r"\\includegraphics\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}", inner)
    leftover = re.sub(r"\\includegraphics\s*(?:\[[^\]]*\])?\s*\{[^}]*\}", " ", inner)
    leftover = re.sub(r"\\(?:l?dots|cdots|ldots|dotsb|dotsc|dotsi|dotsm)(?![A-Za-z])", " ", leftover)
    leftover = re.sub(
        r"\\(?:centering|hfill|hline|toprule|midrule|bottomrule|quad|qquad|vspace|hspace"
        r"|small|large|Large)\*?(?:\s*\[[^\]]*\])?(?:\s*\{[^}]*\})?",
        " ", leftover,
    )
    leftover = re.sub(r"\\(?:caption|label)\s*\{[^}]*\}", " ", leftover)
    leftover = re.sub(r"[&\\\\]+", " ", leftover)
    leftover = re.sub(r"\([A-Za-z]\)|[A-Za-z]\)|\.{3}|…", " ", leftover)
    leftover = re.sub(r"[{}|*@!<>=\[\]]+", " ", leftover)
    leftover = re.sub(r"\s+", " ", leftover).strip()
    return len(imgs) >= 2 and not _WORD3_RE.findall(leftover)


def _panel_labels_from_tex_tabular(inner: str) -> list[str]:
    """Walker-style pairing of image cells with same-column/same-cell markers. No invented letters."""
    from src.layout import canonical_panel, is_panel_marker, panel_plain

    rows = re.split(r"\\\\", inner)
    grid: list[list[tuple[str, str]]] = []
    n_img = 0
    for row in rows:
        if not row.strip():
            continue
        kinds: list[tuple[str, str]] = []
        for cell in row.split("&"):
            if re.search(r"\\includegraphics\b", cell):
                leftover = re.sub(r"\\includegraphics\s*(?:\[[^\]]*\])?\s*\{[^}]*\}", " ", cell)
                leftover = canonical_panel(panel_plain(leftover))
                mark = leftover if is_panel_marker(leftover) else ""
                kinds.append(("image", mark))
                n_img += 1
                continue
            plain = canonical_panel(panel_plain(cell))
            raw_plain = panel_plain(cell).strip()
            if is_panel_marker(plain) or is_panel_marker(raw_plain):
                kinds.append(("marker", plain if is_panel_marker(plain) else raw_plain))
            elif not raw_plain or _DOTS_CELL_RE.fullmatch(raw_plain) or _DOTS_CELL_RE.fullmatch(plain):
                kinds.append(("dots" if raw_plain else "empty", ""))
            elif _WORD3_RE.search(raw_plain):
                return []
            else:
                kinds.append(("empty", ""))
        if kinds:
            grid.append(kinds)
    if n_img < 2 or not grid:
        return []
    images: list[tuple[int, int, str]] = []
    markers: dict[tuple[int, int], str] = {}
    for r, row in enumerate(grid):
        for c, (kind, mark) in enumerate(row):
            if kind == "image":
                images.append((r, c, mark))
            elif kind == "marker" and mark:
                markers[(r, c)] = mark
    used: set[tuple[int, int]] = set()
    out = []
    for r, c, mark in images:
        lab = mark
        if not lab:
            cands = [(rr, cc) for (rr, cc) in markers if cc == c and (rr, cc) not in used and rr != r]
            cands.sort(key=lambda x: (0 if x[0] > r else 1, abs(x[0] - r)))
            if cands:
                lab = markers[cands[0]]
                used.add(cands[0])
        out.append(lab or "")
    return out if any(out) else []


def _source_tabular_panel_labels(unit_body: str) -> list[str]:
    from src.texutil import read_arg

    labels: list[str] = []
    i = 0
    while True:
        m = re.search(r"\\begin\{(tabular\*?|tabularx|tabulary|array)\}", unit_body[i:])
        if not m:
            break
        env = m.group(1)
        e = _find_env_end(unit_body, env, i + m.start())
        inner = re.sub(r"\\end\s*\{" + re.escape(env) + r"\}\s*$", "", unit_body[i + m.end():e])
        j = 0
        opt, k = read_arg(inner, 0, optional=True)
        if opt is not None:
            j = k
        col, k = read_arg(inner, j)
        if col is not None:
            inner = inner[k:]
        labs = _panel_labels_from_tex_tabular(inner)
        if labs:
            labels.extend(labs)
        i = e
    return labels


def _skip_figure_panel_tabular(text: str, start: int, inner: str) -> bool:
    return _pos_in_figure(text, start) and _is_panel_grid_inner(inner)


# a panel group and the element its panels are: figures (<fig-group>/<fig>) and tables (<table-wrap-group>/<table-wrap>)
_PANEL_GROUPS = {"fig-group": "fig", "table-wrap-group": "table-wrap"}


def _xml_panel_labels(el) -> list[str]:
    """fig-group panel sequence: one document-order walk of children.

    caption/p counts when its whole itertext, canonicalised, is a marker.
    fig counts when fig/label text is non-empty (canonicalised).
    """
    from src.layout import canonical_panel, is_panel_marker

    if el is None or _local(el.tag) not in _PANEL_GROUPS:
        return []
    panel_tag = _PANEL_GROUPS[_local(el.tag)]
    labels = []
    for child in list(el):
        tag = _local(child.tag)
        if tag == "caption":
            for p in child:
                if _local(p.tag) != "p":
                    continue
                mark = canonical_panel("".join(p.itertext()).strip())
                if is_panel_marker(mark):
                    labels.append(mark)
        elif tag == panel_tag:
            lab = child.find("{*}label")
            if lab is None:
                continue
            t = canonical_panel("".join(lab.itertext()).strip())
            if t:
                labels.append(t)
    return labels


def _ancestor_script_mark(node) -> bool:
    """True when `node` is the *content* of a script-only <sup>/<sub> (not its tail)."""
    par = node.getparent() if hasattr(node, "getparent") else None
    if par is None:
        return False
    if getattr(node, "is_tail", False):
        if is_jats_script_mark(par):
            return False
        for anc in par.iterancestors():
            if is_jats_script_mark(anc):
                return True
        return False
    while par is not None:
        if is_jats_script_mark(par):
            return True
        par = par.getparent()
    return False


def _prose_words_xml(el) -> list[str]:
    """XML prose words excluding tex-math and MathML (avoids pandoc wrapper dumps)."""
    texts = el.xpath(
        ".//text()[not(ancestor::*[local-name()='tex-math']) "
        "and not(ancestor::*[namespace-uri()=$m])]",
        m=_MML_NS,
    )
    return word_list(" ".join(str(t) for t in texts if not _ancestor_script_mark(t)))


def _strip_inline_math_tex(s: str) -> str:
    s = re.sub(r"\$\$[^$]*\$\$", " ", s or "")
    s = re.sub(r"\$[^$]*\$", " ", s)
    s = re.sub(r"\\\[.*?\\\]", " ", s, flags=re.S)
    s = re.sub(r"\\\(.*?\\\)", " ", s, flags=re.S)
    return s


def _split_multi_caption_float(body: str) -> list[str]:
    """One source float with several \\caption in minipages → one unit per caption."""
    from src.texutil import read_arg

    caps = [m for m in re.finditer(r"\\caption(?![A-Za-z])", body)]
    subenv = [
        (m.start(), _find_env_end(body, m.group(1), m.start()))
        for m in re.finditer(r"\\begin\s*\{(sub(?:figure|table))\}", body)
    ]
    caps = [m for m in caps if not any(a <= m.start() < b for a, b in subenv)]
    if len(caps) < 2:
        return [body]
    spans = [
        (m.start(), _find_env_end(body, "minipage", m.start()))
        for m in re.finditer(r"\\begin\s*\{minipage\}", body)
    ]
    units = [sp for sp in spans if any(sp[0] <= c.start() < sp[1] for c in caps)]
    if len(units) == len(caps) and units:
        out = [body[a:b] for a, b in units]
        out[0] = body[: units[0][0]] + out[0]
        return out
    has_body = re.search(r"\\begin\s*\{tabular|\\includegraphics", body)
    above = has_body is None or caps[0].start() < has_body.start()
    cuts = []
    for m in caps:
        if above:
            cuts.append(m.start())
        else:
            _, j = read_arg(body, m.end(), optional=True)
            _, j = read_arg(body, j)
            cuts.append(j)
    cuts = cuts[1:] if above else cuts[:-1]
    bounds = [0] + cuts + [len(body)]
    return [body[a:b] for a, b in zip(bounds, bounds[1:])]


def _unit_caption_words(body: str) -> tuple[list[str], list[str]]:
    """Caption (+ subcaption) words and labels inside one float unit."""
    from src.texutil import read_arg, tex_text as _tt

    words: list[str] = []
    for cm in re.finditer(r"\\caption\s*(?:\[[^\]]*\])?\s*\{", body):
        arg, _ = read_arg(body, cm.end() - 1)
        if arg:
            words.extend(word_list(_tt(_strip_inline_math_tex(arg))))
    for cm in re.finditer(
        r"\\(?:subcaption(?:box)?|subfloat)\*?(?![A-Za-z])", body
    ):
        name = cm.group(0).lstrip("\\").rstrip("*")
        opt, j = read_arg(body, cm.end(), optional=True)
        if name.startswith("subfloat") or name.startswith("subfigure"):
            arg = opt or ""
        else:
            arg, _ = read_arg(body, j)
            arg = arg or ""
        if arg:
            words.extend(word_list(_tt(_strip_inline_math_tex(arg))))
    labs = re.findall(r"\\label\s*\{([^}]*)\}", body)
    return words, labs


def _unit_caption_segments(body: str) -> list[tuple[str, list[str]]]:
    r"""The caption texts of one float unit, one entry per caption, in source order: ("outer", words) for
    the float's own \caption, ("panel", words) for a panel's caption (a \caption inside a subfigure /
    subtable environment, \subcaption, \subcaptionbox, \subfloat). A caption with no words is left out."""
    from src.texutil import read_arg, tex_text as _tt

    panel_envs = [(m.start(), _find_env_end(body, m.group(1), m.start()))
                  for m in re.finditer(r"\\begin\s*\{(subfigure|subtable)\*?\}", body)]
    found: list[tuple[int, str, str]] = []
    for cm in re.finditer(r"\\caption\s*(?:\[[^\]]*\])?\s*\{", body):
        arg, _ = read_arg(body, cm.end() - 1)
        kind = "panel" if any(a <= cm.start() < b for a, b in panel_envs) else "outer"
        found.append((cm.start(), kind, arg or ""))
    for cm in re.finditer(r"\\(?:subcaption(?:box)?|subfloat)\*?(?![A-Za-z])", body):
        name = cm.group(0).lstrip("\\").rstrip("*")
        opt, j = read_arg(body, cm.end(), optional=True)
        if name.startswith("subfloat"):
            arg = opt or ""
        else:
            arg, _ = read_arg(body, j)
            arg = arg or ""
        found.append((cm.start(), "panel", arg))
    out = []
    for _, kind, arg in sorted(found):
        words = word_list(_tt(_strip_inline_math_tex(arg))) if arg else []
        if words:
            out.append((kind, words))
    return out


def _source_float_units(flat_tex: str) -> list[dict]:
    """Source float caption units (wrapfigure/sideways included; multi-caption split)."""
    from src.texutil import drop_dead_code

    text = drop_dead_code(printed_flat(flat_tex or ""))
    out: list[dict] = []
    i = 0
    while True:
        m = float_env_re().search(text, i)
        if not m:
            break
        env = m.group(1)
        e = _find_env_end(text, env, m.start())
        body = text[m.end() : e]
        for k, u in enumerate(_split_multi_caption_float(body)):
            caps, labs = _unit_caption_words(u)
            out.append({"kind": env, "cap_words": caps, "labels": labs, "body": u,
                        "cap_segments": _unit_caption_segments(u), "part": k})
        i = e
    return out


def _xml_float_units(root) -> list[dict]:
    """XML float units: fig-group and table-wrap-group as one (children skipped); statement algorithms."""
    out: list[dict] = []
    if root is None:
        return out
    for el in root.xpath(
        "//*[local-name()='fig' or local-name()='fig-group' or "
        "local-name()='table-wrap' or local-name()='table-wrap-group' or local-name()='statement']"
    ):
        tag = _local(el.tag)
        parent = _local(el.getparent().tag) if el.getparent() is not None else ""
        if (tag == "fig" and parent == "fig-group") or (tag == "table-wrap" and parent == "table-wrap-group"):
            continue
        if tag == "statement":
            ct = (el.get("content-type") or "algorithm").lower()
            if "algo" not in ct and ct not in ("", "algorithm"):
                continue
        caps: list[str] = []
        segs: list[tuple[str, list[str]]] = []
        if tag == "statement":
            title = el.find("{*}title")
            if title is not None:
                caps.extend(_prose_words_xml(title))
        for cap in el.xpath("./*[local-name()='caption']"):
            w = _prose_words_xml(cap)
            caps.extend(w)
            if w:
                segs.append(("outer", w))
        if tag in _PANEL_GROUPS:
            for child in el.xpath(
                f"./*[local-name()='{_PANEL_GROUPS[tag]}']/*[local-name()='caption']"
            ):
                w = _prose_words_xml(child)
                caps.extend(w)
                if w:
                    segs.append(("panel", w))
        out.append({"id": el.get("id") or "", "cap_words": caps, "tag": tag, "el": el,
                    "cap_segments": segs})
    return out


def _caption_order_deletions(s: dict, x: dict) -> int:
    r"""Source caption words the XML float holds in a different order (the bag is already equal).

    A fig-group (JATS has no other shape for a figure with captioned panels) prints its own caption first
    and the panels' <fig> captions after it, wherever the source put the outer \caption, so for such a
    float each caption is compared as its own sequence: the outer caption against the outer caption, the
    panel captions against the panel captions in order, panel by panel. A word out of order inside a
    caption, a word moved from one caption to another, or two panels' captions swapped all still count.
    Every other float, and a fig-group whose captions do not line up one to one, is one sequence."""
    sseg, xseg = s.get("cap_segments") or [], x.get("cap_segments") or []
    if x.get("tag") in _PANEL_GROUPS and sseg and xseg:
        pick = lambda segs, kind: [w for k, w in segs if k == kind]  # noqa: E731
        so, xo, sp, xp = pick(sseg, "outer"), pick(xseg, "outer"), pick(sseg, "panel"), pick(xseg, "panel")
        if sp and xp and len(so) == len(xo) and len(sp) == len(xp):
            return sum(_seq_source_deletions(a, b) for a, b in list(zip(so, xo)) + list(zip(sp, xp)))
    return _seq_source_deletions(s["cap_words"], x["cap_words"])


def _label_match_float(lab: str, xid: str) -> bool:
    if not lab or not xid:
        return False
    lab_l = lab.lower()
    xid_l = xid.lower()
    tail = lab_l.split(":")[-1]
    if xid_l == lab_l:
        return True
    if xid_l.endswith("-" + lab_l) or (tail and xid_l.endswith("-" + tail)):
        return True
    return False


def _overlap_score(sw: list[str], gw: list[str]) -> float:
    if not sw and not gw:
        return 1.0
    if not sw or not gw:
        return 0.0
    return sum((Counter(sw) & Counter(gw)).values()) / max(len(sw), 1)


def _pair_float_units(src: list[dict], xml: list[dict],
                      label_ids: dict | None = None) -> list[tuple[int, int | None, str]]:
    """Label-first, then score-first caption pairing (threshold 0.75).

    label_ids (\\label key → XML id, walk_report): a source float pairs with the XML float its
    \\label names, whatever caption that one holds (REVIEW 2.9: swapped captions or images)."""
    used_s: set[int] = set()
    used_x: set[int] = set()
    pairs: list[tuple[int, int | None, str]] = []
    for i, s in enumerate(src):
        for lab in s.get("labels") or []:
            for j, x in enumerate(xml):
                if j in used_x:
                    continue
                if _label_match_float(lab, x.get("id") or "") or (
                        label_ids and x.get("id") and label_ids.get(lab) == x.get("id")):
                    used_s.add(i)
                    used_x.add(j)
                    pairs.append((i, j, "label"))
                    break
            if i in used_s:
                break
    cands = []
    for i, s in enumerate(src):
        if i in used_s:
            continue
        for j, x in enumerate(xml):
            if j in used_x:
                continue
            sc = _overlap_score(s["cap_words"], x["cap_words"])
            if sc >= 0.75:
                cands.append(
                    (sc, -abs(len(s["cap_words"]) - len(x["cap_words"])), i, j)
                )
    cands.sort(reverse=True)
    for sc, _, i, j in cands:
        if i in used_s or j in used_x:
            continue
        used_s.add(i)
        used_x.add(j)
        pairs.append((i, j, f"cap{sc:.2f}"))
    for i in range(len(src)):
        if i not in used_s:
            pairs.append((i, None, "none"))
    return pairs


def _longtable_body_keep(body: str) -> str:
    """Drop running longtable head/foot chunks (endhead/endfoot)."""
    if "\\endhead" not in body and "\\endfoot" not in body:
        return body
    segs = re.split(r"(\\(?:end(?:firsthead|head|foot|lastfoot))(?![A-Za-z]))", body)
    keep = []
    for k in range(0, len(segs), 2):
        end = segs[k + 1] if k + 1 < len(segs) else ""
        if end in ("\\endhead", "\\endfoot"):
            continue
        keep.append(segs[k])
    return " ".join(keep)


def _source_table_cell_bag(flat_tex: str) -> Counter:
    """Bag of non-layout words inside tabular/longtable cells."""
    from src.texutil import drop_dead_code, read_arg, tex_text as _tt

    text = drop_dead_code(printed_flat(flat_tex or ""))
    bag: Counter = Counter()
    for m in re.finditer(
        r"\\begin\{(tabular\*?|tabularx|longtable|tabulary)\}", text
    ):
        env = m.group(1)
        end = len(text)
        depth = 0
        pat = re.compile(r"\\(begin|end)\s*\{" + re.escape(env) + r"\}")
        for mm in pat.finditer(text, m.start()):
            depth += 1 if mm.group(1) == "begin" else -1
            if depth == 0:
                end = mm.start()
                break
        body = text[m.end() : end]
        j = 0
        if env in ("tabularx", "tabulary"):
            _, j = read_arg(body, j)
        _, j = read_arg(body, j)
        body = _longtable_body_keep(body[j:])
        if _pos_in_figure(text, m.start()) and _is_panel_grid_inner(body):
            continue
        body = re.sub(
            r"\\(?:hline|toprule|midrule|bottomrule|cline\s*\{[^}]*\}|addlinespace)\*?",
            " ",
            body,
        )
        plain = _tt(_strip_inline_math_tex(body))
        for w in word_list(plain.replace("&", " ")):
            if _LAYOUT_CELL_RE.match(w):
                continue
            bag[w] += 1
    return bag


def _xml_table_cell_bag(root) -> Counter:
    bag: Counter = Counter()
    if root is None:
        return bag
    for table in root.xpath("//*[local-name()='table']"):
        for w in _prose_words_xml(table):
            if _LAYOUT_CELL_RE.match(w):
                continue
            bag[w] += 1
    return bag


def _source_table_cell_sigs(flat_tex: str) -> list[str]:
    """Ordered cell signatures (space-joined non-layout words) from tabular bodies."""
    from src.texutil import drop_dead_code, read_arg, tex_text as _tt

    text = drop_dead_code(printed_flat(flat_tex or ""))
    sigs: list[str] = []
    for m in re.finditer(
        r"\\begin\{(tabular\*?|tabularx|longtable|tabulary)\}", text
    ):
        env = m.group(1)
        end = len(text)
        depth = 0
        pat = re.compile(r"\\(begin|end)\s*\{" + re.escape(env) + r"\}")
        for mm in pat.finditer(text, m.start()):
            depth += 1 if mm.group(1) == "begin" else -1
            if depth == 0:
                end = mm.start()
                break
        body = text[m.end(): end]
        j = 0
        if env in ("tabularx", "tabulary"):
            _, j = read_arg(body, j)
        _, j = read_arg(body, j)
        body = _longtable_body_keep(body[j:])
        if _pos_in_figure(text, m.start()) and _is_panel_grid_inner(body):
            continue
        body = re.sub(
            r"\\(?:hline|toprule|midrule|bottomrule|cline\s*\{[^}]*\}|addlinespace)\*?",
            " ",
            body,
        )
        for row in re.split(r"\\\\", body):
            if not row.strip():
                continue
            for cell in row.split("&"):
                plain = _tt(_strip_inline_math_tex(cell))
                words = [w for w in word_list(plain) if not _LAYOUT_CELL_RE.match(w)]
                if words:
                    sigs.append(" ".join(words))
    return sigs


_LAYOUT_LETTERS_RE = re.compile(r"^[lcrp]$", re.I)  # a stray column-spec letter; numbers are content


def _source_table_word_seqs(flat_tex: str) -> list[list[str]]:
    """Per tabular / longtable, in source order: its words with numbers, row after row.

    \\multirow / \\multicolumn spans and widths are layout; their content stays."""
    from src.texutil import drop_dead_code, read_arg, tex_text as _tt  # noqa: PLC0415

    text = drop_dead_code(printed_flat(flat_tex or ""))
    seqs: list[list[str]] = []
    for m in re.finditer(r"\\begin\{(tabular\*?|tabularx|longtable|tabulary)\}", text):
        env = m.group(1)
        end = _find_env_end(text, env, m.start())
        body = re.sub(r"\\end\{" + re.escape(env) + r"\}$", "", text[m.end():end])
        j = 0
        if env in ("tabularx", "tabulary", "tabular*"):
            _, j = read_arg(body, j)
        _, j = read_arg(body, j, optional=True)
        _, j = read_arg(body, j)
        body = _longtable_body_keep(body[j:])
        if _pos_in_figure(text, m.start()) and _is_panel_grid_inner(body):
            continue
        body = re.sub(r"\\(?:hline|toprule|midrule|bottomrule|addlinespace)\*?(?:\[[^\]]*\])?"
                      r"|\\cline\s*\{[^}]*\}|\\cmidrule\s*(?:\[[^\]]*\])?\s*(?:\([^)]*\))?\s*\{[^}]*\}", " ", body)
        body = re.sub(r"\\multirow\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}\s*(?:\[[^\]]*\])?", " ", body)
        body = re.sub(r"\\multicolumn\s*\{[^{}]*\}\s*\{(?:[^{}]|\{[^{}]*\})*\}", " ", body)
        plain = _tt(_mark_math_and_images(body))
        seqs.append([w for w in word_list(plain.replace("&", " ")) if not _LAYOUT_LETTERS_RE.match(w)])
    return seqs


def _image_token(path: str) -> str:
    return "qqimg" + re.sub(r"[^a-z0-9]", "", _stem_ext(path)[0].lower())


def _mark_math_and_images(tex: str) -> str:
    """Each formula becomes " qqmath " and each \\includegraphics " qqimg<stem> ": their places
    count in an order check like words (a row of images swapped with a row of labels)."""
    from src.texutil import scan_math  # noqa: PLC0415
    parts, pos = [], 0
    for span in scan_math(tex or ""):
        parts.append(tex[pos:span.start] + " qqmath ")
        pos = span.end
    parts.append((tex or "")[pos:])
    return _GRAPHIC_CMD_RE.sub(lambda m: " " + _image_token(m.group(2)) + " ", "".join(parts))


def _xml_order_tokens(el) -> list[str]:
    """Words of `el` in document order, with "qqmath" for a formula and "qqimg<stem>" for an image."""
    out: list[str] = []
    XL = "{http://www.w3.org/1999/xlink}href"

    def walk(node):
        if not isinstance(node.tag, str) or node.tag.startswith("{" + _MML_NS):
            return
        tag = _local(node.tag)
        if tag in ("inline-formula", "disp-formula") or is_jats_script_mark(node):
            out.append("qqmath")
            return
        if tag in ("graphic", "inline-graphic"):
            if node.get("specific-use") != "web":
                out.append(_image_token(node.get(XL) or ""))
            return
        if tag == "tex-math":
            return
        if node.text:
            out.extend(word_list(node.text))
        for child in node:
            walk(child)
            if child.tail:
                out.extend(word_list(child.tail))

    walk(el)
    return out


def _xml_table_word_seqs(root) -> list[list[str]]:
    seqs: list[list[str]] = []
    if root is None:
        return seqs
    for table in root.xpath("//*[local-name()='table']"):
        words: list[str] = []
        for cell in table.xpath(".//*[local-name()='td' or local-name()='th']"):
            words.extend(w for w in _xml_order_tokens(cell) if not _LAYOUT_LETTERS_RE.match(w))
        seqs.append(words)
    return seqs


def _xml_table_cell_sigs(root) -> list[str]:
    sigs: list[str] = []
    if root is None:
        return sigs
    for table in root.xpath("//*[local-name()='table']"):
        for cell in table.xpath(".//*[local-name()='td' or local-name()='th']"):
            words = [w for w in _prose_words_xml(cell) if not _LAYOUT_CELL_RE.match(w)]
            if words:
                sigs.append(" ".join(words))
    return sigs




def _cut_ack_spans(text: str, structure: dict | None = None, heading_commands: list | None = None) -> tuple[str, list[str]]:
    """Remove acknowledgement blocks from body text; return (text_without_ack, ack_bodies).

    Heading command is removed from main; ack body starts after the heading close
    (matches front.ACK_* / prototype ack_cut). Env and run-in forms included.
    """
    import front as _front

    spans: list[tuple[int, int, int]] = []  # (remove_start, body_start, body_end)
    for m in _front.ACK_HEAD_RE.finditer(text):
        end = _front._ack_end(text, m.end(), _front.SECTION_RANK[m.group(1).lower()])
        spans.append((m.start(), m.end(), end))
    if heading_commands is not None:
        from src.headings import find_heading_calls, heading_rows, skip_spans_for_text  # noqa: PLC0415
        dummy = "\\begin{document}\n" + text + "\n\\end{document}"
        digest = {"heading_commands": heading_commands}
        specs = heading_rows(dummy, digest)
        rows = [r for r in find_heading_calls(text, specs, skip_spans=skip_spans_for_text(text, digest))
                if "command" in r]

        def _norm(t: str) -> str:
            return " ".join((t or "").split()).casefold()

        ack_titles = [_norm(h.get("title") or "") for h in (structure or {}).get("headings") or []
                      if h.get("role") == "ack"]
        for h in rows:
            if _norm(h.get("title") or "") not in ack_titles:
                continue
            rank = _front.SECTION_RANK.get(h.get("command") or "", 2)
            end = _front._ack_end(text, h["end"], rank, heading_rows=rows)
            for nxt in rows:
                if nxt["start"] > h["start"] and _front.SECTION_RANK.get(nxt.get("command") or "", 99) <= rank:
                    end = min(end, nxt["start"])
                    break
            spans.append((h["start"], h["end"], end))
    for m in _front.ack_env_re().finditer(text):
        end = _front._ack_end(text, m.end(), 2)
        spans.append((m.start(), m.end(), end))
    if not spans:
        for m in _front.ack_runin_re().finditer(text):
            end = _front._ack_end(text, m.end(), 2, run_in=True)
            spans.append((m.start(), m.end(), end))
    # a heading-less acknowledgements environment of the paper's own, verified by code (src/ackblocks.py): the
    # printed view wraps every top-level call in \begin{jatsack}..\end{jatsack}; the walker writes the same blocks as
    # <ack>, so the words are cut from the main stream and compared with <ack> as their own segment
    from src import ackblocks  # noqa: PLC0415
    for start, inner_start, inner_end, _end in ackblocks.marked_spans(text):
        spans.append((start, inner_start, inner_end))
    if not spans:
        return text, []
    # merge overlapping remove ranges
    spans.sort()
    merged: list[tuple[int, int, int]] = []
    for a, b, c in spans:
        if merged and a < merged[-1][2]:
            pa, pb, pc = merged[-1]
            merged[-1] = (pa, pb, max(pc, c))
        else:
            merged.append((a, b, c))
    acks: list[str] = []
    parts: list[str] = []
    last = 0
    for a, b, c in merged:
        parts.append(text[last:a])
        acks.append(text[b:c])
        last = c
    parts.append(text[last:])
    return " ".join(parts), acks


def _xml_ack_words(root) -> list[str]:
    """Ack prose words excluding the ack <title> (heading)."""
    if root is None:
        return []
    out: list[str] = []
    for ack in root.xpath("//*[local-name()='ack']"):
        texts = ack.xpath(
            ".//text()[not(ancestor::*[local-name()='tex-math']) "
            "and not(ancestor::*[namespace-uri()=$m]) "
            "and not(ancestor::*[local-name()='title']"
            "[parent::*[local-name()='ack']])]",
            m=_MML_NS,
        )
        out.extend(word_list(" ".join(str(t) for t in texts)))
    return out


_REF_CMD_RE = re.compile(r"\\(?:eq|auto|c|C|page|name|v)?ref\*?(?![A-Za-z])\s*(?=\{)")
_REF_CMD_TEMPLATE = r"\\(?:(?:eq|auto|c|C|page|name|v)?ref|@NAMES@)\*?(?![A-Za-z])\s*(?=\{)"


def _ref_cmd_re():
    """_REF_CMD_RE plus the reference commands the model found for this paper (src/facts.py); the same
    object, and so the same matches, when there are none."""
    from src import facts  # noqa: PLC0415
    from src.texutil import REF_COMMANDS  # noqa: PLC0415
    extra = tuple(n for n in facts.ref_commands() if n not in REF_COMMANDS and not _REF_CMD_RE.match("\\" + n + "{"))
    return facts.compile_names(_REF_CMD_TEMPLATE, extra) if extra else _REF_CMD_RE


def _xref_token(target_id: str) -> str:
    return "qqx" + re.sub(r"[^A-Za-z0-9]", "", target_id or "").lower()


def source_xref_targets(tex: str, xref_ids: dict) -> list[tuple[int, int, list[str]]]:
    """(start, end, target ids) of each \\cite / \\ref-family command in `tex`, in source order.

    xref_ids = {"cite": {bib key: ref id}, "label": {\\label key: element id}}; keys with no
    target (an unknown key, a \\nocite) give no id. Commands inside math are the caller's to skip."""
    from src import facts  # noqa: PLC0415
    from src.texutil import read_arg  # noqa: PLC0415
    cite_re = facts.compile_names(r"\\(@NAMES@)\*?(?![A-Za-z])", facts.cite_commands())  # static + the model's
    cites = (xref_ids or {}).get("cite") or {}
    labels = (xref_ids or {}).get("label") or {}
    found = [(m.start(), "c", m) for m in cite_re.finditer(tex)] + [(m.start(), "r", m) for m in _ref_cmd_re().finditer(tex)]
    out = []
    for _, kind, m in sorted(found, key=lambda x: x[0]):
        i = m.end()
        if kind == "c":
            if facts.cite_equivalent(m.group(1)) == "nocite":
                continue
            while True:
                opt, j = read_arg(tex, i, optional=True)
                if opt is None:
                    break
                i = j
        arg, j = read_arg(tex, i)
        if arg is None:
            continue
        ids = []
        for k in arg.split(","):
            k = k.strip()
            tid = (cites if kind == "c" else labels).get(k) if k else None
            if tid:
                ids.append(tid)
        out.append((m.start(), j, ids))
    return out


def _xref_target_tokens(tex: str, xref_ids: dict) -> str:
    """`tex` with " qqx<id> ..." written right after each \\cite / \\ref command."""
    parts, pos = [], 0
    for _, end, ids in source_xref_targets(tex, xref_ids):
        parts.append(tex[pos:end])
        parts.append(" " + " ".join(_xref_token(t) for t in ids) + " ")
        pos = end
    parts.append(tex[pos:])
    return "".join(parts)


def xref_ids_for(refs: list[dict] | None, labels: dict | None) -> dict:
    """Target maps for source_xref_targets: references.json key→id, walk_report label→id."""
    return {
        "cite": {r.get("key"): r.get("id") for r in refs or [] if r.get("key") and r.get("id")},
        "label": {k: (v or {}).get("id") for k, v in (labels or {}).items()
                  if isinstance(v, dict) and v.get("id")},
    }


def _algo_words(words: list[str], drop_end: bool = False) -> list[str]:
    """Words compared inside an algorithm: keywords (for, do, then, ...) and line numbers are
    printed by the converter, not written by the author, so they are left out on both sides; only
    "end" stays (every \\EndFor / \\ENDIF closes a block: the steps around it keep their place).
    An algorithm2e float has no \\EndFor in its source (its blocks close with a brace, and the package prints `end`, `end if` or
    nothing by its options), so "end" is left out on both sides there too (`drop_end`)."""
    from src import style  # noqa: PLC0415
    kw, ends = algorithmic_keywords(), style.end_words()
    words = ["end" if w in ends else w for w in words]   # the paper prints "Ende" where the source writes \\EndFor
    if drop_end:
        return [w for w in words if w != "end" and w not in kw and not w.isdigit()]
    return [w for w in words if w == "end" or (w not in kw and not w.isdigit())]


_ALGO_END_RE = re.compile(r"\\(?:END|End)(?:FOR|For|IF|If|WHILE|While|LOOP|Loop|FUNCTION|Function|PROCEDURE|Procedure|ALL|All)(?![A-Za-z])")


def source_algorithm_words(flat_tex: str, flags: list | None = None) -> list[list[str]]:
    """Per \\begin{algorithm} float, in source order: the author's words (caption and steps),
    formulas and \\label/\\ref keys left out; read from the source with texutil only. `flags`, when given, receives one bool
    per float: written with algorithm2e (src/algo2e.py)."""
    from src import algo2e  # noqa: PLC0415
    from src.texutil import drop_dead_code, scan_math, split_document, strip_comments  # noqa: PLC0415
    setup = algo2e.Setup.from_flat(flat_tex)
    text = printed_flat(flat_tex or "")
    if re.search(r"\\begin\s*\{document\}", text):
        text = split_document(text)[1]
    text = drop_dead_code(strip_comments(text))
    out = []
    for m in re.finditer(r"\\begin\s*\{(algorithm\*?)\}\s*(?:\[[^\]]*\])?", text):
        end = _find_env_end(text, m.group(1), m.start())
        body = re.sub(r"\\end\s*\{algorithm\*?\}$", "", text[m.end():end])
        parts, pos = [], 0
        for span in scan_math(body):
            parts.append(body[pos:span.start] + " qqmath ")
            pos = span.end
        parts.append(body[pos:])
        body = re.sub(r"\\(?:label|(?:eq|auto|c|C)?ref)\s*\{[^}]*\}", " ", "".join(parts))
        body = _ALGO_END_RE.sub(" end ", body)
        is_2e = setup.is_algorithm2e(body)
        if flags is not None:
            flags.append(is_2e)
        out.append(_algo_words(word_list(tex_text(body, keep_urls=True)), drop_end=is_2e))
    return out


def xml_algorithm_words(root, drop_end: list | None = None) -> list[list[str]]:
    """Per algorithm statement of the XML, the words as `source_algorithm_words` makes them; `drop_end[i]`: the i-th float is
    written with algorithm2e (its `end` words are not compared)."""
    out = []
    if root is None:
        return out
    for st in root.iter("{*}statement", "statement"):
        if st.get("content-type") != "algorithm":
            continue
        st = copy.deepcopy(st)
        for lab in st.findall("{*}label") + list(st.iter("{*}list-item")):
            if _local(lab.tag) == "list-item":
                for ln in [c for c in lab if isinstance(c.tag, str) and _local(c.tag) == "label"]:
                    lab.remove(ln)  # line numbers
                continue
            lab.getparent().remove(lab)
        k = len(out)
        out.append(_algo_words(_xml_order_tokens(st), drop_end=bool(drop_end and k < len(drop_end) and drop_end[k])))
    return out


def algorithm_order_deletions(flat_tex: str, root) -> int:
    """REVIEW 2.6: words of each algorithm in source order (both ways: a step moved, dropped or
    added counts). Floats pair in order; different counts compare the concatenation."""
    flags: list = []
    src = source_algorithm_words(flat_tex, flags)
    xml = xml_algorithm_words(root, flags)   # floats pair in order; with another count the concatenation is compared below
    if len(src) != len(xml):
        src, xml = [[w for a in src for w in a]], [[w for a in xml for w in a]]
    return sum(_seq_source_deletions(s, x) + _seq_source_deletions(x, s) for s, x in zip(src, xml))


def source_xref_target_counts(flat_tex: str, xref_ids: dict) -> Counter:
    """How many times the source links each target: \\cite keys and \\ref labels of the document
    body outside math and outside thebibliography (those stay TeX or belong to the references)."""
    import bisect  # noqa: PLC0415
    from src.texutil import drop_dead_code, find_bibliography, scan_math, split_document, strip_comments  # noqa: PLC0415
    text = printed_flat(flat_tex or "")
    if re.search(r"\\begin\s*\{document\}", text):
        text = split_document(text)[1]
    text = drop_dead_code(strip_comments(text))
    bib = find_bibliography(text)
    if bib:
        text = text[:bib[0]] + " " * (bib[3] - bib[0]) + text[bib[3]:]
    spans = [(s.start, s.end) for s in scan_math(text)]
    starts = [a for a, _ in spans]
    out: Counter = Counter()
    for start, _, ids in source_xref_targets(text, xref_ids):
        k = bisect.bisect_right(starts, start) - 1
        if k >= 0 and spans[k][0] <= start < spans[k][1]:
            continue
        out.update(ids)
    return out


def xml_xref_target_counts(root) -> Counter:
    """Link targets of the article's <xref>s (each rid once per xref; footnote marks and links
    inside the reference list left out)."""
    out: Counter = Counter()
    if root is None:
        return out
    for x in root.iter("{*}xref", "xref"):
        if x.get("ref-type") == "fn" or any(_local(a.tag) == "ref-list" for a in x.iterancestors()):
            continue
        out.update((x.get("rid") or "").split())
    return out


def check_xref_targets(root, flat_tex: str, refs: list[dict] | None, labels: dict | None) -> dict:
    """REVIEW 2.2: every source \\cite key and \\ref label is a link to its own target.

    The source names the target (references.json key → id, walk_report label → id); the XML must
    hold at least as many links to each target as the source has (links adds links for hand-typed
    numbers, never removes one). A retargeted link loses one from its old target. Order inside the
    running text is CHK-02's (qqx tokens)."""
    xref_ids = xref_ids_for(refs, labels)
    # Independent of the walker's label registry: a figure/table \label belongs to the float whose
    # caption is that float's caption in the source (pairing by caption words only).
    wrong_float: list[str] = []
    src_units, xml_units = _source_float_units(flat_tex), _xml_float_units(root)
    for i, j, how in _pair_float_units(src_units, xml_units):
        if j is None or not how.startswith("cap"):
            continue
        cap_id = xml_units[j].get("id")
        for lab in src_units[i].get("labels") or []:
            reg = xref_ids["label"].get(lab)
            if cap_id and reg and reg != cap_id and reg.rstrip("0123456789") == cap_id.rstrip("0123456789"):
                wrong_float.append(f"\\label{{{lab}}} is registered as {reg}, but its caption is {cap_id}'s")
                xref_ids["label"][lab] = cap_id
    src = source_xref_target_counts(flat_tex, xref_ids)
    got = xml_xref_target_counts(root)
    lost = src - got
    ok = not lost and not wrong_float
    return {
        "check": "xref_targets",
        "ok": ok,
        "detail": (f"{sum(src.values())} source \\cite/\\ref target(s), {sum(got.values())} xref target(s) in JATS; "
                   f"{sum(lost.values())} source link(s) missing"
                   + (f": {', '.join(f'{k}×{v}' for k, v in sorted(lost.items())[:10])}" if lost else "")
                   + (f"; {len(wrong_float)} label(s) on the wrong float: {'; '.join(wrong_float[:4])}" if wrong_float else "")),
        "data": {"level": "info" if ok else "error", "lost": dict(lost), "wrong_float": wrong_float,
                 "source_counts": dict(src)},
    }


_XREF_NUM_RE = re.compile(r"\(?([A-Za-z]?\d+(?:\.\d+)*[a-z]?)\)?")


def _panel_numbers(own_label: str, el) -> list[str]:
    """For a panel of a <fig-group> / <table-wrap-group> whose own label is one letter ("(d)"): the number a link to the
    panel prints, the group's number and that letter ("3d"). The letter is the panel's printed one, so a \\ContinuedFloat
    float that continues the letters ((c), (d)) is read as printed. Empty for any other element."""
    parent = el.getparent() if el is not None else None
    m = re.fullmatch(r"\s*\(?([a-z])\)?\.?\s*", own_label or "")
    if parent is None or not m or _local(parent.tag) not in ("fig-group", "table-wrap-group"):
        return []
    glabel = parent.find("label")
    if glabel is None:
        return []
    return [n + m.group(1) for n in re.findall(r"(?:[A-Z]\.?)?\d+(?:\.\d+)*", "".join(glabel.itertext()))]


def check_xref_numbers(root) -> dict:
    """A link whose text is a bare number ("2.1", "(3)", "A.1") must show the number its target prints.

    `xref_targets` counts links the source's own \\ref/\\cite make; a hand-typed "Figure 3" that the links stage
    turns into an <xref> has no source \\ref to count, so a retargeted one (the "2.1" of Supplementary Figure 2.1
    pointing at another figure) went unseen. Here the target's own <label> must contain the link text. Only
    single-target links of a figure, table, equation or section whose target has a numeric label are compared."""
    by_id = {e.get("id"): e for e in root.iter() if isinstance(e.tag, str) and e.get("id")}
    bad: list[str] = []
    n = 0
    for x in root.iter("xref"):
        if x.get("ref-type") not in ("fig", "table", "disp-formula", "sec"):
            continue
        rids = (x.get("rid") or "").split()
        text = " ".join("".join(x.itertext()).split())
        m = _XREF_NUM_RE.fullmatch(text)
        if len(rids) != 1 or not m:
            continue
        target = by_id.get(rids[0])
        # the target's own label, plus its enclosing float's (a panel's "(a)" belongs to "Figure 1": a link to
        # the panel is still a link whose number is the float's)
        labs = [target.find("label")] + [a.find("label") for a in (target.iterancestors() if target is not None else ())]
        label = " ".join(" ".join("".join(l.itertext()).split()) for l in labs if l is not None)
        tokens = [t.group(1) for t in _XREF_NUM_RE.finditer(label)] + _panel_numbers(
            " ".join("".join(target.find("label").itertext()).split()) if target is not None and target.find("label") is not None else "",
            target)
        if not any(c.isdigit() for c in label):
            continue
        n += 1
        if m.group(1) not in tokens:
            bad.append(f"link {text!r} -> {rids[0]} whose label is {label!r}")
    return {"check": "xref_numbers", "ok": not bad,
            "detail": f"{n} numeric link(s) compared with their target's label; {len(bad)} differ"
                      + (f": {'; '.join(bad[:4])}" if bad else ""),
            "data": {"level": "error" if bad else "info", "bad": bad[:30]}}


def _algorithm_words_used(flat_tex: str, rows: dict[str, str]) -> dict[str, list[str]]:
    """{printed keyword, case folded: [names]} the source's algorithmic blocks print through the commands they call, for the
    commands whose EVERY name has a verified row (a half-known command is not asked of the XML: unknown defers)."""
    from src import latexfix, style as style_registry  # noqa: PLC0415
    from src.texutil import drop_dead_code, strip_comments  # noqa: PLC0415
    text = drop_dead_code(strip_comments(flat_tex or ""))
    used: set[str] = set()
    for env in re.finditer(r"\\begin\s*\{algorithmic\}(?:\[[^\]]*\])?(.*?)\\end\s*\{algorithmic\}", text, re.S):
        used |= {m.group(1).lower() for m in latexfix._CMD.finditer(env.group(1))}
    out: dict[str, list[str]] = {}
    for cmd in sorted(used):
        parts = style_registry.ALG_PARTS.get(cmd)
        if not parts or not all(name in rows for _w, name in parts):
            continue
        for _w, name in parts:
            out.setdefault(" ".join(style_registry.norm_text(rows[name]).split()).casefold(), []).append(name)
    return out


def check_style_words(root, flat_tex: str | None = None) -> dict:
    """The words LaTeX prints (the verified `printed_text` rows of 03_latex_digest/style.json) must be the words the
    XML carries.

    Without a style.json every number is zero and the check passes. With one, a row that differs from the English
    default is a fact checked against the source or the arXiv PDF text, so the XML must not still show the
    default: the label of a figure / table must not start with "Figure" / "Table" when the paper prints "Fig." /
    "Tabelle"; the label of a custom float must not start with the name it was declared with when the paper prints
    another; a proof must not still start with "Proof" when the paper prints "Beweis"; the reference-list title must be
    the printed `\\refname` / `\\bibname`; a bold algorithm keyword (the algorithmic family, algorithm2e's) must not still
    be the default ("Require:", "end if") when the paper prints another. With the flattened source the check is also
    positive: a keyword the paper's algorithm calls (`\\ENDIF`, `\\ENDFOR`, `\\ELSIF`: the composed ones too) and whose
    words are verified must stand in the XML as a bold word, whether or not it equals the default. Before this check nothing
    compared these words with the PDF, so an XML saying "Require:" under a PDF saying "Input:" passed."""
    from src import style as style_registry  # noqa: PLC0415
    rows = style_registry.printed_rows()
    static = style_registry.STATIC_PRINTED
    bad: list[str] = []
    n = 0

    def norm(text: str) -> str:
        return " ".join(style_registry.norm_text(text or "").split())

    for tags, name in ((("fig", "fig-group"), "figurename"), (("table-wrap",), "tablename")):
        want, default = rows.get(name), static[name]
        if not want or norm(want) == norm(default):
            continue
        for el in (e for tag in tags for e in root.iter(tag)):   # a figure of panels carries its label on <fig-group>
            lab = el.find("label")
            text = norm("".join(lab.itertext())) if lab is not None else ""
            if re.match(r"\d", text.split(" ", 1)[-1] if " " in text else ""):
                n += 1
                if text.casefold().startswith(default.casefold() + " "):
                    bad.append(f"{name}: label {text!r} still starts with the default {default!r}; the paper prints {want!r}")
    from src.digest_forms import registered_float_envs  # noqa: PLC0415
    for env, want in style_registry.float_name_rows().items():   # the paper's own float environments: their declared name
        default = str((registered_float_envs().get(env) or {}).get("label") or "")
        if not default or norm(want) == norm(default):
            continue
        for el in (e for tag in ("fig", "fig-group", "table-wrap", "table-wrap-group") for e in root.iter(tag)):
            lab = el.find("label")
            text = norm("".join(lab.itertext())) if lab is not None else ""
            if text.casefold().startswith(default.casefold() + " ") and re.match(r"\S*\d", text[len(default) + 1:]):
                n += 1
                bad.append(f"{env}name: label {text!r} still starts with the declared name {default!r}; the paper prints {want!r}")
    proof, default = rows.get("proofname"), static["proofname"]
    if proof and norm(proof) != norm(default):
        for st in root.iter("statement"):
            if st.get("content-type") == "proof":
                lab = st.find("label")
                text = norm("".join(lab.itertext())) if lab is not None else ""
                if text:
                    n += 1
                    if text.casefold().rstrip(".") == default.casefold():
                        bad.append(f"proofname: proof label {text!r} is still the default {default!r}; the paper prints {proof!r}")
    for name in ("refname", "bibname"):
        want = rows.get(name)
        if not want:
            continue
        for title in root.iterfind(".//ref-list/title"):
            n += 1
            if norm("".join(title.itertext())) != norm(want):
                bad.append(f"{name}: reference-list title {norm(''.join(title.itertext()))!r}; the paper prints {want!r}")
    def kw(text: str) -> str:   # a bold keyword as the rows compare it: case folded, without the colon "Input:" / "Given:" end on
        return norm(text).casefold().rstrip(": ")

    defaults = {kw(k): v for k, v in style_registry.keyword_defaults().items()}
    bolds = Counter(kw("".join(b.itertext())) for b in root.iter("bold"))
    shown = {kw("".join(b.itertext())): norm("".join(b.itertext())).casefold() for b in root.iter("bold")}   # as the XML spells it
    # algorithm2e: the keyword commands the paper's algorithms call (src/algo2e.py). A word that a command prints legitimately
    # (`\Return` prints "return" while `\KwRet` is renamed "give back") is allowed as often as the source calls it.
    from src import algo2e  # noqa: PLC0415
    rows_kw = style_registry.keyword_rows()
    a2e_used = algo2e.words_used(flat_tex) if flat_tex else Counter()
    allowed: Counter = Counter()
    for name, uses in a2e_used.items():
        word = rows_kw.get(name) or style_registry.STATIC_ALG2E.get(name)
        if word:
            allowed[kw(word)] += uses
    if defaults:
        for text, count in bolds.items():
            for name, want in defaults.get(text, ()):
                n += count
                if count > allowed.get(text, 0):
                    bad.append(f"{name}: bold keyword {shown.get(text, text)!r} is still the default; the paper prints {want!r}")
    if flat_tex and any(True for _ in root.iterfind(".//list[@list-content='algorithm']")):
        for word, names in _algorithm_words_used(flat_tex, rows_kw).items():
            n += 1
            if not bolds.get(word.rstrip(": ")):
                bad.append(f"{names[0]}: the paper's algorithm prints {rows_kw[names[0]]!r} (verified), and no bold {rows_kw[names[0]]!r} stands in the XML")
        for name in sorted(a2e_used):
            if name in rows_kw:
                n += 1
                if not bolds.get(kw(rows_kw[name])):
                    bad.append(f"{name}: the paper's algorithm prints {rows_kw[name]!r} (verified), and no bold {rows_kw[name]!r} stands in the XML")
    return {"check": "style_words", "ok": not bad,
            "detail": f"{len(rows)} verified printed word(s); {n} place(s) compared with the XML; {len(bad)} still show the default or lack the word"
                      + (f": {'; '.join(bad[:4])}" if bad else ""),
            "data": {"level": "error" if bad else "info", "bad": bad[:30], "rows": len(rows)}}


def _body_main_order_deletions(flat_tex: str, root, *, structure: dict | None = None,
                              heading_commands: list | None = None,
                              xref_ids: dict | None = None, info: dict | None = None,
                              user_macros: dict | None = None) -> tuple[int, int]:
    """CHK-02 main + ack prose streams.

    Returns (main_order_deletions, ack_order_deletions). Acknowledgements are cut
    from the main source stream (XML skips <ack>); when XML has <ack>, ack bodies
    are compared as their own segment. Source-only ack (no XML <ack>) is not gated
    here — content may land in funding-statement or a body section.
    """
    from src.texutil import collect_macros, drop_dead_code, drop_unprinted_args, tex_text as _tt, read_arg, split_document

    if root is None:
        return 0, 0
    text = drop_dead_code(printed_flat(flat_tex or "", ack_blocks=True))
    try:
        _pre, body, _ = split_document(text)
        text = body or text
    except Exception:
        pass
    # \topicx{adv}{Title}{sec:x} with \newcommand{\topicx}[3]{\section{#2}\label{#3}} prints only the title:
    # an argument the macro never prints is not in the XML, so it is not in the source stream either
    text = drop_unprinted_args(text, user_macros if user_macros is not None else collect_macros(flat_tex or "")[0],
                               keys=True, defs_text=flat_tex or "")
    from src.texutil import bibliography_env_names  # noqa: PLC0415
    for _bib_env in bibliography_env_names():   # thebibliography, and the model's verified bibliography wrappers
        text = re.sub(
            r"\\begin\{" + re.escape(_bib_env) + r"\}.*?\\end\{" + re.escape(_bib_env) + r"\}",
            " ", text, flags=re.S,
        )
    text = re.sub(r"\\bibliography\s*\{[^}]*\}", " ", text)

    # Cut acknowledgements out of main (FP root cause: XML walk skips <ack>).
    text, ack_bodies = _cut_ack_spans(text, structure, heading_commands=heading_commands)
    ack_src_words: list[str] = []
    for a in ack_bodies:
        ack_src_words.extend(word_list(_tt(_strip_inline_math_tex(a))))

    # Cut front: everything before first \\section/\\chapter (approx)
    if structure and structure.get("first_body_heading"):
        first = structure.get("first_body_heading")
        title = None
        for h in structure.get("headings") or []:
            if h.get("id") == first:
                title = (h.get("title") or "").strip()
                break
        if title:
            cut = None
            if heading_commands is not None:
                from src.headings import find_heading_calls, heading_rows, skip_spans_for_text  # noqa: PLC0415
                dummy = "\\begin{document}\n" + text + "\n\\end{document}"
                digest = {"heading_commands": heading_commands}
                specs = heading_rows(dummy, digest)
                for h in find_heading_calls(text, specs, skip_spans=skip_spans_for_text(text, digest)):
                    if "command" not in h:
                        continue
                    if (h.get("title") or "").strip() == title:
                        cut = h["start"]
                        break
            if cut is not None:
                text = text[cut:]
            else:
                for m in re.finditer(
                    r"\\((?:sub)*section|chapter)\*?\s*(?:\[[^\]]*\])?\s*\{", text
                ):
                    arg, _ = read_arg(text, m.end() - 1)
                    if (arg or "").strip() == title:
                        text = text[m.start():]
                        break
    else:
        m = re.search(r"\\((?:sub)*section|chapter)\*?\s*(?:\[[^\]]*\])?\s*\{", text)
        if m:
            text = text[m.start():]

    # Optional [short] titles print only in a TOC / running head, never in JATS.
    from src.headings import find_headings as _fh, short_arg_spans as _short_spans  # noqa: PLC0415
    _digest = {"heading_commands": heading_commands} if heading_commands is not None else None
    _flat = ("\\begin{document}\n" + text + "\n\\end{document}") if heading_commands else None
    _rows = [r for r in _fh(text, _digest, flat=_flat) if "command" in r]
    _chars = list(text)
    for _a, _b in _short_spans(text, _rows):
        for _i in range(_a, min(_b, len(_chars))):
            _chars[_i] = " "
    text = "".join(_chars)

    # Source: replace floats with qqfloat, footnotes with qqfn, strip math
    from src.digest_forms import registered_float_envs
    FLOAT_ENV = (
        r"(?:wrap|sideways)?(?:figure|table)\*?|algorithm\*?|"
        r"tabularx?\*?|longtable|tabulary"
        + "".join("|" + re.escape(e) + r"\*?" for e in sorted(registered_float_envs()))  # digest: own float envs
    )
    out, i = [], 0
    qqfn_i = 0  # distinct tokens so footnote moves change order
    float_re = re.compile(r"\\begin\s*\{(" + FLOAT_ENV + r")\}")
    fn_re = re.compile(r"\\footnote(?:text|mark)?(?![A-Za-z])\s*(?:\[[^\]]*\])?")
    while True:
        m_f = float_re.search(text, i)
        m_n = fn_re.search(text, i)
        cands = [m for m in (m_f, m_n) if m]
        if not cands:
            out.append(text[i:])
            break
        m = min(cands, key=lambda x: x.start())
        out.append(text[i:m.start()])
        if m is m_f:
            env = m.group(1)
            end = _find_env_end(text, env, m.start())
            out.append(" qqfloat ")
            i = end
        else:
            j = m.end()
            _, j2 = read_arg(text, j, optional=True)
            name = m.group(0)
            if "footnotemark" in name:
                qqfn_i += 1
                out.append(f" qqfn{qqfn_i} ")
                i = j2
            else:
                _, j3 = read_arg(text, j2)
                qqfn_i += 1
                out.append(f" qqfn{qqfn_i} ")
                i = j3 if j3 else j2
    src_tex = "".join(out)
    if xref_ids is not None:
        # Formula positions (REVIEW 2.5): every formula is one "qqmath" token on both sides, so a
        # formula dropped or moved between words is a deletion; its \cite / \ref (no link in math) go with it.
        from src.texutil import scan_math as _scan_math  # noqa: PLC0415
        parts, pos = [], 0
        for span in _scan_math(src_tex):
            parts.append(src_tex[pos:span.start])
            parts.append(" qqmath ")
            pos = span.end
        parts.append(src_tex[pos:])
        src_tex = "".join(parts)
        # Cross-reference targets (REVIEW 2.2): each \cite key / \ref label becomes "qqx<target id>"
        # right after its command, so a link pointing at another target is a deletion.
        src_tex = _xref_target_tokens(src_tex, xref_ids)
    src_tex = _strip_inline_math_tex(src_tex)
    src_tex = re.sub(
        r"\\begin\{(?:equation|align|gather|multline|eqnarray|flalign|displaymath)\*?\}"
        r".*?"
        r"\\end\{(?:equation|align|gather|multline|eqnarray|flalign|displaymath)\*?\}",
        " ", src_tex, flags=re.S,
    )
    src_words = word_list(_tt(src_tex))

    # XML main stream
    SKIP = {"tex-math", "alt-text", "object-id"}
    main: list[str] = []

    def is_float(el) -> bool:
        t = _local(el.tag)
        return t in ("fig", "table-wrap", "fig-group", "table-wrap-group") or (
            t == "statement" and el.get("content-type") == "algorithm"
        )

    def walk(el):
        tag = _local(el.tag) if isinstance(el.tag, str) else ""
        if not tag:
            return
        if isinstance(el.tag, str) and el.tag.startswith("{" + _MML_NS):
            return
        if tag in SKIP:
            return
        if tag == "ack":
            return
        if is_float(el):
            main.append("qqfloat")
            return
        if tag == "xref":
            if el.get("ref-type") == "fn":
                # Match source qqfnN via trailing digits of rid (fn3 → qqfn3).
                rid = (el.get("rid") or "").split()[0]
                m = re.search(r"(\d+)$", rid)
                main.append(f"qqfn{m.group(1)}" if m else "qqfn")
            else:
                main.extend(word_list("".join(el.itertext())))
                if xref_ids is not None:
                    main.extend(_xref_token(r) for r in (el.get("rid") or "").split())
            return
        if tag in ("fn-group", "ref-list", "fn"):
            return
        if tag in ("disp-formula", "inline-formula") or is_jats_script_mark(el):
            if xref_ids is not None:
                main.append("qqmath")
                if info is not None:
                    info.setdefault("formula_ids", []).append(el.get("id") or "")
            return
        if el.text:
            main.extend(word_list(el.text))
        for c in el:
            walk(c)
            if c.tail:
                main.extend(word_list(c.tail))

    body_el = root.find("{*}body")
    back_el = root.find("{*}back")
    if body_el is not None:
        walk(body_el)
    if back_el is not None:
        for ch in back_el:
            if _local(ch.tag) in ("ref-list", "fn-group"):
                continue
            if _local(ch.tag) == "ack":
                continue
            walk(ch)

    # Numbered qqfnN catches footnote moves when source marks ↔ XML fn-rids
    # align 1:1. If the multisets differ (title/thanks, shared marks, algorithm2e
    # papers, …), fall back to anonymous qqfn so clean papers are not quarantined.
    import re as _re_qq
    def _qq_bag(toks):
        return Counter(t for t in toks if _re_qq.fullmatch(r"qqfn\d*", t))
    if _qq_bag(src_words) != _qq_bag(main):
        src_words = ["qqfn" if _re_qq.fullmatch(r"qqfn\d+", t) else t for t in src_words]
        main = ["qqfn" if _re_qq.fullmatch(r"qqfn\d+", t) else t for t in main]

    d_main = _seq_source_deletions(src_words, main)
    ack_xml = _xml_ack_words(root)
    # Gate ack only when XML has an <ack> segment (both sides present).
    d_ack = _seq_source_deletions(ack_src_words, ack_xml) if ack_xml else 0
    return d_main, d_ack


def check_order(root, flat_tex: str, macros: dict | None = None, *, shadow: bool = False,
                as_error: bool = True, labels: dict | None = None,
                structure: dict | None = None, heading_commands: list | None = None,
                refs: list[dict] | None = None, user_macros: dict | None = None) -> dict:
    """CHK-02 (CP4): full order — main prose + formula labels + float captions + ack.

    Cross-float SequenceMatcher order is NOT gated (floats relocate to first-ref).
    Caption pairing: labels then Counter-bag score ≥0.75; missing source caption
    words after pairing are findings. Main-prose word order is an error after the
    acknowledgement false-positive root cause is cut (acks are their own segment).
    Promoted to error when as_error and not shadow.
    """
    by_seg: dict[str, int] = {}
    crashed = ""
    info: dict = {}
    xref_ids = xref_ids_for(refs, labels) if refs is not None else None
    try:
        d_prose, d_ack = _body_main_order_deletions(
            flat_tex, root, structure=structure, heading_commands=heading_commands,
            xref_ids=xref_ids, info=info, user_macros=user_macros)
    except Exception as err:  # REVIEW 2.12: a check that could not run has not passed
        d_prose, d_ack = 0, 0
        crashed = f"main prose order not compared: {type(err).__name__}: {err}"
    by_seg["main_prose"] = d_prose
    by_seg["ack"] = d_ack
    # REVIEW 2.5: formulas of the main stream keep source order. Token numbers (XJATSINL0032X →
    # inl0032) come from one counter normalize advances through the source, so any two formulas
    # in the wrong order break the rise.
    # Floats, notes and algorithms move as a whole, so the rise is checked inside each of them too;
    # a theorem or proof (statement) stays where the source has it: its formulas are main stream.
    groups: dict[int, list[int]] = {}
    if root is not None:
        for el in root.iter("{*}disp-formula", "{*}inline-formula", "{*}sup", "{*}sub"):
            if _local(el.tag) in ("sup", "sub") and not is_jats_script_mark(el):
                continue
            m = re.search(r"(\d+)$", el.get("id") or "")
            anc = [a for a in el.iterancestors() if _local(a.tag) in
                   ("fig", "table-wrap", "fn", "boxed-text", "ref-list", "front")
                   or (_local(a.tag) == "statement" and a.get("content-type") == "algorithm")]
            if not m or (anc and _local(anc[0].tag) in ("ref-list", "front")):
                continue
            # a table's caption is printed above it in JATS, below it in most sources
            region = next((_local(a.tag) for a in el.iterancestors()
                           if _local(a.tag) in ("caption", "thead", "tbody", "table-wrap-foot")), "")
            groups.setdefault((id(anc[0]) if anc else 0, region), []).append(int(m.group(1)))
    by_seg["formula_order"] = sum(_seq_source_deletions(sorted(g), g) for g in groups.values())
    try:
        by_seg["algorithm"] = algorithm_order_deletions(flat_tex, root)
    except Exception as err:
        by_seg["algorithm"] = 0
        crashed = crashed or f"algorithm order not compared: {type(err).__name__}: {err}"
    from src.texutil import drop_dead_code
    text = drop_dead_code(printed_flat(flat_tex or ""))
    text_nofloat = re.sub(
        r"\\begin\{((?:wrap|sideways)?(?:figure|table)\*?|algorithm\*?)\}.*?\\end\{\1\}",
        " ", text, flags=re.S,
    )
    src_labs: list[str] = []
    for m in re.finditer(
        r"\\begin\{(?:equation|align|gather|multline|eqnarray|flalign)\*?\}(.*?)\\end\{(?:equation|align|gather|multline|eqnarray|flalign)\*?}",
        text_nofloat, re.S,
    ):
        src_labs.extend(re.findall(r"\\label\s*\{([^}]*)\}", m.group(1)))

    xml_labs_ordered: list[str] = []
    if root is not None:
        for el in root.iter():
            if not isinstance(el.tag, str):
                continue
            if _local(el.tag) != "disp-formula":
                continue
            if any(_local(a) in ("fig", "table-wrap", "ref-list")
                   for a in el.iterancestors() if isinstance(a.tag, str)):
                continue
            xml_labs_ordered.append(el.get("id") or "")

    # Map source labels → XML ids via walk_report labels when available
    lab_to_id: dict[str, str] = {}
    if isinstance(labels, dict):
        for lab, info in labels.items():
            if not isinstance(info, dict):
                continue
            typ = str(info.get("type") or "")
            if typ in ("disp-formula", "formula", "display") or typ.startswith("disp"):
                iid = info.get("id") or ""
                if iid:
                    lab_to_id[lab] = iid
            elif info.get("id") and lab.startswith("eq:"):
                lab_to_id[lab] = info["id"]

    xml_proj_ids: list[str] = []
    missing_labs: list[str] = []
    pool = list(xml_labs_ordered)
    xml_lab_set = set(xml_labs_ordered)
    for lab in src_labs:
        hit = None
        prefer = lab_to_id.get(lab)
        if prefer and prefer in pool:
            hit = prefer
        elif prefer and prefer in xml_lab_set:
            # A second \\label on the same align/disp-formula (one XML id, two source labels).
            continue
        if hit is None:
            hit = next(
                (x for x in pool if x == lab or x.endswith("-" + lab) or x.endswith(lab)),
                None,
            )
        if hit is not None:
            xml_proj_ids.append(hit)
            pool.remove(hit)
        else:
            missing_labs.append(lab)
    # Order: compare mapped source-order ids against document order of those ids
    mapped_set = set(xml_proj_ids)
    xml_order_ids = [x for x in xml_labs_ordered if x in mapped_set]
    d_main = _seq_source_deletions(xml_proj_ids, xml_order_ids)
    by_seg["main"] = d_main
    # A source display \\label with no matching disp-formula id (body or app) is an error:
    # the equation was dropped or never registered, so order among mapped ids is not enough.
    if missing_labs:
        by_seg["main_unmapped_labels"] = len(missing_labs)

    # float caption bag (enriched pairing); same-bag captions also compared as sequences
    src_units = _source_float_units(flat_tex)
    xml_units = _xml_float_units(root)
    pairs = _pair_float_units(src_units, xml_units, xref_ids_for(None, labels)["label"])
    d_float = 0
    unpaired = 0
    details = []
    for i, j, how in pairs:
        s = src_units[i]
        if j is None:
            if s["cap_words"]:
                unpaired += 1
                by_seg[f"float:caption{i}"] = len(s["cap_words"])
                d_float += len(s["cap_words"])
                details.append({"src_i": i, "labels": s.get("labels"), "how": how, "n_cap": len(s["cap_words"])})
            continue
        x = xml_units[j]
        bag_miss = Counter(s["cap_words"]) - Counter(x["cap_words"])
        n = sum(bag_miss.values())
        if n == 0:
            n = _caption_order_deletions(s, x)
        by_seg[f"float:caption{i}"] = n
        if n:
            d_float += n
            details.append({"src_i": i, "xml_id": x.get("id"), "miss_n": n,
                            "miss": dict(bag_miss.most_common(8)), "how": how})

    unmapped_n = len(missing_labs)
    total = d_prose + d_ack + d_main + d_float + by_seg["formula_order"] + by_seg["algorithm"] + unmapped_n
    problems = total > 0 or unpaired > 0 or bool(crashed)
    if crashed:  # not compared is not passed, in every mode
        level, ok = "error", False
    elif shadow:
        level, ok = "info", True
    elif problems and as_error:
        level, ok = "error", False
    elif problems:
        level, ok = "warn", True
    else:
        level, ok = "info", True
    nonzero = {k: v for k, v in by_seg.items() if v}
    return {
        "check": "order",
        "ok": ok,
        "detail": (
            f"CHK-02 order_deletions={total} unpaired={unpaired} by_segment={nonzero}"
            + (f"; {crashed}" if crashed else "")
            + (" [error]" if problems and as_error and not shadow else "")
        ),
        "data": {
            "crashed": crashed,
            "level": level,
            "order_deletions": total,
            "order_by_segment": by_seg,
            "unpaired_captions": unpaired,
            "details": details[:15],
            "shadow": shadow,
            "missing_labs": missing_labs[:20],
        },
    }


def check_float_units(root, flat_tex: str, inv: dict | None = None, *, shadow: bool = False,
                      cells_as_error: bool = True, labels: dict | None = None) -> dict:
    """CHK-04 (CP4): enriched float caption pairing + table cell bag (layout stripped).

    Caption missing words → error. Cell bag missing → error when cells_as_error.
    """
    problems = []
    cell_warns = []
    src_units = _source_float_units(flat_tex)
    xml_units = _xml_float_units(root)
    pairs = _pair_float_units(src_units, xml_units, xref_ids_for(None, labels)["label"])
    panel_style = {"figure": subfloat_style(flat_tex, "figure"), "table": subfloat_style(flat_tex, "table")}
    panel_starts = _panel_chain_starts(src_units, {k: subfloat_continues(flat_tex, k) for k in ("figure", "table")})
    for i, j, how in pairs:
        s = src_units[i]
        src_panels = _source_panel_labels(s.get("body") or "", s.get("kind") or "", style=panel_style, start=panel_starts[i])
        if j is None:
            if s["cap_words"]:
                problems.append({
                    "unit": f"caption[{i}]",
                    "missing": dict(Counter(s["cap_words"]).most_common(20)),
                    "why": "no xml caption",
                    "labels": s.get("labels"),
                    "how": how,
                })
            if src_panels:
                problems.append({
                    "unit": f"caption[{i}]",
                    "why": "no xml float for panel labels",
                    "panel_labels": {"source": src_panels, "xml": []},
                    "labels": s.get("labels"),
                    "how": how,
                })
            continue
        x = xml_units[j]
        bag_miss = Counter(s["cap_words"]) - Counter(x["cap_words"])
        n = sum(bag_miss.values())
        if n:
            problems.append({
                "unit": f"caption[{i}]",
                "xml_id": x.get("id"),
                "missing": dict(bag_miss.most_common(20)),
                "how": how,
            })
        xml_el = x.get("el")
        xml_panels = _xml_panel_labels(xml_el) if xml_el is not None else []
        if src_panels != xml_panels:
            problems.append({
                "unit": f"caption[{i}]",
                "xml_id": x.get("id"),
                "panel_labels": {"source": src_panels, "xml": xml_panels},
                "how": how,
            })

    sbag = _source_table_cell_bag(flat_tex)
    xbag = _xml_table_cell_bag(root)
    cell_miss = sbag - xbag
    cell_n = sum(cell_miss.values())
    if cell_n:
        cell_warns.append({
            "miss_n": cell_n,
            "miss": dict(cell_miss.most_common(20)),
            "src_n": sum(sbag.values()),
            "xml_n": sum(xbag.values()),
        })
    # REVIEW 2.3: every table's words in source order, numbers included, table by table (no
    # multiset gate): two cells swapped, a row moved or a number changed is a deletion.
    sseqs = _source_table_word_seqs(flat_tex)
    xseqs = _xml_table_word_seqs(root)
    if len(sseqs) != len(xseqs):
        sseqs, xseqs = [[w for t in sseqs for w in t]], [[w for t in xseqs for w in t]]
    for k, (s, x) in enumerate(zip(sseqs, xseqs)):
        d_ord = _seq_source_deletions(s, x)
        if d_ord:
            cell_warns.append({
                "miss_n": d_ord,
                "miss": {"cell_word_order": d_ord},
                "table": k,
                "src_n": len(s),
                "xml_n": len(x),
            })

    has_cap = bool(problems)
    has_cell = bool(cell_warns)
    if shadow:
        level, ok = "info", True
    elif has_cap or (has_cell and cells_as_error):
        level, ok = "error", False
    elif has_cell:
        level, ok = "warn", True
    else:
        level, ok = "info", True
    return {
        "check": "float_units",
        "ok": ok,
        "detail": (
            f"CHK-04 float_units failed={len(problems)} cell_miss={cell_n}"
            + (f": {problems[0]}" if problems else "")
            + (" [error]" if not ok else "")
        ),
        "data": {
            "level": level,
            "float_units_failed": problems[:20],
            "table_cells_failed": cell_warns[:20],
            "shadow": shadow,
            "cells_as_error": cells_as_error,
        },
    }


def _source_image_panel_markers(unit_body: str, env: str = "") -> list[str]:
    r"""Markers typed under / beside an image inside a minipage or parbox that holds the image itself
    (`\begin{minipage}\includegraphics{..}\\(a)\end{minipage}`): `_source_panel_labels` skips such a box (it looks for a
    box that holds only the marker). The walker keeps the typed text as the panel's caption. Source order; a box whose
    leftover text is not a whole marker adds nothing."""
    from src.layout import canonical_panel, is_panel_marker, panel_plain
    from src.texutil import read_arg

    if not _FIGURE_PANEL_ENV_RE.fullmatch(env or ""):
        return []
    cands = sorted(_minipage_bodies(unit_body) + _parbox_bodies(unit_body), key=lambda x: x[0])
    out = []
    for _, inner in cands:
        if not re.search(r"\\includegraphics\b", inner):
            continue
        rest, i = [], 0
        for m in re.finditer(r"\\includegraphics\*?(?![A-Za-z@])", inner):
            if m.start() < i:
                continue
            j = m.end()
            for _ in range(2):   # [options] ... {file}
                _opt, k = read_arg(inner, j, optional=True)
                if _opt is None:
                    break
                j = k
            _file, j = read_arg(inner, j)
            rest.append(inner[i:m.start()])
            i = j if _file is not None else m.end()
        rest.append(inner[i:])
        mark = canonical_panel(panel_plain("".join(rest)))
        if is_panel_marker(mark):
            out.append(mark)
    return out


_MARKER_STEM_RE = re.compile(r"^\(?([A-Za-z]{1,4}|\d{1,3})\)?$")
_ROMAN_LOWER = ["i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii"]


def _marker_index(stem: str, style: str) -> int | None:
    """1-based position of a marker's letter in the style's own sequence, None when it is not in it."""
    if style == "alph":
        return ord(stem) - 96 if re.fullmatch(r"[a-z]", stem) else None
    if style == "Alph":
        return ord(stem) - 64 if re.fullmatch(r"[A-Z]", stem) else None
    if style == "roman":
        return _ROMAN_LOWER.index(stem) + 1 if stem in _ROMAN_LOWER else None
    if style == "Roman":
        return _ROMAN_LOWER.index(stem.lower()) + 1 if stem.isupper() and stem.lower() in _ROMAN_LOWER else None
    return int(stem) if stem.isdigit() and not stem.startswith("0") else None


def _xml_panel_markers(el) -> list[dict]:
    """Every panel marker of one fig-group in document order: {"panel": index of the <fig> (None: the group's own
    caption), "text": canonical marker, "where": label | caption | group-caption}. A <label> counts when its text is
    a marker, with or without brackets ("(a)", "a)", "a"); a caption paragraph counts when it is a whole bracketed
    marker (a one-letter caption is a caption)."""
    from src.layout import canonical_panel, is_panel_marker

    if el is None or _local(el.tag) not in _PANEL_GROUPS:
        return []
    panel_tag = _PANEL_GROUPS[_local(el.tag)]
    out, panel = [], -1
    for child in list(el):
        tag = _local(child.tag)
        if tag == "caption":
            for p in child:
                if _local(p.tag) == "p":
                    mark = canonical_panel("".join(p.itertext()).strip())
                    if is_panel_marker(mark):
                        out.append({"panel": None, "text": mark, "where": "group-caption"})
        elif tag == panel_tag:
            panel += 1
            lab = child.find("{*}label")
            if lab is not None:
                t = canonical_panel("".join(lab.itertext()).strip())
                if t and _MARKER_STEM_RE.fullmatch(t):
                    out.append({"panel": panel, "text": t, "where": "label"})
            cap = child.find("{*}caption")
            if cap is not None:
                for p in cap:
                    if _local(p.tag) == "p":
                        mark = canonical_panel("".join(p.itertext()).strip())
                        if is_panel_marker(mark):
                            out.append({"panel": panel, "text": mark, "where": "caption"})
    return out


def _canonical_marker_run(texts: list[str], start: int) -> str | None:
    """The style (alph, Alph, roman, Roman, arabic) in which `texts` are `start + 1`, `start + 2`, ... one bracket
    shape throughout, or None."""
    shapes = {("(" if t.startswith("(") else "") + ("" if t.endswith(")") else "-") for t in texts}
    if len(shapes) > 1:
        return None
    stems = []
    for t in texts:
        m = _MARKER_STEM_RE.fullmatch(t)
        if not m:
            return None
        stems.append(m.group(1))
    for style in ("alph", "Alph", "arabic", "roman", "Roman"):
        if [_marker_index(s, style) for s in stems] == [start + k + 1 for k in range(len(stems))]:
            return style
    return None


def _pdf_marker_before(pdf_norm: str, words_: list[str]) -> tuple[str, int] | None:
    """(marker printed right before the caption's first words (up to 4, at least 2), number of times those words occur in the PDF text), None
    when the words are not found or are not preceded by a marker. `pdf_norm` is the PDF text, whitespace collapsed."""
    if len(words_) < 2:
        return None
    pat = re.compile(r"(?<![A-Za-z0-9])" + r"[\s\-]+".join(re.escape(w) for w in words_[:4]) + r"(?![A-Za-z0-9])", re.I)
    hits = [m.start() for m in pat.finditer(pdf_norm)]
    if not hits:
        return None
    before = pdf_norm[max(0, hits[0] - 14):hits[0]]
    m = re.search(r"(?:^|\s)(\(\s*[A-Za-z0-9]{1,4}\s*\)|[A-Za-z0-9]{1,4}\))\s*$", before)
    return (re.sub(r"\s+", "", m.group(1)), len(hits)) if m else None


def check_panel_markers(root, flat_tex: str, *, labels: dict | None = None, pdf_text: str | None = None,
                        shadow: bool = False) -> dict:
    r"""Panel markers of every fig-group: "(a)", "(b)", ... Some are WRITTEN by the converter (a captioned
    subfigure's letter is `\thesubfigure`, generated text with no source words) and some are typed text of the
    paper kept as a panel label or as a panel's caption (`(a)` under an image in a minipage). Nothing else checked a
    marker that sits in a panel's caption, and a swapped, missing or repeated letter is a wrong figure.

    For a fig-group paired with its source float (as CHK-04 pairs them) the markers, in document order, are the ones
    the source gives: the typed markers of the float (minipage / parbox / tabular cells, `_source_panel_labels`; a
    box that holds the image too, `_source_image_panel_markers`) or else the caption package's letters in the verified
    style (`subfloat_style`), counted from where the previous floats' panels stopped when the float holds
    \ContinuedFloat (`_panel_chain_starts`). Without a source reading to compare with, the markers must be the
    canonical sequence of one style from the first letter (or from the continued chain's), one bracket shape, each
    typed in the source float. In every case a panel carries one marker. The arXiv PDF, where it prints a marker right
    before a panel's caption (the caption's first words found once), must print the same marker."""
    src_units = _source_float_units(flat_tex)
    xml_units = _xml_float_units(root)
    pairs = {j: i for i, j, _how in _pair_float_units(src_units, xml_units, xref_ids_for(None, labels)["label"])
             if j is not None}
    panel_style = {"figure": subfloat_style(flat_tex, "figure"), "table": subfloat_style(flat_tex, "table")}
    starts = _panel_chain_starts(src_units, {k: subfloat_continues(flat_tex, k) for k in ("figure", "table")})
    pdf_norm = re.sub(r"\s+", " ", unicodedata.normalize("NFKC", pdf_text or "")) if pdf_text else ""
    problems, groups, n_markers = [], 0, 0
    for j, x in enumerate(xml_units):
        el = x.get("el")
        if x.get("tag") not in _PANEL_GROUPS or el is None:
            continue
        groups += 1
        kind = "table" if x.get("tag") == "table-wrap-group" else "figure"
        marks = _xml_panel_markers(el)
        n_markers += len(marks)
        texts = [m["text"] for m in marks]
        panels = el.findall("{*}" + _PANEL_GROUPS[x["tag"]])
        i = pairs.get(j)
        why = []
        per_panel = Counter(m["panel"] for m in marks if m["panel"] is not None)
        if any(n > 1 for n in per_panel.values()):
            why.append("a panel carries more than one marker")
        expected: list[str] = []
        if i is not None:
            s = src_units[i]
            expected = (_source_panel_labels(s.get("body") or "", s.get("kind") or "", style=panel_style, start=starts[i])
                        or _source_image_panel_markers(s.get("body") or "", s.get("kind") or ""))
        if expected:
            if texts != expected:
                why.append(f"the source float's markers are {expected}, the XML's are {texts}")
        elif texts:
            first = starts[i].get(kind, 0) if i is not None else 0
            if len(set(texts)) != len(texts):
                why.append("a marker is repeated")
            elif _canonical_marker_run(texts, first) is None:
                why.append(f"the markers are not a, b, c, ... from {first + 1} in one style and one bracket shape")
            elif i is not None:
                body = src_units[i].get("body") or ""
                untyped = [t for t in texts if not re.search(r"\(?\s*" + re.escape(t.strip("()")) + r"\s*\)", body)]
                if untyped:
                    why.append(f"markers {untyped} are neither typed in the source float nor the caption package's letters")
            if len(texts) > len(panels):
                why.append("more markers than panels")
        if pdf_norm and texts:
            for p_i, p in enumerate(panels):
                cap = p.find("{*}caption")
                words_ = [w for w in (_prose_words_xml(cap) if cap is not None else [])]
                found = _pdf_marker_before(pdf_norm, words_)
                mine = [m["text"] for m in marks if m["panel"] == p_i]
                if not (found and found[1] == 1):
                    continue
                if mine and re.sub(r"\s+", "", found[0]) != mine[0]:
                    why.append(f"the PDF prints {found[0]} before the caption of panel {p_i + 1}, the XML has {mine[0]}")
                elif not mine:
                    why.append(f"the PDF prints {found[0]} before the caption of panel {p_i + 1}, the XML has no marker")
        if why:
            problems.append({"xml_id": x.get("id"), "markers": texts, "why": why[:4]})
    if shadow:
        level, ok = "info", True
    elif problems:
        level, ok = "error", False
    else:
        level, ok = "info", True
    return {
        "check": "panel_markers",
        "ok": ok,
        "detail": (f"CHK-04b panel_markers groups={groups} markers={n_markers} failed={len(problems)}"
                   + (f": {problems[0]}" if problems else "") + (" [error]" if not ok else "")),
        "data": {"level": level, "groups": groups, "markers": n_markers, "failed": problems[:20], "shadow": shadow},
    }


def _strip_math_overlays(tex: str) -> str:
    """Remove overset/underset/stackrel wrappers; keep the base (2nd arg)."""
    from src.texutil import read_arg
    s = tex or ""
    changed = True
    while changed:
        changed = False
        for cmd in ("overset", "underset", "stackrel"):
            pat = re.compile(r"\\" + cmd + r"(?![A-Za-z])")
            m = pat.search(s)
            if not m:
                continue
            j = m.end()
            a, j1 = read_arg(s, j)
            b, j2 = read_arg(s, j1)
            if a is None or b is None:
                continue
            s = s[: m.start()] + "{" + (b or "") + "}" + s[j2:]
            changed = True
            break
    return s


def _unwrap_tex_math(tex: str) -> str:
    """Strip pandoc/MathML tex-math wrappers to the author formula."""
    s = tex or ""
    m = re.search(r"\\begin\{document\}(.*?)\\end\{document\}", s, flags=re.S)
    if m:
        s = m.group(1)
    s = s.strip()
    s = re.sub(r"^\\\(|\\\)$|^\$+|\$+$|^\\\[|\\\]$", "", s.strip())
    return s.strip()


def _tex_numbers_structure_aware(tex: str) -> list[str]:
    """Digit runs from TeX: overlays stripped, frac expanded, sub-before-sup recursively.

    Unbraced scripts follow TeX (A_13_1 → A_{1}3_{1}), matching FIX-03.
    Nested T^1_{A_1^2A_2} → [1,2,2,1] (subscript of T before its superscript).
    """
    from src.texutil import read_arg
    s = _strip_math_overlays(tex or "")
    try:
        from formulas import script_args_braced
        s = script_args_braced(s)
    except Exception:
        s = re.sub(r"(?<!\\)([_^])(\s*)(\d)", r"\1{\3}", s)
    s = re.sub(r"\\displaystyle|\\textstyle|\\scriptstyle|\\scriptscriptstyle", " ", s)
    for _ in range(8):
        ns = re.sub(r"\\(?:frac|tfrac|dfrac)\s*\{([^{}]*)\}\s*\{([^{}]*)\}", r" \1 \2 ", s)
        ns = re.sub(r"\\(?:frac|tfrac|dfrac)\s*\{([^{}]*)\}\s*(\d)", r" \1 \2 ", ns)
        ns = re.sub(r"\\(?:frac|tfrac|dfrac)\s*(\d)\s*\{([^{}]*)\}", r" \1 \2 ", ns)
        ns = re.sub(r"\\(?:frac|tfrac|dfrac)\s*(\d)\s*(\d)", r" \1 \2 ", ns)
        if ns == s:
            break
        s = ns

    def read_script(chunk: str, i: int) -> tuple[str, int]:
        j = i + 1
        while j < len(chunk) and chunk[j].isspace():
            j += 1
        if j >= len(chunk):
            return "", j
        if chunk[j] == "{":
            arg, j2 = read_arg(chunk, j)
            if j2 <= j:
                return "", j + 1
            return arg or "", j2
        if chunk[j] == "\\":
            m = re.match(r"\\([A-Za-z@]+|.)", chunk[j:])
            if not m:
                return "", j + 1
            return m.group(0), j + len(m.group(0))
        return chunk[j], j + 1

    def walk(chunk: str) -> list[str]:
        out: list[str] = []
        i = 0
        n = len(chunk)
        steps = 0
        limit = max(n * 20, 1000)
        while i < n:
            steps += 1
            if steps > limit:
                break  # hard stop against malformed TeX
            ch = chunk[i]
            if ch == "\\":
                # \{ \} \$ etc. / named commands
                m = re.match(r"\\([A-Za-z@]+|.)", chunk[i:])
                if not m:
                    i += 1
                    continue
                token = m.group(0)
                j = i + len(token)
                # skip \{ \} and other single-char escapes entirely (no scripts)
                if len(token) == 2 and not token[1].isalpha():
                    i = j
                    continue
                scripts = {"_": [], "^": []}
                k = j
                while k < n and chunk[k].isspace():
                    k += 1
                while k < n and chunk[k] in "^_":
                    kind = chunk[k]
                    body, k2 = read_script(chunk, k)
                    if k2 <= k:
                        k += 1
                        break
                    scripts[kind].append(body)
                    k = k2
                    while k < n and chunk[k].isspace():
                        k += 1
                for body in scripts["_"]:
                    out.extend(walk(body))
                for body in scripts["^"]:
                    out.extend(walk(body))
                i = k if (scripts["_"] or scripts["^"]) else j
                continue
            if ch.isdigit():
                j = i
                while j < n and chunk[j].isdigit():
                    j += 1
                out.append(chunk[i:j])
                i = j
                continue
            if ch == "{":
                arg, j2 = read_arg(chunk, i)
                if j2 <= i:
                    i += 1
                    continue
                out.extend(walk(arg or ""))
                i = j2
                continue
            if ch.isalnum() or ch in (")", "]"):
                j = i + 1
                scripts = {"_": [], "^": []}
                k = j
                while k < n and chunk[k].isspace():
                    k += 1
                while k < n and chunk[k] in "^_":
                    kind = chunk[k]
                    body, k2 = read_script(chunk, k)
                    if k2 <= k:
                        k += 1
                        break
                    scripts[kind].append(body)
                    k = k2
                    while k < n and chunk[k].isspace():
                        k += 1
                for body in scripts["_"]:
                    out.extend(walk(body))
                for body in scripts["^"]:
                    out.extend(walk(body))
                i = k if (scripts["_"] or scripts["^"]) else j
                continue
            if ch in "^_":
                # Collect a run of adjacent scripts; emit all _ before all ^ (sub-before-sup).
                scripts = {"_": [], "^": []}
                k = i
                while k < n and chunk[k] in "^_":
                    kind = chunk[k]
                    body, k2 = read_script(chunk, k)
                    if k2 <= k:
                        k += 1
                        break
                    scripts[kind].append(body)
                    k = k2
                    while k < n and chunk[k].isspace():
                        k += 1
                for body in scripts["_"]:
                    out.extend(walk(body))
                for body in scripts["^"]:
                    out.extend(walk(body))
                i = k if k > i else i + 1
                continue
            i += 1
        return out

    return walk(s)



def _mathml_numbers(math_el) -> list[str]:
    """Ordered mn digit runs, excluding overset/underset overlays (mover/munder accent).

    For munderover: keep base only (child 0); skip overlays (children 1+).
    For mover/munder: keep base (child 0); skip accent (child 1).
    msub/msup/msubsup keep all descendants (structural scripts).
    """
    nums: list[str] = []
    if math_el is None:
        return nums

    def collect(el, skip=False):
        if el is None or not isinstance(el.tag, str):
            return
        if skip:
            return
        tag = _local(el.tag)
        if tag == "mn":
            t = unicodedata.normalize("NFKC", "".join(el.itertext()))
            nums.extend(re.findall(r"\d+", t))
            return
        if tag in ("mover", "munder", "munderover"):
            children = [c for c in el if isinstance(c.tag, str)]
            if children:
                collect(children[0], skip=False)  # base only
            return
        for child in el:
            collect(child, skip=False)

    collect(math_el)
    return nums



def check_mathml_numbers(root, *, shadow: bool = False, ordered_as_error: bool = True) -> dict:
    """CHK-07: MathML number multiset ⊆ TeX (error); ordered → error after overlay strip (CP4)."""
    from collections import Counter as _C
    failed = []
    ordered_fail = []
    mi_warn = []
    if root is None:
        return {"check": "mathml_numbers", "ok": True, "detail": "no root", "data": {"level": "info"}}
    for alt in root.xpath("//*[local-name()='alternatives']"):
        if any(_local(a) == "ref-list" for a in alt.iterancestors()):
            continue
        tm = None
        math = None
        for ch in alt:
            ln = _local(ch.tag)
            if ln == "tex-math":
                tm = ch
            elif ln == "math":
                math = ch
        if tm is None or math is None:
            continue
        tex = _unwrap_tex_math("".join(tm.itertext()))
        tex_nums = _tex_numbers_structure_aware(tex)
        mml_nums = _mathml_numbers(math)
        extra = _C(mml_nums) - _C(tex_nums)
        if extra:
            failed.append({
                "tex": tex[:80],
                "tex_nums": tex_nums[:20],
                "mml_nums": mml_nums[:20],
                "extra": dict(extra),
            })
        elif len(tex_nums) == len(mml_nums) and tex_nums != mml_nums:
            ordered_fail.append({"tex": tex[:60], "tex_nums": tex_nums, "mml_nums": mml_nums})
        tex_letters = set(re.findall(r"[A-Za-z]", tex))
        mi_letters = set()
        for mi in math.xpath(".//*[local-name()='mi']"):
            mi_letters.update(re.findall(r"[A-Za-z]", "".join(mi.itertext())))
        if mi_letters - tex_letters:
            mi_warn.append({"tex": tex[:40], "extra_mi": sorted(mi_letters - tex_letters)})

    ord_is_err = bool(ordered_fail) and ordered_as_error and not shadow
    hard_fail = bool(failed) or ord_is_err
    ok = not hard_fail
    if shadow:
        ok = True
    if shadow:
        level = "info"
    elif failed or ord_is_err:
        level = "error"
    elif ordered_fail:
        level = "warn"
    else:
        level = "info"
    return {
        "check": "mathml_numbers",
        "ok": ok,
        "detail": (
            f"CHK-07 mathml_numbers failed={len(failed)} ordered={len(ordered_fail)} "
            f"mi_warn={len(mi_warn)}"
        ),
        "data": {
            "level": level,
            "mathml_failed": failed[:20],
            "ordered_warn": ordered_fail[:10],  # key kept for CP3c tests / report
            "ordered_failed": ordered_fail[:10] if ordered_as_error else [],
            "mi_warn": mi_warn[:10],
            "shadow": shadow,
            "ordered_as_error": ordered_as_error,
        },
    }


# ---- REVIEW 2.1: MathML vs TeX -------------------------------------------------------------

# function names LaTeX prints in upright letters (\min -> "min")
_TEX_FUNCTION_NAMES = frozenset({
    "sin", "cos", "tan", "cot", "sec", "csc", "log", "ln", "lg", "exp", "max", "min", "sup", "inf", "lim",
    "liminf", "limsup", "det", "arg", "dim", "ker", "deg", "gcd", "hom", "Pr", "mod", "bmod", "pmod",
    "sinh", "cosh", "tanh", "coth", "arcsin", "arccos", "arctan", "argmax", "argmin",
})
# commands whose next N braced arguments print nothing in the formula (names, colours, sizes, keys)
_TEX_SILENT_ARGS = {
    "label": 1, "ref": 1, "eqref": 1, "tag": 1, "color": 1, "textcolor": 1, "hspace": 1, "vspace": 1,
    "mspace": 1, "rule": 2, "raisebox": 1, "scalebox": 1, "resizebox": 2, "colorbox": 1, "fcolorbox": 2,
    "cite": 1, "citep": 1, "citet": 1, "end": 1,
}
_MATH_ALNUM_EXTRA = "ℝℕℤℚℂℍℙℒℱℋℬℰℳℐℛℭℌℑℜℨ"  # letterlike forms of \mathbb / \mathcal / \mathfrak letters
_MINUS_CHARS = "-\u2212\u2013"


def _count_math_char(out: Counter, ch: str) -> None:
    if "a" <= ch <= "z" or "A" <= ch <= "Z" or "0" <= ch <= "9" or ch in "+=<>":
        out[ch] += 1
    elif ch in _MINUS_CHARS:
        out["-"] += 1


def tex_math_tokens(tex: str) -> Counter:
    """Latin letters, digits and + − = < > a TeX formula prints, read from the TeX alone.

    Command names print nothing (\\alpha, \\frac), except function names (\\min prints "min");
    the arguments of label/ref/colour/size commands and environment names print nothing."""
    from src.formula_symbols import _drop_display_env_args  # noqa: PLC0415
    from src.texutil import read_arg  # noqa: PLC0415
    s = re.sub(r"(?<!\\)%[^\n]*", "", _drop_display_env_args(tex or ""))   # a verified math_display environment's set-up arguments print nothing
    s = re.sub(r"\\not\s*[=<>]", " ", s)  # \not= prints ≠
    keep: list[str] = []
    i, n = 0, len(s)
    while i < n:
        if s[i] != "\\":
            keep.append(s[i])
            i += 1
            continue
        m = re.match(r"\\([A-Za-z]+)\*?", s[i:])
        if not m:
            i += 2  # \{ \, \\ ...: a symbol or spacing, never a letter or digit
            continue
        name = m.group(1)
        i += m.end()
        if name in _TEX_FUNCTION_NAMES:
            keep.append(" " + name + " ")
        if name == "begin":
            env, j = read_arg(s, i)
            if env is None:
                continue
            i = j
            _, i = read_arg(s, i, optional=True)
            if env.strip() in ("array", "tabular", "subarray", "alignat", "alignat*"):
                _, i = read_arg(s, i)  # column spec / column count
            continue
        for _ in range(_TEX_SILENT_ARGS.get(name, 0)):
            _, i = read_arg(s, i, optional=True)
            arg, j = read_arg(s, i)
            if arg is None:
                break
            i = j
    out: Counter = Counter()
    for ch in "".join(keep):
        _count_math_char(out, ch)
    return out


def mathml_tokens(math_el) -> Counter:
    """The same tokens as tex_math_tokens, read from a MathML element (math alphanumerics folded)."""
    out: Counter = Counter()
    if math_el is None:
        return out
    for t in math_el.xpath(".//text()[not(ancestor::*[local-name()='annotation' or local-name()='annotation-xml'])]"):
        for ch in str(t):
            if 0x1D400 <= ord(ch) <= 0x1D7FF or ch in _MATH_ALNUM_EXTRA:
                ch = unicodedata.normalize("NFKC", ch)
            _count_math_char(out, ch)
    return out


def mathml_signature(math_el) -> list:
    """Element names, attributes (ids aside) and text of a MathML tree, in document order."""
    if math_el is None:
        return []
    out = []
    for e in math_el.iter():
        if not isinstance(e.tag, str):
            continue
        out.append((_local(e.tag), tuple(sorted((k, v) for k, v in e.attrib.items() if k != "id")),
                    (e.text or "").strip(), (e.tail or "").strip() if e is not math_el else ""))
    return out


DETERMINISTIC_ENGINES = frozenset({"pandoc", "latexmlmath", "rule"})


def accepted_formula_rewrites(call_logs_dir: Path | None) -> dict[str, set[str]]:
    """token → TeX rewrites the formulas model returned in a call that succeeded (00_api_call_logs)."""
    import json  # noqa: PLC0415
    out: dict[str, set[str]] = {}
    if call_logs_dir is None or not Path(call_logs_dir).is_dir():
        return out
    for d in sorted(Path(call_logs_dir).iterdir()):
        try:
            call = json.loads((d / "call.json").read_text(encoding="utf-8"))
            if call.get("step") != "formulas" or call.get("status") != "success":
                continue
            reply = json.loads((d / "response_text.txt").read_text(encoding="utf-8"))
        except Exception:
            continue
        for f in reply.get("formulas") or []:
            tok = str(f.get("token") or "").strip("[] ")
            if tok and f.get("tex_for_mathml"):
                out.setdefault(tok, set()).add(f["tex_for_mathml"])
    return out


def check_formula_mathml(root, tokens: dict, formulas: dict, *, call_logs_dir: Path | None = None) -> dict:
    """REVIEW 2.1: every formula's MathML is the formula stage's for that exact TeX, from a
    deterministic engine or an accepted model call, and prints the TeX's letters, digits and signs.

    1. formulas.json (08_formulas) holds MathML for the token → the final XML has MathML for that
       formula, equal to it element by element (a later stage changed or dropped nothing);
       no MathML there → none in the XML.
    2. engine pandoc / latexmlmath / rule; or "model" with source_tex = the token's TeX and the
       rewrite answered by a successful formulas call in the call logs.
    3. independent of every converter: the multiset of Latin letters, digits and + − = < > of the
       tex-math equals that of the MathML, both ways (a changed sign, letter or number, a lost <mn>)."""
    problems: list[str] = []
    by_id: dict[str, list] = {}
    for el in root.iter("disp-formula", "inline-formula"):
        if el.get("id") and not any(_local(a.tag) == "ref-list" for a in el.iterancestors()):
            by_id.setdefault(el.get("id"), []).append(el)
    rewrites = None
    n = with_mml = 0
    for tok, d in (tokens or {}).items():
        if d.get("kind") not in ("DISP", "INL"):
            continue
        fid = tok[5:-1].lower()
        els = by_id.get(fid) or [e for k, v in by_id.items() if k.endswith("-" + fid) for e in v]
        if not els:
            continue  # absent formulas are the `formulas` check's
        n += 1
        el = els[0]
        math = el.find(f".//{{{MML_NS}}}math")
        f = (formulas or {}).get(tok) or {}
        stage = f.get("mathml")
        if not stage:
            if math is not None:
                problems.append(f"{fid}: MathML in the XML, but the formula stage made none")
            continue
        with_mml += 1
        if math is None:
            problems.append(f"{fid}: MathML lost (the formula stage made it)")
            continue
        try:
            stage_el = etree_fromstring(stage)
        except Exception as err:
            problems.append(f"{fid}: formula-stage MathML unreadable ({err})")
            continue
        if mathml_signature(stage_el) != mathml_signature(math):
            problems.append(f"{fid}: MathML differs from the formula stage's for this TeX")
        engine = f.get("engine")
        if engine not in DETERMINISTIC_ENGINES:
            if engine != "model" or f.get("source_tex") != d.get("tex"):
                problems.append(f"{fid}: MathML engine {engine!r} for another TeX or an unknown engine")
            else:
                if rewrites is None:
                    rewrites = accepted_formula_rewrites(call_logs_dir)
                if f.get("tex_for_mathml") not in rewrites.get(tok, set()):
                    problems.append(f"{fid}: model rewrite not found in a successful formulas call")
        tm = el.find(".//tex-math")
        tex = _unwrap_tex_math("".join(tm.itertext())) if tm is not None else d.get("tex", "")
        a, b = tex_math_tokens(tex), mathml_tokens(math)
        if a != b:
            lost, extra = a - b, b - a
            problems.append(f"{fid}: MathML vs TeX tokens differ"
                            + (f"; TeX only {dict(lost)}" if lost else "")
                            + (f"; MathML only {dict(extra)}" if extra else ""))
    ok = not problems
    return {
        "check": "formula_mathml",
        "ok": ok,
        "detail": (f"{n} formulas, {with_mml} with formula-stage MathML; {len(problems)} problem(s)"
                   + (f": {'; '.join(problems[:4])}" if problems else "")),
        "data": {"level": "info" if ok else "error", "problems": problems[:100]},
    }


# ---- REVIEW 2.4: front prose in order -------------------------------------------------------

_NOTE_CMD_RE = re.compile(r"\\(?:footnote|thanks)(?![A-Za-z])\s*(?:\[[^\]]*\])?")


def _drop_note_args(tex: str) -> str:
    """\\footnote{..} / \\thanks{..} removed (their text is a footnote's, not the prose's)."""
    from src.texutil import read_arg  # noqa: PLC0415
    s = tex or ""
    while True:
        m = _NOTE_CMD_RE.search(s)
        if not m:
            return s
        _, j = read_arg(s, m.end())
        s = s[:m.start()] + " " + s[max(j, m.end()):]


def front_source_words(tex: str) -> list[str]:
    from src.texutil import scan_math  # noqa: PLC0415
    s = _drop_note_args(tex)
    parts, pos = [], 0
    for span in scan_math(s):
        parts.append(s[pos:span.start] + " ")
        pos = span.end
    parts.append(s[pos:])
    return word_list(tex_text("".join(parts), keep_urls=True))


def front_xml_words(el) -> list[str]:
    """Prose words of a front element: formulas, footnote marks and labels left out."""
    if el is None:
        return []
    texts = el.xpath(
        ".//text()[not(ancestor::*[local-name()='tex-math' or local-name()='inline-formula'"
        " or local-name()='disp-formula' or local-name()='fn' or local-name()='label'])"
        " and not(ancestor::*[namespace-uri()=$m]) and not(ancestor::*[local-name()='xref'][@ref-type='fn'])]",
        m=MML_NS)
    texts = [t for t in texts if not _ancestor_script_mark(t)]
    return word_list(" ".join(str(t) for t in texts))


FRONT_PROSE = (("abstract_latex", "abstract", ".//{*}front//{*}abstract"),
               ("title_latex", "article-title", ".//{*}front//{*}title-group/{*}article-title"),
               ("subtitle_latex", "subtitle", ".//{*}front//{*}title-group/{*}subtitle"))


def check_front_order(root, front: dict, flat_tex: str) -> dict:
    """REVIEW 2.4: abstract, title and subtitle word for word and in order.

    The front stage's verbatim copy (front.json `*_latex`) must be one unbroken run of the source's
    own words (read from main_flat.tex here), and the XML element must print exactly that word
    sequence: a word dropped, changed, added or moved fails, however often it occurs elsewhere."""
    from src.texutil import drop_dead_code, split_document, strip_comments  # noqa: PLC0415
    text = flat_tex or ""
    flat_seq = " " + " ".join(front_source_words(drop_dead_code(strip_comments(text)))) + " "
    # the title block as the typeset view prints it (`\\title{\\papertitle}`): the front stage copies the words the macro prints
    from src import typeset  # noqa: PLC0415
    printed = split_document(typeset.printed_title_block(text))[0]
    if printed != split_document(text)[0]:
        flat_seq += " ".join(front_source_words(drop_dead_code(strip_comments(printed)))) + " "
    problems: list[str] = []
    compared = []
    for key, name, xp in FRONT_PROSE:
        src = front_source_words((front or {}).get(key) or "")
        els = root.findall(xp) if root is not None else []
        got = [w for el in els for w in front_xml_words(el)]
        if not src and not got:
            continue
        compared.append(name)
        if src and (" " + " ".join(src) + " ") not in flat_seq:
            problems.append(f"{name}: the front stage's text is not one run of source words")
        if src != got:
            import difflib  # noqa: PLC0415
            ops = [(t, " ".join(src[a:b])[:40], " ".join(got[c:d])[:40])
                   for t, a, b, c, d in difflib.SequenceMatcher(None, src, got, autojunk=False).get_opcodes()
                   if t != "equal"]
            problems.append(f"{name}: XML words differ from the source: {ops[:3]}")
    ok = not problems
    return {
        "check": "front_order",
        "ok": ok,
        "detail": (f"compared word for word: {', '.join(compared) or 'nothing'}; {len(problems)} problem(s)"
                   + (f": {'; '.join(problems[:3])}" if problems else "")),
        "data": {"level": "info" if ok else "error", "problems": problems},
    }


# ---- REVIEW 2.8: link targets ---------------------------------------------------------------

_URL_CMD_RE = re.compile(r"\\(url|href|burlalt|doi)(?![A-Za-z])\s*(?=\{)")


def source_hrefs(tex: str) -> list[tuple[str, str]]:
    """(url, printable display) of \\url / \\href / \\doi and a .bbl's \\burlalt{text}{url}."""
    from src.texutil import read_arg, tex_text  # noqa: PLC0415
    out = []
    for m in _URL_CMD_RE.finditer(tex or ""):
        arg, j = read_arg(tex, m.end())
        display = arg or ""
        if m.group(1) == "burlalt":
            display = arg or ""
            arg, _ = read_arg(tex, j)
        elif m.group(1) == "href":
            display, _ = read_arg(tex, j)
            display = display or ""
        url = re.sub(r"\\([%#_&~$])", r"\1", (arg or "").strip())
        if m.group(1) == "doi" and url:
            url = "doi:" + url
        if not url:
            continue
        try:
            shown = " ".join(tex_text(display or url).split())
        except Exception:
            shown = " ".join((display or url).split())
        out.append((url, shown))
    return out


def source_urls(tex: str) -> list[str]:
    """Targets of \\url / \\href / \\doi (and a .bbl's \\burlalt{text}{url}), TeX escapes undone."""
    return [u for u, _ in source_hrefs(tex)]


def canonical_url(url: str) -> str:
    """A DOI or arXiv link and the pub-id holding the same id compare equal."""
    u = (url or "").strip()
    m = re.match(r"(?:doi:\s*|https?://(?:dx\.)?doi\.org/)(10\.\S+)$", u, re.I)
    if m:
        return "doi:" + m.group(1).lower()
    m = re.match(r"https?://(?:www\.)?arxiv\.org/(?:abs|pdf)/(.+?)(?:\.pdf)?$", u, re.I)
    if m:
        return "arxiv:" + m.group(1)
    return u


def check_urls(root, flat_tex: str, front_commands: list[str] | None = None) -> dict:
    """REVIEW 2.8: every link target of the source is a link target of the XML.

    Text (body, notes, front): the <ext-link>/<uri> hrefs outside the reference list equal the
    source's \\url/\\href targets as a multiset, both ways (a link removed, re-pointed or invented).
    Bibliography: each target of a reference is kept in the reference list, as an ext-link / uri,
    or as the pub-id holding the same DOI / arXiv id."""
    from src.texutil import drop_dead_code, find_bibliography, split_document, strip_comments  # noqa: PLC0415
    XL = "{http://www.w3.org/1999/xlink}href"
    text = flat_tex or ""
    if re.search(r"\\begin\s*\{document\}", text):
        text = split_document(text)[1]
    text = drop_dead_code(strip_comments(text))
    bib = find_bibliography(text)
    bib_text = text[bib[0]:bib[3]] if bib else ""
    if bib:
        text = text[:bib[0]] + " " + text[bib[3]:]
    src = Counter(source_urls(text))
    for c in front_commands or []:
        src.update(source_urls(c))
    got: Counter = Counter()
    bib_got: Counter = Counter()
    for e in root.iter("{*}ext-link", "{*}uri", "ext-link", "uri"):
        href = (e.get(XL) or "".join(e.itertext())).strip()
        if any(_local(a.tag) == "ref-list" for a in e.iterancestors()):
            bib_got[canonical_url(href)] += 1
        else:
            got[href] += 1
    for e in root.iter("{*}pub-id", "pub-id"):
        typ = e.get("pub-id-type")
        if typ in ("doi", "arxiv"):
            val = "".join(e.itertext()).strip()
            bib_got[f"{typ}:{val.lower() if typ == 'doi' else val}"] += 1
    bib_src = Counter(canonical_url(u) for u in source_urls(bib_text))
    lost, extra, bib_lost = src - got, got - src, bib_src - bib_got
    problems = ([f"text link lost or re-pointed: {u}" for u in sorted(lost)]
                + [f"text link not in the source: {u}" for u in sorted(extra)]
                + [f"reference link lost: {u}" for u in sorted(bib_lost)])
    ok = not problems
    return {
        "check": "urls",
        "ok": ok,
        "detail": (f"{sum(src.values())} text and {sum(bib_src.values())} reference link target(s) in the source; "
                   f"{len(problems)} problem(s)" + (f": {'; '.join(problems[:4])}" if problems else "")),
        "data": {"level": "info" if ok else "error", "problems": problems[:50]},
    }


# ---- REVIEW 2.9: which image each graphic shows ---------------------------------------------

_GRAPHIC_CMD_RE = re.compile(r"\\(includegraphics|includesvg)\*?\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}")
_WEB_EXTS = {"png", "jpg", "jpeg", "gif"}


def _stem_ext(path: str) -> tuple[str, str]:
    base = (path or "").strip().replace("\\", "/").rsplit("/", 1)[-1]
    m = re.match(r"^(.*)\.([A-Za-z0-9]{2,4})$", base)
    return (m.group(1), m.group(2).lower()) if m else (base, "")


def source_graphics(flat_tex: str) -> list[tuple[str, str]]:
    """(file stem, extension or "") of every \\includegraphics / \\includesvg, in source order."""
    from src.texutil import drop_dead_code, split_document, strip_comments  # noqa: PLC0415
    text = printed_flat(flat_tex or "")
    if re.search(r"\\begin\s*\{document\}", text):
        text = split_document(text)[1]
    out = []
    for m in _GRAPHIC_CMD_RE.finditer(drop_dead_code(strip_comments(text))):
        stem, ext = _stem_ext(m.group(2))
        out.append((stem, ext or ("svg" if m.group(1) == "includesvg" else "")))
    return out


def check_graphics(root, flat_tex: str) -> dict:
    """REVIEW 2.9: the n-th image of the source is the n-th image of the XML (same file stem, same
    extension when the source names one); a web copy (specific-use="web") is a raster of the
    original beside it. Counts alone miss two swapped hrefs."""
    XL = "{http://www.w3.org/1999/xlink}href"
    src = source_graphics(flat_tex)
    xml: list[tuple[str, str]] = []
    problems: list[str] = []
    for g in root.iter("{*}graphic", "{*}inline-graphic", "graphic", "inline-graphic"):
        href = g.get(XL) or ""
        stem, ext = _stem_ext(href)
        if g.get("specific-use") == "web":
            sib = [s for s in g.getparent() if s is not g and isinstance(s.tag, str)
                   and _local(s.tag) in ("graphic", "inline-graphic") and s.get("specific-use") != "web"]
            if ext not in _WEB_EXTS or not sib or _stem_ext(sib[0].get(XL) or "")[0] != stem:
                problems.append(f"web copy {href!r} is not a raster of the original beside it")
            continue
        xml.append((stem, ext))
    if [s for s, _ in src] != [s for s, _ in xml]:
        import difflib  # noqa: PLC0415
        a, b = [s for s, _ in src], [s for s, _ in xml]
        ops = [(t, a[i1:i2][:3], b[j1:j2][:3]) for t, i1, i2, j1, j2
               in difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes() if t != "equal"]
        problems.append(f"image files differ from the source's \\includegraphics order: {ops[:3]}")
    else:
        for (s, se), (_, xe) in zip(src, xml):
            if se and xe and se != xe:
                problems.append(f"{s}: source names .{se}, XML shows .{xe}")
    ok = not problems
    return {
        "check": "graphics",
        "ok": ok,
        "detail": (f"{len(src)} source image(s), {len(xml)} XML graphic(s); {len(problems)} problem(s)"
                   + (f": {'; '.join(problems[:3])}" if problems else "")),
        "data": {"level": "info" if ok else "error", "problems": problems[:50]},
    }


def _label_key(part: str) -> tuple:
    """"(2.3b)" → (2, 3, 'b'): numbers compare as numbers, letters as letters."""
    return tuple(int(x) if x.isdigit() else x for x in re.findall(r"\d+|[A-Za-z]+", part))


def _label_order(key: tuple) -> tuple:
    """Sort key for _label_key tuples that mix numbers and letters: a chapter-numbered book prints (1.1), (2.1),
    then the appendix (A.1); numbers come before letters, each compared with its own kind."""
    return tuple((0, x, "") if isinstance(x, int) else (1, 0, x) for x in key)


def source_numbered_rows(flat_tex: str) -> int:
    """Equation numbers LaTeX prints with its own counter: one per numbered equation / row, read
    from the source by texutil.scan_math (no stage output)."""
    from src.texutil import drop_dead_code, scan_math, split_document, strip_comments  # noqa: PLC0415
    text = printed_flat(flat_tex or "")
    if re.search(r"\\begin\s*\{document\}", text):
        text = split_document(text)[1]
    n = 0
    for s in scan_math(drop_dead_code(strip_comments(text))):
        if s.display and s.numbered and not s.tags:
            n += len(s.rows) if s.rows else 1
    return n


def check_disp_labels(root, tokens: dict, flat_tex: str | None = None) -> dict:
    """REVIEW 2.5: equation numbers.

    1. each display formula's <label> is the number normalize gave that formula ("(1)", or
       "(26a), (26b)" for rows); none when it has none;
    2. independent of the stages: auto numbers rise in document order, and there are as many of
       them as numbered rows in the source (texutil.scan_math)."""
    problems: list[str] = []
    by_id = {el.get("id"): el for el in root.iter("disp-formula") if el.get("id")}
    auto_ids: set[str] = set()
    for tok, d in (tokens or {}).items():
        if d.get("kind") != "DISP":
            continue
        fid = tok[5:-1].lower()
        el = by_id.get(fid)
        if el is None:
            continue
        lab = el.find("label")
        got = " ".join("".join(lab.itertext()).split()) if lab is not None else ""
        want = ", ".join(d.get("tags") or [])
        if got != want:
            problems.append(f"{fid}: label {got!r}, source number {want!r}")
        if d.get("auto_number"):
            auto_ids.add(fid)
    seq = []
    for el in root.iter("disp-formula"):
        lab = el.find("label")
        if el.get("id") in auto_ids and lab is not None:
            seq.extend(_label_key(p) for p in "".join(lab.itertext()).split(",") if p.strip())
    if seq != sorted(seq, key=_label_order):
        problems.append("automatic equation numbers do not rise in document order")
    if flat_tex is not None:
        n_src = source_numbered_rows(flat_tex)
        if n_src != len(seq):
            problems.append(f"source numbers {n_src} equation row(s), JATS labels {len(seq)} automatically")
    ok = not problems
    return {
        "check": "disp_labels",
        "ok": ok,
        "detail": (f"{len(seq)} automatic equation number(s); {len(problems)} problem(s)"
                   + (f": {'; '.join(problems[:4])}" if problems else "")),
        "data": {"level": "info" if ok else "error", "problems": problems[:50]},
    }


def etree_fromstring(xml: str):
    from lxml import etree  # noqa: PLC0415
    return etree.fromstring(xml.encode("utf-8") if isinstance(xml, str) else xml)


def _balanced_arg(s: str, i: int) -> int:
    """s[i] is '{'; return the index after the matching '}'."""
    depth = 0
    for j in range(i, len(s)):
        if s[j] == "{":
            depth += 1
        elif s[j] == "}":
            depth -= 1
            if depth == 0:
                return j + 1
    return len(s)


_TITLE_DROP_RE = re.compile(
    r"\\(footnotemark|footnote|thanks|texorpdfstring|"
    r"(?:eq|c|C|auto|page|name)?ref|label)\*?"
    r"(?:\s*\[[^\]]*\])?"
)


def _clean_title_tex(tex: str) -> str:
    """Drop \\ref-family, \\label, \\footnote/\\thanks/\\footnotemark, keep first arg of \\texorpdfstring."""
    t = tex or ""
    out: list[str] = []
    i = 0
    while True:
        m = _TITLE_DROP_RE.search(t, i)
        if not m:
            out.append(t[i:])
            break
        out.append(t[i:m.start()])
        name = m.group(1)
        if name == "footnotemark":
            i = m.end()
            continue
        j = m.end()
        while j < len(t) and t[j].isspace():
            j += 1
        if j < len(t) and t[j] == "{":
            end = _balanced_arg(t, j)
            if name == "texorpdfstring":
                out.append(t[j + 1:end - 1])
                k = end
                while k < len(t) and t[k].isspace():
                    k += 1
                i = _balanced_arg(t, k) if k < len(t) and t[k] == "{" else end
            else:
                i = end
        else:
            i = m.end()
    return "".join(out)


def _title_words_tex(tex: str) -> tuple[str, ...]:
    from src.texutil import tex_text as _tt
    return tuple(word_list(_tt(_clean_title_tex(tex or ""))))


def _title_words_xml(title_el) -> tuple[str, ...]:
    """Prose words of a <title>, with <xref> elements removed (tails kept)."""
    if title_el is None:
        return ()
    t = copy.deepcopy(title_el)
    for xref in list(t.iter("{*}xref")):
        par = xref.getparent()
        if par is None:
            continue
        tail = xref.tail or ""
        prev = xref.getprevious()
        if prev is not None:
            prev.tail = (prev.tail or "") + tail
        else:
            par.text = (par.text or "") + tail
        par.remove(xref)
    return tuple(_prose_words_xml(t))


def _src_heading_n(flat_tex: str, heading_commands: list | None = None) -> int:
    from src.texutil import HEADING_COMMANDS, drop_dead_code, split_document
    text = drop_dead_code(printed_flat(flat_tex or ""))
    if not heading_commands:
        n = 0
        for name in HEADING_COMMANDS:
            n += len(re.findall(rf"\\{name}\*?\s*(?:\[[^\]]*\])?\s*\{{", text))
        return n
    from src.headings import find_heading_calls, heading_rows, skip_spans_for_text  # noqa: PLC0415
    body = split_document(text)[1] if "\\begin{document}" in text else text
    dummy = text if "\\begin{document}" in text else ("\\begin{document}\n" + text + "\n\\end{document}")
    digest = {"heading_commands": heading_commands}
    specs = heading_rows(dummy, digest)
    rows = find_heading_calls(body, specs, skip_spans=skip_spans_for_text(body, digest))
    return sum(1 for r in rows if "command" in r)


def body_again_titles(flat_tex: str) -> set[str]:
    r"""Title words (`" ".join(_title_words_tex(title))`) of the headings that stand in the source only AFTER the
    `\end{appendices}` of a closed `\begin{appendices}`: the appendix region ended there, so what follows is body text
    again (the walker keeps those sections in the body, texutil.appendices_end). Empty for a paper with a plain
    `\appendix` (no end) or no closed environment."""
    from src.texutil import HEADING_COMMANDS, appendices_end, drop_dead_code, read_arg  # noqa: PLC0415
    text = drop_dead_code(flat_tex or "")
    beg = re.search(r"\\begin\s*\{appendices\}", text)
    end = appendices_end(text, beg.start()) if beg else None
    if end is None:
        return set()
    before: set[str] = set()
    after: set[str] = set()
    for m in re.finditer(r"\\(?:" + "|".join(re.escape(n) for n in HEADING_COMMANDS) + r")\*?(?![A-Za-z@])", text):
        _opt, i = read_arg(text, m.end(), optional=True)
        arg, _ = read_arg(text, i)
        words = " ".join(_title_words_tex(arg or ""))
        if words:
            (after if m.start() > end else before).add(words)
    return after - before


def _expected_headings(structure: dict, body_again: set[str] | frozenset[str] = frozenset()) -> tuple[list[dict], int]:
    """Walker-simulated expected list: stream, kind, depth, words. Untitled counted separately. `body_again`
    (body_again_titles): a top-level section whose title stands only after `\\end{appendices}` is a body section again."""
    out: list[dict] = []
    untitled = 0
    stack: list[tuple[int, str, str]] = []
    seen_app = False
    for h in structure.get("headings") or []:
        role0 = h.get("role") or "section"
        if role0 == "drop":
            continue
        try:
            level = min(int(h.get("level") or 1), 5)
        except (TypeError, ValueError):
            level = 1
        while stack and stack[-1][0] >= level:
            stack.pop()
        role = role0
        if stack and role in ("ack", "appendix") and stack[-1][1] == "section":
            role = "section"
        if stack and stack[-1][1] in ("ack", "appendix"):
            role = stack[-1][1]
        if role == "appendix":
            seen_app = True
        top = not stack
        if top and seen_app and role == "section" and body_again and \
                " ".join(_title_words_tex(h.get("title_latex") or h.get("title") or "")) in body_again:
            seen_app = False   # \end{appendices} has passed: the body goes on
        if top:
            if role == "ack":
                stream, kind = "back-ack", "ack"
            elif role == "appendix":
                stream, kind = "back-app", "app"
            elif seen_app:
                stream, kind = "back-sec", "sec"
            else:
                stream, kind = "body", "sec"
        else:
            stream, kind = stack[0][2], "sec"
        words = _title_words_tex(h.get("title_latex") or h.get("title") or "")
        depth = len(stack) + 1
        empty = not words
        if empty and not (kind == "ack" and top):
            untitled += 1
            stack.append((level, role, stream))
            continue
        out.append({
            "id": h.get("id"),
            "words": words,
            "stream": stream,
            "kind": kind,
            "depth": depth,
            "title": h.get("title") or "",
            "empty": empty,
        })
        stack.append((level, role, stream))
    return out, untitled


def _xml_headings(root) -> tuple[list[dict], int]:
    out: list[dict] = []
    untitled = 0

    def walk(el, depth: int, stream: str | None) -> None:
        nonlocal untitled
        for ch in el:
            if not isinstance(getattr(ch, "tag", None), str):
                continue
            n = _local(ch.tag)
            if n in ("sec", "app", "ack"):
                st = stream
                if depth == 0:
                    if n == "ack":
                        st = "back-ack"
                    elif n == "app":
                        st = "back-app"
                    else:
                        par = ch.getparent()
                        pn = _local(par.tag) if par is not None else ""
                        st = "body" if pn == "body" else ("back-app" if pn == "app-group" else "back-sec")
                title = ch.find("{*}title")
                if n == "ack" and depth == 0 and title is None and ch.get("specific-use") == "environment":
                    continue   # the walker's block of a heading-less acknowledgements environment: no heading to compare
                words = _title_words_xml(title) if title is not None else ()
                kind = n if depth == 0 else "sec"
                empty = not words
                if empty and not (n == "ack" and depth == 0):
                    untitled += 1
                    walk(ch, depth + 1, st)
                    continue
                out.append({
                    "words": words, "stream": st, "kind": kind,
                    "depth": depth + 1, "n": n, "empty_ack": empty and n == "ack",
                    "title": " ".join(words),
                })
                walk(ch, depth + 1, st)
            else:
                walk(ch, depth, stream)

    walk(root, 0, None)
    return out, untitled


def _pair_headings(expected: list[dict], xml: list[dict]) -> None:
    for i, x in enumerate(xml):
        x["pos"] = i
        x["pair"] = None
    for e in expected:
        e["pair"] = None
        e["strict"] = False

    def same(e, x) -> bool:
        if e["words"] and e["words"] == x["words"]:
            return True
        if e["kind"] == "ack" and x.get("n") == "ack" and not e["words"] and not x["words"]:
            return True
        return False

    def cand(e, strict: bool):
        for x in xml:
            if x["pair"] is not None:
                continue
            if not same(e, x):
                continue
            if strict and not (x["stream"] == e["stream"] and x["kind"] == e["kind"] and x["depth"] == e["depth"]):
                continue
            return x
        return None

    for strict in (True, False):
        for e in expected:
            if e["pair"] is not None:
                continue
            x = cand(e, strict)
            if x is not None:
                e["pair"] = x
                x["pair"] = e
                e["strict"] = strict


def check_sec_membership(flat_tex: str, root, *, structure=None, shadow: bool = False,
                        heading_commands: list | None = None) -> dict:
    """CHK-11: section titles of sec/app/ack against 04_structure/structure.json (titles only)."""
    empty = {
        "missing": [], "extra": [], "misplaced": [], "order": [],
        "missing_n": 0, "extra_n": 0, "misplaced_n": 0, "order_n": 0,
        "expected_n": 0, "xml_n": 0, "untitled": 0, "dropped_n": 0, "dropped": [],
        "src_heading_n": 0, "shadow": shadow,
    }
    if structure is None:
        detail = "CHK-11 sec_membership NOT CHECKED: no readable 04_structure/structure.json"
        if shadow:
            return {"check": "sec_membership", "ok": True, "detail": "shadow: " + detail,
                    "data": {**empty, "level": "info"}}
        return {"check": "sec_membership", "ok": False, "detail": detail,
                "data": {**empty, "level": "error"}}
    if root is None:
        return {"check": "sec_membership", "ok": True, "detail": "CHK-11 sec_membership: no root",
                "data": {**empty, "level": "info"}}

    dropped = [h.get("title") or h.get("id") or "" for h in (structure.get("headings") or [])
               if h.get("role") == "drop"]
    expected, untitled_e = _expected_headings(structure, body_again_titles(flat_tex))
    xml, untitled_x = _xml_headings(root)
    untitled = untitled_e + untitled_x
    _pair_headings(expected, xml)

    missing = [e["title"] or " ".join(e["words"]) for e in expected if e["pair"] is None]
    extra = [x.get("title") or " ".join(x["words"] or ()) for x in xml if x["pair"] is None]
    misplaced = [e["title"] or " ".join(e["words"]) for e in expected
                 if e["pair"] is not None and not e["strict"]]
    order = []
    for st in ("body", "back-ack", "back-app", "back-sec"):
        ps = [(e["title"] or " ".join(e["words"]), e["pair"]["pos"])
              for e in expected if e["pair"] is not None and e["strict"] and e["stream"] == st]
        for (ta, a), (tb, b) in zip(ps, ps[1:]):
            if b < a:
                order.append({"stream": st, "a": ta, "b": tb})

    src_n = _src_heading_n(flat_tex, heading_commands=heading_commands)
    findings = bool(missing or extra or misplaced or order)
    ok = not findings
    level = "info" if (ok or shadow) else "error"
    if shadow:
        ok = True
    data = {
        "level": level,
        "missing": missing[:12], "missing_n": len(missing),
        "extra": extra[:12], "extra_n": len(extra),
        "misplaced": misplaced[:12], "misplaced_n": len(misplaced),
        "order": order[:12], "order_n": len(order),
        "expected_n": len(expected), "xml_n": len(xml),
        "untitled": untitled, "dropped_n": len(dropped), "dropped": dropped[:12],
        "src_heading_n": src_n, "shadow": shadow,
    }
    detail = (
        f"CHK-11 sec_membership: expected={len(expected)} xml={len(xml)} "
        f"missing={len(missing)} extra={len(extra)} misplaced={len(misplaced)} "
        f"order={len(order)} dropped={len(dropped)} untitled={untitled}"
    )
    if src_n != len(expected) + len(dropped):
        detail += f" src_heading_n={src_n}"
    if shadow and findings:
        detail = "shadow: " + detail
    return {"check": "sec_membership", "ok": ok, "detail": detail, "data": data}


def check_funding_ack(root, flat_tex: str = "", *, shadow: bool = False) -> dict:
    """CHK-14: funding-statement empty or contiguous subsequence of ack (detail line).

    Severity is covered by CHK-01 (plan); this check documents the rule. Invented
    funding (words neither in ack nor in source/flat_tex) is still an error signal.
    """
    notes = []
    problems = []
    if root is None:
        return {"check": "funding_ack", "ok": True, "detail": "no root", "data": {"level": "info"}}
    ack_words = []
    for ack in root.xpath("//*[local-name()='ack']"):
        ack_words.extend(word_list(" ".join(ack.itertext())))
    src_words = word_list(flat_tex) if flat_tex else []
    for fs in root.xpath("//*[local-name()='funding-statement']"):
        fw = word_list(" ".join(fs.itertext()))
        if not fw:
            notes.append("empty funding-statement")
            continue
        # contiguous subsequence of ack?
        n, m = len(fw), len(ack_words)
        ok_sub = False
        if ack_words and n <= m:
            for i in range(m - n + 1):
                if ack_words[i:i + n] == fw:
                    ok_sub = True
                    break
        if ok_sub:
            notes.append("funding-statement contiguous subsequence of ack (funding-from-ack)")
            continue
        from collections import Counter as _C
        if ack_words:
            extra = _C(fw) - _C(ack_words)
            if extra and src_words:  # a front funding command (\\fundingnote) is not in <ack> but is in the source
                extra = extra - _C(src_words)
            if extra:
                problems.append({"funding_extra": dict(extra.most_common(20))})
            else:
                notes.append("funding words ⊆ ack but not contiguous")
            continue
        # No <ack>: allow if funding words come from source (front thanks / grant macros)
        if src_words:
            extra = _C(fw) - _C(src_words)
            if extra:
                problems.append({"funding_extra": dict(extra.most_common(20)), "why": "not in source"})
            else:
                notes.append("funding-statement ⊆ source (no ack; front/source funding)")
        else:
            # no ack and no source to check — detail only (CHK-01 owns invention)
            notes.append("funding-statement present; no ack and no source stream to compare")
    ok = not problems
    if shadow:
        ok = True
    return {
        "check": "funding_ack",
        "ok": ok,
        "detail": f"CHK-14 funding_ack problems={len(problems)} notes={notes[:2]}",
        "data": {
            "level": "info" if shadow else ("error" if problems else "info"),
            "problems": problems,
            "notes": notes,
            "shadow": shadow,
        },
    }


def build_integrity_report(
    pid: str,
    root,
    flat_tex: str,
    fidelity_checks: list[dict],
    *,
    xml_sha256: str = "",
    shadow: bool = False,
    excused: list[dict] | None = None,
) -> dict:
    """CHK-15: full integrity_report.json artifact. Every summary field is read from the check that
    holds it (REVIEW 2.15: none is a constant)."""
    by_name = {c.get("check"): c for c in fidelity_checks}
    we = by_name.get("words_extras") or {}
    wed = we.get("data") or {}
    order = by_name.get("order") or {}
    od = order.get("data") or {}
    fu = by_name.get("float_units") or {}
    fud = fu.get("data") or {}
    mn = by_name.get("mathml_numbers") or {}
    mnd = mn.get("data") or {}
    fn = by_name.get("footnotes") or {}
    fnd = fn.get("data") or {}
    authors = by_name.get("authors") or {}
    leaks = by_name.get("tex_leaks") or {}
    enumx = by_name.get("enumerator_xrefs") or {}
    place = by_name.get("placement") or {}
    uni = by_name.get("unicode") or {}
    fund = by_name.get("funding_ack") or {}

    def _sev_list(level: str) -> list:
        out = []
        for c in fidelity_checks:
            data = c.get("data") or {}
            lv = data.get("level") or ("error" if not c.get("ok") else "info")
            if lv == level and (not c.get("ok") or level == "warn"):
                out.append(c.get("check"))
        return out

    summary = {
        "missing_words": sum((by_name.get("words") or {}).get("data", {}).get("missing", {}).values())
            if isinstance((by_name.get("words") or {}).get("data", {}).get("missing"), dict) else 0,
        "extra_words": wed.get("extras_total", 0),
        "extra_by_zone": wed.get("zones") or {},
        "order_deletions": od.get("order_deletions", 0),
        "order_by_segment": od.get("order_by_segment") or {},
        "float_units_failed": fud.get("float_units_failed") or [],
        "table_cells_failed": fud.get("table_cells_failed") or [],
        "refs_failed": list(((by_name.get("references") or {}).get("data") or {}).get("mismatched") or []),
        "ref_field_problems": ((by_name.get("references") or {}).get("data") or {}).get("field_problems") or {},
        "mathml_failed": mnd.get("mathml_failed") or [],
        "footnotes": {"missing": (fnd.get("missing") or []), "extra": (fnd.get("extra") or [])},
        "authors": authors.get("data") or {},
        "leaks": (leaks.get("data") or {}).get("problems") or [],
        "unicode_failed": (uni.get("data") or {}).get("lost") or [],
        "enumerator_xrefs": (enumx.get("data") or {}).get("bad") or [],
        "placement": (place.get("data") or {}).get("problems") or [],
        "funding_ack": fund.get("data") or {},
        "excuses": list(excused or []),
        "formula_mathml_failed": ((by_name.get("formula_mathml") or {}).get("data") or {}).get("problems") or [],
        "disp_labels_failed": ((by_name.get("disp_labels") or {}).get("data") or {}).get("problems") or [],
        "xref_targets_lost": ((by_name.get("xref_targets") or {}).get("data") or {}).get("lost") or {},
        "front_order_failed": ((by_name.get("front_order") or {}).get("data") or {}).get("problems") or [],
        "urls_failed": ((by_name.get("urls") or {}).get("data") or {}).get("problems") or [],
        "graphics_failed": ((by_name.get("graphics") or {}).get("data") or {}).get("problems") or [],
        "severity": {
            "error": [c["check"] for c in fidelity_checks if not c.get("ok")
                      and ((c.get("data") or {}).get("level") in (None, "error"))],
            "warn": [c["check"] for c in fidelity_checks
                     if (c.get("data") or {}).get("level") == "warn"],
        },
    }
    checks_out = []
    id_map = {
        "words_extras": ("CHK-01", "words_extras"),
        "order": ("CHK-02", "order"),
        "unused_excuses": ("CHK-03", "unused_excuses"),
        "float_units": ("CHK-04", "float_units"),
        "authors": ("CHK-06", "authors"),
        "mathml_numbers": ("CHK-07", "mathml_numbers"),
        "footnotes": ("CHK-08", "footnotes"),
        "tex_leaks": ("CHK-09", "tex_leaks"),
        "enumerator_xrefs": ("CHK-10", "enumerator_xrefs"),
        "placement": ("CHK-11", "placement"),
        "sec_membership": ("CHK-11", "sec_membership"),
        "funding_ack": ("CHK-14", "funding_ack"),
    }
    for cname, (cid, name) in id_map.items():
        c = by_name.get(cname)
        if not c:
            continue
        data = c.get("data") or {}
        sev = data.get("level") or ("error" if not c.get("ok") else "info")
        checks_out.append({
            "id": cid,
            "name": name,
            "severity": sev,
            "ok": c.get("ok"),
            "detail": c.get("detail"),
            "data": data,
        })
    return {
        "paper_id": pid,
        "xml_sha256": xml_sha256,
        "summary": summary,
        "checks": checks_out,
        "shadow": shadow,
    }


def integrity_status_fields(integrity_report: dict) -> dict:
    """CHK-15: fields embedded in status.json."""
    summary = integrity_report.get("summary") or {}
    sev = summary.get("severity") or {}
    return {
        "errors": len(sev.get("error") or []),
        "warns": len(sev.get("warn") or []),
        "extras": summary.get("extra_words", 0),
        "order_deletions": summary.get("order_deletions", 0),
        "report": "13_fidelity/integrity_report.json",
    }
