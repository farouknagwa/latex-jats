"""Tests for P10c A-D in scripts/latex_digest.py ($0, no model)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

from google.genai._transformers import t_schema
from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from latex_digest import (  # noqa: E402
    DigestMacrosReply,
    DigestReply,
    DigestStale,
    EnvDef,
    HeadingCommand,
    MacroDef,
    NonHeadingCommand,
    SCHEMA_VERSION,
    check_non_heading_row,
    heading_coverage_info_rows,
    heading_coverage_problems,
    locate_all,
    reached_names,
    required_sites,
    reuse_ok,
)

APPENDIX_SRC = r"\renewcommand{\appendix}{\setcounter{section}{0}\def\section{Y}}"
FOO_SRC = r"\def\foo{\section*{X}}"
TOPIC_SRC = r"\providecommand{\topic}[2][]{\section{#2}}"
TOC_SRC = r"\newcommand{\mytoc}{\section*{Contents}\@starttoc{toc}}"


class TestReachedNames(unittest.TestCase):
    def test_body_call_is_a_seed(self):
        flat = r"\documentclass{article}\newcommand{\foo}{x}\begin{document}\foo\end{document}"
        macros = [MacroDef(name="foo", kind="newcommand", nargs=0, body="x",
                           source=r"\newcommand{\foo}{x}", location="main_flat.tex preamble")]
        self.assertIn("foo", reached_names(flat, {}, set(), macros, [], [], {}))

    def test_chain_body_a_reaches_b(self):
        flat = (
            r"\documentclass{article}"
            r"\newcommand{\a}[1]{\b{#1}}"
            r"\newcommand{\b}[1]{\subsubsection*{#1}}"
            r"\begin{document}\a{T}\end{document}"
        )
        macros = [
            MacroDef(name="a", kind="newcommand", nargs=1, body=r"\b{#1}",
                     source=r"\newcommand{\a}[1]{\b{#1}}"),
            MacroDef(name="b", kind="newcommand", nargs=1, body=r"\subsubsection*{#1}",
                     source=r"\newcommand{\b}[1]{\subsubsection*{#1}}"),
        ]
        R = reached_names(flat, {}, set(), macros, [], [], {})
        self.assertIn("a", R)
        self.assertIn("b", R)

    def test_begin_X_reaches_X_and_end_X_reaches_endX(self):
        flat = (
            r"\documentclass{article}\newenvironment{X}{B}{E}"
            r"\begin{document}\begin{X}z\end{X}\end{document}"
        )
        envs = [EnvDef(name="X", begin="B", end="E", source=r"\newenvironment{X}{B}{E}")]
        R = reached_names(flat, {}, set(), [], [], envs, {})
        self.assertIn("X", R)
        self.assertIn("endX", R)

    def test_atbegindocument_is_a_seed(self):
        flat = (
            r"\documentclass{article}\newcommand{\c}{x}\AtBeginDocument{\c}"
            r"\begin{document}hi\end{document}"
        )
        macros = [MacroDef(name="c", kind="newcommand", nargs=0, body="x",
                           source=r"\newcommand{\c}{x}")]
        self.assertIn("c", reached_names(flat, {}, set(), macros, [], [], {}))

    def test_definition_in_the_body_is_not_a_call(self):
        flat = r"\documentclass{article}\begin{document}\newcommand{\foo}{\section{X}}\end{document}"
        macros = [MacroDef(name="foo", kind="newcommand", nargs=0, body=r"\section{X}",
                           source=r"\newcommand{\foo}{\section{X}}", location="main_flat.tex body")]
        R = reached_names(flat, {}, set(), macros, [], [], {})
        self.assertNotIn("foo", R)

    def test_heading_like_def_in_loaded_local_never_called_is_not_reached(self):
        local = {"foo.cls": FOO_SRC}
        flat = r"\documentclass{foo}\begin{document}hi\end{document}"
        macros = [MacroDef(name="foo", kind="def", nargs=0, body=r"\section*{X}",
                           source=FOO_SRC, location="foo.cls")]
        R = reached_names(flat, local, {"foo"}, macros, [], [], {})
        self.assertNotIn("foo", R)

    def test_not_compiled_and_unloaded_files_are_never_seeds(self):
        local = {"extra.sty": r"\AtBeginDocument{\secret}"}
        flat = r"\documentclass{article}\begin{document}hi\end{document}"
        R = reached_names(flat, local, set(), [], [], [], {})
        self.assertNotIn("secret", R)
        loaded = {"pkg.sty": r"\AtBeginDocument{\frompkg}"}
        flat2 = r"\documentclass{article}\usepackage{pkg}\begin{document}hi\end{document}"
        self.assertIn("frompkg", reached_names(flat2, loaded, {"pkg"}, [], [], [], {}))


class TestHeadingCoverageReached(unittest.TestCase):
    def test_unreached_cls_def_is_info_not_a_problem(self):
        local = {"foo.cls": FOO_SRC}
        flat = r"\documentclass{foo}\begin{document}hi\end{document}"
        m = MacroDef(name="foo", kind="def", nargs=0, body=r"\section*{X}",
                     source=FOO_SRC, location="foo.cls")
        req, _ = required_sites(flat, local, {"foo"})
        R = reached_names(flat, local, {"foo"}, [m], [], [], {})
        self.assertEqual(heading_coverage_problems([m], [], required=req, reached=R), [])
        info = heading_coverage_info_rows([m], [], required=req, reached=R)
        self.assertEqual(len(info), 1)
        self.assertEqual(info[0]["name"], "foo")
        self.assertEqual(info[0]["reached"], False)
        self.assertEqual(info[0]["expands_to"], "section")
        self.assertEqual(info[0]["file"], "foo.cls")

    def test_same_name_called_in_body_is_hard_and_names_both_lists(self):
        flat = r"\documentclass{article}" + FOO_SRC + r"\begin{document}\foo\end{document}"
        m = MacroDef(name="foo", kind="def", nargs=0, body=r"\section*{X}",
                     source=FOO_SRC, location="main_flat.tex preamble")
        req, _ = required_sites(flat, {}, set())
        R = reached_names(flat, {}, set(), [m], [], [], {})
        self.assertIn("foo", R)
        probs = heading_coverage_problems([m], [], required=req, reached=R)
        self.assertEqual(
            probs,
            [r"\foo expands to \section but has no heading_commands or non_heading_commands row"],
        )


class TestNonHeadingCommands(unittest.TestCase):
    def _appendix_doc(self):
        flat = (
            r"\documentclass{article}" + APPENDIX_SRC
            + r"\begin{document}\appendix\end{document}"
        )
        m = MacroDef(
            name="appendix", kind="renewcommand", nargs=0,
            body=r"\setcounter{section}{0}\def\section{Y}",
            source=APPENDIX_SRC, location="main_flat.tex preamble",
        )
        return flat, m

    def test_reached_appendix_with_row_gives_no_problem(self):
        flat, m = self._appendix_doc()
        req, _ = required_sites(flat, {}, set())
        sites = locate_all(flat, {})
        R = reached_names(flat, {}, set(), [m], [], [], {})
        row = NonHeadingCommand(
            name="appendix", source=APPENDIX_SRC, reason="changes_state_only",
            location="main_flat.tex preamble",
        )
        self.assertEqual(check_non_heading_row(row, [], sites, flat, {}, set()), [])
        self.assertEqual(
            heading_coverage_problems([m], [], required=req, reached=R, non_heading={"appendix"}),
            [],
        )

    def test_reached_appendix_without_row_is_hard(self):
        flat, m = self._appendix_doc()
        req, _ = required_sites(flat, {}, set())
        R = reached_names(flat, {}, set(), [m], [], [], {})
        probs = heading_coverage_problems([m], [], required=req, reached=R)
        self.assertEqual(
            probs,
            [r"\appendix expands to \section but has no heading_commands or non_heading_commands row"],
        )

    def test_source_not_verbatim_is_hard(self):
        flat, _m = self._appendix_doc()
        sites = locate_all(flat, {})
        row = NonHeadingCommand(
            name="appendix", source=APPENDIX_SRC.replace("Y", "Z"),
            reason="changes_state_only", location="main_flat.tex preamble",
        )
        p = check_non_heading_row(row, [], sites, flat, {}, set())
        self.assertTrue(any("source is not verbatim" in x for x in p), p)

    def test_source_not_a_definition_site_of_name_is_hard(self):
        flat = (
            r"\documentclass{article}" + APPENDIX_SRC
            + r"\newcommand{\other}{z}\begin{document}\appendix\end{document}"
        )
        sites = locate_all(flat, {})
        row = NonHeadingCommand(
            name="appendix", source=r"\newcommand{\other}{z}",
            reason="changes_state_only", location="main_flat.tex preamble",
        )
        p = check_non_heading_row(row, [], sites, flat, {}, set())
        self.assertTrue(any("source is not a definition site of appendix" in x for x in p), p)

    def test_other_with_empty_note_is_hard(self):
        flat, _m = self._appendix_doc()
        sites = locate_all(flat, {})
        row = NonHeadingCommand(
            name="appendix", source=APPENDIX_SRC, reason="other",
            location="main_flat.tex preamble", note="",
        )
        p = check_non_heading_row(row, [], sites, flat, {}, set())
        self.assertTrue(any("reason other requires a note" in x for x in p), p)

    def test_standard_name_is_hard(self):
        src = r"\renewcommand{\section}{X}"
        flat = r"\documentclass{article}" + src + r"\begin{document}hi\end{document}"
        sites = locate_all(flat, {})
        row = NonHeadingCommand(
            name="section", source=src, reason="changes_state_only",
            location="main_flat.tex preamble",
        )
        p = check_non_heading_row(row, [], sites, flat, {}, set())
        self.assertTrue(any("cannot list a standard heading name" in x for x in p), p)

    def test_topic_wrapper_cannot_be_non_heading(self):
        """Title from a call argument (authorheads \\topic) is a heading, not non_heading."""
        flat = (
            r"\documentclass{article}" + TOPIC_SRC
            + r"\begin{document}\topic[nets]{Adversarial nets}\end{document}"
        )
        sites = locate_all(flat, {})
        m = MacroDef(
            name="topic", kind="providecommand", nargs=2, default="",
            body=r"\section{#2}", source=TOPIC_SRC, location="main_flat.tex preamble",
        )
        row = NonHeadingCommand(
            name="topic", source=TOPIC_SRC, reason="other",
            location="main_flat.tex preamble",
            note="Title is in parameter #2 rather than #1",
        )
        p = check_non_heading_row(row, [], sites, flat, {}, set(), macros=[m])
        self.assertTrue(any("list it in heading_commands" in x for x in p), p)

    def test_fixed_title_wrapper_cannot_be_non_heading(self):
        flat = r"\documentclass{article}" + FOO_SRC + r"\begin{document}\foo\end{document}"
        sites = locate_all(flat, {})
        m = MacroDef(name="foo", kind="def", nargs=0, body=r"\section*{X}",
                     source=FOO_SRC, location="main_flat.tex preamble")
        row = NonHeadingCommand(
            name="foo", source=FOO_SRC, reason="other",
            location="main_flat.tex preamble", note="looks like a heading",
        )
        p = check_non_heading_row(row, [], sites, flat, {}, set(), macros=[m])
        self.assertTrue(any("list it in heading_commands" in x for x in p), p)

    def test_generated_list_fixed_title_stays_non_heading(self):
        """natbib \\bibsection → \\chapter*{\\bibname} is a generated list, not a paper heading."""
        src = r"\renewcommand\bibsection{\chapter*{\bibname}}"
        flat = r"\documentclass{book}" + src + r"\begin{document}x\end{document}"
        sites = locate_all(flat, {})
        m = MacroDef(name="bibsection", kind="renewcommand", nargs=0, body=r"\chapter*{\bibname}",
                     source=src, location="main_flat.tex preamble")
        row = NonHeadingCommand(
            name="bibsection", source=src, reason="generated_list",
            location="main_flat.tex preamble",
        )
        p = check_non_heading_row(row, [], sites, flat, {}, set(), macros=[m])
        self.assertEqual(p, [])

    def test_generated_list_label_does_not_hide_a_real_heading(self):
        """REVIEW_2026-12-14 N4: the model's generated_list label alone cannot drop a heading."""
        src = r"\newcommand\relwork{\section{Related Work}}"
        flat = r"\documentclass{article}" + src + r"\begin{document}\relwork x\end{document}"
        sites = locate_all(flat, {})
        m = MacroDef(name="relwork", kind="newcommand", nargs=0, body=r"\section{Related Work}",
                     source=src, location="main_flat.tex preamble")
        row = NonHeadingCommand(name="relwork", source=src, reason="generated_list",
                                location="main_flat.tex preamble")
        p = check_non_heading_row(row, [], sites, flat, {}, set(), macros=[m])
        self.assertTrue(any("list it in heading_commands" in x for x in p), p)

    def test_generated_list_runs_a_list_command(self):
        src = r"\newcommand\mybib[1]{\section*{#1}\bibliography{refs}}"
        flat = r"\documentclass{article}" + src + r"\begin{document}\mybib{Sources}\end{document}"
        sites = locate_all(flat, {})
        m = MacroDef(name="mybib", kind="newcommand", nargs=1, body=r"\section*{#1}\bibliography{refs}",
                     source=src, location="main_flat.tex preamble")
        row = NonHeadingCommand(name="mybib", source=src, reason="generated_list",
                                location="main_flat.tex preamble")
        self.assertEqual(check_non_heading_row(row, [], sites, flat, {}, set(), macros=[m]), [])

    def test_generated_list_with_extra_material_stays_non_heading(self):
        flat = r"\documentclass{article}" + TOC_SRC + r"\begin{document}\mytoc\end{document}"
        sites = locate_all(flat, {})
        m = MacroDef(
            name="mytoc", kind="newcommand", nargs=0,
            body=r"\section*{Contents}\@starttoc{toc}",
            source=TOC_SRC, location="main_flat.tex preamble",
        )
        row = NonHeadingCommand(
            name="mytoc", source=TOC_SRC, reason="generated_list",
            location="main_flat.tex preamble",
        )
        p = check_non_heading_row(row, [], sites, flat, {}, set(), macros=[m])
        self.assertEqual(p, [])

    def test_appendix_def_section_stays_non_heading_with_macros(self):
        flat, m = self._appendix_doc()
        sites = locate_all(flat, {})
        row = NonHeadingCommand(
            name="appendix", source=APPENDIX_SRC, reason="changes_state_only",
            location="main_flat.tex preamble",
        )
        p = check_non_heading_row(row, [], sites, flat, {}, set(), macros=[m])
        self.assertEqual(p, [])

    def test_name_in_both_lists_is_hard(self):
        flat, _m = self._appendix_doc()
        sites = locate_all(flat, {})
        h = HeadingCommand(name="appendix", produces="section", source=APPENDIX_SRC)
        row = NonHeadingCommand(
            name="appendix", source=APPENDIX_SRC, reason="changes_state_only",
            location="main_flat.tex preamble",
        )
        p = check_non_heading_row(row, [h], sites, flat, {}, set())
        self.assertTrue(any("listed in both heading_commands and non_heading_commands" in x for x in p), p)

    def test_t_schema_lists_reason_enum(self):
        s = t_schema(None, DigestReply).model_dump(exclude_none=True)
        props = s["properties"]["non_heading_commands"]["items"]["properties"]
        self.assertEqual(props["reason"]["enum"], ["generated_list", "changes_state_only", "other"])
        self.assertNotIn(
            "non_heading_commands",
            t_schema(None, DigestMacrosReply).model_dump(exclude_none=True)["properties"],
        )

    def test_note_overlong_rejected_by_schema(self):
        with self.assertRaises(ValidationError):
            NonHeadingCommand(
                name="appendix", source=APPENDIX_SRC, reason="other",
                note="x" * 201,
            )


class TestSchemaVersion4(unittest.TestCase):
    def test_schema_version_is_4(self):
        self.assertEqual(SCHEMA_VERSION, 4)

    def test_reuse_ok_stale_on_2_3_and_missing_accepts_4(self):
        flat = r"\documentclass{article}\begin{document}hi\end{document}"
        with self.assertRaises(DigestStale) as ctx2:
            reuse_ok({"schema_version": 2}, flat, None)
        self.assertIn("digest schema_version 2 is not 4; rerun with --update", str(ctx2.exception))
        with self.assertRaises(DigestStale) as ctxm:
            reuse_ok({"simple_macros": {}}, flat, None)
        self.assertIn("digest schema_version missing is not 4; rerun with --update", str(ctxm.exception))
        with self.assertRaises(DigestStale):
            reuse_ok({"schema_version": 3, "simple_macros": {}}, flat, None)
        reuse_ok({"schema_version": 4, "simple_macros": {}}, flat, None)


if __name__ == "__main__":
    unittest.main()
