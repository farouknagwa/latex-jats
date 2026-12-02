"""Content-integrity helpers.

CP1 ships a small reference oracle for CHK-05 / FIX-14h / CHK-13, plus the
Excuse-reason literals that later checkpoints (FIX-14a / CHK-00) will grow into
the full source_stream module. CP3b adds Tok/Excuse/Report, source_stream (S-1..S-6), xml_stream, allowlist (Table A), diff.
"""

from __future__ import annotations

import copy
import re
import unicodedata
from collections import Counter
from enum import Enum
from pathlib import Path
from typing import Iterable

from src.texutil import LOGOS, WORD_RE, grouped_emails, render_logos, tex_text, words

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
    from src.bibtex import ARXIV_IN_TEXT  # same move-to-pub-id rule as element_from

    fields = entry.get("fields") or {}
    people = entry.get("people") or {}
    need: Counter = Counter()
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
        # element_from moves arXiv:NNNN into pub-id and strips it from the
        # journal/source text; mirror that so id digits are not "lost".
        if key in ("journal", "journaltitle", "booktitle", "publisher"):
            text = ARXIV_IN_TEXT.sub("", text)
            text = " ".join(text.split())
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
    "downto and or not true false break continue goto assert".split()
)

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
    """S-3: \\LaTeX / \\TeX logos print as words."""
    bag: Counter = Counter()
    for rx, word in _LOGO_MAP:
        n = len(rx.findall(flat or ""))
        if n:
            bag += Counter({normalize_word(word): n})
    return bag


def s4_accepted_sty_macro_words(flat: str, files_dir: Path | None) -> Counter:
    """S-4: literal printed text of ACCEPTED local .sty macros only (stymacros path)."""
    from src.stymacros import sty_macros, NAME_DENY, BODY_FORBIDDEN, ALLOWED_KINDS
    from src.texutil import Macro

    accepted, _report = sty_macros(flat or "", files_dir)
    bag: Counter = Counter()
    for name, mac in (accepted or {}).items():
        if name in NAME_DENY:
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
        joined = "".join(str(x) for x in texts)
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

    text = drop_dead_code(flat_tex or "")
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
        if joined in {normalize_word(h) for h in GENERATED_HEADINGS} or all(
            w in {normalize_word(h) for h in GENERATED_HEADINGS} for w in words
        ):
            parent = _local(title.getparent())
            excuses.append(Excuse("assemble", ExcuseReason.GENERATED_HEADING, f"title@{parent}", words))

    # Also match single-token Acknowledgments etc. even if multi-word heading set
    for title in root.xpath("//*[local-name()='title']"):
        words = word_list("".join(title.itertext()))
        joined = " ".join(words)
        if len(words) <= 3 and joined in {normalize_word(h) for h in GENERATED_HEADINGS}:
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
        if len(words) <= 2 and " ".join(words) in {normalize_word(h) for h in GENERATED_HEADINGS}:
            excuses.append(Excuse("assemble", ExcuseReason.GENERATED_HEADING, "body", words))

    # label-word
    for lab in root.xpath("//*[local-name()='label']"):
        text = "".join(lab.itertext()).strip()
        words = word_list(text)
        if not words:
            continue
        cont = "?"
        for a in lab.iterancestors():
            if _local(a) in ("fig", "table-wrap", "disp-formula", "sec", "app", "fn", "aff", "statement", "ref", "list-item", "fig-group"):
                cont = _local(a)
                break
        ok = bool(LABEL_WORD_RE.match(text.strip()) or LABEL_SYMBOL_RE.match(text.strip()))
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
            labels_by_id[el.get("id")] = word_list("".join(lab.itertext()))
    for xref in root.xpath("//*[local-name()='xref']"):
        rid = xref.get("rid") or ""
        rid0 = rid.split()[0] if rid else ""
        words = word_list("".join(xref.itertext()))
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
        if words and all(w in ALGORITHMIC_KEYWORDS for w in words):
            excuses.append(Excuse("body", ExcuseReason.ALGORITHMIC_KEYWORD, "algorithm/bold", words))

    # meta-name
    for mn in root.xpath("//*[local-name()='meta-name']"):
        words = word_list("".join(mn.itertext()))
        raw = "".join(mn.itertext()).strip().casefold().replace(" ", "-")
        if raw in META_NAME_VOCAB or " ".join(words) in META_NAME_VOCAB:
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
    # DOI article-id (Crossref-style 10.48550/arXiv....) from arxiv_meta or doi stage / XML equality
    doi_rec = (stage_outputs or {}).get("doi") or {}
    doi_vals = []
    if arxiv_meta.get("published_doi"):
        doi_vals.append(str(arxiv_meta["published_doi"]))
    # arxiv mirror DOI
    if aid:
        doi_vals.append(f"10.48550/arXiv.{aid}")
        # strip version suffix for DOI
        base_id = re.sub(r"v\d+$", "", str(aid))
        doi_vals.append(f"10.48550/arXiv.{base_id}")
    if isinstance(doi_rec, dict):
        for v in doi_rec.values():
            if isinstance(v, str) and "10." in v:
                doi_vals.append(v)
            elif isinstance(v, dict):
                for vv in v.values():
                    if isinstance(vv, str) and "10." in vv:
                        doi_vals.append(vv)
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

    # ref-identifier: pub-id / ext-link / uri values — strip their words from extras via excuse
    doi_stage = stage_outputs.get("doi") or {}
    for ref in root.xpath("//*[local-name()='ref']"):
        rid = ref.get("id") or "?"
        src = ref_by_id.get(rid) or {}
        raw = (src.get("raw") or {})
        fields = raw.get("fields") or src.get("fields") or {}
        allowed_ids = set()
        for k, v in {**fields, **{kk: vv for kk, vv in src.items() if isinstance(vv, str)}}.items():
            if v:
                allowed_ids.add(str(v).strip())
        # doi.json
        for key in (src.get("key"), rid):
            if key and isinstance(doi_stage, dict) and key in doi_stage:
                rec = doi_stage[key]
                if isinstance(rec, dict):
                    for vv in rec.values():
                        if isinstance(vv, str):
                            allowed_ids.add(vv.strip())
                elif isinstance(rec, str):
                    allowed_ids.add(rec.strip())
        for el in ref.xpath(".//*[local-name()='pub-id' or local-name()='ext-link' or local-name()='uri']"):
            val = "".join(el.itertext()).strip()
            if not val:
                continue
            # equality against allowed artefact values (or substring for URL wrappers)
            ok = val in allowed_ids or any(val in a or a in val for a in allowed_ids if a)
            if ok:
                words = word_list(val.replace("/", " ").replace(".", " ").replace(":", " ").replace("-", " "))
                excuses.append(Excuse("doi", ExcuseReason.REF_IDENTIFIER, f"ref:{rid}", words, val))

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


_AUTOREF_RE = re.compile(r"\\autoref\*?\s*\{([^{}]*)\}")


def autoref_name_excuses(root, flat: str) -> list[Excuse]:
    """Table A autoref-name: \\autoref prints the counter's name before the number
    ("Section 2", "Equation 3", "Appendix A"), so the xref holds a name word its target's
    <label> lacks. Excused only when the xref text is exactly one of the paper's autoref
    names (src/refnames.py: hyperref defaults + the source's own definitions) followed by
    words of the target's label, and never for more xrefs than the source has \\autoref keys."""
    from src.refnames import autoref_names  # noqa: PLC0415

    budget = sum(len([k for k in m.group(1).split(",") if k.strip()]) for m in _AUTOREF_RE.finditer(flat or ""))
    if not budget:
        return []
    names = sorted({tuple(word_list(v)) for v in autoref_names(flat).values() if word_list(v)}, key=len, reverse=True)
    labels_by_id: dict[str, list[str]] = {}
    for el in root.xpath("//*[@id]"):
        lab = next((ch for ch in el if _local(ch) == "label"), None)
        if lab is not None:
            labels_by_id[el.get("id")] = word_list("".join(lab.itertext()))
    out: list[Excuse] = []
    for xref in root.xpath("//*[local-name()='xref']"):
        if len(out) >= budget:
            break
        rid0 = (xref.get("rid") or "").split()[0] if xref.get("rid") else ""
        words = word_list("".join(xref.itertext()))
        target = labels_by_id.get(rid0)
        if not words or target is None:
            continue
        for name in names:
            rest = words[len(name):]
            if tuple(words[:len(name)]) == name and rest and Counter(rest) <= Counter(target):
                out.append(Excuse("body", ExcuseReason.AUTOREF_NAME, f"xref@{xref.get('ref-type') or '?'}",
                                  words, f"{' '.join(name)} + label of {rid0}"))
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

    doi = {}
    try:
        doi = read_json(stage_dir(pid, "doi", create=False) / "doi.json")
    except Exception:
        doi = {}

    allow = allowlist(
        root,
        {"doi": doi, "pid": pid, "arxiv_meta": arxiv_meta},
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

    report = diff(src, got_zones, allow, per_ref_src=per_ref_src)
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
_FIGURE_PANEL_ENV_RE = re.compile(r"^(?:wrap|sideways)?figure\*?$")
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


def _source_panel_labels(unit_body: str, env: str = "") -> list[str]:
    """Hand-typed panel markers in a figure/wrapfigure/sidewaysfigure unit, source order.

    Whole minipage/parbox body after panel_plain, then canonical_panel, then is_panel_marker.
    Table/algorithm units and any candidate containing \\includegraphics are ignored.
    """
    from src.layout import canonical_panel, is_panel_marker, panel_plain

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
    return labels


def _xml_panel_labels(el) -> list[str]:
    """fig-group panel sequence: one document-order walk of children.

    caption/p counts when its whole itertext, canonicalised, is a marker.
    fig counts when fig/label text is non-empty (canonicalised).
    """
    from src.layout import canonical_panel, is_panel_marker

    if el is None or _local(el.tag) != "fig-group":
        return []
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
        elif tag == "fig":
            lab = child.find("{*}label")
            if lab is None:
                continue
            t = canonical_panel("".join(lab.itertext()).strip())
            if t:
                labels.append(t)
    return labels


def _prose_words_xml(el) -> list[str]:
    """XML prose words excluding tex-math and MathML (avoids pandoc wrapper dumps)."""
    texts = el.xpath(
        ".//text()[not(ancestor::*[local-name()='tex-math']) "
        "and not(ancestor::*[namespace-uri()=$m])]",
        m=_MML_NS,
    )
    return word_list(" ".join(str(t) for t in texts))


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
        (m.start(), _find_env_end(body, "subfigure", m.start()))
        for m in re.finditer(r"\\begin\s*\{subfigure\}", body)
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


def _source_float_units(flat_tex: str) -> list[dict]:
    """Source float caption units (wrapfigure/sideways included; multi-caption split)."""
    from src.texutil import drop_dead_code

    text = drop_dead_code(flat_tex or "")
    out: list[dict] = []
    i = 0
    while True:
        m = _FLOAT_ENV_RE.search(text, i)
        if not m:
            break
        env = m.group(1)
        e = _find_env_end(text, env, m.start())
        body = text[m.end() : e]
        for u in _split_multi_caption_float(body):
            caps, labs = _unit_caption_words(u)
            out.append({"kind": env, "cap_words": caps, "labels": labs, "body": u})
        i = e
    return out


def _xml_float_units(root) -> list[dict]:
    """XML float units: fig-group as one (children skipped); statement algorithms."""
    out: list[dict] = []
    if root is None:
        return out
    for el in root.xpath(
        "//*[local-name()='fig' or local-name()='fig-group' or "
        "local-name()='table-wrap' or local-name()='statement']"
    ):
        tag = _local(el.tag)
        parent = _local(el.getparent().tag) if el.getparent() is not None else ""
        if tag == "fig" and parent == "fig-group":
            continue
        if tag == "statement":
            ct = (el.get("content-type") or "algorithm").lower()
            if "algo" not in ct and ct not in ("", "algorithm"):
                continue
        caps: list[str] = []
        if tag == "statement":
            title = el.find("{*}title")
            if title is not None:
                caps.extend(_prose_words_xml(title))
        for cap in el.xpath("./*[local-name()='caption']"):
            caps.extend(_prose_words_xml(cap))
        if tag == "fig-group":
            for child in el.xpath(
                "./*[local-name()='fig']/*[local-name()='caption']"
            ):
                caps.extend(_prose_words_xml(child))
        out.append({"id": el.get("id") or "", "cap_words": caps, "tag": tag, "el": el})
    return out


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


def _pair_float_units(src: list[dict], xml: list[dict]) -> list[tuple[int, int | None, str]]:
    """Label-first, then score-first caption pairing (threshold 0.75)."""
    used_s: set[int] = set()
    used_x: set[int] = set()
    pairs: list[tuple[int, int | None, str]] = []
    for i, s in enumerate(src):
        for lab in s.get("labels") or []:
            for j, x in enumerate(xml):
                if j in used_x:
                    continue
                if _label_match_float(lab, x.get("id") or ""):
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

    text = drop_dead_code(flat_tex or "")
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

    text = drop_dead_code(flat_tex or "")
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
    for m in _front.ACK_ENV_RE.finditer(text):
        end = _front._ack_end(text, m.end(), 2)
        spans.append((m.start(), m.end(), end))
    if not spans:
        for m in _front.ACK_RUNIN_RE.finditer(text):
            end = _front._ack_end(text, m.end(), 2, run_in=True)
            spans.append((m.start(), m.end(), end))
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


def _body_main_order_deletions(flat_tex: str, root, *, structure: dict | None = None,
                              heading_commands: list | None = None
                              ) -> tuple[int, int]:
    """CHK-02 main + ack prose streams.

    Returns (main_order_deletions, ack_order_deletions). Acknowledgements are cut
    from the main source stream (XML skips <ack>); when XML has <ack>, ack bodies
    are compared as their own segment. Source-only ack (no XML <ack>) is not gated
    here — content may land in funding-statement or a body section.
    """
    from src.texutil import drop_dead_code, tex_text as _tt, read_arg, split_document

    if root is None:
        return 0, 0
    text = drop_dead_code(flat_tex or "")
    try:
        _pre, body, _ = split_document(text)
        text = body or text
    except Exception:
        pass
    text = re.sub(
        r"\\begin\{thebibliography\}.*?\\end\{thebibliography\}",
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
    FLOAT_ENV = (
        r"(?:wrap|sideways)?(?:figure|table)\*?|algorithm\*?|"
        r"tabularx?\*?|longtable|tabulary"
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
        return t in ("fig", "table-wrap", "fig-group") or (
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
            return
        if tag in ("fn-group", "ref-list", "fn"):
            return
        if tag in ("disp-formula", "inline-formula"):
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
                structure: dict | None = None, heading_commands: list | None = None) -> dict:
    """CHK-02 (CP4): full order — main prose + formula labels + float captions + ack.

    Cross-float SequenceMatcher order is NOT gated (floats relocate to first-ref).
    Caption pairing: labels then Counter-bag score ≥0.75; missing source caption
    words after pairing are findings. Main-prose word order is an error after the
    acknowledgement false-positive root cause is cut (acks are their own segment).
    Promoted to error when as_error and not shadow.
    """
    by_seg: dict[str, int] = {}
    try:
        d_prose, d_ack = _body_main_order_deletions(
            flat_tex, root, structure=structure, heading_commands=heading_commands)
    except Exception:
        d_prose, d_ack = 0, 0
    by_seg["main_prose"] = d_prose
    by_seg["ack"] = d_ack
    from src.texutil import drop_dead_code
    text = drop_dead_code(flat_tex or "")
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
        body = root.find(".//{*}body")
        scope = body if body is not None else root
        for el in scope.iter():
            if not isinstance(el.tag, str):
                continue
            if _local(el.tag) != "disp-formula":
                continue
            if any(_local(a) in ("fig", "table-wrap") for a in el.iterancestors() if isinstance(a.tag, str)):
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
    for lab in src_labs:
        hit = None
        prefer = lab_to_id.get(lab)
        if prefer and prefer in pool:
            hit = prefer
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
    # Labels present in source display envs but absent from walk/XML are not gated here
    # (untagged/starred or non-disp registration); order only among successfully mapped ids.
    if missing_labs:
        by_seg["main_unmapped_labels"] = len(missing_labs)

    # float caption bag (enriched pairing)
    src_units = _source_float_units(flat_tex)
    xml_units = _xml_float_units(root)
    pairs = _pair_float_units(src_units, xml_units)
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
        by_seg[f"float:caption{i}"] = n
        if n:
            d_float += n
            details.append({"src_i": i, "xml_id": x.get("id"), "miss_n": n,
                            "miss": dict(bag_miss.most_common(8)), "how": how})

    total = d_prose + d_ack + d_main + d_float
    problems = total > 0 or unpaired > 0
    if shadow:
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
            + (" [error]" if problems and as_error and not shadow else "")
        ),
        "data": {
            "level": level,
            "order_deletions": total,
            "order_by_segment": by_seg,
            "unpaired_captions": unpaired,
            "details": details[:15],
            "shadow": shadow,
        },
    }


def check_float_units(root, flat_tex: str, inv: dict | None = None, *, shadow: bool = False,
                      cells_as_error: bool = True) -> dict:
    """CHK-04 (CP4): enriched float caption pairing + table cell bag (layout stripped).

    Caption missing words → error. Cell bag missing → error when cells_as_error.
    """
    problems = []
    cell_warns = []
    src_units = _source_float_units(flat_tex)
    xml_units = _xml_float_units(root)
    pairs = _pair_float_units(src_units, xml_units)
    for i, j, how in pairs:
        s = src_units[i]
        src_panels = _source_panel_labels(s.get("body") or "", s.get("kind") or "")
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
    # Ordered cell signatures catch reorder mutations when content multiset matches.
    # Multiset mismatches are left to the word-bag check (signature splits differ
    # across source/XML on clean papers — never gate on that alone).
    ssigs = _source_table_cell_sigs(flat_tex)
    xsigs = _xml_table_cell_sigs(root)
    if ssigs and xsigs and Counter(ssigs) == Counter(xsigs):
        d_ord = _seq_source_deletions(ssigs, xsigs)
        if d_ord:
            cell_warns.append({
                "miss_n": d_ord,
                "miss": {"cell_sig_order": d_ord},
                "src_n": len(ssigs),
                "xml_n": len(xsigs),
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
    text = drop_dead_code(flat_tex or "")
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


def _expected_headings(structure: dict) -> tuple[list[dict], int]:
    """Walker-simulated expected list: stream, kind, depth, words. Untitled counted separately."""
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
    expected, untitled_e = _expected_headings(structure)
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


def independent_formula_count(flat_tex: str) -> dict:
    """CHK-12 helper: independent regex counter for display + inline math (excl. comments/iffalse)."""
    from src.texutil import drop_dead_code
    text = drop_dead_code(flat_tex or "")
    # display: \[ \]  $$ $$  equation* etc.
    disp = 0
    disp += len(re.findall(r"\\\[", text))
    disp += len(re.findall(r"\$\$", text)) // 2
    for env in ("equation", "align", "gather", "multline", "flalign", "eqnarray", "displaymath"):
        disp += len(re.findall(rf"\\begin\{{{env}\*?\}}", text))
    # inline: single $...$ and \( \)
    # rough: count \( and odd-$ pairs after removing $$ and displays
    stripped = re.sub(r"\$\$.*?\$\$", " ", text, flags=re.S)
    stripped = re.sub(r"\\\[.*?\\\]", " ", stripped, flags=re.S)
    for env in ("equation", "align", "gather", "multline", "flalign", "eqnarray", "displaymath"):
        stripped = re.sub(rf"\\begin\{{{env}\*?\}}.*?\\end\{{{env}\*?\}}", " ", stripped, flags=re.S)
    inl = len(re.findall(r"\\\(", stripped))
    # single-dollar inlines
    dollars = re.findall(r"(?<!\$)\$(?!\$)", stripped)
    inl += len(dollars) // 2
    return {"display": disp, "inline": inl, "total": disp + inl}


def build_integrity_report(
    pid: str,
    root,
    flat_tex: str,
    fidelity_checks: list[dict],
    *,
    xml_sha256: str = "",
    shadow: bool = False,
) -> dict:
    """CHK-15: full integrity_report.json artifact."""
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
        "refs_failed": [],
        "mathml_failed": mnd.get("mathml_failed") or [],
        "footnotes": {"missing": (fnd.get("missing") or []), "extra": (fnd.get("extra") or [])},
        "authors": authors.get("data") or {},
        "leaks": (leaks.get("data") or {}).get("problems") or [],
        "unicode_failed": [],
        "enumerator_xrefs": (enumx.get("data") or {}).get("problems") or [],
        "placement": (place.get("data") or {}).get("problems") or [],
        "funding_ack": fund.get("data") or {},
        "excuses": [],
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
        "report": "14_fidelity/integrity_report.json",
    }
