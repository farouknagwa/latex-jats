r"""A heading-less acknowledgements / funding environment becomes a JATS <ack> (src/ackblocks.py, DIGEST_V5_DESIGN.md).

The model's verified `back_block` row for an environment the ARCHIVE defines (1406.2661v1_simgraph `thanksblock`,
_envs `fundingnote`) is used only when code verifies it: defined in the paper, called outside other environments with
words, and the paper's own PDF prints those words (the witness). It then moves, in every reader, from the body to <ack>:
normalize wraps the call, pandoc keeps it, the walker writes <ack>, the order check cuts it from the main stream and
compares it with <ack> as its own segment, `front` reads it for funding, `structure` shows it as a marker. Activation
follows `front`: front.json `ack_blocks` (a stored reply that never saw the block keeps today's output).
All offline: pandoc for the walker, stub facts rows, a stub PDF word stream."""
from __future__ import annotations

import json
import re
import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lxml import etree  # noqa: E402

import front  # noqa: E402
import structure  # noqa: E402
from src import ackblocks, common, facts, jats_walk, typeset  # noqa: E402
from src import integrity as I  # noqa: E402

PID = "ackpaper"
FLAT = r"""\documentclass{article}
\newenvironment{thanksblock}{\par\noindent\textbf{Thanks.}\ }{\par}
\begin{document}
\section{Intro}
Body words come first.

\begin{thanksblock}
We thank the probe reviewers for their careful reading.
\end{thanksblock}

\section{Method}
More body words follow here.
\end{document}
"""
PDF_WORDS = facts.word_tokens("Body words come first. Thanks. We thank the probe reviewers for their careful reading. "
                              "Method More body words follow here.")


def row(name="thanksblock", role="back_block", origin="local", part="ack", **kw):
    return {"name": name, "what": "environment", "role": role, "origin": origin, "part": part,
            "package": "" if origin == "local" else "pkg", **kw}


@pytest.fixture
def paper(tmp_path, monkeypatch):
    """A scratch paper folder with the flat file, no front reply yet; the PDF stream is a stub."""
    monkeypatch.setattr(common, "OUTPUT_DIR", tmp_path)
    src = tmp_path / PID / "01_sources"
    (src / "files").mkdir(parents=True)
    (src / "main_flat.tex").write_text(FLAT, encoding="utf-8")
    state = {"words": PDF_WORDS}
    monkeypatch.setattr(facts, "pdf_word_stream", lambda pid: state["words"])
    monkeypatch.setattr(facts, "_PAPER_ID", PID)
    facts.clear()
    typeset.register_digest(None)
    yield tmp_path, state
    facts.clear()


def use(rows):
    facts.set_rows(rows)


def front_read(tmp, names):
    d = tmp / PID / "05_front"
    d.mkdir(parents=True, exist_ok=True)
    (d / "front.json").write_text(json.dumps({"ack_blocks": names}), encoding="utf-8")


# ------------------------------------------------------------------ finding the calls
def test_only_calls_outside_other_environments_are_blocks():
    text = ("a \\begin{thanksblock}x\\end{thanksblock} b \\begin{figure}\\begin{thanksblock}no\\end{thanksblock}\\end{figure}"
            " \\begin{center}\\begin{document}\\begin{thanksblock}yes\\end{thanksblock}")
    found = ackblocks.top_level_blocks(text, ("thanksblock",))
    assert [text[b.inner_start:b.inner_end] for b in found] == ["x"]   # `document` is transparent; the nested one is not a block
    assert ackblocks.top_level_blocks("\\begin{thanksblock}open", ("thanksblock",)) == []
    assert ackblocks.top_level_blocks(text, ()) == []


# ------------------------------------------------------------------ code's verification of the row
def test_a_verified_local_row_is_used(paper):
    use([row()])
    assert ackblocks.verified_envs() == ("thanksblock",)


def test_no_facts_no_blocks(paper):
    assert ackblocks.verified_envs() == () and ackblocks.wrap(FLAT) == FLAT


@pytest.mark.parametrize("flat,stream,why", [
    (FLAT.replace("\\newenvironment{thanksblock}{\\par\\noindent\\textbf{Thanks.}\\ }{\\par}", ""), PDF_WORDS, "no definition of it"),
    (FLAT.replace("\\begin{document}", "\\begin{document}\\begin{center}").replace("\\end{document}", "\\end{center}\\end{document}"),
     PDF_WORDS, "never called outside another environment"),
    (FLAT.replace("We thank the probe reviewers for their careful reading.", " "), PDF_WORDS, "hold no words"),
    (FLAT, facts.word_tokens("Body words come first. More body words."), "PDF does not print its words"),
    (FLAT, None, "no PDF to prove"),
])
def test_a_row_code_cannot_verify_is_refused_with_one_line(paper, capsys, flat, stream, why):
    tmp, state = paper
    (tmp / PID / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
    state["words"] = stream
    use([row()])
    assert ackblocks.verified_envs() == ()
    err = capsys.readouterr().err
    assert "facts: thanksblock model=back_block not used as an acknowledgements block" in err and why in err
    assert err.count("facts: thanksblock") == 1
    ackblocks.verified_envs()                       # cached: nothing printed again
    assert capsys.readouterr().err == ""


def test_package_rows_and_other_parts_are_not_local_candidates(paper):
    use([row(origin="package"), row("dataline", part="data"), row("figure", role="back_block")])
    assert ackblocks.verified_envs() == ()
    assert facts.back_block_names()["environment"] == ("thanksblock",)   # the package name is facts.py's, as before


def test_a_definition_in_an_archive_file_counts(paper):
    tmp, _ = paper
    (tmp / PID / "01_sources" / "main_flat.tex").write_text(FLAT.replace("\\newenvironment{thanksblock}{\\par\\noindent\\textbf{Thanks.}\\ }{\\par}", ""),
                                                            encoding="utf-8")
    (tmp / PID / "01_sources" / "files" / "mine.sty").write_text("\\newenvironment{thanksblock}{\\par}{\\par}", encoding="utf-8")
    use([row()])
    assert ackblocks.verified_envs() == ("thanksblock",)


# ------------------------------------------------------------------ activation follows `front`
def test_a_block_is_active_only_once_front_has_read_it(paper):
    tmp, _ = paper
    use([row()])
    assert ackblocks.active_envs() == () and ackblocks.wrap(FLAT) == FLAT      # a stored paper: today's output
    front_read(tmp, ["thanksblock"])
    facts.set_rows([row()])                                                    # (a new registry version: caches renewed)
    assert ackblocks.active_envs() == ("thanksblock",)
    wrapped = ackblocks.wrap(FLAT)
    assert wrapped.count("\\begin{jatsack}") == 1 and wrapped.count("\\end{jatsack}") == 1
    assert "\\begin{jatsack}\\begin{thanksblock}" in wrapped and "\\end{thanksblock}\\end{jatsack}" in wrapped


def test_front_keeps_a_stored_reply_that_never_saw_the_block(paper):
    use([row()])
    flat = FLAT
    structure_ = {"headings": []}
    sha_src = "x"
    plain = front.ack_source(flat, structure_, local_blocks=False)
    assert plain == ""
    with_block = front.ack_source(flat, structure_)
    assert "We thank the probe reviewers" in with_block
    # a reply stored for the text without the block (older than the block reading): kept, nothing consumed, one note
    import hashlib
    stored = {"source_sha256": hashlib.sha256(sha_src.encode()).hexdigest(), "ack_words": 0,
              "ack_sha256": hashlib.sha256(b"").hexdigest()}
    ack, words, consumed, note = front.read_ack(flat, structure_, None, stored, sha_src)
    assert (ack, words, consumed) == ("", 0, []) and "front --update" in note and "thanksblock" in note
    # no stored reply (or --update): the block is read, and recorded
    ack, words, consumed, note = front.read_ack(flat, structure_, None, None, sha_src)
    assert "careful reading" in ack and consumed == ["thanksblock"] and note == ""
    # a reply stored WITH the block is current
    stored2 = {**stored, "ack_words": words, "ack_sha256": hashlib.sha256(ack.encode()).hexdigest()}
    assert front.read_ack(flat, structure_, None, stored2, sha_src)[2] == ["thanksblock"]


def test_front_without_blocks_reads_what_it_always_read(paper):
    use([])
    assert front.read_ack(FLAT, {"headings": []}, None, {"source_sha256": "z"}, "x") == ("", 0, [], "")


def test_structure_shows_the_block_as_a_marker(paper):
    use([row()])
    rx = structure.other_markers({})
    assert rx.search("\\begin{thanksblock}") and rx.search("\\begin{acknowledgments}") and rx.search("\\appendix")
    use([])
    assert structure.other_markers({}) is structure.OTHER_MARKERS


# ------------------------------------------------------------------ the order check
def test_the_printed_view_wraps_the_expanded_block_and_the_cut_takes_it_out(paper):
    tmp, _ = paper
    use([row()])
    front_read(tmp, ["thanksblock"])
    facts.set_rows([row()])
    plain = typeset.printed_flat(FLAT)
    assert "\\begin{jatsack}" not in plain                                   # off by default: every other reader unchanged
    view = typeset.printed_flat(FLAT, ack_blocks=True)
    assert "\\begin{jatsack}" in view and "Thanks." in view                  # expanded (the definition's words) AND wrapped
    body = view.split("\\begin{document}", 1)[1]
    main, acks = I._cut_ack_spans(body)
    assert len(acks) == 1 and "careful reading" in acks[0] and "Thanks." in acks[0]
    assert "careful reading" not in main and "Body words come first" in main and "More body words" in main


def test_without_the_marker_nothing_is_cut(paper):
    use([row()])
    main, acks = I._cut_ack_spans(FLAT.split("\\begin{document}", 1)[1])
    assert acks == [] and "careful reading" in main


# ------------------------------------------------------------------ the walker (pandoc)
pandoc = pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc not installed")


def walk(tex: str, tokens: dict | None = None):
    from src.pandoc_ast import parse_latex

    class DropAll(dict):
        def get(self, key, default=None):
            return {"action": "drop", "value": ""}
    ctx = jats_walk.Context(tokens=tokens or {}, formulas={}, ref_ids={}, image_names={}, raw_decisions=DropAll())
    result = jats_walk.WalkResult()
    xml = jats_walk.Walker(ctx, result).body(parse_latex("\\documentclass{article}\\begin{document}\n" + tex + "\n\\end{document}")["blocks"])
    return xml, result


BLOCK = "\\begin{jatsack}{\\par\\noindent\\textbf{Thanks.}\\ \nWe thank the probe reviewers.\n\\par}\\end{jatsack}\n"


@pandoc
def test_the_walker_writes_the_block_as_an_ack_and_not_in_the_body():
    xml, result = walk("\\section{Intro}\nBody words.\n\n" + BLOCK + "\n\\section{Method}\nMore words.\n")
    assert "thank the probe" not in xml and "Thanks." not in xml          # not in the body
    assert len(result.back_ack) == 1
    ack = etree.fromstring(result.back_ack[0])
    assert ack.tag == "ack" and ack.find("title") is None
    assert "".join(ack.itertext()).split() == ["Thanks.", "We", "thank", "the", "probe", "reviewers."]
    assert "Body words" in xml and "More words" in xml and xml.count("<sec ") == 2


@pandoc
def test_the_walker_also_reads_a_div_class_block():
    from src.pandoc_ast import parse_latex
    blocks = parse_latex("\\documentclass{article}\\begin{document}\nA.\n\n" + BLOCK + "\\end{document}")["blocks"]
    div = {"t": "Div", "c": [["", ["jatsack"], []], [{"t": "Para", "c": [{"t": "Str", "c": "Thanks"}]}]]}
    ctx = jats_walk.Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={})
    result = jats_walk.WalkResult()
    jats_walk.Walker(ctx, result).body(blocks[:1] + [div])
    assert len(result.back_ack) == 1 and "Thanks" in result.back_ack[0]


@pandoc
def test_inside_an_acknowledgements_section_the_block_is_just_its_content():
    tokens = {"XJATSHEAD0001X": {"kind": "HEAD", "heading": "h1", "label": "", "role": "section", "level": 1},
              "XJATSHEAD0002X": {"kind": "HEAD", "heading": "h2", "label": "", "role": "ack", "level": 1}}
    xml, result = walk("\\section{XJATSHEAD0001X Intro}\nBody.\n\n\\section*{XJATSHEAD0002X Acknowledgments}\nWe thank Ann.\n\n" + BLOCK,
                       tokens)
    assert len(result.back_ack) == 1                                   # the section's own <ack>, not a second one
    ack = etree.fromstring(result.back_ack[0])
    assert ack.findtext("title") == "Acknowledgments"
    assert [p.text or "".join(p.itertext()) for p in ack.findall("p")][0].startswith("We thank Ann")
    assert "We thank the probe reviewers." in "".join(ack.itertext())
    assert "probe reviewers" not in xml


@pandoc
def test_two_blocks_make_two_acks_and_an_empty_one_none():
    xml, result = walk("A.\n\n" + BLOCK + "\nB.\n\n" + BLOCK.replace("We thank the probe reviewers.", "Funded by X.")
                       + "\n\\begin{jatsack}\\end{jatsack}\n")
    assert len(result.back_ack) == 2 and "Funded by X" in result.back_ack[1]
    assert xml.count("<p>") == 2


def test_a_nested_call_is_never_wrapped(paper):
    tmp, _ = paper
    use([row()])
    front_read(tmp, ["thanksblock"])
    facts.set_rows([row()])
    text = "A.\n\\begin{center}\n\\begin{thanksblock}in a box\\end{thanksblock}\n\\end{center}\n\\begin{thanksblock}top\\end{thanksblock}\n"
    wrapped = ackblocks.wrap(text)
    assert wrapped.count("\\begin{jatsack}") == 1 and "\\begin{jatsack}\\begin{thanksblock}top" in wrapped
    assert "\\begin{center}\n\\begin{thanksblock}in a box" in wrapped       # left to the body, as today


@pandoc
def test_the_class_name_matches_the_wrapper():
    assert jats_walk.ACK_BLOCK_CLASS == ackblocks.MARK
    assert jats_walk.ACK_RAW_RE.fullmatch(ackblocks.MARK_BEGIN + "x" + ackblocks.MARK_END)


# ------------------------------------------------------------------ the heading checks
def test_an_acknowledgements_block_is_no_heading_for_sec_membership():
    root = etree.fromstring("<article><body><sec><title>Intro</title><p>x</p></sec></body>"
                            "<back><ack id='a' specific-use='environment'><p>Thanks</p></ack>"
                            "<ack id='b'><title>Acknowledgments</title><p>y</p></ack></back></article>")
    heads, _untitled = I._xml_headings(root)
    assert [h["title"] for h in heads] == ["intro", "acknowledgments"]
    # a heading-less <ack> the structure declared (no specific-use) is still a heading, as before
    root = etree.fromstring("<article><back><ack id='a'><p>Thanks</p></ack></back></article>")
    assert len(I._xml_headings(root)[0]) == 1


def test_no_extra_ack_means_nothing_changed_for_a_paper_without_blocks():
    root = etree.fromstring("<article><back><ack id='b'><title>Acknowledgments</title><p>y</p></ack></back></article>")
    assert len(I._xml_headings(root)[0]) == 1


# ------------------------------------------------------------------ xparse definitions (REVIEW_2026-12-14 d3)
XPARSE_DEFS = [
    r"\NewDocumentEnvironment{thanksblock}{}{\par\noindent\textbf{Thanks.}\ }{\par}",
    r"\DeclareDocumentEnvironment{thanksblock}{}{\par\noindent\textbf{Thanks.}\ }{\par}",
    r"\ProvideDocumentEnvironment {thanksblock} {} {\par\noindent\textbf{Thanks.}\ }{\par}",
    r"\NewDocumentEnvironment{ thanksblock }{ }{\par\noindent\textbf{Thanks.}\ }{\par}",
    r"\newenvironment*{thanksblock}{\par\noindent\textbf{Thanks.}\ }{\par}",
]
OLD_DEF = "\\newenvironment{thanksblock}{\\par\\noindent\\textbf{Thanks.}\\ }{\\par}"


@pytest.mark.parametrize("definition", XPARSE_DEFS)
def test_defined_in_knows_the_xparse_forms(definition):
    assert ackblocks.defined_in("thanksblock", definition)
    assert not ackblocks.defined_in("otherblock", definition)
    assert not ackblocks.defined_in("thanksblock", "%" + "no definition here \\begin{thanksblock}")


def test_defined_in_does_not_take_a_renewal_of_a_command_or_a_call_for_a_definition():
    assert not ackblocks.defined_in("thanksblock", r"\NewDocumentCommand{\thanksblock}{}{x} \begin{thanksblock} y \end{thanksblock}")


@pytest.mark.parametrize("definition", XPARSE_DEFS)
def test_an_xparse_defined_environment_is_verified_like_a_newenvironment(paper, definition):
    tmp, _ = paper
    (tmp / PID / "01_sources" / "main_flat.tex").write_text(FLAT.replace(OLD_DEF, definition), encoding="utf-8")
    use([row()])
    assert ackblocks.verified_envs() == ("thanksblock",)


def test_an_xparse_environment_defined_in_a_file_of_the_archive_is_verified(paper):
    tmp, _ = paper
    (tmp / PID / "01_sources" / "main_flat.tex").write_text(FLAT.replace(OLD_DEF, r"\usepackage{thanks}"), encoding="utf-8")
    (tmp / PID / "01_sources" / "files" / "thanks.sty").write_text(XPARSE_DEFS[0] + "\n", encoding="utf-8")
    use([row()])
    assert ackblocks.verified_envs() == ("thanksblock",)


def test_the_printed_view_of_an_xparse_block_with_an_argument_is_wrapped_and_cut(paper):
    tmp, _ = paper
    flat = (FLAT.replace(OLD_DEF, r"\NewDocumentEnvironment{thanksblock}{m}{\par\noindent\textbf{#1.}\ }{\par}")
            .replace("\\begin{thanksblock}", "\\begin{thanksblock}{Thanks}"))
    (tmp / PID / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
    use([row()])
    front_read(tmp, ["thanksblock"])
    assert ackblocks.verified_envs() == ("thanksblock",)
    view = typeset.printed_flat(flat, ack_blocks=True)
    # the definition prints only its argument, which the call site holds: the call is wrapped and read as written
    assert "\\begin{jatsack}\\begin{thanksblock}{Thanks}" in view
    main, acks = I._cut_ack_spans(view.split("\\begin{document}", 1)[1])
    assert len(acks) == 1 and "careful reading" in acks[0]
    assert "careful reading" not in main and "More body words" in main


@pandoc
def test_the_walker_writes_an_ack_for_an_xparse_defined_block():
    tex = (r"\NewDocumentEnvironment{thanksblock}{}{\par\noindent\textbf{Thanks.}\ }{\par}" "\n"
           r"\section{Intro}" "\nBody words.\n\n"
           r"\begin{jatsack}\begin{thanksblock}We thank the probe reviewers.\end{thanksblock}\end{jatsack}" "\n\n"
           r"\section{Method}" "\nMore words.\n")
    from src.pandoc_ast import parse_latex
    blocks = parse_latex("\\documentclass{article}\\usepackage{xparse}\n" + tex.split("\n", 1)[0]
                         + "\\begin{document}\n" + tex.split("\n", 1)[1] + "\n\\end{document}")["blocks"]

    class DropAll(dict):
        def get(self, key, default=None):
            return {"action": "drop", "value": ""}
    ctx = jats_walk.Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions=DropAll())
    result = jats_walk.WalkResult()
    xml = jats_walk.Walker(ctx, result).body(blocks)
    assert "thank the probe" not in xml
    assert len(result.back_ack) == 1 and "thank the probe" in result.back_ack[0]
