"""algorithm2e pseudocode (the SIMPLE forms) -> the step list the algorithmic path already renders (REVIEW r3-2).

An `algorithm` float whose body is written with algorithm2e (`\\KwIn{..}`, `\\For{c}{body}`, `\\uIf/\\ElseIf/\\Else`, `\\Repeat`,
`\\KwRet{x}\\;`) is read here into the same steps the `algorithmic` path makes (src/latexfix.py: depth, label, text), so the XML is
the same nested `<list list-content="algorithm">`, and fidelity's outline compare (steps, nesting, numbering) and the order /
style_words checks verify it like any other algorithm.

What is converted: the keyword commands `\\KwIn \\KwOut \\KwData \\KwResult` (and a paper's own `\\SetKwInOut` / `\\SetKwInput`
names), the inline keywords `\\KwRet \\Return \\KwTo` (and a paper's own `\\SetKw` names), `\\If \\uIf \\eIf \\ElseIf \\uElseIf \\Else
\\uElse \\For \\ForEach \\ForAll \\ForPar \\While \\Repeat` and their one-line `\\l..` forms, `\\;` line ends, `\\tcc` / `\\tcp`
comments, `\\SetAlgoLined \\SetAlgoVlined \\SetAlgoNoLine \\SetAlgoNoEnd \\SetAlgoLongEnd \\SetAlgoShortEnd \\DontPrintSemicolon
\\PrintSemicolon \\LinesNumbered \\LinesNotNumbered`, and the package options that say the same.

The words a paper prints for a keyword (`\\SetKw{KwRet}{give back}`) are the verified `printed_text` rows
(`kind: keyword`, src/style.py), never read here: a keyword the paper defines and no row verifies, a language option, and every
multi-word definition (`\\SetKwIF \\SetKwFor \\SetKwBlock \\SetKwRepeat \\SetKwProg \\SetKwFunction \\SetAlgorithmName ...`) are
reported as problems that name the command; the float is then left as it is and fidelity's `algorithm` check fails loud.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field, replace

from src.texutil import read_arg, scan_math, strip_comments

# ---------------------------------------------------------------------------
# Tables
# ---------------------------------------------------------------------------

# package options that change nothing the XML shows (placement, rules, caption numbering, the language the paper keeps English)
SAFE_OPTIONS = frozenset(
    "plain plainruled boxed ruled algoruled boxruled tworuled algopart algochapter algosection resetcount noresetcount "
    "titlenumbered titlenotnumbered algonl algo2e figure slide dotocloa onelanguage english englishkw fillcomment nofillcomment "
    "scleft sright norelsize rightnl hanginginout hangingcomment noalgohanging endfloat procnumbered".split())
# options that set the state a float starts in
STATE_OPTIONS = frozenset("lined vlined noline noend longend shortend linesnumbered linesnumberedhidden commentsnumbered "
                          "inoutnumbered nosemicolon".split())

# `\Name` that change the state; the rest of the algorithm is read with the new state
TOGGLES = ("SetAlgoLined", "SetLine", "SetAlgoVlined", "SetVline", "SetAlgoNoLine", "SetNoline", "SetAlgoNoEnd", "SetAlgoLongEnd",
           "SetAlgoShortEnd", "DontPrintSemicolon", "dontprintsemicolon", "PrintSemicolon", "printsemicolon", "LinesNumbered",
           "LinesNotNumbered", "LinesNumberedHidden")
TOGGLE_RE = r"\\(?:" + "|".join(TOGGLES) + r")(?![A-Za-z@])"
# layout commands with this many arguments: dropped inside an algorithm (their effect is the PDF's)
LAYOUT_ARGS = {"SetAlFnt": 1, "SetAlCapFnt": 1, "SetAlCapNameFnt": 1, "SetInd": 2, "SetNlSty": 3, "SetNlSkip": 1,
               "SetAlgoNlRelativeSize": 1, "SetAlgoSkip": 1, "SetAlgoInsideSkip": 1, "SetKwSty": 1, "SetCommentSty": 1,
               "SetAlCapSkip": 1, "IncMargin": 1, "DecMargin": 1, "SetAlgoCaptionSeparator": 1, "SetEndCharOfAlgoLine": 1,
               "SetFuncSty": 1, "SetArgSty": 1, "SetDataSty": 1, "SetProcNameSty": 1, "SetProcArgSty": 1, "SetFuncArgSty": 1,
               "SetTitleSty": 2, "SetAlgoRefRelativeSize": 1, "RestyleAlgo": 1, "SetFillComment": 0, "SetNoFillComment": 0}
# layout words inside a step ("\\small \\KwIn{..}"): removed from the text of a line
_LAYOUT_WORD = re.compile(r"\\(?:small|footnotesize|scriptsize|tiny|normalsize|large|Large|relax|centering|noindent|medskip|"
                          r"smallskip|bigskip|raggedright|raggedleft|sffamily|rmfamily|ttfamily|bfseries|upshape|"
                          r"vspace\*?\s*\{[^{}]*\}|hspace\*?\s*\{[^{}]*\})(?![A-Za-z@])\s*")

# the definitions and commands of algorithm2e this module does not read (a multi-word keyword form, procedures, switches, hand
# placed indentation): named in the message, the float is not converted
UNSUPPORTED_DEFS = ("SetKwIF", "SetKwIf", "SetKwIfElseIf", "SetKwFor", "SetKwBlock", "SetKwRepeat", "SetKwSwitch", "SetKwProg",
                    "SetKwProgFn", "SetKwFunction", "SetKwData", "SetKwArray", "SetKwComment", "SetKwHangingKw", "SetKwInParam",
                    "SetAlgorithmName", "SetStartEndCondition", "SetAlgoRefName", "SetAlgoRefRelativeSize", "SetKwArg")
UNSUPPORTED_BODY = ("Begin", "Switch", "Case", "uCase", "lCase", "Other", "uOther", "lOther", "Indp", "Indm", "Indpp", "Indmm",
                    "nl", "lnl", "nllabel", "KwHData", "ShowLn", "ShowLnLabel", "nlset", "lnlset", "Hlne", "KwSty", "ArgSty", "FuncSty",
                    "DataSty", "ProcSty", "ProcNameSty", "ProcFnt", "CommentSty", "SetKwSwitch")
UNSUPPORTED_ENVS = ("procedure", "function", "algorithm2e", "algorithm2e*")

# predefined keyword commands: kind "inout" prints "Word: text" as a line of its own, kind "inline" prints the word in front of its
# argument (the words are src/style.py STATIC_ALG2E, or the verified rows)
PREDEFINED = {"KwIn": "inout", "KwOut": "inout", "KwData": "inout", "KwResult": "inout",
              "KwTo": "bare", "KwRet": "inline", "Return": "inline"}

# block commands: name -> (head word, middle word, end word, closes)
_IF = {"If": ("if", "then", "if", True), "uIf": ("if", "then", "if", False), "ElseIf": ("else if", "then", "if", True),
       "uElseIf": ("else if", "then", "if", False)}
_ELSE = {"Else": True, "uElse": False}
_FOR = {"For": ("for", "do", "for"), "ForEach": ("foreach", "do", "foreach"), "ForAll": ("forall", "do", "forall"),
        "ForPar": ("for", "do in parallel", "forpar"), "While": ("while", "do", "while")}
# one-line forms: name -> (the block command it shortens, arguments)
_LINE = {"lIf": "If", "lElseIf": "ElseIf", "lElse": "Else", "leIf": "eIf", "lFor": "For", "lForEach": "ForEach",
         "lForAll": "ForAll", "lForPar": "ForPar", "lWhile": "While", "lRepeat": "Repeat"}
_COMMENTS = {"tcc": ("/* ", " */"), "tcp": ("// ", "")}

ALG2E_COMMANDS = (set(PREDEFINED) | set(_IF) | set(_ELSE) | set(_FOR) | set(_LINE) | {"eIf", "Repeat", "BlankLine", "tcc", "tcp"}
                  | set(UNSUPPORTED_BODY))
_CMD = re.compile(r"\\(;|[A-Za-z@]+)(\*?)")
_DEF = re.compile(r"\\(SetKw(?:Input|InOut)?)(\*?)\s*(?=\{)")
_PLAIN = re.compile(r"[^\\{$]+|\$")
_PKG = re.compile(r"\\(?:usepackage|RequirePackage)\s*(?:\[([^\]]*)\])?\s*\{([^}]*)\}")


# ---------------------------------------------------------------------------
# State and set-up
# ---------------------------------------------------------------------------

@dataclass
class State:
    """What changes how the next lines print: the commands and options above, in the order the paper gives them."""
    vlined: bool = False         # \SetAlgoVlined: a vertical line instead of the `end` words
    end_mode: str = "short"      # short: "end" / long: "end if" / none
    numbered: bool = False
    comments_numbered: bool = False
    inout_numbered: bool = False
    semicolon: bool = True

    def prints_end(self) -> bool:
        return not self.vlined and self.end_mode != "none"

    def toggle(self, name: str) -> None:
        name = {"SetLine": "SetAlgoLined", "SetVline": "SetAlgoVlined", "SetNoline": "SetAlgoNoLine",
                "dontprintsemicolon": "DontPrintSemicolon", "printsemicolon": "PrintSemicolon"}.get(name, name)
        if name in ("SetAlgoLined", "SetAlgoNoLine"):
            self.vlined = False
        elif name == "SetAlgoVlined":
            self.vlined = True
        elif name == "SetAlgoNoEnd":
            self.end_mode = "none"
        elif name == "SetAlgoLongEnd":
            self.end_mode = "long"
        elif name == "SetAlgoShortEnd":
            self.end_mode = "short"
        elif name == "DontPrintSemicolon":
            self.semicolon = False
        elif name == "PrintSemicolon":
            self.semicolon = True
        elif name == "LinesNumbered":
            self.numbered = True
        elif name in ("LinesNotNumbered", "LinesNumberedHidden"):
            self.numbered = False

    def option(self, opt: str) -> None:
        if opt == "linesnumbered":
            self.toggle("LinesNumbered")
        elif opt == "linesnumberedhidden":
            self.toggle("LinesNumberedHidden")
        elif opt == "commentsnumbered":
            self.comments_numbered = True
        elif opt == "inoutnumbered":
            self.inout_numbered = True
        elif opt == "nosemicolon":
            self.toggle("DontPrintSemicolon")
        else:
            self.toggle({"lined": "SetAlgoLined", "vlined": "SetAlgoVlined", "noline": "SetAlgoNoLine", "noend": "SetAlgoNoEnd",
                         "longend": "SetAlgoLongEnd", "shortend": "SetAlgoShortEnd"}[opt])


@dataclass
class Setup:
    """The paper's algorithm2e set-up, from its flattened source: the state a float starts in, the keyword commands the paper
    defines (name -> (kind, the word its definition gives)), and the problems no float can be converted around."""
    state: State = field(default_factory=State)
    defs: dict = field(default_factory=dict)
    problems: list = field(default_factory=list)
    loaded: bool = False

    @classmethod
    def from_flat(cls, flat: str | None) -> "Setup":
        out = cls()
        if not flat:
            return out
        text = _clean(flat)
        pre = re.split(r"\\begin\s*\{document\}", text, maxsplit=1)[0]
        for m in _PKG.finditer(pre):
            if "algorithm2e" not in [p.strip() for p in m.group(2).split(",")]:
                continue
            out.loaded = True
            for opt in (o.strip() for o in (m.group(1) or "").split(",")):
                if not opt:
                    continue
                if opt in STATE_OPTIONS:
                    out.state.option(opt)
                elif opt not in SAFE_OPTIONS:
                    out.problems.append(f"algorithm2e option [{opt}] (the words or the layout it prints are not verified)")
        for m in _DEF.finditer(text):
            kind = m.group(1)
            arg1, j = read_arg(text, m.end())
            arg2, _ = read_arg(text, j) if arg1 is not None else (None, j)
            name = (arg1 or "").strip().lstrip("\\")
            if m.group(2) or arg1 is None or arg2 is None or not re.fullmatch(r"[A-Za-z]+", name):
                out.problems.append(f"algorithm2e command \\{kind}{m.group(2)} (only the plain two-argument form is supported)")
                continue
            out.defs[name] = ("inline" if kind == "SetKw" else "inout", arg2.strip())   # the word itself is the verified row's
        for name in sorted(set(re.findall(r"\\(" + "|".join(UNSUPPORTED_DEFS) + r")(?![A-Za-z@])", text))):
            out.problems.append(f"algorithm2e command \\{name} (a multi-word keyword form: not supported)")
        for env in UNSUPPORTED_ENVS:
            if re.search(r"\\begin\s*\{" + re.escape(env) + r"\}", text):
                out.problems.append(f"algorithm2e environment {env} (not supported)")
        # the commands of the preamble that set the state, in order
        for m in re.finditer(TOGGLE_RE, pre):
            out.state.toggle(m.group(0)[1:])
        return out

    # -- keywords -------------------------------------------------------------
    def keyword(self, name: str) -> tuple[str, str] | None:
        """(kind, printed word) of keyword command `name`: the verified row, else the package default when the paper does not
        redefine the name; None when the paper defines it and no row verifies the word (unknown defers)."""
        from src import style  # noqa: PLC0415
        rows = style.keyword_rows()
        kind = self.defs.get(name, (None, ""))[0] or PREDEFINED.get(name)
        if kind is None:
            return None
        if rows.get(name):
            return kind, rows[name]
        if name in self.defs:
            return None
        default = style.STATIC_ALG2E.get(name)
        return (kind, default) if default else None

    def is_inline_kw(self, name: str) -> bool:
        return name in self.defs and self.defs[name][0] == "inline" or PREDEFINED.get(name) in ("inline", "bare")

    def is_inout_kw(self, name: str) -> bool:
        return (self.defs[name][0] if name in self.defs else PREDEFINED.get(name)) == "inout"

    def is_algorithm2e(self, inner: str) -> bool:
        """A float body written with algorithm2e: its commands, and no algorithmic block inside."""
        if re.search(r"\\begin\s*\{algorithmic\}", inner):
            return False
        out, pos = [], 0
        for span in scan_math(inner):   # a `\;` in a formula is a thin space
            out.append(inner[pos:span.start])
            pos = span.end
        out.append(inner[pos:])
        rest = "".join(out)
        names = set(re.findall(r"\\([A-Za-z@]+)", rest)) | ({";"} if "\\;" in rest else set())
        return bool(names & (ALG2E_COMMANDS | set(self.defs) | {";"}))


def _clean(tex: str) -> str:
    from src.texutil import drop_dead_code  # noqa: PLC0415
    return drop_dead_code(strip_comments(tex))


# ---------------------------------------------------------------------------
# The reader
# ---------------------------------------------------------------------------

class _Reader:
    def __init__(self, setup: Setup, state: State):
        self.setup = setup
        self.st = replace(state)
        self.steps: list[dict] = []
        self.problems: list[str] = []
        self.used: Counter = Counter()
        self.line = 0

    # -- output ---------------------------------------------------------------
    def emit(self, depth: int, text: str, cmd: str, numbered: bool = True) -> None:
        text = " ".join(_LAYOUT_WORD.sub(" ", text).split())
        if not text:
            return
        label = ""
        if numbered:
            self.line += 1
            label = str(self.line) if self.st.numbered else ""
        self.steps.append({"depth": depth, "label": label, "tex": text, "cmd": cmd})

    def end(self, depth: int, word: str) -> None:
        if self.st.prints_end():
            self.emit(depth, "\\textbf{end}" if self.st.end_mode == "short" else f"\\textbf{{end {word}}}", "end")

    def semi(self) -> str:
        return ";" if self.st.semicolon else ""

    # -- text -----------------------------------------------------------------
    def inline(self, text: str) -> str:
        """Text of a line or an argument: the inline keywords (`\\KwTo`, `\\KwRet{x}`, a paper's `\\SetKw` name) become a bold word
        (and the braces of the argument it takes are dropped)."""
        names = sorted(set(PREDEFINED) | set(self.setup.defs), key=len, reverse=True)
        if not names or "\\" not in text:
            return text
        out, pos = [], 0
        for m in re.finditer(r"\\(" + "|".join(map(re.escape, names)) + r")(?![A-Za-z@])", text):
            if m.start() < pos or not self.setup.is_inline_kw(m.group(1)):
                continue
            kw = self.setup.keyword(m.group(1))
            if kw is None:
                self.problems.append(f"no verified printed word for \\{m.group(1)} (the paper defines it)")
                continue
            self.used[m.group(1)] += 1
            out.append(text[pos:m.start()] + f"\\textbf{{{_tex(kw[1])}}}")
            pos = m.end()
            if m.group(1) != "KwTo" and text[pos:pos + 1] == "{":   # `\KwRet{x}`: the word, then x
                a, j = read_arg(text, pos)
                if a is not None:
                    out.append(" " + self.inline(a))
                    pos = j
        out.append(text[pos:])
        return "".join(out)

    def arg(self, s: str, i: int, what: str) -> tuple[str, int]:
        a, j = read_arg(s, i)
        if a is None:
            self.problems.append(f"{what}: an argument is missing or its braces do not close")
            return "", len(s)
        return a, j

    # -- blocks ---------------------------------------------------------------
    def block(self, name: str, s: str, i: int, depth: int) -> int:
        """Read the arguments of block command `name` at s[i:], write its lines; return the index after the command."""
        if i < len(s) and s[i] == "(":
            self.problems.append(f"algorithm2e command \\{name}(..) side text is not supported")
            return len(s)
        what = f"\\{name}"
        if name in _IF or name in _FOR or name == "Repeat" or name in _ELSE or name == "eIf":
            cond = ""
            if name not in _ELSE:
                cond, i = self.arg(s, i, what)
            if name == "eIf":
                body, i = self.arg(s, i, what)
                body2, i = self.arg(s, i, what)
                self._open(depth, "if", "then", cond)
                self.seq(body, depth + 1)
                self.emit(depth, "\\textbf{else}", "else")
                self.seq(body2, depth + 1)
                self.end(depth, "if")
                return i
            body, i = self.arg(s, i, what)
            if name in _IF:
                head, mid, endw, closes = _IF[name]
                self._open(depth, head, mid, cond)
                self.seq(body, depth + 1)
                if closes:
                    self.end(depth, endw)
            elif name in _ELSE:
                self.emit(depth, "\\textbf{else}", "else")
                self.seq(body, depth + 1)
                if _ELSE[name]:
                    self.end(depth, "if")
            elif name == "Repeat":
                self.emit(depth, "\\textbf{repeat}", "repeat")
                self.seq(body, depth + 1)
                self.emit(depth, f"\\textbf{{until}} {self.inline(cond)}{self.semi()}", "until")
            else:
                head, mid, endw = _FOR[name]
                self._open(depth, head, mid, cond)
                self.seq(body, depth + 1)
                self.end(depth, endw)
            return i
        # one-line forms
        full = _LINE[name]
        if full == "eIf":
            cond, i = self.arg(s, i, what)
            a, i = self.arg(s, i, what)
            b, i = self.arg(s, i, what)
            self.emit(depth, f"\\textbf{{if}} {self.inline(cond)} \\textbf{{then}} {self.inline(a)} \\textbf{{else}} "
                             f"{self.inline(b)}{self.semi()}", name)
            return i
        if full == "Else":
            body, i = self.arg(s, i, what)
            self.emit(depth, f"\\textbf{{else}} {self.inline(body)}{self.semi()}", name)
            return i
        cond, i = self.arg(s, i, what)
        body, i = self.arg(s, i, what)
        if full == "Repeat":
            self.emit(depth, f"\\textbf{{repeat}} {self.inline(body)} \\textbf{{until}} {self.inline(cond)}{self.semi()}", name)
        else:
            head, mid = (_IF[full][:2] if full in _IF else _FOR[full][:2])
            self.emit(depth, f"\\textbf{{{head}}} {self.inline(cond)} \\textbf{{{mid}}} {self.inline(body)}{self.semi()}", name)
        return i

    def _open(self, depth: int, head: str, mid: str, cond: str) -> None:
        self.emit(depth, f"\\textbf{{{head}}} {self.inline(cond)} \\textbf{{{mid}}}", head)

    # -- a sequence of lines ----------------------------------------------------
    def seq(self, s: str, depth: int) -> None:
        math = [(m.start, m.end) for m in scan_math(s)]
        pending: list[str] = []

        def flush(terminated: bool) -> None:
            text = self.inline("".join(pending))
            pending.clear()
            if " ".join(_LAYOUT_WORD.sub(" ", text).split()):
                only_comment = re.fullmatch(r"\s*(?://.*|/\*.*\*/)\s*", text) is not None   # a comment of its own is not a numbered line
                self.emit(depth, text + (self.semi() if terminated and not only_comment else ""), "text",
                          numbered=self.st.comments_numbered if only_comment else True)
            elif terminated and self.st.semicolon:
                self.emit(depth, ";", "text")
            elif terminated:
                self.line += 1   # an empty line ends with `\\;` and prints nothing: the PDF still numbers it

        i, n = 0, len(s)
        while i < n:
            span = next((b for a, b in math if a <= i < b), None)
            if span is not None:
                pending.append(s[i:span])
                i = span
                continue
            c = s[i]
            if c == "{":
                a, j = read_arg(s, i)
                if a is None:
                    self.problems.append("unbalanced braces in an algorithm")
                    return
                pending.append(s[i:j])
                i = j
                continue
            if c != "\\":
                m = _PLAIN.match(s, i)
                pending.append(m.group(0))
                i = m.end()
                continue
            m = _CMD.match(s, i)
            if not m:   # `\\` `\%` `\{` ... : text
                pending.append(s[i:i + 2])
                i += 2
                continue
            name, star = m.group(1), m.group(2)
            j = m.end()
            if name == ";":
                flush(True)
                i = j
            elif re.fullmatch(TOGGLE_RE, "\\" + name):
                flush(False)
                self.st.toggle(name)
                i = j
            elif name in LAYOUT_ARGS:
                for _ in range(LAYOUT_ARGS[name]):
                    _a, j = read_arg(s, j)
                    if _a is None:
                        break
                i = j
            elif name == "BlankLine":
                flush(False)
                i = j
            elif name in _IF or name in _ELSE or name in _FOR or name in _LINE or name in ("Repeat", "eIf"):
                if star:
                    self.problems.append(f"algorithm2e command \\{name}* is not supported")
                flush(False)
                i = self.block(name, s, j, depth)
            elif name in _COMMENTS:
                opt = re.compile(r"\s*\[[^\]]*\]").match(s, j) if star else None
                j = opt.end() if opt else j
                text, j = self.arg(s, j, f"\\{name}")
                pre, post = _COMMENTS[name]
                note = f"{pre}{self.inline(text).strip()}{post}"
                pending.append(" " + note)
                if not star:   # a comment without the star ends the line
                    flush(False)
                i = j
            elif self.setup.is_inout_kw(name):
                kw = self.setup.keyword(name)
                text, j = self.arg(s, j, f"\\{name}")
                if kw is None:
                    self.problems.append(f"no verified printed word for \\{name} (the paper defines it)")
                    i = j
                    continue
                flush(False)
                self.used[name] += 1
                self.emit(depth, f"\\textbf{{{_tex(kw[1])}:}} {self.inline(text)}", name, numbered=self.st.inout_numbered)
                i = j
            elif name in UNSUPPORTED_BODY or name in UNSUPPORTED_DEFS or name.startswith("SetKw") or name == "SetAlgorithmName":
                self.problems.append(f"algorithm2e command \\{name} (not supported)")
                pending.append(m.group(0))
                i = j
            else:
                pending.append(m.group(0))
                i = j
        flush(False)


def _tex(word: str) -> str:
    """A keyword text as LaTeX text (a row may hold `&`, `%`, `_`, `#`); a text with braces or a backslash is kept as written."""
    if re.search(r"[{}\\]", word):
        return word
    return re.sub(r"([&%#_$])", r"\\\1", word.replace("*", ""))


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------

def parse(inner: str, setup: Setup, state: State) -> dict:
    """The steps of one algorithm2e float body (the shape latexfix._parse_algorithmic returns, plus `problems` and `used`)."""
    inner = re.sub(r"\\label\s*\{[^}]*\}", "", strip_comments(inner))
    r = _Reader(setup, state)
    r.seq(inner, 0)
    steps = r.steps
    return {"steps": steps, "lead": "", "trails": [], "every": 1 if any(x["label"] for x in steps) else None,
            "max_depth": (max(s["depth"] for s in steps) + 1) if steps else 0,
            "numbered_items": sum(1 for s in steps if s["label"]), "unbalanced": False,
            "problems": r.problems, "used": r.used, "state": r.st}


def outline(inner: str, setup: Setup, state: State) -> dict:
    p = parse(inner, setup, state)
    return {"items": len(p["steps"]), "max_depth": p["max_depth"], "every": p["every"], "numbered_items": p["numbered_items"],
            "unbalanced": p["unbalanced"], "problems": p["problems"]}


# `algorithm*` (the two-column float) is the same float: the star only changes the PDF's column span
_FLOAT = re.compile(r"\\begin\{algorithm(?P<star>\*?)\}(?:\[[^\]]*\])?(?P<inner>.*?)\\end\{algorithm(?P=star)\}", re.S)
ANY_RE = re.compile(r"(?P<float>" + _FLOAT.pattern + r")|(?P<tog>" + TOGGLE_RE + r")", re.S)


def floats(text: str, setup: Setup) -> tuple[list[dict], list[str]]:
    """Every algorithm2e `algorithm` float of `text` (already without comments), in order: {start, outline, used, problems};
    and the problems found outside a float (an algorithm2e command with no float around it)."""
    state = replace(setup.state)
    out: list[dict] = []
    covered: list[tuple[int, int]] = []
    for m in ANY_RE.finditer(text):
        if m.group("tog"):
            state.toggle(m.group(0)[1:])
            continue
        inner = m.group("inner")
        if not setup.is_algorithm2e(inner):
            continue
        p = parse(_without_caption(inner), setup, state)
        state = replace(p["state"])
        out.append({"start": m.start(), "end": m.end(), "used": p["used"], "problems": p["problems"], "parsed": p,
                    "outline": {"items": len(p["steps"]), "max_depth": p["max_depth"], "every": p["every"],
                                "numbered_items": p["numbered_items"], "unbalanced": p["unbalanced"]}})
        covered.append((m.start(), m.end()))
    outside = []
    rest = "".join(text[a:b] for a, b in _gaps(covered, len(text)))
    for name in sorted(set(re.findall(r"\\(Kw[A-Za-z]+|uIf|eIf|lIf|uElse|lElse|uElseIf|lFor|lWhile|lForEach|lRepeat)(?![A-Za-z@])", rest))):
        if name in PREDEFINED or name in setup.defs or name in ALG2E_COMMANDS:
            outside.append(f"algorithm2e command \\{name} outside an algorithm float")
    for name in sorted(set(re.findall(r"\\(" + "|".join(map(re.escape, setup.defs)) + r")(?![A-Za-z@])", rest))) if setup.defs else ():
        outside.append(f"algorithm2e command \\{name} outside an algorithm float")
    return out, outside


def _gaps(spans: list[tuple[int, int]], n: int):
    pos = 0
    for a, b in spans:
        yield pos, a
        pos = b
    yield pos, n


def _without_caption(inner: str) -> str:
    """The float body without its \\caption{..} (the caption is the float's title, not a step)."""
    cap = re.search(r"\\caption\s*(?:\[[^\]]*\])?\s*", inner)
    if not cap:
        return inner
    arg, j = read_arg(inner, cap.end())
    return inner if arg is None else inner[:cap.start()] + inner[j:]


def unsupported(tex: str) -> list[str]:
    """Problems that make fidelity's `algorithm` check fail loud: what the paper uses of algorithm2e that is not converted,
    each naming the command. Empty for a paper without algorithm2e and for one whose every algorithm converts."""
    text = _clean(tex)
    setup = Setup.from_flat(tex)
    problems = list(setup.problems)
    body = re.split(r"\\begin\s*\{document\}", text, maxsplit=1)[-1] if re.search(r"\\begin\s*\{document\}", text) else text
    found, outside = floats(body, setup)
    for f in found:
        problems += f["problems"]
    problems += outside
    return sorted(set(problems))


def convert(inner: str, setup: Setup, state: State) -> tuple[str | None, State]:
    """The itemize text of float body `inner` (caption and labels already taken out), or None when a problem stops it;
    and the state after the float (a \\DontPrintSemicolon inside it stays on for the next)."""
    from src.latexfix import steps_to_list  # noqa: PLC0415
    p = parse(inner, setup, state)
    if setup.problems or p["problems"] or not p["steps"]:   # a paper with an unsupported form is left as it is, whole
        return None, p["state"]
    return steps_to_list(p, inner), p["state"]


def words_used(tex: str) -> Counter:
    """{keyword command: uses} the algorithm2e floats of the flattened source call (style_words' positive check)."""
    text = _clean(tex)
    setup = Setup.from_flat(tex)
    body = re.split(r"\\begin\s*\{document\}", text, maxsplit=1)[-1] if re.search(r"\\begin\s*\{document\}", text) else text
    used: Counter = Counter()
    for f in floats(body, setup)[0]:
        used.update(f["used"])
    return used


def kind_of(tex: str, name: str) -> str | None:
    return Setup.from_flat(tex).defs.get(name, (PREDEFINED.get(name), ""))[0]
