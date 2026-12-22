r"""The source text as a typesetter prints it: the paper's own macros and environments that ADD content.

The source-side readers (inventory words / formulas / graphics / captions, the order and graphics checks)
read the LaTeX the author wrote. A paper's own

    \newcommand{\myfig}[2]{\includegraphics[width=#1\linewidth]{#2}}
    \newenvironment{proofsketch}{\par\emph{Proof sketch.}\ }{\hfill$\square$\par}

prints a graphic, words and a formula that the written call sites never show: the PDF prints them and
normalize / pandoc expand them, so the XML holds them. A reader that does not expand them counts the file name
`trans.png` as words, misses "Proof sketch." and the `$\square$`, and has one image fewer than the XML.

This module is the one place that does the expansion for the readers. It SHARES normalize's code: the same
`texutil.expand_macros` (and `expand_delim_macros`) for commands, the same `texutil.expand_environments` /
`env_is_simple` for `\newenvironment`, the same digest rules for which macros are expanded
(`apply_digest_macros`, moved out of normalize), the same register clean-up (`latexfix.TEX_REGISTER_RE`) and the
same idea of "this body brings a float, citation, equation" that normalize's `texutil.FLOAT_MACRO` has.

What is expanded is decided by CODE, from the definition: only a macro / environment whose code PRINTS or ADDS
something the readers count (words, a formula, an `\includegraphics`, a footnote, a caption, a float, a citation) is expanded, and only where a call site is. A macro that only restyles (`\textbf{#1}`)
or only passes an argument on (`\subsection{#1}`) is left as written: its argument is already read at the call
site. A macro defined but never called prints nothing and adds nothing; a definition site is never content
(it is blanked here); verbatim is not read; math is shielded (a macro in a formula is not touched, the formula
is counted whole). `\renewcommand` / `\renewenvironment` are not expanded (they restyle LaTeX internals, as in
collect_macros). A macro whose body holds a heading command is the structure stage's, not expanded here.

Verified model facts (03_latex_digest/facts.json, src/facts.py) ADD to this, never remove from it:

  * a name with a model role citation / reference / front is structural: never expanded here (the same deny
    stymacros uses);
  * a `graphic` row with a verified `file_arg` makes that argument of a call an image when code cannot expand the
    definition itself (a package or class command). For a LOCAL definition the row is only a witness: the
    definition must hold `\includegraphics` (code's measure, and the expansion then yields the image); a local
    macro the model calls a graphic whose definition has none is NOT counted and a line says so;
  * `no_print` / `formatting` / `text` rows never veto: code reads the definition, and a disagreement
    (the model says nothing is printed, the code finds printed content) is logged `facts: ...` and code wins
    (counting the content is the direction that cannot hide a loss).

`unknown` is not in the rows, so it defers to code. No model, no network, no stage output is read.
"""

from __future__ import annotations

import functools
import hashlib
import re

from src import facts
from src.latexfix import TEX_REGISTER_RE
from src.texutil import (
    HEADING_COMMANDS, PARAM_RE, Macro, collect_environments, collect_macros, env_is_simple,
    expand_delim_macros, expand_environments, expand_macros, mask_verbatim, read_arg, scan_environments,
    find_bibliography, find_env, scan_math, skip_ws, split_document, tex_words,
)

# commands that put something the readers count into the text, whatever their arguments are: an image, a note,
# a caption, a citation, a float or an equation. A \label / \ref key alone is NOT content (it prints no word and
# the inventory has never counted a key: drop_unprinted_args reads them as unprinted), unlike normalize's
# FLOAT_MACRO, which also expands those for its label scan.
_COUNTED_CMD = re.compile(
    r"\\(?:includegraphics|includesvg|footnote|footnotetext|caption)(?![A-Za-z@])"
    r"|\\cite[a-zA-Z]*\s*[\[{]|\\begin\s*\{(?:figure|table|equation|align)")
# math the readers count as a formula (delimiters, or a display environment)
_MATH_CODE = re.compile(
    r"(?<!\\)\$|\\\(|\\\[|\\begin\s*\{(?:equation|align|alignat|gather|multline|flalign|eqnarray|displaymath|math|dmath)\*?\}")
_HEADING_CALL = re.compile(r"\\(?:" + "|".join(HEADING_COMMANDS) + r")\*?(?![A-Za-z@])")
_BEGIN_ENV = re.compile(r"\\begin\s*\{([^{}]*)\}")


# ---------------------------------------------------------------------------
# The digest's rules for which macros are expanded (shared with normalize)
# ---------------------------------------------------------------------------

def model_macro(row: dict) -> Macro:
    """A 03_latex_digest model_macros row as a Macro. An empty optional default ([] in
    \\newcommand\\x[1][]{..}) stays "" (an optional argument); only a missing one is None."""
    return Macro(row["name"], int(row["nargs"]), row.get("default"), row["body"], row["source"])


def apply_digest_macros(macros: dict[str, Macro], mac: dict | None) -> dict[str, Macro]:
    """03_latex_digest rules on a macro table, IN PLACE: drop the macros the digest calls complex, add the
    model's standard rewrites (model_macros, and macro_table rows code cannot read whose body is verbatim in
    their source), drop what it set aside (`not_expanded`: unused names, NAME_DENY, heading commands).
    normalize builds its table with this; the source readers build theirs with it, so both see one table."""
    if not mac:
        return macros
    for name in mac.get("complex_macros", []):
        macros.pop(name, None)
    for m in mac.get("model_macros", []):
        macros[m["name"]] = model_macro(m)
    not_expanded_names = {
        (x.get("name") if isinstance(x, dict) else x)
        for x in (mac.get("not_expanded") or [])
    }
    for m in mac.get("macro_table") or []:
        name = m.get("name")
        if not name or name in not_expanded_names:
            continue
        if name not in (mac.get("not_readable_by_code") or []):
            continue
        body_txt = m.get("body") or ""
        src = m.get("source") or ""
        if body_txt and body_txt not in src:
            continue
        macros[name] = Macro(name, int(m.get("nargs") or 0), m.get("default"), body_txt, src)
    for name in not_expanded_names:
        macros.pop(name, None)
    return macros


# ---------------------------------------------------------------------------
# Registry: the stage's digest (set once per stage, as src/facts.py is)
# ---------------------------------------------------------------------------

_DIGEST: dict | None = None
_DIGEST_KEY = ""


def register_digest(digest: dict | None) -> None:
    """Set this process's digest (stage entry points call it with the stored latex_digest.json, or None)."""
    global _DIGEST, _DIGEST_KEY
    _DIGEST = digest if isinstance(digest, dict) else None
    _DIGEST_KEY = hashlib.sha256(repr(sorted(
        (k, repr(v)) for k, v in (_DIGEST or {}).items()
        if k in ("complex_macros", "model_macros", "macro_table", "not_readable_by_code", "not_expanded", "environments")
    )).encode("utf-8")).hexdigest() if _DIGEST else ""
    _flat_cached.cache_clear()
    _table_cached.cache_clear()


# ---------------------------------------------------------------------------
# What a definition prints (code's measure)
# ---------------------------------------------------------------------------

def prints_content(code: str) -> bool:
    r"""Whether macro body / environment code puts something into the text that the readers count: words (outside
    its parameters and layout), a formula, an image, a footnote, a caption, a float, a label / citation /
    reference. `\textbf{#1}` and `\subsection{#1}` do not: they print their argument, which the call site
    already holds."""
    clean = TEX_REGISTER_RE.sub("", code or "")  # \hskip 0.9em plus 0.3em minus 0.3em: glue, not words
    if _COUNTED_CMD.search(clean) or _MATH_CODE.search(clean):
        return True
    return bool(tex_words(PARAM_RE.sub(" ", clean)))


def _denied() -> frozenset[str]:
    from src.stymacros import NAME_DENY  # noqa: PLC0415
    return frozenset(NAME_DENY) | facts.known_names("citation", "reference", "front")


def _clean(code: str) -> str:
    return TEX_REGISTER_RE.sub("", code)


def content_tables(macros: dict[str, Macro], envs: list[dict]) -> tuple[dict[str, Macro], list[dict]]:
    """(macros, environments) whose definition prints or adds content, closed over the ones that call each
    other (a macro that only calls a printing macro prints). Denied names, heading macros and environments
    that are not simple are left out."""
    deny = _denied()
    macro_ok = {n: m for n, m in macros.items()
                if n not in deny and "@" not in n and not _HEADING_CALL.search(m.body or "")}
    env_ok = [e for e in envs if env_is_simple(e)]
    printing_m = {n for n, m in macro_ok.items() if prints_content(m.body)}
    printing_e = {e["name"] for e in env_ok if prints_content((e.get("begin") or "") + " " + (e.get("end") or ""))}

    def calls(code: str) -> tuple[set[str], set[str]]:
        names = set(re.findall(r"\\([A-Za-z@]+)", code or ""))
        return names, {n.strip() for n in _BEGIN_ENV.findall(code or "")}

    changed = True
    while changed:
        changed = False
        for n, m in macro_ok.items():
            if n in printing_m:
                continue
            names, env_names = calls(m.body)
            if (names & printing_m) - {n} or env_names & printing_e:
                printing_m.add(n)
                changed = True
        for e in env_ok:
            if e["name"] in printing_e:
                continue
            names, env_names = calls((e.get("begin") or "") + " " + (e.get("end") or ""))
            if names & printing_m or (env_names & printing_e) - {e["name"]}:
                printing_e.add(e["name"])
                changed = True
    out_m = {n: Macro(m.name, m.nargs, m.default, _clean(m.body), m.source)
             for n, m in macro_ok.items() if n in printing_m}
    out_e = [{**e, "begin": _clean(e.get("begin") or ""), "end": _clean(e.get("end") or "")}
             for e in env_ok if e["name"] in printing_e]
    _log_roles(macros, envs, out_m, out_e)
    return out_m, out_e


def _log_roles(macros: dict[str, Macro], envs: list[dict], out_m: dict, out_e: list[dict]) -> None:
    """One `facts:` line where the model's role and code's reading of the definition disagree (code wins)."""
    if not facts.has_facts():
        return
    printing_e = {e["name"] for e in out_e}
    for (what, name), row in sorted((((r["what"], r["name"]), r) for r in facts.rows())):
        if row["role"] not in ("no_print", "formatting"):
            continue
        if (what == "command" and name in out_m) or (what == "environment" and name in printing_e):
            line = f"facts: {name} model={row['role']} but its definition prints content (typeset view keeps expanding it)"
            _log_once(line)


# ---------------------------------------------------------------------------
# Expansion
# ---------------------------------------------------------------------------

def _expand_outside_math(text: str, table: dict[str, Macro]) -> str:
    """expand_macros on the text between formulas: a formula is shielded whole (its macros stay as written),
    a call whose argument holds a formula still expands (the formula comes back where the body puts it)."""
    spans = scan_math(text)
    if not spans:
        return expand_macros(text, table)
    saved: list[str] = []
    out, pos = [], 0
    for s in spans:
        if s.start < pos:
            continue
        out.append(text[pos:s.start])
        out.append(f"\x01{len(saved)}\x02")
        saved.append(text[s.start:s.end])
        pos = s.end
    out.append(text[pos:])
    expanded = expand_macros("".join(out), table)
    return re.sub(r"\x01(\d+)\x02", lambda m: saved[int(m.group(1))], expanded)


def _blank_math(text: str) -> str:
    """text with every formula replaced by a space (same string when there is none)."""
    spans = scan_math(text)
    if not spans:
        return text
    out, pos = [], 0
    for sp in spans:
        if sp.start < pos:
            continue
        out.append(text[pos:sp.start])
        out.append(" ")
        pos = sp.end
    out.append(text[pos:])
    return "".join(out)


def _graphic_rows() -> dict[str, int]:
    """Commands whose verified model row says an argument is an image file: {name: file_arg}."""
    out = {}
    for name in facts.names_with("graphic", "command"):
        n = (facts.row_of(name, "command") or {}).get("file_arg")
        if isinstance(n, int) and 1 <= n <= 6:
            out[name] = n
    return out


_NATIVE_GRAPHICS = frozenset({"includegraphics", "includesvg"})  # the readers already count these by name
_LOCAL_DEF = r"\\(?:(?:re)?newcommand|providecommand|DeclareRobustCommand|(?:New|Renew|Provide|Declare)DocumentCommand|newrobustcmd|(?:g|e|x)?def)\*?\s*\{?\s*\\{name}(?![A-Za-z@])"
_FILE_PARAM = re.compile(r"\\includegraphics\*?\s*(?:\[[^\]]*\])?\s*\{[^{}]*#([1-9])[^{}]*\}")


def _defined_file_param(defs_text: str, name: str) -> int | None:
    r"""The parameter number of the image file in the paper's own definition of \name, read from the source: the
    `#k` inside the `\includegraphics{..}` of the definition's body (the groups right after the name:
    xparse's argument spec, then the body). None when there is no definition code can read, or none holds
    \includegraphics with a parameter as its file: the code-measured confirmation of a `graphic` row."""
    m = re.search(_LOCAL_DEF.replace("{name}", re.escape(name)), defs_text or "")
    if not m:
        return None
    i = m.end()
    if defs_text[m.start():m.end()].lstrip("\\ ").startswith(("def", "gdef", "edef", "xdef")):
        j = defs_text.find("{", i)
        if j < 0:
            return None
        group, _ = read_arg(defs_text, j)
        found = _FILE_PARAM.search(group or "")
        return int(found.group(1)) if found else None
    if defs_text[i:i + 1] == "}":
        i += 1
    for _ in range(4):  # [nargs][default]{body}, or {argspec}{body}
        opt, j = read_arg(defs_text, i, optional=True)
        if opt is not None:
            i = j
            continue
        group, j = read_arg(defs_text, i)
        if group is None or defs_text[skip_ws(defs_text, i):skip_ws(defs_text, i) + 1] != "{":
            return None
        found = _FILE_PARAM.search(group)
        if found:
            return int(found.group(1))
        i = j
    return None


def _graphic_witness(macros: dict[str, Macro], expanded: dict[str, Macro], defs_text: str) -> dict[str, int]:
    r"""The `graphic` rows code may act on that the macro table does not already expand. A row is a witness
    only: it counts when code confirms it from the paper's own definition (the definition holds
    \includegraphics whose file is parameter #k, and k is the row's `file_arg`), for a definition
    collect_macros cannot read (\NewDocumentCommand). A row code cannot confirm (a package or class command, a
    definition without \includegraphics, another parameter) is logged and NOT counted: the model's say-so is
    never enough to add an image."""
    out = {}
    for name, n in _graphic_rows().items():
        if name in _NATIVE_GRAPHICS:
            continue
        if name in expanded:  # the definition prints the image: the expansion yields \includegraphics, the row agrees
            m = macros[name]
            found = _FILE_PARAM.search(m.body or "")
            if found and int(found.group(1)) != n:
                _log_once(f"facts: {name} model=graphic file_arg={n} but its definition shows the file as #{found.group(1)} "
                          "(code's reading is the expansion)")
            continue
        if name in macros:
            continue  # code read the definition and it prints no image: nothing to confirm the row
        k = _defined_file_param(defs_text, name)
        if k is None:
            _log_once(f"facts: {name} model=graphic file_arg={n}, but no definition of it in the paper holds an "
                      "\\includegraphics code can read (not counted as an image)")
        elif k != n:
            _log_once(f"facts: {name} model=graphic file_arg={n} but its definition shows the file as #{k} "
                      "(not counted as an image)")
        else:
            out[name] = n
    return out


def _log_once(line: str) -> None:
    facts.log_once(line)   # once per paper per run (not once per stage process)


def _call_args_images(text: str, rows: dict[str, int]) -> str:
    r"""\name[opt]{a}{file}... of a verified package/class `graphic` command -> \includegraphics{file}."""
    if not rows:
        return text
    pat = re.compile(r"\\(" + "|".join(re.escape(n) for n in sorted(rows, key=len, reverse=True)) + r")(?![A-Za-z@])\*?")
    out, pos = [], 0
    for m in pat.finditer(text):
        if m.start() < pos:
            continue
        n = rows[m.group(1)]
        args, end = facts.call_args(text, m.end(), limit=n)
        if len(args) < n or not args[n - 1].strip():
            continue
        out.append(text[pos:m.start()])
        out.append("\\includegraphics{" + args[n - 1].strip() + "}")
        pos = end
    out.append(text[pos:])
    return "".join(out)


# a counter's own definition (`\def\thefigure{A\arabic{figure}}`) is a setting a counter reader needs where it stands
_COUNTER_DEF = re.compile(r"\\(?:g|e|x)?def\s*\\the[A-Za-z]+")
# the body of a counter's printed form: `\the<counter>` defined as \arabic{c}, \Alph{c}, ... is never float content
_COUNTER_PRINTER = re.compile(r"\\(?:arabic|roman|Roman|alph|Alph|fnsymbol|number|the[A-Za-z]+)(?![A-Za-z@])")


def printed_body(body: str, macros: dict[str, Macro], envs: list[dict], *, defs_text: str = "", max_rounds: int = 4,
                 counters: bool = False) -> str:
    """`body` (the text after \\begin{document}, comments and dead code already out) with the macros and
    environments that print content expanded at their call sites, and the definition sites that are IN the
    body blanked. Identity (the very same string) when nothing in it calls such a macro / environment, so a
    paper without them reads exactly as before. `counters` (the float counter readers, src/float_counters.py)
    keeps the body's own `\\def\\the<counter>` settings where they stand: they are not content, but the
    reader needs their place."""
    if not body or "\\" not in body:
        return body
    if counters:  # `\thefigure` printers (the counter readers' own subject) are not expanded
        macros = {n: m for n, m in macros.items() if not (n.startswith("the") and _COUNTER_PRINTER.search(m.body or ""))}
    table, cenvs = content_tables(macros, envs)
    text, unmask = mask_verbatim(body)
    # a definition written in the body defines, prints nothing (collect_macros / scan_environments spans)
    spans = [(s, e) for s, e in collect_macros(text)[2]] + [(s, e) for _r, s, e in scan_environments(text)]
    if counters:
        spans = [(s, e) for s, e in spans if not _COUNTER_DEF.match(text, s)]
    for s, e in sorted(set(spans), reverse=True):
        text = text[:s] + text[e:]
    live = _blank_math(text)  # a call inside a formula is not expanded: it does not make the text one that prints
    used_m = {n for n in table if re.search(r"\\" + re.escape(n) + r"(?![A-Za-z@])", live)}
    used_e = [e for e in cenvs if re.search(r"\\begin\s*\{" + re.escape(e["name"]) + r"\}", live)]
    rows = _graphic_witness(macros, table, defs_text)
    used_g = {n: k for n, k in rows.items() if re.search(r"\\" + re.escape(n) + r"(?![A-Za-z@])", live)}
    if not used_m and not used_e and not used_g:
        return body
    for _ in range(max_rounds):
        before = text
        text = expand_environments(text, cenvs)
        text = expand_delim_macros(text, table)  # macros with math delimiters: before the formulas are read
        text = _expand_outside_math(text, table)
        if text == before:
            break
    text = _call_args_images(text, used_g)
    return unmask(text)


# ---------------------------------------------------------------------------
# The paper's tables, and the flat file as the readers take it
# ---------------------------------------------------------------------------

def environments_of(flat: str) -> list[dict]:
    """The paper's own \\newenvironment rows (not \\renewenvironment: that restyles a class environment, as
    collect_macros leaves \\renewcommand alone), plus the digest's rows made by a wrapper that code cannot
    see as a definition."""
    rows = [r for r in collect_environments(flat) if r["source"].lstrip().startswith("\\newenvironment")]
    have = {r["name"] for r in rows}
    for r in (_DIGEST or {}).get("environments") or []:
        if isinstance(r, dict) and r.get("name") and r["name"] not in have \
                and str(r.get("source") or "").lstrip().startswith("\\newenvironment") \
                and r.get("simple") is not False and r.get("begin") is not None and r.get("end") is not None:
            rows.append({"name": r["name"], "nargs": int(r.get("nargs") or 0), "begin": r["begin"], "end": r["end"],
                         "source": r.get("source", ""), "simple": True, "by": "digest"})
    return rows


def paper_table(flat: str) -> tuple[dict[str, Macro], list[dict]]:
    """(the paper's macro table as normalize reads it, its environments). Cached per flat file and digest."""
    return _table_cached(hashlib.sha256(flat.encode("utf-8")).hexdigest(), _DIGEST_KEY, flat)


@functools.lru_cache(maxsize=4)
def _table_cached(_sha: str, _digest_key: str, flat: str) -> tuple[dict[str, Macro], list[dict]]:
    macros = apply_digest_macros(dict(collect_macros(flat)[0]), _DIGEST)
    return macros, environments_of(flat)


def printed_flat(flat: str, *, counters: bool = False, ack_blocks: bool = False) -> str:
    """The flat file with its body as printed_body returns it (the preamble is not text): what a reader that
    takes the whole flat file (the order and graphics checks) should scan. The same string when the body calls
    no macro / environment that prints content. `counters`: the view of the float counter readers
    (printed_body). `ack_blocks`: every call of a verified heading-less acknowledgements environment of the paper
    (src/ackblocks.py) is wrapped in \\begin{jatsack}..\\end{jatsack} before the expansion, so the order check can
    cut the block (its expanded words included) as normalize wraps it for the walker; off, the text is unchanged."""
    if not flat or "\\" not in flat:
        return flat
    return _flat_cached(hashlib.sha256(flat.encode("utf-8")).hexdigest(), _DIGEST_KEY, facts.version(), flat, counters,
                        ack_blocks)


@functools.lru_cache(maxsize=8)
def _flat_cached(_sha: str, _digest_key: str, _facts_version: int, flat: str, counters: bool = False,
                 ack_blocks: bool = False) -> str:
    macros, envs = paper_table(flat)
    pre, orig, off = split_document(flat)
    body = orig
    if ack_blocks:
        from src import ackblocks  # noqa: PLC0415
        body = ackblocks.wrap(orig)
    if not macros and not envs and not facts.names_with("graphic", "command"):
        return flat if body == orig else flat[:off] + body + flat[off + len(orig):]
    # the printed bibliography is the references stage's (its own \providecommand set-up, \doi): not read here,
    # exactly as inventory.build leaves it
    bib = find_bibliography(body)
    if bib:
        new_body = (printed_body(body[:bib[0]], macros, envs, defs_text=flat, counters=counters) + body[bib[0]:bib[3]]
                    + printed_body(body[bib[3]:], macros, envs, defs_text=flat, counters=counters))
    else:
        new_body = printed_body(body, macros, envs, defs_text=flat, counters=counters)
    if new_body == orig:
        return flat
    return flat[:off] + new_body + flat[off + len(orig):]
