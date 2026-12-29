"""Render drawings pandoc cannot read (TikZ, pgfplots, circuitikz, chemfig) to images.

Each drawing is compiled in Docker (never on the host) with pdflatex, then
lualatex, in a `standalone` document that reuses the paper's preamble, and the
source text is replaced by \\includegraphics{jats-drawings/drawing-N.pdf}. The
PDF is the vector original; `sources` converts it to PNG like any other PDF
figure. The drawing's LaTeX is kept next to it (drawing-N.tex). A drawing that
does not compile stays as it was and is reported in the log. If Docker is down,
compilation stops with DockerRequired (the drawing is not left as silent LaTeX).

A paper's own wrapper around a drawing (`\\newenvironment{plotbox}[1]{\\begin{tikzpicture}[scale=#1]}{\\end{tikzpicture}}`, in the
file or in a local .sty of the archive, or a `\\newcommand` whose body holds a whole tikzpicture) has no `\\begin{tikzpicture}`
where it is CALLED, so the static table never saw it. Code reads the definitions (`drawing_wrappers`): a name whose begin
code opens and whose end code closes a static drawing environment is a drawing wrapper, and its call is rendered like the
drawing it contains: the whole call is compiled in the paper's own preamble (which defines the wrapper) and replaced by the
image. No model is involved: the first pass reads the definition itself.

Two passes use this module. `sources` (stage 1) renders the drawings of the STATIC table: tikzpicture, circuitikz,
tikzcd, chemfig. `digest_drawings.py` (the `drawings` sub-step, after `facts`) renders the environments and commands
the model's verified `drawing` rows name and the static table does not (a package's or class's, e.g.
`\\begin{myplot}`): the same compile, the same failure path, plus the checks of `drawing_witness`.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
import time
from pathlib import Path
from subprocess import TimeoutExpired

from src.tex_docker import engines_for, run_command
from src.texutil import read_arg, skip_ws, split_document

OUT_DIR = "jats-drawings"
PRE_FLAT = "main_flat_pre_drawings.tex"   # 01_sources: the flat file as the facts were asked about it (second pass)
TOTAL_SECONDS = 900  # all drawings of one paper together: the rest stay LaTeX once it is used up
COMPILE_SECONDS = 180  # one pdflatex run
STATIC_ENVS = ("tikzpicture", "circuitikz", "tikzcd")    # the first pass's table (sources)
STATIC_COMMANDS = ("chemfig", "schemestart")
ENV_RE = re.compile(r"\\begin\s*\{(" + "|".join(STATIC_ENVS) + r")\}")
CHEMFIG_RE = re.compile(r"\\(" + "|".join(STATIC_COMMANDS) + r")(?![A-Za-z])")
# preamble lines a standalone drawing may need when the full preamble does not compile
KEEP_NAMES = ("usepackage|RequirePackage|usetikzlibrary|usepgfplotslibrary|pgfplotsset|tikzset|tikzstyle|"
              "definecolor|colorlet|newcommand|renewcommand|providecommand|DeclareMathOperator|def|let|setchemfig")
KEEP_RE = re.compile(r"^\s*\\(" + KEEP_NAMES + r")\b")
_KEEP_CMD = re.compile(r"\\(" + KEEP_NAMES + r")\b")
# Page geometry of the `standalone` class (its own values, set when the class loads). A paper's style (NIPS, ICML, a
# journal class's .sty) is loaded AFTER the class and sets its own margins (`\\oddsidemargin .5in`, `\\topmargin -0.625in`),
# so the drawing was shifted off the cropped page: cut at the right and top, or blank (1406.2661v1_drawing). The class's
# values are put back last, before \\begin{document}, whatever the paper's preamble did.
PAGE_RESET = ("\\pagestyle{empty}\\hoffset=-72.27pt \\voffset=-72.27pt \\topmargin=0pt \\headheight=0pt \\headsep=0pt "
              "\\marginparsep=0pt \\marginparwidth=0pt \\footskip=0pt \\marginparpush=0pt \\oddsidemargin=0pt "
              "\\evensidemargin=0pt \\topskip=0pt \\textheight=\\maxdimen\n")
CLASS_PLAIN = "border=2pt"
CLASS_VARWIDTH = "border=2pt,varwidth"   # standalone's `varwidth`: the content sits in a varwidth box (vertical mode works)
_NEWCMD = re.compile(r"^(\s*)\\newcommand(\*?)(?![A-Za-z@])")
_RENEWCMD = re.compile(r"^(\s*)\\renewcommand\*?\s*\{?\s*(\\(?:[A-Za-z@]+|.))")
_DECLMATHOP = re.compile(r"^(\s*)\\DeclareMathOperator\*?\s*\{\s*(\\[A-Za-z@]+)\s*\}")
SKIP_PKG = re.compile(r"\\usepackage\s*(\[[^\]]*\])?\s*\{[^}]*\b(hyperref|geometry|fancyhdr|natbib|biblatex|cleveref|"
                      r"titlesec|caption|subcaption|subfig|lineno|showframe|fullpage|nips_?\d*|neurips_?\d*|icml\d*)\b[^}]*\}")


def tolerant_line(line: str) -> str:
    r"""A line of the lean preamble that TeX cannot refuse. The full preamble is the paper's own; when it does not
    compile, the lean one is a cut-down copy that a standalone drawing needs to get through (`-halt-on-error`), while
    the paper itself survives the same lines in nonstopmode (an error there leaves the earlier definition in place):
      \newcommand{\x}   -> \providecommand{\x}    (a name a package already defines: `\theHalgorithm`; the old one stays,
                                                  as in the paper's own run; a free name is defined as before)
      \renewcommand{\x} -> \providecommand{\x}{}  first (a name of a package the lean preamble no longer loads)
      \DeclareMathOperator{\x}{..} -> only when \x is not defined yet (amsmath's `\Pr`, `\Re`)
    Any other line is returned as it is. `line` may be a whole definition of several lines (`lean_blocks`): only its start is read."""
    m = _NEWCMD.match(line)
    if m:
        return f"{m.group(1)}\\providecommand{m.group(2)}" + line[m.end():]
    m = _RENEWCMD.match(line)
    if m:
        name = m.group(2)
        return f"{m.group(1)}\\providecommand{{{name}}}{{}}" + line[len(m.group(1)):]
    m = _DECLMATHOP.match(line)
    if m:
        return f"{m.group(1)}\\ifdefined{m.group(2)}\\else {line[len(m.group(1)):]}\\fi"
    return line


# ---------------------------------------------------------------------------
# The lean preamble: whole definitions
# ---------------------------------------------------------------------------

def _mask_comments(text: str) -> str:
    """`text` with every `% comment` (to the end of its line) blanked, same length: a brace inside a comment must not count."""
    out = []
    for line in text.split("\n"):
        i, bs = 0, 0
        while i < len(line):
            ch = line[i]
            if ch == "\\":
                i += 2
                continue
            if ch == "%":
                line = line[:i] + " " * (len(line) - i)
                break
            i += 1
        out.append(line)
    return "\n".join(out)


def _opt_end(text: str, j: int) -> int | None:
    """End offset of the `[..]` group that starts at (or after the blanks before) `j`; braces inside it are opaque
    (`[label={[x]}]`). None when there is no such group."""
    j = skip_ws(text, j)
    if j >= len(text) or text[j] != "[":
        return None
    depth = 0
    i = j
    while i < len(text):
        ch = text[i]
        if ch == "\\":
            i += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
        elif ch == "]" and depth == 0:
            return i + 1
        i += 1
    return None


def _definition_end(text: str, name: str, i: int) -> int | None:
    r"""Offset where the definition `\<name>` (its name ends at `i`) ends, read by the shape of the command's arguments
    (`text` is comment-free): `\newcommand*{\x}[2][d]{body}` / `\newcommand\x[1]{..}`, `\def\x#1#2{..}`, `\tikzset{..}`,
    `\tikzstyle{n}=[..]`, `\definecolor{n}{m}{v}`, `\usepackage[o]{p}` ... None when the
    arguments do not close (the caller then keeps the one line, as before)."""
    def mandatory(j: int | None, count: int = 1) -> int | None:
        for _ in range(count):
            if j is None:
                return None
            arg, k = read_arg(text, j)
            if arg is None:
                return None
            j = k
        return j

    def optionals(j: int, most: int) -> int:
        for _ in range(most):
            k = _opt_end(text, j)
            if k is None:
                break
            j = k
        return j

    if text[i:i + 1] == "*" and name in ("newcommand", "renewcommand", "providecommand", "DeclareMathOperator"):
        i += 1
    if name in ("newcommand", "renewcommand", "providecommand"):
        j = mandatory(i)                                   # {\x} or \x
        return None if j is None else mandatory(optionals(j, 2))
    if name == "DeclareMathOperator":
        return mandatory(i, 2)
    if name == "def":
        m = re.compile(r"\s*\\(?:[A-Za-z@]+|.)").match(text, i)
        if not m:
            return None
        k = text.find("{", m.end())                        # the parameter text (#1#2, #1.#2) runs up to the body's brace
        if k < 0 or "\\" in text[m.end():k] or "\n\n" in text[m.end():k]:
            return None
        return mandatory(k)
    if name in ("usepackage", "RequirePackage"):
        return mandatory(optionals(i, 1))
    if name in ("tikzset", "pgfplotsset", "setchemfig", "usetikzlibrary", "usepgfplotslibrary"):
        return mandatory(optionals(i, 1) if name.startswith("use") else i)
    if name == "tikzstyle":
        j = mandatory(i)
        if j is None:
            return None
        k = skip_ws(text, j)
        if text[k:k + 1] == "=":
            return _opt_end(text, k + 1)
        return j
    if name == "definecolor":
        return mandatory(optionals(i, 1), 3)
    if name == "colorlet":
        j = mandatory(i)
        return None if j is None else mandatory(optionals(j, 1))
    return None                                            # `\let\x=\y`: one line


def lean_blocks(preamble: str) -> list[str]:
    r"""The definitions of `preamble` a standalone drawing may need (KEEP_RE: packages, tikz / pgfplots set-up, colours, macros), each with its FULL extent: a `\newcommand{\x}{` whose body runs over ten lines, a `\tikzset{` with
    its styles on separate lines, Text as written
    (blocks are joined by a newline; a one-line definition is exactly that line, trailing comment included). A command
    whose arguments do not close, or one of no known shape (`\let`), is the one line it starts on. Skipped packages
    (SKIP_PKG) are left out whole."""
    masked = _mask_comments(preamble)

    def line_end(pos: int) -> int:
        k = preamble.find("\n", pos)
        return len(preamble) if k < 0 else k

    out: list[str] = []
    pos = 0
    off = 0
    for ln in preamble.split("\n"):
        begin, off = off, off + len(ln) + 1
        if begin < pos:
            continue                                       # inside the definition that came before
        m = KEEP_RE.match(ln)
        if not m:
            continue
        q = begin + m.end() - len(m.group(1)) - 1          # the backslash of the command
        while True:
            cmd = _KEEP_CMD.match(masked, q)
            e = _definition_end(masked, cmd.group(1), cmd.end())
            if e is None or e <= cmd.end():
                end = line_end(cmd.end())
                break
            k = e
            while k < len(masked) and masked[k] in " \t":
                k += 1
            if masked[k:k + 1] == "\\" and _KEEP_CMD.match(masked, k) and "\n" not in masked[e:k]:
                q = k                                      # `\newcommand{\a}{x}\tikzset{..}`: the next one on the same line
                continue
            end = line_end(e)                              # the rest of its last line as written (a comment, \makeatother)
            break
        block = preamble[begin:end]
        pos = end + 1
        if not SKIP_PKG.search(block):
            out.append(block)
    return out


def _matching_end(body: str, env: str, pos: int) -> int | None:
    """End offset of the \\end{env} closing the env opened before pos (nested ones counted:
    a tikzpicture inside a node of another)."""
    depth = 1
    for m in re.compile(r"\\(begin|end)\s*\{" + re.escape(env) + r"\}").finditer(body, pos):
        depth += 1 if m.group(1) == "begin" else -1
        if depth == 0:
            return m.end()
    return None


def _env_re(extra_envs=(), static: bool = True) -> re.Pattern:
    """ENV_RE, widened by the environment names a verified `drawing` row adds (the same object without any).
    `static` False: only the added names (the second pass: the static table's drawings are `sources`' business, a
    failed one is not compiled again)."""
    names = [n for n in dict.fromkeys(extra_envs or ()) if re.fullmatch(r"[A-Za-z@]+\*?", n or "")]
    if not names and static:
        return ENV_RE
    if not names:
        return re.compile(r"(?!x)x")   # matches nothing
    return re.compile(r"\\begin\s*\{(" + "|".join((STATIC_ENVS if static else ()) + tuple(re.escape(n) for n in names)) + r")\}")


def _command_spans(body: str, extra_cmds: dict) -> list[tuple[int, int, str]]:
    r"""(start, end, name) of each call `\name[opt]{a1}..{ak}` of a command whose verified argument count is k
    (optional groups between the arguments are part of the call). A command defined with an xparse argument spec
    (`\NewDocumentCommand`) is given as that parsed spec (typeset.parse_arg_spec) instead of a count: its call is read
    by the spec (star, optional, delimited and mandatory arguments, in the order the spec says)."""
    from src import typeset  # noqa: PLC0415
    out = []
    for name, k in extra_cmds.items():
        if isinstance(k, tuple):
            for m in re.finditer(r"\\" + re.escape(name) + r"(?![A-Za-z@])", body):
                got = typeset.read_spec_args(body, m.end(), k)
                if got is not None:
                    out.append((m.start(), got[1], name))
            continue
        for m in re.finditer(r"\\" + re.escape(name) + r"(?![A-Za-z@])\*?", body):
            i, ok = m.end(), True
            for _ in range(k):
                while True:
                    opt, j = read_arg(body, i, optional=True)
                    if opt is None:
                        break
                    i = j
                arg, j = read_arg(body, i)
                if arg is None:
                    ok = False
                    break
                i = j
            if ok:
                out.append((m.start(), i, name))
    return out


def _spans(body: str, extra_envs=(), extra_cmds: dict[str, int] | None = None, *,
           static: bool = True) -> list[tuple[int, int, str]]:
    """(start, end, kind) of each drawing in the body, outermost only. `extra_envs` / `extra_cmds` ({name: number
    of arguments}): what a verified `drawing` row adds to the static table (the second pass, `static=False`: only
    those)."""
    out = []
    for m in _env_re(extra_envs, static).finditer(body):
        env = m.group(1)
        end = _matching_end(body, env, m.end())
        if end:
            out.append((m.start(), end, env))
    if extra_cmds:
        out.extend(_command_spans(body, extra_cmds))
    for m in (CHEMFIG_RE.finditer(body) if static else ()):
        if m.group(1) == "schemestart":
            end = re.compile(r"\\schemestop(?![A-Za-z])").search(body, m.end())
            if end:
                out.append((m.start(), end.end(), "chemfig"))
        else:
            i = m.end()
            if body[i:i + 1] == "*":
                i += 1
            _opt, i = read_arg(body, i, optional=True)
            arg, j = read_arg(body, i)
            if arg is not None:
                out.append((m.start(), j, "chemfig"))
    out.sort()
    kept, last = [], -1
    for s, e, k in out:
        if s >= last:
            kept.append((s, e, k))
            last = e
    return kept


# ---------------------------------------------------------------------------
# The paper's own wrappers around a static drawing environment (read by code from the definitions)
# ---------------------------------------------------------------------------

def _holds_drawing(opening: str, closing: str) -> bool:
    """True when `opening` opens and `closing` closes one static drawing environment (tikzpicture, circuitikz, tikzcd)."""
    return any(re.search(r"\\begin\s*\{" + env + r"\}", opening or "") and re.search(r"\\end\s*\{" + env + r"\}", closing or "")
               for env in STATIC_ENVS)


def _archive_definitions(files_dir: Path | None) -> str:
    """The text of the archive's .sty / .cls / .tex files (a wrapper may be defined in a package the paper loads)."""
    parts = []
    if files_dir is not None and files_dir.is_dir():
        for p in sorted(files_dir.rglob("*")):
            if p.is_file() and OUT_DIR not in p.parts and p.suffix.lower() in (".sty", ".cls", ".tex") and p.stat().st_size < 4_000_000:
                try:
                    parts.append(p.read_text(encoding="utf-8", errors="replace"))
                except OSError:
                    continue
    return "\n".join(parts)


def drawing_wrappers(flat: str, files_dir: Path | None = None) -> tuple[list[str], dict[str, int | tuple], list[str], list[str]]:
    r"""(environments, {command: mandatory arguments}, definitions made in the preamble, definitions made in the body)
    of the paper's own wrappers around a static drawing, read by code from the definitions in the flat file and in the
    archive's .sty / .cls / .tex files. Environment: `\newenvironment{name}[n]{..\begin{tikzpicture}..}{..\end{tikzpicture}..}`
    (the xparse forms too). Command: `\newcommand{\name}[n]{..\begin{tikzpicture}..\end{tikzpicture}..}` (an optional first
    argument counts as no mandatory one; the xparse `\NewDocumentCommand` forms too: their value is the parsed argument spec,
    which reads the call). A name the file itself defines is read from the file first (as a later
    definition of the paper wins). The two lists are the definition sources written in the file, so a standalone document
    whose preamble was cut down can define them again; a definition in an archive file comes with its package."""
    from src import typeset  # noqa: PLC0415
    from src.texutil import collect_environments, collect_macros  # noqa: PLC0415
    envs: dict[str, str | None] = {}
    cmds: dict[str, int] = {}
    own: dict[str, str] = {}
    texts = [(flat, True), (_archive_definitions(files_dir), False)]
    for text, is_main in texts:
        if "\\new" not in text and "\\New" not in text and "\\Declare" not in text and "\\Provide" not in text:
            continue
        rows = [r for r in collect_environments(text) if r["source"].lstrip().startswith("\\newenvironment")]
        rows += typeset.xparse_definitions(text)[1]
        for r in rows:
            if r["name"] in STATIC_ENVS or r["name"] in envs or not re.fullmatch(r"[A-Za-z@]+\*?", r["name"]):
                continue
            if _holds_drawing(r.get("begin"), r.get("end")):
                envs[r["name"]] = r["source"] if is_main else None
        macros = dict(collect_macros(text)[0])
        for name, m in macros.items():
            if name in cmds or name in STATIC_COMMANDS or "@" in name:
                continue
            if re.search(r"\\begin\s*\{(?:" + "|".join(STATIC_ENVS) + r")\}", m.body or "") and _holds_drawing(m.body, m.body):
                cmds[name] = m.nargs - (1 if m.default is not None else 0)
                if is_main:
                    own[name] = m.source
        for name, xm in typeset.xparse_definitions(text)[0].items():      # \NewDocumentCommand and its siblings
            if name in cmds or name in STATIC_COMMANDS or "@" in name or name in macros:
                continue
            if _holds_drawing(xm.body, xm.body):
                cmds[name] = xm.spec       # the call is read by the argument spec, not by a count
                if is_main:
                    own[name] = xm.source
    preamble, body, _ = split_document(flat)
    in_pre, in_body = [], []
    for source in [v for v in envs.values() if v] + list(own.values()):
        (in_pre if source in preamble else in_body).append(source)
    return list(envs), cmds, in_pre, in_body


def local_definitions(flat: str, envs=(), cmds=()) -> tuple[list[str], list[str]]:
    r"""(definitions made in the preamble, definitions made in the body) of the named environments and commands, as written
    in the flat file: the same two lists `drawing_wrappers` gives for a wrapper, here for a LOCAL name the model's verified
    `drawing` row names (a wrapper around non-static drawing code: `pgfpicture`, `pspicture`). The standalone document's
    cut-down preamble keeps `\usepackage` / `\newcommand`-style lines only, so an environment's `\newenvironment` (and an
    xparse definition) must be written again there; a definition in a local .sty / .cls comes with its `\usepackage`
    (the `.cls` is never loaded by the standalone document: a name only a local class defines cannot compile and stays
    LaTeX). Text order; `\renewenvironment` and the `\Renew...` forms are not read (they restyle another definition)."""
    from src import typeset  # noqa: PLC0415
    from src.texutil import collect_environments, collect_macros  # noqa: PLC0415
    envs, cmds = set(envs or ()), set(cmds or ())
    if not (envs or cmds) or not flat:
        return [], []
    sources: list[str] = []
    xcmds, xenvs, _spans = typeset.xparse_definitions(flat)
    for r in collect_environments(flat) + xenvs:
        if r["name"] in envs and not r["source"].lstrip().startswith(("\\renewenvironment", "\\RenewDocument")):
            sources.append(r["source"])
    macros = dict(collect_macros(flat)[0])
    for name in cmds:
        if name in macros:
            sources.append(macros[name].source)
        elif name in xcmds:
            sources.append(xcmds[name].source)
    preamble, _body, _ = split_document(flat)
    in_pre, in_body = [], []
    for source in sorted(dict.fromkeys(sources), key=flat.find):
        if source and source in flat:
            (in_pre if source in preamble else in_body).append(source)
    return in_pre, in_body


def _copy_files(files_dir: Path, dest: Path) -> None:
    """Copy the paper's files/ tree into the scratch folder, so TeX resolves inputs as it would
    beside main.tex (\\input without .tex, a local .sty, \\includegraphics without extension,
    nested inputs). Links and the drawings' own output folder are left out; the container only
    ever writes to this copy."""
    def skip(folder: str, names: list[str]) -> list[str]:
        here = Path(folder)
        return [n for n in names
                if (here / n).is_symlink() or (here == files_dir and n == OUT_DIR)]
    shutil.copytree(files_dir, dest, ignore=skip, dirs_exist_ok=True)


def _compile(tex: str, workdir: Path, name: str, timeout: float = COMPILE_SECONDS,
             files_dir: Path | None = None, pending_dir: Path | None = None) -> Path | None:
    files_dir = files_dir or workdir.parent
    workdir.mkdir(parents=True, exist_ok=True)
    flags = ["-interaction=nonstopmode", "-halt-on-error", "-no-shell-escape"]
    with tempfile.TemporaryDirectory(prefix="jats-draw-") as tmp:
        tmp_p = Path(tmp)
        if files_dir.is_dir():
            _copy_files(files_dir, tmp_p)
        (tmp_p / f"{name}.tex").write_text(tex, encoding="utf-8")  # after the copy: a paper file of that name loses
        pdf_tmp = tmp_p / f"{name}.pdf"
        for engine in engines_for(tex, "drawing"):
            pdf_tmp.unlink(missing_ok=True)  # only a PDF this run wrote counts (the paper may ship one)
            try:
                run_command(
                    [engine, *flags, f"{name}.tex"],
                    cwd=tmp_p, timeout=timeout,
                    pending_dir=pending_dir, stage="drawings",
                )
            except TimeoutExpired:
                return None
            if pdf_tmp.is_file() and pdf_tmp.stat().st_size > 0:
                dest = workdir / f"{name}.pdf"
                shutil.copy2(pdf_tmp, dest)
                shutil.copy2(tmp_p / f"{name}.tex", workdir / f"{name}.tex")
                return dest
        return None


def render_drawings(flat: str, files_dir: Path, log: list[str], pending_dir: Path | None = None, *,
                    extra_envs=(), extra_cmds: dict[str, int] | None = None, name_prefix: str = "drawing-",
                    check=None, static: bool = True,
                    define: tuple[list[str], list[str]] | None = None) -> tuple[str, list[str], list[dict]]:
    """Returns (flat with drawings replaced, new asset names, drawing records).

    Second pass (digest_drawings.py): `extra_envs` / `extra_cmds` add the verified `drawing` names, `name_prefix`
    keeps its files apart from the first pass's, `check(pdf) -> reason | None` is the code's witness on each
    compiled PDF (drawing_witness): a reason leaves the call as LaTeX, with one log line. `static=False`: the static
    table's drawings are left alone (they are `sources`' and already rendered, or failed there).
    `define` = (preamble, body) definition sources of a LOCAL name a verified `drawing` row adds (`local_definitions`): the
    cut-down preamble gets them back, like a wrapper's."""
    preamble, body, offset = split_document(flat)
    wrap_envs, wrap_cmds, wrap_pre, wrap_body = drawing_wrappers(flat, files_dir) if static else ([], {}, [], [])
    if define:
        wrap_pre = wrap_pre + [d for d in define[0] if d not in wrap_pre]
        wrap_body = wrap_body + [d for d in define[1] if d not in wrap_body]
    spans = _spans(body, tuple(extra_envs or ()) + tuple(wrap_envs), {**(extra_cmds or {}), **wrap_cmds}, static=static)
    if not spans:
        return flat, [], []
    pre_lines = [ln for ln in preamble.splitlines() if not re.match(r"\s*\\documentclass", ln)]
    full = "\n".join(pre_lines)
    kept = lean_blocks(full)                         # whole definitions (a multi-line \newcommand / \tikzset is one block)
    lean_raw = "\n".join(kept)                       # the kept blocks as written (where a wrapper's definition is looked for)
    lean = "\n".join(tolerant_line(b) for b in kept)
    needs = "\\usepackage{tikz}\n\\usepackage{amsmath,amssymb}\n"
    out_dir = files_dir / OUT_DIR
    out_dir.mkdir(exist_ok=True)
    assets, records = [], []
    pieces, last = [], 0
    deadline = time.monotonic() + TOTAL_SECONDS
    for n, (s, e, kind) in enumerate(spans, start=1):
        src = body[s:e]
        name = f"{name_prefix}{n}"
        extra = "\\usepackage{chemfig}\n" if kind == "chemfig" else ""
        pdf = None
        page_why = None
        # a wrapper's own begin code may need vertical mode (`\begin{center}`), which the plain standalone class refuses: the
        # same call is tried again in standalone's varwidth box. Only a name the paper's wrapper or a verified `drawing` row
        # adds gets the second try; the static table's own drawings compile as they always did.
        classes = (CLASS_PLAIN, CLASS_VARWIDTH) if kind not in STATIC_ENVS and kind != "chemfig" else (CLASS_PLAIN,)
        for pre, opts in ((p, o) for p in (full, lean) for o in classes):
            left = deadline - time.monotonic()
            if left <= 0:
                log.append(f"drawing time cap ({TOTAL_SECONDS} s per paper) reached at {kind} #{n}")
                break
            # a wrapper the paper defines in its preamble is gone from the cut-down preamble: defined again; one defined in
            # the body was never in the preamble
            again = wrap_body + ([d for d in wrap_pre if d not in lean_raw] if pre is lean else [])
            again = "\n".join(again) + "\n" if again else ""
            doc = (f"\\documentclass[{opts}]{{standalone}}\n{pre}\n{needs}{extra}{again}{PAGE_RESET}\\begin{{document}}\n"
                   f"{src}\n\\end{{document}}\n")
            pdf = _compile(doc, out_dir, name, min(COMPILE_SECONDS, left),
                           files_dir=files_dir, pending_dir=pending_dir)
            if pdf:
                bad = page_problem(pdf)      # measured on the page itself: a compile that "worked" can still be blank or cut
                if bad:
                    pdf.unlink(missing_ok=True)
                    (out_dir / f"{name}.tex").unlink(missing_ok=True)
                    page_why = bad
                    pdf = None
                    continue                 # the next preamble / class gets its try
            if pdf and check is not None:
                why = check(pdf)
                if why:
                    pdf.unlink(missing_ok=True)
                    (out_dir / f"{name}.tex").unlink(missing_ok=True)
                    log.append(f"{kind} #{n} not used as a drawing ({why}); left as LaTeX")
                    pdf = None
                    break
            if pdf:
                break
        rec = {"kind": kind, "source": src, "file": None}
        if pdf:
            rel = f"{OUT_DIR}/{pdf.name}"
            assets.append(rel)
            rec["file"] = rel
            pieces.append(body[last:s] + f"\\includegraphics{{{rel}}}")
            log.append(f"rendered {kind} -> {rel}")
        else:
            (out_dir / f"{name}.tex").unlink(missing_ok=True)
            pieces.append(body[last:e])
            if not any(line.startswith(f"{kind} #{n} not used") for line in log):
                log.append(f"could not render {kind} #{n}" + (f" (its page: {page_why})" if page_why else "") + "; left as LaTeX")
        last = e
        records.append(rec)
    new_body = "".join(pieces) + body[last:]
    return flat[:offset] + new_body + flat[offset + len(body):], assets, records


PAGE_DPI = 100         # coarse is enough: the border is 2 pt (2.8 px)
PAGE_TOUCH_PX = 1      # ink this close to a page edge touches it
PAGE_BLANK_PX = 8      # a blank band this wide (5.8 pt, the border is 2 pt) on the opposite side


def page_problem(pdf: Path) -> str | None:
    """None when the compiled page holds a whole drawing; else the reason it does not. Measured on the rendered page
    (pdftoppm, grey): `standalone` crops the page to the drawing plus a 2 pt border, so a whole drawing has about the
    same thin margin on both sides of each axis. A drawing shifted off its page (a paper style's margins) shows as
      * no ink at all: a blank page;
      * ink touching one edge while the opposite side is a wide blank band: the page cut the drawing off there.
    An arrow tip or a thick line that reaches an edge by itself is not a cut (the opposite margin is still thin).
    No tool, or a page pdftoppm cannot read: no verdict (None), the compile itself succeeded."""
    if not shutil.which("pdftoppm"):
        return None
    try:
        raw = subprocess.run(["pdftoppm", "-gray", "-r", str(PAGE_DPI), "-singlefile", "-f", "1", "-l", "1", str(pdf)],
                             capture_output=True, timeout=60).stdout
        head = re.match(rb"P5\s+(\d+)\s+(\d+)\s+255\s", raw)
        if not head:
            return None
        w, h = int(head.group(1)), int(head.group(2))
        px = raw[head.end():]
        if len(px) < w * h or w < 3 or h < 3:
            return None
    except (OSError, subprocess.SubprocessError):
        return None
    rows = [i for i in range(h) if min(px[i * w:(i + 1) * w]) < 250]
    cols = [i for i in range(w) if min(px[i:w * h:w]) < 250]
    if not rows or not cols:
        return "blank (no ink on the page)"
    cut = []
    for side, near, far in (("left", cols[0], w - 1 - cols[-1]), ("right", w - 1 - cols[-1], cols[0]),
                            ("top", rows[0], h - 1 - rows[-1]), ("bottom", h - 1 - rows[-1], rows[0])):
        if near <= PAGE_TOUCH_PX and far >= PAGE_BLANK_PX:
            cut.append(side)
    if cut:
        return f"drawing touches the page edge ({', '.join(cut)}) with blank space on the other side: cut off"
    return None


# ---------------------------------------------------------------------------
# Code's witness for a drawing the MODEL named (second pass)
# ---------------------------------------------------------------------------

MAX_LABEL_WORDS = 80   # a drawing's own text (labels, tick numbers, legends); a page of prose is not a drawing


def drawing_witness(pdf: Path) -> str | None:
    """None when the compiled PDF looks like a drawing; else the reason it does not. A model row alone must never
    turn text into an image (the words would leave the XML), so the compiled result is measured:
      * it must DRAW something (a path or an image: pdftocairo's SVG has a <path> or <image> outside its glyph
        definitions): a block that only typesets words is not a drawing;
      * its own text stays short (MAX_LABEL_WORDS words by pdftotext): a block with paragraphs of prose is text.
    A missing tool (pdftocairo / pdftotext) is a reason too: no witness, no replacement."""
    import shutil
    import subprocess
    if not (shutil.which("pdftotext") and shutil.which("pdftocairo")):
        return "pdftotext / pdftocairo not found: nothing to prove it is a drawing"
    try:
        text = subprocess.run(["pdftotext", "-raw", str(pdf), "-"], capture_output=True, text=True, timeout=60).stdout
        svg = subprocess.run(["pdftocairo", "-svg", str(pdf), "-"], capture_output=True, text=True, timeout=60).stdout
    except (OSError, subprocess.SubprocessError) as error:
        return f"could not measure the compiled PDF: {error}"
    words = len(text.split())
    if words > MAX_LABEL_WORDS:
        return f"its compiled page holds {words} words of text (more than {MAX_LABEL_WORDS}): text, not a drawing"
    shapes = svg.split("</defs>", 1)[-1]
    if not re.search(r"<(?:path|image)\b", shapes):
        return "its compiled page draws no line, shape or image"
    return None
