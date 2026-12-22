r"""The source as a typesetter prints it (src/typeset.py): a paper's own macros and environments that PRINT or ADD
content are expanded by the source readers (inventory words / formulas / graphics, the order and graphics checks),
the way normalize expands them.

The defect (simulation paper 1406.2661v1_simgraph): \newcommand{\myfig}[2]{\includegraphics[width=#1\linewidth]{#2}},
\newenvironment{proofsketch}{..\emph{Proof sketch.}..}{\hfill$\square$\par} and \newenvironment{thanksblock}{..} print a
graphic, words and a formula that the written call sites never show. Everything here is offline.
"""
from __future__ import annotations

import io
import re
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import inventory  # noqa: E402
from src import facts, typeset  # noqa: E402
from src.integrity import check_graphics, source_graphics, source_numbered_rows, _body_main_order_deletions  # noqa: E402
from src.texutil import collect_environments, collect_macros, expand_environments, scan_math, tex_words  # noqa: E402

DEFS = r"""\newcommand{\myfig}[2]{\includegraphics[width=#1\linewidth]{#2}}
\newenvironment{proofsketch}{\par\noindent\emph{Proof sketch.}\ }{\hfill$\square$\par}
\newenvironment{thanksblock}{\par\noindent\textbf{Thanks.}\ }{\par}
"""
BODY = r"""
\begin{figure}[h]
\myfig{.4}{trans.png}
\caption{Probe figure.}
\end{figure}
\begin{proofsketch}
By construction.
\end{proofsketch}
\begin{thanksblock}
We thank the reviewers.
\end{thanksblock}
"""


def doc(defs: str = DEFS, body: str = BODY) -> str:
    return "\\documentclass{article}\n" + defs + "\\begin{document}\n" + body + "\\end{document}\n"


def build(tex: str, keep_facts: bool = False) -> dict:
    """inventory.build on a one-file paper. keep_facts: the rows the test set stay (build would re-register from disk)."""
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "main_flat.tex").write_text(tex, encoding="utf-8")
        with mock.patch.object(inventory, "stage_dir", lambda *a, **k: Path(d)):
            if keep_facts:
                with mock.patch.object(inventory, "register_facts", lambda pid: None):
                    return inventory.build("x")
            return inventory.build("x")


def printed(tex: str) -> str:
    return typeset.printed_flat(tex)


def setUpModule():
    facts.clear()
    typeset.register_digest(None)


class Prints(unittest.TestCase):
    def test_what_a_definition_prints(self):
        for code in (r"\textbf{Thanks.}", r"\emph{Proof sketch.}", r"$\square$", r"\includegraphics[width=#1]{#2}",
                     r"\footnote{#1}", r"\cite{#1}", r"\begin{equation}#1\end{equation}", "doi: #1"):
            self.assertTrue(typeset.prints_content(code), code)
        for code in (r"\textbf{#1}", r"\subsection{#1}", r"\hskip 0.9em plus 0.3em minus 0.3em",
                     r"\medskip\noindent{\bfseries\ignorespaces #1.}\hskip 0.9em plus 0.3em minus 0.3em",
                     r"\label{#1}", r"\textcolor{red}{#1}", r"\mathbf{#1}", ""):
            self.assertFalse(typeset.prints_content(code), code)


class Expansion(unittest.TestCase):
    def test_the_simgraph_defect_inventory(self):
        inv = build(doc())
        self.assertEqual(inv["graphics"], ["trans.png"])
        for gone in ("png", "trans"):          # the file name is not printed words
            self.assertNotIn(gone, inv["words"])
        for shown in ("sketch", "thanks", "proof"):
            self.assertIn(shown, inv["words"])
        self.assertEqual(inv["inline_math"], [r"\square"])  # the end code's $\square$ prints at the use
        self.assertEqual(inv["figures"], 1)

    def test_unused_definitions_print_nothing(self):
        inv = build(doc(body="Just a sentence."))
        self.assertEqual(inv["graphics"], [])
        self.assertEqual(inv["inline_math"], [])
        self.assertNotIn("sketch", inv["words"])
        self.assertNotIn("thanks", inv["words"])

    def test_definition_sites_are_never_content(self):
        # defined in the body, used once: the definition text is not counted, the use is
        tex = doc(defs="", body=DEFS + "\n\\begin{proofsketch}x\\end{proofsketch}\n")
        inv = build(tex)
        self.assertEqual(inv["words"].get("sketch"), 1)
        self.assertEqual(inv["words"].get("proof"), 1)
        self.assertEqual(inv["inline_math"], [r"\square"])
        self.assertNotIn("thanks", inv["words"])

    def test_identity_without_content_macros(self):
        tex = doc(defs=r"\newcommand{\vect}[1]{\mathbf{#1}}\newcommand{\bold}[1]{\textbf{#1}}"
                       r"\newenvironment{myq}{\begin{quote}}{\end{quote}}",
                  body="Some \\bold{text} and $\\vect{x}$ \\begin{myq}quoted\\end{myq}.")
        self.assertIs(printed(tex), tex)

    def test_a_restyling_macro_counts_its_argument_once(self):
        inv = build(doc(defs=r"\newcommand{\bold}[1]{\textbf{#1}}", body="a \\bold{word} b"))
        self.assertEqual(inv["words"], {"a": 1, "b": 1, "word": 1})

    def test_text_macro_is_counted_per_call(self):
        inv = build(doc(defs=r"\newcommand{\sys}{FooNet}", body=r"\sys{} beats \sys. Also \sys{}."))
        self.assertEqual(inv["words"].get("foonet"), 3)

    def test_nested_macro_and_environment(self):
        defs = (r"\newcommand{\inner}[1]{\includegraphics{#1}}\newcommand{\outer}[1]{\inner{#1.pdf}}"
                r"\newenvironment{wrap}{\begin{proofsketch}\myfig{.1}{w.png}}{\end{proofsketch}}"
                + DEFS)
        inv = build(doc(defs=defs, body=r"\outer{a} \begin{wrap}x\end{wrap}"))
        self.assertEqual(inv["graphics"], ["a.pdf", "w.png"])
        self.assertEqual(inv["words"].get("sketch"), 1)

    def test_optional_argument_and_star(self):
        defs = (r"\newcommand{\opt}[2][default]{\textbf{Note #1:} #2}" r"\newenvironment*{starred}{\emph{Title.}}{}"
                r"\newenvironment{withargs}[1]{\emph{Heading #1.}}{}")
        inv = build(doc(defs=defs, body=r"\opt{body} \opt[X]{more} \begin{starred}z\end{starred} \begin{withargs}{T}y\end{withargs}"))
        self.assertEqual(inv["words"].get("note"), 2)
        self.assertEqual(inv["words"].get("default"), 1)
        self.assertEqual(inv["words"].get("title"), 1)
        # an environment with arguments is expanded by the readers (pandoc expands it too: the XML holds "Heading T."):
        # the begin code prints "Heading", its argument is the word the call site gives
        self.assertEqual(inv["words"].get("heading"), 1)
        self.assertEqual(inv["words"].get("t"), 1)

    def test_renew_is_not_expanded(self):
        defs = (r"\renewenvironment{abstract}{\textbf{Abstract.}}{}" r"\newcommand{\a}{one}\renewcommand{\a}{two}")
        tex = doc(defs=defs, body=r"\begin{abstract}Text.\end{abstract}")
        inv = build(tex)
        self.assertNotIn("abstract", inv["words"])  # a restyled class environment is not content the author typed

    def test_providecommand_and_def(self):
        defs = (r"\providecommand{\pa}{Provided words}" r"\newcommand{\pb}{First}\providecommand{\pb}{Second}"
                r"\def\pc#1{Defined #1}")
        inv = build(doc(defs=defs, body=r"\pa \pb \pc{arg}"))
        self.assertEqual(inv["words"].get("provided"), 1)
        self.assertEqual(inv["words"].get("first"), 1)
        self.assertNotIn("second", inv["words"])   # \providecommand of a defined name has no effect
        self.assertEqual(inv["words"].get("defined"), 1)

    def test_environment_inside_environment(self):
        defs = DEFS + r"\newenvironment{outerenv}{\begin{thanksblock}Outer.}{\end{thanksblock}}"
        inv = build(doc(defs=defs, body=r"\begin{outerenv}x\end{outerenv}"))
        self.assertEqual(inv["words"].get("thanks"), 1)
        self.assertEqual(inv["words"].get("outer"), 1)

    def test_recursion_is_bounded(self):
        inv = build(doc(defs=r"\newcommand{\loop}{go \loop}", body=r"\loop"))
        self.assertGreaterEqual(inv["words"].get("go", 0), 1)

    def test_math_is_shielded(self):
        defs = r"\newcommand{\W}{\text{Wrons}}"
        inv = build(doc(defs=defs, body=r"The $\W$ and $$\W = 1$$ but \W{} in text."))
        self.assertEqual(inv["words"].get("wrons"), 1)          # only the text-mode call
        self.assertIn(r"\W", inv["inline_math"])                # the formula is counted as written

    def test_verbatim_is_not_expanded(self):
        body = "\\begin{verbatim}\n\\myfig{.4}{trans.png}\n\\end{verbatim}\n\\myfig{.4}{real.png}\n"
        inv = build(doc(body=body))
        self.assertEqual(inv["graphics"], ["real.png"])

    def test_heading_macro_is_the_structure_stages(self):
        defs = r"\newcommand{\ssec}[1]{\subsection{Appendix: #1}}"
        inv = build(doc(defs=defs, body=r"\ssec{Proofs} text"))
        self.assertEqual(inv["headings"], [])  # as before: structure/digest read heading macros, not this view
        tex = doc(defs=defs, body=r"\ssec{Proofs} text")
        self.assertIs(printed(tex), tex)

    def test_label_or_ref_key_alone_is_not_content(self):
        tex = doc(defs=r"\newcommand{\lab}[1]{\label{#1}}", body=r"\lab{sec:x} text")
        self.assertIs(printed(tex), tex)

    def test_citation_macro_is_content(self):
        inv = build(doc(defs=r"\newcommand{\cit}[1]{\cite{#1}}", body=r"as shown \cit{smith}.") )
        self.assertEqual(inv["cites"], ["smith"])
        self.assertNotIn("smith", inv["words"])

    def test_display_environment_wrapper_counts_a_formula(self):
        tex = doc(defs=r"\newenvironment{eqn}{\begin{equation}}{\end{equation}}", body=r"\begin{eqn}a=b\end{eqn}")
        inv = build(tex)
        self.assertEqual([d["tex"] for d in inv["display_math"]], ["a=b"])

    def test_defined_env_is_simple_only(self):
        envs = collect_environments(r"\newenvironment{x}[1][d]{a}{b}\newenvironment{y}{\def\q{1}}{}\newenvironment{z}{c}{d}")
        by = {e["name"]: e["simple"] for e in envs}
        self.assertEqual(by, {"x": False, "y": False, "z": True})
        self.assertEqual(expand_environments(r"\begin{y}t\end{y}", envs), r"\begin{y}t\end{y}")

    def test_shared_environment_reader_is_the_digest_one(self):
        import latex_digest
        src = DEFS + r"\renewenvironment{abstract}{A}{B}"
        self.assertEqual(latex_digest.code_environments(src), collect_environments(src))


class Readers(unittest.TestCase):
    """The integrity readers that re-read the source see the same text."""

    def test_source_graphics_order_includes_the_macro_image(self):
        tex = doc(body=r"\includegraphics{a.png}" + BODY + r"\includegraphics{b.png}")
        self.assertEqual([s for s, _ in source_graphics(tex)], ["a", "trans", "b"])

    def test_check_graphics_catches_a_lost_macro_image_and_passes_a_kept_one(self):
        tex = doc()
        XL = "http://www.w3.org/1999/xlink"

        def xml(*files):
            body = "".join(f'<graphic xlink:href="{f}"/>' for f in files)
            return etree.fromstring(f'<article xmlns:xlink="{XL}"><body><fig>{body}</fig></body></article>')
        self.assertTrue(check_graphics(xml("trans.png"), tex)["ok"])
        lost = check_graphics(xml(), tex)
        self.assertFalse(lost["ok"])
        self.assertIn("trans", lost["detail"])

    def test_numbered_rows_see_an_environment_wrapped_equation(self):
        tex = doc(defs=r"\newenvironment{eqn}{\begin{equation}}{\end{equation}}", body=r"\begin{eqn}a=b\end{eqn}")
        self.assertEqual(source_numbered_rows(tex), 1)

    def test_order_stream_contains_the_environment_words(self):
        xml_ok = etree.fromstring("<article><body><sec><title>T</title><p>Proof sketch. By construction. Thanks. We thank the reviewers.</p></sec></body></article>")
        tex = doc(body="\\section{T}\n\\begin{proofsketch}By construction.\\end{proofsketch}\n\\begin{thanksblock}We thank the reviewers.\\end{thanksblock}\n")
        self.assertEqual(_body_main_order_deletions(tex, xml_ok), (0, 0))
        # a word of the environment's own code that the XML lost is now an order deletion (it was invisible before)
        xml_lost = etree.fromstring("<article><body><sec><title>T</title><p>Proof By construction. Thanks. We thank the reviewers.</p></sec></body></article>")
        self.assertGreater(_body_main_order_deletions(tex, xml_lost)[0], 0)


class FactsRows(unittest.TestCase):
    def tearDown(self):
        facts.clear()

    def rows(self, *rows):
        facts.set_rows(list(rows))

    def test_local_graphic_row_agrees_with_the_definition(self):
        self.rows({"name": "myfig", "what": "command", "role": "graphic", "origin": "local", "file_arg": 2})
        err = io.StringIO()
        with redirect_stderr(err):
            inv = build(doc(), keep_facts=True)
        self.assertEqual(inv["graphics"], ["trans.png"])
        self.assertNotIn("facts: myfig", err.getvalue())

    def test_unreadable_definition_confirmed_by_code_is_counted(self):
        self.rows({"name": "xfig", "what": "command", "role": "graphic", "origin": "local", "file_arg": 2})
        defs = r"\NewDocumentCommand{\xfig}{m m}{\includegraphics[width=#1\linewidth]{#2}}"
        inv = build(doc(defs=defs, body=r"\xfig{.5}{x.png} words"), keep_facts=True)
        self.assertEqual(inv["graphics"], ["x.png"])
        self.assertNotIn("png", inv["words"])

    def test_model_graphic_row_without_a_definition_is_not_enough(self):
        self.rows({"name": "pkgfig", "what": "command", "role": "graphic", "origin": "package", "file_arg": 1})
        err = io.StringIO()
        with redirect_stderr(err):
            inv = build(doc(defs="", body=r"\pkgfig{x.png} words"), keep_facts=True)
        self.assertEqual(inv["graphics"], [])              # unknown defers: nothing is added on the model's word alone
        self.assertIn("facts: pkgfig model=graphic", err.getvalue())

    def test_graphic_row_whose_definition_shows_another_parameter_is_not_counted(self):
        self.rows({"name": "xfig", "what": "command", "role": "graphic", "origin": "local", "file_arg": 1})
        defs = r"\NewDocumentCommand{\xfig}{m m}{\includegraphics[width=#1\linewidth]{#2}}"
        err = io.StringIO()
        with redirect_stderr(err):
            inv = build(doc(defs=defs, body=r"\xfig{.5}{x.png}"), keep_facts=True)
        # code reads the definition itself (xparse commands are expanded): the image is the file the DEFINITION shows (#2),
        # the row's file_arg=1 is a disagreement that is logged, never the model's word for what is an image
        self.assertEqual(inv["graphics"], ["x.png"])
        self.assertIn("shows the file as #2", err.getvalue())

    def test_native_graphics_command_row_changes_nothing(self):
        self.rows({"name": "includegraphics", "what": "command", "role": "graphic", "origin": "package", "file_arg": 1})
        tex = doc(defs="", body=r"\includegraphics[width=3cm]{a.png}")
        self.assertIs(printed(tex), tex)

    def test_no_print_and_formatting_rows_never_hide_content(self):
        self.rows({"name": "proofsketch", "what": "environment", "role": "no_print", "origin": "local"},
                  {"name": "myfig", "what": "command", "role": "formatting", "origin": "local"})
        err = io.StringIO()
        with redirect_stderr(err):
            inv = build(doc(), keep_facts=True)
        self.assertEqual(inv["graphics"], ["trans.png"])
        self.assertIn("sketch", inv["words"])
        self.assertIn("facts: myfig model=formatting but its definition prints content", err.getvalue())

    def test_roles_that_agree_with_code_do_not_change_the_reading(self):
        self.rows({"name": "proofsketch", "what": "environment", "role": "proof", "origin": "local"},
                  {"name": "thanksblock", "what": "environment", "role": "back_block", "origin": "local", "part": "ack"},
                  {"name": "bold", "what": "command", "role": "formatting", "origin": "local"})
        defs = DEFS + r"\newcommand{\bold}[1]{\textbf{#1}}"
        with_facts = build(doc(defs=defs, body=BODY + r" \bold{x}"), keep_facts=True)
        facts.clear()
        without = build(doc(defs=defs, body=BODY + r" \bold{x}"), keep_facts=True)
        self.assertEqual(with_facts["words"], without["words"])
        self.assertEqual(with_facts["graphics"], without["graphics"])

    def test_structural_roles_are_never_expanded(self):
        defs = r"\newcommand{\who}[1]{Written by #1}\newcommand{\see}[1]{see \cite{#1}}"
        self.rows({"name": "who", "what": "command", "role": "front", "origin": "local", "part": "author", "content_arg": 1},
                  {"name": "see", "what": "command", "role": "citation", "origin": "local", "cite_form": "paren", "key_arg": 1})
        tex = doc(defs=defs, body=r"\who{A} \see{k}")
        self.assertIs(printed(tex), tex)
        facts.clear()
        self.assertIsNot(printed(tex), tex)  # without the rows code reads both definitions as printing


class DigestRules(unittest.TestCase):
    def test_normalize_and_the_readers_share_one_table_builder(self):
        import normalize
        self.assertIs(normalize.apply_digest_macros, typeset.apply_digest_macros)
        self.assertIs(normalize.model_macro, typeset.model_macro)
        self.assertIs(normalize.expand_environments, expand_environments)

    def test_digest_not_expanded_and_model_macros(self):
        macros = collect_macros(r"\newcommand{\a}{one}\newcommand{\b}{two}\newcommand{\c}{three}")[0]
        digest = {"complex_macros": ["c"], "not_expanded": [{"name": "b", "reason": "NAME_DENY"}],
                  "model_macros": [{"name": "d", "nargs": 0, "body": "four", "source": r"\NewDocumentCommand{\d}{}{four}"}]}
        typeset.apply_digest_macros(macros, digest)
        self.assertEqual(sorted(macros), ["a", "d"])

    def test_registered_digest_changes_the_flat_reading(self):
        tex = doc(defs=r"\newcommand{\a}{one}", body=r"\a and \a")
        try:
            self.assertEqual(tex_words(printed(tex).split("\\begin{document}")[1])["one"], 2)
            typeset.register_digest({"not_expanded": [{"name": "a", "reason": "heading_commands row"}]})
            self.assertIs(printed(tex), tex)
        finally:
            typeset.register_digest(None)


if __name__ == "__main__":
    unittest.main()
