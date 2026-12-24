#!/usr/bin/env python3
"""Read the front matter: title, authors, affiliations, date, abstract, keywords.

The front matter is everything from \\begin{document} to the first body heading
(decided by `structure`), plus the preamble's \\title / \\author / \\affiliation /
\\date / \\keywords ... commands, where many classes put them. One model call
turns it into fields. The model does not write any text of its own:

* title_latex and abstract_latex must be copied verbatim from the source (they
  are converted to JATS later by the same path as the body);
* every name, e-mail, affiliation and keyword must be made of source words;
* every word of the front matter must land in some field, or in `unused` with
  a reason (e.g. a hand-made "Contents" heading) — so nothing disappears
  silently.

Output: 05_front/front.json
"""

from __future__ import annotations

import argparse
import functools
import hashlib
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from pydantic import BaseModel, ConfigDict, Field  # noqa: E402

from src.common import rel, DEFAULT_MODEL, PROJECT_ROOT, THINKING_LEVELS, need, read_json, stage_dir, write_json  # noqa: E402
from src import digest_forms, facts, typeset  # noqa: E402
from src.texutil import FRONT_COMMANDS, match_brace, printed_emails, read_arg, skip_ws, split_document, tex_text, tex_words, words, drop_dead_code  # noqa: E402
from src.integrity import classify_unused, source_captions  # noqa: E402

from src.config import thinking_for  # noqa: E402
from src.affparts import AFF_PARTS, misfiled_reason, placement_advice  # noqa: E402
STEP = "front"
DEFAULT_THINKING = thinking_for(STEP)  # scripts/config.json
FRONT_RE = re.compile(r"\\(" + "|".join(FRONT_COMMANDS) + r")\*?(?![A-Za-z])")
FRONT_TEMPLATE = r"\\(@NAMES@)\*?(?![A-Za-z])"


def front_re():
    """FRONT_RE for this paper: the static front commands plus every command the model gave role `front`
    (src/facts.py), so each of them reaches the front model."""
    return facts.compile_names(FRONT_TEMPLATE, facts.front_commands())


class Author(BaseModel):
    given_names: str
    surname: str
    suffix: str = ""
    emails: list[str] = Field(default_factory=list)
    orcid: str = Field(default="", description="ORCID iD if printed in the source, e.g. 0000-0002-1825-0097; else empty")
    aff_ids: list[str] = Field(default_factory=list, description="ids of this author's affiliations")
    corresponding: bool = False
    notes: list[str] = Field(default_factory=list, description="footnote-like remarks attached to this author (equal contribution, present address), copied from the source as plain text")


def _all_parts_required(schema: dict) -> None:
    """The model must write every part (\"\" when that kind is not printed), so it decides on each one
    instead of leaving parts out; replies are still read leniently (a missing part is \"\")."""
    schema["required"] = list(schema.get("properties", {}))


class Affiliation(BaseModel):
    model_config = ConfigDict(json_schema_extra=_all_parts_required)
    id: str = Field(description="aff1, aff2, ...")
    text: str = Field(description="the whole affiliation as printed, plain text")
    institution: str = Field("", description="the organisation's name as printed (university, institute, company); "
                             "fill it whenever an organisation is printed, even when its name holds the city")
    department: str = Field("", description="the unit inside the organisation, as printed (department, school, lab)")
    city: str = Field("", description="only the city name, as printed")
    postal_code: str = Field("", description="only the postal code, as printed")
    country: str = Field("", description="only a country's name, and only when printed")


class Unused(BaseModel):
    text: str = Field(description="front-matter text that is not article metadata, copied as plain text")
    reason: str


class Notice(BaseModel):
    text: str = Field(description="the notice copied word for word from the source, as plain text")
    kind: str = Field(description="'copyright' for a copyright line (e.g. '(c) 2017 The Authors'); "
                      "'license' for a licence or permission/reuse statement")


class Award(BaseModel):
    funder: str = Field(description="the funding body as printed, e.g. 'National Science Foundation'")
    award_ids: list[str] = Field(default_factory=list, description="grant/award numbers printed for this funder, exactly as written")


class Funding(BaseModel):
    statement: str = Field(default="", description="the sentence(s) that state funding, copied as plain text from the front matter or the acknowledgements; empty if none")
    awards: list[Award] = Field(default_factory=list)


class FrontReply(BaseModel):
    title_latex: str = Field(description="the article title, copied character for character from the source LaTeX (without the \\title{} wrapper or font commands around the whole title)")
    subtitle_latex: str = ""
    authors: list[Author]
    affiliations: list[Affiliation] = Field(default_factory=list)
    date_text: str = Field(default="", description="a date printed in the front matter, as written")
    date_iso: str = Field(default="", description="that date as YYYY-MM-DD (or YYYY-MM / YYYY) when unambiguous; else empty")
    abstract_latex: str = Field(default="", description="the abstract text copied character for character from the source LaTeX, without \\begin{abstract} and without a trailing keywords line")
    keywords_title: str = Field(default="", description="the printed lead-in of a keyword line, e.g. 'Keywords' or 'Key words'")
    keywords: list[str] = Field(default_factory=list)
    funding: Funding = Field(default_factory=Funding, description="funding stated in the front matter (\\thanks) or the ACKNOWLEDGEMENTS block; never invent")
    permissions: list[Notice] = Field(default_factory=list, description="copyright, licence and permission/reuse notices printed in the front matter, verbatim; never invent one")
    other_metadata: list[Unused] = Field(default_factory=list, description="metadata with no field above (PACS/MSC codes, running titles, received dates), text + what it is in reason")
    unused: list[Unused] = Field(default_factory=list, description="front-matter text that is not metadata (contents headings, layout words), with the reason")


def extract_title_author_notes(region: str) -> list[dict]:
    """Pull \\thanks / \\footnote from \\title and \\author args (N-11), before the model."""
    notes = []
    for cmd, scope in (("title", "title"), ("author", "author"), ("thanks", "thanks")):
        for m in re.finditer(rf"\\{cmd}(?![A-Za-z])\s*", region):
            # optional arg then required
            i = m.end()
            opt, i2 = read_arg(region, i, optional=True)
            if opt is not None:
                i = i2
            arg, j = read_arg(region, i)
            if arg is None:
                continue
            if cmd == "thanks":
                # top-level \thanks outside title/author
                text = arg.strip()
                if text:
                    notes.append({"scope": "title", "text": text, "start": m.start(), "end": j})
                continue
            # scan arg for \thanks / \footnote
            k = 0
            while True:
                mm = re.search(r"\\(thanks|footnote)\s*(?:\[[^\]]*\])?\s*\{", arg[k:])
                if not mm:
                    break
                abs_start = i + k + mm.start()  # within region? use region indices carefully
                # better: search in region[m.start():j]
                break
            sub = arg
            pos = 0
            while True:
                mm = re.search(r"\\(thanks|footnote)\s*(?:\[[^\]]*\])?\s*\{", sub[pos:])
                if not mm:
                    break
                start_in_arg = pos + mm.start()
                brace_at = pos + mm.end() - 1
                note_arg, end_in_arg = read_arg(sub, brace_at)
                if note_arg is None:
                    pos = brace_at + 1
                    continue
                text = note_arg.strip()
                if text:
                    # scope: title notes go to title-group; author thanks stay author-notes (model)
                    notes.append({
                        "scope": "title" if cmd == "title" else "author",
                        "text": text,
                        "cmd": mm.group(1),
                    })
                pos = end_in_arg
    # dedupe by normalised text, prefer title scope
    seen = set()
    out = []
    for n in notes:
        key = re.sub(r"\s+", " ", n["text"]).casefold()
        if key in seen:
            continue
        seen.add(key)
        out.append(n)
    return out


# A line the pipeline itself writes into the payload (apply_held_marking). It is an instruction
# to the model, not text of the paper: the word check must not require its words, and a reply
# that echoes it into `unused` / `other_metadata` is cleaned, not rejected. (1801.00862v3: the
# check demanded the header's words, `unused` refused them as no allowed excuse class, so no
# reply could pass: rejected 4 times.)
HELD_HEADER = "HELD NOTES (already extracted; do not put in other_metadata or unused):"
_HELD_HEADER_RE = re.compile(r"\s+".join(re.escape(w) for w in HELD_HEADER.split()))


def strip_held_header(text: str) -> str:
    """`text` without the pipeline's HELD NOTES header line (the notes listed under it stay)."""
    return _HELD_HEADER_RE.sub(" ", text)


def drop_held_header_echo(reply) -> None:
    """Remove the header (or a piece of >= 3 of its words) from `unused` and `other_metadata`
    items; an item left with no words is dropped. Nothing else is touched."""
    header_words = re.findall(r"\w+", HELD_HEADER.casefold())

    def is_piece(text: str) -> bool:
        w = re.findall(r"\w+", text.casefold())
        return len(w) >= 3 and any(w == header_words[i:i + len(w)] for i in range(len(header_words) - len(w) + 1))

    for name in ("unused", "other_metadata"):
        kept = []
        for item in getattr(reply, name):
            text = _HELD_HEADER_RE.sub(" ", item.text)
            if text != item.text:
                item.text = " ".join(text.split())
            if not re.search(r"\w", item.text) or is_piece(item.text):
                continue
            kept.append(item)
        setattr(reply, name, kept)


def apply_held_marking(region: str, notes: list[dict]) -> str:
    """Strip extracted title-scope note commands and append a HELD NOTES block (N-11)."""
    title_notes = [n for n in notes if n.get("scope") == "title"]
    if not title_notes:
        return region
    # Remove \thanks{...} / \footnote{...} inside \title{...} only
    def strip_in_title(m: re.Match) -> str:
        head, arg, tail_brace = m.group(1), m.group(2), m.group(3)
        # remove thanks/footnote commands from title arg
        def drop_note(mm: re.Match) -> str:
            return ""
        cleaned = re.sub(
            r"\\(?:thanks|footnote)\s*(?:\[[^\]]*\])?\s*\{([^{}]*(?:\{[^{}]*\}[^{}]*)*)\}",
            drop_note, arg)
        return head + cleaned + tail_brace
    # crude but works for non-nested brace title args; fall back to read_arg rewrite
    out = []
    i = 0
    for m in re.finditer(r"\\title(?![A-Za-z])\s*", region):
        out.append(region[i:m.start()])
        j = m.end()
        opt, j2 = read_arg(region, j, optional=True)
        start_arg = j if opt is None else j2
        if opt is not None:
            out.append(region[m.start():start_arg])
        else:
            out.append(region[m.start():m.end()])
            start_arg = m.end()
        arg, end = read_arg(region, start_arg)
        if arg is None:
            out.append(region[start_arg:start_arg + 1] if start_arg < len(region) else "")
            i = start_arg
            continue
        # strip note commands from arg using iterative read_arg
        cleaned = []
        pos = 0
        while pos < len(arg):
            mm = re.search(r"\\(?:thanks|footnote)\s*(?:\[[^\]]*\])?\s*\{", arg[pos:])
            if not mm:
                cleaned.append(arg[pos:])
                break
            cleaned.append(arg[pos:pos + mm.start()])
            brace = pos + mm.end() - 1
            _note, note_end = read_arg(arg, brace)
            pos = note_end if note_end else brace + 1
        new_arg = "".join(cleaned)
        # rebuild \title{new_arg} — preserve optional already written
        # we already wrote up to start_arg which includes opening of arg? read_arg starts at '{'
        # start_arg points at '{'; reconstruct
        out.append("{" + new_arg + "}")
        i = end
    out.append(region[i:])
    region2 = "".join(out)
    block = "\n\n" + HELD_HEADER + "\n"
    block += "\n".join(f"- {n['text']}" for n in title_notes)
    return region2 + block


TITLE_COMMANDS = ("title", "subtitle")
AUTHOR_COMMANDS = ("author",)   # expanded only when the argument calls a macro the paper defines (owner decision 2026-12-24)


def _calls_paper_macro(arg: str, flat: str, tables) -> bool:
    """The argument calls a command the paper itself defines (`\\author{\\auth}`): the only author text the typeset view
    expands (a plain `\\author{A. Smith\\thanks{..}\\and ..}` is sent as written, as before)."""
    names = set(re.findall(r"\\([A-Za-z@]+)", arg))
    if not names:
        return False
    table = (tables or typeset.front_table(flat))[0]
    return any(n in table for n in names)


_DEFINITION_RE = re.compile(r"\\(?:re)?newcommand\*?\s*\{?\\[A-Za-z@]+\}?|\\(?:Declare|New|Provide)(?:Robust|Document|ExpandableDocument)Command\*?\s*\{?\\[A-Za-z@]+\}?|\\def\s*\\[A-Za-z@]+")


def _definition_spans(preamble: str) -> list[tuple[int, int]]:
    """Where the preamble's macro definitions run (`\\newcommand{\\leadauthors}{.. \\thanks{..}}`): a front command written
    inside one is part of the macro's text, not a front command of the paper (the call site carries it)."""
    spans = []
    for m in _DEFINITION_RE.finditer(preamble):
        i, end = m.end(), m.end()
        while i < len(preamble):
            k = skip_ws(preamble, i)
            if k >= len(preamble) or preamble[k] not in "[{#":
                break
            if preamble[k] == "#":                    # \def\x#1#2{..}
                i = k + 2
                continue
            arg, e = read_arg(preamble, k, optional=preamble[k] == "[")
            if arg is None:
                break
            i = e
            end = e
        spans.append((m.start(), end))
    return spans


def front_source(flat: str, structure: dict, keep_nested: bool = False,
                 apply_deadcode: bool = True, apply_held: bool = True, expand_title: bool = True) -> dict:
    """Preamble front-matter commands and the body region up to the first heading.

    A command whose start sits inside an already captured command is skipped
    (a ``\\thanks`` nested in ``\\author{...}`` is sent once, with its parent).
    ``keep_nested=True`` reproduces the older list that listed nested commands
    again; used only to recognise a logged payload built before this skip.
    ``apply_deadcode`` (FIX-10) and ``apply_held`` (N-11) default on for today's
    payload; legacy variants rebuild with them off for the composed adapt.
    ``expand_title`` (REVIEW_2026-12-14 e2) sends a \\title / \\subtitle written through the paper's own macro
    as the typeset view prints it; off, the argument is as written (the payload built before, for the adapt).
    """
    preamble, body, body_offset = split_document(flat)
    first = structure.get("first_body_heading")
    end = next((h["start"] for h in structure.get("headings", []) if h["id"] == first), None)
    if end is None:
        # no headings: front matter runs to the end of the abstract or of \maketitle
        m = re.search(r"\\end\s*\{abstract\}", body) or re.search(r"\\maketitle", body)
        end = m.end() if m else 0
    region = body[:end]
    if apply_deadcode:
        region = drop_dead_code(region)
    notes = extract_title_author_notes(region)
    if apply_held:
        region = apply_held_marking(region, notes)
    commands = []
    title_args: list[tuple[str, str]] = []   # (the title as written, as the typeset view prints it)
    cursor = 0
    tables = None
    in_definitions = _definition_spans(preamble)
    for m in front_re().finditer(preamble):
        if not keep_nested and m.start() < cursor:
            continue
        if any(a <= m.start() < b for a, b in in_definitions):
            continue
        i = m.end()
        opt, i = read_arg(preamble, i, optional=True)
        arg, j = read_arg(preamble, i)
        if arg is not None:
            n_args = facts.front_content_arg(m.group(1))  # 1 for every static command; a model command may have its text later
            shown = None
            name_cf = m.group(1).casefold()
            if expand_title and n_args == 1 and (name_cf in TITLE_COMMANDS and "\\" in arg or name_cf in AUTHOR_COMMANDS
                                                 and "\\" in arg and _calls_paper_macro(arg, flat, tables)):
                # a title written through the paper's own macro (\title{\mytitle}, \title{\papertitle\thanks{..}}): the
                # model reads what the macro prints, the typeset view's expansion of the argument (REVIEW_2026-12-14
                # e2); the text as written when the argument calls no printing macro / environment
                if tables is None:
                    tables = typeset.front_table(flat)
                at = skip_ws(preamble, i)
                new = typeset.printed_body(arg, tables[0], tables[1], defs_text=flat)
                if new != arg and preamble[at:at + 1] == "{":
                    shown = preamble[m.start():at + 1] + new + preamble[j - 1:j]
                    if name_cf in TITLE_COMMANDS:
                        title_args.append((arg, new))
            for _ in range(n_args - 1):
                _opt, i = read_arg(preamble, j, optional=True)
                nxt, k = read_arg(preamble, i)
                if nxt is None:
                    break
                j = k
            commands.append(shown if shown is not None else preamble[m.start():j])
            cursor = max(cursor, j)
    return {"region": region, "region_end": end, "preamble_commands": commands,
            "title_notes": [n for n in notes if n.get("scope") == "title"],
            **({"title_args": title_args} if title_args else {})}   # only a title written through a macro has them



def front_payload(paper_id: str, src: dict, ack: str) -> str:
    """The text sent to the front model for this source snapshot."""
    return (
        f"arXiv id: {paper_id}\n\n"
        "PREAMBLE FRONT-MATTER COMMANDS:\n" + ("\n".join(src["preamble_commands"]) or "(none)")
        + "\n\nFRONT MATTER (from \\begin{document} to the first body heading):\n" + src["region"]
        + ("\n\nACKNOWLEDGEMENTS (read only for `funding`; its words stay in the body, do not account for them):\n" + ack if ack else "")
    )


def make_front_dedupe_adapt(text: str, nested_payload: str):
    """Reuse a logged front reply whose payload differs only by nested commands.

    Returns the reply text only when ``new_payload`` is the payload built today
    (``text``) and the logged payload is the keep_nested snapshot.
    """
    def front_dedupe_adapt(old_payload, new_payload, reply_text):
        # replay() rstrips the logged payload; compare without a trailing newline
        if new_payload.rstrip("\n") != text.rstrip("\n"):
            return None
        if old_payload.rstrip("\n") != nested_payload.rstrip("\n"):
            return None
        return reply_text
    return front_dedupe_adapt


def _dead_code_removed_spans(before: str, after: str) -> list[str]:
    """Text that drop_dead_code removed (best-effort contiguous chunks)."""
    if before == after:
        return []
    # approximate: anything in before that is not a contiguous subsequence of after
    # use the drop_dead_code drops list when available
    return []


def make_front_deadcode_adapt(removed_texts: list[str]):
    """Drop unused entries whose text lies wholly inside removed dead code (FIX-10)."""
    norms = [re.sub(r"\s+", " ", t).casefold() for t in removed_texts if t.strip()]

    def adapt_reply(reply_text: str) -> str:
        import json
        data = json.loads(reply_text)
        unused = data.get("unused") or []
        kept = []
        for u in unused:
            text = u.get("text") if isinstance(u, dict) else str(u)
            n = re.sub(r"\s+", " ", text or "").casefold()
            if n and any(n in r or r in n for r in norms):
                continue
            kept.append(u)
        data["unused"] = kept
        return json.dumps(data, ensure_ascii=False)

    return adapt_reply


def make_front_held_adapt(title_notes: list[dict]):
    """Drop other_metadata entries that equal an extracted title note (N-11)."""
    from src.bibtex import latex_to_text as _latex_to_text

    def _norm(s: str) -> str:
        return re.sub(r"\s+", " ", _latex_to_text(s or "")).casefold()

    norms = {_norm(n["text"]) for n in title_notes if n.get("text")}

    def adapt_reply(reply_text: str) -> str:
        import json
        data = json.loads(reply_text)
        meta = data.get("other_metadata") or []
        kept = []
        for u in meta:
            text = u.get("text") if isinstance(u, dict) else str(u)
            if _norm(text) in norms:
                continue
            kept.append(u)
        data["other_metadata"] = kept
        return json.dumps(data, ensure_ascii=False)

    return adapt_reply


def make_composed_front_adapt(paper_id: str, flat: str, structure: dict, ack: str,
                              today_payload: str, title_notes: list[dict]):
    """Rebuild legacy payload variants; match logged request; transform reply
    dedupe → deadcode → held (FIX-10 + N-11 composed adapt).
    """
    variants: dict[str, tuple] = {}
    removed_by_deadcode: list[str] = []
    # capture dead-code removals once from the unfiltered region
    base = front_source(flat, structure, keep_nested=False, apply_deadcode=False, apply_held=False)
    dead = front_source(flat, structure, keep_nested=False, apply_deadcode=True, apply_held=False)
    if base["region"] != dead["region"]:
        # collect comment/iffalse chunks via drop_dead_code drops list
        drops = []
        drop_dead_code(base["region"], drops=drops)
        removed_by_deadcode = [d if isinstance(d, str) else (d.get("text") or "") for d in drops]
        if not removed_by_deadcode and base["region"]:
            # fallback: whole before/after diff not needed; store full before for containment
            removed_by_deadcode = [base["region"]]

    # expand_title False first: a payload that is the same with and without the title expansion (no macro in the
    # title) keeps the entry it always had; a logged request that sent `\\title{\\mytitle}` as written is matched too
    for expand_title in (False, True):
        for keep_nested in (False, True):
            for deadcode in (False, True):
                for held in (False, True):
                    src = front_source(flat, structure, keep_nested=keep_nested,
                                       apply_deadcode=deadcode, apply_held=held, expand_title=expand_title)
                    payload = front_payload(paper_id, src, ack)
                    variants[payload.rstrip("\n")] = (keep_nested, deadcode, held)

    deadcode_xform = make_front_deadcode_adapt(removed_by_deadcode)
    held_xform = make_front_held_adapt(title_notes)

    def composed(old_payload, new_payload, reply_text):
        if new_payload.rstrip("\n") != today_payload.rstrip("\n"):
            return None
        key = old_payload.rstrip("\n")
        if key not in variants:
            return None
        keep_nested, deadcode, held = variants[key]
        # Transform order: dedupe (noop on reply — nested only affects payload match)
        # → deadcode → held. Apply only the transforms for features the legacy lacked.
        out = reply_text
        if not deadcode:
            out = deadcode_xform(out)
        if not held:
            out = held_xform(out)
        return out

    return composed




# Where the acknowledgements are (funding is often stated only there). `structure`
# already decided which headings are acknowledgements (role "ack", at any level:
# \subsubsection*{Acknowledgments} in 1406.2661); without one, any sectioning
# command titled Acknowledg(e)ment(s) / Funding, an acknowledgements environment,
# or else a run-in head ({\bf Acknowledgements.}, \emph{Acknowledgements:}, \acks).
SECTION_RANK = {"part": 0, "chapter": 1, "section": 2, "subsection": 3, "subsubsection": 4,
                "paragraph": 5, "subparagraph": 6}
ACK_WORDS = r"(?:Ack?nowled?g(?:e)?m?ents?|Acknowlegements?|Funding(?:\s+(?:information|sources?|statement))?)"
ACK_HEAD_RE = re.compile(r"\\(part|chapter|section|subsection|subsubsection|paragraph|subparagraph)\*?\s*(?:\[[^\]]*\])?\s*\{\s*"
                         + ACK_WORDS + r"\s*[.:]?\s*\}", re.I)
ACK_ENV_RE = re.compile(r"\\begin\s*\{(acknowledg\w*|acks?|funding)\}", re.I)
ACK_RUNIN_RE = re.compile(r"\\(?:emph|textbf|textit|textsc|textsf)\s*\{\s*" + ACK_WORDS + r"\s*[.:]?\s*\}"
                          r"|\{\s*\\(?:bf|it|em|sc|bfseries|itshape|scshape)\s+" + ACK_WORDS + r"\s*[.:]?\s*\}"
                          r"|^[ \t]*\\(?:acknowledgments|acknowledgements|acks)(?![A-Za-z])", re.I | re.M)


def _ack_names_alt(names) -> str:
    return "|".join(re.escape(n) for n in names)


@functools.lru_cache(maxsize=16)
def _ack_patterns(envs: tuple[str, ...], cmds: tuple[str, ...], bibs: tuple[str, ...] = ()):
    """(ACK_ENV_RE, ACK_RUNIN_RE, ACK_END) with the model's verified back_block names added (and its bibliography
    environments, which end an acknowledgements block as thebibliography does). With none these are the module's
    own static patterns (the very same objects)."""
    if not envs and not cmds and not bibs:
        return ACK_ENV_RE, ACK_RUNIN_RE, ACK_END
    env_re = ACK_ENV_RE
    end_re = ACK_END
    runin_re = ACK_RUNIN_RE
    if envs:
        alt = _ack_names_alt(envs)
        env_re = re.compile(ACK_ENV_RE.pattern[:-3] + "|" + alt + r")\}", re.I)
        end_re = re.compile(end_re.pattern + r"|\\end\s*\{(?:" + alt + r")\}", re.I)
    if bibs:
        end_re = re.compile(end_re.pattern + r"|\\begin\s*\{(?:" + _ack_names_alt(bibs) + r")\}", re.I)
    if cmds:
        alt = _ack_names_alt(cmds)
        runin_re = re.compile(ACK_RUNIN_RE.pattern + r"|^[ \t]*\\(?:" + alt + r")(?![A-Za-z@])", re.I | re.M)
    return env_re, runin_re, end_re


def _facts_ack_names() -> tuple[tuple[str, ...], tuple[str, ...], tuple[str, ...]]:
    """(environments, commands) the model's verified `back_block` rows with part ack or funding name (src/facts.py);
    the static names are not repeated. Both empty without facts."""
    from src import facts
    names = facts.back_block_names()
    static_env = re.compile(r"acknowledg\w*|acks?|funding", re.I)
    envs = tuple(n for n in names["environment"] if not static_env.fullmatch(n))
    cmds = tuple(n for n in names["command"] if n not in ("acknowledgments", "acknowledgements", "acks"))
    bibs = tuple(n for n in facts.bibliography_envs() if n != "thebibliography")
    return envs, cmds, bibs


def ack_env_re() -> re.Pattern:
    """ACK_ENV_RE for this paper: acknowledgements/funding environments, plus the model's verified back_block ones."""
    return _ack_patterns(*_facts_ack_names())[0]


def ack_runin_re() -> re.Pattern:
    return _ack_patterns(*_facts_ack_names())[1]


def ack_end_re() -> re.Pattern:
    return _ack_patterns(*_facts_ack_names())[2]


SECTIONING_RE = re.compile(r"\\(part|chapter|section|subsection|subsubsection|paragraph|subparagraph)(?![A-Za-z])\*?\s*[\[{]")
# what ends acknowledgements whatever their level
ACK_END = re.compile(r"\\(?:appendix|bibliography(?:style)?|printbibliography|backmatter)(?![A-Za-z])"
                     r"|\\begin\s*\{(?:thebibliography|appendix|appendices)\}"
                     r"|\\end\s*\{(?:acknowledg\w*|acks?|funding)\}|\\end\s*\{document\}", re.I)
# layout around the block ({\small ... \clearpage, \addcontentsline{toc}{section}{..},
# \renewcommand{\thesection}{APPENDIX A}) is not acknowledgement text
ACK_LAYOUT_WORDS = ("clearpage", "newpage", "cleardoublepage", "pagebreak", "medskip", "bigskip", "smallskip",
                    "noindent", "par", "vfill", "hfill", "small", "footnotesize", "scriptsize", "normalsize",
                    "begingroup", "endgroup", "centering", "phantomsection")
ACK_LAYOUT_ARGS = {"vspace": 1, "vskip": 0, "addcontentsline": 3, "renewcommand": 2, "setcounter": 2,
                   "addtocounter": 2, "label": 1, "thispagestyle": 1, "pagestyle": 1}
_LAYOUT_CMD = re.compile(r"\\(" + "|".join(ACK_LAYOUT_WORDS + tuple(ACK_LAYOUT_ARGS)) + r")(?![A-Za-z])\*?")


def _layout_end(text: str, m: re.Match) -> int | None:
    """End of the layout command matched at m (with its arguments), or None if an
    argument is cut off by the end of the text (\\renewcommand{\\thesection}{APPENDIX A)."""
    name, i = m.group(1), m.end()
    if name == "vskip":
        k = re.match(r"\s*-?[\d.]+\s*[a-z]{2}", text[i:])
        return i + (k.end() if k else 0)
    for _ in range(ACK_LAYOUT_ARGS.get(name, 0)):
        j = i
        while j < len(text) and text[j].isspace():
            j += 1
        if j < len(text) and text[j] == "{" and match_brace(text, j) < 0:
            return None
        _, i = read_arg(text, i)
    return i


def trim_layout(text: str) -> str:
    """The acknowledgements without the layout commands and stray braces at their two ends."""
    prev = None
    while text != prev:
        prev = text
        text = text.strip()
        m = _LAYOUT_CMD.match(text)  # leading
        if m:
            end = _layout_end(text, m)
            text = text[end:] if end is not None else ""
            continue
        for m in reversed(list(_LAYOUT_CMD.finditer(text))):  # trailing: nothing printed after it
            end = _layout_end(text, m)
            if end is None or not text[end:].strip(" \t\n{}"):
                text = text[:m.start()]
                break
        if text.startswith("{") and match_brace(text, 0) == len(text) - 1:  # \acks{...}
            text = text[1:-1]
            continue
        if text.count("{") != text.count("}"):  # a brace whose partner lies outside the block
            if text.endswith("{") or (text.endswith("}") and text.count("}") > text.count("{")):
                text = text[:-1]
            elif text.startswith("}") or (text.startswith("{") and text.count("{") > text.count("}")):
                text = text[1:]
    return text.strip()


def _ack_end(body: str, start: int, rank: int, run_in: bool = False, *, heading_rows: list | None = None) -> int:
    """Where an acknowledgements block from `start` stops: the next heading of the same or a
    higher level, the appendix, the bibliography or the end of the environment / document;
    a run-in head's block also stops at its paragraph's end."""
    stop = len(body)
    m = ack_end_re().search(body, start)
    if m:
        stop = m.start()
    if heading_rows is not None:
        for h in heading_rows:
            if h.get("start", -1) >= start and h["start"] < stop:
                if SECTION_RANK.get(h.get("command") or "", 99) <= rank:
                    stop = h["start"]
                    break
    else:
        for h in SECTIONING_RE.finditer(body, start, stop):
            if SECTION_RANK[h.group(1)] <= rank:
                stop = h.start()
                break
    if run_in:
        para = re.compile(r"\n[ \t]*\n").search(body, start, stop)
        if para:
            stop = para.start()
    return stop


def _finder_rows_for_body(flat: str, body: str, heading_commands: list | None) -> list | None:
    if heading_commands is None:
        return None
    from src.headings import find_heading_calls, heading_rows, skip_spans_for_body  # noqa: PLC0415
    digest = {"heading_commands": heading_commands}
    specs = heading_rows(flat, digest)
    rows = find_heading_calls(body, specs, skip_spans=skip_spans_for_body(flat, digest, body))
    return [r for r in rows if "command" in r]


def ack_spans(flat: str, structure: dict | None = None, heading_commands: list | None = None,
              local_blocks: bool = True) -> tuple[str, list[tuple[int, int]]]:
    """(body, [(start, end), ...]) of the acknowledgements text in the body of split_document(flat).
    `local_blocks`: also the calls of a heading-less environment of the paper's own that code verified
    (src/ackblocks.py); off, the text `front` read before that existed."""
    _, body, _ = split_document(flat)
    rows = _finder_rows_for_body(flat, body, heading_commands)
    spans = []
    heads = [h for h in (structure or {}).get("headings", []) or []
             if h.get("role") == "ack" and isinstance(h.get("end"), int) and 0 <= h["end"] <= len(body)]
    for h in heads:
        spans.append((h["end"], _ack_end(body, h["end"], SECTION_RANK.get(h.get("command") or "", 2),
                                        heading_rows=rows)))
    if not heads:
        for m in ACK_HEAD_RE.finditer(body):
            spans.append((m.end(), _ack_end(body, m.end(), SECTION_RANK[m.group(1).lower()],
                                           heading_rows=rows)))
    for m in ack_env_re().finditer(body):
        spans.append((m.end(), _ack_end(body, m.end(), 2, heading_rows=rows)))
    if not spans:
        for m in ack_runin_re().finditer(body):
            spans.append((m.end(), _ack_end(body, m.end(), 2, run_in=True, heading_rows=rows)))
    if local_blocks:
        from src import ackblocks  # a heading-less environment of the paper's own that code verified (src/ackblocks.py)
        for blk in ackblocks.blocks(body):
            spans.append((blk.inner_start, blk.inner_end))
    merged: list[tuple[int, int]] = []
    for a, b in sorted(spans):
        if merged and a < merged[-1][1]:
            merged[-1] = (merged[-1][0], max(b, merged[-1][1]))
        else:
            merged.append((a, b))
    return body, merged


def ack_source(flat: str, structure: dict | None = None, heading_commands: list | None = None,
               local_blocks: bool = True) -> str:
    """The acknowledgements text (funding is often stated there), or ''."""
    body, spans = ack_spans(flat, structure, heading_commands=heading_commands, local_blocks=local_blocks)
    parts = [trim_layout(body[a:b]) for a, b in spans]
    return "\n\n".join(p for p in parts if p)


def normalize_ws(text: str) -> str:
    return " ".join(text.split())


# author-affiliation markers (\\inst{15, 57}, \\IEEEauthorrefmark{1}) are the aff_ids links, not words
AFF_MARK_RE = re.compile(r"\\(?:inst|IEEEauthorrefmark|affilmark|authormark)\s*\{[^{}]*\}")

# "and" joining names in \\author{A, B and C} is a separator, not a word the record must hold
AUTHOR_AND_RE = re.compile(r"\\author\s*(?:\[[^\]]*\])?\s*\{((?:[^{}]|\{(?:[^{}]|\{[^{}]*\})*\})*)\}")


def _drop_author_and(m: re.Match) -> str:
    return m.group(0).replace(m.group(1), re.sub(r"(?<![A-Za-z])and(?![A-Za-z])", " ", m.group(1)))


def loose_copy(text: str) -> str:
    r"""Whitespace-normalised LaTeX with a line break written as one backslash or two treated alike:
    `\\` before a newline in the source often comes back as `\` (one JSON escape too few)."""
    return normalize_ws(re.sub(r"\\{1,2}(?=\s|$)", " ", text))


# "1Department ..." / "2,*School ...": the affiliation's marker ($^{1}$) glued to its first word
_GLUED_MARK = re.compile(r"^\s*(?:[0-9]+(?:\s*,\s*[0-9*]+)*|[*\u2020\u2021\u00a7\u00b6]+)(?=[^\W\d_])")


def strip_aff_marker(text: str, src_words) -> str:
    """The affiliation text without a leading marker glued to its first word, when the glued word is
    not printed in the source and the word without the marker is ("1Department" -> "Department";
    "3M Company" stays, if the source prints "3M")."""
    m = _GLUED_MARK.match(text or "")
    if not m:
        return text
    rest = text[m.end():]
    first = re.match(r"\w+", rest)
    glued = re.match(r"\w+", text.strip())
    if not first or not glued or glued.group(0).casefold() in src_words or first.group(0).casefold() not in src_words:
        return text
    return rest


def source_passage(value: str, src_latex: str) -> str | None:
    """The source passage `value` was copied from when it differs only in whitespace and in a line
    break `\\` written with one backslash (loose_copy); None if there is no such passage."""
    parts = re.split(r"(\\{1,2}(?=\s|$)|\s+)", value.strip())
    pattern = "".join(r"(?:\\{1,2})" if p and p.startswith("\\") and not p.strip("\\")
                      else r"\s+" if p and p.isspace() else re.escape(p) for p in parts if p)
    m = re.search(pattern, src_latex) if pattern else None
    return m.group(0) if m else None


def word_list(t: str) -> list[str]:
    return re.findall(r"\w+", tex_text(t).casefold())


def seq(t: str) -> str:
    """Word sequence, punctuation and spacing ignored."""
    return " " + " ".join(word_list(t)) + " "


def _is_contiguous_run(short: list[str], long: list[str]) -> bool:
    n = len(short)
    if not n or n > len(long):
        return False
    return any(long[i:i + n] == short for i in range(len(long) - n + 1))


def _held_texts(reply) -> list[str]:
    texts = [n for a in reply.authors for n in a.notes]
    texts += [f.text for f in reply.affiliations if f.text]
    if reply.funding.statement:
        texts.append(reply.funding.statement)
    return texts


def drop_double_held(reply, src_text: str):
    """Drop leftover items whose full word sequence is already held as a note, affiliation
    or funding statement, when the source does not print that sequence more often."""
    src_seq = seq(src_text)
    held_seqs = [seq(t) for t in _held_texts(reply) if seq(t).strip()]

    def printed_count(s: str) -> int:
        return len(re.findall("(?=" + re.escape(s) + ")", src_seq)) if s.strip() else 0

    def held_count(s: str) -> int:
        return sum(1 for h in held_seqs if h == s)

    def keep(item) -> bool:
        s = seq(item.text)
        if s.strip() and s in held_seqs and printed_count(s) <= held_count(s):
            return False
        return True

    reply.other_metadata = [u for u in reply.other_metadata if keep(u)]
    reply.unused = [u for u in reply.unused if keep(u)]
    reply.permissions = [n for n in reply.permissions if keep(n)]
    return reply


# Broken \u escapes: the model wrote "\u0000e9" for "\u00e9"; JSON decodes that to NUL + "e9", whose
# words ("universit", "e9") are in no source (1406.2661v1: rejected twice). NUL + two hex digits
# is the character U+00XX; any other control character is never part of the paper's text.
_NUL_HEX_RE = re.compile(r"\x00([0-9a-fA-F]{2})")
_CONTROL_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")


def repair_escapes(text: str) -> str:
    """`text` with NUL+two-hex sequences turned into their character and other control characters
    removed. A repaired word must still pass the word check, so a wrong guess is rejected as before."""
    if not text or not _CONTROL_RE.search(text):
        return text

    def char(m: re.Match) -> str:
        n = int(m.group(1), 16)
        return chr(n) if 0x20 <= n < 0x7f or n >= 0xa0 else m.group(0)
    return _CONTROL_RE.sub("", _NUL_HEX_RE.sub(char, text))


def _repair_strings(obj) -> None:
    """repair_escapes on every string of a reply (a pydantic model, lists and nested models)."""
    if isinstance(obj, list):
        for i, item in enumerate(obj):
            if isinstance(item, str):
                obj[i] = repair_escapes(item)
            else:
                _repair_strings(item)
    elif hasattr(type(obj), "model_fields"):
        for name in type(obj).model_fields:
            value = getattr(obj, name)
            if isinstance(value, str):
                fixed = repair_escapes(value)
                if fixed != value:
                    setattr(obj, name, fixed)
            else:
                _repair_strings(value)


_dropped_noted: set[tuple] = set()


def drop_unprinted_aff_parts(reply, src_words, paper_id: str = "") -> None:
    """Blank an affiliation's structured part (country, city, ...) whose words are not all printed in
    the front matter: the model filled it from knowledge or from the acknowledgements (1406.2661v1:
    "Canada" for Montréal, rejected in 4 of 7 runs). The affiliation `text` keeps the printed words and
    is still checked; nothing is written that the paper does not print. A part filed in the wrong field
    (a whole line as `country`, a postal code inside `city`: src/affparts.py) is blanked the same way."""
    for f in reply.affiliations:
        for part in AFF_PARTS:
            value = getattr(f, part, "") or ""
            if not value.strip():
                continue
            why = "its words are not printed in the front matter" if set(words(value)) - set(src_words) else ""
            why = why or misfiled_reason(part, value)  # src/affparts.py: one line, a real country, ...
            if why:
                setattr(f, part, "")
                key = (paper_id, f.id, part, value)
                if key not in _dropped_noted:
                    _dropped_noted.add(key)
                    print(f"note: {paper_id or 'paper'}: affiliation {f.id} {part} {value!r} dropped: {why}")


def clean_reply(reply, src_text: str, src_latex: str | None = None, paper_id: str = ""):
    """Deterministic clean-up of a reply before it is checked and kept:
    * affiliation markers glued to the affiliation text are dropped (the marker is the link
      authors -> aff_ids, not affiliation text);
    * a title/subtitle/abstract that matches the source only loosely (loose_copy) is replaced by
      the exact source passage, so the kept LaTeX is the source's own;
    * leftover items whose full word sequence is already held (author note / affiliation /
      funding) are dropped when the source does not print them more often."""
    _repair_strings(reply)
    drop_held_header_echo(reply)
    src_words = tex_words(AUTHOR_AND_RE.sub(_drop_author_and, AFF_MARK_RE.sub(" ", src_text)))
    for f in reply.affiliations:
        f.text = strip_aff_marker(f.text, src_words)
    drop_unprinted_aff_parts(reply, src_words, paper_id)
    for aw in reply.funding.awards:
        aw.funder = re.sub(r"^(?:the|a|an)\s+", "", aw.funder.strip(), flags=re.I)
    if src_latex is not None:
        src_norm = normalize_ws(src_latex)
        for name in ("title_latex", "subtitle_latex", "abstract_latex"):
            value = getattr(reply, name)
            if value.strip() and normalize_ws(value) not in src_norm:
                exact = source_passage(value, src_latex)
                if exact is not None:
                    setattr(reply, name, exact)
    drop_double_held(reply, src_text)
    return reply


# Front-matter commands whose label the document class prints, not the source
# (amsart: \subjclass[2020]{35J50} -> "2020 Mathematics Subject Classification. 35J50").
CLASS_LABELS = {
    "subjclass": "Mathematics Subject Classification",
    "keywords": "Key words and phrases Keywords",
    "pacs": "PACS numbers",
    "msc": "Mathematics Subject Classification MSC",
    "jel": "JEL Classification",
    "dedicatory": "Dedicated to",
}
CLASS_LABEL_RE = re.compile(r"\\(" + "|".join(CLASS_LABELS) + r")\b\s*[\[{]", re.I)
# \email{zhengni\_hu@sjtu.edu.cn} prints "zhengni_hu@sjtu.edu.cn"
TEX_ESCAPED_RE = re.compile(r"\\([_%&#$~])")

ABSTRACT_ENV_RE = re.compile(r"\\begin\s*\{abstract\}(.*?)\\end\s*\{abstract\}", re.S)
MONTHS = ("january", "february", "march", "april", "may", "june", "july", "august", "september",
          "october", "november", "december")


def abstract_problems(reply, src_latex: str) -> list[str]:
    """Review 5.3: an abstract environment of the region is the abstract. Its words must land in
    abstract_latex, not in other_metadata (the article would have no <abstract>)."""
    envs = [m.group(1) for m in ABSTRACT_ENV_RE.finditer(src_latex) if tex_words(m.group(1))]
    if not envs:
        return []
    env_words = sum((tex_words(e) for e in envs), start=tex_words(""))
    got = tex_words(reply.abstract_latex or "")
    covered = sum((env_words & got).values())
    if covered * 2 < sum(env_words.values()):
        return ["the source has an abstract environment (\\begin{abstract}): copy its text into abstract_latex, "
                "not into another field"]
    return []


def name_order_problems(reply, region: str) -> list[str]:
    """Review 5.3: given_names and surname must follow the printed order, "Given Surname" or
    "Surname, Given". A name found only as "Surname Given" (no comma) has the two parts swapped."""
    flat = normalize_ws(region)
    problems = []
    for a in reply.authors:
        given, surname = normalize_ws(a.given_names or ""), normalize_ws(a.surname or "")
        if not given or not surname:
            continue
        g, sn = re.escape(given), re.escape(surname)
        edge_l, edge_r = r"(?<![^\W\d_])", r"(?![^\W\d_])"
        straight = re.search(edge_l + g + r"\s+" + sn + edge_r, flat, re.I)
        inverted = re.search(edge_l + sn + r"\s*,\s*" + g + edge_r, flat, re.I)
        swapped = re.search(edge_l + sn + r"\s+" + g + edge_r, flat, re.I)
        if swapped and not straight and not inverted:
            problems.append(f"author {given!r} {surname!r}: the source prints {swapped.group(0)!r}, so given_names "
                            f"and surname are swapped (given_names={surname!r}, surname={given!r})")
    return problems


def date_problems(date_text: str, date_iso: str) -> list[str]:
    """Review 5.8: date_iso must say the same date as the printed date_text."""
    iso = (date_iso or "").strip()
    if not iso:
        return []
    m = re.fullmatch(r"(\d{4})(?:-(\d{2}))?(?:-(\d{2}))?", iso)
    if not m:
        return [f"date_iso {iso!r} is not YYYY-MM-DD, YYYY-MM or YYYY"]
    if not (date_text or "").strip():
        return [f"date_iso {iso!r} has no printed date_text; leave date_iso empty"]
    y, mo, d = m.groups()
    text = date_text.casefold()
    nums = [int(n) for n in re.findall(r"\d+", text)]
    bad = []
    if y not in re.findall(r"\d{4}", text) and int(y[2:]) not in nums:
        bad.append("year")
    if mo:
        k = int(mo)
        names = [i + 1 for i, name in enumerate(MONTHS) if re.search(r"\b" + name[:3], text)]
        if not (1 <= k <= 12) or (names and k not in names) or (not names and k not in nums):
            bad.append("month")
    if d and int(d) not in nums:
        bad.append("day")
    if bad:
        return [f"date_iso {iso!r} does not match the printed date {date_text!r} ({', '.join(bad)}); "
                "give the printed date, or leave date_iso empty when it is ambiguous"]
    return []


def make_check(src_text: str, src_latex: str, ack_text: str = "", flat: str = "", paper_id: str = "",
               written_latex: str = "", title_args: list | None = None):
    """`written_latex`: the same front matter with the title as the paper WRITES it (`\\title{\\mytitle}`), when the
    payload shows the expanded title (e2): a title / abstract copied from either text is a copy of the source.
    `title_args`: (written, expanded) title arguments of front_source: a reply that copied the title as written
    (`\\mytitle`, what a reply read before the expansion holds) gets the title the macro prints, the passage the
    request shows, so the kept title is the paper's printed words and the words check sees them."""
    title_fix = {normalize_ws(w): e for w, e in (title_args or []) if w.strip()}
    src_text, src_latex = strip_held_header(src_text), strip_held_header(src_latex)  # not the paper's words
    src_norm = normalize_ws(src_latex)
    src_loose = loose_copy(src_latex)
    if written_latex and written_latex != src_latex:
        written_latex = strip_held_header(written_latex)
        src_norm += "\n" + normalize_ws(written_latex)
        src_loose += "\n" + loose_copy(written_latex)
    src_words = tex_words(AUTHOR_AND_RE.sub(_drop_author_and, AFF_MARK_RE.sub(" ", src_text)))
    # \url{gpe@ast.cam.ac.uk} prints its argument, which tex_words leaves to the urls count
    for u in re.findall(r"\\url\s*\{([^{}]*)\}", src_latex):
        src_words |= words(u)
    # allowed in a field (the reader sees them), never required from the reply
    class_words = set()
    for cmd in {m.group(1).casefold() for m in CLASS_LABEL_RE.finditer(src_latex)}:
        class_words |= set(words(CLASS_LABELS[cmd]))
    src_unescaped = TEX_ESCAPED_RE.sub(r"\1", src_latex)
    src_emails = printed_emails(src_latex)
    fund_plain = normalize_ws(tex_text(src_latex + "\n" + ack_text)).casefold()
    # the arguments of a generated-list call (`\\listof{suppfigure}{List of Supplementary Figures}`: the float's name and the
    # list's title) are not text of the front matter, the command prints the list: allowed in `unused`, never required
    from src.layout import strip_generated_list_args  # noqa: PLC0415
    list_args = tex_words(src_latex) - tex_words(strip_generated_list_args(src_latex))

    def wseq(t: str) -> str:  # word sequence: spacing and punctuation ignored ("Korea(NRF)" = "Korea (NRF)")
        return " " + " ".join(re.findall(r"\w+", normalize_ws(t).casefold())) + " "
    fund_seq = wseq(fund_plain)

    def printed_in(part: str, plain: str, sequence: str) -> bool:
        part = normalize_ws(part).casefold()
        return part in plain or (wseq(part).strip() != "" and wseq(part) in sequence)

    def funding_printed(statement: str) -> bool:
        """One passage of the source, or several whole sentences each copied exactly (a funding statement written in two
        places: the thanks paragraph and a funding note). Nothing is invented either way."""
        if printed_in(statement, fund_plain, fund_seq):
            return True
        sentences = [x for x in re.split(r"(?<=[.!?])\s+", statement) if wseq(x).strip()]
        return len(sentences) > 1 and all(printed_in(x, fund_plain, fund_seq) for x in sentences)

    def subset(label: str, value: str, latex: bool = False) -> list[str]:
        # which words, not how often: a note may repeat a word the source prints once
        extra = set(tex_words(value) if latex else words(value)) - set(src_words) - class_words
        return [f"{label} {value!r} has words not in the source: {sorted(extra)}"] if extra else []

    def check(reply: FrontReply) -> list[str]:
        # affiliation placement is judged on the reply as written (clean_reply blanks misfiled parts),
        # but only from printed words: an unprinted part (a country from knowledge) is blanked silently
        _repair_strings(reply)
        for name in ("title_latex", "subtitle_latex"):
            fixed = title_fix.get(normalize_ws(getattr(reply, name)))
            if fixed:
                setattr(reply, name, fixed)
        printed_parts = [{k: (v if not (set(words(v)) - set(src_words)) else "") if k in AFF_PARTS else v
                          for k, v in f.model_dump().items()} for f in reply.affiliations]
        advice = [a for f in printed_parts for a in placement_advice(f)]
        clean_reply(reply, src_text, src_latex, paper_id)
        problems = list(advice)
        if not reply.title_latex.strip():
            problems.append("title_latex is empty")
        for name in ("title_latex", "subtitle_latex", "abstract_latex"):
            value = getattr(reply, name)
            if value.strip() and normalize_ws(value) not in src_norm and loose_copy(value) not in src_loose:
                problems.append(f"{name} is not an exact copy of a passage of the source LaTeX; copy it character for character")
        for a in reply.authors:
            problems += subset("author name", f"{a.given_names} {a.surname} {a.suffix}")
            for email in a.emails:
                if email not in src_latex and email not in src_unescaped and email.casefold() not in src_emails:
                    problems.append(f"e-mail {email!r} is not in the source")
            for note in a.notes:
                problems += subset("author note", note, latex=True)  # a note copied with its \\cref/\\texttt
        ids = {f.id for f in reply.affiliations}
        for a in reply.authors:
            for aff in a.aff_ids:
                if aff not in ids:
                    problems.append(f"author {a.surname} points to unknown affiliation {aff}")
        for f in reply.affiliations:
            for part in (f.text, f.institution, f.department, f.city, f.postal_code, f.country):
                problems += subset(f"affiliation {f.id}", part)
        for k in reply.keywords:
            problems += subset("keyword", k)
        fs = normalize_ws(reply.funding.statement).casefold()
        if fs and not funding_printed(fs):
            problems.append(f"funding statement {reply.funding.statement[:120]!r} is not printed in the front matter or acknowledgements; "
                            "copy it as plain text (one passage, or whole sentences each copied exactly: no word of your own)")
        for aw in reply.funding.awards:
            for part in [aw.funder, *aw.award_ids]:
                if not printed_in(part, fs or fund_plain, wseq(fs) if fs else fund_seq):
                    problems.append(f"funding: {part!r} is not in the funding statement")
        noted = " ".join(normalize_ws(x).casefold() for a in reply.authors for x in a.notes)
        held_texts = []
        held_texts.append(reply.title_latex or "")
        held_texts.append(reply.subtitle_latex or "")
        held_texts.append(reply.abstract_latex or "")
        held_texts.append(reply.funding.statement or "")
        for a in reply.authors:
            held_texts.append(f"{a.given_names} {a.surname} {a.suffix}".strip())
            held_texts.extend(a.notes or [])
            held_texts.extend(a.emails or [])
        for f in reply.affiliations:
            for part in (f.text, f.institution, f.department, f.city, f.postal_code, f.country):
                if part:
                    held_texts.append(part)
        for k in reply.keywords:
            held_texts.append(k)
        for n in reply.permissions + reply.other_metadata:
            held_texts.append(n.text)
        caps = source_captions(flat) if flat else []
        # strip thanks/footnote args from the region used for author-order (FIX-14b)
        order_region = re.sub(
            r"\\(?:thanks|footnote)\s*(?:\[[^\]]*\])?\s*\{(?:[^{}]|\{[^{}]*\})*\}",
            " ",
            src_latex,
        )
        # FIX-14b: author order — locate full name then surname; require increasing positions
        positions = []
        for a in reply.authors:
            full = normalize_ws(f"{a.given_names} {a.surname}".strip())
            surname = normalize_ws(a.surname or "")
            pos = -1
            if full:
                m = re.search(re.escape(full), order_region, re.I)
                if m:
                    pos = m.start()
            if pos < 0 and surname:
                m = re.search(r"(?<![A-Za-z])" + re.escape(surname) + r"(?![A-Za-z])", order_region, re.I)
                if m:
                    pos = m.start()
            if pos < 0:
                problems.append(
                    f"advice: author {full!r} could not be located in the front region for order check"
                )
            else:
                positions.append((pos, full))
        for (p0, n0), (p1, n1) in zip(positions, positions[1:]):
            if p1 <= p0:
                problems.append(
                    f"authors out of order: {n1!r} appears at source position {p1} before/at {n0!r} ({p0})"
                )
        if re.search(r"\\begin\s*\{abstract\}", src_latex) and not reply.abstract_latex.strip():
            problems.append("abstract_latex is empty; the source has an abstract environment")
        abs_plain = normalize_ws(reply.abstract_latex).casefold()
        for item in reply.other_metadata:
            reason_abs = (item.reason or "").strip().casefold() == "abstract"
            text_abs = bool(abs_plain) and normalize_ws(item.text).casefold() == abs_plain
            if reason_abs or text_abs:
                problems.append("abstract is also in other_metadata; keep it only in abstract_latex")
                break
        if reply.abstract_latex.strip():
            problems += abstract_problems(reply, src_latex)
        problems += name_order_problems(reply, order_region)
        problems += date_problems(reply.date_text, reply.date_iso)
        # FIX-14a: every unused entry must classify; anything else is a hard problem
        for u in reply.unused:
            if u.text.strip() and set(words(u.text)) <= set(list_args):
                continue   # the words of a generated-list call's arguments (any reason): code excuses them itself
            cls = classify_unused(
                u.text, u.reason or "", region=src_latex,
                held_texts=held_texts, captions=caps,
            )
            if cls is None:
                problems.append(
                    f"unused text {u.text[:120]!r} is not an allowed excuse class "
                    f"(dead-code|layout-arg|heading-word|marker|command|held-duplicate|float-caption); "
                    f"reason was {u.reason!r}"
                )
        for n in reply.permissions:
            problems += subset("permission notice", n.text)
            if n.kind not in ("copyright", "license"):
                problems.append(f"permission notice kind must be 'copyright' or 'license', not {n.kind!r}")
        for u in reply.unused + reply.other_metadata:
            problems += subset("unused/other text", u.text, latex=True)  # leftovers may be LaTeX (\\tableofcontents)
            if not u.reason.strip():
                problems.append(f"unused text {u.text!r} needs a reason")
        held_pairs = [(word_list(t), t) for t in _held_texts(reply)]
        src_seq = seq(src_text)
        for item in list(reply.other_metadata) + list(reply.permissions):
            a_words = word_list(item.text)
            if not a_words:
                continue
            for h_words, _h_text in held_pairs:
                if not h_words:
                    continue
                short, long = (a_words, h_words) if len(a_words) <= len(h_words) else (h_words, a_words)
                if len(short) < 3 or len(short) / len(long) < 0.5 or short == long:
                    continue
                if not _is_contiguous_run(short, long):
                    continue
                short_seq = " " + " ".join(short) + " "
                printed = len(re.findall("(?=" + re.escape(short_seq) + ")", src_seq)) if short_seq.strip() else 0
                if printed < 2:
                    problems.append(
                        f"near-duplicate: {item.text[:80]!r} overlaps a held author note, affiliation or "
                        "funding statement; keep it in only one field"
                    )
                    break
        got = (tex_words(reply.title_latex) + tex_words(reply.subtitle_latex) + tex_words(reply.abstract_latex)
               + words(reply.date_text) + words(reply.keywords_title))
        # a \\url in the copied title/abstract (a footnote) prints its argument; src_words counts it the same way
        for u in re.findall(r"\\url\s*\{([^{}]*)\}", reply.title_latex + reply.abstract_latex):
            got += words(u)
        for a in reply.authors:
            got += words(" ".join([a.given_names, a.surname, a.suffix, a.orcid, *a.emails, *a.notes]))
            if a.orcid:  # the printed label ("ORCID:", "orcid.org/") around the iD
                got += words("orcid org https http")
        # one footnote printed twice (\thanks repeated for the shared copy) is one author note:
        # count it as often as the source prints it
        held: dict[str, int] = {}
        for a in reply.authors:
            for x in a.notes:
                held[x] = held.get(x, 0) + 1
        for x, k in held.items():
            printed = len(re.findall("(?=" + re.escape(seq(x)) + ")", src_seq)) if seq(x).strip() else 0
            for _ in range(max(0, printed - k)):
                got += words(x)
        # an affiliation printed under each of its authors is one <aff> in JATS:
        # count it as often as it is both referenced and printed in the source
        for f in reply.affiliations:
            refs = sum(f.id in a.aff_ids for a in reply.authors)
            # word sequence, so "Technology, University" matches the source's "Technology\\ University"
            printed = len(re.findall("(?=" + re.escape(seq(f.text)) + ")", src_seq)) if seq(f.text).strip() else 0
            for _ in range(max(1, min(refs, printed))):
                got += words(f.text)
        # an author's name printed again (an ORCID list, author contributions) is the same author:
        # credit the name as often as its word sequence is printed in the source
        for a in reply.authors:
            name = f"{a.given_names} {a.surname}"
            printed = len(re.findall("(?=" + re.escape(seq(name)) + ")", src_seq)) if seq(name).strip() else 0
            for _ in range(max(0, printed - 1)):
                got += words(name)
        for k in reply.keywords:
            got += words(k)
        for u in reply.unused + reply.other_metadata + reply.permissions:
            got += words(u.text)
        got += words(reply.funding.statement)
        missing = src_words - got - list_args
        if missing:
            problems.append(
                "these words of the front matter are in no field and not in `unused`: "
                + ", ".join(sorted(missing.elements())[:80])
                + ". Every word must be accounted for."
            )
        return problems

    return check


def front_cache_reusable(cached: dict, src_latex: str, ack_words: int, ack: str | None = None,
                         written_latex: str = "") -> bool:
    """True when the cached front reply is for this exact source (sha), not just its word count.
    The acknowledgements are compared by sha too when the reply recorded it (review 5.7); a reply
    from before the sha is judged once by word counts, then gets the sha."""
    same_ack = cached.get("ack_words") in (None, ack_words)
    if ack is not None and cached.get("ack_sha256"):
        same_ack = cached["ack_sha256"] == hashlib.sha256(ack.encode("utf-8")).hexdigest()
    src_sha = hashlib.sha256(src_latex.encode("utf-8")).hexdigest()
    nwords = sum(tex_words(src_latex).values())
    same_src = cached.get("source_sha256") == src_sha
    if written_latex and written_latex != src_latex:   # a reply read with the title as written (before e2) stays current
        same_src = same_src or cached.get("source_sha256") == hashlib.sha256(written_latex.encode("utf-8")).hexdigest()
    if not cached.get("source_sha256") and cached.get("source_words") in (None, nwords):
        same_src = True
    return bool(same_src and same_ack)


def read_ack(flat: str, structure: dict | None, heading_commands: list | None, stored: dict | None,
             src_latex: str, written_latex: str = "") -> tuple[str, int, list[str], str]:
    """(acknowledgements text, its word count, the verified local blocks it holds, a note) as `front` reads them.

    Heading-less acknowledgements environments of the paper's own that code verified (src/ackblocks.py) feed the funding
    reading too; front.json records the names it read (`ack_blocks`), which is what activates them for the walker, normalize
    and the order check. A STORED reply that never saw them (and is current without them) is kept: no paid call is made
    here, the text is the one it read, `consumed` is empty and the note says that `front --update` reads the block."""
    from src import ackblocks  # noqa: PLC0415
    ack = ack_source(flat, structure, heading_commands=heading_commands)
    ack_words = sum(tex_words(ack).values()) if ack else 0
    ack_base = ack_source(flat, structure, heading_commands=heading_commands, local_blocks=False)
    consumed = list(ackblocks.verified_envs()) if ack != ack_base else []
    if stored is not None and consumed:
        base_words = sum(tex_words(ack_base).values()) if ack_base else 0
        if (not front_cache_reusable(stored, src_latex, ack_words, ack, written_latex)
                and front_cache_reusable(stored, src_latex, base_words, ack_base, written_latex)):
            return ack_base, base_words, [], (
                f"note: verified acknowledgements block(s) {', '.join(consumed)} are not in the stored front reply; "
                "kept as it is (`front --update` reads them, one paid call)")
    return ack, ack_words, consumed, ""


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    parser.add_argument("--update", action="store_true")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking-level", default=DEFAULT_THINKING, choices=THINKING_LEVELS)
    args = parser.parse_args()
    digest_forms.register_for_paper(args.paper_id)  # texutil: the document's own code environments are verbatim

    out = stage_dir(args.paper_id, "front") / "front.json"
    flat = need(stage_dir(args.paper_id, "sources", create=False) / "main_flat.tex", "sources").read_text(encoding="utf-8")
    structure = read_json(need(stage_dir(args.paper_id, "structure", create=False) / "structure.json", "structure"))
    src = front_source(flat, structure)  # deadcode+held on (FIX-10, N-11)
    nested_src = front_source(flat, structure, keep_nested=True)
    src_latex = "\n".join(src["preamble_commands"]) + "\n" + src["region"]
    # the same front matter with the title as the paper writes it (`\title{\mytitle}`): what a reply read before the title was
    # expanded copied from; the same text (and no extra work) when the title calls no macro
    written_latex = "\n".join(front_source(flat, structure, expand_title=False)["preamble_commands"]) + "\n" + src["region"]
    from latex_digest import load_heading_commands  # noqa: PLC0415
    heading_commands = load_heading_commands(args.paper_id)
    stored = read_json(out) if out.exists() and not args.update else None
    ack, ack_words, consumed, note = read_ack(flat, structure, heading_commands, stored, src_latex, written_latex)
    if note:
        print(note)
    if out.exists() and not args.update:
        cached = read_json(out)
        # the front matter is unchanged (same bytes): keep the reply, refresh where the body starts
        # (`sources` may have changed the text length before it)
        # and so are the acknowledgements it read funding from (older replies did not record them)
        src_sha = hashlib.sha256(src_latex.encode("utf-8")).hexdigest()
        ack_sha = hashlib.sha256((ack or "").encode("utf-8")).hexdigest()
        if front_cache_reusable(cached, src_latex, ack_words, ack or "", written_latex):
            changed = False
            if cached.get("region_end") != src["region_end"]:
                cached["region_end"] = src["region_end"]
                changed = True
            notes = [{"text": n["text"]} for n in (src.get("title_notes") or [])]
            if cached.get("title_notes") != notes:
                cached["title_notes"] = notes
                changed = True
            if cached.get("source_sha256") not in (src_sha, hashlib.sha256(written_latex.encode("utf-8")).hexdigest()):
                cached["source_sha256"] = src_sha
                changed = True
            if cached.get("ack_sha256") != ack_sha:
                cached["ack_sha256"] = ack_sha
                changed = True
            if (cached.get("ack_blocks") or []) != consumed:   # only written for a paper that has such blocks
                cached["ack_blocks"] = consumed
                changed = True
            if changed:
                write_json(out, cached)
            print(f"OK: {rel(out)} exists (use --update to ask again)")
            return 0
        print("note: the front matter or acknowledgements changed since the cached reply; asking again")
    text = front_payload(args.paper_id, src, ack)
    nested_payload = front_payload(args.paper_id, nested_src, ack)
    title_notes = src.get("title_notes") or []
    from src.llm import Degenerate, ModelFailed, ask, reused_reply

    try:
        reply = ask(
            args.paper_id, item="paper", step=STEP, prompt_stage="front",
            payload=text, schema=FrontReply, check=make_check(src_latex, src_latex, ack, flat=flat, paper_id=args.paper_id, written_latex=written_latex,
                               title_args=src.get("title_args")),
            model=args.model, thinking=args.thinking_level,
            # a reply rejected only by an older, stricter check is reused when today's checks pass it
            reuse_rejected=True,
            adapt=make_composed_front_adapt(
                args.paper_id, flat, structure, ack, text, title_notes),
        )
    except Degenerate as error:
        print(f"FAILED: reply degenerated twice in {error.section}.{error.field} (call {error.call_id})", file=sys.stderr)
        return 1
    except ModelFailed as error:
        print(f"FAILED: {error}", file=sys.stderr)
        return 1
    record = {**reply.model_dump(), "region_end": src["region_end"],
              "source_words": sum(tex_words(src_latex).values()),
              "source_sha256": hashlib.sha256(src_latex.encode("utf-8")).hexdigest(),
              "ack_words": ack_words, "ack_sha256": hashlib.sha256((ack or "").encode("utf-8")).hexdigest(),
              "title_notes": [{"text": n["text"]} for n in title_notes],
              **({"ack_blocks": consumed} if consumed else {})}
    reused = reused_reply(args.paper_id, STEP)
    if reused:  # which logged reply this is ($0); status.py accepts a rejected-then reply on this proof
        record["reply_from"] = reused
    write_json(out, record)
    print(f"OK: '{tex_text(reply.title_latex)[:70]}', {len(reply.authors)} author(s), "
          f"{len(reply.affiliations)} affiliation(s), {len(reply.keywords)} keyword(s), "
          f"abstract {len(reply.abstract_latex)} chars, {len(reply.unused)} unused -> {rel(out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
