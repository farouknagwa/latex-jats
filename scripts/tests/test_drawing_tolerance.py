r"""Three limits of the first drawings pass (REVIEW_2026-12-14.md, open items e3, e4, e6).

e3. A wrapper whose begin code needs vertical mode (`\begin{center}` in `\newenvironment{cbox}{\begin{center}\begin{tikzpicture}`)
    failed in the plain `standalone` class and stayed LaTeX. A name the paper's wrapper (or a verified `drawing` row) adds is
    now tried again in standalone's `varwidth` box; the static table's drawings and the wrappers that already worked compile
    exactly as before (one plain attempt).
e4. A paper whose preamble holds a line TeX survives in nonstopmode (`\newcommand{\theHalgorithm}` of a name the algorithm
    package defines, as base paper 1406.2661v1 has) got no drawing: `-halt-on-error` stops on both the full and the lean
    preamble. The lean preamble is now tolerant (`drawings.tolerant_line`): \newcommand -> \providecommand, \renewcommand
    guarded, \DeclareMathOperator only for a free name. The full preamble stays the paper's own.
e6. `\NewDocumentCommand{\xpic}{s O{1} m}{\begin{tikzpicture}..}` is a drawing wrapper too; its call is read by its argument spec.

Offline tests stub the compile; the Docker tests (LATEX_JATS_DOCKER_TESTS=1) compile for real."""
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

CBOX = r"\newenvironment{cbox}[1]{\begin{center}\begin{tikzpicture}[scale=#1]}{\end{tikzpicture}\end{center}}"
FLAT_CBOX = ("\\documentclass{article}\n\\usepackage{tikz}\n" + CBOX + "\n\\begin{document}\nText.\n"
             "\\begin{cbox}{2}\\draw (0,0) -- (1,1);\\end{cbox}\n\\end{document}\n")
FLAT_CLASH = r"""\documentclass{article}
\usepackage{tikz}
\usepackage{algorithm}
\usepackage{algorithmic}
\newcommand{\theHalgorithm}{\arabic{algorithm}}
\begin{document}
Text.
\begin{tikzpicture}\draw (0,0) -- (1,1);\end{tikzpicture}
\end{document}
"""
XPIC = r"\NewDocumentCommand{\xpic}{s O{1} m}{\begin{tikzpicture}[scale=#2]\draw (0,0) -- (#3,1);\IfBooleanT{#1}{\node at (0,0) {*};}\end{tikzpicture}}"
FLAT_XPARSE = ("\\documentclass{article}\n\\usepackage{tikz}\n\\usepackage{xparse}\n" + XPIC + "\n\\begin{document}\nText.\n"
               "\\xpic*[2]{3} and \\xpic{4}\n\\end{document}\n")


@pytest.fixture
def files(tmp_path):
    d = tmp_path / "files"
    d.mkdir()
    return d


def recording_compile(accept=lambda tex: True):
    """A stub compile: every document it is asked to compile is kept, `accept(tex)` says whether TeX would take it."""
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


# ------------------------------------------------------------------ e3: vertical mode in a wrapper
def test_e3_a_wrapper_that_needs_vertical_mode_is_tried_in_a_varwidth_box(files):
    # TeX takes \begin{center} only in the varwidth class: the plain document is refused
    compile_, docs = recording_compile(lambda tex: "varwidth]{standalone}" in tex)
    log: list[str] = []
    with mock.patch.object(drawings, "_compile", compile_):
        new, assets, recs = drawings.render_drawings(FLAT_CBOX, files, log)
    assert assets == ["jats-drawings/drawing-1.pdf"] and recs[0]["kind"] == "cbox"
    assert "\\includegraphics{jats-drawings/drawing-1.pdf}" in new and "\\begin{cbox}" not in new.split("\\begin{document}")[1]
    assert [("varwidth" in d.split("\n")[0]) for d in docs] == [False, True]          # plain first, then varwidth
    assert docs[1].startswith("\\documentclass[border=2pt,varwidth]{standalone}")


def test_e3_a_wrapper_that_already_worked_compiles_once_and_plain(files):
    compile_, docs = recording_compile()
    with mock.patch.object(drawings, "_compile", compile_):
        _new, assets, _recs = drawings.render_drawings(FLAT_CBOX, files, [])
    assert assets == ["jats-drawings/drawing-1.pdf"]
    assert len(docs) == 1 and docs[0].startswith("\\documentclass[border=2pt]{standalone}")


def test_e3_the_static_table_never_gets_the_second_try(files):
    flat = "\\documentclass{article}\n\\usepackage{tikz}\n\\begin{document}\n\\begin{tikzpicture}\\draw (0,0)--(1,1);\\end{tikzpicture}\n\\end{document}\n"
    compile_, docs = recording_compile(lambda tex: False)
    with mock.patch.object(drawings, "_compile", compile_):
        drawings.render_drawings(flat, files, [])
    assert len(docs) == 2                                              # the full and the lean preamble, plain class only
    assert all(d.startswith("\\documentclass[border=2pt]{standalone}") for d in docs)


def test_e3_a_second_pass_name_gets_the_second_try_too(files):
    flat = "\\documentclass{article}\n\\usepackage{myplots}\n\\begin{document}\n\\begin{myplot}x\\end{myplot}\n\\end{document}\n"
    compile_, docs = recording_compile(lambda tex: False)
    with mock.patch.object(drawings, "_compile", compile_):
        drawings.render_drawings(flat, files, [], extra_envs=("myplot",), name_prefix="drawing-v", static=False)
    assert [d.split("\n")[0] for d in docs] == ["\\documentclass[border=2pt]{standalone}", "\\documentclass[border=2pt,varwidth]{standalone}"] * 2


# ------------------------------------------------------------------ e4: a tolerant lean preamble
@pytest.mark.parametrize("line, expected", [
    (r"\newcommand{\theHalgorithm}{\arabic{algorithm}}", r"\providecommand{\theHalgorithm}{\arabic{algorithm}}"),
    (r"\newcommand*{\x}[2]{#1#2}", r"\providecommand*{\x}[2]{#1#2}"),
    (r"  \newcommand\x{y}", r"  \providecommand\x{y}"),
    (r"\renewcommand{\figurename}{Fig.}", r"\providecommand{\figurename}{}\renewcommand{\figurename}{Fig.}"),
    (r"\renewcommand\thesection{\Roman{section}}", r"\providecommand{\thesection}{}\renewcommand\thesection{\Roman{section}}"),
    (r"\DeclareMathOperator{\Pr}{Pr}", r"\ifdefined\Pr\else \DeclareMathOperator{\Pr}{Pr}\fi"),
    (r"\DeclareMathOperator*{\argmax}{arg\,max}", r"\ifdefined\argmax\else \DeclareMathOperator*{\argmax}{arg\,max}\fi"),
    (r"\providecommand{\x}{y}", r"\providecommand{\x}{y}"),
    (r"\usepackage{tikz}", r"\usepackage{tikz}"),
    (r"\def\a{b}", r"\def\a{b}"),
    (r"\newcommandx{\a}{b}", r"\newcommandx{\a}{b}"),                            # another command that starts with the same letters
])
def test_e4_tolerant_line(line, expected):
    assert drawings.tolerant_line(line) == expected


def test_e4_the_lean_preamble_is_tolerant_and_the_full_one_is_the_papers_own(files):
    # a paper whose own preamble TeX refuses (halt-on-error): only the lean document can compile
    compile_, docs = recording_compile(lambda tex: "\\newcommand{\\theHalgorithm}" not in tex)
    with mock.patch.object(drawings, "_compile", compile_):
        new, assets, _recs = drawings.render_drawings(FLAT_CLASH, files, [])
    assert assets == ["jats-drawings/drawing-1.pdf"] and "\\includegraphics" in new
    full, lean = docs
    assert "\\newcommand{\\theHalgorithm}{\\arabic{algorithm}}" in full                # unchanged
    assert "\\providecommand{\\theHalgorithm}{\\arabic{algorithm}}" in lean and "\\newcommand{\\theHalgorithm}" not in lean


def test_e4_a_wrapper_defined_by_newcommand_is_not_defined_twice_in_the_lean_document(files):
    flat = ("\\documentclass{article}\n\\usepackage{tikz}\n\\newcommand{\\theHalgorithm}{x}\n"
            "\\newcommand{\\dotpic}[1]{\\begin{tikzpicture}\\node{#1};\\end{tikzpicture}}\n"
            "\\begin{document}\n\\dotpic{a}\n\\end{document}\n")
    compile_, docs = recording_compile(lambda tex: "\\newcommand" not in tex)          # TeX refuses every \newcommand left in it
    with mock.patch.object(drawings, "_compile", compile_):
        _new, assets, _recs = drawings.render_drawings(flat, files, [])
    assert assets == ["jats-drawings/drawing-1.pdf"]
    lean = docs[-1]
    assert lean.count("\\dotpic[") + lean.count("{\\dotpic}") == 1 and "\\providecommand{\\dotpic}" in lean


# ------------------------------------------------------------------ e6: an xparse wrapper
def test_e6_an_xparse_command_that_wraps_tikz_is_a_wrapper_read_by_its_spec():
    envs, cmds, in_pre, in_body = drawings.drawing_wrappers(FLAT_XPARSE)
    assert envs == [] and list(cmds) == ["xpic"] and isinstance(cmds["xpic"], tuple)
    assert in_pre == [XPIC] and in_body == []
    body = FLAT_XPARSE.split("\\begin{document}", 1)[1]
    spans = drawings._spans(body, envs, cmds)
    assert [body[s:e] for s, e, _k in spans] == ["\\xpic*[2]{3}", "\\xpic{4}"]          # the star and the optional group belong to the call


@pytest.mark.parametrize("definition", [
    r"\NewDocumentCommand{\w}{m}{\begin{center}#1\end{center}}",                       # no drawing
    r"\NewDocumentCommand{\w}{m}{\begin{tikzpicture}#1}",                                # opened only
    r"\RenewDocumentCommand{\w}{m}{\begin{tikzpicture}#1\end{tikzpicture}}",            # restyles something that exists
    r"\NewDocumentCommand{\w}{e{^}}{\begin{tikzpicture}#1\end{tikzpicture}}",           # an argument type this reader does not know
])
def test_e6_what_is_not_an_xparse_wrapper(definition):
    flat = "\\documentclass{article}\n" + definition + "\n\\begin{document}x\\end{document}\n"
    assert drawings.drawing_wrappers(flat)[1] == {}


def test_e6_the_call_with_a_missing_mandatory_argument_is_not_a_span():
    envs, cmds, _a, _b = drawings.drawing_wrappers(FLAT_XPARSE)
    assert drawings._spans("text \\xpic", envs, cmds) == []


def test_e6_the_render_compiles_the_call_in_the_papers_preamble_and_defines_the_command_in_the_lean_one(files):
    compile_, docs = recording_compile()
    with mock.patch.object(drawings, "_compile", compile_):
        new, assets, recs = drawings.render_drawings(FLAT_XPARSE, files, [])
    assert [r["kind"] for r in recs] == ["xpic", "xpic"] and len(assets) == 2
    assert XPIC in docs[0] and "\\xpic*[2]{3}" in docs[0]
    assert new.split("\\begin{document}", 1)[1].count("\\includegraphics{jats-drawings/drawing-") == 2


def test_e6_the_integer_arity_of_a_newcommand_wrapper_is_read_as_before():
    assert drawings._spans("\\dotpic{a}{b}", [], {"dotpic": 2})[0][2] == "dotpic"
    assert drawings._spans("\\dotpic[x]{a}{b}", [], {"dotpic": 2})[0][1] == len("\\dotpic[x]{a}{b}")


# ------------------------------------------------------------------ real compiles (Docker)
@DOCKER
def test_docker_e3_a_wrapper_with_center_in_its_begin_code_becomes_a_drawing(files):
    log: list[str] = []
    new, assets, recs = drawings.render_drawings(FLAT_CBOX, files, log)
    assert assets == ["jats-drawings/drawing-1.pdf"], log
    assert drawings.drawing_witness(files / recs[0]["file"]) is None
    assert "\\begin{cbox}" not in new.split("\\begin{document}")[1]


@DOCKER
def test_docker_e4_a_preamble_error_that_nonstopmode_survives_still_gets_its_drawing(files):
    log: list[str] = []
    new, assets, recs = drawings.render_drawings(FLAT_CLASH, files, log)
    assert assets == ["jats-drawings/drawing-1.pdf"], log
    assert drawings.drawing_witness(files / recs[0]["file"]) is None


@DOCKER
def test_docker_e6_an_xparse_wrapper_becomes_drawings(files):
    log: list[str] = []
    new, assets, recs = drawings.render_drawings(FLAT_XPARSE, files, log)
    assert assets == ["jats-drawings/drawing-1.pdf", "jats-drawings/drawing-2.pdf"], log
    assert "\\xpic" not in new.split("\\begin{document}")[1].replace("\\includegraphics", "")
    for rec in recs:
        assert drawings.drawing_witness(files / rec["file"]) is None


@DOCKER
def test_docker_e4_the_math_operator_clash_and_a_renewed_name_of_a_dropped_package(files):
    flat = ("\\documentclass{article}\n\\usepackage{tikz}\n\\usepackage{amsmath}\n\\usepackage{caption}\n"
            "\\DeclareMathOperator{\\Pr}{Pr}\n\\renewcommand{\\captionfont}{\\small}\n\\newcommand{\\theHalgorithm}{x}\n\\newcommand{\\y}{1}\n"
            "\\newcommand{\\theHalgorithm}{x}\n"
            "\\begin{document}\n\\begin{tikzpicture}\\draw (0,0) -- (\\y,1);\\end{tikzpicture}\n\\end{document}\n")
    log: list[str] = []
    _new, assets, _recs = drawings.render_drawings(flat, files, log)
    assert assets == ["jats-drawings/drawing-1.pdf"], log
