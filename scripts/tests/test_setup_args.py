r"""Facts field `setup_args`: the model says what the arguments right after `\begin{env}` are (a count `(2)`, `{2}`, a position
and a width `[t]{0.5\textwidth}`, a column spec `{rCl}`) and whether each prints words. Code verifies the claim against the
paper's calls and again at every use, and a verified non-printing argument is no text for the word readers (tex_text: body_raw,
inventory, fidelity, integrity), for the math tokens, and for the raw node the walker hands to the model.

Origin: 1406.2661v1_envs (`\begin{tasks}(2)`): the body_raw checker counted the `2` as a printed word, so a reply that dropped it was
refused ("words lost") and one that kept it printed a stray "(2)" (which a later stage even linked to equation 2).

The protection against a model that wrongly says `prints: false` is in two places and both are tested here:
the verifier keeps an argument as non-printing only when it is set-up shaped in EVERY call, and every use checks the text of
THAT call again; so words (`{Key Idea}`) are never taken out of a count, whatever the row says. All offline, no model."""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import body  # noqa: E402
import digest_facts as DF  # noqa: E402
from digest_facts import NameInfo, Paper, RoleRow, SetupArg  # noqa: E402
from src import facts, formula_symbols, jats_walk, texutil  # noqa: E402

pandoc = pytest.mark.skipif(not shutil.which("pandoc"), reason="pandoc not installed")

TASKS = "\\begin{tasks}(2)\n\\task First task\n\\task Second task\n\\end{tasks}"


def setup(*pairs):
    return [{"kind": k, "prints": p} for k, p in pairs]


def row(name, args=None, role="other", origin="package", **kw):
    r = {"name": name, "what": "environment", "role": role, "origin": origin,
         "package": "" if origin in ("local", "latex-kernel") else "pkg"}
    if role == "other":
        r["note"] = "an environment"
    if args is not None:
        r["setup_args"] = args
    return {**r, **kw}


@pytest.fixture(autouse=True)
def _clean_registry():
    facts.clear()
    yield
    facts.clear()


def words(tex):
    return sorted(texutil.tex_words(tex).elements())


# ------------------------------------------------------------------ what a set-up argument looks like
@pytest.mark.parametrize("arg", ["2", "t", "0.5\\textwidth", "rCl", "box=\\fbox", "htbp", "H", "3cm", "1.5em", "width=0.5\\linewidth",
                                 "@{}lcr", ">{\\centering}p{3cm}", "", "1,2", "t, width=3cm"])
def test_setup_shaped(arg):
    assert facts.is_setup_text(arg)


@pytest.mark.parametrize("arg", ["Key Idea", "Name", "nosep", "\\textbf{Hi}", "$x$", "Introduction", "A" * 70, "LCD",
                                 "two words", "\\begin{x}", "a\n\nb", "Step"])
def test_words_are_not_setup_shaped(arg):
    assert not facts.is_setup_text(arg)


def test_reading_the_declared_forms_in_order():
    kinds = ["optional_brackets", "mandatory_braces"]
    assert facts.read_setup_args("[t]{0.5\\textwidth} Body", 0, kinds) == ["t", "0.5\\textwidth"]
    assert facts.read_setup_args("{2} Body", 0, kinds) == [None, "2"]                     # the optional one may be absent
    assert facts.read_setup_args("\n  [t]\n {3cm}", 0, kinds) == ["t", "3cm"]              # TeX skips blanks before [..] and {..}
    assert facts.read_setup_args("(2)\n\\task A", 0, ["parens"]) == ["2"]
    assert facts.read_setup_args("\n(1) A first line of text", 0, ["parens"]) == [None]    # (..) must follow directly
    assert facts.read_setup_args(" (1) text", 0, ["parens"]) == [None]
    assert facts.read_setup_args("(a very long (nested) text)", 0, ["parens"]) == [None]
    assert facts.read_setup_args("Text {2}", 0, ["mandatory_braces"]) == [None]            # a braced group later is not an argument


# ------------------------------------------------------------------ the verifier (digest_facts.setup_check)
def info(name, *heads):
    i = NameInfo(name, "environment", n_calls=len(heads))
    i.heads = list(heads)
    return i


def rr(name, *pairs, what="environment", role="other"):
    return RoleRow(name=name, what=what, role=role, origin="package", package="pkg", note="x",
                   setup_args=[SetupArg(kind=k, prints=p) for k, p in pairs])


def test_tasks_parens_are_verified():
    kept, note = DF.setup_check(rr("tasks", ("parens", False), role="list"), info("tasks", "(2)\n\\task First", "(3)\n\\task A"))
    assert [(a.kind, a.prints) for a in kept] == [("parens", False)]
    assert "verified in 2 call(s)" in note


def test_multicols_mandatory_braces_are_verified():
    kept, _ = DF.setup_check(rr("multicols", ("mandatory_braces", False)), info("multicols", "{2}\nText", "{3}\nMore"))
    assert len(kept) == 1


def test_minipage_layout_arguments_are_verified():
    r = rr("minipage", ("optional_brackets", False), ("mandatory_braces", False))
    kept, _ = DF.setup_check(r, info("minipage", "[t]{0.5\\textwidth}\nText", "{3cm}\nText"))   # the optional one is in one call only
    assert len(kept) == 2


def test_an_argument_that_prints_is_only_checked_for_form():
    # \begin{theorem}[Name]: the optional argument prints; nothing is taken out of any count (the facts keep it as declared)
    kept, note = DF.setup_check(rr("mythm", ("optional_brackets", True)), info("mythm", "[Name of it] Text", "Text"))
    assert [(a.kind, a.prints) for a in kept] == [("optional_brackets", True)]
    assert facts._clean_setup([{"kind": "optional_brackets", "prints": True}]) == (("optional_brackets", True),)
    facts.set_rows([row("mythm", setup(("optional_brackets", True)))])
    assert facts.setup_arg_envs() == {}                                                         # nothing to skip


def test_an_environment_without_arguments_has_none_to_verify():
    # \begin{abstract}: the model leaves setup_args out; a row that still claims one is dropped, the row stays
    kept, note = DF.setup_check(rr("abstract2", ("optional_brackets", False)), info("abstract2", "Some abstract words", "More words"))
    assert kept == [] and "never follows" in note
    assert DF.setup_check(rr("abstract2"), info("abstract2", "Words"))[0] == []


def test_wrongly_non_printing_words_are_refused():
    # \begin{mybox}{Key Idea}: the model says the brace argument prints nothing, but it is words
    kept, note = DF.setup_check(rr("mybox", ("mandatory_braces", False)), info("mybox", "{Key Idea} Text", "{2} Text"))
    assert kept == [] and "prints false" in note and "Key Idea" in note
    # one call is enough: the claim must hold in EVERY call, not in the first
    kept, note = DF.setup_check(rr("mybox", ("mandatory_braces", False)), info("mybox", "{2} Text", "{3} Text", "{Name} Text"))
    assert kept == []


def test_a_mandatory_form_missing_in_a_call_is_refused():
    kept, note = DF.setup_check(rr("multicols", ("mandatory_braces", False)), info("multicols", "{2}\nText", "\\textbf{x} Text"))
    assert kept == [] and "does not follow" in note


def test_a_form_that_never_follows_is_refused():
    kept, note = DF.setup_check(rr("tasks", ("parens", False), ("optional_brackets", False)), info("tasks", "(2)\n\\task A"))
    assert kept == [] and "optional_brackets" in note and "never follows" in note


def test_a_command_has_no_setup_arguments():
    kept, note = DF.setup_check(rr("textcmd", ("mandatory_braces", False), what="command"), info("textcmd", "{2}"))
    assert kept == [] and "only an environment" in note


def test_a_paren_text_that_starts_a_line_is_not_an_argument():
    kept, note = DF.setup_check(rr("tasks", ("parens", False)), info("tasks", "\n(1) first item words"))
    assert kept == [] and "never follows" in note


def _paper(*names):
    infos = {("environment", n.name): n for n in names}
    return Paper(names=infos, bib_keys=set(), labels=set(), load_names={"tasks": "package", "pkg": "package"}, local_cmds=set(),
                 local_envs=set(), files=set())


def test_accepted_rows_keep_the_row_and_drop_only_the_failing_arguments():
    good = RoleRow(name="tasks", what="environment", role="list", origin="package", package="tasks", base="enumerate",
                   setup_args=[SetupArg(kind="parens", prints=False)])
    bad = RoleRow(name="mybox", what="environment", role="other", origin="package", package="pkg", note="box",
                  setup_args=[SetupArg(kind="mandatory_braces", prints=False)])
    plain = RoleRow(name="plainenv", what="environment", role="other", origin="package", package="pkg", note="x")
    paper = _paper(info("tasks", "(2)\n\\task A"), info("mybox", "{Key Idea} T"), info("plainenv", "Text"))
    asked = [("environment", "tasks"), ("environment", "mybox"), ("environment", "plainenv")]
    rows, dropped = DF.accepted_rows([good, bad, plain], asked, paper)
    by = {r["name"]: r for r in rows}
    assert dropped == [] and set(by) == {"tasks", "mybox", "plainenv"}
    assert by["tasks"]["setup_args"] == [{"kind": "parens", "prints": False}]
    assert "setup_args verified" in by["tasks"]["witness"]
    assert "setup_args" not in by["mybox"] and "setup_args dropped" in by["mybox"]["witness"] and by["mybox"]["role"] == "other"
    assert "setup_args" not in by["plainenv"] and "witness" not in by["plainenv"]      # a row without the field stays as it was
    assert DF.problems_of([good, bad, plain], asked, paper) == []                        # a dropped part costs no fix round


def test_the_schema_field_is_closed_and_optional():
    from pydantic import ValidationError
    assert RoleRow(name="x", what="environment", role="other", origin="latex-kernel", note="n").setup_args == []
    with pytest.raises(ValidationError):
        RoleRow(name="x", what="environment", role="other", origin="latex-kernel", note="n",
                setup_args=[{"kind": "star_options", "prints": False}])
    with pytest.raises(ValidationError):
        RoleRow(name="x", what="environment", role="other", origin="latex-kernel", note="n",
                setup_args=[{"kind": "parens", "prints": "maybe"}])


def test_measure_calls_keeps_the_text_after_each_begin():
    infos = {("environment", "tasks"): NameInfo("tasks", "environment")}
    DF.measure_calls(TASKS + "\nand\n" + TASKS.replace("(2)", "(3)"), infos)
    assert [h.split("\n")[0] for h in infos[("environment", "tasks")].heads] == ["(2)", "(3)"]


# ------------------------------------------------------------------ the readers
def test_the_stray_count_is_a_word_without_facts_and_none_with_the_row():
    assert words(TASKS) == ["2", "first", "second", "task", "task"]          # today's reading (the bug)
    facts.set_rows([row("tasks", setup(("parens", False)), role="list", base="enumerate", package="tasks")])
    assert words(TASKS) == ["first", "second", "task", "task"]
    assert words(TASKS.replace("(2)", "")) == words(TASKS)                    # the same count as without the argument


def test_rows_without_the_field_change_nothing():
    facts.set_rows([row("tasks", None, role="list", base="enumerate")])
    assert words(TASKS) == ["2", "first", "second", "task", "task"]
    assert facts.setup_arg_envs() == {}


def test_a_row_that_says_prints_true_or_nothing_declared_changes_nothing():
    facts.set_rows([row("tasks", setup(("parens", True)))])
    assert "2" in words(TASKS)
    facts.set_rows([row("tasks", [])])
    assert "2" in words(TASKS)


def test_multicols_and_minipage_arguments_are_counted_as_before():
    # texutil.ENV_ARGS reads them already; a row for them is harmless and changes nothing
    mc = "\\begin{multicols}{2}\nSome words.\n\\end{multicols}"
    mp = "\\begin{minipage}[t]{0.5\\textwidth}\nSome words.\n\\end{minipage}"
    before = (words(mc), words(mp))
    facts.set_rows([row("multicols", setup(("mandatory_braces", False))),
                    row("minipage", setup(("optional_brackets", False), ("mandatory_braces", False)))])
    assert facts.setup_arg_envs() == {}                                        # static names are the static table's
    assert (words(mc), words(mp)) == before == (["some", "words"], ["some", "words"])


def test_a_package_environment_with_layout_arguments():
    src = "\\begin{wrapbox}[t]{0.5\\textwidth}\nSome words.\n\\end{wrapbox}"
    assert words(src) == ["some", "words"]               # (the generic [..] skip and the unbraced width: today)
    src2 = "\\begin{wrapbox}{0.5\\textwidth}{2}\nSome words.\n\\end{wrapbox}"
    facts.set_rows([row("wrapbox", setup(("optional_brackets", False), ("mandatory_braces", False), ("mandatory_braces", False)))])
    assert words(src2) == ["some", "words"]


def test_an_environment_without_arguments_keeps_all_its_words():
    facts.set_rows([row("tasks", setup(("parens", False)))])
    assert words("\\begin{abstract}\nAbstract words.\n\\end{abstract}") == ["abstract", "words"]


def test_a_wrong_row_cannot_hide_words_at_use():
    # the model claims {Key Idea} prints nothing; this call's text is words, so it stays in the count
    facts.set_rows([row("mybox", setup(("mandatory_braces", False)))])
    assert words("\\begin{mybox}{Key Idea} Text\\end{mybox}") == ["idea", "key", "text"]
    assert words("\\begin{mybox}{2} Text\\end{mybox}") == ["text"]                      # a count is the claim's case


def test_a_local_environment_is_never_read_from_the_model():
    facts.set_rows([row("tasks", setup(("parens", False)), origin="local")])
    assert facts.setup_arg_envs() == {}
    assert "2" in words(TASKS)


def test_structural_environments_are_never_touched():
    facts.set_rows([row("figure", setup(("optional_brackets", False)), origin="latex-kernel")])
    assert facts.setup_arg_envs() == {}


def test_a_malformed_row_is_ignored():
    for bad in ([{"kind": "parens"}], [{"kind": "brackets", "prints": False}], "parens", [{"kind": "parens", "prints": "no"}],
                setup(*[("parens", False)] * 5)):
        facts.set_rows([row("tasks", bad)])
        assert facts.setup_arg_envs() == {}


def test_skip_stops_at_the_first_argument_that_prints_or_is_not_setup_shaped():
    facts.set_rows([row("fbox2", setup(("mandatory_braces", True), ("mandatory_braces", False))),
                    row("cnt", setup(("parens", False), ("mandatory_braces", False)))])
    s = "{Title}{2} Body"
    assert facts.skip_setup_args(s, 0, "fbox2") == 0            # the first prints: nothing after it is skipped
    s2 = "(2){3} Body"
    assert s2[facts.skip_setup_args(s2, 0, "cnt"):] == " Body"
    s3 = "(2){Words} Body"
    assert s3[facts.skip_setup_args(s3, 0, "cnt"):] == "{Words} Body"
    s4 = "(2) Body {x}"
    assert s4[facts.skip_setup_args(s4, 0, "cnt"):] == " Body {x}"   # a mandatory form that does not follow ends the reading


def test_math_tokens_of_a_display_environment_are_byte_for_byte_as_before():
    f = "\\begin{IEEEeqnarray}{rCl} x &=& y \\end{IEEEeqnarray}"
    facts.set_rows([row("IEEEeqnarray", None, role="math_display", numbering="rows")])
    a = formula_symbols._drop_display_env_args(f)
    facts.set_rows([row("IEEEeqnarray", setup(("mandatory_braces", False)), role="math_display", numbering="rows")])
    assert formula_symbols._drop_display_env_args(f) == a == "\\begin{IEEEeqnarray} x &=& y \\end{IEEEeqnarray}"


def test_the_display_environment_drop_generalises_to_a_declared_environment():
    f = "\\begin{casesx}(2) a \\end{casesx}"
    assert formula_symbols._drop_display_env_args(f) == f
    facts.set_rows([row("casesx", setup(("parens", False)))])
    assert formula_symbols._drop_display_env_args(f) == "\\begin{casesx} a \\end{casesx}"


# ------------------------------------------------------------------ the words check of body_raw
def _problems(source, value, action="xml"):
    return body.decision_problems(source, value, action)


GOOD_XML = "<list><list-item><p>First task</p></list-item><list-item><p>Second task</p></list-item></list>"


def test_body_raw_refused_every_reply_before_and_accepts_the_right_one_now():
    assert any("words lost" in p for p in _problems(TASKS, GOOD_XML))             # the dropped `2`: the $0.30 loop
    kept = GOOD_XML.replace("First", "(2) First")                                 # keeping it printed a stray "(2)"
    facts.set_rows([row("tasks", setup(("parens", False)), role="list", base="enumerate", package="tasks")])
    assert _problems(TASKS, GOOD_XML) == []
    assert any("extra words" in p for p in _problems(TASKS, kept))                 # a stray "(2)" in the reply is refused now


def test_real_lost_words_are_still_refused_with_the_row():
    facts.set_rows([row("tasks", setup(("parens", False)), role="list", base="enumerate", package="tasks")])
    lost = GOOD_XML.replace("First task", "")
    assert any("words lost" in p for p in _problems(TASKS, lost))
    assert any("cannot drop" in p for p in _problems(TASKS, "", "drop"))


def test_a_wrongly_declared_word_argument_still_loses_words_in_the_check():
    facts.set_rows([row("mybox", setup(("mandatory_braces", False)))])
    src = "\\begin{mybox}{Key Idea} Some text\\end{mybox}"
    assert any("words lost" in p for p in _problems(src, "<p>Some text</p>"))


# ------------------------------------------------------------------ strip_setup_args / the walker's raw node
def test_strip_removes_only_verified_non_printing_arguments():
    facts.set_rows([row("tasks", setup(("parens", False)), role="list"), row("mybox", setup(("mandatory_braces", False)))])
    out, removed = facts.strip_setup_args("A\n" + TASKS + "\n\\begin{mybox}{Key Idea} T\\end{mybox} \\begin{tasks}(3)\\task x\\end{tasks}")
    assert out == ("A\n\\begin{tasks}\n\\task First task\n\\task Second task\n\\end{tasks}\n"
                   "\\begin{mybox}{Key Idea} T\\end{mybox} \\begin{tasks}\\task x\\end{tasks}")
    assert removed == [{"env": "tasks", "text": "(2)"}, {"env": "tasks", "text": "(3)"}]
    facts.clear()
    assert facts.strip_setup_args(TASKS) == (TASKS, [])


@pandoc
def test_the_walker_hands_the_model_the_node_without_the_count():
    from src.pandoc_ast import parse_latex

    def raw_texts():
        ctx = jats_walk.Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={})
        res = jats_walk.WalkResult()
        jats_walk.Walker(ctx, res).body(parse_latex("\\documentclass{article}\\begin{document}\nBefore.\n\n" + TASKS
                                                    + "\n\nAfter.\n\\end{document}")["blocks"])
        return [r["text"] for r in res.raw if "tasks" in r["text"]]

    assert raw_texts() == [TASKS]
    facts.set_rows([row("tasks", setup(("parens", False)), role="list", base="enumerate", package="tasks")])
    assert raw_texts() == ["\\begin{tasks}\n\\task First task\n\\task Second task\n\\end{tasks}"]


@pandoc
def test_a_decision_stored_for_the_node_as_written_is_still_found():
    from src.pandoc_ast import parse_latex
    facts.set_rows([row("tasks", setup(("parens", False)), role="list", base="enumerate", package="tasks")])
    old = jats_walk.raw_key("block", "latex", TASKS)
    ctx = jats_walk.Context(tokens={}, formulas={}, ref_ids={}, image_names={},
                            raw_decisions={old: {"action": "xml", "value": GOOD_XML}})
    res = jats_walk.WalkResult()
    xml = jats_walk.Walker(ctx, res).body(parse_latex("\\documentclass{article}\\begin{document}\n" + TASKS
                                                      + "\n\\end{document}")["blocks"])
    assert "First task" in xml and res.raw == []
