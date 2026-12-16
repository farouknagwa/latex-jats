"""Conditionals with a known value: the one reading every stage shares (DIGEST_V5_DESIGN.md, Phase 4).

`\\newif\\ifsimlong ... \\simlongfalse` and `\\ifsimlong A \\else B \\fi` print B. Code cannot always see
that (a class option, a toggle from a local .sty, a comment environment), so the model states the value at
`\\begin{document}` (digest_counters.py), code verifies it, and `src/counters.py` hands the verified values
to this module. `texutil.drop_dead_code` (the function every stage already reads the source through) calls
`resolve()` first, so structure, front, normalize, inventory, float counters, the walker and fidelity all see
the same typeset branch. `texutil.live_text` is the name for that entry point.

Four kinds of known conditional (values from `src/counters.conditional_values()`):

  if       `\\ifX A \\else B \\fi` for a `\\newif` switch, a class option switch (`\\ifCLASSOPTIONcompsoc`) or any
           other `\\ifX` code cannot decide itself; the name includes the `if`
  toggle   etoolbox `\\iftoggle{X}{A}{B}` / `\\nottoggle{X}{A}{B}` (handled by texutil.resolve_toggles)
  env      a comment-like environment: False = its text is not typeset (the whole `\\begin{X}..\\end{X}` goes)
  defined  `\\ifdefined\\X A \\else B \\fi`

With no known value (no counters.json, a v4 digest, every value `unknown`) `active()` is False and nothing in
this module changes a byte of any text. A switch that is declared (`\\newif\\ifX`) or let (`\\let\\ifX\\iftrue`)
at the place the text mentions it is left alone, and so is a block code cannot balance.
"""

from __future__ import annotations

import re

_VALUES: dict[str, dict[str, bool]] = {"if": {}, "toggle": {}, "env": {}, "defined": {}}

_DECLARING = re.compile(r"\\(?:newif|let|def|gdef|edef|xdef|expandafter|ifx|ifcat|csname)\s*$")


def set_values(values: dict[str, dict[str, bool]] | None) -> None:
    global _VALUES
    values = values or {}
    _VALUES = {g: dict(values.get(g) or {}) for g in ("if", "toggle", "env", "defined")}


def values() -> dict[str, dict[str, bool]]:
    return _VALUES


def active() -> bool:
    return any(_VALUES.values())


def toggle_state() -> dict[str, bool]:
    return dict(_VALUES["toggle"])


def _record(drops: list | None, chunk: str, reason: str) -> None:
    if drops is not None and chunk.strip():
        from src.texutil import tex_text
        drops.append({"what": "dead-code", "text": tex_text(chunk), "reason": reason})


def _split(text: str, start_end: int):
    """(else_at, fi_at) of the conditional whose opening token ended at start_end: the first \\else at depth 1
    and the \\fi that closes it, counting nested \\if..\\fi pairs; None when the block does not balance."""
    from src.texutil import IF_RE
    depth, else_at = 1, None
    for m in IF_RE.finditer(text, start_end):
        word = m.group(0)
        if word == "\\fi":
            depth -= 1
            if depth == 0:
                return else_at, m
        elif word == "\\else":
            if depth == 1 and else_at is None:
                else_at = m
        else:
            depth += 1
    return None


def _resolve(text: str, rx: re.Pattern, value_of, reason_of, drops: list | None) -> str:
    scan = 0
    while True:
        m = rx.search(text, scan)
        if not m:
            break
        if _DECLARING.search(text[max(0, m.start() - 24):m.start()]):
            scan = m.end()
            continue
        found = _split(text, m.end())
        if found is None:
            scan = m.end()  # unbalanced: leave the source as written
            continue
        else_at, fi = found
        value = value_of(m)
        then_end = else_at.start() if else_at is not None else fi.start()
        then_part = text[m.end():then_end]
        else_part = text[else_at.end():fi.start()] if else_at is not None else ""
        keep, gone = (then_part, else_part) if value else (else_part, then_part)
        _record(drops, gone, reason_of(m, value))
        # the kept branch is read again: it may hold more of the same conditional
        text = text[:m.start()] + keep + text[fi.end():]
        scan = m.start()
    return text


def _names_rx(names, prefix: str, suffix: str = "") -> re.Pattern | None:
    names = sorted((n for n in names if n), key=len, reverse=True)
    if not names:
        return None
    return re.compile(prefix + "(" + "|".join(re.escape(n) for n in names) + ")" + r"(?![A-Za-z@])" + suffix)


def resolve(text: str, drops: list | None = None) -> str:
    """`text` with every conditional whose value is known replaced by the branch LaTeX typesets. Unchanged
    (the same string) when nothing is known or nothing in the text uses a known conditional."""
    if not active() or "\\" not in text:
        return text
    v = _VALUES
    rx = _names_rx(v["if"], r"\\")
    if rx is not None and rx.search(text):
        text = _resolve(text, rx, lambda m: v["if"][m.group(1)],
                        lambda m, val: f"\\{m.group(1)} is {'true' if val else 'false'} at \\begin{{document}}: "
                                       f"the other branch is not typeset", drops)
    rx = _names_rx(v["defined"], r"\\ifdefined\s*\\")
    if rx is not None and rx.search(text):
        text = _resolve(text, rx, lambda m: v["defined"][m.group(1)],
                        lambda m, val: f"\\{m.group(1)} is {'defined' if val else 'undefined'}: the other branch is not typeset",
                        drops)
    if v["toggle"] and "toggle" in text:
        from src.texutil import resolve_toggles
        text = resolve_toggles(text, known=v["toggle"], drops=drops)
    for name, shown in v["env"].items():
        if shown or "\\begin" not in text:
            continue
        rx = re.compile(r"\\begin\s*\{" + re.escape(name) + r"\}.*?\\end\s*\{" + re.escape(name) + r"\}", re.S)

        def gone(m: re.Match, name=name) -> str:
            _record(drops, m.group(0), f"environment {name} is not typeset (digest counters)")
            return ""
        text = rx.sub(gone, text)
    return text
