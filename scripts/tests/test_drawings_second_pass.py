r"""Second drawings pass (scripts/digest_drawings.py): a verified `drawing` name the static table lacks is compiled like a
tikzpicture (DIGEST_V5_DESIGN.md, "Second drawings pass").

`sources` renders tikzpicture / circuitikz / tikzcd / chemfig before the digest exists. A package or class environment /
command (`\begin{myplot}`) is named by the facts stage, so the pass runs right after it: same compile
(src/drawings.py), same failure path (a drawing that does not compile stays LaTeX, one log line), and code's witness on the
result (it draws something, its own text is short): a model row alone never turns words into an image.
All offline: the compile is a stub (Docker is never used), the PDFs the witness reads are made by Ghostscript."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import digest_drawings as DD  # noqa: E402
from src import common, drawings, facts  # noqa: E402
from src.tex_docker import DockerRequired  # noqa: E402

PID = "drawpaper"
FLAT = r"""\documentclass{article}
\usepackage{myplots}
\begin{document}
Before.
\begin{figure}
\begin{myplot}[width=3cm]
data 1 2 3
\end{myplot}
\caption{A plot.}
\end{figure}
\begin{tikzpicture}\draw (0,0) -- (1,1);\end{tikzpicture}
Then \drawgraph{a}{b} and \drawgraph[x]{c}{d} and the end.
\end{document}
"""


def row(name, what="environment", role="drawing", origin="package", **kw):
    return {"name": name, "what": what, "role": role, "origin": origin, "package": "" if origin == "local" else "myplots", **kw}


# ---------------------------------------------------------------- finding the calls
def test_the_default_spans_are_what_sources_always_found():
    body = FLAT.split("\\begin{document}")[1]
    assert [k for _s, _e, k in drawings._spans(body)] == ["tikzpicture"]
    assert drawings._env_re() is drawings.ENV_RE and drawings._env_re(()) is drawings.ENV_RE
    assert drawings.ENV_RE.pattern == r"\\begin\s*\{(tikzpicture|circuitikz|tikzcd)\}"   # the pattern of the first pass


def test_an_added_environment_and_command_are_found_as_drawings():
    body = FLAT.split("\\begin{document}")[1]
    spans = drawings._spans(body, ("myplot",), {"drawgraph": 2})
    kinds = [k for _s, _e, k in spans]
    assert kinds == ["myplot", "tikzpicture", "drawgraph", "drawgraph"]
    texts = [body[s:e] for s, e, _k in spans]
    assert texts[0].startswith("\\begin{myplot}[width=3cm]") and texts[0].endswith("\\end{myplot}")
    assert texts[2] == "\\drawgraph{a}{b}" and texts[3] == "\\drawgraph[x]{c}{d}"      # the optional group belongs to the call


def test_the_second_pass_leaves_the_static_table_to_sources():
    body = FLAT.split("\\begin{document}")[1] + "\\chemfig{A-B}"
    assert [k for _s, _e, k in drawings._spans(body, ("myplot",), None, static=False)] == ["myplot"]
    assert drawings._spans(body, (), None, static=False) == []
    assert [k for _s, _e, k in drawings._spans(body, (), None)] == ["tikzpicture", "chemfig"]


def test_a_command_call_with_too_few_arguments_is_not_a_span():
    assert drawings._spans("\\drawgraph{only one}", (), {"drawgraph": 2}) == []


def test_a_command_is_used_only_when_every_call_has_the_same_argument_count():
    body = FLAT.split("\\begin{document}")[1]
    assert DD.command_arities(body, ["drawgraph"]) == ({"drawgraph": 2}, [])
    cmds, notes = DD.command_arities("\\pic{a}{b} \\pic{c}", ["pic", "gone"])
    assert cmds == {} and len(notes) == 1 and "\\pic model=drawing not used" in notes[0]     # `gone` has no call: no note
    assert DD.command_arities("\\pic and \\pic", ["pic"])[0] == {}                           # no braced argument: where would it end?


# ---------------------------------------------------------------- the rows
def test_only_package_names_the_static_table_lacks_are_candidates():
    facts.set_rows([row("myplot"), row("tikzpicture"), row("localdraw", origin="local"), row("figure"),
                    row("drawgraph", what="command"), row("chemfig", what="command"), row("labelled", role="text")])
    try:
        assert facts.drawing_candidates() == {"environment": ("myplot",), "command": ("drawgraph",)}
    finally:
        facts.clear()


# ---------------------------------------------------------------- compile and the failure path
def fake_compile(ok_names, pdf_bytes=b"%PDF-1.4 stub"):
    def compile_(tex, workdir, name, timeout=0, files_dir=None, pending_dir=None):
        if name in ok_names:
            workdir.mkdir(parents=True, exist_ok=True)
            (workdir / f"{name}.pdf").write_bytes(pdf_bytes)
            (workdir / f"{name}.tex").write_text(tex, encoding="utf-8")
            return workdir / f"{name}.pdf"
        return None
    return compile_


def test_a_drawing_that_compiles_is_replaced_and_one_that_does_not_stays_latex(tmp_path):
    files = tmp_path / "files"
    files.mkdir()
    log: list[str] = []
    with mock.patch.object(drawings, "_compile", fake_compile({"drawing-v1", "drawing-v2"})):
        new, assets, recs = drawings.render_drawings(FLAT, files, log, extra_envs=("myplot",), extra_cmds={"drawgraph": 2},
                                                     name_prefix="drawing-v", static=False)
    assert assets == ["jats-drawings/drawing-v1.pdf", "jats-drawings/drawing-v2.pdf"]
    assert "\\includegraphics{jats-drawings/drawing-v1.pdf}" in new and "\\includegraphics{jats-drawings/drawing-v2.pdf}" in new
    assert "\\begin{myplot}" not in new and "\\drawgraph{a}{b}" not in new
    assert "\\drawgraph[x]{c}{d}" in new and "\\begin{tikzpicture}" in new            # #3 failed; the tikzpicture is `sources`'
    assert any("could not render drawgraph #3; left as LaTeX" in x for x in log)
    assert [r["file"] for r in recs] == ["jats-drawings/drawing-v1.pdf", "jats-drawings/drawing-v2.pdf", None]


def test_the_witness_can_refuse_a_compiled_drawing(tmp_path):
    files = tmp_path / "files"
    files.mkdir()
    log: list[str] = []
    with mock.patch.object(drawings, "_compile", fake_compile({"drawing-v1"})):
        new, assets, _recs = drawings.render_drawings(FLAT, files, log, extra_envs=("myplot",), name_prefix="drawing-v",
                                                      static=False, check=lambda pdf: "its compiled page draws no line, shape or image")
    assert assets == [] and "\\begin{myplot}" in new
    assert sum("myplot #1 not used as a drawing" in x for x in log) == 1 and not any("could not render myplot" in x for x in log)
    assert not (files / "jats-drawings" / "drawing-v1.pdf").exists()                   # the refused file is not left behind


def test_the_first_pass_is_unchanged_without_extras(tmp_path):
    files = tmp_path / "files"
    files.mkdir()
    log: list[str] = []
    with mock.patch.object(drawings, "_compile", fake_compile({"drawing-1"})):
        new, assets, _ = drawings.render_drawings(FLAT, files, log)
    assert assets == ["jats-drawings/drawing-1.pdf"] and "\\begin{myplot}" in new and "\\drawgraph{a}{b}" in new


# ---------------------------------------------------------------- code's witness on the compiled page
gs = pytest.mark.skipif(not (shutil.which("gs") and shutil.which("pdftotext") and shutil.which("pdftocairo")),
                        reason="gs / poppler not installed")


def make_pdf(path: Path, ps: str) -> Path:
    src = path.with_suffix(".ps")
    src.write_text("%!PS\n" + ps + "\nshowpage\n", encoding="utf-8")
    subprocess.run(["gs", "-q", "-dBATCH", "-dNOPAUSE", "-sDEVICE=pdfwrite", f"-sOutputFile={path}", str(src)], check=True)
    return path


@gs
def test_the_witness_accepts_a_page_that_draws_and_refuses_prose_and_blank_pages(tmp_path):
    line = make_pdf(tmp_path / "line.pdf", "newpath 10 10 moveto 100 100 lineto stroke /Helvetica findfont 12 scalefont setfont 20 20 moveto (x axis) show")
    assert drawings.drawing_witness(line) is None
    prose = make_pdf(tmp_path / "prose.pdf", "/Helvetica findfont 8 scalefont setfont " + " ".join(
        f"10 {700 - 9 * i} moveto ({'word ' * 12}) show" for i in range(12)))
    why = drawings.drawing_witness(prose)
    assert why and "words of text" in why
    few = make_pdf(tmp_path / "few.pdf", "/Helvetica findfont 12 scalefont setfont 20 20 moveto (just a title) show")
    assert "draws no line" in drawings.drawing_witness(few)


def test_the_witness_needs_its_tools(tmp_path):
    with mock.patch("shutil.which", return_value=None):
        assert "nothing to prove it is a drawing" in drawings.drawing_witness(tmp_path / "x.pdf")


# ---------------------------------------------------------------- the sub-step
@pytest.fixture
def paper(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "OUTPUT_DIR", tmp_path)
    src = tmp_path / PID / "01_sources"
    (src / "files").mkdir(parents=True)
    (src / "main_flat.tex").write_text(FLAT, encoding="utf-8")
    (src / "sources.json").write_text(json.dumps({
        "converted_figures": {}, "drawings": [{"kind": "tikzpicture", "source": "x", "file": "jats-drawings/drawing-1.pdf"}],
        "files": ["a.tex", "jats-drawings/drawing-1.pdf"], "assets": ["jats-drawings/drawing-1.pdf"], "log": ["rendered tikzpicture"],
        "paper_id": PID}), encoding="utf-8")
    from src import digest_forms
    monkeypatch.setattr(digest_forms, "register_for_paper", lambda pid: None)   # the rows are set by the test
    monkeypatch.setattr(DD, "rebuild_inventory", lambda pid: calls.append("inventory"))
    calls.clear()
    facts.clear()
    yield tmp_path / PID / "01_sources"
    facts.clear()


calls: list[str] = []


def convert(files_dir, assets, log):
    return {a: str(Path(a).with_suffix(".png")) for a in assets}


def run_pass(force=False, ok=("drawing-v1", "drawing-v2", "drawing-v3"), check=lambda pdf: None):
    with mock.patch.object(drawings, "_compile", fake_compile(set(ok))), \
            mock.patch.object(DD, "drawing_witness", check), mock.patch("sources.convert_figures", convert):
        return DD.run(PID, force)


def test_the_pass_replaces_the_calls_keeps_the_text_the_facts_saw_and_records_everything(paper, capsys):
    facts.set_rows([row("myplot"), row("drawgraph", what="command")])
    assert run_pass() == 0
    flat = (paper / "main_flat.tex").read_text()
    assert "\\begin{myplot}" not in flat and "\\drawgraph" not in flat and "drawing-v1.pdf" in flat
    assert (paper / drawings.PRE_FLAT).read_text() == FLAT                       # what `digest_facts` reads
    meta = json.loads((paper / "sources.json").read_text())
    assert {"jats-drawings/drawing-v1.pdf", "jats-drawings/drawing-v2.pdf", "jats-drawings/drawing-v3.pdf"} <= set(meta["files"])
    assert "jats-drawings/drawing-1.pdf" in meta["files"]                        # the first pass's entries stay
    assert meta["converted_figures"]["jats-drawings/drawing-v1.pdf"] == "jats-drawings/drawing-v1.png"
    assert sum(1 for r in meta["drawings"] if r.get("pass") == 2) == 3 and meta["drawings"][0]["source"] == "x"
    assert meta["drawings_verified"]["flat_sha"] == DD.sha(flat)
    assert calls == ["inventory"] and "OK: 3 drawing(s) rendered" in capsys.readouterr().out


def test_a_rerun_with_the_same_source_renders_nothing_again_and_force_does(paper, capsys):
    facts.set_rows([row("myplot")])
    run_pass()
    before = (paper / "main_flat.tex").read_text()
    calls.clear()
    with mock.patch.object(drawings, "_compile", side_effect=AssertionError("compiled again")):
        assert DD.run(PID) == 0
    assert "already rendered" in capsys.readouterr().out and (paper / "main_flat.tex").read_text() == before and calls == []
    assert run_pass(force=True) == 0 and (paper / "main_flat.tex").read_text() == before    # from the saved text, not the replaced one


def test_the_pass_starts_from_the_saved_text_so_the_flat_file_never_drifts(paper):
    facts.set_rows([row("myplot")])
    run_pass()
    first = (paper / "main_flat.tex").read_text()
    facts.set_rows([row("myplot"), row("drawgraph", what="command")])           # more rows verified later
    assert run_pass() == 0
    second = (paper / "main_flat.tex").read_text()
    assert second != first and "\\drawgraph{a}{b}" not in second and (paper / drawings.PRE_FLAT).read_text() == FLAT
    meta = json.loads((paper / "sources.json").read_text())
    assert meta["files"].count("jats-drawings/drawing-v1.pdf") == 1               # earlier entries were removed, not doubled


def test_without_verified_rows_nothing_changes_and_an_earlier_result_is_undone(paper, capsys):
    facts.set_rows([])
    assert run_pass() == 0
    assert (paper / "main_flat.tex").read_text() == FLAT and not (paper / drawings.PRE_FLAT).exists() and calls == []
    assert "nothing to render" in capsys.readouterr().out
    facts.set_rows([row("myplot")])
    run_pass()
    assert "\\begin{myplot}" not in (paper / "main_flat.tex").read_text()
    facts.set_rows([row("figure")])                                              # the row went away (or never verified again)
    calls.clear()
    assert run_pass() == 0
    assert (paper / "main_flat.tex").read_text() == FLAT and not (paper / drawings.PRE_FLAT).exists() and calls == ["inventory"]
    meta = json.loads((paper / "sources.json").read_text())
    assert "drawings_verified" not in meta and meta["files"] == ["a.tex", "jats-drawings/drawing-1.pdf"]
    assert [r["source"] for r in meta["drawings"]] == ["x"]


def test_a_drawing_that_fails_stays_latex_and_is_logged(paper, capsys):
    facts.set_rows([row("myplot")])
    assert run_pass(ok=()) == 0
    out = capsys.readouterr().out
    assert "could not render myplot #1; left as LaTeX" in out and "no drawing of the model's verified names could be used" in out
    assert (paper / "main_flat.tex").read_text() == FLAT and not (paper / drawings.PRE_FLAT).exists() and calls == []
    meta = json.loads((paper / "sources.json").read_text())
    assert any("could not render myplot" in x for x in meta["log"])


def test_a_refused_witness_is_the_same_failure_path(paper, capsys):
    facts.set_rows([row("myplot")])
    assert run_pass(check=lambda pdf: "its compiled page holds 400 words of text") == 0
    assert "not used as a drawing" in capsys.readouterr().out and (paper / "main_flat.tex").read_text() == FLAT


def test_docker_down_stops_the_step_with_exit_5(paper, capsys):
    facts.set_rows([row("myplot")])

    def down(*a, **k):
        raise DockerRequired("docker CLI not found")
    with mock.patch.object(drawings, "_compile", down):
        assert DD.run(PID) == 5
    assert "Docker is required" in capsys.readouterr().out and (paper / "main_flat.tex").read_text() == FLAT


def test_a_name_that_is_not_called_in_the_body_needs_no_docker(paper):
    facts.set_rows([row("neverused")])
    with mock.patch.object(drawings, "_compile", side_effect=AssertionError("must not compile")):
        assert DD.run(PID) == 0


# ---------------------------------------------------------------- wiring
def test_facts_asks_about_the_text_before_the_pass_and_sources_forgets_the_copy(paper):
    import digest_facts
    (paper.parent / "03_latex_digest").mkdir()
    (paper.parent / "03_latex_digest" / "latex_digest.json").write_text(json.dumps(
        {"macro_table": [], "heading_commands": [], "non_heading_commands": [], "theorems": [], "environments": [],
         "other_definitions": [], "external_names": []}), encoding="utf-8")
    facts.set_rows([row("myplot")])
    run_pass()
    assert "\\begin{myplot}" not in (paper / "main_flat.tex").read_text()
    paper_, _digest, flat, *_ = digest_facts.build_paper(PID)
    assert flat == FLAT and ("environment", "myplot") in paper_.names                 # a rerun asks about the same names
    import sources
    assert sources.PRE_FLAT == drawings.PRE_FLAT


def test_the_pipeline_runs_the_pass_between_facts_and_counters():
    import pipeline
    names = [s[0] for s in pipeline.with_sub_stages(pipeline.STAGES)]
    assert names[names.index("facts") + 1:names.index("facts") + 3] == ["drawings", "counters"]
    spec = [s for s in pipeline.SUB_STAGES["latex_digest"] if s[0] == "drawings"][0]
    assert spec[1:] == ("digest_drawings.py", False, False, False)                    # no model, no --update, no --no-model flag
    assert "drawings" not in pipeline.STEPS                                           # no model call logs to archive
