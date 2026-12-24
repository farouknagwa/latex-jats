"""Verified `facts` roles that add to a static name table (DIGEST_V5_DESIGN.md, "roles consumed"): back_block,
generated_list, bibliography, list, proof, verbatim, no_print, fixed_text, and the raw-node hint. All offline, rows are stubs.

Rules every test pins: with no facts the static answer is returned unchanged; a model row only ADDS; a local name is the
code's own reading (typeset.py / normalize read the definition); a mislabelled row never makes text vanish."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import front  # noqa: E402
import normalize  # noqa: E402
import references  # noqa: E402
from src import facts, layout, latexfix, pdf_words, texutil  # noqa: E402


def row(name, role, what="environment", origin="package", **kw):
    r = {"name": name, "what": what, "role": role, "origin": origin,
         "package": "" if origin in ("local", "latex-kernel") else "somepkg"}
    return {**r, **kw}


@pytest.fixture(autouse=True)
def _clean():
    facts.clear()
    texutil.set_extra_verbatim_envs(())
    layout.set_generated_list_commands(())
    yield
    facts.clear()
    texutil.set_extra_verbatim_envs(())
    layout.set_generated_list_commands(())


# ---------------------------------------------------------------- back_block
FLAT = r"""\documentclass{article}\begin{document}\section{A}
Body text.
\begin{thanksection}
We thank the Foo Foundation, grant 7.
\end{thanksection}
\section{B}
More.
\end{document}"""


def test_back_block_no_facts_keeps_the_static_patterns():
    assert front.ack_env_re() is front.ACK_ENV_RE and front.ack_end_re() is front.ACK_END
    assert front.ack_runin_re() is front.ACK_RUNIN_RE
    assert front.ack_source(FLAT) == ""


def test_back_block_environment_is_read_for_funding():
    facts.set_rows([row("thanksection", "back_block", part="ack")])
    assert front.ack_source(FLAT) == "We thank the Foo Foundation, grant 7."
    assert front.ack_env_re() is not front.ACK_ENV_RE
    assert front.ack_env_re().search(r"\begin{acknowledgments}")   # a static name still matches


def test_back_block_defined_in_the_archive_is_not_read_yet():
    """Reading it would change the text `front` asks the model about (stored 1406.2661v1_simgraph: thanksblock)."""
    facts.set_rows([row("thanksection", "back_block", origin="local", part="ack")])
    assert facts.back_block_names() == {"environment": (), "command": ()}
    assert front.ack_env_re() is front.ACK_ENV_RE
    assert front.ack_source(FLAT) == ""


def test_back_block_other_parts_are_not_acknowledgements():
    facts.set_rows([row("thanksection", "back_block", part="data")])
    assert front.ack_source(FLAT) == ""


def test_back_block_command_is_a_run_in_head():
    flat = FLAT.replace(r"\begin{thanksection}", r"\fundnote{").replace(r"\end{thanksection}", "}")
    facts.set_rows([row("fundnote", "back_block", what="command", part="funding")])
    assert "Foo Foundation" in front.ack_source(flat)


def test_back_block_ends_at_a_model_bibliography_environment():
    flat = FLAT.replace(r"\end{thanksection}", "").replace(r"\section{B}", "\\begin{mybib}\n\\bibitem{a} X\n\\end{mybib}")
    facts.set_rows([row("thanksection", "back_block", part="ack"), row("mybib", "bibliography", origin="local")])
    assert front.ack_source(flat) == "We thank the Foo Foundation, grant 7."


# ---------------------------------------------------------------- generated_list
def test_generated_list_adds_only_foreign_commands():
    facts.set_rows([row("printmylist", "generated_list", what="command", origin="package"),
                    row("localthing", "generated_list", what="command", origin="local")])
    assert facts.generated_list_commands() == ("printmylist",)


def test_generated_list_calls_are_found_in_the_source():
    layout.set_generated_list_commands(["printmylist"])
    assert layout.generated_list_calls(r"a \tableofcontents b \printmylist \listoffigures \tableofcontents") == [
        "tableofcontents", "printmylist", "listoffigures"]
    assert layout.generated_list_calls("no list here") == []


def test_pdf_words_sets_aside_a_list_that_only_repeats_xml_text():
    import collections
    stream = [(1, w) for w in "adversarial networks estimate generative models training procedures discriminator learns".split()] * 1
    xml = collections.Counter({w: 1 for _, w in stream})
    found = [{"page": 1, "words": [w for _, w in stream]}]
    real, copies = pdf_words.split_generated(found, xml)
    assert real == [] and len(copies) == 1
    # a stretch with words the XML never prints is a real loss, whatever the paper prints
    lost = [{"page": 2, "words": "corresponding author funding supported example science foundation grant".split()}]
    real, copies = pdf_words.split_generated(lost, xml)
    assert len(real) == 1 and copies == []


# ---------------------------------------------------------------- bibliography
BIB = r"""\documentclass{article}
\newenvironment{mybib}{\begin{thebibliography}{99}}{\end{thebibliography}}
\begin{document}
Text \cite{a}.
\begin{mybib}
\bibitem{a} A. Author, Title, 2000.
\end{mybib}
\end{document}"""


def test_bibliography_wrapper_without_facts_finds_nothing():
    assert references.bib_entries(BIB) == []
    assert texutil.bibliography_env_names() == ("thebibliography",)


def test_bibliography_wrapper_with_a_row_is_read():
    facts.set_rows([row("mybib", "bibliography", origin="local")])
    assert [e["key"] for e in references.bib_entries(BIB)] == ["a"]
    body = BIB.split(r"\begin{document}")[1]
    assert normalize.bibliography_span(body) is not None


def test_a_mislabelled_bibliography_environment_never_removes_text():
    facts.set_rows([row("center", "bibliography", origin="latex-kernel")])
    body = r"\begin{center}Important words, not a reference list.\end{center}"
    assert normalize.bibliography_span(body) is None
    assert texutil.find_bibliography(body) is None


def test_standard_thebibliography_is_found_first():
    facts.set_rows([row("mybib", "bibliography", origin="local")])
    t = r"\begin{thebibliography}{9}\bibitem{x} X\end{thebibliography}"
    assert texutil.find_bibliography(t)[0] == 0


# ---------------------------------------------------------------- list, proof
def test_model_list_renamed_only_when_it_is_a_plain_list():
    facts.set_rows([row("tasks", "list", base="enumerate"), row("stepsx", "list", base="itemize")])
    text = (r"\begin{tasks}(2) \task a \end{tasks} \begin{stepsx}[label=x] \item a \end{stepsx}")
    ok = latexfix.verified_model_lists(text, facts.list_envs())
    assert ok == {"stepsx": "itemize"}        # tasks takes (2): its argument would print
    out = latexfix.item_labels(r"\begin{stepsx} \item[a)] x \end{stepsx}", ok)
    assert r"\begin{itemize}" in out and "jatsitemlabel" in out


def test_local_list_is_not_added_by_facts():
    facts.set_rows([row("steps", "list", base="enumerate", origin="local")])
    assert facts.list_envs() == {}


def test_model_proof_is_written_as_the_standard_proof():
    facts.set_rows([row("IEEEproof", "proof"), row("proof", "proof", origin="package", package="amsthm")])
    assert facts.proof_envs() == ("IEEEproof",)
    assert latexfix.rename_model_proofs(r"\begin{IEEEproof}[Proof of 1] x \end{IEEEproof}", facts.proof_envs()) == \
        r"\begin{proof}[Proof of 1] x \end{proof}"


# ---------------------------------------------------------------- verbatim
def test_model_verbatim_environment_joins_the_registry(monkeypatch):
    import types
    facts.set_rows([row("codeblockx", "verbatim"), row("localcode", "verbatim", origin="local"),
                    row("verbatim", "verbatim", origin="latex-kernel")])
    assert facts.verbatim_envs() == ("codeblockx",)
    texutil.set_extra_verbatim_envs(texutil.extra_verbatim_envs() + facts.verbatim_envs())
    assert "codeblockx" in texutil.extra_verbatim_envs()
    assert texutil.strip_comments("\\begin{codeblockx}\n50% sure\n\\end{codeblockx}\n% a comment\n").count("%") == 1


# ---------------------------------------------------------------- raw-node hint
def test_raw_hint_names_only_package_names_with_a_role():
    facts.set_rows([row("tikzcdx", "drawing"), row("figcaption", "caption", what="command", origin="class", content_arg=1),
                    row("caption", "caption", what="command", origin="latex-kernel", content_arg=1),
                    row("python", "verbatim", origin="local")])
    h = facts.role_hint_lines(r"\begin{tikzcdx} a \end{tikzcdx} \figcaption{Words} \caption{Std}")
    assert "ROLE \\begin{tikzcdx}" in h and "drawing" in h
    assert "ROLE \\figcaption" in h and "argument 1" in h
    assert "\\caption " not in h and "python" not in h
    assert facts.role_hint_lines(r"\begin{tikzcdx}") != ""
    facts.clear()
    assert facts.role_hint_lines(r"\begin{tikzcdx}") == ""


# ---------------------------------------------------------------- fixed_text (PDF-proven)
def test_fixed_text_needs_the_pdf(monkeypatch):
    facts.set_rows([row("etal", "fixed_text", what="command", text="et al.")])
    monkeypatch.setattr(facts, "pdf_word_stream", lambda pid: None)
    facts._PAPER_ID = "x"
    facts._fixed_cached.cache_clear()
    assert facts.fixed_texts() == {} and texutil.render_logos(r"Smith \etal{}") == r"Smith \etal{}"
    monkeypatch.setattr(facts, "pdf_word_stream", lambda pid: facts.word_tokens("As Smith et al. showed"))
    facts._fixed_cached.cache_clear()
    assert facts.fixed_texts() == {"etal": "et al."}
    assert texutil.render_logos(r"Smith \etal{} and \etal\ ok \etalx") .split() == "Smith et al. and et al. ok \\etalx".split()
    facts.set_rows([row("etal", "fixed_text", what="command", text="et alii.")])   # words the PDF does not print
    facts._fixed_cached.cache_clear()
    assert facts.fixed_texts() == {}
    facts._PAPER_ID = None


def test_fixed_text_logos_and_local_names_stay_with_the_code(monkeypatch):
    facts._PAPER_ID = "x"
    monkeypatch.setattr(facts, "pdf_word_stream", lambda pid: facts.word_tokens("LaTeX et al."))
    facts.set_rows([row("LaTeX", "fixed_text", what="command", origin="latex-kernel", text="LaTeX"),
                    row("myetal", "fixed_text", what="command", origin="local", text="et al.")])
    facts._fixed_cached.cache_clear()
    assert facts.fixed_texts() == {}
    facts._PAPER_ID = None


# ---------------------------------------------------------------- no_print (PDF-proven)
def _paper(tmp_path, monkeypatch, flat_body, pdf_words_):
    import src.common as C
    d = tmp_path / "p" / "01_sources"
    d.mkdir(parents=True)
    (d / "main_flat.tex").write_text("\\documentclass{article}\\begin{document}\n" + flat_body + "\n\\end{document}", encoding="utf-8")
    monkeypatch.setattr(C, "stage_dir", lambda pid, name, create=True: tmp_path / "p" / "01_sources")
    monkeypatch.setattr(facts, "pdf_word_stream", lambda pid: facts.word_tokens(pdf_words_))
    facts._PAPER_ID = "p"
    facts._unprinted_cached.cache_clear()


def test_no_print_argument_is_dropped_only_when_the_pdf_does_not_print_it(tmp_path, monkeypatch):
    _paper(tmp_path, monkeypatch, r"Words here. \setupfoo{Quoted Journal Name} More words. \hideit{Visible Phrase} end.",
           "Words here. More words. Visible Phrase end.")
    facts.set_rows([row("setupfoo", "no_print", what="command"), row("hideit", "no_print", what="command")])
    facts._unprinted_cached.cache_clear()
    assert facts.unprinted_arg_commands() == frozenset({"setupfoo"})     # hideit's argument is printed: counted as before
    assert texutil.tex_text(r"a \setupfoo{Quoted Journal Name} b") == "a b"
    assert "Visible" in texutil.tex_text(r"a \hideit{Visible Phrase} b")
    facts._PAPER_ID = None


def test_no_print_needs_a_pdf_and_a_call_with_an_argument(tmp_path, monkeypatch):
    _paper(tmp_path, monkeypatch, r"\setupfoo", "x")
    facts.set_rows([row("setupfoo", "no_print", what="command")])
    facts._unprinted_cached.cache_clear()
    assert facts.unprinted_arg_commands() == frozenset()
    monkeypatch.setattr(facts, "pdf_word_stream", lambda pid: None)
    facts._unprinted_cached.cache_clear()
    assert facts.unprinted_arg_commands() == frozenset()
    facts._PAPER_ID = None


# ---------------------------------------------------------------- the source readers see the same words / formulas
def _inv(tex, rows):
    import tempfile
    from unittest import mock

    import inventory
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "main_flat.tex").write_text(tex, encoding="utf-8")
        facts.set_rows(rows)
        with mock.patch.object(inventory, "stage_dir", lambda *a, **k: Path(d)), \
                mock.patch.object(inventory, "register_facts", lambda pid: None):
            return inventory.build("x")


DOC = "\\documentclass{article}\\begin{document}\nSmith \\etal{} found it.\n\n%s\n\\end{document}\n"


def test_inventory_counts_the_words_of_a_proven_fixed_text(monkeypatch):
    rows = [row("etal", "fixed_text", what="command", text="et al.")]
    monkeypatch.setattr(facts, "pdf_word_stream", lambda pid: facts.word_tokens("Smith et al. found it."))
    facts._PAPER_ID = "x"
    inv = _inv(DOC % "", rows)
    assert inv["words"].get("et") == 1 and inv["words"].get("al") == 1
    monkeypatch.setattr(facts, "pdf_word_stream", lambda pid: None)       # no PDF: the old count
    facts._fixed_cached.cache_clear()
    inv = _inv(DOC % "", rows)
    assert "et" not in inv["words"] and "al" not in inv["words"]
    facts._PAPER_ID = None


def test_inventory_counts_a_model_display_environment_as_a_formula():
    body = r"\begin{IEEEeqnarray}{rCl} a &=& b \\ c &=& d \end{IEEEeqnarray}"
    assert _inv(DOC % body, [])["display_math"] == []
    inv = _inv(DOC % body, [row("IEEEeqnarray", "math_display", numbering="rows")])
    assert [d["env"] for d in inv["display_math"]] == ["IEEEeqnarray"]


# Found on the first paid `_envs` run: `\\listof{suppfigure}{List of Supplementary Figures}` in the front region left two
# unused texts the front gate could not excuse; the model's `generated_list` row says the command prints the list, its
# arguments are not content.
_LIST_REGION = "\\maketitle\n\\listoffigures\n\\listof{suppfigure}{List of Supplementary Figures}\n"


def test_arguments_of_a_generated_list_are_excused():
    from src import integrity
    facts.set_rows([row("listof", "generated_list", what="command")])
    try:
        for text in ("suppfigure", "List of Supplementary Figures"):
            assert integrity.classify_unused(text, "layout-arg", region=_LIST_REGION) == integrity.ExcuseReason.COMMAND
        assert integrity.classify_unused("Some real front words", "x", region=_LIST_REGION + "Some real front words") is None
    finally:
        facts.set_rows([])


def test_without_the_generated_list_row_they_are_not_excused():
    from src import integrity
    facts.set_rows([])
    assert integrity.classify_unused("List of Supplementary Figures", "x", region=_LIST_REGION) is None


def test_generated_list_arguments_are_not_source_words():
    from src import layout
    facts.set_rows([row("listof", "generated_list", what="command")])
    try:
        layout.set_generated_list_commands(facts.generated_list_commands())
        text = "A\n\\listoffigures\n\\listof{suppfigure}{List of Supplementary Figures}\n{Real text group}\n\\tableofcontents[2] after"
        out = layout.strip_generated_list_args(text)
        assert "suppfigure" not in out and "List of Supplementary" not in out
        assert "{Real text group}" in out and "after" in out and "[2]" not in out
        assert layout.strip_generated_list_args("no lists here {x}") == "no lists here {x}"
    finally:
        layout.set_generated_list_commands(())
        facts.set_rows([])


def test_display_env_setup_arguments_are_not_formula_content():
    from src.formula_symbols import symbol_problems
    src = "\\begin{IEEEeqnarray}{rCl}\n a &=& b + c \\\\ d &=& e\\end{IEEEeqnarray}"
    rewrite = "\\begin{aligned} a &= b + c \\\\ d &= e \\end{aligned}"
    facts.set_rows([])
    assert symbol_problems(src, rewrite)                      # without the verified row the column spec's letters are "lost"
    facts.set_rows([row("IEEEeqnarray", "math_display")])
    try:
        assert not symbol_problems(src, rewrite)
        emp = "\\begin{empheq}[box=\\fbox]{align} x &= y + 1 \\end{empheq}"
        facts.set_rows([row("IEEEeqnarray", "math_display"), row("empheq", "math_display")])
        assert not symbol_problems(emp, "\\boxed{\\begin{aligned} x &= y + 1 \\end{aligned}}")
    finally:
        facts.set_rows([])


def test_tex_math_tokens_skip_display_env_setup_arguments():
    from src import integrity
    tex = "\\begin{IEEEeqnarray}{rCl} a &=& b \\end{IEEEeqnarray}"
    facts.set_rows([row("IEEEeqnarray", "math_display")])
    try:
        got = integrity.tex_math_tokens(tex)
        assert "r" not in got and "C" not in got and "l" not in got and got["a"] == 1
    finally:
        facts.set_rows([])


def test_generated_list_title_is_not_unused_text():
    """Found on the `_envs` front re-ask (2026-12-24): the model listed "List of Figures" (the title `\\listoffigures` prints) as
    unused text; fidelity's unused_excuses could not classify it."""
    from src import integrity, style
    region = "\\listoffigures\n\\listof{suppfigure}{List of Supplementary Figures}\n"
    assert integrity.classify_unused("List of Figures", "list of figures heading", region) == integrity.ExcuseReason.COMMAND
    assert integrity.classify_unused("List of Tables", "x", region) is None          # no \\listoftables call: still unclassified
    style.set_rows(None, [], [{"name": "listfigurename", "text": "Abbildungsverzeichnis", "witness": "x"}])
    try:
        assert integrity.classify_unused("Abbildungsverzeichnis", "x", region) == integrity.ExcuseReason.COMMAND
        assert integrity.classify_unused("List of Figures", "x", region) is None     # the paper prints another title
    finally:
        style.set_rows(None, [], [])
