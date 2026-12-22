r"""Definitions with arguments in the typeset view (REVIEW_2026-12-14 section 13, items b1, b2, b3).

pandoc expands `\newenvironment{myfig}[1][h]{..}{..}` and the xparse `\NewDocumentEnvironment` / `\NewDocumentCommand` itself, so
the XML holds what they print; the source readers used to leave them as written (an environment with arguments was
not expanded, xparse was not read), so a float, a word or a footnote they hold was invisible to the counters and to the
inventory. `src/typeset.py` now expands them:

  * argument specs m, o, O{d}, s, t<c>, d<l><r>, D<l><r>{d}, r<l><r>, R<l><r>{d} (and the `+` / `!` prefixes); a spec it
    does not know (e, E, g, G, u, v, b) leaves the definition unexpanded and logs one stderr line;
  * `\newenvironment{x}[n][d]`: the first argument is optional with default d, the begin AND end code see the arguments;
  * `\IfValueTF`, `\IfNoValueTF`, `\IfBooleanTF` (and T / F) are decided from the arguments;
  * identity: a paper without such definitions reads byte for byte as before.

`footnote_label_plan` reads the same view (b3). All offline, no model."""
from __future__ import annotations

import io
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import facts, typeset  # noqa: E402
from src.float_counters import footnote_label_plan, match_caption, source_counters  # noqa: E402
from src.texutil import split_document  # noqa: E402
from test_typeset import build, doc, printed  # noqa: E402


def setUpModule():
    facts.clear()
    typeset.register_digest(None)


def body_of(tex: str) -> str:
    return split_document(printed(tex))[1]


def quiet(fn, *a, **k):
    err = io.StringIO()
    with redirect_stderr(err):
        out = fn(*a, **k)
    return out, err.getvalue()


class Spec(unittest.TestCase):
    def test_the_common_specs_are_read(self):
        self.assertEqual(typeset.parse_arg_spec("m"), (("m",),))
        self.assertEqual(typeset.parse_arg_spec("m o"), (("m",), ("o", None)))
        self.assertEqual(typeset.parse_arg_spec("O{h} +m"), (("o", "h"), ("m",)))
        self.assertEqual(typeset.parse_arg_spec("s!m"), (("s",), ("m",)))
        self.assertEqual(typeset.parse_arg_spec("t+ m"), (("t", "+"), ("m",)))
        self.assertEqual(typeset.parse_arg_spec("d() D<>{x} r[] R(){y}"),
                         (("d", "(", ")", None), ("d", "<", ">", "x"), ("r", "[", "]", None), ("r", "(", ")", "y")))
        self.assertEqual(typeset.parse_arg_spec(""), ())

    def test_what_is_not_read_is_none(self):
        for spec in ("e{^_}", "E{^_}{a}", "g", "G{x}", "u{.}", "v", "b", "O", "d", "t", "d{}x"):
            self.assertIsNone(typeset.parse_arg_spec(spec), spec)

    def test_arguments_are_read_by_the_spec(self):
        spec = typeset.parse_arg_spec("m o s")
        self.assertEqual(typeset.read_spec_args("{a}[b]*rest", 0, spec), (["a", "b", typeset.BOOL_TRUE], 7))
        self.assertEqual(typeset.read_spec_args("{a}rest", 0, spec), (["a", typeset.NO_VALUE, typeset.BOOL_FALSE], 3))
        self.assertIsNone(typeset.read_spec_args("", 0, spec))                       # a required argument is missing
        self.assertEqual(typeset.read_spec_args("x", 0, typeset.parse_arg_spec("m"))[0], ["x"])   # one token is an argument
        spec = typeset.parse_arg_spec("D(){def} r<>")
        self.assertEqual(typeset.read_spec_args("(p{)}q)<z>", 0, spec), (["p{)}q", "z"], 10))   # a brace group hides the delimiter
        self.assertEqual(typeset.read_spec_args("<z>", 0, spec)[0], ["def", "z"])
        self.assertIsNone(typeset.read_spec_args("(p)", 0, spec))                    # r<> required and absent

    def test_the_conditions_are_decided_from_the_arguments(self):
        f = typeset._filled
        self.assertEqual(f(r"\IfValueTF{#1}{yes}{no}", ["x"]), "yes")
        self.assertEqual(f(r"\IfValueTF{#1}{yes}{no}", [typeset.NO_VALUE]), "no")
        self.assertEqual(f(r"a\IfValueT{#1}{ [#1]}b", [typeset.NO_VALUE]), "ab")
        self.assertEqual(f(r"\IfNoValueTF{#1}{none}{some}", [typeset.NO_VALUE]), "none")
        self.assertEqual(f(r"\IfNoValueF{#1}{some}", ["z"]), "some")
        self.assertEqual(f(r"\IfBooleanTF{#1}{star}{plain}", [typeset.BOOL_TRUE]), "star")
        self.assertEqual(f(r"\IfBooleanT{#1}{star}", [typeset.BOOL_FALSE]), "")
        self.assertEqual(f(r"\IfValueTF{#2}{yes}{no}", ["x"]), r"\IfValueTF{#2}{yes}{no}")   # not settled: as written


class Commands(unittest.TestCase):
    DEFS = (r"\usepackage{xparse}"
            r"\NewDocumentCommand{\hello}{m o}{Hello #1\IfValueT{#2}{ (#2)}}"
            r"\NewDocumentCommand{\fig}{O{.5} m +m}{\begin{figure}\includegraphics[width=#1\linewidth]{#2}\caption{#3}\end{figure}}"
            r"\DeclareDocumentCommand{\maybe}{s m}{\IfBooleanTF{#1}{Starred}{Plain} #2}")

    def test_an_xparse_command_is_expanded_with_its_optional_arguments(self):
        out = body_of(doc(defs=self.DEFS, body=r"\hello{World}[x] and \hello{Y}. \maybe*{a} \maybe{b}"))
        self.assertEqual(out.strip(), "Hello World (x) and Hello Y. Starred a Plain b")

    def test_a_default_optional_argument_and_a_float(self):
        out = body_of(doc(defs=self.DEFS, body=r"\fig{a.png}{First caption.} \fig[.9]{b.png}{Second caption.}"))
        self.assertIn(r"\includegraphics[width=.5\linewidth]{a.png}", out)
        self.assertIn(r"\includegraphics[width=.9\linewidth]{b.png}", out)
        self.assertEqual(out.count(r"\begin{figure}"), 2)

    def test_the_readers_count_what_the_command_prints(self):
        inv = build(doc(defs=self.DEFS, body=r"\hello{World}[x] \fig{a.png}{A caption here.}"))
        self.assertEqual(inv["graphics"], ["a.png"])
        self.assertEqual(inv["figures"], 1)
        self.assertEqual(inv["words"].get("hello"), 1)
        self.assertNotIn("png", inv["words"])

    def test_a_call_whose_arguments_cannot_be_read_stays(self):
        out = body_of(doc(defs=self.DEFS, body=r"\hello"))
        self.assertEqual(out.strip(), r"\hello")

    def test_a_formula_is_shielded_a_call_around_one_expands(self):
        out = body_of(doc(defs=self.DEFS, body=r"$\hello{x}$ and \hello{$y$}"))
        self.assertEqual(out.strip(), r"$\hello{x}$ and Hello $y$")

    def test_a_definition_in_the_body_is_not_content_and_a_provide_never_overrides(self):
        tex = doc(defs=r"\usepackage{xparse}\NewDocumentCommand{\a}{}{Original}",
                  body=r"\ProvideDocumentCommand{\a}{}{Second}\NewDocumentCommand{\b}{m}{B(#1)}\a \b{x}")
        out = body_of(tex)
        self.assertEqual(out.strip(), "Original B(x)")
        self.assertNotIn("Second", out)

    def test_renew_restyles_and_is_not_read(self):
        tex = doc(defs=r"\RenewDocumentCommand{\abstractname}{}{Summary words}", body=r"\abstractname")
        self.assertIs(printed(tex), tex)

    def test_a_restyling_xparse_command_is_left_alone(self):
        tex = doc(defs=r"\NewDocumentCommand{\bold}{m}{\textbf{#1}}", body=r"A \bold{word}")
        self.assertIs(printed(tex), tex)

    def test_a_command_calling_another_prints_too(self):
        defs = (r"\NewDocumentCommand{\inner}{m}{\includegraphics{#1}}"
                r"\newcommand{\outer}[1]{\inner{#1.pdf}}\NewDocumentCommand{\top}{m}{\outer{#1}}")
        inv = build(doc(defs=defs, body=r"\top{a}"))
        self.assertEqual(inv["graphics"], ["a.pdf"])

    def test_the_digest_sets_a_name_aside_or_rewrites_it(self):
        tex = doc(defs=r"\NewDocumentCommand{\hello}{m}{Hello #1}", body=r"\hello{x}")
        try:
            typeset.register_digest({"not_expanded": [{"name": "hello", "reason": "NAME_DENY"}]})
            self.assertIs(printed(tex), tex)
            typeset.register_digest({"complex_macros": ["hello"]})
            self.assertIs(printed(tex), tex)
            typeset.register_digest({"model_macros": [{"name": "hello", "nargs": 1, "body": "Hi #1", "source": r"\NewDocumentCommand{\hello}{m}{Hi #1}"}]})
            self.assertEqual(body_of(tex).strip(), "Hi x")
        finally:
            typeset.register_digest(None)

    def test_a_model_citation_role_is_never_expanded(self):
        tex = doc(defs=r"\NewDocumentCommand{\see}{m}{see \cite{#1}}", body=r"\see{k}")
        facts.clear()
        self.assertIsNot(printed(tex), tex)
        facts.set_rows([{"name": "see", "what": "command", "role": "citation", "origin": "local", "cite_form": "paren", "key_arg": 1}])
        try:
            self.assertIs(printed(tex), tex)
        finally:
            facts.clear()


class Environments(unittest.TestCase):
    DEFS = (r"\usepackage{xparse}"
            r"\NewDocumentEnvironment{xfig}{O{h} m}{\begin{figure}[#1]\centering}{\caption{#2}\end{figure}}"
            r"\newenvironment{myfig}[1][t]{\begin{figure}[#1]\centering}{\end{figure}}"
            r"\newenvironment{twoarg}[2]{\begin{figure}\caption{#1}\label{#2}}{\end{figure}}")

    def test_xparse_environment_with_arguments_used_in_begin_and_end(self):
        out = body_of(doc(defs=self.DEFS, body=r"\begin{xfig}[b]{Capt}\includegraphics{a.png}\end{xfig}"
                                               r"\begin{xfig}{Second}\includegraphics{b.png}\end{xfig}"))
        self.assertIn(r"{\begin{figure}[b]\centering\includegraphics{a.png}\caption{Capt}\end{figure}}", out)
        self.assertIn(r"{\begin{figure}[h]\centering\includegraphics{b.png}\caption{Second}\end{figure}}", out)

    def test_newenvironment_with_a_default_optional_argument(self):
        out = body_of(doc(defs=self.DEFS, body=r"\begin{myfig}\includegraphics{c.png}\end{myfig}"
                                               r"\begin{myfig}[p]\includegraphics{d.png}\end{myfig}"))
        self.assertIn(r"{\begin{figure}[t]\centering\includegraphics{c.png}\end{figure}}", out)
        self.assertIn(r"{\begin{figure}[p]\centering\includegraphics{d.png}\end{figure}}", out)

    def test_newenvironment_with_mandatory_arguments_only(self):
        out = body_of(doc(defs=self.DEFS, body=r"\begin{twoarg}{One}{fig:x}body\end{twoarg}"))
        self.assertEqual(out.strip(), r"{\begin{figure}\caption{One}\label{fig:x}body\end{figure}}")

    def test_environments_of_one_name_nest_as_a_stack(self):
        defs = r"\newenvironment{box}[1]{\par\textbf{Open #1.}}{\par Close.}"
        out = body_of(doc(defs=defs, body=r"\begin{box}{A}x\begin{box}{B}y\end{box}z\end{box}"))
        self.assertEqual(out.count("Open A."), 1)
        self.assertEqual(out.count("Open B."), 1)
        self.assertEqual(out.count("Close."), 2)

    def test_xparse_end_code_sees_its_own_begin_arguments(self):
        defs = r"\NewDocumentEnvironment{tag}{m}{\textbf{Open #1.}}{\textbf{Close #1.}}"
        out = body_of(doc(defs=defs, body=r"\begin{tag}{A}x\begin{tag}{B}y\end{tag}z\end{tag}"))
        self.assertEqual(out.strip(), r"{\textbf{Open A.}x{\textbf{Open B.}y\textbf{Close B.}}z\textbf{Close A.}}")

    def test_an_environment_with_arguments_prints_what_the_begin_code_prints(self):
        inv = build(doc(defs=r"\newenvironment{withargs}[1]{\emph{Heading #1.}}{}", body=r"\begin{withargs}{T}y\end{withargs}"))
        self.assertEqual(inv["words"].get("heading"), 1)
        self.assertEqual(inv["words"].get("t"), 1)      # the argument is printed once, by the begin code

    def test_an_environment_that_only_passes_its_argument_on_is_left_alone(self):
        tex = doc(defs=r"\newenvironment{wrap}[1]{\begin{center}\textbf{#1}}{\end{center}}", body=r"\begin{wrap}{Title}x\end{wrap}")
        self.assertIs(printed(tex), tex)

    def test_identity_without_definitions_with_arguments(self):
        tex = doc(defs=r"\newenvironment{plain}{\begin{figure}}{\end{figure}}\newcommand{\bold}[1]{\textbf{#1}}",
                  body=r"\begin{plain}\caption{x}\end{plain} \bold{y}")
        self.assertIn(r"{\begin{figure}", body_of(tex))       # the argument-less environment: the old path, unchanged
        tex2 = doc(defs=r"\newenvironment{myq}{\begin{quote}}{\end{quote}}", body="text")
        self.assertIs(printed(tex2), tex2)

    def test_an_environment_with_defining_code_is_left_alone(self):
        tex = doc(defs=r"\newenvironment{defs}[1]{\newcommand{\q}{#1}\begin{figure}}{\end{figure}}", body=r"\begin{defs}{a}\caption{c}\end{defs}")
        self.assertIs(printed(tex), tex)

    def test_an_unread_spec_is_logged_once_and_left_unexpanded(self):
        defs = r"\NewDocumentEnvironment{efig}{e{^_}}{\begin{figure}}{\end{figure}}\NewDocumentCommand{\ecmd}{e{^}}{Words #1}"
        tex = doc(defs=defs, body=r"\begin{efig}\caption{c}\end{efig}\ecmd{x}")
        facts._LOGGED.clear()
        out, err = quiet(printed, tex)
        self.assertEqual(out, tex)
        self.assertEqual(err.count("xparse argument spec"), 2)
        out2, err2 = quiet(printed, tex)
        self.assertEqual(err2, "")                      # once per message

    def test_a_begin_whose_arguments_cannot_be_read_is_left_with_its_end(self):
        defs = r"\newenvironment{twoarg}[2]{\begin{figure}\caption{#1}}{\end{figure}}"
        out = body_of(doc(defs=defs, body=r"\begin{twoarg}"))
        self.assertEqual(out.strip(), r"\begin{twoarg}")

    def test_the_digest_rows_with_arguments_are_expanded_too(self):
        tex = doc(defs="", body=r"\begin{wrapped}{Sub}x\end{wrapped}")
        try:
            typeset.register_digest({"environments": [{"name": "wrapped", "nargs": 1, "begin": r"\par\textbf{Digest #1.}",
                                                       "end": r"\par", "source": r"\newenvironment{wrapped}[1]{..}{..}", "simple": True}]})
            out = body_of(tex)
        finally:
            typeset.register_digest(None)
        self.assertIn("Digest Sub.", out)


class FloatsAndFootnotes(unittest.TestCase):
    DEFS = Environments.DEFS

    def test_the_float_counters_count_floats_made_by_environments_with_arguments(self):
        body = (r"\begin{xfig}[b]{First caption words}\includegraphics{a.png}\end{xfig}"
                r"\begin{myfig}\includegraphics{c.png}\caption{Second caption words}\end{myfig}"
                r"\begin{myfig}[p]\includegraphics{d.png}\caption{Third caption words}\end{myfig}"
                r"\begin{figure}\caption{Fourth plain caption}\end{figure}")
        c = source_counters(doc(defs=self.DEFS, body=body))
        self.assertEqual(c.figure_numbers, ["1", "2", "3", "4"])
        self.assertEqual(match_caption(c, "Third caption words.").number, "3")
        self.assertEqual(match_caption(c, "First caption words.").number, "1")

    def test_a_footnote_inside_a_macro_or_environment_is_a_numbered_note(self):
        tex = ("\\documentclass{article}\n\\newcommand{\\note}[1]{\\footnote{#1}}\n"
               "\\newenvironment{aside}[1]{\\par\\emph{#1}\\footnote{Aside note.}}{\\par}\n"
               "\\renewcommand\\thefootnote{\\alph{footnote}}\n"
               "\\begin{document}\\maketitle\nFirst\\footnote{plain one} then \\note{macro note} and "
               "\\begin{aside}{Head}x\\end{aside} last\\footnote{plain two}.\n\\end{document}")
        plan = footnote_label_plan(tex)
        self.assertEqual(plan.main_labels, ["a", "b", "c", "d"])      # the written source holds only two of them
        self.assertEqual(plan.style_after, "alph")

    def test_a_paper_without_such_macros_has_the_plan_it_had(self):
        tex = ("\\documentclass{article}\\begin{document}\\maketitle A\\footnote{one} B\\footnote{two}\\end{document}")
        self.assertEqual(footnote_label_plan(tex).main_labels, ["1", "2"])


if __name__ == "__main__":
    unittest.main()


class XparseInNormalize(unittest.TestCase):
    """Found on the first paid simxparse run: the digest's `model_macros` row of an xparse command says nargs 0 (the spec is in
    `arg_spec`); it replaced the typeset view's XMacro and normalize expanded `\\xfigbox` with no arguments (`#2` left in the
    float, the arguments printed after it), pandoc failed at `body`."""

    DEFS = r"\NewDocumentCommand{\xfigbox}{s m m m}{\begin{figure}[h]\includegraphics{#2}\caption{#3}\label{#4}\end{figure}}"

    def test_digest_rows_with_an_arg_spec_do_not_make_a_macro(self):
        row = {"name": "xfigbox", "kind": "NewDocumentCommand", "nargs": 0, "default": None, "arg_spec": "s m m m",
               "body": r"\begin{figure}\caption{#3}\end{figure}", "source": self.DEFS}
        table = typeset.apply_digest_macros({}, {"model_macros": [row], "macro_table": [row], "not_readable_by_code": ["xfigbox"]})
        self.assertEqual(table, {})

    def test_normalize_expands_a_float_xparse_command_with_its_label_token(self):
        import normalize
        normalize.XPARSE_COMMANDS.clear()
        normalize.XPARSE_COMMANDS.update(typeset.xparse_definitions(self.DEFS)[0])
        try:
            out = normalize.expand_xparse_float_macros(r"\xfigbox{a.png}{One.}{fig:a} \xfigbox*{b.png}{Two.}{fig:b}")
        finally:
            normalize.XPARSE_COMMANDS.clear()
        self.assertNotIn("#", out)
        self.assertEqual(out.count(r"\label{fig:"), 2)
        self.assertIn(r"\caption{Two.}", out)
        self.assertNotIn("xfigbox", out)
