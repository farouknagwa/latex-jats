r"""The cut-down ("lean") preamble of a drawing compile keeps a definition WHOLE (REVIEW_2026-12-14.md, open item e4 follow-up).

The lean preamble is what a standalone drawing gets when the paper's full preamble does not compile. It kept ONE line per
definition, so a multi-line `\newcommand{\pt}[2]{%` ... `}` or `\tikzset{` ... `}` left an unclosed group, the compile failed and
the drawing stayed LaTeX. `drawings.lean_blocks` now reads each definition's full extent (brace matching with the paper's own
comments blanked); a one-line definition is exactly the line it was, tolerant handling (`tolerant_line`) is unchanged.

Offline tests stub the compile; the Docker test (LATEX_JATS_DOCKER_TESTS=1) compiles a multi-line \tikzset and \newcommand around
a tikzpicture for real, with a preamble line only the lean preamble survives."""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import drawings  # noqa: E402

DOCKER = pytest.mark.skipif(not (os.environ.get("LATEX_JATS_DOCKER_TESTS") == "1" and shutil.which("docker")
                                 and shutil.which("pdftotext") and shutil.which("pdftocairo")),
                            reason="set LATEX_JATS_DOCKER_TESTS=1 (the latex-jats-tex Docker image, pdftotext, pdftocairo) to compile for real")


@pytest.fixture
def files(tmp_path):
    d = tmp_path / "files"
    d.mkdir()
    return d


def balanced(tex: str) -> bool:
    depth = 0
    i = 0
    while i < len(tex):
        if tex[i] == "\\":
            i += 2
            continue
        depth += {"{": 1, "}": -1}.get(tex[i], 0)
        if depth < 0:
            return False
        i += 1
    return depth == 0


# ------------------------------------------------------------------ lean_blocks
@pytest.mark.parametrize("text, expected", [
    # a one-line definition is the line itself (a trailing comment stays)
    ("\\usepackage{tikz}\n\\newcommand{\\x}{y} % why\n", ["\\usepackage{tikz}", "\\newcommand{\\x}{y} % why"]),
    # \newcommand: braces over several lines, the %-line-end, the [n][default] forms, the unbraced name, the star
    ("\\newcommand{\\pt}[2]{%\n  \\node at (#1,#2) {$\\bullet$};\n}\n\\x",
     ["\\newcommand{\\pt}[2]{%\n  \\node at (#1,#2) {$\\bullet$};\n}"]),
    ("\\newcommand*\\foo[2][d]\n{\n  y}\n", ["\\newcommand*\\foo[2][d]\n{\n  y}"]),
    ("\\renewcommand{\\bar}{\n  z\n}\n\\providecommand{\\q}{\n r}\n", ["\\renewcommand{\\bar}{\n  z\n}", "\\providecommand{\\q}{\n r}"]),
    # \tikzset / \pgfplotsset / \tikzstyle / \usetikzlibrary over several lines
    ("\\tikzset{\n  a/.style={draw,\n    thick},\n  b/.style={fill=red}\n}\n\\pgfplotsset{\n compat=1.18}\n\\usetikzlibrary{arrows,\n  calc}\n",
     ["\\tikzset{\n  a/.style={draw,\n    thick},\n  b/.style={fill=red}\n}", "\\pgfplotsset{\n compat=1.18}", "\\usetikzlibrary{arrows,\n  calc}"]),
    ("\\tikzstyle{box}=[draw,\n  label={[x]left:y},\n  rounded corners]\n", ["\\tikzstyle{box}=[draw,\n  label={[x]left:y},\n  rounded corners]"]),
    # \def with parameters, \definecolor / \colorlet, \DeclareMathOperator, \usepackage with options over lines
    ("\\def\\baz#1#2{%\n \\draw (#1) -- (#2);}\n", ["\\def\\baz#1#2{%\n \\draw (#1) -- (#2);}"]),
    ("\\definecolor{mine}{rgb}{\n 0.1,0.2,0.3}\n\\colorlet{c2}{mine!50}\n", ["\\definecolor{mine}{rgb}{\n 0.1,0.2,0.3}", "\\colorlet{c2}{mine!50}"]),
    ("\\DeclareMathOperator*{\\argmin}{arg\n min}\n", ["\\DeclareMathOperator*{\\argmin}{arg\n min}"]),
    ("\\usepackage[\n  utf8,\n  T1]{inputenc}\n", ["\\usepackage[\n  utf8,\n  T1]{inputenc}"]),
    # a brace inside a comment does not count; a commented-out definition is not one
    ("\\tikzset{\n  a/.style={draw, % } still inside\n    thick}\n}\n% \\newcommand{\\gone}{\n\\usepackage{pgf}\n",
     ["\\tikzset{\n  a/.style={draw, % } still inside\n    thick}\n}", "\\usepackage{pgf}"]),
    # several definitions on one line and a definition that continues over lines
    ("\\newcommand{\\a}{x}\\tikzset{\n  z/.style={}}\n", ["\\newcommand{\\a}{x}\\tikzset{\n  z/.style={}}"]),
    # a skipped package is left out whole, also one with options over lines
    ("\\usepackage{tikz}\n\\usepackage[\n colorlinks]{hyperref}\n\\usepackage{nips_2020}\n\\usepackage{pgf}\n", ["\\usepackage{tikz}", "\\usepackage{pgf}"]),
    # no known shape / arguments that never close: the one line, as before; the next definition is still read
    ("\\let\\a=\\b\n\\newcommand{\\broken}{unclosed\n\\usepackage{pgf}\n", ["\\let\\a=\\b", "\\newcommand{\\broken}{unclosed", "\\usepackage{pgf}"]),
    # not a definition the drawing needs
    ("\\newenvironment{e}{a}{b}\n\\newtheorem{t}{T}\n\\title{x}\n", []),
])
def test_lean_blocks_take_the_full_extent_of_a_definition(text, expected):
    assert drawings.lean_blocks(text) == expected


def test_a_line_inside_a_kept_definition_is_not_kept_twice():
    text = "\\newcommand{\\outer}{\n\\usepackage{inside}\n\\tikzset{x/.style={}}\n}\n"
    assert drawings.lean_blocks(text) == [text.rstrip("\n")]


def test_every_block_of_a_balanced_preamble_is_balanced():
    text = ("\\newcommand{\\pt}[2]{%\n \\node at (#1,#2) {x};\n}\n\\tikzset{\n a/.style={\n  draw},\n}\n"
            "\\def\\z#1{%\n {#1}}\n\\definecolor{c}{rgb}{\n1,0,0}\n")
    blocks = drawings.lean_blocks(text)
    assert len(blocks) == 4 and all(balanced(b) for b in blocks)


def test_tolerant_line_reads_the_start_of_a_whole_definition():
    block = "\\newcommand{\\pt}[2]{%\n  \\node at (#1,#2) {x};\n}"
    assert drawings.tolerant_line(block) == "\\providecommand{\\pt}[2]{%\n  \\node at (#1,#2) {x};\n}"
    block = "\\DeclareMathOperator*{\\argmin}{arg\n min}"
    assert drawings.tolerant_line(block) == "\\ifdefined\\argmin\\else " + block + "\\fi"
    block = "\\renewcommand{\\bar}{\n z\n}"
    assert drawings.tolerant_line(block) == "\\providecommand{\\bar}{}" + block


# ------------------------------------------------------------------ the compile sees them
FLAT = r"""\documentclass{article}
\usepackage{tikz}
\usepackage{hyperref}
\tikzset{
  mynode/.style={circle, draw,
    minimum size=3mm},
  other/.style={fill=red}
}
\newcommand{\pt}[2]{%
  \node[mynode] at (#1,#2) {};
}
\begin{document}
Text.
\begin{tikzpicture}
  \pt{0}{0}
  \node[other] at (1,1) {};
\end{tikzpicture}
\end{document}
"""


def recording_compile(accept):
    docs: list[str] = []

    def compile_(tex, workdir, name, timeout=0, files_dir=None, pending_dir=None):
        docs.append(tex)
        if not accept(tex):
            return None
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / f"{name}.pdf").write_bytes(b"%PDF-1.4 stub")
        (workdir / f"{name}.tex").write_text(tex, encoding="utf-8")
        return workdir / f"{name}.pdf"
    return compile_, docs


def test_the_lean_preamble_carries_the_whole_tikzset_and_newcommand(files):
    # TeX refuses the full preamble (hyperref in a standalone drawing); it takes the lean one when its groups close and the styles are there
    def accept(tex):
        return "hyperref" not in tex and balanced(tex) and "other/.style={fill=red}" in tex and "\\node[mynode] at (#1,#2) {};" in tex
    compile_, docs = recording_compile(accept)
    log: list[str] = []
    with mock.patch.object(drawings, "_compile", compile_):
        new, assets, _recs = drawings.render_drawings(FLAT, files, log)
    assert assets == ["jats-drawings/drawing-1.pdf"], log
    assert len(docs) == 2                                              # the full preamble, then the lean one
    lean = docs[1]
    assert "\\providecommand{\\pt}[2]{%\n  \\node[mynode] at (#1,#2) {};\n}" in lean          # tolerant, and whole
    assert "\\tikzset{\n  mynode/.style={circle, draw,\n    minimum size=3mm},\n  other/.style={fill=red}\n}" in lean
    assert "hyperref" not in lean
    assert "\\begin{tikzpicture}" not in new.split("\\begin{document}")[1]


def test_the_lean_preamble_of_a_one_line_preamble_is_what_it_was(files):
    flat = "\\documentclass{article}\n\\usepackage{tikz}\n\\newcommand{\\x}{y} % c\n\\usepackage{hyperref}\n\\begin{document}\n" \
           "\\begin{tikzpicture}\\draw (0,0)--(1,1);\\end{tikzpicture}\n\\end{document}\n"
    compile_, docs = recording_compile(lambda tex: False)
    with mock.patch.object(drawings, "_compile", compile_):
        drawings.render_drawings(flat, files, [])
    assert docs[1] == ("\\documentclass[border=2pt]{standalone}\n\\usepackage{tikz}\n\\providecommand{\\x}{y} % c\n"
                       "\\usepackage{tikz}\n\\usepackage{amsmath,amssymb}\n" + drawings.PAGE_RESET + "\\begin{document}\n"
                       "\\begin{tikzpicture}\\draw (0,0)--(1,1);\\end{tikzpicture}\n\\end{document}\n")


WRAP = r"""\documentclass{article}
\usepackage{tikz}
\usepackage{hyperref}
\newcommand{\myplot}[1]{%
  \begin{tikzpicture}
    \draw (0,0) -- (#1,1);
  \end{tikzpicture}%
}
\begin{document}
Text \myplot{2}.
\end{document}
"""


def test_a_multi_line_wrapper_in_the_preamble_is_defined_once_and_whole_in_the_lean_preamble(files):
    compile_, docs = recording_compile(lambda tex: "hyperref" not in tex and balanced(tex))
    with mock.patch.object(drawings, "_compile", compile_):
        _new, assets, _recs = drawings.render_drawings(WRAP, files, [])
    assert assets == ["jats-drawings/drawing-1.pdf"]
    lean = docs[-1]
    assert lean.count("{\\myplot}") == 1                                  # not once as the cut line and once as the wrapper's definition
    assert "\\providecommand{\\myplot}[1]{%\n  \\begin{tikzpicture}\n    \\draw (0,0) -- (#1,1);\n  \\end{tikzpicture}%\n}" in lean


def test_an_unclosed_definition_does_not_swallow_the_rest(files):
    flat = ("\\documentclass{article}\n\\usepackage{tikz}\n\\newcommand{\\broken}{unclosed\n\\usepackage{pgf}\n\\usepackage{hyperref}\n"
            "\\begin{document}\n\\begin{tikzpicture}\\draw (0,0)--(1,1);\\end{tikzpicture}\n\\end{document}\n")
    compile_, docs = recording_compile(lambda tex: False)
    with mock.patch.object(drawings, "_compile", compile_):
        drawings.render_drawings(flat, files, [])
    assert "\\usepackage{pgf}" in docs[1].split("\\begin{document}")[0]


# ------------------------------------------------------------------ real compile (Docker)
REAL = r"""\documentclass{article}
\usepackage{tikz}
\usepackage{nips_2020}
\tikzset{
  mynode/.style={circle, draw,
    minimum size=3mm},
  other/.style={fill=red,
    draw=blue}
}
\newcommand{\pt}[2]{%
  \node[mynode] at (#1,#2) {};
}
\begin{document}
Text.
\begin{tikzpicture}
  \pt{0}{0}
  \node[other] at (1,1) {};
  \draw (0,0) -- (1,1);
\end{tikzpicture}
\end{document}
"""


@DOCKER
def test_docker_a_multi_line_tikzset_and_newcommand_reach_the_standalone_drawing(files):
    # `\usepackage{nips_2020}` has no file: the paper's full preamble stops (halt-on-error), the lean preamble leaves it out
    log: list[str] = []
    new, assets, recs = drawings.render_drawings(REAL, files, log)
    assert assets == ["jats-drawings/drawing-1.pdf"], log
    assert drawings.drawing_witness(files / recs[0]["file"]) is None
    assert "\\begin{tikzpicture}" not in new.split("\\begin{document}")[1]
