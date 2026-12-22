"""Verified model facts about counters and conditionals (DIGEST_V5_DESIGN.md, Phase 4).

`scripts/digest_counters.py` asks the model for (a) the printed FORMAT of every counter the paper steps
(`\\theequation` = `S\\arabic{equation}`, `\\thefigure` = `\\thesection.\\arabic{figure}`, ...) and what
resets it, and (b) the VALUE every conditional has at `\\begin{document}` (`\\newif\\ifanon`,
`\\ifCLASSOPTIONcompsoc`, an etoolbox toggle, a comment environment). Code checks each row against the
paper (verbatim source, probe expansion, its own reading of the setting sites) and writes
`03_latex_digest/counters.json`. This module is the reading side:

  * one per-process registry, set once per stage by `digest_forms.register_for_paper`;
  * `expand_format()`, a small safe expander for counter formats (`\\arabic \\roman \\Roman \\alph \\Alph
    \\fnsymbol \\the<counter>`, literal text and font wrappers); the verifier and the consumers share it;
  * the accessors the consumers use (`float_plan`, `eq_row`, `sub_style`, `footnote_styles`,
    `theorem_style`, `conditional_values`, ...).

The model decides, code verifies, the old regexes stay: a consumer asks this module; the answer refines or
adds to what its own code read from the source and is never used when this module answers None (no row,
unknown, a format code cannot render). With no `counters.json` (a v4 digest, a stale file) every accessor
answers None / {} and the stages behave as they did before this module existed. When the model and the
static code disagree one line is printed: `counters: <what> model=<x> static=<y>`.

Everything here is pure: reading one JSON file, no model, no network.
"""

from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

SCHEMA_VERSION = 1
COUNTERS_FILE = "counters.json"
REGIONS = ("body", "appendix", "title")
COND_KINDS = ("newif", "class_option", "toggle", "comment_env", "ifdefined", "other")
VALUES = ("true", "false", "unknown")
# the group a conditional row belongs to: how the text names it (\ifX .. \fi, \iftoggle{X}, \begin{X}, \ifdefined\X)
KIND_GROUP = {"newif": "if", "class_option": "if", "other": "if", "toggle": "toggle",
              "comment_env": "env", "ifdefined": "defined"}
NAME_RE = re.compile(r"[A-Za-z@]+\*?")
COUNTER_RE = re.compile(r"[A-Za-z@][A-Za-z0-9@]*\*?")

# ---------------------------------------------------------------------------
# Counter names and the LaTeX kernel's default formats
# ---------------------------------------------------------------------------

HEADING_COUNTERS = ("part", "chapter", "section", "subsection", "subsubsection", "paragraph", "subparagraph")
KERNEL_COUNTERS = HEADING_COUNTERS + ("page", "equation", "figure", "table", "footnote", "mpfootnote",
                                      "enumi", "enumii", "enumiii", "enumiv", "subfigure", "subtable",
                                      "parentequation", "subequation", "algorithm", "lstlisting")
DEFAULT_FORMATS = {
    "part": r"\Roman{part}",
    "subsection": r"\thesection.\arabic{subsection}",
    "subsubsection": r"\thesubsection.\arabic{subsubsection}",
    "paragraph": r"\thesubsubsection.\arabic{paragraph}",
    "subparagraph": r"\theparagraph.\arabic{subparagraph}",
    "subfigure": r"(\alph{subfigure})",
    "subtable": r"(\alph{subtable})",
}
LEVEL_OF = {"section": 1, "subsection": 2, "subsubsection": 3}   # headings the equation/walker code tracks


def default_format(counter: str, region: str = "body") -> str:
    """The kernel's `\\the<counter>`: `\\arabic{c}`; headings build on their parent; the appendix prints
    sections as letters."""
    if counter == "section" and region == "appendix":
        return r"\Alph{section}"
    if counter == "chapter" and region == "appendix":
        return r"\Alph{chapter}"
    if counter == "footnote" and region == "title":
        return r"\fnsymbol{footnote}"
    return DEFAULT_FORMATS.get(counter, r"\arabic{" + counter + "}")


def canon(fmt: str) -> str:
    """Format text without blanks, so `\\thesection . \\arabic{figure}` equals `\\thesection.\\arabic{figure}`."""
    return re.sub(r"\s+", "", fmt or "")


# ---------------------------------------------------------------------------
# Safe expander
# ---------------------------------------------------------------------------

FNSYMBOL = ["*", "\u2020", "\u2021", "\u00a7", "\u00b6", "\u2016", "**", "\u2020\u2020", "\u2021\u2021"]
_ROMAN = [(1000, "m"), (900, "cm"), (500, "d"), (400, "cd"), (100, "c"), (90, "xc"), (50, "l"), (40, "xl"),
          (10, "x"), (9, "ix"), (5, "v"), (4, "iv"), (1, "i")]
STYLES = ("arabic", "roman", "Roman", "alph", "Alph", "fnsymbol")
_SYMBOLS = {
    "S": "\u00a7", "textsection": "\u00a7", "P": "\u00b6", "textparagraph": "\u00b6", "dag": "\u2020",
    "textdagger": "\u2020", "ddag": "\u2021", "textdaggerdbl": "\u2021", "ast": "*", "textasteriskcentered": "*",
    "textendash": "\u2013", "textemdash": "\u2014", "textbullet": "\u2022", "textdegree": "\u00b0",
}
_WRAPPERS = {"textbf", "textit", "textsc", "textrm", "textsf", "texttt", "emph", "text", "mbox", "textnormal",
             "textup", "textsl", "mathrm", "mathbf", "mathit", "textsuperscript", "textsubscript", "hbox"}
_IGNORED = {"relax", "unskip", "ignorespaces", "protect", "bfseries", "itshape", "scshape", "rmfamily", "sffamily",
            "ttfamily", "mdseries", "upshape", "normalfont", "nobreak"}


def number_in(style: str, n: int) -> str | None:
    """`\\<style>{c}` for the value n (as LaTeX prints it); None when LaTeX itself would fail or code does not know."""
    if style == "arabic":
        return str(n)
    if style in ("roman", "Roman"):
        if not 0 < n < 4000:
            return "" if n == 0 else None
        out = ""
        for v, s in _ROMAN:
            while n >= v:
                out += s
                n -= v
        return out.upper() if style == "Roman" else out
    if style in ("alph", "Alph"):
        if not 1 <= n <= 26:
            return None
        return chr(ord("a" if style == "alph" else "A") + n - 1)
    if style == "fnsymbol":
        return FNSYMBOL[n - 1] if 1 <= n <= len(FNSYMBOL) else None
    return None


class Unexpandable(Exception):
    pass


def _read_group(fmt: str, i: int) -> tuple[str, int]:
    """The {group} at fmt[i] (balanced); returns (inner, index after)."""
    if i >= len(fmt) or fmt[i] != "{":
        raise Unexpandable("a command is missing its {argument}")
    depth = 0
    for j in range(i, len(fmt)):
        if fmt[j] == "\\":
            continue
        if fmt[j] == "{" and (j == 0 or fmt[j - 1] != "\\"):
            depth += 1
        elif fmt[j] == "}" and (j == 0 or fmt[j - 1] != "\\"):
            depth -= 1
            if depth == 0:
                return fmt[i + 1:j], j + 1
    raise Unexpandable("unbalanced braces")


def expand_format(fmt: str, values: dict[str, int], region: str = "body", rows: dict | None = None,
                  _depth: int = 0) -> str:
    """The text `\\the<counter>` prints for these counter values. `rows` maps counter -> format text (the
    verified rows of this region); a counter without a row uses the kernel default. Raises Unexpandable with
    the reason when the format uses anything this expander does not know (the caller then keeps what it had)."""
    if _depth > 8:
        raise Unexpandable("\\the<counter> formats refer to each other in a loop")
    out: list[str] = []
    i, n = 0, len(fmt)
    while i < n:
        ch = fmt[i]
        if ch == "\\":
            m = re.match(r"\\([A-Za-z@]+)\*?", fmt[i:])
            if not m:
                sym = fmt[i + 1:i + 2]
                i += 2
                if sym in (" ", ",", ";", ":", "!", "/", "-"):
                    out.append(" " if sym in (" ", ";", ":") else "")
                elif sym in "%&_#$":
                    out.append(sym)
                elif sym == "":
                    raise Unexpandable("a trailing backslash")
                else:
                    raise Unexpandable(f"\\{sym} is not a format code can expand")
                continue
            cs = m.group(1)
            i += m.end()
            if cs in STYLES:
                arg, i = _read_group(fmt, _skip_blank(fmt, i))
                counter = arg.strip()
                if counter not in values:
                    raise Unexpandable(f"\\{cs}{{{counter}}}: no value for counter {counter!r}")
                text = number_in(cs, values[counter])
                if text is None:
                    raise Unexpandable(f"\\{cs}{{{counter}}} cannot print the value {values[counter]}")
                out.append(text)
            elif cs.startswith("the") and len(cs) > 3:
                counter = cs[3:]
                body = (rows or {}).get(counter)
                if body is None and counter not in values and counter.startswith("H") and counter[1:2].islower():
                    raise Unexpandable(f"\\{cs} is hyperref's anchor name for counter {counter[1:]!r} (a link target, never "
                                       f"printed); the printed format is \\the{counter[1:]}")
                if body is None:
                    body = default_format(counter, region)
                out.append(expand_format(body, values, region, rows, _depth + 1))
            elif cs in _WRAPPERS:
                arg, i = _read_group(fmt, _skip_blank(fmt, i))
                out.append(expand_format(arg, values, region, rows, _depth + 1))
            elif cs in _SYMBOLS:
                out.append(_SYMBOLS[cs])
                if i < n and fmt[i] == "{" and fmt[i + 1:i + 2] == "}":
                    i += 2
            elif cs in _IGNORED:
                pass
            else:
                raise Unexpandable(f"\\{cs} is not a format code can expand (known: \\arabic \\roman \\Roman \\alph "
                                   f"\\Alph \\fnsymbol \\the<counter>, literal text, \\textbf-like wrappers)")
            continue
        if ch in "{}":
            if ch == "{":
                arg, i = _read_group(fmt, i)
                out.append(expand_format(arg, values, region, rows, _depth + 1))
            else:
                raise Unexpandable("unbalanced braces")
            continue
        if ch == "~":
            out.append(" ")
        elif ch in "$#^_%&":
            raise Unexpandable(f"{ch!r} is not a format code can expand")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _skip_blank(text: str, i: int) -> int:
    while i < len(text) and text[i] in " \t\n":
        i += 1
    return i


def label_problems(label: str | None) -> list[str]:
    """Why a printed label is not well formed (empty list when it is)."""
    if label is None:
        return ["no label"]
    if not label.strip():
        return ["the label is empty"]
    if re.search(r"[\\{}#?]|\?\?", label):
        return [f"the label {label!r} still holds TeX or placeholder characters"]
    if len(label) > 24:
        return [f"the label {label!r} is longer than 24 characters"]
    return []


def sample_values(rows: dict | None = None) -> dict[str, int]:
    """Counter values used by the probe: every known counter is 3 (section family 2) so labels are distinct."""
    values = {c: 3 for c in KERNEL_COUNTERS}
    values.update({"section": 2, "subsection": 1, "subsubsection": 1, "chapter": 2, "part": 1, "paragraph": 1,
                   "subparagraph": 1})
    for c in (rows or {}):
        values.setdefault(c, 3)
    return values


def probe(fmt: str, counter: str, region: str = "body", rows: dict | None = None,
          extra: dict | None = None) -> tuple[str | None, str]:
    """(label for counter = 3, "") or (None, reason). Also fails when the label does not change with the
    counter's own value (a format that ignores its counter cannot number anything)."""
    values = sample_values(rows)
    values.update(extra or {})
    values.setdefault(counter, 3)
    try:
        a = expand_format(fmt, {**values, counter: 3}, region, rows)
        b = expand_format(fmt, {**values, counter: 4}, region, rows)
    except Unexpandable as error:
        return None, str(error)
    bad = label_problems(a)
    if bad:
        return None, bad[0]
    if a == b:
        return None, f"the label {a!r} does not change when the counter {counter!r} steps (format {fmt!r} never prints it)"
    return a, ""


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------

_COUNTERS: dict[tuple[str, str], dict] = {}
_CONDS: dict[tuple[str, str], dict] = {}
_DROPPED: list[dict] = []
_VERSION = 0
_LOGGED: set[str] = set()


def clear() -> None:
    set_rows([], [])
    from src import title_marks
    title_marks.register_pdf(None)


def set_rows(counters, conditionals, dropped=None) -> None:
    """Make these (verified) rows the process registry; empty clears it. Rows with an unknown shape are ignored."""
    global _COUNTERS, _CONDS, _DROPPED, _VERSION
    c_out: dict[tuple[str, str], dict] = {}
    for r in counters or ():
        if not isinstance(r, dict):
            continue
        name, region = str(r.get("counter") or "").strip(), r.get("region")
        if not COUNTER_RE.fullmatch(name) or region not in REGIONS or not isinstance(r.get("format"), str):
            continue
        c_out[(name, region)] = {**r, "counter": name}
    k_out: dict[tuple[str, str], dict] = {}
    for r in conditionals or ():
        if not isinstance(r, dict):
            continue
        name, kind = str(r.get("name") or "").strip().lstrip("\\"), r.get("kind")
        if kind not in COND_KINDS or r.get("value") not in VALUES or not NAME_RE.fullmatch(name):
            continue
        k_out[(KIND_GROUP[kind], name)] = {**r, "name": name}
    _COUNTERS, _CONDS, _DROPPED = c_out, k_out, [d for d in (dropped or ()) if isinstance(d, dict)]
    _VERSION += 1
    _sync_texutil()


def _sync_texutil() -> None:
    """Hand the known conditional values to texutil (drop_dead_code / resolve_toggles read them there)."""
    from src import conditionals
    conditionals.set_values(conditional_values())


def counter_rows() -> list[dict]:
    return list(_COUNTERS.values())


def conditional_rows() -> list[dict]:
    return list(_CONDS.values())


def dropped_rows() -> list[dict]:
    return list(_DROPPED)


def has_rows() -> bool:
    return bool(_COUNTERS or _CONDS)


def row(counter: str, region: str = "body") -> dict | None:
    return _COUNTERS.get((counter, region))


def region_rows(region: str = "body") -> dict[str, str]:
    """{counter: format} of the verified rows of one region (what `\\the<counter>` expands to inside a format)."""
    return {c: r["format"] for (c, reg), r in _COUNTERS.items() if reg == region}


def conditional_values() -> dict[str, dict[str, bool]]:
    """{group: {name: True/False}} for the rows whose value is known, groups `if` (name `ifX`), `toggle` (name X),
    `env` (comment environment; True = its text is typeset), `defined` (name X of \\ifdefined\\X). `unknown` rows
    are absent: the stage keeps both branches and a status note says so."""
    out: dict[str, dict[str, bool]] = {"if": {}, "toggle": {}, "env": {}, "defined": {}}
    for (group, name), r in _CONDS.items():
        if r["value"] in ("true", "false"):
            out[group][name] = r["value"] == "true"
    return out


def unknown_conditionals() -> list[str]:
    return sorted(name for (_g, name), r in _CONDS.items() if r["value"] == "unknown")


def _log_once(line: str) -> None:
    if line not in _LOGGED:
        _LOGGED.add(line)
        print(line, file=sys.stderr)


def log_title_pdf(reading, pdf_style: str) -> None:
    """One line `counters: title footnote labels class/model=<x> pdf=<y>` when the PDF's title-note mark contradicts
    the class / model reading (the PDF wins)."""
    _log_once(f"counters: title footnote labels class/model={reading} pdf={pdf_style}")


def log_disagreement(what: str, model, static) -> None:
    """One line `counters: <what> model=<x> static=<y>` per distinct disagreement."""
    if model != static:
        _log_once(f"counters: {what} model={model} static={static}")


# ---------------------------------------------------------------------------
# Reading a format back into what the consumers use
# ---------------------------------------------------------------------------

def parse_style(fmt: str, counter: str) -> str | None:
    """arabic | roman | Roman | alph | Alph | fnsymbol for a format that is just `\\<style>{counter}`, else None."""
    m = re.fullmatch(r"\\(" + "|".join(STYLES) + r")\{" + re.escape(counter) + r"\}", canon(fmt))
    return m.group(1) if m else None


def parse_prefixed(fmt: str, counter: str) -> tuple[str, str] | None:
    """(prefix, style) for `<prefix>.\\<style>{counter}` where prefix is `\\thesection`, `\\arabic{section}` (any
    heading counter), or a literal word [A-Za-z0-9]+; prefix is returned as written (`\\thesection`,
    `\\arabic{section}` or `A`). None for anything else."""
    f = canon(fmt)
    m = re.fullmatch(r"(\\the[A-Za-z]+|\\(?:" + "|".join(STYLES) + r")\{[A-Za-z]+\}|[A-Za-z0-9]+)\."
                     r"\\(" + "|".join(STYLES) + r")\{" + re.escape(counter) + r"\}", f)
    return (m.group(1), m.group(2)) if m else None


def _plan_of(kind: str, row: dict):
    """The thefloat_plan reading of one verified row:
      'arabic' | ('section', 'thesection'|'arabic', reset: bool) | ('chapter', 'thechapter'|'arabic', reset: bool)
      | ('prefix', 'B') | ('prefix', 'S', '') | 'unknown'
    'unknown' is a format that is a real model answer code cannot link (a reset without a heading prefix, a reset by
    a counter the floats' labels do not carry): the links model then decides, as it does today."""
    resets = sorted(row.get("reset_by") or [])
    if parse_style(row["format"], kind) == "arabic":
        return "arabic" if not resets else "unknown"
    pp = parse_prefixed(row["format"], kind)
    if pp is None:   # `S\arabic{figure}`: a literal prefix with no dot (S1)
        flat = re.fullmatch(r"([A-Za-z]{1,4})\\arabic\{" + re.escape(kind) + r"\}", canon(row["format"]))
        return ("prefix", flat.group(1), "") if flat and not resets else "unknown"
    if pp[1] != "arabic":
        return "unknown"
    prefix = pp[0]
    for head in ("section", "chapter"):    # chapter: the book/report classes (\thechapter.\arabic{figure}, reset by chapter)
        if prefix in (r"\the" + head, r"\arabic{" + head + "}"):
            if resets not in ([], [head]):
                return "unknown"
            return (head, "the" + head if prefix == r"\the" + head else "arabic", resets == [head])
    if re.fullmatch(r"[A-Za-z0-9]+", prefix):
        return ("prefix", prefix) if not resets else "unknown"
    return "unknown"


def float_plan(kind: str):
    """The thefloat_plan answer the model's verified `figure` / `table` row gives, or None (no row, region
    changes the format: float_plans answers that, unsupported shape: the caller keeps its own plan).

      'arabic' | ('section', 'thesection'|'arabic', reset: bool) | ('chapter', 'thechapter'|'arabic', reset: bool)
      | ('prefix', 'B') | 'unknown'

    'unknown' is returned for a format that is a real model answer code cannot link (a reset without a heading
    prefix, a reset by another counter): the links model then decides, as it does today."""
    body, app = _COUNTERS.get((kind, "body")), _COUNTERS.get((kind, "appendix"))
    if body is None:
        return None
    if app is not None and _differs(body, app):
        return None
    return _plan_of(kind, body)


def _differs(body: dict, app: dict) -> bool:
    return (canon(app["format"]), sorted(app.get("reset_by") or [])) != (canon(body["format"]), sorted(body.get("reset_by") or []))


def float_plans(kind: str) -> dict | None:
    """{"body": plan, "appendix": plan} when the verified `figure` / `table` rows of the body and the appendix print
    differently, else None (float_plan answers for the whole document). A region plan is what float_plan would say
    for that row alone."""
    body, app = _COUNTERS.get((kind, "body")), _COUNTERS.get((kind, "appendix"))
    if body is None or app is None or not _differs(body, app):
        return None
    return {"body": _plan_of(kind, body), "appendix": _plan_of(kind, app)}


def sub_style(kind: str) -> str | None:
    """Panel-label style from the verified `sub<kind>` row: `alph` (printed `(a)`), `bare:alph` (printed `a`),
    `Alph`, `roman`, `Roman`, `arabic` and their `bare:` forms; None without a usable row."""
    r = _COUNTERS.get(("sub" + kind, "body"))
    if r is None:
        return None
    f = canon(r["format"])
    counter = "sub" + kind
    wrapped = re.fullmatch(r"\((.*)\)", f)
    style = parse_style(wrapped.group(1) if wrapped else f, counter)
    if style is None or style == "fnsymbol":
        return None
    return style if wrapped else "bare:" + style


def sub_reset_by(kind: str) -> list[str] | None:
    """`reset_by` of the verified `sub<kind>` row (the counters that restart the panel letters), None without a row."""
    r = _COUNTERS.get(("sub" + kind, "body"))
    return None if r is None else sorted(r.get("reset_by") or [])


def footnote_styles() -> dict[str, str]:
    """{region: style} of the verified `footnote` rows whose format is a plain `\\<style>{footnote}`."""
    out = {}
    for region in ("title", "body"):
        r = _COUNTERS.get(("footnote", region))
        if r is not None:
            style = parse_style(r["format"], "footnote")
            if style:
                out[region] = style
    return out


def theorem_style(counter: str) -> str | None:
    """Number style of a theorem counter's verified row (`\\Roman{lemma}` -> Roman), or None."""
    r = _COUNTERS.get((counter, "body"))
    if r is None:
        return None
    s = parse_style(r["format"], counter)
    if s is None:
        pp = parse_prefixed(r["format"], counter)
        s = pp[1] if pp else None
    return s if s in STYLES and s != "fnsymbol" else None


def theorem_within(counter: str, fmt: str | None = None) -> str | None:
    """The heading counter (section, subsection, subsubsection) a theorem counter prints as prefix, read from the
    verified row; `fmt`, when given, must be the row's own format (the source's `\\renewcommand` text the
    walker met): a different format is not what the model verified, so None. "" for a plain `\\arabic{c}`."""
    r = _COUNTERS.get((counter, "body"))
    if r is None or (fmt is not None and canon(fmt) != canon(r["format"])):
        return None
    if parse_style(r["format"], counter) == "arabic":
        return ""
    pp = parse_prefixed(r["format"], counter)
    if pp and pp[1] == "arabic":
        m = re.fullmatch(r"\\the(section|subsection|subsubsection)|\\arabic\{(section|subsection|subsubsection)\}", pp[0])
        if m:
            return m.group(1) or m.group(2)
    return None


# ---------------------------------------------------------------------------
# File
# ---------------------------------------------------------------------------

def digest_hash(digest: dict | None) -> str:
    """What the rows depend on: the digest's decisions (theorems, float environments, definitions), not its
    bookkeeping."""
    keep = ("macro_table", "heading_commands", "non_heading_commands", "theorems", "environments",
            "other_definitions", "external_names")
    data = {k: (digest or {}).get(k) for k in keep}
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode("utf-8")).hexdigest()


def counters_path(paper_id: str) -> Path:
    from src.common import stage_dir
    return stage_dir(paper_id, "latex_digest", create=False) / COUNTERS_FILE


def load_valid(paper_id: str, digest: dict | None, flat_sha: str | None = None) -> tuple[dict | None, str]:
    """(file, "") when counters.json exists, has this schema and belongs to this digest and source; else (None, why)."""
    path = counters_path(paper_id)
    if not path.exists():
        return None, "no counters.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None, "counters.json is unreadable"
    if not isinstance(data, dict) or data.get("schema_version") != SCHEMA_VERSION:
        return None, "counters.json has another schema version"
    if digest is None:
        return None, "no latex_digest.json"
    if data.get("digest_sha256") != digest_hash(digest):
        return None, "latex_digest.json changed since the counters were asked"
    if flat_sha is not None and data.get("main_flat_sha256") not in (None, flat_sha):
        return None, "main_flat.tex changed since the counters were asked"
    return data, ""


def register_for_paper(paper_id: str, digest: dict | None) -> dict | None:
    """Stage entry point (called by digest_forms.register_for_paper): set the registry from this paper's
    counters.json when it is valid for the stored digest AND the flattened source it was asked about; else
    clear it (every accessor then answers None). A source that changed since is ignored, not guessed at."""
    flat_sha = None
    try:
        from src.common import stage_dir
        flat = stage_dir(paper_id, "sources", create=False) / "main_flat.tex"
        if flat.exists():
            flat_sha = hashlib.sha256(flat.read_text(encoding="utf-8").encode("utf-8")).hexdigest()
    except OSError:
        flat_sha = None
    data, why = load_valid(paper_id, digest, flat_sha)
    try:  # a class file shipped in the archive is the class the PDF used (float_counters._class_file_text)
        from src import float_counters
        from src.common import stage_dir as _sd
        float_counters.set_class_dir(_sd(paper_id, "sources", create=False) / "files")
    except Exception:  # noqa: BLE001
        pass
    from src import title_marks  # the PDF is the evidence for the title-note mark (float_counters.footnote_label_plan)
    if data is None:
        if why not in ("no counters.json", "no latex_digest.json"):
            _log_once(f"counters: ignored ({why}); re-ask with `python3 -B scripts/digest_counters.py {paper_id} --update`")
        clear()
        title_marks.register_for_paper(paper_id)
        return None
    set_rows(data.get("counters") or [], data.get("conditionals") or [], data.get("dropped") or [])
    title_marks.register_for_paper(paper_id)
    return data


# ---------------------------------------------------------------------------
# Status notes
# ---------------------------------------------------------------------------

def notes() -> list[str]:
    """Lines for status.json `notes` (information, no verdict): what the stages could not take from the model."""
    out: list[str] = []
    unknown = unknown_conditionals()
    if unknown:
        out.append("counters: conditional(s) with an unknown value, both branches stay in the text and the PDF "
                   "check decides: " + ", ".join(f"\\{n}" if n.startswith("if") else n for n in unknown[:12])
                   + (f" (+{len(unknown) - 12} more)" if len(unknown) > 12 else ""))
    dropped = [d for d in _DROPPED if d.get("kind") != "conditional"]
    if dropped:
        names = [f"{d.get('counter')}/{d.get('region')}" for d in dropped]
        out.append(f"counters: {len(dropped)} counter row(s) did not verify and are not used (the stage keeps its own "
                   f"reading): " + ", ".join(names[:12]) + (f" (+{len(names) - 12} more)" if len(names) > 12 else ""))
    cdropped = [d for d in _DROPPED if d.get("kind") == "conditional"]
    if cdropped:
        names = [str(d.get("name")) for d in cdropped]
        out.append(f"counters: {len(cdropped)} conditional row(s) did not verify and are not used: "
                   + ", ".join(names[:12]) + (f" (+{len(names) - 12} more)" if len(names) > 12 else ""))
    for kind in ("figure", "table"):
        plans = float_plans(kind)
        if plans is None:
            row = _COUNTERS.get((kind, "body"))
            if row is not None and float_plan(kind) == "unknown":
                resets = ", reset by " + ", ".join(row.get("reset_by") or []) if row.get("reset_by") else ""
                out.append(f"counters: {kind} numbers print as {row['format']}{resets}; code links only plain numbers, a section or "
                           f"chapter prefix (reset at each heading or running) and a literal prefix, so the links model decides")
            continue
        unlinkable = [f"{region}: {_COUNTERS[(kind, region)]['format']}" for region, plan in plans.items() if plan == "unknown"]
        if unlinkable:
            out.append(f"counters: {kind} numbers print differently in the appendix; code cannot link the format of "
                       f"{' and '.join(unlinkable)} (a reset or style it does not follow), so the links model decides")
    return out
