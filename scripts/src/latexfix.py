"""Rewrites for LaTeX pandoc reads badly: algorithm pseudocode and mhchem \\ce{}."""

from __future__ import annotations

import re

from src.texutil import read_arg, scan_math

# command -> (line template, args, indent change before, indent change after)
# {0},{1} are the arguments; ** marks bold keywords.
_ALG = {
    "state": ("{0}", 0, 0, 0), "statex": ("{0}", 0, 0, 0),
    "if": ("**if** ${0}$ **then**", 1, 0, 1), "elsif": ("**else if** ${0}$ **then**", 1, -1, 1),
    "elseif": ("**else if** ${0}$ **then**", 1, -1, 1),
    "else": ("**else**", 0, -1, 1), "endif": ("**end if**", 0, -1, 0),
    "for": ("**for** ${0}$ **do**", 1, 0, 1), "forall": ("**for all** ${0}$ **do**", 1, 0, 1),
    "endfor": ("**end for**", 0, -1, 0), "while": ("**while** ${0}$ **do**", 1, 0, 1),
    "endwhile": ("**end while**", 0, -1, 0), "repeat": ("**repeat**", 0, 0, 1),
    "until": ("**until** ${0}$", 1, -1, 0), "loop": ("**loop**", 0, 0, 1), "endloop": ("**end loop**", 0, -1, 0),
    "function": ("**function** {0}(${1}$)", 2, 0, 1), "endfunction": ("**end function**", 0, -1, 0),
    "procedure": ("**procedure** {0}(${1}$)", 2, 0, 1), "endprocedure": ("**end procedure**", 0, -1, 0),
    "return": ("**return** {0}", 0, 0, 0), "require": ("**Require:** {0}", 0, 0, 0),
    "ensure": ("**Ensure:** {0}", 0, 0, 0), "input": ("**Input:** {0}", 0, 0, 0),
    "output": ("**Output:** {0}", 0, 0, 0),
}
_CMD = re.compile(r"\\(" + "|".join(sorted(_ALG, key=len, reverse=True)) + r")(?![A-Za-z])", re.I)
_COMMENT = re.compile(r"\\(Comment|COMMENT)\s*")
_ALGO_ENV = re.compile(r"\\begin\{(algorithmic)\}(\[[^\]]*\])?(.*?)\\end\{algorithmic\}", re.S)
ALG_LINE = "\\jatsalgline"
_UNNUMBERED_ALG = {"require", "ensure", "input", "output", "statex"}
_CLOSERS = {"endif", "endfor", "endwhile", "until", "endloop", "endfunction", "endprocedure"}


def _bold(s: str) -> str:
    return re.sub(r"\*\*(.+?)\*\*", r"\\textbf{\1}", s)


def _comments(s: str) -> str:
    out, i = [], 0
    for m in _COMMENT.finditer(s):
        arg, j = read_arg(s, m.end())
        if arg is None:
            continue
        out.append(s[i:m.start()] + f"\\quad $\\triangleright$ {arg}")
        i = j
    return "".join(out) + s[i:]


_PROSE = re.compile(r"(?<![\\A-Za-z])[A-Za-z]{3,}\s+[A-Za-z]{2,}\s+[A-Za-z]{3,}(?![A-Za-z])")  # "number of iterations"


def _parse_every(opt: str | int | None) -> int | None:
    if isinstance(opt, int):
        return opt if opt > 0 else None
    if not opt:
        return None
    m = re.fullmatch(r"\s*\[?\s*(\d+)\s*\]?\s*", str(opt))
    return int(m.group(1)) if m and int(m.group(1)) > 0 else None


def _printed_words(cmd: str, tpl: str) -> str:
    """The template with the keywords the paper prints (\\algrenewcommand\\algorithmicrequire{\\textbf{Input:}} -> "Input:"),
    from the verified `printed_text` rows of 03_latex_digest/style.json; unchanged without them (src/style.py)."""
    from src import style  # noqa: PLC0415
    return style.algorithm_template(cmd, tpl)


def _parse_algorithmic(inner: str, every: int | None = None) -> dict:
    every = _parse_every(every)
    matches = list(_CMD.finditer(inner))
    if not matches:
        return {"steps": [], "lead": inner.strip(), "trails": [], "max_depth": 0, "every": every,
                "numbered_items": 0, "unbalanced": False}
    steps = []
    trails = []
    depth = 0
    line_no = 0
    unbalanced = False
    for k, m in enumerate(matches):
        cmd = m.group(1).lower()
        tpl, nargs, before, after = _ALG[cmd]
        tpl = _printed_words(cmd, tpl)
        i = m.end()
        args = []
        for _ in range(nargs):
            a, i = read_arg(inner, i)
            args.append(a or "")
        if nargs and any("$" in a or _PROSE.search(a) for a in args):  # text conditions: no math wrapper
            tpl = tpl.replace("${0}$", "{0}").replace("${1}$", "{1}")
        stop = matches[k + 1].start() if k + 1 < len(matches) else len(inner)
        rest = inner[i:stop].strip()
        trail = ""
        if nargs == 0 and "{0}" in tpl:
            text = tpl.format(rest)
        elif nargs == 0:
            text = tpl
            if rest:
                if cmd in _CLOSERS and not _COMMENT.match(rest):
                    trail = re.sub(r"^\\\\(\[[^\]]*\])?\s*", "", rest).strip()
                else:
                    text += " " + re.sub(r"^\\\\(\[[^\]]*\])?\s*", "", rest)
        else:
            text = tpl.format(*args)
            if rest:
                text += " " + re.sub(r"^\\\\(\[[^\]]*\])?\s*", "", rest)
        if depth + before < 0:
            unbalanced = True
        depth = max(0, depth + before)
        if not text.strip():  # e.g. "\State \Return x": the Return line carries it
            depth = max(0, depth + after)
            continue
        if cmd not in _UNNUMBERED_ALG:
            line_no += 1
            lbl = f"{line_no}:" if (every and line_no % every == 0) else ""
        else:
            lbl = ""
        steps.append({"depth": depth, "label": lbl, "tex": _comments(_bold(text)), "cmd": cmd})
        if trail:
            trails.append(trail)
        if depth + after < 0:
            unbalanced = True
        depth = max(0, depth + after)
    if depth != 0:
        unbalanced = True
    max_depth = (max(s["depth"] for s in steps) + 1) if steps else 0
    numbered = sum(1 for s in steps if s["label"])
    lead = inner[:matches[0].start()].strip()
    return {"steps": steps, "lead": lead, "trails": trails, "max_depth": max_depth, "every": every,
            "numbered_items": numbered, "unbalanced": unbalanced}


def algorithmic_outline(inner: str, opt: str | int | None = None) -> dict:
    """Summary of one algorithmic block (step count, nesting depth, numbering) for fidelity."""
    clean = re.sub(r"\\label\s*\{[^}]*\}", "", inner)
    parsed = _parse_algorithmic(clean, _parse_every(opt))
    return {"items": len(parsed["steps"]), "max_depth": parsed["max_depth"], "every": parsed["every"],
            "numbered_items": parsed["numbered_items"], "unbalanced": parsed["unbalanced"]}


def detect_unsupported_pseudocode(tex: str) -> list[str]:
    """What the paper uses of algorithm2e that is not converted (src/algo2e.py: the simple forms are), each naming the
    command, so fidelity can fail loud. [] when there is none."""
    from src import algo2e
    return algo2e.unsupported(tex)


def algorithmic_to_list(inner: str, every: int | str | None = None) -> str:
    return steps_to_list(_parse_algorithmic(inner, _parse_every(every)), inner)


def steps_to_list(parsed: dict, inner: str = "") -> str:
    """The nested itemize of parsed steps ({depth, label, tex}); `inner` is what stays when there are none."""
    steps = parsed["steps"]
    if not steps:
        return inner
    out = ["\\begin{itemize}"]
    cur = 0
    has_item_at = {0: False}
    for s in steps:
        d = s["depth"]
        while cur < d:
            if not has_item_at.get(cur):
                out.append(f"\\item {ALG_LINE}{{}}")
            out.append("\\begin{itemize}")
            cur += 1
            has_item_at[cur] = False
        while cur > d:
            out.append("\\end{itemize}")
            cur -= 1
        out.append(f"\\item {ALG_LINE}{{{s['label']}}} {s['tex']}")
        has_item_at[cur] = True
    while cur > 0:
        out.append("\\end{itemize}")
        cur -= 1
    out.append("\\end{itemize}")
    lead = parsed["lead"]
    res = (lead + "\n\n" if lead else "") + "\n".join(out)
    if parsed["trails"]:
        res += "\n\n" + "\n\n".join(parsed["trails"])
    return res


def algorithms(body: str, flat: str | None = None) -> str:
    """\\begin{algorithm}..\\caption{C}\\label{L}.. -> \\begin{algorithm}[C]\\label{L}..; algorithmic -> nested list.
    `algorithm*` (the two-column float) is the same float: it is written back as `algorithm`, the environment the theorem table,
    the walker and every check know.
    A float written with algorithm2e (`flat` is the flattened source: its options, its \\SetKw names) becomes the same nested
    list (src/algo2e.py); one it cannot read is left as it is and `detect_unsupported_pseudocode` names why."""
    from dataclasses import replace
    from src import algo2e
    setup = algo2e.Setup.from_flat(flat)
    state = replace(setup.state)

    def float_(m: re.Match) -> str:
        nonlocal state
        if m.group("tog"):    # \SetAlgoLined \DontPrintSemicolon ... between two floats: the next float reads the new state
            state.toggle(m.group(0)[1:])
            return ""
        inner = m.group("inner")
        cap = re.search(r"\\caption\s*", inner)
        title = ""
        if cap:
            arg, j = read_arg(inner, cap.end())
            if arg is not None:
                title = f"[{arg}]"
                inner = inner[:cap.start()] + inner[j:]
        labels = re.findall(r"\\label\{[^}]*\}", inner)
        for lab in labels:
            inner = inner.replace(lab, "", 1)
        if setup.is_algorithm2e(inner):
            conv, state = algo2e.convert(inner, setup, state)
            if conv is not None:
                inner = conv
        return f"\\begin{{algorithm}}{title}{''.join(labels)}{inner}\\end{{algorithm}}"
    body = algo2e.ANY_RE.sub(float_, body)
    return _ALGO_ENV.sub(lambda m: algorithmic_to_list(m.group(3), m.group(2)), body)


# ---- mhchem -------------------------------------------------------------
# plain Unicode, not math: a bare \\rightarrow would become an untokenized formula
_ARROWS = [("<=>", "⇌"), ("<->", "↔"), ("->", "→"), ("<-", "←")]


def ce_to_text(expr: str) -> str:
    """Common mhchem forms: formulas (H2O, SO4^2-), charges, states, arrows, hydrates."""
    out = []
    for tok in re.split(r"(\s+|<=>|<->|->|<-|\s\+\s)", expr):
        if not tok:
            continue
        hit = dict(_ARROWS).get(tok.strip())
        if hit:
            out.append(hit)
            continue
        if tok.isspace() or tok.strip() == "+":
            out.append(tok)
            continue
        t = tok.replace("*", "·")
        t = re.sub(r"\^\{?([0-9]*[+\-])\}?", lambda m: f"\\textsuperscript{{{m.group(1).replace('-', '−')}}}", t)
        t = re.sub(r"\^\{([^}]*)\}|\^(\S)", lambda m: f"\\textsuperscript{{{m.group(1) or m.group(2)}}}", t)
        t = re.sub(r"_\{([^}]*)\}|_(\d+)", lambda m: f"\\textsubscript{{{m.group(1) or m.group(2)}}}", t)
        t = re.sub(r"(?<=[A-Za-z)\]])(\d+)", r"\\textsubscript{\1}", t)  # H2O -> H_2O; leading 2 in 2H2 stays
        out.append(t)
    return "".join(out)


def mhchem(text: str) -> str:
    """\\ce{..} / \\pu{..} in text -> text. Inside a formula they stay: tex-math keeps the
    author's TeX, and the MathML converters read \\ce themselves."""
    if "\\ce" not in text and "\\pu" not in text:
        return text
    math = [(s.start, s.end) for s in scan_math(text)]
    out, i = [], 0
    for m in re.finditer(r"\\(ce|pu)(?![A-Za-z])\s*", text):
        if m.start() < i or any(a <= m.start() < b for a, b in math):
            continue
        arg, j = read_arg(text, m.end())
        if arg is None:
            continue
        out.append(text[i:m.start()] + (ce_to_text(arg) if m.group(1) == "ce" else arg.replace("*", "·")))
        i = j
    return "".join(out) + text[i:]


INCLUDESVG_RE = re.compile(r"\\includesvg\s*(\[[^\]]*\])?\s*\{([^}]*)\}")


def includesvg(text: str) -> str:
    """\\includesvg[opts]{name} (svg package) -> \\includegraphics[opts]{name.svg}: the SVG itself is the figure."""
    def sub(m: re.Match) -> str:
        name = m.group(2).strip()
        if not name.lower().endswith(".svg"):
            name += ".svg"
        return f"\\includegraphics{m.group(1) or ''}{{{name}}}"
    return INCLUDESVG_RE.sub(sub, text)


# ---- \newcolumntype and subequations -------------------------------------
# pandoc stops on "#1" in a body \newcolumntype and cannot read a custom column
# letter (x{42}); the definitions are expanded into the tabular specs instead.
# subequations only changes numbering (5a, 5b); pandoc would hide the formula.
_NEWCOLTYPE = re.compile(r"\\newcolumntype\s*")
_SPEC_ENV = re.compile(r"\\begin\s*\{(tabular\*?|tabularx|tabulary|array|longtable|supertabular|xtabular)\}")


def column_types(text: str, defs_from: str | None = None) -> str:
    """Remove \\newcolumntype definitions from text and expand the custom letters (defined in
    defs_from, default text) inside tabular/array column specs."""
    defs: dict[str, tuple[int, str]] = {}

    def scan(src: str, remove: bool) -> str:
        out, pos = [], 0
        for m in _NEWCOLTYPE.finditer(src):
            if m.start() < pos:
                continue
            name, i = read_arg(src, m.end())
            nargs, j = read_arg(src, i, optional=True)
            body, k = read_arg(src, j)
            if name is None or body is None or len(name.strip()) != 1:
                continue
            defs[name.strip()] = (int(nargs) if nargs and nargs.strip().isdigit() else 0, body)
            out.append(src[pos:m.start()])
            pos = k
        out.append(src[pos:])
        return "".join(out) if remove else src

    if defs_from is not None:
        scan(defs_from, False)
    text = scan(text, True)

    def expand(spec: str, depth: int = 0) -> str:
        out, i = [], 0
        while i < len(spec):
            ch = spec[i]
            if ch in "{[":  # skip groups: p{40pt}, >{\centering}, @{}
                close = "}" if ch == "{" else "]"
                d, j = 0, i
                while j < len(spec):
                    d += spec[j] == ch
                    d -= spec[j] == close
                    j += 1
                    if d == 0:
                        break
                out.append(spec[i:j])
                i = j
                continue
            if ch == "\\":
                m = re.match(r"\\([A-Za-z@]+|.)", spec[i:])
                out.append(m.group(0))
                i += len(m.group(0))
                continue
            if ch == "!" and i + 1 < len(spec) and spec[i + 1] == "{":  # !{\color{gray}\vline}: a rule or nothing
                arg, i = read_arg(spec, i + 1)
                out.append("|" if arg and "vline" in arg else "")
                continue
            if ch == "S" and "S" not in defs:  # siunitx S[table-format=..] column: pandoc reads no S
                out.append("c")
                i += 1
                if i < len(spec) and spec[i] == "[":
                    _, i = read_arg(spec, i, optional=True)
                continue
            if ch in defs and depth < 5:
                n, body = defs[ch]
                i += 1
                for a in range(1, n + 1):
                    arg, i = read_arg(spec, i)
                    body = body.replace(f"#{a}", arg or "")
                out.append(expand(body, depth + 1))
                continue
            out.append(ch)
            i += 1
        return "".join(out)

    out, pos = [], 0
    for m in _SPEC_ENV.finditer(text):
        i = m.end()
        if m.group(1) in ("tabular*", "tabularx", "tabulary"):
            _, i = read_arg(text, i)  # width
        _, i = read_arg(text, i, optional=True)  # [t]
        j = i
        spec, k = read_arg(text, i)
        if spec is None:
            continue
        out.append(text[pos:j])
        out.append("{" + expand(spec) + "}")
        pos = k
    out.append(text[pos:])
    return "".join(out)


SUBEQ_BEGIN, SUBEQ_END = "\x00SUBEQ<\x00", "\x00SUBEQ>\x00"


def subequations(text: str) -> str:
    """Unwrap subequations, leaving markers: normalize numbers the group 5a, 5b, ..."""
    text = re.sub(r"\\begin\s*\{subequations\}", f" {SUBEQ_BEGIN} ", text)
    return re.sub(r"\\end\s*\{subequations\}", f" {SUBEQ_END} ", text)


STACK_CELL = re.compile(r"\\(makecell|thead|tabularcell|Centerstack|shortstack)\*?(?![A-Za-z])")


def stacked_cells(text: str) -> str:
    """\\shortstack[l]{a \\\\ b}, \\makecell{..}: pandoc drops the whole cell (and reads
    \\\\ inside as a row end); keep the words as one line: {a b}."""
    out, pos = [], 0
    for m in STACK_CELL.finditer(text):
        if m.start() < pos:
            continue
        i = m.end()
        opt, j = read_arg(text, i, optional=True)
        if opt is not None:
            i = j
        arg, j = read_arg(text, i)
        if arg is None:
            continue
        inner = re.sub(r"\\\\\*?(\s*\[[^\]]*\])?", " ", stacked_cells(arg))
        out.append(text[pos:m.start()])
        out.append("{" + inner + "}")
        pos = j
    out.append(text[pos:])
    return "".join(out)


def starred_tables(text: str) -> str:
    r"""\begin{table*} (a two-column-wide table): pandoc reads the tabular but silently drops its
    \caption; the width is layout, so read it as \begin{table}."""
    return re.sub(r"\\(begin|end)(\s*)\{table\*\}", r"\\\1\2{table}", text)


_TABLE_FLOAT = re.compile(r"(\\begin\s*\{table\}(?:\[[^\]]*\])?)(.*?)(\\end\s*\{table\})", re.S)
_AFTER_CAPTION = re.compile(r"(?:\s*(?:\\label\s*\{[^{}]*\}|XJATSLABEL\d{4}X))*")


def split_table_floats(text: str) -> str:
    r"""One table float holding two tables, each with its own \caption: pandoc gives every table
    the LAST caption and the first is lost. Each table with its caption is a float of its own."""
    def one(m: re.Match) -> str:
        head, inner, tail = m.groups()
        if _PANEL_TOKEN.search(inner) and table_panels(m.group(0)) != m.group(0):
            return m.group(0)   # a float of panels (subtable, \subfloat, \subcaptionbox, minipage + \subcaption): table_panels keeps it whole
        cuts, pos = [], 0
        for c in re.finditer(r"\\caption(?![A-Za-z])\s*", inner):
            if c.start() < pos:
                continue
            j = c.end()
            opt, k = read_arg(inner, j, optional=True)  # \caption[short]{long}
            if opt is not None:
                j = k
            arg, j = read_arg(inner, j)
            if arg is None:
                continue
            j = _AFTER_CAPTION.match(inner, j).end()
            cuts.append(j)
            pos = j
        pieces, last = [], 0
        first_tab = TAB_TOKEN.search(inner)
        starts = [c.start() for c in re.finditer(r"\\caption(?![A-Za-z])", inner)]
        if first_tab and starts and len(starts) == len(cuts) and starts[0] < first_tab.start():
            # captions above their tables: cut after the last \\end{tabular} before the next caption
            for i in range(len(cuts) - 1):
                ends = [t.end() for t in TAB_TOKEN.finditer(inner, cuts[i], starts[i + 1]) if t.group(1) == "end"]
                if ends and TAB_TOKEN.search(inner, starts[i + 1]):
                    pieces.append(inner[last:ends[-1]])
                    last = ends[-1]
            cuts = []
        for j in cuts[:-1]:
            if TAB_TOKEN.search(inner, last, j) and TAB_TOKEN.search(inner, j):
                pieces.append(inner[last:j])
                last = j
        if not pieces:
            return m.group(0)
        pieces.append(inner[last:])
        return "".join(f"{head}{p}{tail}\n" for p in pieces).rstrip("\n")
    return _TABLE_FLOAT.sub(one, text)


TAB_TOKEN = re.compile(r"\\(begin|end)\s*\{(tabular\*?|tabularx|tabulary)\}")




def table_notes(text: str) -> str:
    r"""Wrap trailing legend material inside a table float as jatstablefoot (FIX-06).

    After the last \\end{tabular|tabularx|tabulary|longtable} and before \\end{table},
    non-caption/label material becomes \\begin{jatstablefoot}…\\end{jatstablefoot}
    so pandoc emits Div.jatstablefoot and the walker nests <table-wrap-foot>.
    Also wraps threeparttable's tablenotes environment the same way.

    Layout scaffolding around a caption (minipage / center / hfill / vspace) is
    not a legend — only chunks with reader-visible prose are wrapped. Corpus
    impact of FIX-06 is papers with a real trailing Notes/parbox, not side-by-
    side minipage+caption layouts (e.g. 1409).
    """
    _LAYOUT = re.compile(
        r"\\(?:hfill|vfill|centering|raggedright|raggedleft|noindent|smallskip|"
        r"medskip|bigskip|vspace\*?|hspace\*?)\b\s*(?:\[[^\]]*\])?"
        r"(?:\{[^{}]*\})?"
        # any begin/end env except tablenotes / jatstablefoot (those are legends or already wrapped)
        r"|\\(?:begin|end)\s*\{(?!tablenotes|jatstablefoot)[A-Za-z*]+\}"
        r"(?:\[[^\]]*\])?(?:\{[^{}]*\})?"
        r"|\\addtolength\s*\{[^{}]*\}\s*\{[^{}]*\}"
        r"|\\(?:tiny|scriptsize|footnotesize|small|normalsize|large|Large|LARGE|huge|Huge)\b"
        r"|XJATSLABEL\d+X"
        r"|\\label\s*\{[^{}]*\}"
    )

    def _has_legend_prose(chunk: str) -> bool:
        """True when chunk has reader-visible text beyond layout/caption scaffolding."""
        from src.texutil import read_arg
        s = chunk
        # drop captions (keep checking the rest)
        out = []
        pos = 0
        while pos < len(s):
            m = re.match(r"\\caption(?![A-Za-z])\s*", s[pos:])
            if m:
                j = pos + m.end()
                opt, k = read_arg(s, j, optional=True)
                if opt is not None:
                    j = k
                arg, j2 = read_arg(s, j)
                if arg is None:
                    out.append(s[pos])
                    pos += 1
                    continue
                pos = j2
                continue
            out.append(s[pos])
            pos += 1
        s = "".join(out)
        s = _LAYOUT.sub(" ", s)
        s = re.sub(r"\s+", " ", s).strip()
        # prose: at least one letter (Notes:, parbox text, etc.)
        return bool(re.search(r"[A-Za-z]", s))

    def one(m: re.Match) -> str:
        head, inner, tail = m.groups()
        from src.texutil import read_arg
        # threeparttable tablenotes -> jatstablefoot
        inner2 = re.sub(
            r"\\begin\s*\{tablenotes\}(.*?)\\end\s*\{tablenotes\}",
            lambda mm: "\\begin{jatstablefoot}" + mm.group(1) + "\\end{jatstablefoot}",
            inner, flags=re.S)
        ends = list(TAB_TOKEN.finditer(inner2))
        last_end = None
        for t in ends:
            if t.group(1) == "end":
                last_end = t
        for t in re.finditer(r"\\end\s*\{longtable\*?\}", inner2):
            last_end = t if last_end is None or t.start() > last_end.start() else last_end
        if last_end is None:
            return head + inner2 + tail
        after = inner2[last_end.end():]
        if not after.strip() or not _has_legend_prose(after):
            return head + inner2 + tail
        pieces = []
        pos = 0
        buf_start = 0
        while pos < len(after):
            ws = re.match(r"\s+", after[pos:])
            if ws:
                pos += ws.end()
                continue
            cmd = re.match(r"\\(caption|label)(?![A-Za-z])\s*", after[pos:])
            if cmd:
                chunk = after[buf_start:pos]
                if chunk.strip():
                    pieces.append(("foot" if _has_legend_prose(chunk) else "keep", chunk))
                elif chunk:
                    pieces.append(("keep", chunk))  # preserve inter-piece whitespace
                j = pos + cmd.end()
                if cmd.group(1) == "caption":
                    opt, k = read_arg(after, j, optional=True)
                    if opt is not None:
                        j = k
                    arg, j = read_arg(after, j)
                    if arg is None:
                        j = pos + cmd.end()
                else:
                    arg, j = read_arg(after, j)
                    if arg is None:
                        j = pos + cmd.end()
                pieces.append(("keep", after[pos:j]))
                pos = j
                buf_start = pos
                continue
            # also treat XJATSLABEL tokens as keepable label stand-ins
            labtok = re.match(r"XJATSLABEL\d+X", after[pos:])
            if labtok:
                chunk = after[buf_start:pos]
                if chunk.strip():
                    pieces.append(("foot" if _has_legend_prose(chunk) else "keep", chunk))
                elif chunk:
                    pieces.append(("keep", chunk))
                pieces.append(("keep", after[pos:pos + labtok.end()]))
                pos += labtok.end()
                buf_start = pos
                continue
            nxt = re.search(r"\\(?:caption|label)(?![A-Za-z])|XJATSLABEL\d+X", after[pos:])
            end = pos + nxt.start() if nxt else len(after)
            pos = end
        chunk = after[buf_start:]
        if chunk.strip():
            pieces.append(("foot" if _has_legend_prose(chunk) else "keep", chunk))
        elif chunk:
            # keep trailing whitespace so \\label{}\\end{table} is not glued
            pieces.append(("keep", chunk))
        if not any(k == "foot" for k, _ in pieces):
            return head + inner2 + tail
        rebuilt = []
        for kind, chunk in pieces:
            if kind == "foot":
                rebuilt.append("\\begin{jatstablefoot}" + chunk + "\\end{jatstablefoot}")
            else:
                rebuilt.append(chunk)
        return head + inner2[: last_end.end()] + "".join(rebuilt) + tail

    return re.sub(
        r"(\\begin\s*\{table\}(?:\[[^\]]*\])?)(.*?)(\\end\s*\{table\})",
        one, text, flags=re.S)



def nested_tabulars(text: str) -> str:
    r"""A tabular inside a table cell (\tabincell{c}{a \\ b} expands to one) is a stacked
    cell, not a table: keep its words as one line {a b}, like \makecell."""
    out, pos, depth, start = [], 0, 0, None
    for m in TAB_TOKEN.finditer(text):
        if m.group(1) == "begin":
            depth += 1
            if depth == 2:
                start = m.start()
        else:
            if depth == 2 and start is not None:
                head = TAB_TOKEN.match(text, start)
                i = head.end()
                if head.group(2) in ("tabular*", "tabularx", "tabulary"):
                    _, i = read_arg(text, i)  # width
                opt, j = read_arg(text, i, optional=True)
                if opt is not None:
                    i = j
                _, i = read_arg(text, i)  # column spec
                inner = text[i:m.start()]
                inner = re.sub(r"\\\\\*?(\s*\[[^\]]*\])?", " ", inner)
                inner = re.sub(r"(?<!\\)&", " ", inner)
                inner = re.sub(r"\\(hline|toprule|midrule|bottomrule)(?![A-Za-z])", " ", inner)
                out.append(text[pos:start])
                out.append("{" + inner + "}")
                pos = m.end()
                start = None
            depth = max(0, depth - 1)
    out.append(text[pos:])
    return "".join(out)


LONE_GRAPHIC_RE = re.compile(r"\s*\\includegraphics\*?\s*(?:\[[^\]]*\])?\s*\{[^{}]+\}\s*")


def unwrap_boxes(text: str) -> str:
    """\\resizebox{w}{h}{\\begin{tabular}..}, \\scalebox{s}{..}: pandoc cannot read the box, keeps
    it raw, and then loses the float's \\caption; the scaling is layout, so keep only the table."""
    out, pos = [], 0
    for m in re.finditer(r"\\(resizebox|scalebox|parbox)\*?(?![A-Za-z])", text):
        if m.start() < pos:
            continue
        i = m.end()
        if m.group(1) == "parbox":  # \\parbox[pos][height][inner-pos]{width}{..}
            for _ in range(3):
                opt, j = read_arg(text, i, optional=True)
                if opt is None:
                    break
                i = j
        ok = True
        for _ in range(2 if m.group(1) == "resizebox" else 1):
            arg, i = read_arg(text, i)
            if arg is None:
                ok = False
                break
        if not ok:
            continue
        if m.group(1) == "scalebox":
            opt, j = read_arg(text, i, optional=True)
            if opt is not None:
                i = j
        arg, j = read_arg(text, i)
        if arg is not None and m.group(1) != "parbox" and LONE_GRAPHIC_RE.fullmatch(arg):
            # \resizebox{8cm}{6cm}{\includegraphics{a.eps}}: pandoc keeps it raw and the image
            # depends on a model decision (1005.3002: 5 of 21 images dropped); the box is
            # only scaling, so keep the plain \includegraphics
            out.append(text[pos:m.start()])
            out.append(arg.strip())
            pos = j
            continue
        if arg is None or not re.search(r"\\begin\s*\{(?:tabular|tabularx|tabular\*|tabulary|array)\}", arg):
            continue
        out.append(text[pos:m.start()])
        out.append(unwrap_boxes(arg))
        pos = j
    out.append(text[pos:])
    return tex_boxes(wrapfloats(adjustbox_env(compact_graphics("".join(out)))))


def compact_graphics(text: str) -> str:
    """\\includegraphics<newline>{a.eps}: pandoc 3 fails on the whole document ("unexpected Tok")
    when the argument is on the next line; TeX ignores that whitespace, so drop it."""
    return re.sub(r"(\\includegraphics\*?)\s*(\[[^\]]*\])?\s*(?=\{)",
                  lambda m: m.group(1) + (m.group(2) or ""), text)


TEX_BOX_RE = re.compile(r"\\[hv]box\s*(?:(?:to|spread)\s*-?[\d.]*\s*(?:\\[A-Za-z]+|[a-z]{2})\s*)?(?=\{)")


def tex_boxes(text: str) -> str:
    """Plain-TeX \\hbox to \\linewidth{\\hss <images or tabular> \\hss}: pandoc cannot read the box
    and the figure loses its graphics; the box is layout, keep its content (glue dropped)."""
    out, pos = [], 0
    for m in TEX_BOX_RE.finditer(text):
        if m.start() < pos:
            continue
        arg, j = read_arg(text, m.end())
        if arg is None or not re.search(r"\\includegraphics|\\begin\s*\{(?:tabular|tabularx|tabular\*|array)\}", arg):
            continue
        out.append(text[pos:m.start()])
        out.append(re.sub(r"\\(?:hss|hfil{1,3}|vss|vfil{1,3})(?![A-Za-z])", " ", tex_boxes(arg)))
        pos = j
    out.append(text[pos:])
    return "".join(out)


WRAP_BEGIN = re.compile(r"\\begin\s*\{wrap(figure|table)\}\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}\s*(?:\[[^\]]*\])?\s*(?:\{(?:[^{}]|\{[^{}]*\})*\})?")


def wrapfloats(text: str) -> str:
    """wrapfigure/wraptable (text flows around them) are a figure/table: pandoc cannot read them."""
    text = WRAP_BEGIN.sub(lambda m: "\\begin{" + m.group(1) + "}", text)
    return re.sub(r"\\end\s*\{wrap(figure|table)\}", lambda m: "\\end{" + m.group(1) + "}", text)


ADJUSTBOX_RE = re.compile(r"\\begin\s*\{adjustbox\}\s*\{[^{}]*\}(.*?)\\end\s*\{adjustbox\}", re.S)


def adjustbox_env(text: str) -> str:
    """\\begin{adjustbox}{max width=..} around a tabular is scaling only (layout): keep the table,
    or pandoc reads the tabular as a paragraph of raw LaTeX."""
    return ADJUSTBOX_RE.sub(
        lambda m: m.group(1) if re.search(r"\\begin\s*\{(?:tabular|tabularx|tabular\*|tabulary|array)\}", m.group(1))
        else m.group(0), text)


PAGE_LAYOUT_RE = re.compile(r"\\(?:pagenumbering|pagestyle|thispagestyle)\s*\{[^{}]*\}")
# \setlength\tabcolsep{-.0cm} with an unbraced register: pandoc prints the length as text
LENGTH_SET_RE = re.compile(r"\\(?:setlength|addtolength)\s*\\[A-Za-z@]+\s*\{[^{}]*\}")
# \\begin{footnotesize} ... \\end{footnotesize}: pandoc (raw_tex) keeps the whole environment as one raw
# block, so a table and its caption inside it are lost; the size is layout, keep the content
SIZE_ENV_RE = re.compile(r"\\(?:begin|end)\s*\{(?:tiny|scriptsize|footnotesize|small|normalsize|large|Large|LARGE|huge|Huge)\}")
# set-up commands in the body that print nothing: \pgfplotsset{..}, \tikzset{..},
# \algrenewcommand\algorithmicindent{0.5em}
SETUP_RE = re.compile(r"\\(pgfplotsset|tikzset|usetikzlibrary|usepgfplotslibrary|algrenewcommand|algnewcommand)(?![A-Za-z])")


def close_stray_groups(text: str) -> str:
    """A `{` that is never closed (`({\\textit{i.e.}, ...)` - TeX runs on, pandoc fails at \\end{document}):
    close each such group at the end of its own paragraph. Balanced text is returned unchanged."""
    stack, i, n = [], 0, len(text)
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "%":
            j = text.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "{":
            stack.append(i)
        elif c == "}" and stack:
            stack.pop()
        i += 1
    if not stack:
        return text
    ends = []
    for k in stack:
        m = re.compile(r"\n[ \t]*\n|\\par(?![A-Za-z])|\\end\{document\}").search(text, k)
        ends.append(m.start() if m else n)
    for e in sorted(ends, reverse=True):
        text = text[:e] + "}" + text[e:]
    return text


def _top_split(text: str, sep: str) -> list[str]:
    """Split at `sep` (a regex) outside braces."""
    parts, depth, last, i = [], 0, 0, 0
    pat = re.compile(sep)
    while i < len(text):
        c = text[i]
        if c == "\\":
            m = pat.match(text, i) if depth == 0 else None
            if m:
                parts.append(text[last:i])
                last = i = m.end()
                continue
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
        elif depth == 0:
            m = pat.match(text, i)
            if m:
                parts.append(text[last:i])
                last = i = m.end()
                continue
        i += 1
    parts.append(text[last:])
    return parts


HALIGN_RE = re.compile(r"\\halign(?![A-Za-z])\s*(?:(?:to|spread)\s*[^{]*?)?(?=\{)")
ALIGN_GLUE_RE = re.compile(r"\\(?:omit|hfil+|hss|hfill|hrulefill|relax|allowbreak)(?![A-Za-z])\s*")
MULTISPAN_RE = re.compile(r"^\s*\\multispan\s*\{?\s*(\d+)\s*\}?")


def halign_tables(text: str) -> str:
    """Plain-TeX \\halign{preamble\\cr row\\cr ...} (pandoc cannot read it) -> a tabular with as many
    columns as the preamble; \\omit/\\hfil glue dropped, \\multispan N -> \\multicolumn{N}{c}{..}."""
    out, pos = [], 0
    for m in HALIGN_RE.finditer(text):
        if m.start() < pos:
            continue
        body, j = read_arg(text, m.end())
        if body is None:
            continue
        rows = _top_split(body, r"\\(?:cr|crcr)(?![A-Za-z])")
        ncol = len(_top_split(rows[0], "&"))
        lines = []
        for row in rows[1:]:
            row = row.strip()
            while row.startswith("\\hline"):
                lines.append("\\hline")
                row = row[len("\\hline"):].strip()
            if not row:
                continue
            cells = []
            for cell in _top_split(row, "&"):
                ms = MULTISPAN_RE.match(cell)
                cell = ALIGN_GLUE_RE.sub(" ", cell[ms.end():] if ms else cell).strip()
                cells.append(f"\\multicolumn{{{ms.group(1)}}}{{c}}{{{cell}}}" if ms and ms.group(1) != "1" else cell)
            lines.append(" & ".join(cells) + " \\\\")
        out.append(text[pos:m.start()])
        out.append("\\begin{tabular}{" + "c" * ncol + "}\n" + "\n".join(lines) + "\n\\end{tabular}")
        pos = j
    out.append(text[pos:])
    return "".join(out)


# plain-TeX register set-up in the body (A&A/Planck table macros): prints nothing, but pandoc
# prints the dimensions as text or fails outright (\\vskip-\\lastskip -> "unexpected \\lastskip")
_DIM = r"-?\s*[\d.]+\s*(?:pt|mm|cm|in|em|ex|bp|sp|pc)"
TEX_REGISTER_RE = re.compile(
    r"\\(?:newdimen|newskip|newcount|newbox)\s*\\[A-Za-z@]+"
    r"|\\[A-Za-z@]+\s*=\s*(?:" + _DIM + r"|\\(?:wd|ht|dp)\s*\d+|\\(?:textwidth|columnwidth|linewidth|hsize))(?![A-Za-z])"
    r"|\\catcode\s*`\\?.\s*=\s*(?:\\active|\d+)"
    r"|\\def\s*[^A-Za-z\\\s{]\s*\{[^{}]*(?:\{[^{}]*\}[^{}]*)*\}"
    r"|\\[vh]skip\s*(?:-\s*\\lastskip|" + _DIM + r"(?:\s*plus\s*" + _DIM + r")?(?:\s*minus\s*" + _DIM + r")?)")
SETBOX_RE = re.compile(r"\\setbox\s*(?:\\[A-Za-z@]+|\d+)\s*=?\s*\\[hv]box\s*(?:(?:to|spread)\s*[^{]*?)?(?=\{)")


def tex_registers(text: str) -> str:
    """Drop register set-up; \\setbox\\x=\\vbox{..}: keep the content when it is a table or graphic
    (the box is printed later with \\box/\\copy), else drop it (a measuring box: \\setbox0=\\hbox{+}).
    An active character defined as a space (\\catcode`*=\\active \\def*{\\kern\\digitwidth}) is removed
    up to the end of its group/table, so "**146.1" prints "146.1"."""
    for m in list(re.finditer(r"\\catcode\s*`\\?(.)\s*=\s*\\active", text))[::-1]:
        c = m.group(1)
        d = re.compile(r"\\def\s*" + re.escape(c) + r"\s*\{\s*\\(?:kern|hskip|hphantom|phantom|enspace|quad)").search(text, m.end())
        if not d:
            continue
        e = re.compile(r"\\endgroup|\\end\{table\*?\}").search(text, d.end())
        e = e.start() if e else len(text)
        k = text.find("}", d.end())
        region = text[k + 1:e]
        text = text[:k + 1] + re.sub(r"(?<!\\)" + re.escape(c), "", region) + text[e:]
    out, pos = [], 0
    for m in SETBOX_RE.finditer(text):
        if m.start() < pos:
            continue
        arg, j = read_arg(text, m.end())
        if arg is None:
            continue
        out.append(text[pos:m.start()])
        if re.search(r"\\(?:begin\{tabular|halign|includegraphics)", arg):
            out.append(tex_registers(arg))
        pos = j
    out.append(text[pos:])
    text = "".join(out)
    text = re.sub(r"\\(?:box|copy)\s*\\[A-Za-z@]+", "", text)
    # \\def\\eprinttmp@#1arXiv:#2 [#3]#4@{..} left in the body: pandoc cannot read delimited parameters
    # or @-names (fails on the whole document); they print nothing
    out, pos = [], 0
    for m in re.finditer(r"\\[egx]?def\s*\\([A-Za-z@]+)([^{]*)(?=\{)", text):
        if m.start() < pos or not ("@" in m.group(1) or re.sub(r"#\d|\s", "", m.group(2))):
            continue
        arg, j = read_arg(text, m.end())
        if arg is None:
            continue
        out.append(text[pos:m.start()])
        pos = j
    out.append(text[pos:])
    return TEX_REGISTER_RE.sub("", "".join(out))


def caption_paragraphs(text: str) -> str:
    """A blank line inside \\caption{..} (legal: \\caption is \\long) makes pandoc fail on the whole
    document; a caption is one paragraph in JATS anyway, so the break becomes a space."""
    out, pos = [], 0
    for m in re.finditer(r"\\caption(?![A-Za-z])\*?\s*(?:\[[^\]]*\]\s*)?", text):
        if m.start() < pos:
            continue
        arg, j = read_arg(text, m.end())
        if arg is None or not re.search(r"\n[ \t]*\n", arg):
            continue
        out.append(text[pos:m.start()])
        out.append(text[m.start():j].replace(arg, re.sub(r"\n(?:[ \t]*\n)+", "\n", arg)))
        pos = j
    out.append(text[pos:])
    return "".join(out)


def noalign(text: str) -> str:
    """\\noalign{\\vskip 3pt\\hrule\\vskip 4pt} between table rows: pandoc fails on the whole document
    (unexpected \\lastskip). Spacing only -> nothing; anything with a rule (\\hrule, \\doubleline) -> \\hline."""
    out, pos = [], 0
    for m in re.finditer(r"\\noalign(?![A-Za-z])\s*", text):
        if m.start() < pos:
            continue
        arg, j = read_arg(text, m.end())
        if arg is None:
            continue
        rest = re.sub(r"\\(?:vskip|vspace\*?|kern|smallskip|medskip|bigskip)\s*\{?\s*-?[\d.]*\s*(?:[a-z]{2})?\s*(?:plus\s*-?[\d.]*\s*[a-z]{2})?\s*\}?", "", arg)
        out.append(text[pos:m.start()])
        out.append("\\hline " if rest.strip() else "")
        pos = j
    out.append(text[pos:])
    return "".join(out)


def page_layout(text: str) -> str:
    r"""Drop \pagenumbering{arabic}, \pagestyle{empty}, \pgfplotsset{..}...: print nothing
    (pandoc leaks the argument as text or leaves the command unread)."""
    text = caption_paragraphs(tex_registers(halign_tables(noalign(SIZE_ENV_RE.sub("", LENGTH_SET_RE.sub("", PAGE_LAYOUT_RE.sub("", text)))))))
    out, last = [], 0
    for m in SETUP_RE.finditer(text):
        if m.start() < last:
            continue
        i = m.end()
        if m.group(1).startswith("alg"):
            c = re.compile(r"\s*\\[A-Za-z@]+").match(text, i)
            if not c:
                continue
            i = c.end()
        arg, j = read_arg(text, i)
        if arg is None:
            continue
        out.append(text[last:m.start()])
        last = j
    return "".join(out) + text[last:]


FOOTNOTE_PART_RE = re.compile(r"\\footnote(mark|text)(?![A-Za-z])\s*(?:\[([^\]]*)\])?")


def footnote_parts(text: str) -> list[tuple[re.Match, re.Match | None, str, int]]:
    r"""Each \footnotetext{X} with its \footnotemark: (text match, mark match or None, X, end of
    the \footnotetext). Marks and texts pair in order, first mark with first text (the idiom
    `A\footnotemark B\footnotemark \footnotetext{a}\footnotetext{b}`, with or without the
    \addtocounter set-up between); a text with an optional [n] takes the open mark with the same
    [n] when there is one. A text with no open mark before it stands alone (None)."""
    open_marks: list[re.Match] = []
    out = []
    for m in FOOTNOTE_PART_RE.finditer(text):
        if m.group(1) == "mark":
            open_marks.append(m)
            continue
        arg, end = read_arg(text, m.end())
        if arg is None:
            continue
        mark = None
        if open_marks:
            same = [k for k in open_marks if m.group(2) is not None and k.group(2) == m.group(2)]
            mark = same[0] if same else open_marks[0]
            open_marks.remove(mark)
        out.append((m, mark, arg, end))
    return out


def footnote_text(text: str) -> str:
    r"""\footnotemark ... \footnotetext{X} is one footnote that pandoc drops: the text
    moves to its mark (footnote_parts) as \footnote{X}; a \footnotetext with no mark
    before it becomes \footnote{X} where it stands."""
    edits = []  # (start, end, replacement)
    for m, mark, arg, end in footnote_parts(text):
        if mark is not None:
            edits.append((mark.start(), mark.end(), "\\footnote{" + arg + "}"))
            edits.append((m.start(), end, ""))
        else:
            edits.append((m.start(), end, "\\footnote{" + arg + "}"))
    for start, end, repl in sorted(edits, reverse=True):
        text = text[:start] + repl + text[end:]
    return text


LIST_ENV_RE = re.compile(r"\\(begin|end)\s*\{([A-Za-z]+\*?)\}|\\item(?![A-Za-z])\s*(?=\[)")
LIST_ENVS = {"itemize", "enumerate", "compactitem", "compactenum", "inparaenum", "asparaenum", "description"}


def custom_list_envs(text: str, custom: dict[str, str]) -> str:
    """\\begin{steps}..\\end{steps} for an enumitem \\newlist{steps}{enumerate}{1} (the digest's
    other_definitions, src/digest_forms.list_envs: {name: base}): renamed to the base list, so pandoc
    reads a real list and item_labels treats its \\item[..] like any enumerate. The inline bases
    (enumerate*) become the plain list."""
    custom = {n: b.rstrip("*") for n, b in (custom or {}).items() if n and n not in LIST_ENVS}
    if not custom:
        return text
    pat = re.compile(r"(\\(?:begin|end)\s*\{)(" + "|".join(re.escape(n) for n in sorted(custom, key=len, reverse=True)) + r")\}")
    return pat.sub(lambda m: m.group(1) + custom[m.group(2)] + "}", text)


def verified_model_lists(text: str, candidates: dict[str, str]) -> dict[str, str]:
    r"""The model's `list` environments (src/facts.list_envs: package/class names with a base list) that code finds
    to be plain lists in this text: every \begin{name} is followed, past an optional [..] and a \label, by an \item.
    A list that takes other arguments (tasks: \begin{tasks}(2)) is not renamed: its argument would print."""
    ok: dict[str, str] = {}
    for name, base in candidates.items():
        begins = re.findall(r"\\begin\s*\{" + re.escape(name) + r"\}", text)
        plain = re.findall(r"\\begin\s*\{" + re.escape(name) + r"\}\s*(?:\[[^\]]*\]\s*)?(?:\\label\s*\{[^}]*\}\s*)?\\item(?![A-Za-z@])", text)
        if begins and len(begins) == len(plain):
            ok[name] = base
    return ok


def rename_model_proofs(text: str, names) -> str:
    r"""\begin{IEEEproof}..\end{IEEEproof} for the model's verified `proof` environments (a package's, not the paper's
    own): written as the amsthm `proof` pandoc reads (head "Proof." and the optional title included)."""
    names = [n for n in names if n and n.rstrip("*") != "proof"]
    if not names:
        return text
    pat = re.compile(r"(\\(?:begin|end)\s*\{)(" + "|".join(re.escape(n) for n in sorted(names, key=len, reverse=True)) + r")\}")
    return pat.sub(lambda m: m.group(1) + "proof}", text)


def item_labels(text: str, custom_lists: dict[str, str] | None = None) -> str:
    """\\item[ii)] in itemize/enumerate: pandoc drops the optional label (the words are lost), so it is
    written as \\jatsitemlabel{ii)}, which the walker turns into the item's <label>. Description
    lists keep \\item[term] (pandoc reads that as the term). custom_lists: enumitem \\newlist
    environments of this document ({name: base}); they behave as their base list (custom_list_envs)."""
    from src.texutil import read_arg
    text = custom_list_envs(text, custom_lists or {})
    out, pos, stack = [], 0, []
    for m in LIST_ENV_RE.finditer(text):
        if m.start() < pos:
            continue
        if m.group(1):
            if m.group(2) in LIST_ENVS:
                if m.group(1) == "begin":
                    stack.append(m.group(2))
                elif stack:
                    stack.pop()
            continue
        if not stack or stack[-1] == "description":
            continue
        arg, end = read_arg(text, m.end(), optional=True)
        if arg is None:
            continue
        out.append(text[pos:m.start()] + "\\item \\jatsitemlabel{" + arg + "} ")
        pos = end
    return "".join(out) + text[pos:]


# \makebox[0pt][l]{X}, \framebox[w][c]{X}: pandoc keeps the box raw (and the word check then
# counts the position letter); width/position are layout, the content prints -> \mbox{X}
BOX_OPT_RE = re.compile(r"\\(makebox|framebox)(?![A-Za-z])(?=\s*\[)|\\(?:rlap|llap|clap)(?![A-Za-z])(?=\s*\{)")


def box_options(text: str) -> str:
    out, pos = [], 0
    for m in BOX_OPT_RE.finditer(text):
        if m.start() < pos:
            continue
        i = m.end()
        for _ in range(2):
            opt, j = read_arg(text, i, optional=True)
            if opt is None:
                break
            i = j
        arg, j = read_arg(text, i)
        if arg is None:
            continue
        out.append(text[pos:m.start()])
        out.append("\\mbox{" + box_options(arg) + "}")
        pos = j
    out.append(text[pos:])
    return "".join(out)


def after_expansion(text: str) -> str:
    """Body after macro expansion (normalize.protect): a macro body can bring register set-up
    (\\vskip-\\lastskip in an A&A table macro) or a blank line into a \\caption, both fatal for pandoc.
    Only the token-safe fixes (no \\setbox handling: its box may hold formula tokens)."""
    # \S\ref{x} / \item\label{x}: a token right after a control word would be read as part of its
    # name (\SXJATSREF0001X); an empty group keeps them apart
    text = re.sub(r"(\\[A-Za-z]+?)(?=XJATS[A-Z]+\d+X)", r"\1{}", text)
    return caption_paragraphs(TEX_REGISTER_RE.sub("", text))


TABLE_PANELS_MARK = "jatstable"   # the placement option the walker reads (pandoc keeps it as the Figure's latex-placement)


def _outer_caption(inside: str) -> bool:
    """True when the float holds a \\caption outside its subfigure panels."""
    depth, i = 0, 0
    for m in re.finditer(r"\\(begin|end)\s*\{subfigure\}|\\caption(?![A-Za-z@])", inside):
        if m.group(1):
            depth += 1 if m.group(1) == "begin" else -1
        elif depth == 0:
            return True
    return False


_PANEL_CALL = re.compile(r"\\(subfloat|subcaptionbox)(\*?)(?![A-Za-z@])")
_PANEL_TOKEN = re.compile(r"\\begin\s*\{subtable\}|\\subfloat(?![A-Za-z@])|\\subcaptionbox(?![A-Za-z@])|\\subcaption(?![A-Za-z@])")
_LABELS = re.compile(r"\\label\s*\{[^{}]*\}")


def _panel_env(content: str, caption: str | None, plain: str = "") -> str:
    r"""One panel as the environment pandoc reads: the content, then the caption and the labels the caption carried
    (`\subfloat[Cap\label{x}]`: the label names the panel, as it does after `\caption` in a subtable). `plain`: caption
    words of a panel that prints no letter (`\subcaptionbox*`): kept as text after the content, never dropped."""
    if caption is None:
        return "\\begin{subfigure}{\\linewidth}" + content + (("\\par " + plain) if plain else "") + "\\end{subfigure}"
    labels = "".join(_LABELS.findall(caption))
    return ("\\begin{subfigure}{\\linewidth}" + content + "\\caption{" + _LABELS.sub("", caption).strip() + "}" + labels
            + "\\end{subfigure}")


def panel_calls(inside: str) -> str:
    r"""`\subfloat[list][caption]{content}` (subfig) and `\subcaptionbox[list]{caption}[width][ipos][pos]{content}`
    (subcaption) of a table float, written as the `subfigure` environment pandoc reads (it keeps both commands raw and
    loses the float's own caption with them). A panel is captioned when it has an optional caption argument
    (`\subfloat[..]`, also an empty one) or is not starred (`\subcaptionbox`): only a captioned panel prints a letter, as
    `integrity._captioned_panel_kinds` reads it. A call whose arguments cannot be read is left as written."""
    out, pos = [], 0

    def braced(i: int) -> bool:   # read_arg takes a bare token for an argument: a panel's are always braced
        return inside[i:].lstrip().startswith("{")
    for m in _PANEL_CALL.finditer(inside):
        if m.start() < pos:
            continue
        i = m.end()
        if m.group(1) == "subfloat":
            opts = []
            for _ in range(2):
                o, j = read_arg(inside, i, optional=True)
                if o is None:
                    break
                opts.append(o)
                i = j
            if not braced(i):
                continue
            content, j = read_arg(inside, i)
            caption = (opts[-1] if opts else None)
        else:
            _short, i = read_arg(inside, i, optional=True)
            if not braced(i):
                continue
            cap, i = read_arg(inside, i)
            if cap is None:
                continue
            for _ in range(3):
                o, j = read_arg(inside, i, optional=True)
                if o is None:
                    break
                i = j
            if not braced(i):
                continue
            content, j = read_arg(inside, i)
            caption = None if m.group(2) else cap
        if content is None:
            continue
        out.append(inside[pos:m.start()] + _panel_env(content, caption, plain=cap if m.group(1) == "subcaptionbox" and m.group(2) else ""))
        pos = j
    out.append(inside[pos:])
    return "".join(out)


def _minipage_panels(inside: str) -> str:
    r"""`\begin{minipage}{w} ... \subcaption{cap} ... \end{minipage}` in a table float: the subcaption package makes it a
    panel of the `subtable` counter exactly as `\begin{subtable}` is, so it is written as one (`subfigure` with a `\caption`).
    A minipage without `\subcaption` (typed `(a)` / `(b)` text, a layout box) stays as it is: typed markers are the paper's text,
    not a counter the walker could number. pandoc reads `\subcaption` as the float's own caption and loses the words of
    all but the last."""
    if "\\subcaption" not in inside:
        return inside
    out, pos = [], 0
    for m in re.finditer(r"\\begin\s*\{minipage\}(?:\s*\[[^\]]*\])?(?:\s*\{[^{}]*\})?", inside):
        if m.start() < pos:
            continue
        depth, end = 1, None
        for e in re.finditer(r"\\(begin|end)\s*\{minipage\}", inside[m.end():]):
            depth += 1 if e.group(1) == "begin" else -1
            if depth == 0:
                end = (m.end() + e.start(), m.end() + e.end())
                break
        if end is None:
            continue
        body = inside[m.end():end[0]]
        caps = list(re.finditer(r"\\subcaption(?![A-Za-z@*])", body))
        if len(caps) != 1 or re.search(r"\\begin\s*\{minipage\}", body):
            continue
        c = caps[0]
        _short, i = read_arg(body, c.end(), optional=True)
        cap, i = read_arg(body, i)
        if cap is None:
            continue
        out.append(inside[pos:m.start()])
        rest = body[:c.start()] + body[i:]
        out.append(_panel_env(_LABELS.sub("", rest), cap + "".join(_LABELS.findall(rest))))   # a \label after \subcaption names the panel
        pos = end[1]
    out.append(inside[pos:])
    return "".join(out)


def table_panels(text: str) -> str:
    r"""A table float that holds panels, in a shape pandoc can read.

    The panels are `subtable` environments, `\subfloat[..]{..}` (subfig), `\subcaptionbox{..}{..}` (subcaption) or a
    minipage that holds a `\subcaption` (subcaption). pandoc has none of them: it keeps each as a raw block (or reads a
    `\subcaption` as the float's own caption) and drops the outer `\caption` and `\label` (a `table` with no tabular of its
    own), so the float's caption, its label and every panel's table were lost to the walker. pandoc does read `figure` /
    `subfigure` as a Figure with nested Figures, and a `tabular` inside one as a Table. The float is therefore written for
    pandoc only, as

        \begin{figure}[jatstable] ... \begin{subfigure}{w} \begin{tabular} .. \caption{..} \end{subfigure} ... \end{figure}

    and the walker (jats_walk `_table_group`) reads the marker option and writes a <table-wrap-group> whose nested
    <table-wrap> panels carry the caption package's letters, as a <fig-group> does for figures. A `table` without panels
    is not touched: the same string comes back."""
    if not _PANEL_TOKEN.search(text):
        return text
    out, pos = [], 0
    for m in re.finditer(r"\\begin\s*\{(table\*?)\}(?:\s*\[[^\]]*\])?", text):
        if m.start() < pos:
            continue
        env, depth, end = m.group(1), 1, None
        for e in re.finditer(r"\\(begin|end)\s*\{" + re.escape(env) + r"\}", text[m.end():]):
            depth += 1 if e.group(1) == "begin" else -1
            if depth == 0:
                end = (m.end() + e.start(), m.end() + e.end())
                break
        if end is None:
            continue
        inside = text[m.end():end[0]]
        if not _PANEL_TOKEN.search(inside):
            continue
        inside = re.sub(r"\\(begin|end)(\s*)\{subtable\}", r"\\\1\2{subfigure}", inside)
        inside = _minipage_panels(panel_calls(inside))
        if not re.search(r"\\begin\s*\{subfigure\}", inside):   # a \subcaption that stayed outside a minipage: not a panel
            continue
        if not _outer_caption(inside):   # pandoc lends a lone panel's caption to a float that has none: say it is empty
            inside += "\\caption{}"
        out.append(text[pos:m.start()] + "\\begin{figure}[" + TABLE_PANELS_MARK + "]" + inside + "\\end{figure}")
        pos = end[1]
    out.append(text[pos:])
    return "".join(out)


APPENDICES_END_MARK = "\\jatsendappendices"   # the marker the walker reads as "the appendix region ends here"


def appendices_env(text: str) -> str:
    r"""`\begin{appendices} .. \end{appendices}` (the appendix package) in a shape pandoc can read.

    pandoc (latex+raw_tex) keeps an unknown environment whole as ONE raw block: the headings and floats inside it never
    reach the walker (a model decision per raw node would have to rewrite the whole appendix). The environment is only a
    region marker (the headings inside say what each is: structure roles), so `\begin` goes and `\end` becomes a marker
    paragraph the walker reads (`jats_walk.Walker._unwrap_appendices`): the appendix sections end there and the body goes
    on, not as the back's post-appendix sections. The same string comes back when the text has no such environment."""
    if "appendices" not in text:
        return text
    out = re.sub(r"\\begin\s*\{appendices\}", "", text)
    return re.sub(r"\\end\s*\{appendices\}", lambda _m: "\n\n" + APPENDICES_END_MARK + "\n\n", out)
