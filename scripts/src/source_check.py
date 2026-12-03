"""Find errors in the INPUT LaTeX (not tool bugs) before any money is spent on a paper.

    errors, warnings = check(flat_tex, files)

`errors` are problems that make the source itself unusable; the pipeline stops at
`inventory` with status SOURCE_ERROR and refuses every model stage until the source
changes (the check is tied to the sha256 of 01_sources/main_flat.tex). Only strong,
unambiguous signals are errors, so a paper arXiv compiled is not stopped by mistake:

  * no \\begin{document} or no \\end{document}
  * \\begin{X} / \\end{X} counts differ in the document body (X in a fixed list of
    environments a compiled paper always closes; skipped for X that a preamble macro opens)
  * a '}' closes nothing in the document body (comments, verbatim and \\{ \\} removed first;
    an unclosed '{' is only a warning: LaTeX still compiles the paper)
  * an \\includegraphics file is in neither the archive nor a converted figure
  * an \\input / \\include file is missing from the archive (left as is by `sources`)

Text LaTeX never typesets (\\iffalse ... \\fi, a comment environment) is dropped first, and a file
named inside \\IfFileExists{file}{yes}{no} may be missing (only one branch is read).

Weaker signals (no .bbl for a \\bibliography, etc.) are warnings: shown, never stopping.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import PurePosixPath

from src.texutil import drop_dead_code, read_arg

CHECKED_ENVS = ("figure", "figure*", "table", "table*", "tabular", "tabular*", "equation", "equation*",
                "align", "align*", "itemize", "enumerate", "description", "abstract", "theorem", "proof",
                "array", "center", "minipage", "thebibliography")
VERBATIM_RE = re.compile(r"\\begin\{(verbatim\*?|lstlisting|minted|Verbatim|comment)\}.*?\\end\{\1\}", re.S)
INLINE_VERB_RE = re.compile(r"\\verb\*?(.).*?\1|\\(?:url|path)\{[^}]*\}")
GRAPHIC_RE = re.compile(r"\\includegraphics\s*(?:\[[^\]]*\]\s*)?\{([^{}]+)\}")
IMAGE_EXT = (".png", ".jpg", ".jpeg", ".gif", ".pdf", ".eps", ".svg", ".tif", ".tiff", ".ps")


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _clean(body: str) -> str:
    body = VERBATIM_RE.sub(" ", body)
    body = INLINE_VERB_RE.sub(" ", body)
    return re.sub(r"\\[\\{}%$&#_]", " ", body)  # escaped braces and \\ line breaks


def _iffileexists_spans(text: str) -> list[tuple[int, int]]:
    spans = []
    for m in re.finditer(r"\\IfFileExists(?![A-Za-z@])", text):
        i = m.end()
        for _ in range(3):
            arg, j = read_arg(text, i)
            if arg is None:
                break
            i = j
        spans.append((m.start(), i))
    return spans


def _brace_balance(body: str) -> int:
    return body.count("{") - body.count("}")


def _graphic_found(name: str, files: set[str]) -> bool:
    name = name.strip().strip('"')
    stems = {name, name.lstrip("./")}
    lower = {f.lower() for f in files}
    base = {PurePosixPath(f).name.lower() for f in files}
    for stem in stems:
        cands = [stem] if PurePosixPath(stem).suffix.lower() in IMAGE_EXT else [stem + e for e in IMAGE_EXT] + [stem]
        for c in cands:
            if c.lower() in lower or PurePosixPath(c).name.lower() in base:
                return True
    return False


def check(flat: str, files: list[str], sources_log: list[str] | None = None) -> tuple[list[str], list[str]]:
    errors: list[str] = []
    warnings: list[str] = []
    if not re.search(r"\\begin\s*\{document\}", flat):
        return ["no \\begin{document}: the main file is not a complete LaTeX document"], warnings
    if not re.search(r"\\end\s*\{document\}", flat):
        errors.append("no \\end{document}: the main file is cut off or incomplete")
    start = re.search(r"\\begin\s*\{document\}", flat).end()
    end = re.search(r"\\end\s*\{document\}", flat[start:])
    # \iffalse ... \fi and comment environments are never typeset: nothing in them is checked
    body = drop_dead_code(_clean(flat[start:start + end.start()] if end else flat[start:]))
    preamble = flat[:start]
    for env in CHECKED_ENVS:
        e = re.escape(env)
        if re.search(r"\\(begin|end)\s*\{" + e + r"\}", preamble):
            continue  # a macro opens/closes it (\newcommand{\beq}{\begin{equation}}): counts mean nothing
        b = len(re.findall(r"\\begin\s*\{" + e + r"\}", body))
        n = len(re.findall(r"\\end\s*\{" + e + r"\}", body))
        if b != n:
            errors.append(f"\\begin{{{env}}} ×{b} but \\end{{{env}}} ×{n}: an environment is not closed")
    bal = _brace_balance(body)
    if bal < 0:  # "Too many }'s": LaTeX stops
        errors.append(f"curly braces do not balance in the document body ({bal}: a '}}' closes nothing)")
    elif bal > 0:  # an unclosed '{' only gives "\end occurred inside a group": the paper still compiles (1801.00862)
        warnings.append(f"curly braces do not balance in the document body (+{bal}: a '{{' is never closed)")
    fileset = set(files)
    optional = _iffileexists_spans(body)  # \IfFileExists{a.pdf}{\includegraphics{a}}{..}: only one branch is read
    missing = sorted({m.group(1).strip() for m in GRAPHIC_RE.finditer(body)
                      if "#" not in m.group(1) and "\\" not in m.group(1)
                      and not any(a <= m.start() < b for a, b in optional)
                      and not _graphic_found(m.group(1), fileset)})
    if missing:
        errors.append(f"figure file(s) missing from the archive: {', '.join(missing[:8])}"
                      + (f" (+{len(missing) - 8} more)" if len(missing) > 8 else ""))
    for line in sources_log or []:
        if line.startswith("input not found, kept as is: "):
            name = line.split(": ", 1)[1]
            if "#" not in name and "\\" not in name and not name.endswith((".sty", ".cls", ".bbl", ".clo")):
                errors.append(f"\\input file missing from the archive: {name}")
        elif line.startswith("input outside the archive refused, kept as is: "):
            errors.append(f"\\input file outside the archive (an absolute or ../ path): {line.split(': ', 1)[1]}")
        elif "no .bbl" in line:
            warnings.append(line)
    return errors, warnings
