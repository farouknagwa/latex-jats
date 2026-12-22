"""How LaTeX steps the figure and table counters, read from the source.

LaTeX gives a float its number when \\caption runs, not when a float or a tabular
appears. So, in the source:
  - a \\caption in a table / table* / wraptable / sidewaystable steps the table counter,
    in a figure / figure* / wrapfigure / sidewaysfigure the figure counter
    (\\caption{} with an empty argument still steps it; \\caption* never does);
  - \\captionof{table|figure} steps the counter it names, wherever it is
    (a minipage inside a figure can hold a second figure caption);
  - a longtable (not longtable*) steps the table counter once, with or without a caption;
  - a caption inside a subfigure / subtable environment numbers the sub-float only;
  - a tabular outside a table float (a bare tabular in the text, or one placed
    inside a figure environment) steps no table counter.

The converter turns every tabular into a <table-wrap>, so numbering all of them in
order gave "Table N" to tabulars inside figures and to bare tabulars, shifting every
later table (1406.2661, 1512.03385, 2005.14165, 2203.02155). links.py uses
source_counters() to know how many numbered tables / figures the source has and
which kind each caption belongs to, and numbers only the matching XML floats.
"""

from __future__ import annotations

import dataclasses
import re
import sys
from dataclasses import dataclass, field

from src.class_maketitle import Reading, macro_body as _macro_body, maketitle_reading
from src.latexfix import footnote_parts
from src.texutil import appendices_end, drop_dead_code, match_brace, read_arg, strip_comments

TABLE_ENVS = {"table", "table*", "wraptable", "sidewaystable", "sidewaystable*"}
FIGURE_ENVS = {"figure", "figure*", "wrapfigure", "sidewaysfigure", "sidewaysfigure*", "SCfigure", "SCfigure*"}
SUB_ENVS = {"subfigure", "subtable"}
LONG = "longtable"

TOKEN = re.compile(
    r"\\(begin|end)\s*\{([A-Za-z@]+\*?)\}"
    r"|\\(captionof|caption)(\*?)(?![A-Za-z@])"
    r"|\\(setcounter|addtocounter)\s*\{(table|figure)\}\s*\{(-?\d+)\}"
    r"|\\(refstepcounter|stepcounter)\s*\{(table|figure)\}"
    r"|\\(ContinuedFloat)(\*?)(?![A-Za-z@])"
)
CAPTION_PACKAGES = ("caption", "subcaption")   # \ContinuedFloat is the caption package's (subcaption loads it)
_WORD = re.compile(r"[^\W\d_]{2,}", re.UNICODE)
APPENDIX_START = re.compile(r"\\appendix(?![A-Za-z@])|\\begin\s*\{appendices\}")


_LOGGED_VIEW: set[str] = set()


def float_source(flat: str) -> str:
    r"""The text every float reader here (captions, counters, panels, \ContinuedFloat, \thefigure) scans: the
    source as a typesetter prints it. The paper's own macros and environments that print a float
    (`\newenvironment{myfig}{\begin{figure}}{\end{figure}}`, `\newcommand{\myfig}[2]{\begin{figure}..\caption{#2}..}`)
    are expanded at their call sites by src/typeset.py, the code the inventory and normalize read through, so a float
    the PDF prints and the XML holds is counted and numbered here too; a definition written in the body is not a
    float. Comments and dead code are out first. The very same string a reader took before when the body calls no
    such macro; the static reading (the written source) when the expansion cannot be made, said once on stderr.
    The arguments of the preamble's \\title / \\author / \\date are expanded too (typeset.printed_title_block): a footnote
    or \\thanks that a macro prints there is a title note the plan numbers."""
    clean = drop_dead_code(strip_comments(flat or ""))
    try:
        from src import typeset  # noqa: PLC0415
        return typeset.printed_flat(clean, counters=True, title_block=True)
    except Exception as exc:  # noqa: BLE001  (static fallback: the written source)
        line = f"floats: typeset view not available ({type(exc).__name__}: {str(exc)[:120]}); the written source is read"
        if line not in _LOGGED_VIEW:
            _LOGGED_VIEW.add(line)
            print(line, file=sys.stderr)
        return clean


def loads_caption_package(preamble: str) -> bool:
    """True when the document loads the caption or subcaption package (which define \\ContinuedFloat)."""
    for m in re.finditer(r"\\(?:usepackage|RequirePackage)\s*(?:\[[^\]]*\])?\s*\{([^}]*)\}", preamble):
        if any(name.strip() in CAPTION_PACKAGES for name in m.group(1).split(",")):
            return True
    return False


def appendix_start(src: str, start: int = 0) -> int | None:
    """Offset of the first \\appendix (or \\begin{appendices}) after `start` that is a statement of the document's
    own flow (group depth 0: not inside a \\renewcommand\\appendix body or an \\AtBeginDocument), else None."""
    for m in APPENDIX_START.finditer(src, start):
        if _brace_depth(src, m.start()) == 0:
            return m.start()
    return None


@dataclass
class Caption:
    pos: int            # offset in the comment-stripped source
    kind: str           # "table" | "figure" | "sub" | "custom" | "none"
    counted: bool       # steps the figure / table counter (a custom float steps its own)
    words: list[str]    # first words of the caption text (for matching XML captions)
    number: str | None = None
    continued: bool = False   # \ContinuedFloat: the caption package does not step the counter, the number repeats
    env: str = ""       # kind "custom": the digest's float environment (src/digest_forms.float_envs)
    region: str = "body"  # "appendix" when the caption stands after \appendix / \begin{appendices}


@dataclass
class Counters:
    table_steps: int = 0
    figure_steps: int = 0
    captions: list[Caption] = field(default_factory=list)
    table_numbers: list[str] = field(default_factory=list)
    figure_numbers: list[str] = field(default_factory=list)
    # where each number above stands (parallel lists): "body" or "appendix" (after \appendix, at group depth 0).
    # The appendix may print the counter differently (\renewcommand{\thefigure}{A.\arabic{figure}}).
    table_regions: list[str] = field(default_factory=list)
    figure_regions: list[str] = field(default_factory=list)
    # True where the number is a \ContinuedFloat float's: the previous float's number again (parallel lists)
    table_continued: list[bool] = field(default_factory=list)
    figure_continued: list[bool] = field(default_factory=list)
    # custom float environments (\\DeclareFloatingEnvironment, \\newfloat, \\DeclareCaptionType): own counter,
    # own printed name, never the figure / table counter
    custom_numbers: dict[str, list[str]] = field(default_factory=dict)  # env -> numbers in source order
    custom_unsure: set[str] = field(default_factory=set)  # env counter resets inside a section etc.: no number


def caption_words(text: str, n: int = 6) -> list[str]:
    """First n letter-words of a caption, lowercased; a leading 'Figure:'/'Table:' is dropped.
    LaTeX commands, math and <tex-math> wrappers are removed first."""
    text = re.sub(r"\\documentclass.*?\\end\{document\}", " ", text, flags=re.S)  # PMC tex-math wrapper
    text = re.sub(r"\$[^$]*\$", " ", text)
    text = re.sub(r"\\[A-Za-z@]+\*?", " ", text)
    ws = [w.casefold() for w in _WORD.findall(text)]
    if ws and ws[0] in ("figure", "table", "fig", "tab"):
        ws = ws[1:]
    return ws[:n]


def source_counters(flat: str, custom: dict[str, dict] | None = None) -> Counters:
    """custom: the document's own float environments, {env: {label, counter, within, ...}} from
    src/digest_forms.float_envs. A caption in one of them steps that environment's own counter
    (shared by every env naming the same counter) and is neither a figure nor a table. When the
    counter is reset by another counter (within), the numbers are not worked out: custom_unsure."""
    custom = custom or {}
    by_counter = {v.get("counter") or k: k for k, v in custom.items()}  # \\captionof{<counter or env>}
    src = float_source(flat)
    m = re.search(r"\\begin\s*\{document\}", src)
    start = m.end() if m else 0
    out = Counters()
    app_at = appendix_start(src, start)
    app_end = appendices_end(src, app_at)   # `\end{appendices}`: what follows is body text again

    def region_at(pos: int) -> str:
        return "appendix" if app_at is not None and pos >= app_at and (app_end is None or pos < app_end) else "body"
    val = {"table": 0, "figure": 0}
    cval: dict[str, int] = {}
    stack: list[str] = []
    stack_pos: list[int] = []     # where each open environment began
    cont_at: list[int] = []       # offsets of \ContinuedFloat (caption package, no star)
    caption_pkg = loads_caption_package(src[:start])
    for t in TOKEN.finditer(src, start):
        if t.group(10):  # \ContinuedFloat: only the plain form of a loaded caption package; the starred form is not read
            if caption_pkg and not t.group(11):
                cont_at.append(t.start())
            continue
        if t.group(5):  # \setcounter or \addtocounter
            op, kind, num = t.group(5), t.group(6), int(t.group(7))
            val[kind] = num if op == "setcounter" else (val[kind] + num)
            continue
        if t.group(8):  # \stepcounter or \refstepcounter
            kind = t.group(9)
            val[kind] += 1
            continue
        if t.group(1) == "begin":
            env = t.group(2)
            stack.append(env)
            stack_pos.append(t.start())
            if env == LONG:
                out.table_steps += 1
                val["table"] += 1
                out.table_numbers.append(str(val["table"]))
                out.table_regions.append(region_at(t.start()))
                out.table_continued.append(False)
            continue
        if t.group(1) == "end":
            env = t.group(2)
            if env in stack:  # close up to the matching begin
                while stack:
                    stack_pos.pop()
                    if stack.pop() == env:
                        break
            continue
        cmd, star = t.group(3), t.group(4)
        i = t.end()
        kind_arg = None
        if cmd == "captionof":
            kind_arg, i = read_arg(src, i)
        _short, i = read_arg(src, i, optional=True)
        text, _ = read_arg(src, i)
        text = text or ""
        custom_env = ""
        if cmd == "captionof":
            kind = (kind_arg or "").strip()
            if kind in custom or kind in by_counter:
                custom_env = kind if kind in custom else by_counter[kind]
                kind = "custom"
            else:
                kind = kind if kind in ("table", "figure") else "none"
            counted = not star and kind != "none"
        else:
            kind, counted, float_pos = "none", False, -1
            for idx in range(len(stack) - 1, -1, -1):
                env = stack[idx]
                if env.rstrip("*") in custom and env not in SUB_ENVS:
                    kind, counted, custom_env = "custom", not star, env.rstrip("*")
                    break
                if env in SUB_ENVS:
                    kind = "sub"
                    break
                if env == LONG:
                    kind = "table"  # the longtable already stepped the counter
                    break
                if env in TABLE_ENVS:
                    kind, counted = "table", not star
                    float_pos = stack_pos[idx]
                    break
                if env in FIGURE_ENVS:
                    kind, counted = "figure", not star
                    float_pos = stack_pos[idx]
                    break
        cur_num = None
        # \ContinuedFloat before this caption inside its float: the caption package suppresses the counter's step, the
        # caption prints the previous float's number again (checked against caption.sty 2025: `\caption@@refcounter`
        # "Suppress incrementation of counter"; no "(continued)" text unless the document sets one)
        continued = bool(counted and kind in ("table", "figure") and cmd == "caption"
                         and any(float_pos < p < t.start() for p in cont_at))
        if counted and kind == "custom":
            info = custom[custom_env]
            counter = info.get("counter") or custom_env
            cval[counter] = cval.get(counter, 0) + 1
            if info.get("within"):
                out.custom_unsure.add(custom_env)
            else:
                cur_num = str(cval[counter])
                out.custom_numbers.setdefault(custom_env, []).append(cur_num)
        elif counted:
            if kind == "table":
                out.table_steps += 1
                val["table"] += 0 if continued else 1
                cur_num = str(val["table"])
                out.table_numbers.append(cur_num)
                out.table_regions.append(region_at(t.start()))
                out.table_continued.append(continued)
            else:
                out.figure_steps += 1
                val["figure"] += 0 if continued else 1
                cur_num = str(val["figure"])
                out.figure_numbers.append(cur_num)
                out.figure_regions.append(region_at(t.start()))
                out.figure_continued.append(continued)
        elif kind == "table" and LONG in stack and out.table_numbers:
            cur_num = out.table_numbers[-1]
        out.captions.append(Caption(t.start(), kind, counted, caption_words(text), number=cur_num, env=custom_env,
                                    region=region_at(t.start()), continued=continued))
    return out


def xml_order(c: Counters) -> Counters:
    r"""The counters with each kind's per-float lists (numbers, regions, continuations) in the order the XML holds the
    floats. The XML puts the appendix in `<back>`, after the whole body, so a body float that follows an
    `\\end{appendices}` stands BEFORE the appendix floats there while the source has it after them: the body floats come
    first (stable within each region), the appendix ones after. The same object when no body float follows an appendix one
    (every paper with `\\appendix`, or without an appendix)."""
    out = c
    for kind in ("figure", "table"):
        regions = getattr(c, f"{kind}_regions")
        if "appendix" not in regions or "body" not in regions[regions.index("appendix"):]:
            continue
        order = [i for i, r in enumerate(regions) if r == "body"] + [i for i, r in enumerate(regions) if r != "body"]
        out = dataclasses.replace(out, **{f"{kind}_{field_}": [getattr(c, f"{kind}_{field_}")[i] for i in order]
                                          for field_ in ("numbers", "regions", "continued")
                                          if len(getattr(c, f"{kind}_{field_}")) == len(regions)})
    return out


def custom_float_plan(counter: str, within: str):
    """How a custom float's counter prints, in thefloat_plan's vocabulary:
      'arabic' | ('section'|'chapter', 'thesection'|'thechapter', True) | ('prefix', 'S') | 'unknown'

    Static reading: no `within` is a plain running counter; `within=section|chapter` (the declared option of
    \\DeclareFloatingEnvironment / \\newfloat / \\DeclareCaptionType) is `\\the<within>.\\arabic{counter}` reset by
    that heading; any other `within` is 'unknown' (the links model decides). The model's verified counter row of that
    counter (src/counters.py: it also holds a `\\numberwithin{<float>}{section}` the declaration does not show) adds
    to it as it does for figure and table: equal readings keep the static one, a difference is logged and the
    verified row wins, a row whose body and appendix differ stays 'unknown'."""
    from src import counters as C  # noqa: PLC0415
    within = (within or "").strip()
    if not within:
        static = "arabic"
    elif within in ("section", "chapter"):
        static = (within, "the" + within, True)
    else:
        static = "unknown"
    if C.float_plans(counter) is not None:
        return "unknown"
    model = C.float_plan(counter)
    if model is None or model == static:
        return static
    C.log_disagreement(f"{counter} numbers", model, static)
    return model


def align_custom_captions(counters: Counters, floats: list[tuple[str, str]]) -> dict[str, Caption]:
    """{xml id: source caption} for the XML floats a source caption of a custom float environment belongs to, when
    the XML caption's words cannot say (a caption under 3 words, \\caption{Overview.}, is no evidence for
    match_caption).

    `floats` are the XML's captioned top-level floats [(xml id, caption text)] in document order. They are put against
    the source's float captions (kind figure / table / custom, in source order) one to one, which is only sound when
    both lists have the same length; and every XML caption long enough to match by words (3 or more) must agree with
    the source caption at its position, so a source the XML does not follow in order (a float moved, a bare caption
    outside a float) gives {} and the caller matches by words only. Only the custom captions are returned."""
    src = [c for c in counters.captions if c.kind in ("table", "figure", "custom")]
    if not floats or len(src) != len(floats):
        return {}
    for (_fid, text), cap in zip(floats, src):
        ws = caption_words(text)
        if len(ws) >= 3:
            k = min(len(ws), 5)
            if len(cap.words) < k or cap.words[:k] != ws[:k]:
                return {}
    return {fid: cap for (fid, _t), cap in zip(floats, src) if cap.kind == "custom"}


def match_caption(counters: Counters, xml_caption_text: str, used: set[int] | None = None) -> Caption | None:
    """The source caption whose first words equal the XML caption's (at least 3 words);
    the first unused one in document order."""
    ws = caption_words(xml_caption_text)
    if len(ws) < 3:
        return None
    k = min(len(ws), 5)
    for idx, c in enumerate(counters.captions):
        if used is not None and idx in used:
            continue
        if len(c.words) >= k and c.words[:k] == ws[:k]:
            if used is not None:
                used.add(idx)
            return c
    return None


# ---------------------------------------------------------------------------
# N-10: document-level footnote labels (maketitle \\fnsymbol, then arabic)

FNSYMBOL = ["*", "\u2020", "\u2021", "\u00a7", "\u00b6", "\u2016", "**", "\u2020\u2020", "\u2021\u2021"]


@dataclass
class FootnotePlan:
    """Printed footnote labels in document order, split by maketitle scope."""
    title_labels: list[str] = field(default_factory=list)  # title/author/thanks scope
    main_labels: list[str] = field(default_factory=list)   # after \\maketitle (abstract+body)
    uses_fnsymbol: bool = False
    thanks_prints_mark: bool = True  # False: class stores \\thanks with no mark (quantumarticle)
    style_after: str = "arabic"  # arabic | alph | Alph | roman | Roman
    warnings: list[str] = field(default_factory=list)


def _fnsymbol_label(n: int) -> str:
    """1-based LaTeX \\fnsymbol{footnote}."""
    if 1 <= n <= len(FNSYMBOL):
        return FNSYMBOL[n - 1]
    return str(n)


def _format_fn(n: int, style: str) -> str:
    if style == "fnsymbol":
        return _fnsymbol_label(n)
    if style == "alph":
        return chr(ord("a") + n - 1) if 1 <= n <= 26 else str(n)
    if style == "Alph":
        return chr(ord("A") + n - 1) if 1 <= n <= 26 else str(n)
    if style == "roman":
        vals = [("", 0), ("i", 1), ("ii", 2), ("iii", 3), ("iv", 4), ("v", 5),
                ("vi", 6), ("vii", 7), ("viii", 8), ("ix", 9), ("x", 10)]
        return vals[n][0] if 1 <= n < len(vals) else str(n)
    if style == "Roman":
        return _format_fn(n, "roman").upper()
    return str(n)


# \thesubfigure / \thesubtable we can print as a panel letter. Each sub-float type has its own
# counter and format. Unknown bodies stay "unknown": the walker must not invent a letter.
_THESUB_RE = re.compile(
    r"\\(?:renewcommand\*?\s*\{?|def\s*)\\thesub(figure|table)\}?\s*"
    r"\{((?:[^{}]|\{[^{}]*\})*)\}"
)
_PKG_SUBFLOAT_RE = re.compile(
    r"\\begin\s*\{sub(?:figure|table)\}"
    r"|\\subfloat(?![A-Za-z])"
    r"|\\subcaptionbox(?![A-Za-z])"
)
# Settings that change what a sub-caption label prints, or continue a float's panel counter.
_SUBLABEL_CHANGE_RE = re.compile(r"labelformat|\\ContinuedFloat(?![A-Za-z])|\\DeclareCaptionSubType")
_SUB_ENV_RE = re.compile(r"\\begin\s*\{sub(figure|table)\}(.*?)\\end\s*\{sub\1\}", re.S)


_DECLARE_SUBTYPE_RE = re.compile(r"\\DeclareCaptionSubType(\*?)\s*(?:\[([^\]]*)\])?\s*\{([^{}]*)\}")
_CONTINUED_RE = re.compile(r"\\ContinuedFloat(?![A-Za-z@])")


_FLOAT_BEGIN_RE = re.compile(r"\\begin\s*\{(" + "|".join(re.escape(e) for e in sorted(FIGURE_ENVS | TABLE_ENVS)) + r")\}")
_SUB_ENV_TOKEN_RE = re.compile(r"\\(begin|end)\s*\{sub(?:figure|table)\}|\\caption(?![A-Za-z@])")


def _float_spans(src: str) -> list[tuple[str, str, int, int]]:
    """(env, kind, start, end) of every figure / table float environment of `src` (kind: figure | table);
    start and end are the offsets of its inside."""
    out, i = [], 0
    while True:
        m = _FLOAT_BEGIN_RE.search(src, i)
        if not m:
            return out
        env, depth, end, nxt = m.group(1), 1, len(src), m.end()
        for e in re.finditer(r"\\(begin|end)\s*\{" + re.escape(env) + r"\}", src[m.end():]):
            depth += 1 if e.group(1) == "begin" else -1
            if depth == 0:
                end, nxt = m.end() + e.start(), m.end() + e.end()
                break
        out.append((env, "table" if env in TABLE_ENVS else "figure", m.end(), end))
        i = nxt


def continued_layout_problem(inside: str) -> str | None:
    r"""None when a float that holds \ContinuedFloat is laid out the way the continuation was checked against the
    caption package (a local pdflatex compile): \ContinuedFloat before the first panel and every panel before the
    float's own \caption (a panel typeset after that caption restarted its letters there: (a) again). Else the reason."""
    cont = _CONTINUED_RE.search(inside)
    if cont is None:
        return None
    panels = [m.start() for m in _PKG_SUBFLOAT_RE.finditer(inside)]
    if not panels:
        return None
    if cont.start() > panels[0]:
        return "\\ContinuedFloat stands after a panel of its float"
    depth, outer = 0, None
    for t in _SUB_ENV_TOKEN_RE.finditer(inside):
        if t.group(1):
            depth += 1 if t.group(1) == "begin" else -1
        elif depth <= 0:
            outer = t.start()
            break
    if outer is not None and panels[-1] > outer:
        return "a panel stands after the float's own \\caption"
    return None


def continuation(flat: str) -> dict[str, tuple[int, str | None]]:
    r"""{"figure": (n, problem), "table": (n, problem)}: how many floats of the kind hold \ContinuedFloat and why the
    panel letters cannot be followed across them (None: they can). The caption package's plain \ContinuedFloat
    (checked against caption.sty 2025 and a local pdflatex compile with floats of two panels each) does not step the
    float counter and the panel counter does not restart: the second float's panels are (c), (d); a chain of
    continued floats goes on (e), (f); the next float that is not continued starts at (a) again. Not followed: the
    starred form, a document without the caption / subcaption package, a \ContinuedFloat outside a figure / table
    environment, and a layout other than the one checked (continued_layout_problem)."""
    src = float_source(flat)
    out: dict[str, tuple[int, str | None]] = {"figure": (0, None), "table": (0, None)}
    total = len(_CONTINUED_RE.findall(src))
    if not total:
        return out
    problem = None
    if re.search(r"\\ContinuedFloat\*", src):
        problem = "the starred \\ContinuedFloat is not read"
    elif not loads_caption_package(src.split("\\begin{document}", 1)[0]):
        problem = "the caption / subcaption package is not loaded"
    inside = 0
    for _env, kind, a, b in _float_spans(src):
        n = len(_CONTINUED_RE.findall(src[a:b]))
        inside += n
        if n:
            old = out[kind]
            out[kind] = (old[0] + n, old[1] or continued_layout_problem(src[a:b]))
    if inside != total:   # a \ContinuedFloat outside every figure / table environment (a macro body, a custom float)
        problem = problem or "a \\ContinuedFloat stands outside a figure / table environment"
    if problem:
        out = {k: (v[0], v[1] or problem) for k, v in out.items()}
    return out


def subfloat_style(flat: str, kind: str = "figure") -> str:
    """Panel-letter style of \\thesub<kind>: alph (default), Alph, arabic, roman, Roman, or unknown.

    unknown also when the source changes the sub-caption label (labelformat, \\DeclareCaptionSubType of this
    very type), continues the panel counter across floats in a way code cannot follow (\\ContinuedFloat: see
    `continuation`; when it can, the letters go on across the continued floats and the style is the ordinary
    one), or has a sub<kind> environment whose \\caption the pandoc tree cannot tell apart from a missing one:
    \\caption* (no label, no step) or an empty \\caption{} (label). A \\DeclareCaptionSubType of ANOTHER type
    (algorithm, listing) changes nothing here.
    """
    src = float_source(flat)
    from src import counters as C  # noqa: PLC0415  (the model's verified `sub<kind>` row, when counters.json has one)
    model = C.sub_style(kind)
    n_cont, cont_problem = continuation(flat)[kind]
    if cont_problem:
        return "unknown"       # the panel counter continues and code cannot follow where it stands
    if n_cont:
        reset_by = C.sub_reset_by(kind)
        if reset_by is not None and reset_by != [kind]:
            return "unknown"   # the verified row says another counter restarts the letters: "continued" is not known
    for m in _SUB_ENV_RE.finditer(src):
        if m.group(1) == kind and re.search(r"\\caption\s*\*|\\caption\s*(?:\[[^\]]*\])?\s*\{\s*\}", m.group(2)):
            return "unknown"
    if any(m.group(3).strip() == kind for m in _DECLARE_SUBTYPE_RE.finditer(src)):
        return model or "unknown"   # this type's own sub-counter declaration: only a verified row can say what prints
    if "labelformat" in src:
        return model or "unknown"   # the label's shape is set by a caption option: only a verified row can say what prints
    style = "alph"
    for m in _THESUB_RE.finditer(src):
        if m.group(1) != kind:
            continue
        fmt = re.sub(r"\s+", "", m.group(2) or "")
        mm = re.fullmatch(r"\\(alph|Alph|arabic|roman|Roman)\{sub" + kind + r"\}", fmt)
        style = mm.group(1) if mm else "unknown"
    if model is not None and model != style:
        C.log_disagreement(f"sub{kind} panel label", model, style)
        return model
    return style


def subfloat_continues(flat: str, kind: str = "figure") -> bool:
    r"""True when a float of `kind` holds \ContinuedFloat and its panel letters can be followed across the continued
    floats (`continuation`: nothing unread, and the verified style / `reset_by` row says so): the walker and the
    integrity reader then start such a float's letters where the previous float's panels stopped."""
    n_cont, problem = continuation(flat)[kind]
    return bool(n_cont) and not problem and subfloat_style(flat, kind) != "unknown"


def subfloat_notes(flat: str) -> list[str]:
    """status.json notes (information, no verdict) for what the sub-float readers leave unsaid on purpose."""
    src = float_source(flat)
    out: list[str] = []
    n_cont = len(_CONTINUED_RE.findall(src))
    if n_cont:
        has_sub = bool(_PKG_SUBFLOAT_RE.search(src))
        starred = bool(re.search(r"\\ContinuedFloat\*", src))
        cont = continuation(flat)
        kinds = [k for k in ("figure", "table") if cont[k][0]]
        reasons = sorted({cont[k][1] for k in kinds if cont[k][1]} | {v[1] for v in cont.values() if v[1] and not kinds})
        followed = bool(kinds) and all(subfloat_continues(flat, k) for k in kinds)
        if not has_sub:
            tail = ""
        elif followed:
            tail = ("; panel letters of sub-floats continue across the continued floats ((c), (d) in the second one) and "
                    "the walker and the integrity reader follow that")
        else:
            tail = ("; panel letters of sub-floats continue across the floats ((c), (d) in the second one) and code does "
                    "not follow that here" + (f" ({'; '.join(reasons)})" if reasons else "")
                    + ", so sub-float letters are left out rather than printed wrong")
        out.append(
            "floats: \\ContinuedFloat x" + str(n_cont) + ": "
            + ("the number of a continued float repeats the previous float's (the caption package does not step the "
               "counter; no \"(continued)\" text is added unless the document sets one)"
               if loads_caption_package(src.split("\\begin{document}", 1)[0]) and not starred
               else "the caption/subcaption package is not loaded in the source or the starred form is used: the continued "
                    "float is numbered as a new float and code does not follow the repeat")
            + tail)
    for m in _DECLARE_SUBTYPE_RE.finditer(src):
        if m.group(3).strip() in ("figure", "table"):
            out.append(f"floats: \\DeclareCaptionSubType for {m.group(3).strip()} changes how its panels print; "
                       f"only a verified counters.json row for sub{m.group(3).strip()} can say, else no panel letter is printed")
    return out


def format_panel_letter(n: int, style: str) -> str:
    """Printed sub-float marker such as '(a)'; a `bare:` style (labelformat=simple, a verified model row) prints 'a'.
    Empty when the format is unknown."""
    if not style or style == "unknown":
        return ""
    if style.startswith("bare:"):
        return _format_fn(n, style[5:])
    return f"({_format_fn(n, style)})"


def package_subfloat_count(unit_body: str) -> int:
    """How many package sub-floats (subcaption env / subfloat / subcaptionbox) the unit has."""
    return len(_PKG_SUBFLOAT_RE.findall(unit_body or ""))


# Events that change how \thefigure / \thetable prints or when the counter resets.
_THEFLOAT_RE = re.compile(
    r"\\(?:renewcommand\*?\s*\{?|def\s*)\\the(figure|table)\}?\s*"
    r"\{((?:[^{}]|\{[^{}]*\})*)\}"
    r"|\\(numberwithin|counterwithin|counterwithout)(\*?)\s*(\[)?"
    r"|\\@(addtoreset|removefromreset)\s*\{(figure|table)\}\s*\{([A-Za-z@]+)\}"
)
_FIRST_FLOAT = {
    "figure": re.compile(r"\\begin\s*\{(?:" + "|".join(re.escape(e) for e in sorted(FIGURE_ENVS)) + r")\}"
                         r"|\\captionof\s*\{figure\}"),
    "table": re.compile(r"\\begin\s*\{(?:" + "|".join(re.escape(e) for e in sorted(TABLE_ENVS | {LONG})) + r")\}"
                        r"|\\captionof\s*\{table\}"),
}


def _parse_thefloat_body(kind: str, fmt: str):
    """arabic | ('section', thesection|arabic) | ('prefix', 'B') | 'unknown'. A literal prefix has a dot
    (`B.\\arabic{figure}`: B.1); `S\\arabic{figure}` (S1) is read by code only from the model's verified counter row
    (src/counters.py `_plan_of`), the static reading leaves it to that row or the links model."""
    fmt = re.sub(r"\s+", "", fmt or "")
    if fmt == r"\arabic{" + kind + "}":
        return "arabic"
    m = re.fullmatch(
        r"(?:\\(?:arabic\{section\}|thesection)|([A-Za-z0-9]+))"
        r"\.\\arabic\{" + re.escape(kind) + r"\}",
        fmt,
    )
    if not m:
        return "unknown"
    if m.group(1):
        return ("prefix", m.group(1))
    if "arabic{section}" in fmt:
        return ("section", "arabic")
    return ("section", "thesection")


def _brace_depth(src: str, pos: int) -> int:
    """Group depth at pos: >0 means inside a definition or \\AtBeginDocument body."""
    depth, i = 0, 0
    while i < pos:
        ch = src[i]
        if ch == "\\":
            i += 2
            continue
        depth += (ch == "{") - (ch == "}")
        i += 1
    return depth


def thefloat_plan(flat: str, kind: str):
    """How this paper prints figure/table numbers, for the whole document: the reading code makes of the source
    (_thefloat_plan_source), refined by the model's verified `figure` / `table` counter row when
    03_latex_digest/counters.json has one that prints the same in the body and the appendix. The row adds what code
    cannot see (a class numbering floats within sections, a format code left `unknown`); a disagreement is logged
    `counters: <kind> numbers model=<plan> static=<plan>`. When the body and the appendix print differently the
    answer is per region: see thefloat_plans."""
    static = _thefloat_plan_source(flat, kind)
    from src import counters as C  # noqa: PLC0415
    model = C.float_plan(kind)
    if model is None:
        return static
    if model == static or (model == "arabic" and static == "default"):
        return static
    C.log_disagreement(f"{kind} numbers", model, static)
    return model


def thefloat_plans(flat: str, kind: str) -> dict | None:
    """{"body": plan, "appendix": plan} when the model's verified `figure` / `table` rows say the appendix prints the
    counter differently from the body (`\\renewcommand{\\thefigure}{A.\\arabic{figure}}` after \\appendix), else None
    (thefloat_plan answers for the whole document). Each region's plan is the model row's, in the same vocabulary as
    thefloat_plan; where code's own reading of that region (_thefloat_plan_source with a region) says the same, the
    static value is kept, a disagreement is logged `counters: <kind> numbers (<region>) model=.. static=..` and the
    verified row wins, as it does for the whole document. A region plan of 'unknown' stays 'unknown': the links
    model decides, nothing is guessed."""
    from src import counters as C  # noqa: PLC0415
    model = C.float_plans(kind)
    if model is None:
        return None
    out = {}
    for region, plan in model.items():
        static = _thefloat_plan_source(flat, kind, region)
        if plan == static or (plan == "arabic" and static == "default"):
            out[region] = static
        else:
            C.log_disagreement(f"{kind} numbers ({region})", plan, static)
            out[region] = plan
    return out


def _thefloat_plan_source(flat: str, kind: str, region: str | None = None):
    """How this paper prints figure/table numbers, for the whole document (region None) or for the floats of one
    region: "body" (before \\appendix: settings after it are not read, but the ones after \\end{appendices} are) or "appendix" (every setting up to the end, or up to \\end{appendices};
    only the floats after \\appendix count as "the first float", so \\renewcommand{\\thefigure}{A.\\arabic{figure}}
    right after \\appendix is a plain setting, not a late one).

    'default' — no renewcommand / numberwithin
    'arabic' — \\arabic{figure}, one running counter
    ('section', 'thesection'|'arabic', reset) — \\thesection.\\arabic{kind} (also from
        \\numberwithin / \\counterwithin) or \\arabic{section}.\\arabic{kind}; reset is True
        when the counter restarts at each \\section (\\numberwithin, \\counterwithin[*],
        \\@addtoreset), False when it keeps running (1.1, 3.2, 3.3)
    ('prefix', 'B') — B.\\arabic{kind}, one running counter
    'unknown' — anything else: the links model decides. This includes a setting made
        inside a group or definition (\\renewcommand\\appendix{..}, \\AtBeginDocument{..})
        or after the first float of this kind (it applies only from there on), a reset
        without a section prefix (1, 2, 1, 2), and a reset by any counter but section.
    """
    src = float_source(flat)
    doc = re.search(r"\\begin\s*\{document\}", src)
    doc_end = doc.end() if doc else 0
    app = appendix_start(src, doc_end) if region else None
    if region == "appendix" and app is None:
        return "default"
    first = _FIRST_FLOAT[kind].search(src, app if region == "appendix" else doc_end)  # a float, not a preamble definition
    app_end = appendices_end(src, app)   # \end{appendices}: the environment is a group, its settings end with it
    fmt, reset = "default", None
    for m in _THEFLOAT_RE.finditer(src):
        if region == "body" and app is not None and m.start() >= app and (app_end is None or m.start() < app_end):
            continue    # a setting inside the appendix is the appendix region's (the ones after \end{appendices} are body's again)
        if region == "appendix" and app_end is not None and m.start() >= app_end:
            break
        if m.group(1):
            if m.group(1) != kind:
                continue
            new_fmt, new_reset = _parse_thefloat_body(kind, m.group(2)), reset
        elif m.group(3):
            i = m.end()
            if m.group(5):
                i = max(match_brace(src, m.start(5), "[", "]"), m.start(5)) + 1
            what, i = read_arg(src, i)
            if (what or "").strip() != kind:
                continue
            within, _ = read_arg(src, i)
            within = (within or "").strip()
            if m.group(5):  # \numberwithin[\roman]{..}{..}: own format
                new_fmt, new_reset = "unknown", within
            elif m.group(3) == "counterwithout":
                new_fmt = fmt if m.group(4) else "arabic"
                new_reset = None if reset == within else reset
            else:
                new_fmt = fmt if m.group(4) else ("section", "thesection") if within == "section" else "unknown"
                new_reset = within
        else:
            if m.group(7) != kind:
                continue
            new_fmt = fmt
            new_reset = m.group(8) if m.group(6) == "addtoreset" else (None if reset == m.group(8) else reset)
        if _brace_depth(src, m.start()) > 0 or (first is not None and m.start() > first.start()):
            return "unknown"
        fmt, reset = new_fmt, new_reset
    if reset not in (None, "section"):
        return "unknown"
    if isinstance(fmt, tuple) and fmt[0] == "section":
        return ("section", fmt[1], reset == "section")
    if reset == "section":
        return "unknown"  # 1, 2, 1, 2 or a prefix that repeats: not a number code can link
    return fmt


_CLASS_DIR = None  # the paper's own archive folder (01_sources/files): a .cls shipped with the paper is THE class


def set_class_dir(path) -> None:
    """Register (or clear with None) the folder of the paper's archive. A class file the archive ships
    (quantumarticle.cls beside the .tex) is the class the PDF was typeset with; the host's TeX tree only
    stands in when the archive has none."""
    global _CLASS_DIR
    _CLASS_DIR = path


def _class_file_text(documentclass: str) -> str | None:
    """Contents of `{documentclass}.cls` (the archive's own file first), or of a path the source named, or None."""
    import shutil
    import subprocess
    from pathlib import Path as _P
    name = (documentclass or "article").strip()
    if _CLASS_DIR is not None and "/" not in name and not name.endswith(".cls"):
        try:
            own = sorted(_P(_CLASS_DIR).rglob(f"{name}.cls"))
        except OSError:
            own = []
        if own:
            return own[0].read_text(encoding="utf-8", errors="replace")
    if "/" in name or name.endswith(".cls"):
        path = _P(name)
    else:
        kpse = shutil.which("kpsewhich")
        if not kpse:
            return None
        try:
            out = subprocess.check_output([kpse, f"{name}.cls"], text=True, stderr=subprocess.DEVNULL).strip()
        except (subprocess.CalledProcessError, OSError):
            return None
        path = _P(out)
    if not path.is_file():
        return None
    return path.read_text(encoding="utf-8", errors="replace")


def class_maketitle_reading(documentclass: str, options=()) -> Reading:
    """Does the \\maketitle this class compiles for these \\documentclass options set \\thefootnote to \\fnsymbol?

    Reads the class file's own `\\if@titlepage .. \\else .. \\fi` structure (src/class_maketitle.py): article is
    notitlepage by default (maketitle sets \\fnsymbol), report and book are titlepage (it does not); the options
    `titlepage` / `notitlepage` decide. `value` None, with the reason in `why`, when the structure cannot be read."""
    text = _class_file_text(documentclass)
    if text is None:
        return Reading(None, f"{(documentclass or 'article').strip()}.cls cannot be read")
    return maketitle_reading(text, options, _class_file_text)


def class_maketitle_uses_fnsymbol(documentclass: str, options=()) -> bool | None:
    """True when the \\maketitle compiled for these options sets \\thefootnote to \\fnsymbol (article; report/book
    with `notitlepage`), False when it does not (report/book by default). None when the class file or its
    structure cannot be read: the caller must not guess "*"."""
    return class_maketitle_reading(documentclass, options).value


def class_thanks_prints_mark(documentclass: str) -> bool | None:
    """True when \\thanks prints a footnote mark (latex.ltx uses \\footnotemark).

    False when the class stores thanks as unmarked extra info (quantumarticle).
    None when the class file cannot be read.
    """
    text = _class_file_text(documentclass)
    if text is None:
        return None
    bodies: list[str] = []
    for rx in (r"\\(?:re)?newcommand\*?\s*\{\\thanks\}",
               r"\\(?:e|g|x|long)?def\\thanks(?![A-Za-z@])"):
        for m in re.finditer(rx, text):
            b = _macro_body(text, m.end())
            if b is not None:
                bodies.append(b)
    if not bodies:
        return True
    blob = "\n".join(bodies)
    for name in ("@thanks", "@addthanks"):
        if re.search(r"\\" + name + r"(?![A-Za-z@])", blob):
            for m in re.finditer(r"\\(?:e|g|x|long)?def\\" + name + r"(?![A-Za-z@])", text):
                b = _macro_body(text, m.end())
                if b:
                    blob += "\n" + b
    return bool(re.search(r"\\(?:footnotemark|footnotetext|@makefnmark)(?![A-Za-z@])", blob))


def _arg_footnotes(src: str, cmd_pos: int) -> list[int]:
    """Offsets of \\footnote inside the braced argument of a command at cmd_pos."""
    j = cmd_pos
    if j < len(src) and src[j] == "\\":
        j += 1
        while j < len(src) and src[j].isalpha():
            j += 1
    if j < len(src) and src[j] == "*":
        j += 1
    while j < len(src) and src[j].isspace():
        j += 1
    if j < len(src) and src[j] == "[":
        depth = 1
        j += 1
        while j < len(src) and depth:
            if src[j] == "[":
                depth += 1
            elif src[j] == "]":
                depth -= 1
            j += 1
        while j < len(src) and src[j].isspace():
            j += 1
    if j >= len(src) or src[j] != "{":
        return []
    arg, _end = read_arg(src, j)
    if arg is None:
        return []
    return [j + 1 + m.start() for m in re.finditer(r"\\footnote(?:text)?(?![A-Za-z])", arg)]

def documentclass_of(src: str) -> tuple[str, list[str]]:
    """(class name, options in force) of the source: the \\documentclass options plus any
    \\PassOptionsToClass{..}{class} before it. ("article", []) with no \\documentclass."""
    cls_m = re.search(r"\\documentclass(?:\s*\[([^\]]*)\])?\s*\{([^}]+)\}", src)
    if not cls_m:
        return "article", []
    cls = cls_m.group(2).strip()
    opts = [o.strip() for o in (cls_m.group(1) or "").split(",") if o.strip()]
    for p in re.finditer(r"\\PassOptionsToClass\s*\{([^}]*)\}\s*\{" + re.escape(cls) + r"\}", src[:cls_m.start()]):
        opts += [o.strip() for o in p.group(1).split(",") if o.strip()]
    return cls, opts


def title_scope_positions(src: str, mt_pos: int) -> list[int]:
    """Offsets of the notes that belong to \\maketitle: a \\footnote / \\footnotetext inside the argument of \\title,
    \\author or \\date before `mt_pos`, and every \\thanks before it (the command is the note). `src` has its comments and
    dead code dropped. footnote_label_plan numbers them, digest_counters asks the model about their marks."""
    title_positions: list[int] = []
    for m in re.finditer(r"\\(title|author|date)(?![A-Za-z])", src):
        if m.start() >= mt_pos:
            continue
        title_positions.extend(_arg_footnotes(src, m.start()))
    thanks_positions = [m.start() for m in re.finditer(r"\\thanks(?![A-Za-z])", src) if m.start() < mt_pos]
    # a note inside a DEFINITION (`\newcommand{\mytitle}{T\footnote{..}}`) is not a note at that place: the call site is
    # (the typeset view puts its expansion where the macro is used). Without definitions in the text: unchanged.
    found = sorted(set(title_positions + thanks_positions))
    if found:
        from src import typeset  # noqa: PLC0415
        spans = typeset.definition_spans(src)
        found = [p for p in found if not any(x <= p < y for x, y in spans)]
    return found


def footnote_label_plan(flat: str) -> FootnotePlan:
    """Document-level footnote labels per N-10.

    Maketitle-scope notes (\\footnote/\\thanks inside \\title/\\author, and bare
    \\thanks before \\maketitle) use \\fnsymbol when the class file says so.
    After \\maketitle the counter resets and abstract+body share arabic (or a
    preamble \\renewcommand\\thefootnote style).
    """
    plan = FootnotePlan()
    # the source as a typesetter prints it (float_source): a footnote that a paper's own macro or environment holds
    # (`\\newcommand{\\note}[1]{\\footnote{#1}}`, a float macro with a footnote in its caption) is a note the PDF
    # numbers and the XML holds; the written call sites do not show it. Same string as before without such macros.
    src = float_source(flat)
    cls, cls_options = documentclass_of(src)
    reading = class_maketitle_reading(cls, cls_options)
    uses = reading.value
    from src import counters as C  # noqa: PLC0415  (the model's verified `footnote` rows, when counters.json has them)
    from src import title_marks  # noqa: PLC0415  (the PDF: what the class really printed)
    model_fn = C.footnote_styles()
    model_title = model_fn.get("title")
    if model_title is not None:
        static_title = None if uses is None else ("fnsymbol" if uses else "arabic")
        if static_title is not None:
            C.log_disagreement("title footnote labels", model_title, static_title)
        uses = model_title == "fnsymbol"     # the verified row answers; a class code cannot read no longer needs a guess
    prints_mark = class_thanks_prints_mark(cls)
    plan.thanks_prints_mark = True if prints_mark is None else bool(prints_mark)

    # preamble renewcommand \\thefootnote
    preamble_end = re.search(r"\\begin\s*\{document\}", src)
    pre = src[: preamble_end.start()] if preamble_end else src[:2000]
    style = "arabic"
    if re.search(r"\\(?:renewcommand|def)\s*\\thefootnote\s*\{\s*\\alph\s*\{footnote\}", pre):
        style = "alph"
    elif re.search(r"\\(?:renewcommand|def)\s*\\thefootnote\s*\{\s*\\Alph\s*\{footnote\}", pre):
        style = "Alph"
    elif re.search(r"\\(?:renewcommand|def)\s*\\thefootnote\s*\{\s*\\roman\s*\{footnote\}", pre):
        style = "roman"
    elif re.search(r"\\(?:renewcommand|def)\s*\\thefootnote\s*\{\s*\\Roman\s*\{footnote\}", pre):
        style = "Roman"
    if model_fn.get("body") and model_fn["body"] != style:
        C.log_disagreement("footnote labels after \\maketitle", model_fn["body"], style)
        style = model_fn["body"]
    plan.style_after = style

    mt = re.search(r"\\maketitle\b", src)
    mt_pos = mt.start() if mt else (preamble_end.end() if preamble_end else 0)

    # maketitle-scope footnote positions: inside \title/\author before maketitle,
    # plus \thanks{...} (the thanks command itself is one note)
    scope_pos = title_scope_positions(src, mt_pos)
    title_style = ("fnsymbol" if uses else (model_title if model_title not in (None, "fnsymbol") else "arabic")) \
        if uses is not None else None
    # the PDF is the final arbiter of the mark style: it confirms or contradicts the class / model reading
    measured = title_marks.measure_title_mark(title_marks.registered_pdf(), src, scope_pos[0]) \
        if scope_pos and plan.thanks_prints_mark else None
    if measured is not None:
        if title_style is not None and measured.style != title_style:
            C.log_title_pdf(title_style, measured.style)
        title_style = measured.style
        uses = title_style == "fnsymbol"
    if uses is None:
        plan.warnings.append(
            f"N-10: could not read the \\maketitle of {cls}.cls ({reading.why}); title footnote labels stay arabic "
            f"(no fnsymbol guess)")
        uses, title_style = False, "arabic"
    plan.uses_fnsymbol = bool(uses)
    if plan.thanks_prints_mark:
        for i, _ in enumerate(scope_pos, start=1):
            plan.title_labels.append(_format_fn(i, title_style))

    # post-maketitle footnotes (not already counted in title scope), as LaTeX numbers them:
    # \footnote and \footnotemark step the counter, \footnotetext prints the current value
    # and steps nothing. A paired \footnotetext is emitted at its mark (latexfix.footnote_text),
    # so it takes the mark's number at the mark's place.
    scope_set = set(scope_pos)
    tail = src[mt_pos:]
    paired = {m.start() + mt_pos: (mark.start() + mt_pos if mark else None)
              for m, mark, _arg, _end in footnote_parts(tail)}
    events = []  # (pos, kind, explicit [n] or None, match)
    for m in re.finditer(r"\\footnote(mark|text)?(?![A-Za-z])\s*(?:\[([^\]]*)\])?", tail):
        events.append((mt_pos + m.start(), m.group(1) or "note", m.group(2), m))
    for m in re.finditer(r"\\(setcounter|addtocounter)\s*\{footnote\}\s*\{(-?\d+)\}"
                         r"|\\(?:ref)?stepcounter\s*\{footnote\}", tail):
        events.append((mt_pos + m.start(), "counter", None, m))
    counter = 0
    placed = []  # (position the note is emitted at, label)
    mark_labels = {}
    for pos, kind, opt, m in sorted(events, key=lambda e: e[0]):
        if kind == "counter":
            if m.group(1) == "setcounter":
                counter = int(m.group(2))
            elif m.group(1) == "addtocounter":
                counter += int(m.group(2))
            else:
                counter += 1
            continue
        if pos in scope_set:
            continue
        if kind == "note":
            if opt is not None:
                # \footnote[n]{..}: explicit mark, the counter does not move.
                # [0] is the 1404 MSC/funding pattern (not a sequential body note).
                if opt.strip() != "0":
                    placed.append((pos, opt.strip()))
                continue
            counter += 1
            placed.append((pos, _format_fn(counter, style)))
        elif kind == "mark":
            if opt is None:
                counter += 1
            mark_labels[pos] = opt.strip() if opt is not None else _format_fn(counter, style)
        elif pos in paired and paired[pos] is not None:
            placed.append((paired[pos], mark_labels.get(paired[pos], _format_fn(counter, style))))
        elif opt is None:
            placed.append((pos, _format_fn(counter, style)))
    plan.main_labels = [label for _pos, label in sorted(placed)]
    return plan
