"""Shared heading finder: standard commands plus verified author heading commands.

Offsets are relative to the text the finder is given. structure and normalize pass
the split_document body, so start/end are body-relative.
"""

from __future__ import annotations

import re
from typing import Any

from src.texutil import HEADING_COMMANDS, drop_dead_code, read_arg, skip_ws, split_document

HEADING_RE = re.compile(r"\\(" + "|".join(HEADING_COMMANDS) + r")(\*?)(?![A-Za-z])")
LEVEL_FROM_STARTSECTION = {0: "part", 1: "chapter", 2: "section", 3: "subsection",
                           4: "subsubsection", 5: "paragraph", 6: "subparagraph"}
# First parameter of a \\newcommand-style replacement (#1, not #10 or ##1).
HASH1_IN_BODY = re.compile(r"(?<!#)#1(?!\d)")


def definition_body(digest: dict | None, raw: dict) -> str:
    """Verified replacement text for a heading command (macro table, then the row)."""
    if raw.get("body"):
        return str(raw.get("body") or "")
    name = raw.get("name") or ""
    sm = (digest or {}).get("simple_macros") or {}
    ent = sm.get(name) if name else None
    if isinstance(ent, dict) and ent.get("body") is not None:
        return str(ent.get("body") or "")
    for m in (digest or {}).get("macro_table") or []:
        if m.get("name") == name and m.get("body") is not None:
            return str(m.get("body") or "")
    return ""


def hash1_in_body(body: str) -> bool:
    """True when the verified replacement prints parameter #1 (the optional)."""
    return bool(HASH1_IN_BODY.search(body or ""))


def _in_span(pos: int, skip_spans: list[tuple[int, int]]) -> bool:
    return any(a <= pos < b for a, b in skip_spans)


def _sub_hash(template: str, title: str, short: str | None = None, args: list[str] | None = None,
              opt_n: int = 0) -> str:
    """Fill a heading row's prefix/suffix: #1 is the title (latex_digest's rule), #2 the short title
    when there is one, any other #k the call's argument k as the definition numbers it (`opt_n` 1
    when the definition's #1 is its optional argument), e.g. \\label{#3} of \\topicx{a}{T}{sec:t}."""
    if not template:
        return ""

    def fill(m: re.Match) -> str:
        k = int(m.group(1))
        if k == 1:
            return title
        if k == 2 and short is not None:
            return short
        idx = k - 1 - opt_n
        return args[idx] if args and 0 <= idx < len(args) else m.group(0)
    return re.sub(r"#([1-9])", fill, template)


def _standard_rows(body: str, skip_spans: list[tuple[int, int]] | None = None) -> list[dict]:
    """Today's find_headings loop: same regex, same read_arg calls."""
    skip_spans = skip_spans or []
    rows = []
    for m in HEADING_RE.finditer(body):
        if _in_span(m.start(), skip_spans):
            continue
        short, i = read_arg(body, m.end(), optional=True)
        title, end = read_arg(body, i)
        if title is None:
            continue
        rows.append({
            "id": f"h{len(rows) + 1:02d}",
            "command": m.group(1),
            "starred": bool(m.group(2)),
            "start": m.start(),
            "end": end,
            "title": title,
            "short_title": short,
        })
    return rows


PROVIDE_RE = re.compile(r"\s*\\(?:providecommand\*?|ProvideDocumentCommand)(?![A-Za-z@])")


def _is_provide(source: str) -> bool:
    return bool(PROVIDE_RE.match(source or ""))


def _defined_before(name: str, source: str, sites: list) -> bool:
    """True when main_flat.tex defines `name` at a site before this row's own \\providecommand site."""
    norm = " ".join(source.split())
    own = next((s for s in sites if s.name == name and " ".join(s.source.split()) == norm), None)
    if own is None:
        return False
    return any(s.name == name and s.start < own.start for s in sites)


def heading_rows(flat: str, digest: dict | None) -> list[dict]:
    """Specs in effect: the 7 standard commands plus each verified heading_commands row.

    Document order: a later definition of a name replaces an earlier one after its
    offset. \\providecommand never overrides. A body definition applies only after its
    offset.
    """
    specs: list[dict] = []
    for name in HEADING_COMMANDS:
        specs.append({
            "name": name, "produces": name, "starred": True, "star_from_call": True,
            "title_arg": True, "title_arg_n": 1, "short_arg": True, "fixed_title": "", "title_after_call": False,
            "nargs": 1, "default": None, "prefix": "", "suffix": "", "runs_appendix": False,
            "via": None, "from_offset": 0, "origin": "standard",
        })
    if not digest:
        return specs
    _, _, body_off = split_document(flat) if flat else ("", "", 0)
    sites = []
    if flat:
        try:
            from latex_digest import locate_sites  # noqa: PLC0415
            sites = locate_sites(flat, "main_flat.tex")
        except Exception:
            sites = []
    seen_author: set[str] = set()
    for raw in digest.get("heading_commands") or []:
        name = raw.get("name") or ""
        if not name:
            continue
        origin = raw.get("origin") or ""
        # heading rows have no `kind` field: \providecommand is read from the verified source.
        # It has no effect when the name already exists: a standard heading, an earlier author
        # heading row, or an earlier definition site of the same name in main_flat.tex.
        if origin != "class-knowledge" and _is_provide(raw.get("source") or ""):
            if name in HEADING_COMMANDS or name in seen_author or _defined_before(name, raw.get("source") or "", sites):
                continue
        produces = raw.get("produces") or "section"
        if produces == "new-level":
            lvl = raw.get("startsection_level")
            produces = LEVEL_FROM_STARTSECTION.get(int(lvl), "subparagraph") if lvl is not None else "subparagraph"
        loc = raw.get("location") or ""
        from_off = 0
        if "body" in loc and sites:
            src = raw.get("source") or ""
            for s in sites:
                if s.name == name and (not src or s.source == src):
                    from_off = max(0, s.end - body_off)
                    break
        nargs = int(raw.get("nargs") or 0)
        title_after = bool(raw.get("title_after_call")) or (
            nargs == 0 and not raw.get("fixed_title") and not raw.get("title_arg")
        )
        specs.append({
            "name": name, "produces": produces,
            "starred": bool(raw.get("starred")), "star_from_call": bool(raw.get("star_from_call", True)),
            "title_arg": bool(raw.get("title_arg", True)),
            "title_arg_n": int(raw.get("title_arg_n") or 1),
            "short_arg": bool(raw.get("short_arg")),
            "fixed_title": raw.get("fixed_title") or "", "title_after_call": title_after,
            "nargs": nargs, "default": raw.get("default"),
            "prefix": raw.get("prefix") or "", "suffix": raw.get("suffix") or "",
            "runs_appendix": bool(raw.get("runs_appendix")), "via": name,
            "from_offset": from_off, "origin": origin, "source": raw.get("source") or "",
            "def_body": definition_body(digest, raw),
        })
        seen_author.add(name)
    return specs


def skip_spans_for_body(flat: str, digest: dict | None, body: str) -> list[tuple[int, int]]:
    """Locator sites inside the body, converted to body offsets."""
    if not digest or not flat:
        return []
    from latex_digest import locate_sites  # noqa: PLC0415
    _, _, body_off = split_document(flat)
    spans: list[tuple[int, int]] = []
    body_end = body_off + len(body)
    for s in locate_sites(flat, "main_flat.tex"):
        if body_off <= s.start < body_end:
            spans.append((s.start - body_off, s.end - body_off))
    return spans


def skip_spans_for_text(text: str, digest: dict | None) -> list[tuple[int, int]]:
    """Locator sites re-located on an arbitrary text (same-text rule)."""
    if not digest:
        return []
    from latex_digest import locate_sites  # noqa: PLC0415
    dummy = "\\begin{document}\n" + text + "\n\\end{document}"
    _, _, body_off = split_document(dummy)
    spans: list[tuple[int, int]] = []
    body_end = body_off + len(text)
    for s in locate_sites(dummy, "main_flat.tex"):
        if body_off <= s.start < body_end:
            spans.append((s.start - body_off, s.end - body_off))
    return spans


def _spec_in_effect(specs: list[dict], name: str, pos: int) -> dict | None:
    found = None
    for sp in specs:
        if sp["name"] != name:
            continue
        if sp.get("from_offset", 0) > pos:
            continue
        found = sp
    return found


def _skip_mandatory(body: str, i: int, n: int, into: list[str] | None = None) -> int | None:
    """Index after n more mandatory arguments at i (TeX takes an unbraced token too), or None.
    The arguments read are appended to `into`."""
    for _ in range(max(0, n)):
        arg, i = read_arg(body, i)
        if arg is None:
            return None
        if into is not None:
            into.append(arg)
    return i


def find_heading_calls(body: str, specs: list[dict], *, skip_spans: list[tuple[int, int]] | None = None) -> list[dict]:
    """One row per heading in source order. Literal standard headings use today's regex and read_arg."""
    skip_spans = skip_spans or []
    author = [sp for sp in specs if sp.get("via")]
    if not author:
        return _standard_rows(body, skip_spans)

    rows = _standard_rows(body, skip_spans)
    names = sorted({sp["name"] for sp in author}, key=len, reverse=True)
    pat = re.compile(r"\\(" + "|".join(re.escape(n) for n in names) + r")(\*?)(?![A-Za-z@])")
    extra: list[dict] = []
    unlocated: list[str] = []
    for m in pat.finditer(body):
        if _in_span(m.start(), skip_spans):
            continue
        name = m.group(1)
        spec = _spec_in_effect(specs, name, m.start())
        if spec is None or not spec.get("via"):
            continue
        starred_tok = bool(m.group(2))
        i = m.end()
        short = None
        call_args: list[str] = []  # the call's mandatory arguments, in order
        title = spec.get("fixed_title") or ""
        end = i
        try:
            # Consume a declared optional argument even when it is not a heading
            # short title (short_arg false; e.g. \providecommand{\topic}[2][]{\section{#2}}).
            has_optional = bool(spec.get("short_arg")) or spec.get("default") is not None
            # mandatory arguments of an author wrapper (\\newcommand[n][default]: the optional is one of n)
            opt_n = 1 if spec.get("default") is not None else 0
            mand = max(0, int(spec.get("nargs") or 0) - opt_n)
            optional_arg = None
            # Excuse [..] only when #1 is absent from the verified replacement
            # (it is not printed). If the body prints #1, the optional still counts.
            unused_optional = has_optional and not hash1_in_body(spec.get("def_body") or "")
            if spec.get("title_after_call"):
                if has_optional:
                    opt, i = read_arg(body, i, optional=True)
                    if spec.get("short_arg"):
                        short = opt
                    elif unused_optional:
                        optional_arg = opt
                title, end = read_arg(body, i)
                if title is None:
                    unlocated.append(name)
                    continue
            elif spec.get("fixed_title") and not spec.get("title_arg"):
                if has_optional:
                    _opt, i = read_arg(body, i, optional=True)
                end = _skip_mandatory(body, i, mand, call_args)
                if end is None:
                    unlocated.append(name)
                    continue
                title = spec["fixed_title"]
            else:
                if has_optional:
                    opt, i = read_arg(body, i, optional=True)
                    if spec.get("short_arg"):
                        short = opt
                    elif unused_optional:
                        optional_arg = opt
                if spec.get("title_arg", True):
                    n_title = max(1, int(spec.get("title_arg_n") or 1))
                    skip_fail = False
                    for _ in range(n_title - 1):
                        skipped, i = read_arg(body, i)
                        if skipped is None:
                            unlocated.append(name)
                            skip_fail = True
                            break
                        call_args.append(skipped)
                    if skip_fail:
                        continue
                    title, end = read_arg(body, i)
                    if title is None:
                        unlocated.append(name)
                        continue
                    # arguments after the title belong to the call, not to the body text
                    call_args.append(title)
                    end = _skip_mandatory(body, end, mand - n_title, call_args)
                    if end is None:
                        unlocated.append(name)
                        continue
                else:
                    end = _skip_mandatory(body, i, mand, call_args)
                    if end is None:
                        unlocated.append(name)
                        continue
                    title = spec.get("fixed_title") or ""
        except Exception:
            unlocated.append(name)
            continue
        produces = spec.get("produces") or name
        starred = starred_tok if spec.get("star_from_call", True) else bool(spec.get("starred"))
        extra.append({
            "command": produces if produces in HEADING_COMMANDS else produces,
            "starred": starred,
            "start": m.start(),
            "end": end,
            "title": title or "",
            "short_title": short,
            "optional_arg": optional_arg,
            "via": spec.get("via"),
            "prefix": _sub_hash(spec.get("prefix") or "", title or "", short, call_args, opt_n),
            "suffix": _sub_hash(spec.get("suffix") or "", title or "", short, call_args, opt_n),
            "runs_appendix": bool(spec.get("runs_appendix")),
        })
    # drop a standard row that sits inside an author-command call span
    extra_spans = [(r["start"], r["end"]) for r in extra]
    kept = [r for r in rows if not any(a <= r["start"] < b for a, b in extra_spans)]
    all_rows = kept + extra
    all_rows.sort(key=lambda r: r["start"])
    for i, r in enumerate(all_rows):
        r["id"] = f"h{i + 1:02d}"
    if unlocated:
        all_rows.append({"unlocated": sorted(set(unlocated))})
    return all_rows


def command_rows(rows: list[dict]) -> list[dict]:
    return [r for r in rows if "command" in r]


def short_arg_spans(text: str, rows: list[dict]) -> list[tuple[int, int]]:
    """Spans of optional [..] after the call token (command name and star).

    Finder rows are not modified. Covers heading short titles and unused
    optional arguments (#1 absent from the verified macro body).
    """
    spans: list[tuple[int, int]] = []
    for r in rows:
        if "command" not in r:
            continue
        if r.get("short_title") is None and r.get("optional_arg") is None:
            continue
        start = r.get("start")
        if start is None or start < 0 or start >= len(text):
            continue
        m = re.match(r"\\[A-Za-z@]+(\*)?", text[start:])
        if not m:
            continue
        i = start + m.end()
        short, end = read_arg(text, i, optional=True)
        if short is None:
            continue
        brack = skip_ws(text, i)
        if brack < len(text) and text[brack] == "[":
            spans.append((brack, end))
    return spans


def short_title_excuses(rows: list[dict]) -> list[dict]:
    """words-check excuses for optional heading [..] that never appear in JATS."""
    out = []
    for r in rows:
        if "command" not in r:
            continue
        text = r.get("short_title")
        unused = False
        if text is None:
            text = r.get("optional_arg")
            unused = True
        if text is None:
            continue
        cmd = r.get("via") or r.get("command")
        reason = (
            f"unused optional argument of \\{cmd}: not printed in the body"
            if unused else
            f"optional short title of \\{cmd}: table of contents / running head only"
        )
        out.append({
            "stage": "headings",
            "text": text,
            "reason": reason,
        })
    return out


def dead_positions(text: str, positions: list[int]) -> set[int]:
    """The positions that lie in text LaTeX never typesets (\\iffalse ... \\fi, a comment
    environment): one drop_dead_code pass with a probe at each position."""
    from src import conditionals  # noqa: PLC0415
    if not positions or not (re.search(r"\\iffalse|\\begin\s*\{comment\}", text) or conditionals.active()):
        return set()
    out, last = [], 0
    for n, pos in enumerate(sorted(set(positions))):
        out.append(text[last:pos] + f"\x00HPROBE{n}\x00")
        last = pos
    kept = drop_dead_code("".join(out) + text[last:])
    return {pos for n, pos in enumerate(sorted(set(positions))) if f"\x00HPROBE{n}\x00" not in kept}


def drop_dead_headings(rows: list[dict], body: str) -> list[dict]:
    """A heading inside \\iffalse / a comment environment is never printed: it is not a heading
    of the paper (structure would number it, and every later number would shift). Ids are
    renumbered only when one is dropped."""
    dead = dead_positions(body, [r["start"] for r in rows if "command" in r])
    if not dead:
        return rows
    kept = [r for r in rows if "command" not in r or r["start"] not in dead]
    n = 0
    for r in kept:
        if "command" in r:
            n += 1
            r["id"] = f"h{n:02d}"
    return kept


def find_headings(body: str, digest: dict | None = None, *, flat: str | None = None) -> list[dict]:
    """Drop-in for structure.find_headings: identical rows when digest has no heading_commands.
    Headings in dead code (\\iffalse, comment environment) are left out."""
    hcmds = (digest or {}).get("heading_commands") or []
    if not hcmds:
        return drop_dead_headings(_standard_rows(body), body)
    dummy = flat or ("\\begin{document}\n" + body + "\n\\end{document}")
    specs = heading_rows(dummy, digest)
    skip = skip_spans_for_body(dummy, digest, body) if dummy else skip_spans_for_text(body, digest)
    return drop_dead_headings(command_rows(find_heading_calls(body, specs, skip_spans=skip)), body)
