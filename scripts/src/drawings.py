"""Render drawings pandoc cannot read (TikZ, pgfplots, circuitikz, chemfig) to images.

Each drawing is compiled in Docker (never on the host) with pdflatex, then
lualatex, in a `standalone` document that reuses the paper's preamble, and the
source text is replaced by \\includegraphics{jats-drawings/drawing-N.pdf}. The
PDF is the vector original; `sources` converts it to PNG like any other PDF
figure. The drawing's LaTeX is kept next to it (drawing-N.tex). A drawing that
does not compile stays as it was and is reported in the log. If Docker is down,
compilation stops with DockerRequired (the drawing is not left as silent LaTeX).

Two passes use this module. `sources` (stage 1) renders the drawings of the STATIC table: tikzpicture, circuitikz,
tikzcd, chemfig. `digest_drawings.py` (the `drawings` sub-step, after `facts`) renders the environments and commands
the model's verified `drawing` rows name and the static table does not (a package's or class's, e.g.
`\\begin{myplot}`): the same compile, the same failure path, plus the checks of `drawing_witness`.
"""

from __future__ import annotations

import re
import shutil
import tempfile
import time
from pathlib import Path
from subprocess import TimeoutExpired

from src.tex_docker import engines_for, run_command
from src.texutil import read_arg, split_document

OUT_DIR = "jats-drawings"
PRE_FLAT = "main_flat_pre_drawings.tex"   # 01_sources: the flat file as the facts were asked about it (second pass)
TOTAL_SECONDS = 900  # all drawings of one paper together: the rest stay LaTeX once it is used up
COMPILE_SECONDS = 180  # one pdflatex run
STATIC_ENVS = ("tikzpicture", "circuitikz", "tikzcd")    # the first pass's table (sources)
STATIC_COMMANDS = ("chemfig", "schemestart")
ENV_RE = re.compile(r"\\begin\s*\{(" + "|".join(STATIC_ENVS) + r")\}")
CHEMFIG_RE = re.compile(r"\\(" + "|".join(STATIC_COMMANDS) + r")(?![A-Za-z])")
# preamble lines a standalone drawing may need when the full preamble does not compile
KEEP_RE = re.compile(r"^\s*\\(usepackage|RequirePackage|usetikzlibrary|usepgfplotslibrary|pgfplotsset|tikzset|tikzstyle|"
                     r"definecolor|colorlet|newcommand|renewcommand|providecommand|DeclareMathOperator|def|let|setchemfig)\b")
SKIP_PKG = re.compile(r"\\usepackage\s*(\[[^\]]*\])?\s*\{[^}]*\b(hyperref|geometry|fancyhdr|natbib|biblatex|cleveref|"
                      r"titlesec|caption|subcaption|subfig|lineno|showframe|fullpage|nips_?\d*|neurips_?\d*|icml\d*)\b[^}]*\}")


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


def _command_spans(body: str, extra_cmds: dict[str, int]) -> list[tuple[int, int, str]]:
    r"""(start, end, name) of each call `\name[opt]{a1}..{ak}` of a command whose verified argument count is k
    (optional groups between the arguments are part of the call)."""
    out = []
    for name, k in extra_cmds.items():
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
                    check=None, static: bool = True) -> tuple[str, list[str], list[dict]]:
    """Returns (flat with drawings replaced, new asset names, drawing records).

    Second pass (digest_drawings.py): `extra_envs` / `extra_cmds` add the verified `drawing` names, `name_prefix`
    keeps its files apart from the first pass's, `check(pdf) -> reason | None` is the code's witness on each
    compiled PDF (drawing_witness): a reason leaves the call as LaTeX, with one log line. `static=False`: the static
    table's drawings are left alone (they are `sources`' and already rendered, or failed there)."""
    preamble, body, offset = split_document(flat)
    spans = _spans(body, extra_envs, extra_cmds, static=static)
    if not spans:
        return flat, [], []
    pre_lines = [ln for ln in preamble.splitlines() if not re.match(r"\s*\\documentclass", ln)]
    full = "\n".join(pre_lines)
    lean = "\n".join(ln for ln in pre_lines if KEEP_RE.match(ln) and not SKIP_PKG.search(ln))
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
        for pre in (full, lean):
            left = deadline - time.monotonic()
            if left <= 0:
                log.append(f"drawing time cap ({TOTAL_SECONDS} s per paper) reached at {kind} #{n}")
                break
            doc = (f"\\documentclass[border=2pt]{{standalone}}\n{pre}\n{needs}{extra}\\begin{{document}}\n"
                   f"{src}\n\\end{{document}}\n")
            pdf = _compile(doc, out_dir, name, min(COMPILE_SECONDS, left),
                           files_dir=files_dir, pending_dir=pending_dir)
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
                log.append(f"could not render {kind} #{n}; left as LaTeX")
        last = e
        records.append(rec)
    new_body = "".join(pieces) + body[last:]
    return flat[:offset] + new_body + flat[offset + len(body):], assets, records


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
