"""A compiled drawing is measured on its page (`drawings.page_problem`), and a paper's page-geometry style cannot
shift it off the page (`drawings.PAGE_RESET`).

The case that showed it (1406.2661v1_drawing): the paper loads `nips14submit_e.sty` (`\\oddsidemargin .5in`,
`\\topmargin -0.625in`) after `standalone` has set its own zero margins, so every drawing was shifted: cut at the right
and top, or blank, and the stage still called it rendered. Four checks:
  1. `page_problem` on hand-made PDFs: blank, ink on the edge, a whole drawing inside its border;
  2. a compile that gives a blank or cut page is not taken: the next preamble gets its try, and if none works the
     drawing stays LaTeX with the reason in the log;
  3. every document sent to TeX carries PAGE_RESET after the paper's preamble and before \\begin{document};
  4. (Docker) the real compile of a drawing under a margin-changing style is whole.
"""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import drawings  # noqa: E402

pdftoppm = pytest.mark.skipif(shutil.which("pdftoppm") is None, reason="pdftoppm not installed")


def pdf(path: Path, content: str, size=(60, 40)) -> Path:
    """A one-page PDF drawn by `content` (PDF path operators). The xref table is left out: poppler rebuilds it."""
    stream = content.encode()
    body = (b"%PDF-1.4\n1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
            b"2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
            + f"3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 {size[0]} {size[1]}]/Contents 4 0 R>>endobj\n".encode()
            + f"4 0 obj<</Length {len(stream)}>>stream\n".encode() + stream + b"\nendstream endobj\ntrailer<</Root 1 0 R/Size 5>>\n%%EOF\n")
    path.write_bytes(body)
    return path


# ------------------------------------------------------------------ 1: the measurement
@pdftoppm
def test_a_whole_drawing_inside_its_border_is_fine(tmp_path):
    assert drawings.page_problem(pdf(tmp_path / "a.pdf", "0 g 10 10 40 20 re S")) is None


@pdftoppm
def test_a_blank_page_is_refused(tmp_path):
    why = drawings.page_problem(pdf(tmp_path / "a.pdf", "q Q"))
    assert why and "blank" in why


@pdftoppm
@pytest.mark.parametrize("rect,edge", [("0 0 30 20 re f", "left"), ("30 20 30 20 re f", "right"),
                                       ("20 10 20 20 re f", None)])
def test_ink_on_one_edge_with_blank_space_opposite_means_the_page_cut_the_drawing(tmp_path, rect, edge):
    why = drawings.page_problem(pdf(tmp_path / "a.pdf", "0 g " + rect))
    if edge is None:
        assert why is None
    else:
        assert why and "cut off" in why and edge in why


@pdftoppm
def test_a_tip_or_a_thick_line_that_reaches_an_edge_with_a_thin_margin_opposite_is_not_a_cut(tmp_path):
    # the arrow head of an x axis reaches the bottom edge by itself; the top margin is still the thin 2 pt border
    assert drawings.page_problem(pdf(tmp_path / "a.pdf", "0 g 5 0 50 38 re f")) is None


@pdftoppm
def test_a_line_drawn_into_the_top_right_corner_names_both_edges(tmp_path):
    why = drawings.page_problem(pdf(tmp_path / "a.pdf", "0 g 3 w 20 10 m 60 40 l S"))
    assert why and "top" in why and "right" in why


def test_without_the_tool_or_with_an_unreadable_page_there_is_no_verdict(tmp_path):
    f = tmp_path / "a.pdf"
    f.write_bytes(b"%PDF-1.4 stub")
    assert drawings.page_problem(f) is None
    with mock.patch.object(drawings.shutil, "which", return_value=None):
        assert drawings.page_problem(f) is None


# ------------------------------------------------------------------ 2 and 3: render_drawings
FLAT = ("\\documentclass{article}\n\\usepackage{tikz}\n\\usepackage{nips14submit_e}\n\\begin{document}\n"
        "\\begin{tikzpicture}\\draw (0,0)--(1,1);\\end{tikzpicture}\n\\end{document}\n")


def recording_compile():
    docs: list[str] = []

    def compile_(tex, workdir, name, timeout=0, files_dir=None, pending_dir=None):
        docs.append(tex)
        workdir.mkdir(parents=True, exist_ok=True)
        (workdir / f"{name}.pdf").write_bytes(b"%PDF-1.4 stub")
        (workdir / f"{name}.tex").write_text(tex, encoding="utf-8")
        return workdir / f"{name}.pdf"
    return compile_, docs


@pytest.fixture
def files(tmp_path):
    d = tmp_path / "files"
    d.mkdir()
    return d


def test_every_document_resets_the_page_after_the_papers_preamble(files):
    compile_, docs = recording_compile()
    with mock.patch.object(drawings, "_compile", compile_):
        drawings.render_drawings(FLAT, files, [])
    doc = docs[0]
    assert drawings.PAGE_RESET in doc
    assert doc.index("nips14submit_e") < doc.index(drawings.PAGE_RESET) < doc.index("\\begin{document}")


def test_a_cut_page_is_not_taken_the_next_preamble_gets_its_try(files):
    compile_, docs = recording_compile()
    verdicts = iter(["drawing touches the page edge (right): cut off", None])
    log: list[str] = []
    with mock.patch.object(drawings, "_compile", compile_), \
            mock.patch.object(drawings, "page_problem", lambda _pdf: next(verdicts)):
        _new, assets, _recs = drawings.render_drawings(FLAT, files, log)
    assert len(docs) == 2 and assets == ["jats-drawings/drawing-1.pdf"]       # the full preamble, then the lean one
    assert (files / "jats-drawings" / "drawing-1.pdf").is_file()


def test_when_no_preamble_gives_a_whole_page_the_drawing_stays_latex_and_the_log_says_why(files):
    compile_, docs = recording_compile()
    log: list[str] = []
    with mock.patch.object(drawings, "_compile", compile_), \
            mock.patch.object(drawings, "page_problem", lambda _pdf: "blank (no ink on the page)"):
        new, assets, recs = drawings.render_drawings(FLAT, files, log)
    assert assets == [] and recs[0]["file"] is None
    assert "\\begin{tikzpicture}" in new and "includegraphics" not in new
    assert any("could not render tikzpicture #1" in line and "blank (no ink on the page)" in line for line in log)
    assert not (files / "jats-drawings" / "drawing-1.pdf").exists()
    assert not (files / "jats-drawings" / "drawing-1.tex").exists()


# ------------------------------------------------------------------ 4: the real compile
MARGIN_STY = ("\\NeedsTeXFormat{LaTeX2e}\\ProvidesPackage{marginstyle}\n"
              "\\oddsidemargin .5in \\evensidemargin .5in \\topmargin -0.625in \\textwidth 5.5in \\textheight 9in\n")


def test_a_drawing_under_a_margin_changing_style_is_whole_in_the_real_compile(files):
    if os.environ.get("LATEX_JATS_DOCKER_TESTS") != "1":
        pytest.skip("set LATEX_JATS_DOCKER_TESTS=1 (the latex-jats-tex Docker image and pdftoppm) to compile for real")
    from src.tex_docker import daemon_available
    if not daemon_available() or shutil.which("pdftoppm") is None:
        pytest.skip("docker daemon or pdftoppm missing")
    (files / "marginstyle.sty").write_text(MARGIN_STY, encoding="utf-8")
    flat = ("\\documentclass{article}\n\\usepackage{tikz}\n\\usepackage{marginstyle}\n\\begin{document}\n"
            "\\begin{tikzpicture}\\draw[->] (0,0)--(3,0);\\draw[->] (0,0)--(0,2);\\draw (0,0) .. controls (1,1) and (2,0) .. (3,1);"
            "\\end{tikzpicture}\n\\end{document}\n")
    log: list[str] = []
    _new, assets, _recs = drawings.render_drawings(flat, files, log)
    assert assets == ["jats-drawings/drawing-1.pdf"], log
    assert drawings.page_problem(files / "jats-drawings" / "drawing-1.pdf") is None
    # without the reset the same style shifts the picture off its page: the measurement sees it
    shifted = files / "jats-drawings" / "shifted.pdf"
    with mock.patch.object(drawings, "PAGE_RESET", ""), mock.patch.object(drawings, "page_problem", lambda _p: None):
        drawings.render_drawings(flat, files, [], name_prefix="shifted-")
    shifted = files / "jats-drawings" / "shifted-1.pdf"
    assert shifted.is_file() and drawings.page_problem(shifted) is not None
