r"""A local environment / command that wraps NON-static drawing code (REVIEW_2026-12-14, item e5).

`\newenvironment{pgfwrap}{\begin{pgfpicture}..}{..\end{pgfpicture}}` has no static drawing environment in its begin / end code
(`drawings.drawing_wrappers` reads tikzpicture, circuitikz, tikzcd only), and a name the archive defines is not a package name,
so neither drawing pass read it: the drawing stayed LaTeX. Owner decision 2026-12-24: the model's verified `drawing` row for such
a LOCAL name may be used, but code accepts it ONLY when (1) the call compiles (the standalone compile of the first pass, in the
paper's own preamble, the wrapper's definition written again in the cut-down one) and (2) `drawing_witness` agrees (it draws
something, its text is short). Either fails: the call stays LaTeX exactly as before. A verified row only ADDS.

Offline tests stub the compile (the PDFs the real witness reads are made by Ghostscript); the Docker tests
(LATEX_JATS_DOCKER_TESTS=1, the latex-jats-tex image, pdftotext, pdftocairo) compile for real with a tiny pgfpicture wrapper."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import digest_drawings as DD  # noqa: E402
from src import common, drawings, facts  # noqa: E402

PID = "localdraw"
PGFWRAP = (r"\newenvironment{pgfwrap}{\begin{pgfpicture}\pgfsetlinewidth{1pt}}{\pgfusepath{stroke}\end{pgfpicture}}")
PGFDOT = r"\newcommand{\pgfdot}[1]{\begin{pgfpicture}\pgfpathcircle{\pgfpoint{0cm}{0cm}}{#1}\pgfusepath{fill}\end{pgfpicture}}"
NOTE = r"\newenvironment{note}{\begin{quote}\itshape}{\end{quote}}"
FLAT = r"""\documentclass{article}
\usepackage{tikz}
""" + PGFWRAP + "\n" + PGFDOT + "\n" + NOTE + r"""
\newenvironment{plotbox}[1]{\begin{tikzpicture}[scale=#1]}{\end{tikzpicture}}
\begin{document}
Before.
\begin{pgfwrap}
\pgfpathmoveto{\pgfpoint{0cm}{0cm}}\pgfpathlineto{\pgfpoint{2cm}{1cm}}
\end{pgfwrap}
A dot \pgfdot{2pt} and another \pgfdot{3pt}.
\begin{note}Some words that are only text.\end{note}
\begin{plotbox}{2}\draw (0,0) -- (1,1);\end{plotbox}
End.
\end{document}
"""


def row(name, what="environment", role="drawing", origin="local", **kw):
    return {"name": name, "what": what, "role": role, "origin": origin, "package": "" if origin == "local" else "pkg", **kw}


@pytest.fixture(autouse=True)
def _clean_registry():
    facts.clear()
    yield
    facts.clear()


# ---------------------------------------------------------------- the rows
def test_local_drawing_rows_are_their_own_list_and_the_package_list_is_unchanged():
    facts.set_rows([row("pgfwrap"), row("pgfdot", what="command"), row("pkgenv", origin="package"), row("tikzpicture"),
                    row("figure"), row("chemfig", what="command"), row("note", role="text")])
    assert facts.local_drawing_candidates() == {"environment": ("pgfwrap",), "command": ("pgfdot",)}
    assert facts.drawing_candidates() == {"environment": ("pkgenv",), "command": ()}          # as it always was


def test_candidates_offer_a_local_name_after_the_package_ones_and_skip_what_the_first_pass_read():
    facts.set_rows([row("pkgenv", origin="package"), row("pgfwrap"), row("plotbox"), row("pgfdot", what="command"),
                    row("pkgcmd", what="command", origin="package")])
    body = FLAT.split("\\begin{document}")[1] + "\\begin{pkgenv}\\end{pkgenv} \\pkgcmd{x}"
    envs, cmds, notes = DD.candidates_in(body, skip={"plotbox"})
    assert envs == ["pkgenv", "pgfwrap"] and cmds == {"pkgcmd": 1, "pgfdot": 1} and notes == []
    envs, cmds, _n = DD.candidates_in(body)
    assert envs == ["pkgenv", "pgfwrap", "plotbox"]
    # without a local row the answer is exactly what it was
    facts.set_rows([row("pkgenv", origin="package"), row("pkgcmd", what="command", origin="package")])
    assert DD.candidates_in(body) == (["pkgenv"], {"pkgcmd": 1}, [])


# ---------------------------------------------------------------- the definitions the standalone document needs
def test_the_definitions_of_the_named_local_names_are_read_in_text_order():
    pre, body = drawings.local_definitions(FLAT, ["pgfwrap"], ["pgfdot"])
    assert pre == [PGFWRAP, PGFDOT] and body == []
    assert drawings.local_definitions(FLAT, [], []) == ([], [])
    assert drawings.local_definitions(FLAT, ["note"], []) == ([NOTE], [])                      # only the names asked for


def test_a_definition_in_the_body_xparse_and_a_renewed_one():
    late = r"\newenvironment{late}{\begin{pgfpicture}}{\end{pgfpicture}}"
    xenv = r"\NewDocumentEnvironment{xp}{O{1}}{\begin{pgfpicture}}{\end{pgfpicture}}"
    xcmd = r"\NewDocumentCommand{\xdot}{m}{\begin{pgfpicture}#1\end{pgfpicture}}"
    flat = FLAT.replace("\\begin{document}\n", xenv + "\n" + xcmd + "\n\\begin{document}\n" + late + "\n")
    pre, body = drawings.local_definitions(flat, ["late", "xp"], ["xdot"])
    assert body == [late] and pre == [xenv, xcmd]
    renewed = FLAT.replace(PGFWRAP, PGFWRAP.replace("\\newenvironment", "\\renewenvironment"))
    assert drawings.local_definitions(renewed, ["pgfwrap"], []) == ([], [])                  # a restyle of something else


def test_the_cut_down_preamble_gets_the_local_definition_back_and_the_plain_one_is_unchanged():
    docs: list[str] = []

    def compile_(tex, workdir, name, timeout=0, files_dir=None, pending_dir=None):
        docs.append(tex)
        return None
    import tempfile
    define = drawings.local_definitions(FLAT, ["pgfwrap"], ["pgfdot"])
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(drawings, "_compile", compile_):
        drawings.render_drawings(FLAT, Path(tmp), [], extra_envs=("pgfwrap",), name_prefix="drawing-v", static=False,
                                 define=define)
    plain = [d for d in docs if d.startswith("\\documentclass[border=2pt]{standalone}")]
    assert len(plain) == 2                                    # the full preamble, then the lean one (each also tried in varwidth)
    full, lean = plain
    assert full.count("\\newenvironment{pgfwrap}") == 1 and lean.count("\\newenvironment{pgfwrap}") == 1
    assert "\\begin{note}" not in lean and "\\newenvironment{note}" not in lean              # only the verified name comes back
    assert lean.index("\\newenvironment{pgfwrap}") < lean.index("\\begin{document}")
    # no definitions: the document is what it always was
    docs.clear()
    with tempfile.TemporaryDirectory() as tmp, mock.patch.object(drawings, "_compile", compile_):
        drawings.render_drawings(FLAT, Path(tmp), [], extra_envs=("pgfwrap",), name_prefix="drawing-v", static=False)
    assert "\\newenvironment{pgfwrap}" in docs[0] and "\\newenvironment{pgfwrap}" not in docs[2]   # docs: full plain, full varwidth, lean plain, lean varwidth


# ---------------------------------------------------------------- the sub-step
gs = pytest.mark.skipif(not (shutil.which("gs") and shutil.which("pdftotext") and shutil.which("pdftocairo")),
                        reason="gs / poppler not installed")


def make_pdf(path: Path, ps: str) -> Path:
    src = path.with_suffix(".ps")
    src.write_text("%!PS\n" + ps + "\nshowpage\n", encoding="utf-8")
    subprocess.run(["gs", "-q", "-dBATCH", "-dNOPAUSE", "-sDEVICE=pdfwrite", f"-sOutputFile={path}", str(src)], check=True)
    return path


DRAWS = "newpath 10 10 moveto 100 100 lineto stroke /Helvetica findfont 12 scalefont setfont 20 20 moveto (x axis) show"
PROSE = "/Helvetica findfont 8 scalefont setfont " + " ".join(f"10 {700 - 9 * i} moveto ({'word ' * 12}) show" for i in range(12))
TEXT_ONLY = "/Helvetica findfont 12 scalefont setfont 20 20 moveto (just a short note) show"


@pytest.fixture
def paper(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "OUTPUT_DIR", tmp_path)
    src = tmp_path / PID / "01_sources"
    (src / "files").mkdir(parents=True)
    (src / "main_flat.tex").write_text(FLAT, encoding="utf-8")
    (src / "sources.json").write_text(json.dumps({"converted_figures": {}, "drawings": [], "files": [], "assets": [], "log": [],
                                                  "paper_id": PID}), encoding="utf-8")
    from src import digest_forms
    monkeypatch.setattr(digest_forms, "register_for_paper", lambda pid: None)
    monkeypatch.setattr(DD, "rebuild_inventory", lambda pid: calls.append("inventory"))
    calls.clear()
    yield src, tmp_path


calls: list[str] = []


def stub(tmp_path, kinds):
    """A compile stub: kinds {name: ps program | None (does not compile)}; every document is recorded."""
    docs: dict[str, str] = {}

    def compile_(tex, workdir, name, timeout=0, files_dir=None, pending_dir=None):
        docs[name] = tex
        ps = kinds.get(name, None)
        if ps is None:
            return None
        workdir.mkdir(parents=True, exist_ok=True)
        pdf = make_pdf(workdir / f"{name}.pdf", ps)
        (workdir / f"{name}.tex").write_text(tex, encoding="utf-8")
        return pdf
    return compile_, docs


def run_pass(tmp_path, kinds, force=False):
    compile_, docs = stub(tmp_path, kinds)
    with mock.patch.object(drawings, "_compile", compile_), mock.patch("sources.convert_figures", lambda f, a, log: {}):
        rc = DD.run(PID, force)
    return rc, docs


@gs
def test_a_local_row_whose_call_compiles_and_draws_is_rendered(paper, capsys):
    src, tmp = paper
    facts.set_rows([row("pgfwrap"), row("pgfdot", what="command")])
    rc, docs = run_pass(tmp, {"drawing-v1": DRAWS, "drawing-v2": DRAWS, "drawing-v3": DRAWS})
    assert rc == 0
    flat = (src / "main_flat.tex").read_text()
    body = flat.split("\\begin{document}", 1)[1]
    assert "\\begin{pgfwrap}" not in body and "\\pgfdot" not in body
    assert body.count("\\includegraphics{jats-drawings/drawing-v") == 3
    assert "\\begin{note}Some words that are only text.\\end{note}" in body and "\\begin{plotbox}" in body   # not named: untouched
    assert PGFWRAP in flat                                                                    # the definition stays in the flat file
    assert (src / drawings.PRE_FLAT).read_text() == FLAT
    assert "\\begin{pgfwrap}" in docs["drawing-v1"] and PGFWRAP in docs["drawing-v1"]
    meta = json.loads((src / "sources.json").read_text())
    assert [r["kind"] for r in meta["drawings"]] == ["pgfwrap", "pgfdot", "pgfdot"] and all(r["pass"] == 2 for r in meta["drawings"])
    assert "OK: 3 drawing(s) rendered" in capsys.readouterr().out and calls == ["inventory"]


@gs
def test_a_compile_that_fails_drops_the_row_and_the_call_stays_latex(paper, capsys):
    src, tmp = paper
    facts.set_rows([row("pgfwrap"), row("pgfdot", what="command")])
    rc, _docs = run_pass(tmp, {})
    out = capsys.readouterr().out
    assert rc == 0 and (src / "main_flat.tex").read_text() == FLAT and not (src / drawings.PRE_FLAT).exists() and calls == []
    assert "could not render pgfwrap #1; left as LaTeX" in out and "no drawing of the model's verified names could be used" in out
    assert not list((src / "files" / "jats-drawings").glob("drawing-v*.pdf"))


@gs
def test_a_witness_mismatch_drops_the_row(paper, capsys):
    src, tmp = paper
    facts.set_rows([row("pgfwrap")])
    rc, _docs = run_pass(tmp, {"drawing-v1": PROSE})                     # compiles, but the page is a block of prose
    out = capsys.readouterr().out
    assert rc == 0 and (src / "main_flat.tex").read_text() == FLAT and not (src / drawings.PRE_FLAT).exists()
    assert "pgfwrap #1 not used as a drawing (its compiled page holds" in out
    assert not list((src / "files" / "jats-drawings").glob("*.pdf")) and calls == []


@gs
def test_a_row_naming_something_that_is_not_a_drawing_is_dropped(paper, capsys):
    """The model calls the text environment `note` a drawing; it compiles, but its page draws nothing."""
    src, tmp = paper
    facts.set_rows([row("note")])
    rc, docs = run_pass(tmp, {"drawing-v1": TEXT_ONLY})
    out = capsys.readouterr().out
    assert rc == 0 and "\\begin{note}" in docs["drawing-v1"]
    assert "note #1 not used as a drawing (its compiled page draws no line, shape or image)" in out
    assert (src / "main_flat.tex").read_text() == FLAT and calls == []


@gs
def test_one_call_may_fail_while_the_others_are_used(paper):
    src, tmp = paper
    facts.set_rows([row("pgfwrap"), row("pgfdot", what="command")])
    rc, _docs = run_pass(tmp, {"drawing-v1": DRAWS, "drawing-v3": DRAWS})        # the first \pgfdot does not compile
    flat = (src / "main_flat.tex").read_text()
    assert rc == 0 and "\\begin{pgfwrap}" not in flat and flat.count("\\pgfdot{2pt}") == 1 and "\\pgfdot{3pt}" not in flat


def test_a_name_the_first_pass_reads_by_code_is_never_compiled_again(paper):
    """A wrapper around tikz the first pass tried (and failed) stays LaTeX; a local row for it is not a second try."""
    src, tmp = paper
    facts.set_rows([row("plotbox")])
    with mock.patch.object(drawings, "_compile", side_effect=AssertionError("compiled again")):
        assert DD.run(PID) == 0
    assert (src / "main_flat.tex").read_text() == FLAT


def test_a_local_row_for_a_name_the_body_never_calls_needs_no_compile(paper):
    src, tmp = paper
    facts.set_rows([row("neverused"), row("nevercalled", what="command")])
    with mock.patch.object(drawings, "_compile", side_effect=AssertionError("must not compile")):
        assert DD.run(PID) == 0
    assert (src / "main_flat.tex").read_text() == FLAT


def test_no_local_row_means_the_pass_is_what_it_was(paper, capsys):
    src, tmp = paper
    facts.set_rows([row("figure", role="float"), row("pkgenv", origin="package")])
    with mock.patch.object(drawings, "_compile", side_effect=AssertionError("must not compile")), \
            mock.patch.object(drawings, "drawing_wrappers", side_effect=AssertionError("wrappers read without a local row")):
        assert DD.run(PID) == 0
    assert "nothing to render" in capsys.readouterr().out and (src / "main_flat.tex").read_text() == FLAT


def test_the_stored_signature_of_a_paper_without_local_rows_is_unchanged(paper):
    """sig = sha([sha(base), envs, sorted(cmds)]): the package rows alone give the same envs / cmds as before."""
    facts.set_rows([row("pkgenv", origin="package")])
    body = FLAT.split("\\begin{document}")[1] + "\\begin{pkgenv}\\end{pkgenv}"
    assert DD.candidates_in(body)[:2] == (["pkgenv"], {})


# ---------------------------------------------------------------- real compiles (Docker)
DOCKER = pytest.mark.skipif(not (os.environ.get("LATEX_JATS_DOCKER_TESTS") == "1" and shutil.which("docker")
                                 and shutil.which("pdftotext") and shutil.which("pdftocairo")),
                            reason="set LATEX_JATS_DOCKER_TESTS=1 (the latex-jats-tex Docker image, pdftotext, pdftocairo) to compile for real")

PROSE_ENV = r"\newenvironment{lorem}{\begin{quote}}{\end{quote}}"
BROKEN_ENV = r"\newenvironment{broken}{\begin{pgfpicture}\nosuchcommandatall}{\end{pgfpicture}}"
WORDS = " ".join(f"word{i}" for i in range(120))
LEAN_ONLY = r"""\documentclass{article}
\usepackage{tikz}
\undefinedpreambleline
""" + PGFWRAP + r"""
\begin{document}
Before.
\begin{pgfwrap}
\pgfpathmoveto{\pgfpoint{0cm}{0cm}}\pgfpathlineto{\pgfpoint{2cm}{1cm}}
\end{pgfwrap}
End.
\end{document}
"""
MIXED = r"""\documentclass{article}
\usepackage{tikz}
""" + PGFWRAP + "\n" + PGFDOT + "\n" + NOTE + "\n" + PROSE_ENV + "\n" + BROKEN_ENV + r"""
\begin{document}
Before.
\begin{pgfwrap}
\pgfpathmoveto{\pgfpoint{0cm}{0cm}}\pgfpathlineto{\pgfpoint{2cm}{1cm}}
\end{pgfwrap}
A dot \pgfdot{2pt} here.
\begin{note}Some words that are only text.\end{note}
\begin{lorem}""" + WORDS + r"""\end{lorem}
\begin{broken}\pgfpathmoveto{\pgfpoint{0cm}{0cm}}\end{broken}
End.
\end{document}
"""


def real_paper(tmp_path, monkeypatch, flat):
    monkeypatch.setattr(common, "OUTPUT_DIR", tmp_path)
    src = tmp_path / PID / "01_sources"
    (src / "files").mkdir(parents=True)
    (src / "main_flat.tex").write_text(flat, encoding="utf-8")
    (src / "sources.json").write_text(json.dumps({"converted_figures": {}, "drawings": [], "files": [], "assets": [], "log": [],
                                                  "paper_id": PID}), encoding="utf-8")
    from src import digest_forms
    monkeypatch.setattr(digest_forms, "register_for_paper", lambda pid: None)
    monkeypatch.setattr(DD, "rebuild_inventory", lambda pid: None)
    return src


@DOCKER
def test_docker_a_pgfpicture_wrapper_is_rendered_from_the_cut_down_preamble_when_the_papers_own_does_not_compile(
        tmp_path, monkeypatch, capsys):
    """`\\undefinedpreambleline`: the paper's preamble does not compile; the cut-down one, with the wrapper's definition written
    again, does."""
    src = real_paper(tmp_path, monkeypatch, LEAN_ONLY)
    facts.set_rows([row("pgfwrap")])
    assert DD.run(PID) == 0
    out = capsys.readouterr().out
    body = (src / "main_flat.tex").read_text().split("\\begin{document}", 1)[1]
    assert "\\begin{pgfwrap}" not in body and body.count("\\includegraphics{jats-drawings/drawing-v1.pdf}") == 1, out
    pdf = src / "files" / "jats-drawings" / "drawing-v1.pdf"
    assert drawings.drawing_witness(pdf) is None and (src / "files" / "jats-drawings" / "drawing-v1.tex").is_file()
    assert "OK: 1 drawing(s) rendered" in out


@DOCKER
def test_docker_the_environment_and_the_command_are_drawings_and_the_negatives_stay_latex(tmp_path, monkeypatch, capsys):
    """pgfwrap and \\pgfdot wrap `pgfpicture` (not a static drawing): rendered. `note` is text (witness: draws nothing), `lorem` a
    block of prose (witness: too many words), `broken` does not compile: those three stay LaTeX."""
    src = real_paper(tmp_path, monkeypatch, MIXED)
    facts.set_rows([row("pgfwrap"), row("pgfdot", what="command"), row("note"), row("lorem"), row("broken")])
    assert DD.run(PID) == 0
    out = capsys.readouterr().out
    body = (src / "main_flat.tex").read_text().split("\\begin{document}", 1)[1]
    assert "\\begin{pgfwrap}" not in body and "\\pgfdot" not in body, out
    assert body.count("\\includegraphics{jats-drawings/drawing-v") == 2
    assert "\\begin{note}Some words that are only text.\\end{note}" in body
    assert "\\begin{lorem}" in body and "\\begin{broken}" in body and WORDS in body          # nothing of the negatives left
    assert re.search(r"note #\d+ not used as a drawing \(its compiled page draws no line", out)
    assert re.search(r"lorem #\d+ not used as a drawing \(its compiled page holds", out)
    assert re.search(r"could not render broken #\d+; left as LaTeX", out)
    pdfs = sorted((src / "files" / "jats-drawings").glob("drawing-v*.pdf"))
    assert len(pdfs) == 2 and all(drawings.drawing_witness(p) is None for p in pdfs)
    meta = json.loads((src / "sources.json").read_text())
    assert [r["kind"] for r in meta["drawings"] if r["file"]] == ["pgfwrap", "pgfdot"]
    assert "OK: 2 drawing(s) rendered" in out


@DOCKER
def test_docker_no_usable_row_leaves_the_flat_file_byte_identical(tmp_path, monkeypatch):
    src = real_paper(tmp_path, monkeypatch, MIXED)
    facts.set_rows([row("note"), row("lorem"), row("broken")])
    assert DD.run(PID) == 0
    assert (src / "main_flat.tex").read_text() == MIXED and not (src / drawings.PRE_FLAT).exists()
    assert not list((src / "files" / "jats-drawings").glob("*.pdf"))


# ---------------------------------------------------------------- the facts prompt names this case (REVIEW e5 follow-up)
def test_the_facts_prompt_says_a_local_drawing_wrapper_is_drawing_with_origin_local():
    prompt = (Path(__file__).resolve().parents[2] / "prompts" / "latex_digest" / "facts" / "core.md").read_text(encoding="utf-8")
    assert "only wraps drawing code (pgfpicture, pspicture, \\tikz, a tikzpicture) is `drawing` with origin `local`" in prompt
    assert "one that wraps text is not" in prompt


def test_the_verifier_accepts_the_local_drawing_row_and_the_e5_consumer_picks_it_up():
    import digest_facts as DF
    infos = {("environment", "pgfwrap"): DF.NameInfo("pgfwrap", "environment", n_calls=1),
             ("command", "pgfdot"): DF.NameInfo("pgfdot", "command", n_calls=1),
             ("environment", "note"): DF.NameInfo("note", "environment", n_calls=1)}
    paper = DF.Paper(names=infos, bib_keys=set(), labels=set(), load_names={}, local_cmds={"pgfdot"},
                     local_envs={"pgfwrap", "note"}, files=set())
    rows = [DF.RoleRow(name="pgfwrap", what="environment", role="drawing", origin="local"),
            DF.RoleRow(name="pgfdot", what="command", role="drawing", origin="local"),
            DF.RoleRow(name="note", what="environment", role="text", origin="local")]
    asked = [("environment", "pgfwrap"), ("command", "pgfdot"), ("environment", "note")]
    assert DF.problems_of(rows, asked, paper) == []
    good, dropped = DF.accepted_rows(rows, asked, paper)
    assert dropped == [] and {r["name"]: r["role"] for r in good} == {"pgfwrap": "drawing", "pgfdot": "drawing", "note": "text"}
    facts.set_rows(good)
    assert facts.local_drawing_candidates() == {"environment": ("pgfwrap",), "command": ("pgfdot",)}   # `note` wraps text: not offered
    # a row that calls the local name a package's is corrected to local by the verifier (the archive's own text decides)
    wrong = DF.RoleRow(name="pgfwrap", what="environment", role="drawing", origin="package", package="tikz")
    good, _d = DF.accepted_rows([wrong], [("environment", "pgfwrap")], paper)
    assert good[0]["origin"] == "local"
