r"""A drawing the paper wraps (REVIEW_2026-12-14 section 13, items d1 and d2).

d2. `\newenvironment{plotbox}[1]{\begin{tikzpicture}[scale=#1]}{\end{tikzpicture}}` (in the file or in a local .sty of the
archive) or a `\newcommand` whose body holds a whole tikzpicture has no `\begin{tikzpicture}` where it is CALLED, so neither
drawing pass saw it: the static table found nothing, and the second pass only reads a package's or class's names (a name the
archive defines is read from its definition by code, never from the model). The decision: code reads the definition
(`drawings.drawing_wrappers`), a name whose begin code opens and whose end code closes a static drawing environment is a
drawing wrapper, and its CALL is rendered like the drawing it contains: the whole call is compiled in the paper's own preamble
(which defines the wrapper) and replaced by the image. First pass (`sources`), code only, no model row, no new stage.

d1. The second pass (`digest_drawings.py`) compiles a verified `drawing` name for real: a package environment (quantikz) and an
environment of a local package that wraps pgf code (`myplot`, row stubbed as a package one: the pipeline itself marks a name the
archive defines as local, which is not a second-pass candidate).

Offline tests stub the compile; the Docker tests (LATEX_JATS_DOCKER_TESTS=1, the latex-jats-tex image, pdftocairo) compile for real."""
from __future__ import annotations

import json
import os
import re
import shutil
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import digest_drawings as DD  # noqa: E402
from src import common, drawings, facts  # noqa: E402

PREAMBLE_WRAPPER = (r"\newenvironment{plotbox}[1]{\begingroup\small\begin{tikzpicture}[scale=#1]}"
                    r"{\end{tikzpicture}\endgroup}")
FLAT = r"""\documentclass{article}
\usepackage{tikz}
\usepackage{myplot}
""" + PREAMBLE_WRAPPER + r"""
\newcommand{\dotpic}[2]{\begin{tikzpicture}\node at (0,0) {#1};\draw (0,0) -- (#2,0);\end{tikzpicture}}
\newenvironment{quote2}{\begin{quote}}{\end{quote}}
\begin{document}
Before.
\begin{plotbox}{2}
\draw (0,0) -- (1,1);
\end{plotbox}
Then \dotpic{a}{2} and a local-package one:
\begin{myplot}[1.5]
\draw (0,0) circle (1);
\end{myplot}
\begin{quote2}No drawing here.\end{quote2}
\begin{tikzpicture}\draw (0,0) -- (3,3);\end{tikzpicture}
End.
\end{document}
"""
MYPLOT_STY = (r"\ProvidesPackage{myplot}" "\n" r"\RequirePackage{tikz}" "\n"
              r"\newenvironment{myplot}[1][1]{\begin{tikzpicture}[scale=#1]}{\end{tikzpicture}}" "\n")


@pytest.fixture
def files(tmp_path):
    d = tmp_path / "files"
    d.mkdir()
    (d / "myplot.sty").write_text(MYPLOT_STY, encoding="utf-8")
    return d


# ------------------------------------------------------------------ reading the definitions
def test_wrappers_are_read_from_the_file_and_from_a_local_package(files):
    envs, cmds, in_pre, in_body = drawings.drawing_wrappers(FLAT, files)
    assert envs == ["plotbox", "myplot"]                # quote2 holds no drawing; the .sty's one comes after the file's
    assert cmds == {"dotpic": 2}
    assert in_pre == [PREAMBLE_WRAPPER, r"\newcommand{\dotpic}[2]{\begin{tikzpicture}\node at (0,0) {#1};\draw (0,0) -- (#2,0);\end{tikzpicture}}"]
    assert in_body == []                                # the .sty's definition comes with its \usepackage


def test_a_definition_in_the_body_is_reported_as_such(files):
    flat = FLAT.replace("\\begin{document}\n", "\\begin{document}\n" + PREAMBLE_WRAPPER.replace("plotbox", "late") + "\n")
    envs, _cmds, _pre, in_body = drawings.drawing_wrappers(flat, files)
    assert "late" in envs and in_body == [PREAMBLE_WRAPPER.replace("plotbox", "late")]


@pytest.mark.parametrize("definition", [
    r"\newenvironment{w}{\begin{tikzpicture}}{\end{tikzpicture}}",
    r"\newenvironment{w}[2][x]{\begin{tikzpicture}[#1]}{\end{tikzpicture}}",
    r"\newenvironment*{w}{\begin{tikzcd}}{\end{tikzcd}}",
    r"\newenvironment{w}{\begin{circuitikz}}{\end{circuitikz}}",
    r"\NewDocumentEnvironment{w}{O{1} m}{\begin{tikzpicture}[scale=#1]}{\end{tikzpicture}}",
    r"\newcommand{\w}{\begin{tikzpicture}\draw (0,0)--(1,1);\end{tikzpicture}}",
])
def test_what_is_a_drawing_wrapper(definition):
    flat = "\\documentclass{article}\n" + definition + "\n\\begin{document}x\\end{document}\n"
    envs, cmds, _a, _b = drawings.drawing_wrappers(flat)
    assert (envs, list(cmds)) == ((["w"], []) if "nvironment" in definition else ([], ["w"]))


@pytest.mark.parametrize("definition", [
    r"\newenvironment{w}{\begin{center}}{\end{center}}",                                        # no drawing
    r"\newenvironment{w}{\begin{tikzpicture}}{}",                                                # opened, never closed here
    r"\newenvironment{w}{}{\end{tikzpicture}}",                                                  # closed, never opened here
    r"\newenvironment{w}{\begin{tikzpicture}}{\end{tikzcd}}",                                    # not the same environment
    r"\renewenvironment{w}{\begin{tikzpicture}}{\end{tikzpicture}}",                             # restyles an environment, not a wrapper
    r"\newenvironment{tikzpicture}{\begin{tikzpicture}}{\end{tikzpicture}}",                     # a static name is the static table's
    r"\newcommand{\w}[1]{\begin{center}#1\end{center}}",
    r"\newcommand{\w}{\begin{tikzpicture}}",                                                      # opened only
])
def test_what_is_not(definition):
    flat = "\\documentclass{article}\n" + definition + "\n\\begin{document}x\\end{document}\n"
    envs, cmds, _a, _b = drawings.drawing_wrappers(flat)
    assert envs == [] and cmds == {}


def test_a_paper_without_wrappers_has_none(files):
    assert drawings.drawing_wrappers("\\documentclass{article}\\begin{document}\\begin{tikzpicture}\\end{tikzpicture}\\end{document}") == ([], {}, [], [])
    assert drawings.drawing_wrappers("", None) == ([], {}, [], [])


# ------------------------------------------------------------------ the spans and the rendering (compile stubbed)
def stub_compile(ok=True):
    docs: dict[str, str] = {}

    def compile_(tex, workdir, name, timeout=0, files_dir=None, pending_dir=None):
        docs[name] = tex
        if not ok:
            return None
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / f"{name}.pdf").write_bytes(b"%PDF-1.4 stub")
        (workdir / f"{name}.tex").write_text(tex, encoding="utf-8")
        return workdir / f"{name}.pdf"
    return compile_, docs


def test_a_wrapper_call_is_a_drawing_span_and_the_outermost_wins(files):
    envs, cmds, _a, _b = drawings.drawing_wrappers(FLAT, files)
    body = FLAT.split("\\begin{document}", 1)[1]
    kinds = [k for _s, _e, k in drawings._spans(body, envs, cmds)]
    assert kinds == ["plotbox", "dotpic", "myplot", "tikzpicture"]            # in text order; quote2 is no drawing
    nested = r"\begin{plotbox}{2}\node{\begin{tikzpicture}\end{tikzpicture}};\end{plotbox}"
    assert [k for _s, _e, k in drawings._spans(nested, ["plotbox"], {})] == ["plotbox"]
    assert [k for _s, _e, k in drawings._spans(r"\dotpic{a}", [], {"dotpic": 2})] == []           # one argument of two: not a call


def test_the_first_pass_renders_the_wrapper_calls_in_the_papers_own_preamble(files):
    compile_, docs = stub_compile()
    log: list[str] = []
    with mock.patch.object(drawings, "_compile", compile_):
        new, assets, recs = drawings.render_drawings(FLAT, files, log)
    assert assets == [f"jats-drawings/drawing-{n}.pdf" for n in (1, 2, 3, 4)]
    assert [r["kind"] for r in recs] == ["plotbox", "dotpic", "myplot", "tikzpicture"]
    body = new.split("\\begin{document}", 1)[1]
    assert "\\begin{plotbox}" not in body and "\\dotpic" not in body and "\\begin{myplot}" not in body
    assert body.count("\\includegraphics{jats-drawings/drawing-") == 4
    assert "\\begin{quote2}No drawing here.\\end{quote2}" in body            # a plain wrapper is text, untouched
    assert PREAMBLE_WRAPPER in new                                           # the definition stays in the flat file
    # the compile document holds the whole call and the paper's own preamble (where the wrapper is defined)
    assert "\\begin{plotbox}{2}" in docs["drawing-1"] and PREAMBLE_WRAPPER in docs["drawing-1"]
    assert "\\usepackage{myplot}" in docs["drawing-3"]


def test_a_wrapper_defined_in_the_body_is_defined_again_in_the_standalone_document(files):
    flat = FLAT.replace(PREAMBLE_WRAPPER + "\n", "").replace("\\begin{document}\n", "\\begin{document}\n" + PREAMBLE_WRAPPER + "\n")
    compile_, docs = stub_compile()
    with mock.patch.object(drawings, "_compile", compile_):
        drawings.render_drawings(flat, files, [])
    assert docs["drawing-1"].count(PREAMBLE_WRAPPER) == 1 and docs["drawing-1"].index(PREAMBLE_WRAPPER) < docs["drawing-1"].index("\\begin{document}")


def test_the_cut_down_preamble_gets_the_wrappers_definitions_back(files):
    """The first attempt takes the whole preamble (the wrapper is in it); when that does not compile the lean preamble (only
    \\usepackage / \\newcommand-style lines) must still know the wrapper."""
    docs: list[str] = []

    def compile_(tex, workdir, name, timeout=0, files_dir=None, pending_dir=None):
        docs.append(tex)
        return None                                                          # every attempt fails: both documents are seen
    with mock.patch.object(drawings, "_compile", compile_):
        drawings.render_drawings(FLAT, files, [])
    # (a wrapper's call is also tried in the varwidth class, see test_drawing_tolerance: the plain documents are compared here)
    first = [d for d in docs if "\\begin{plotbox}{2}" in d and d.startswith("\\documentclass[border=2pt]{standalone}")]
    assert len(first) == 2
    full, lean = first
    assert full.count("\\newenvironment{plotbox}") == 1 and lean.count("\\newenvironment{plotbox}") == 1
    assert "\\begin{quote2}" not in lean and "\\newenvironment{quote2}" not in lean


def test_a_wrapper_that_does_not_compile_stays_latex_as_any_drawing(files):
    compile_, _docs = stub_compile(ok=False)
    log: list[str] = []
    with mock.patch.object(drawings, "_compile", compile_):
        new, assets, recs = drawings.render_drawings(FLAT, files, log)
    assert new == FLAT and assets == []
    assert any("could not render plotbox #1; left as LaTeX" in x for x in log)


def test_the_second_pass_never_takes_the_code_read_wrappers(files):
    """static=False: the first pass's table (wrappers included) is `sources`' business, a failed one is not compiled again."""
    compile_, docs = stub_compile()
    with mock.patch.object(drawings, "_compile", compile_):
        new, assets, _r = drawings.render_drawings(FLAT, files, [], extra_envs=("other",), name_prefix="drawing-v", static=False)
    assert new == FLAT and assets == [] and docs == {}


def test_a_flat_file_without_wrappers_compiles_the_document_it_always_did(tmp_path):
    flat = ("\\documentclass{article}\n\\usepackage{tikz}\n\\newcommand{\\x}{y}\n\\begin{document}\n"
            "\\begin{tikzpicture}\\draw (0,0)--(1,1);\\end{tikzpicture}\n\\end{document}\n")
    compile_, docs = stub_compile()
    with mock.patch.object(drawings, "_compile", compile_):
        drawings.render_drawings(flat, tmp_path, [])
    assert docs["drawing-1"] == ("\\documentclass[border=2pt]{standalone}\n\\usepackage{tikz}\n\\newcommand{\\x}{y}\n"
                                 "\\usepackage{tikz}\n\\usepackage{amsmath,amssymb}\n" + drawings.PAGE_RESET + "\\begin{document}\n"
                                 "\\begin{tikzpicture}\\draw (0,0)--(1,1);\\end{tikzpicture}\n\\end{document}\n")


# ------------------------------------------------------------------ real compiles (Docker)
DOCKER = pytest.mark.skipif(not (os.environ.get("LATEX_JATS_DOCKER_TESTS") == "1" and shutil.which("docker")
                                 and shutil.which("pdftotext") and shutil.which("pdftocairo")),
                            reason="set LATEX_JATS_DOCKER_TESTS=1 (the latex-jats-tex Docker image, pdftotext, pdftocairo) to compile for real")


@DOCKER
def test_docker_the_wrapper_calls_become_real_drawings(files):
    log: list[str] = []
    new, assets, recs = drawings.render_drawings(FLAT, files, log)
    assert assets == [f"jats-drawings/drawing-{n}.pdf" for n in (1, 2, 3, 4)], log
    for rec in recs:
        assert rec["file"] and drawings.drawing_witness(files / rec["file"]) is None, rec["kind"]
    body = new.split("\\begin{document}", 1)[1]
    assert "plotbox" not in body and "\\dotpic" not in body and "myplot" not in body
    assert "\\begin{quote2}No drawing here.\\end{quote2}" in body


# ---- d1: the second pass compiles a verified drawing name for real
PID = "drawpaper2"
FLAT2 = r"""\documentclass{article}
\usepackage{tikz}
\usepackage{quantikz}
\usepackage{pgfplotsx}
\usepackage{plotlocal}
\begin{document}
Before.
\begin{quantikz}
\lstick{$q_0$} & \gate{H} & \ctrl{1} & \qw \\
\lstick{$q_1$} & \qw & \targ{} & \qw
\end{quantikz}
and a local package environment
\begin{plotlocal}
\fill (0,0) circle (1);
\end{plotlocal}
End.
\end{document}
"""
MYPLOT2_STY = (r"\ProvidesPackage{plotlocal}" "\n" r"\RequirePackage{tikz}" "\n"
               r"\newenvironment{plotlocal}{\begin{tikzpicture}[baseline]\clip (-2,-2) rectangle (2,2);}{\end{tikzpicture}}" "\n")


@pytest.fixture
def paper(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "OUTPUT_DIR", tmp_path)
    src = tmp_path / PID / "01_sources"
    (src / "files").mkdir(parents=True)
    (src / "files" / "plotlocal.sty").write_text(MYPLOT2_STY, encoding="utf-8")
    (src / "main_flat.tex").write_text(FLAT2.replace("\\usepackage{pgfplotsx}\n", ""), encoding="utf-8")
    (src / "sources.json").write_text(json.dumps({"converted_figures": {}, "drawings": [], "files": [], "assets": [], "log": [],
                                                  "paper_id": PID}), encoding="utf-8")
    from src import digest_forms
    monkeypatch.setattr(digest_forms, "register_for_paper", lambda pid: None)
    monkeypatch.setattr(DD, "rebuild_inventory", lambda pid: None)
    facts.clear()
    yield src
    facts.clear()


@DOCKER
def test_docker_the_second_pass_compiles_a_package_environment_and_a_local_package_one(paper, capsys):
    facts.set_rows([
        {"name": "quantikz", "what": "environment", "role": "drawing", "origin": "package", "package": "quantikz"},
        # the pipeline marks a name the archive defines as local (digest_facts); stubbed as a package row to prove the compile
        {"name": "plotlocal", "what": "environment", "role": "drawing", "origin": "package", "package": "plotlocal"}])
    assert DD.run(PID) == 0
    out = capsys.readouterr().out
    flat = (paper / "main_flat.tex").read_text()
    assert "\\begin{quantikz}" not in flat and "\\begin{plotlocal}" not in flat, out
    assert re.findall(r"\\includegraphics\{(jats-drawings/drawing-v\d\.pdf)\}", flat) == [
        "jats-drawings/drawing-v1.pdf", "jats-drawings/drawing-v2.pdf"]
    for n in (1, 2):
        pdf = paper / "files" / "jats-drawings" / f"drawing-v{n}.pdf"
        assert pdf.is_file() and drawings.drawing_witness(pdf) is None
        assert (paper / "files" / "jats-drawings" / f"drawing-v{n}.tex").is_file()
    meta = json.loads((paper / "sources.json").read_text())
    assert sum(1 for r in meta["drawings"] if r.get("pass") == 2) == 2
    assert "jats-drawings/drawing-v1.png" in meta["converted_figures"].values()
    assert (paper / drawings.PRE_FLAT).read_text().count("\\begin{quantikz}") == 1          # the text the facts were asked about
    assert "OK: 2 drawing(s) rendered" in out
