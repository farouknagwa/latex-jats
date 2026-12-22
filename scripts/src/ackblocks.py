r"""A heading-less acknowledgements / funding environment becomes a JATS <ack> (DIGEST_V5_DESIGN.md, "Roles consumed").

Some papers print their thanks in an environment of their own, with no heading the structure stage could mark as
role "ack":

    \newenvironment{thanksblock}{\par\noindent\textbf{Thanks.}\ }{\par}
    ...
    \begin{thanksblock} We thank the reviewers. \end{thanksblock}

The facts stage may call such an environment `back_block` (part ack or funding). For a name from a package or
class that was already enough (src/facts.py `back_block_names`: `front` reads its text for the funding statement,
the order check cuts it from the main stream). For a name the ARCHIVE defines it is not: a mislabelled local
environment must never move text out of the body. So a local row is used only when CODE verifies it here:

  1. the environment is defined in the paper (`\newenvironment` and its relatives, in the flat file or a file of
     the archive);
  2. it is called, outside every other environment, and the call holds words (`tex_text`);
  3. (PDF witness) those words are printed by the paper's own PDF, in order (`facts.pdf_word_stream`).

A row that fails is not used and ONE `facts:` line says why (the usual once per paper per run). `unknown` and a
missing row defer: nothing changes.

What a verified name does, in three places that must agree on the same blocks (`blocks`, top-level calls only):

  * normalize wraps each call in `\begin{jatsack} .. \end{jatsack}` BEFORE it expands the environment, pandoc reads
    that as `Div.jatsack`, and the walker (jats_walk) writes the Div's content as an <ack> in <back> (or, inside
    an acknowledgements section the structure stage already marked, leaves it where it is). The words are in
    <ack> exactly once, not also in the body;
  * the order check (src/integrity.py) reads the same blocks from the source's printed view (`typeset.printed_flat`
    with `ack_blocks=True` wraps them the same way) and cuts them from the main stream, comparing them with <ack>
    as their own segment;
  * `front` reads their text for the funding statement (front.ack_spans), and `structure` shows the environment to
    the model as a structural marker (structure.other_markers).

Activation follows `front`. A verified name is only MOVED (wrapped for the walker, cut by the order check) once
`front` has read its text: front.json records the names whose blocks fed its acknowledgements text in
`ack_blocks`. A paper whose stored front reply did not see the block (written before this module existed) keeps
today's output and a `front --update` (one paid call) is what activates it: no switch, the data says. `verified_envs`
is code's verdict (front, structure read it); `active_envs` is verified AND consumed by front (normalize, the order
check, the walker follow it).

A call inside another environment (a figure, a minipage) is not a block: the walker only reads top-level Divs, so
every reader leaves it as it is, in the body. Nothing here calls a model; no facts, no change.
"""

from __future__ import annotations

import functools
import re
from typing import NamedTuple

from src import facts

MARK = "jatsack"          # the wrapper environment pandoc reads as Div.jatsack
BACK_PARTS = ("ack", "funding")
MARK_BEGIN = "\\begin{" + MARK + "}"
MARK_END = "\\end{" + MARK + "}"
_ENV_TOKEN = re.compile(r"\\(begin|end)\s*\{([A-Za-z@]+\*?)\}")
_DEFINES = (r"(?:re)?newenvironment|provideenvironment|(?:New|Renew|Provide|Declare)DocumentEnvironment|NewEnviron|"
            r"newtcolorbox|DeclareTColorBox|newmdenv")
WINDOW = 5                # words at each end of a block that the PDF must print, in order


class Block(NamedTuple):
    name: str
    start: int            # \begin{name}
    inner_start: int      # after \begin{name}
    inner_end: int        # \end{name}
    end: int              # after \end{name}


# ---------------------------------------------------------------------------
# Finding calls: top level only
# ---------------------------------------------------------------------------

def top_level_blocks(text: str, names) -> list[Block]:
    """Every call of one of `names` that is not inside another environment (`document` does not count), in
    order. Balanced by name; an unclosed call is not a block."""
    names = frozenset(names)
    if not names or "\\begin" not in text:
        return []
    out: list[Block] = []
    stack: list[tuple[str, int, int]] = []        # (name, begin_start, begin_end)
    for m in _ENV_TOKEN.finditer(text):
        kind, name = m.group(1), m.group(2)
        if name == "document":
            continue
        if kind == "begin":
            stack.append((name, m.start(), m.end()))
            continue
        for k in range(len(stack) - 1, -1, -1):   # close the nearest open call of that name
            if stack[k][0] == name:
                _n, b0, b1 = stack[k]
                top = k == 0
                del stack[k:]
                if top and name in names:
                    out.append(Block(name, b0, b1, m.start(), m.end()))
                break
    return out


# ---------------------------------------------------------------------------
# Verification (code's side of the model's row)
# ---------------------------------------------------------------------------

def _candidates() -> tuple[str, ...]:
    """Environments the model called `back_block` (part ack / funding) whose origin is the archive."""
    from src.digest_forms import CORE_ENVS
    return tuple(n for n in facts.names_with("back_block", "environment")
                 if (facts.row_of(n, "environment") or {}).get("origin") == "local"
                 and (facts.row_of(n, "environment") or {}).get("part") in BACK_PARTS
                 and n.rstrip("*") not in CORE_ENVS)


def verified_envs() -> tuple[str, ...]:
    """The local `back_block` environments code verified (see the module text); () without facts."""
    if not facts.has_facts():
        return ()
    return _verified_cached(facts.version(), facts.paper_id())


@functools.lru_cache(maxsize=8)
def _verified_cached(_version: int, paper_id: str | None) -> tuple[str, ...]:
    cand = _candidates()
    if not cand or not paper_id:
        return ()
    from src.common import stage_dir
    from src.texutil import split_document
    src = stage_dir(paper_id, "sources", create=False)
    flat_path = src / "main_flat.tex"
    if not flat_path.is_file():
        return ()
    flat = flat_path.read_text(encoding="utf-8", errors="replace")
    body = split_document(flat)[1]
    archive = _archive_text(src / "files")
    stream = facts.pdf_word_stream(paper_id)
    ok = []
    for n in cand:
        why = _reject_reason(n, flat, archive, body, stream)
        if why is None:
            ok.append(n)
        else:
            facts.log_once(f"facts: {n} model=back_block not used as an acknowledgements block ({why})")
    return tuple(ok)


def _archive_text(files_dir) -> str:
    """The text of the archive's .sty / .cls / .tex files (where a loaded local file may define the environment)."""
    parts = []
    if files_dir.is_dir():
        for p in sorted(files_dir.rglob("*")):
            if p.is_file() and p.suffix.lower() in (".sty", ".cls", ".tex") and p.stat().st_size < 4_000_000:
                try:
                    parts.append(p.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
    return "\n".join(parts)


def defined_in(name: str, *texts: str) -> bool:
    r"""Whether one of `texts` defines the environment: `\newenvironment{name}` and its relatives, and the xparse forms
    `\NewDocumentEnvironment` / `\DeclareDocumentEnvironment` / `\ProvideDocumentEnvironment` (the typeset view expands
    them too, src/typeset.py; test_ack_blocks pins each form)."""
    pat = re.compile(r"\\(?:" + _DEFINES + r")\*?\s*\{\s*" + re.escape(name.rstrip("*")) + r"\*?\s*\}")
    return any(pat.search(t or "") for t in texts)


def _reject_reason(name: str, flat: str, archive: str, body: str, stream) -> str | None:
    from src.texutil import tex_text
    if not defined_in(name, flat, archive):
        return "no definition of it in the paper"
    blocks = top_level_blocks(body, (name,))
    if not blocks:
        return "never called outside another environment"
    witness = None
    for b in blocks:
        words = facts.word_tokens(tex_text(body[b.inner_start:b.inner_end]))
        if not words:
            continue
        if stream is None:
            return "no PDF to prove its words"
        head, tail = words[:WINDOW], words[-WINDOW:]
        if facts._in_order(head, stream) and facts._in_order(tail, stream):
            witness = True
            break
        witness = False
    if witness is None:
        return "its calls hold no words"
    if not witness:
        return "the paper's PDF does not print its words"
    return None


# ---------------------------------------------------------------------------
# The shared reading of the blocks
# ---------------------------------------------------------------------------

def active_envs() -> tuple[str, ...]:
    """The verified local environments `front` has read (front.json `ack_blocks`): the ones the walker, normalize
    and the order check act on. () before that re-ask, so a stored paper keeps its output."""
    verified = verified_envs()
    if not verified:
        return ()
    consumed = set(_front_consumed(facts.paper_id()))
    return tuple(n for n in verified if n in consumed)


def _front_consumed(paper_id: str | None) -> list[str]:
    if not paper_id:
        return []
    import json
    from src.common import stage_dir
    path = stage_dir(paper_id, "front", create=False) / "front.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    names = data.get("ack_blocks") if isinstance(data, dict) else None
    return [n for n in names if isinstance(n, str)] if isinstance(names, list) else []


def blocks(text: str, *, active: bool = False) -> list[Block]:
    """The top-level calls of the verified local environments in `text` (the paper's body, as a stage holds it);
    `active`: only those `front` has read."""
    return top_level_blocks(text, active_envs() if active else verified_envs())


def wrap(text: str) -> str:
    r"""`text` with every call of an ACTIVE environment inside \begin{jatsack} .. \end{jatsack}; the same string when
    there is none."""
    found = blocks(text, active=True)
    if not found:
        return text
    out, pos = [], 0
    for b in found:
        out.append(text[pos:b.start])
        out.append(MARK_BEGIN + text[b.start:b.end] + MARK_END)
        pos = b.end
    out.append(text[pos:])
    return "".join(out)


def marked_spans(text: str) -> list[tuple[int, int, int, int]]:
    r"""(start, inner_start, inner_end, end) of every \begin{jatsack}..\end{jatsack} in text (not nested)."""
    out = []
    pos = 0
    while True:
        b = text.find(MARK_BEGIN, pos)
        if b < 0:
            break
        e = text.find(MARK_END, b + len(MARK_BEGIN))
        if e < 0:
            break
        out.append((b, b + len(MARK_BEGIN), e, e + len(MARK_END)))
        pos = e + len(MARK_END)
    return out

