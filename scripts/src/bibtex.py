"""Read structured bibliographies: BibTeX .bib files and biblatex .bbl files.

When an archive has no printed bibliography (`thebibliography` / a BibTeX .bbl),
the entries are already structured data, so no model is needed: each entry
becomes a JATS <element-citation> from its fields.
"""

from __future__ import annotations

import re
import unicodedata

from src.texutil import ACCENTS, match_brace

# Prefixed arXiv ids in running text ("arXiv:1308.4214", "arxiv.org/abs/1308.4214").
# Old-style ids (hep-th/9901001) match only after an arXiv: / abs/ prefix, never bare.
ARXIV_IN_TEXT = re.compile(
    r"(?i)(arXiv:\s*|arxiv\.org/abs/)((?:\d{4}\.\d{4,5}|[a-z\-]+(?:\.[A-Z]{2})?/\d{7})(?:v\d+)?)"
)
DOI_IN_TEXT = re.compile(r"(?i)(doi:\s*)(10\.\d{4,9}/\S+?)(?=[\s,;]|\.?$)")

TYPE_MAP = {
    "article": "journal", "inproceedings": "confproc", "conference": "confproc", "proceedings": "confproc",
    "book": "book", "mvbook": "book", "inbook": "chapter", "incollection": "chapter", "bookinbook": "chapter",
    "phdthesis": "thesis", "mastersthesis": "thesis", "thesis": "thesis", "techreport": "report",
    "report": "report", "online": "webpage", "www": "webpage", "patent": "patent", "dataset": "data",
    "software": "software", "manual": "standard", "standard": "standard",
}



BIBLATEX_PUNCT = {
    "bibrangedash": "–", "bibdatedash": "–", "bibnamedash": "–",
    "bibnamedelima": " ", "bibnamedelimb": " ", "bibnamedelimc": " ",
    "bibnamedelimd": " ", "bibnamedelimi": " ",
    "bibinitdelim": " ", "bibinitperiod": ".", "bibinithyphendelim": ".-",
    "bibrangessep": ", ",
    "textendash": "–", "textemdash": "—",
    "space": " ", "nobreakspace": " ", "addspace": " ",
}

def latex_to_text(value: str) -> str:
    """Field LaTeX -> plain text; inline math is kept as $...$ text."""
    s = value
    # accents: brace form and space form (Fran{\c c}ois); ring/dot-below/bar-below included
    s = re.sub(r"\\([`'^\"~=.])\s*\{?\\?([A-Za-z])\}?",
               lambda m: unicodedata.normalize("NFC", m.group(2) + ACCENTS.get(m.group(1), "")), s)
    s = re.sub(r"\\([uvHckrdb])(?:\s*\{([A-Za-z])\}|\s+([A-Za-z]))",
               lambda m: unicodedata.normalize("NFC", (m.group(2) or m.group(3)) + ACCENTS.get(m.group(1), "")), s)
    for a, b in (("\\&", "&"), ("\\%", "%"), ("\\_", "_"), ("\\#", "#"), ("\\$", "$"), ("~", " "), ("---", "—"),
                 ("--", "–"), ("``", "“"), ("''", "”")):
        s = s.replace(a, b)
    # letter commands only as whole control words: \i is ı, but \it is a font switch
    words = {"ss": "ß", "o": "ø", "O": "Ø", "aa": "å", "AA": "Å", "l": "ł", "L": "Ł", "i": "ı", "j": "ȷ",
             "ae": "æ", "AE": "Æ", "oe": "œ", "OE": "Œ", "LaTeX": "LaTeX", "TeX": "TeX", "BibTeX": "BibTeX"}
    glyph = r"ss|o|O|aa|AA|l|L|i|j|ae|AE|oe|OE"  # TeX eats the space after a control word: \oe uvre = œuvre
    s = re.sub(rf"\\({glyph})(?![A-Za-z])(?:\s*\{{\}}|[ \t]+(?=[A-Za-z]))?", lambda m: words[m.group(1)], s)
    s = re.sub(r"\\(LaTeX|TeX|BibTeX)(?![A-Za-z])(\s*\{\})?", lambda m: words[m.group(1)], s)
    # N-02: \cite/\citep/... inside a field -> [[ref:KEY]] markers (nocite prints nothing)
    s = re.sub(r"\\nocite\*?(\[[^\]]*\])*\{[^}]*\}", "", s)
    def _cite_to_ref(m: re.Match) -> str:
        keys = [k.strip() for k in m.group(1).split(",") if k.strip()]
        return ", ".join(f"[[ref:{k}]]" for k in keys)
    s = re.sub(r"\\cite[a-zA-Z]*\*?(?:\[[^\]]*\])*\{([^}]*)\}", _cite_to_ref, s)
    # FIX-01 / N-01: biblatex punctuation macros before the generic strip
    s = re.sub(
        r"\\(" + "|".join(sorted(BIBLATEX_PUNCT, key=len, reverse=True)) + r")(?![A-Za-z])\s*(?:\{\})?",
        lambda m: BIBLATEX_PUNCT[m.group(1)],
        s,
    )
    # babel: \foreignlanguage{lang}{text} prints only text; \selectlanguage{lang} prints nothing (a language name must not leak into the title)
    s = re.sub(r"\\foreignlanguage\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}\s*\{", "{", s)
    s = re.sub(r"\\selectlanguage\s*\{[^{}]*\}", "", s)
    s = re.sub(r"\\(emph|textit|textbf|textsc|textrm|textsf|texttt|mathrm|url|mbox|text)\s*\{", "{", s)
    # N-13: strip unknown control words outside $...$ only; unknown macros become a space
    # when both neighbours are word characters (never fuse tokens).
    def _strip_unknown_cmds(chunk: str) -> str:
        def repl(m: re.Match) -> str:
            i, j = m.start(), m.end()
            before = chunk[i - 1] if i else ""
            after = chunk[j] if j < len(chunk) else ""
            if before.isalnum() and after.isalnum():
                return " "
            return ""
        return re.sub(r"\\[A-Za-z]+\s*", repl, chunk)

    if "$" not in s:
        s = _strip_unknown_cmds(s)
    else:
        parts, pos, n = [], 0, len(s)
        while pos < n:
            if s[pos] == "$":
                end = s.find("$", pos + 1)
                if end < 0:
                    parts.append(_strip_unknown_cmds(s[pos:]))
                    pos = n
                    break
                parts.append(s[pos:end + 1])  # keep $...$ intact
                pos = end + 1
            else:
                nxt = s.find("$", pos)
                chunk = s[pos:] if nxt < 0 else s[pos:nxt]
                parts.append(_strip_unknown_cmds(chunk))
                pos = n if nxt < 0 else nxt
        s = "".join(parts)
    s = s.replace("{", "").replace("}", "")
    return " ".join(s.split())



# ----------------------------------------------------------------------------- .bib

def parse_bib(text: str) -> dict[str, dict]:
    entries: dict[str, dict] = {}
    strings: dict[str, str] = {}
    for m in re.finditer(r"@(\w+)\s*([{(])", text):
        kind = m.group(1).lower()
        open_ch = m.group(2)
        start = m.end() - 1
        end = match_brace(text, start, open_ch, "}" if open_ch == "{" else ")")
        if end < 0:
            continue
        body = text[start + 1:end]
        if kind == "comment" or kind == "preamble":
            continue
        if kind == "string":
            for k, v in _fields(body, strings).items():
                strings[k] = v
            continue
        key, _, rest = body.partition(",")
        fields = _fields(rest, strings)
        entries[key.strip()] = {"type": kind, "fields": fields}
    return entries


def _fields(body: str, strings: dict) -> dict[str, str]:
    out = {}
    i = 0
    n = len(body)
    while i < n:
        m = re.compile(r"\s*([A-Za-z][\w\-:.]*)\s*=\s*").match(body, i)
        if not m:
            i += 1
            continue
        name = m.group(1).lower()
        i = m.end()
        parts = []
        while i < n:
            ch = body[i]
            if ch == "{":
                end = match_brace(body, i)
                parts.append(body[i + 1:end])
                i = end + 1
            elif ch == '"':
                j = i + 1
                depth = 0
                while j < n and not (body[j] == '"' and depth == 0):
                    depth += body[j] == "{"
                    depth -= body[j] == "}"
                    j += 1
                parts.append(body[i + 1:j])
                i = j + 1
            else:
                m2 = re.compile(r"[\w\-:.]+").match(body, i)
                if m2:
                    token = m2.group(0)
                    parts.append(strings.get(token.lower(), token))
                    i = m2.end()
                else:
                    i += 1
            k = i
            while k < n and body[k] in " \t\n":
                k += 1
            if k < n and body[k] == "#":
                i = k + 1
                while i < n and body[i] in " \t\n":
                    i += 1
                continue
            break
        out[name] = "".join(parts)
        while i < n and body[i] in " \t\n,":
            i += 1
    return out


def _split_and(value: str) -> list[str]:
    """A BibTeX name list split on "and" at brace depth 0 ({Barnes and Noble} is one name)."""
    parts, depth, start = [], 0, 0
    for m in re.finditer(r"[{}]|\s+and\s+", value):
        tok = m.group(0)
        if tok == "{":
            depth += 1
        elif tok == "}":
            depth = max(0, depth - 1)
        elif depth == 0:
            parts.append(value[start:m.start()])
            start = m.end()
    parts.append(value[start:])
    return parts


def split_names(value: str) -> tuple[list[dict], bool]:
    """BibTeX names (raw field LaTeX). A name in one brace group ({ATLAS Collaboration},
    {{Barnes and Noble}}) is a group author (review 5.5: it was split into a person)."""
    names = []
    etal = False
    for part in _split_and(value.strip()):
        part = part.strip()
        if not part:
            continue
        if part.lower() == "others":
            etal = True
            continue
        if part.startswith("{") and part.endswith("}") and match_brace(part, 0) == len(part) - 1:
            names.append({"collab": latex_to_text(part)})
            continue
        # accents first, so "Fran{\c c}ois Dupont" splits into two words, not three
        part = latex_to_text(part)
        if "," in part:
            bits = [b.strip() for b in part.split(",")]
            family, given = bits[0], bits[-1] if len(bits) > 1 else ""
            suffix = bits[1] if len(bits) == 3 else ""
        else:
            words = part.split()
            # lowercase particles (van, de) belong to the family name
            idx = len(words) - 1
            while idx > 0 and words[idx - 1][:1].islower():
                idx -= 1
            family, given, suffix = " ".join(words[idx:]), " ".join(words[:idx]), ""
        names.append({"surname": latex_to_text(family), "given": latex_to_text(given), "suffix": latex_to_text(suffix)})
    return names, etal


# ------------------------------------------------------------------ biblatex .bbl

def parse_biblatex_bbl(text: str) -> list[tuple[str, dict]]:
    """Entries in the order the .bbl lists them (the order the style prints)."""
    out = []
    for m in re.finditer(r"\\entry\{([^}]*)\}\{([^}]*)\}\{[^}]*\}(.*?)\\endentry", text, re.S):
        key, kind, body = m.group(1), m.group(2).lower(), m.group(3)
        fields: dict[str, str] = {}
        for f in re.finditer(r"\\field\{([^}]*)\}\{", body):
            end = match_brace(body, f.end() - 1)
            fields[f.group(1).lower()] = body[f.end():end]
        for f in re.finditer(r"\\verb\{([^}]*)\}\s*\\verb\s?(.*?)\s*\\endverb", body, re.S):
            fields[f.group(1).lower()] = f.group(2).strip()
        for f in re.finditer(r"\\list\{([^}]*)\}\{\d+\}\{", body):
            end = match_brace(body, f.end() - 1)
            items = re.findall(r"\{\{?(.*?)\}?\}", body[f.end():end])
            fields[f.group(1).lower()] = " and ".join(items)
        people = {}
        for f in re.finditer(r"\\name\{([^}]*)\}\{\d+\}\{[^}]*\}\{", body):
            end = match_brace(body, f.end() - 1)
            block = body[f.end():end]
            names = []
            starts = [x.start() for x in re.finditer(r"family=\{", block)]
            for k, st in enumerate(starts):
                seg = block[st:starts[k + 1] if k + 1 < len(starts) else len(block)]
                fam = re.match(r"family=\{((?:[^{}]|\{[^{}]*\})*)\}", seg)
                giv = re.search(r"(?<![a-z])given=\{([^}]*)\}", seg)
                family = fam.group(1) if fam else ""
                # biber keeps a braced group author as one family part with no given name
                # ({{ATLAS Collaboration}}): a group, not a person called "ATLAS Collaboration"
                if not giv and (family.startswith("{") or re.search(r"\s", latex_to_text(family))):
                    names.append({"collab": latex_to_text(family)})
                    continue
                names.append({"surname": latex_to_text(family), "given": latex_to_text(giv.group(1) if giv else ""), "suffix": ""})
            people[f.group(1).lower()] = names
        out.append((key, {"type": kind, "fields": fields, "people": people}))
    return out


def arxiv_eprint(fields: dict) -> str:
    """The arXiv id an entry gives in `eprint` (eprinttype / archiveprefix arxiv), else ''."""
    eprint_type = (fields.get("eprinttype") or fields.get("archiveprefix") or "").lower()
    return (fields.get("eprint") or "").strip() if eprint_type == "arxiv" else ""


def split_arxiv_id(text: str) -> tuple[str, str]:
    """(id, text without it) for the first arXiv:ID / arxiv.org/abs/ID in `text`; ('', text) if none.
    The one rule for moving a printed arXiv id into pub-id (element_from; integrity mirrors it)."""
    m = ARXIV_IN_TEXT.search(text or "")
    if not m:
        return "", text
    return m.group(2), re.sub(r"\s+", " ", (text[:m.start()] + text[m.end():]).strip()).strip()


def arxiv_moved_from(fields: dict, source: str, comment: str) -> str:
    """Which of element_from's `source` / `comment` loses a printed arXiv id ('' = none): only with
    no arXiv `eprint`, and only the first of source, comment that prints one."""
    if arxiv_eprint(fields):
        return ""
    for key, text in (("source", source), ("comment", comment)):
        if split_arxiv_id(text)[0]:
            return key
    return ""


def element_from(key: str, entry: dict) -> dict:
    """Our neutral record for assemble.py's <element-citation>."""
    f = entry["fields"]
    people = entry.get("people") or {}
    # split_names reads the raw field: its braces mark group authors; it converts each name itself
    authors, etal = (people.get("author"), False) if people.get("author") is not None else split_names(f.get("author", ""))
    editors, _ = (people.get("editor"), False) if people.get("editor") is not None else split_names(f.get("editor", ""))
    kind = entry["type"]
    ptype = TYPE_MAP.get(kind, "other")
    eprint_type = (f.get("eprinttype") or f.get("archiveprefix") or "").lower()
    if eprint_type == "arxiv" and ptype in ("other", "journal") and not (f.get("journal") or f.get("journaltitle")):
        ptype = "preprint"
    year = f.get("year") or (f.get("date") or "")[:4]
    pages = latex_to_text(f.get("pages", "")).replace("–", "-")
    fpage, _, lpage = pages.partition("-")
    rec = {
        "publication_type": ptype,
        "authors": authors, "etal": etal, "editors": editors,
        "article-title": "" if ptype == "book" else latex_to_text(f.get("title", "")),
        "source": latex_to_text(f.get("title", "")) if ptype == "book" else latex_to_text(
            f.get("journal") or f.get("journaltitle") or f.get("booktitle") or ""),
        "year": latex_to_text(year), "volume": latex_to_text(f.get("volume", "")), "issue": latex_to_text(f.get("number", "") or f.get("issue", "")),
        "fpage": fpage.strip(), "lpage": lpage.strip("- "), "publisher-name": latex_to_text(f.get("publisher", "") or f.get("school", "") or f.get("institution", "")),
        "publisher-loc": latex_to_text(f.get("address", "") or f.get("location", "")), "edition": latex_to_text(f.get("edition", "")),
        "doi": f.get("doi", "").strip(), "arxiv": arxiv_eprint(f),
        "url": f.get("url", "").strip(), "comment": latex_to_text(f.get("note", "") or f.get("howpublished", "")),
    }
    moved = arxiv_moved_from(f, rec["source"], rec["comment"])
    if moved:
        rec["arxiv"], rec[moved] = split_arxiv_id(rec[moved])
    return rec


AMSREFS_BIB = re.compile(r"\\bib\*?\s*\{([^{}]+)\}\s*\{([A-Za-z]+)\}\s*\{")
AMSREFS_TYPES = {"collection.article": "incollection", "misc": "misc", "thesis": "phdthesis"}


def _amsrefs_fields(body: str) -> dict[str, list[str]]:
    out: dict[str, list[str]] = {}
    i = 0
    for m in re.finditer(r"([A-Za-z]+)\s*=\s*\{", body):
        if m.start() < i:
            continue
        end = match_brace(body, m.end() - 1)
        if end < 0:
            break
        out.setdefault(m.group(1).lower(), []).append(body[m.end():end].strip())
        i = end + 1
    return out


def parse_amsrefs(text: str) -> list[tuple[str, dict]]:
    """amsrefs entries \\bib{key}{type}{author={..}, author={..}, title={..}, date={1965}, ..}
    (in a .bbl/.ltb database or inline in a biblist), as parse_bib entries, in file order."""
    entries = []
    for m in AMSREFS_BIB.finditer(text):
        end = match_brace(text, m.end() - 1)
        if end < 0:
            continue
        raw = _amsrefs_fields(text[m.end():end])
        f = {k: v[0] for k, v in raw.items() if k not in ("author", "editor", "review", "book", "conference")}
        for role in ("author", "editor"):
            if raw.get(role):
                f[role] = " and ".join(raw[role])
        if raw.get("book"):  # nested book={title=..., publisher=..., date=...}
            inner = _amsrefs_fields(raw["book"][0])
            f.setdefault("booktitle", (inner.get("title") or [""])[0])
            for k in ("publisher", "address", "date", "editor"):
                if inner.get(k) and k not in f:
                    f[k] = " and ".join(inner[k]) if k == "editor" else inner[k][0]
        if "date" in f and "year" not in f:
            y = re.search(r"\d{4}", f["date"])
            f["year"] = y.group(0) if y else ""
        if "pages" in f:
            f["pages"] = f["pages"].replace("\\ndash", "--")
        if f.get("eprint") and re.search(r"\d{4}\.\d{4,5}|arxiv", f["eprint"], re.I) and "archiveprefix" not in f:
            f["archiveprefix"] = "arXiv"
            f["eprint"] = re.sub(r"(?i)^arxiv:\s*", "", f["eprint"])
        kind = m.group(2).lower()
        entries.append((m.group(1).strip(), {"type": AMSREFS_TYPES.get(kind, kind), "fields": f}))
    return entries


# ----------------------------------------------------------------------------- LaTeX left in plain text

# commands pandoc does not know print through its plain text as raw TeX
# (\penalty0 of natbib .bbl files, \doi's \begingroup\urlstyle{rm}\Url{..}\endgroup,
# an author's \newcommand{\sll}{\it}). They are typesetting, never content.
RESIDUE_DROP = {
    "penalty", "begingroup", "endgroup", "relax", "allowbreak", "nobreak", "newblock", "unskip",
    "ignorespaces", "protect", "em", "it", "bf", "sl", "sc", "rm", "tt", "sf", "upshape", "itshape",
    "bfseries", "scshape", "slshape", "mdseries", "normalfont", "rmfamily", "sffamily", "ttfamily",
    "tiny", "scriptsize", "footnotesize", "small", "normalsize", "large", "Large", "LARGE",
}
RESIDUE_DROP_ARG = {"urlstyle"}
RESIDUE_UNWRAP = {
    "url", "Url", "path", "nolinkurl", "emph", "textit", "textbf", "textsc", "textsl", "textrm",
    "texttt", "textsf", "textup", "textmd", "textnormal", "mbox", "hbox", "natexlab", "etalchar",
    "sc", "it", "bf", "em", "sl", "rm", "tt", "sf",
}
RESIDUE_SYMBOL = {
    "textendash": "–", "textemdash": "—", "textquoteright": "’", "textquoteleft": "‘",
    "textquotedblleft": "“", "textquotedblright": "”", "textasciitilde": "~", "textbar": "|",
    "textellipsis": "…", "ldots": "…", "dots": "…", "textregistered": "®", "texttrademark": "™",
    "copyright": "©", "textdagger": "†", "textsection": "§", "S": "§", "P": "¶",
}
_RESIDUE_TOKEN = re.compile(r"\\([uvHck])\s*(\{\s*\\?[A-Za-z]\s*\})|\\([A-Za-z]+)\s*"
                            r"|\\([`'^\"~=.])\s*(\{\s*\\?[A-Za-z]\s*\}|\\?[A-Za-z])|\\([&%_#$])|([{}])")


def single_word_aliases(macros: dict) -> dict[str, str]:
    """An author's zero-argument macros that only rename one control word (\\newcommand{\\sll}{\\it})."""
    out = {}
    for name, m in (macros or {}).items():
        body = m.get("body") if isinstance(m, dict) else getattr(m, "body", None)
        nargs = m.get("nargs", 0) if isinstance(m, dict) else getattr(m, "nargs", 0)
        if not nargs and isinstance(body, str) and re.fullmatch(r"\s*\\[A-Za-z]+\s*", body):
            out[name] = body.strip()[1:]
    return out


def strip_tex_residue(texts: list[str], aliases: dict[str, str] | None = None) -> list[str]:
    """Remove the typesetting commands left in plain text, keeping every printed character.

    `texts` are consecutive pieces of one text (a reference's segments): a
    \\Url{ opened in one piece is closed by its } in a later one. Inline math
    and unknown commands (\\R, \\mathcal) are left as they are."""
    aliases = aliases or {}
    closers: list[bool] = []  # one per open brace: True = drop its } (opened by an unwrapped command)
    out = []
    for text in texts:
        res, pos = [], 0
        while True:
            m = _RESIDUE_TOKEN.search(text, pos)
            if not m:
                break
            res.append(text[pos:m.start()])
            pos = m.end()
            letter_accent, accent_arg, word, accent, letter, escaped, brace = m.groups()
            if letter_accent:  # \H{o}, \v{s}, \c{c}
                accent, letter = letter_accent, accent_arg
            if accent:
                base = letter.strip("{} \\")
                res.append(unicodedata.normalize("NFC", base + ACCENTS.get(accent, "")))
            elif word:
                seen = set()
                while word in aliases and word not in seen:
                    seen.add(word)
                    word = aliases[word]
                follows_brace = text[m.end():m.end() + 1] == "{"
                if word in RESIDUE_DROP_ARG and follows_brace:
                    from src.texutil import read_arg
                    _, end = read_arg(text, m.end())
                    pos = end
                elif word in RESIDUE_UNWRAP and follows_brace:
                    closers.append(True)
                    pos = m.end() + 1
                elif word == "penalty":
                    num = re.match(r"-?\d+\s*", text[m.end():])
                    pos = m.end() + (num.end() if num else 0)
                elif word in RESIDUE_DROP:
                    pass
                elif word in RESIDUE_SYMBOL:
                    res.append(RESIDUE_SYMBOL[word])
                else:
                    res.append(m.group(0))  # unknown (math, a symbol): left as printed
            elif escaped:
                res.append(escaped)
            elif brace == "{":
                # {\"o}, {\sc Name}: a TeX group around typesetting, not printed braces
                inner = re.match(r"\s*\\([A-Za-z]+|[`'^\"~=.])", text[m.end():])
                word = inner.group(1) if inner else ""
                word = aliases.get(word, word)
                grouping = bool(inner) and (len(word) == 1 and (not word.isalpha() or word in "uvHck") or word in RESIDUE_DROP)
                closers.append(grouping)
                if not grouping:
                    res.append("{")
            else:
                if closers and closers.pop():
                    continue
                res.append("}")
        res.append(text[pos:])
        out.append("".join(res))
    return out
