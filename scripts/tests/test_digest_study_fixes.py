"""Fixes from the latex_digest study (schema 4), all offline with a fake llm.ask (no model call).

- below-10 rule: a last slice under 10 sites joins the slice before it; a cut slice of 2+ sites is
  halved; only one site that still does not fit fails (never "slice below 10" after paid calls).
- every command/environment the body uses is covered by a row, other_definitions or external_names.
- heading-command fields, environment begin/end, body \\newtheorem, algorithm from external_names,
  class-knowledge package check, headings.py \\providecommand rule on real (kind-less) rows.
"""
from __future__ import annotations

import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import latex_digest as d  # noqa: E402
from latex_digest import (  # noqa: E402
    DigestMacrosReply, DigestReply, EnvDef, ExternalName, HeadingCommand, MacroDef, OtherDefinition,
)
from src.llm import ModelBlocked, ModelFailed, Truncated  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402
from test_latex_digest_calls import FakeAsk  # noqa: E402


def _rows(a: int, b: int) -> list[MacroDef]:
    return [MacroDef(name=f"m{j:03d}", kind="newcommand", source=rf"\newcommand{{\m{j:03d}}}{{x{j}}}",
                     body=f"x{j}", location="main_flat.tex preamble") for j in range(a, b)]


def _src(n: int, body: str = "x", pre: str = "") -> str:
    defs = "\n".join(rf"\newcommand{{\m{i:03d}}}{{x{i}}}" for i in range(n))
    return rf"\documentclass{{article}}{pre}{defs}" + "\n\\begin{document}" + body + "\\end{document}"


class _Paper(TempPaper):
    def write(self, tex: str):
        src = self.dir / "01_sources"
        src.mkdir(exist_ok=True)
        (src / "main_flat.tex").write_text(tex, encoding="utf-8")

    def run_digest(self, fake):
        with mock.patch("src.llm.ask", fake):
            return d.run_digest(self.pid, "m", "medium", True)

    def stored(self) -> dict:
        return json.loads((self.dir / "03_latex_digest" / "latex_digest.json").read_text(encoding="utf-8"))


class BelowTenRule(_Paper):
    def test_105_sites_last_slice_joins_previous(self):
        """Before the fix: digest_01 (100) then digest_02 (5) hit "answer slice below 10 sites" and
        stopped after call A and digest_01 were paid."""
        self.write(_src(105))
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply()
        fake.by_item["digest_01"] = DigestMacrosReply(macros=_rows(0, 105))
        self.assertEqual(self.run_digest(fake), 0)
        self.assertEqual([c["item"] for c in fake.calls], ["paper", "digest_01"])
        b = fake.calls[1]["payload"].split("ANSWER ONLY FOR THESE DEFINITION SITES:")[-1]
        self.assertEqual(b.count("newcommand \\m"), 105)

    def test_chunk_merges_only_a_small_last_slice(self):
        # 205 sites: 100 + 105 (the 5 join digest_02); 215 sites: 100 + 100 + 15 (15 is asked alone)
        self.write(_src(205))
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply()
        fake.by_item["digest_01"] = DigestMacrosReply(macros=_rows(0, 100))
        fake.by_item["digest_02"] = DigestMacrosReply(macros=_rows(100, 205))
        self.assertEqual(self.run_digest(fake), 0)
        self.assertEqual([c["item"] for c in fake.calls], ["paper", "digest_01", "digest_02"])
        self.write(_src(215))
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply()
        fake.by_item["digest_01"] = DigestMacrosReply(macros=_rows(0, 100))
        fake.by_item["digest_02"] = DigestMacrosReply(macros=_rows(100, 200))
        fake.by_item["digest_03"] = DigestMacrosReply(macros=_rows(200, 215))
        self.assertEqual(self.run_digest(fake), 0)
        self.assertEqual([c["item"] for c in fake.calls], ["paper", "digest_01", "digest_02", "digest_03"])

    def test_truncated_small_slice_is_halved_not_failed(self):
        """Before the fix a cut slice under 10 sites stopped the stage ("cannot be split further")."""
        self.write(_src(150))
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply()
        fake.by_item["digest_01"] = DigestMacrosReply(macros=_rows(0, 100))
        # 50 -> 25 -> 12 -> 6 sites cut; the 6-site slice is halved again (3 + 3)
        for it in ("digest_02", "digest_02a", "digest_02aa", "digest_02aaa"):
            fake.raise_for[it] = Truncated("cut", call_id="t-" + it)
        fake.by_item["digest_02b"] = DigestMacrosReply(macros=_rows(125, 150))
        fake.by_item["digest_02ab"] = DigestMacrosReply(macros=_rows(112, 125))
        fake.by_item["digest_02aab"] = DigestMacrosReply(macros=_rows(106, 112))
        fake.by_item["digest_02aaaa"] = DigestMacrosReply(macros=_rows(100, 103))
        fake.by_item["digest_02aaab"] = DigestMacrosReply(macros=_rows(103, 106))
        rc = self.run_digest(fake)
        items = [c["item"] for c in fake.calls]
        self.assertEqual(rc, 0, items)
        self.assertIn("digest_02aaaa", items)
        self.assertIn("digest_02aaab", items)

    def test_single_site_that_still_truncates_fails_loudly(self):
        self.write(_src(150))

        class AlwaysCut(FakeAsk):
            def __call__(self, pid, *, item, **kw):
                if item.startswith("digest_02"):
                    self.calls.append({"item": item})
                    raise Truncated("cut", call_id="t-" + item)
                return super().__call__(pid, item=item, **kw)

        fake = AlwaysCut()
        fake.by_item["paper"] = DigestReply()
        fake.by_item["digest_01"] = DigestMacrosReply(macros=_rows(0, 100))
        with self.assertRaises(ModelFailed) as ctx:
            self.run_digest(fake)
        self.assertIn("single definition site still truncates", str(ctx.exception))


class BodyCoverage(_Paper):
    PRE = "\\usepackage{mathtools}\n\\DeclarePairedDelimiter\\abs{\\lvert}{\\rvert}\n"

    def test_name_missed_by_code_and_model_fails(self):
        self.write(_src(0, body=r"$\abs{x}$", pre=self.PRE))
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply()
        with self.assertRaises(ModelFailed) as ctx:
            self.run_digest(fake)
        self.assertIn("body uses \\abs", str(ctx.exception))

    def test_other_definition_covers_it_and_is_stored(self):
        self.write(_src(0, body=r"$\abs{x}$", pre=self.PRE))
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply(other_definitions=[OtherDefinition(
            names=["abs"], what="command", form="DeclarePairedDelimiter", file="main_flat.tex",
            source=r"\DeclarePairedDelimiter\abs{\lvert}{\rvert}")])
        self.assertEqual(self.run_digest(fake), 0)
        od = self.stored()["other_definitions"]
        self.assertEqual(od[0]["names"], ["abs"])
        self.assertTrue(od[0]["used_in_body"])

    def test_other_definition_not_verbatim(self):
        p = d.other_definition_problems(
            [OtherDefinition(names=["abs"], file="main_flat.tex", source=r"\DeclarePairedDelimiter\abs{|}{|}")],
            _src(0, pre=self.PRE), {}, [])
        self.assertTrue(any("not verbatim" in x for x in sum(p.values(), [])), p)

    def test_other_definition_that_is_a_site_must_be_a_row(self):
        flat = _src(1)
        sites = d.locate_all(flat, {})
        p = d.other_definition_problems(
            [OtherDefinition(names=["m000"], file="main_flat.tex", source=r"\newcommand{\m000}{x0}")], flat, {}, sites)
        self.assertTrue(any("definition site code lists" in x for x in sum(p.values(), [])), p)

    def test_external_names_package_must_be_loaded(self):
        ln = d.load_command_names(r"\documentclass{article}\usepackage[x]{amssymb,bm}", {}, set())
        self.assertEqual(ln, {"article": "class", "amssymb": "package", "bm": "package"})
        ok = d.external_name_problems([ExternalName(name="mathbb", origin="package", package="amssymb")], ln, set(), set())
        self.assertEqual(ok, {})
        bad = d.external_name_problems([ExternalName(name="mathscr", origin="package", package="mathrsfs")], ln, set(), set())
        self.assertIn("not loaded", " ".join(sum(bad.values(), [])))
        local = d.external_name_problems([ExternalName(name="vx", origin="latex-kernel")], ln, {"vx"}, set())
        self.assertIn("defined in the archive", " ".join(sum(local.values(), [])))

    def test_external_names_cover_kernel_commands(self):
        self.write(_src(0, body=r"Text \emph{a} \cite{k}."))
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply(external_names=[
            ExternalName(name="emph", origin="latex-kernel"), ExternalName(name="cite", origin="latex-kernel")])
        self.assertEqual(self.run_digest(fake), 0)

    def test_digit_suffix_command_names_match_locator(self):
        """\\m000 is one locator name; the body census must not split it into \\m."""
        flat = _src(1, body=r"\m000")
        cmds, _envs = d.body_names(flat, d.locate_all(flat, {}))
        self.assertIn("m000", cmds)
        self.assertNotIn("m", cmds)

    def test_verbatim_and_definition_sites_are_not_body_names(self):
        flat = (r"\documentclass{article}\begin{document}\newcommand{\q}{x}\q "
                r"\begin{verbatim}\notacommand\end{verbatim} \verb|\alsonot| \textbf{y}\end{document}")
        cmds, envs = d.body_names(flat, d.locate_all(flat, {}))
        self.assertEqual(cmds, {"q", "textbf"})
        self.assertEqual(envs, set())  # verbatim blocks are removed whole

    def test_kernel_math_names_must_be_listed(self):
        tex = _src(0, body=r"$\frac{1}{2}$ \textbf{x}")
        cmds, _envs = d.body_names(tex, d.locate_all(tex, {}))
        self.assertGreaterEqual(cmds, {"frac", "textbf"})
        self.write(tex)
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply()
        with self.assertRaises(ModelFailed) as ctx:
            self.run_digest(fake)
        self.assertIn("body uses \\frac", str(ctx.exception))

    def test_kernel_math_names_listed_pass(self):
        self.write(_src(0, body=r"$\frac{1}{2}$ \textbf{x}"))
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply(external_names=[
            ExternalName(name="frac", origin="latex-kernel"),
            ExternalName(name="textbf", origin="latex-kernel"),
        ])
        self.assertEqual(self.run_digest(fake), 0)


class Algorithm(_Paper):
    TEX = (r"\documentclass{article}\usepackage{algorithm}" "\n"
           r"\begin{document}\begin{algorithm}x\caption{C}\end{algorithm}\end{document}")
    EXT = [ExternalName(name="caption", origin="latex-kernel")]

    def test_no_guess_uncovered_algorithm_fails(self):
        self.write(self.TEX)
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply(external_names=list(self.EXT))
        with self.assertRaises(ModelFailed) as ctx:
            self.run_digest(fake)
        self.assertIn("\\begin{algorithm}", str(ctx.exception))

    def test_algorithm_from_external_entry(self):
        self.write(self.TEX)
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply(external_names=list(self.EXT) + [ExternalName(
            name="algorithm", what="environment", origin="package", package="algorithm",
            numbered_block=True, printed_name="Algorithm", counter="algorithm")])
        self.assertEqual(self.run_digest(fake), 0)
        thms = self.stored()["theorems"]
        alg = [t for t in thms if t["env"] == "algorithm"]
        self.assertEqual(len(alg), 1)
        self.assertEqual(alg[0]["by"], "external")
        self.assertEqual(alg[0]["printed_name"], "Algorithm")
        self.assertIn("\\newtheorem{algorithm}{Algorithm}", self.stored()["preamble"])

    def test_algorithm_package_not_loaded_fails(self):
        self.write(self.TEX.replace(r"\usepackage{algorithm}", ""))
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply(external_names=list(self.EXT) + [ExternalName(
            name="algorithm", what="environment", origin="package", package="algorithm",
            numbered_block=True, printed_name="Algorithm")])
        with self.assertRaises(ModelFailed) as ctx:
            self.run_digest(fake)
        self.assertIn("'algorithm' is not loaded", str(ctx.exception))

    def test_no_code_algorithm_entry_left(self):
        src = Path(d.__file__).read_text(encoding="utf-8")
        self.assertNotIn("(algorithm float)", src)


class BodyTheorem(_Paper):
    def test_body_newtheorem_is_compared(self):
        """Before the fix code read only the preamble: a wrong row for a body \newtheorem passed."""
        tex = r"\documentclass{article}\usepackage{amsthm}\begin{document}\newtheorem{claim}{Claim}x\end{document}"
        self.assertEqual([t["env"] for t in d.code_theorems(tex)], ["claim"])
        self.write(tex)
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply(theorems=[d.TheoremDef(
            env="claim", printed_name="Lemma", counter="claim", source=r"\newtheorem{claim}{Claim}")])
        with self.assertRaises(ModelFailed) as ctx:
            self.run_digest(fake)
        self.assertIn("theorem claim: printed_name model='Lemma' code='Claim'", str(ctx.exception))


class HeadingFields(unittest.TestCase):
    FLAT = (r"\documentclass{article}" "\n"
            r"\newcommand{\mysec}[1]{\section{#1}}" "\n"
            r"\def\ssec#1{\subsubsection*{#1}}" "\n"
            r"\newcommand{\acksec}{\ssec{Acknowledgments}}" "\n"
            r"\let\heading\section" "\n"
            r"\newcommand{\topic}[2]{\section{#2}}" "\n"
            r"\newcommand{\appsec}[1]{\appendix\clearpage\section{#1}\label{x}}" "\n"
            r"\newcommand{\lvl}{\@startsection{lvl}{4}{0pt}{1ex}{1ex}{\bf}}" "\n"
            r"\begin{document}x\end{document}")

    def setUp(self):
        self.sites = d.locate_all(self.FLAT, {})
        self.macros = [
            MacroDef(name="mysec", kind="newcommand", nargs=1, body=r"\section{#1}", source=r"\newcommand{\mysec}[1]{\section{#1}}"),
            MacroDef(name="ssec", kind="def", nargs=1, body=r"\subsubsection*{#1}", source=r"\def\ssec#1{\subsubsection*{#1}}"),
            MacroDef(name="acksec", kind="newcommand", body=r"\ssec{Acknowledgments}", source=r"\newcommand{\acksec}{\ssec{Acknowledgments}}"),
            MacroDef(name="heading", kind="let", let_target="section", source=r"\let\heading\section"),
            MacroDef(name="topic", kind="newcommand", nargs=2, body=r"\section{#2}", source=r"\newcommand{\topic}[2]{\section{#2}}"),
            MacroDef(name="appsec", kind="newcommand", nargs=1, body=r"\appendix\clearpage\section{#1}\label{x}",
                     source=r"\newcommand{\appsec}[1]{\appendix\clearpage\section{#1}\label{x}}"),
            MacroDef(name="lvl", kind="newcommand", body=r"\@startsection{lvl}{4}{0pt}{1ex}{1ex}{\bf}",
                     source=r"\newcommand{\lvl}{\@startsection{lvl}{4}{0pt}{1ex}{1ex}{\bf}}"),
        ]

    def p(self, **kw):
        return d.heading_field_problems(HeadingCommand(**kw), self.macros, self.sites)

    def test_correct_rows_pass(self):
        self.assertEqual(self.p(name="mysec", produces="section", nargs=1, source=r"\newcommand{\mysec}[1]{\section{#1}}"), [])
        self.assertEqual(self.p(name="ssec", produces="subsubsection", nargs=1, starred=True,
                                source=r"\def\ssec#1{\subsubsection*{#1}}"), [])
        self.assertEqual(self.p(name="acksec", produces="subsubsection", starred=True, title_arg=False,
                                fixed_title="Acknowledgments", source=r"\newcommand{\acksec}{\ssec{Acknowledgments}}"), [])
        self.assertEqual(self.p(name="heading", produces="section", star_from_call=True, short_arg=True,
                                source=r"\let\heading\section"), [])
        self.assertEqual(self.p(name="appsec", produces="section", nargs=1, prefix=r"\appendix\clearpage",
                                suffix=r"\label{x}", runs_appendix=True,
                                source=r"\newcommand{\appsec}[1]{\appendix\clearpage\section{#1}\label{x}}"), [])
        self.assertEqual(self.p(name="lvl", produces="new-level", startsection_level=4, title_after_call=True,
                                star_from_call=True, source=r"\newcommand{\lvl}{\@startsection{lvl}{4}{0pt}{1ex}{1ex}{\bf}}"), [])

    def test_wrong_fields_fail(self):
        src = r"\newcommand{\mysec}[1]{\section{#1}}"
        self.assertTrue(any("star_from_call" in x for x in self.p(name="mysec", produces="section", nargs=1, star_from_call=True, source=src)))
        self.assertTrue(any("starred" in x for x in self.p(name="mysec", produces="section", nargs=1, starred=True, source=src)))
        self.assertTrue(any("nargs" in x for x in self.p(name="mysec", produces="section", nargs=0, source=src)))
        self.assertTrue(any("prefix" in x for x in self.p(name="mysec", produces="section", nargs=1, prefix=r"\clearpage", source=src)))
        self.assertTrue(any("produces" in x for x in self.p(name="mysec", produces="subsection", nargs=1, source=src)))
        ack = r"\newcommand{\acksec}{\ssec{Acknowledgments}}"
        self.assertTrue(any("fixed_title" in x for x in self.p(name="acksec", produces="subsubsection", starred=True,
                                                               title_arg=False, fixed_title="Thanks", source=ack)))
        app = r"\newcommand{\appsec}[1]{\appendix\clearpage\section{#1}\label{x}}"
        self.assertTrue(any("runs_appendix" in x for x in self.p(name="appsec", produces="section", nargs=1,
                                                                 prefix=r"\appendix\clearpage", suffix=r"\label{x}", source=app)))
        lvl = r"\newcommand{\lvl}{\@startsection{lvl}{4}{0pt}{1ex}{1ex}{\bf}}"
        self.assertTrue(any("startsection_level" in x for x in self.p(name="lvl", produces="new-level", startsection_level=3,
                                                                      title_after_call=True, star_from_call=True, source=lvl)))

    def test_title_in_second_argument_needs_title_arg_n(self):
        src = r"\newcommand{\topic}[2]{\section{#2}}"
        p = self.p(name="topic", produces="section", nargs=2, source=src)
        self.assertTrue(any("mandatory argument 1" in x for x in p), p)
        self.assertEqual(self.p(name="topic", produces="section", nargs=2, title_arg_n=2, source=src), [])

    def test_row_with_no_readable_definition_fails(self):
        p = d.heading_field_problems(HeadingCommand(name="ghost", produces="section", source=r"\titleclass{\ghost}{straight}"),
                                     [], self.sites)
        self.assertTrue(any("cannot be checked" in x for x in p), p)

    def test_short_arg_false_on_let_alias_fails(self):
        p = self.p(name="heading", produces="section", star_from_call=True, source=r"\let\heading\section")
        self.assertTrue(any("short_arg false" in x for x in p), p)

    def test_short_arg_true_on_let_alias_passes(self):
        p = self.p(name="heading", produces="section", star_from_call=True, short_arg=True,
                   source=r"\let\heading\section")
        self.assertEqual(p, [])

    def test_short_arg_true_on_plain_newcommand_fails(self):
        src = r"\newcommand{\mysec}[1]{\section{#1}}"
        p = self.p(name="mysec", produces="section", nargs=1, short_arg=True, source=src)
        self.assertTrue(any("short_arg true" in x for x in p), p)


class Environments(unittest.TestCase):
    FLAT = r"\documentclass{article}\newenvironment{boxed}[1]{\begin{center}#1}{\end{center}}\begin{document}x\end{document}"

    def test_begin_end_checked_against_source(self):
        sites = d.locate_all(self.FLAT, {})
        hay = d.ws_norm(self.FLAT)
        src = r"\newenvironment{boxed}[1]{\begin{center}#1}{\end{center}}"
        good = EnvDef(name="boxed", nargs=1, begin=r"\begin{center}#1", end=r"\end{center}", source=src)
        self.assertEqual(d.environment_problems([good], sites, hay), {})
        bad = EnvDef(name="boxed", nargs=1, begin=r"\begin{center}", end=r"\end{center}", source=src)
        p = d.environment_problems([bad], sites, hay)
        self.assertIn("begin", " ".join(p["environment:boxed"]))
        bad_n = EnvDef(name="boxed", nargs=0, begin=r"\begin{center}#1", end=r"\end{center}", source=src)
        self.assertIn("nargs", " ".join(d.environment_problems([bad_n], sites, hay)["environment:boxed"]))


class MultiArgHeadingWrapper(_Paper):
    """N13 (1406.2661v1_simnum): \\topicx[3]{\\section{#2}\\label{#3}} was rejected four times ("heading
    chain does not reach a sectioning command"): the consistency probe gave the macro one group."""

    SRC = r"\newcommand{\topicx}[3]{\section{#2}\label{#3}}"

    def row(self, suffix=r"\label{#3}"):
        return HeadingCommand(name="topicx", produces="section", title_arg=True, title_arg_n=2, nargs=3,
                              suffix=suffix, location="main_flat.tex preamble", source=self.SRC)

    def test_row_passes_the_whole_digest_check(self):
        self.write(r"\documentclass{article}" + self.SRC + "\n\\begin{document}"
                   r"\topicx{adv}{Adversarial nets}{sec:advnets} Text \ref{sec:advnets}.\end{document}")
        fake = FakeAsk()
        fake.by_item["paper"] = DigestReply(heading_commands=[self.row()], external_names=[
            ExternalName(name="ref", origin="latex-kernel")], macros=[MacroDef(
                name="topicx", kind="newcommand", nargs=3, body=r"\section{#2}\label{#3}",
                location="main_flat.tex preamble", source=self.SRC)])
        self.assertEqual(self.run_digest(fake), 0)
        self.assertEqual(len([c for c in fake.calls if c["item"] == "paper"]), 1)  # no fix round
        self.assertEqual(self.stored()["heading_commands"][0]["suffix"], r"\label{#3}")

    def test_probes_feed_every_mandatory_argument(self):
        macros = [MacroDef(name="topicx", kind="newcommand", nargs=3, body=r"\section{#2}\label{#3}",
                           location="main_flat.tex preamble", source=self.SRC)]
        flat = r"\documentclass{article}" + self.SRC + r"\begin{document}\end{document}"
        sites = d.locate_all(flat, {})
        cons = d.consistency_problems(macros, [self.row()])
        self.assertFalse([p for p in cons if "topicx" in p], cons)
        self.assertEqual(d.heading_field_problems(self.row(), macros, sites), [])
        # the probe placeholder is not a valid suffix, nor is a wrong argument
        self.assertTrue(d.heading_field_problems(self.row(r"\label{ARGC}"), macros, sites))
        self.assertTrue(d.heading_field_problems(self.row(r"\label{#1}"), macros, sites))

    def test_finder_fills_the_label_from_the_call(self):
        from src.headings import find_headings
        from src.texutil import split_document
        flat = (r"\documentclass{article}" + self.SRC +
                r"\begin{document}\topicx{adv}{Adversarial nets}{sec:advnets} Text.\end{document}")
        _, body, _ = split_document(flat)
        rows = [r for r in find_headings(body, {"heading_commands": [self.row().model_dump()]}, flat=flat)
                if r.get("via") == "topicx"]
        self.assertEqual(rows[0]["title"], "Adversarial nets")
        self.assertEqual(rows[0]["suffix"], r"\label{sec:advnets}")
        self.assertEqual(body[rows[0]["end"]:].lstrip()[:5], "Text.")


class ClassKnowledge(unittest.TestCase):
    LN = {"scrartcl": "class", "hyperref": "package"}

    def test_package_named_loaded_and_absent(self):
        h = HeadingCommand(name="addsec", produces="section", origin="class-knowledge", package="scrartcl",
                           reason="KOMA-Script scrartcl defines \\addsec")
        self.assertEqual(d.class_knowledge_problems(h, self.LN, {}), [])
        self.assertIn("needs package", d.class_knowledge_problems(h.model_copy(update={"package": ""}), self.LN, {})[0])
        self.assertIn("not loaded", d.class_knowledge_problems(h.model_copy(update={"package": "memoir"}), self.LN, {})[0])
        self.assertEqual(d.class_knowledge_problems(h, self.LN, {"scrartcl.cls": "x"}), [])
        self.assertEqual(
            d.heading_field_problems(h, [], [], local_texts={}),
            [],
        )

    def test_archive_cls_meaning_is_checked(self):
        cls = r"\newcommand{\addsec}[1]{\section*{#1}}"
        h = HeadingCommand(
            name="addsec", produces="section", nargs=1, starred=True,
            origin="class-knowledge", package="dummycls",
            reason="local class unnumbered section",
        )
        texts = {"dummycls.cls": cls}
        self.assertEqual(d.heading_field_problems(h, [], [], local_texts=texts), [])
        bad = h.model_copy(update={"produces": "subsection", "starred": False})
        p = d.heading_field_problems(bad, [], [], local_texts=texts)
        self.assertTrue(any("produces" in x or "starred" in x for x in p), p)
        missing = d.heading_field_problems(h, [], [], local_texts={"dummycls.cls": "% empty"})
        self.assertTrue(any("no definition" in x for x in missing), missing)

    def test_archive_cls_with_several_definitions_asks_for_source_row(self):
        """REVIEW_2026-12-14 N10: the first definition is not the one in effect; with several different
        ones code cannot tell which TeX uses, so the row must come from source."""
        cls = (r"\newcommand{\addsec}[1]{\section*{#1}}" "\n"
               r"\renewcommand{\addsec}[1]{\subsection*{#1}}")
        h = HeadingCommand(name="addsec", produces="section", nargs=1, starred=True,
                           origin="class-knowledge", package="dummycls", reason="local class")
        p = d.heading_field_problems(h, [], [], local_texts={"dummycls.cls": cls})
        self.assertTrue(any("give the heading row from its source" in x for x in p), p)
        same = r"\newcommand{\addsec}[1]{\section*{#1}}" "\n" r"\providecommand{\addsec}[1]{\section*{#1}}"
        self.assertEqual(d.heading_field_problems(h, [], [], local_texts={"dummycls.cls": same}), [])

    def test_schema_has_package(self):
        self.assertIn("package", d.HeadingCommand.model_json_schema()["properties"])
        props = d.DigestReply.model_json_schema()["properties"]
        self.assertIn("other_definitions", props)
        self.assertIn("external_names", props)


class ProvidecommandRule(unittest.TestCase):
    """headings.py read a `kind` field heading rows never have; the rule now reads the source."""

    def test_providecommand_after_existing_definition_is_skipped(self):
        from src.headings import heading_rows
        flat = (r"\documentclass{article}\newcommand{\topic}[1]{\subsection{#1}}"
                r"\providecommand{\topic}[1]{\section{#1}}\begin{document}\topic{A}\end{document}")
        digest = {"heading_commands": [
            {"name": "topic", "produces": "subsection", "nargs": 1, "title_arg": True,
             "source": r"\newcommand{\topic}[1]{\subsection{#1}}", "location": "main_flat.tex preamble"},
            {"name": "topic", "produces": "section", "nargs": 1, "title_arg": True,
             "source": r"\providecommand{\topic}[1]{\section{#1}}", "location": "main_flat.tex preamble"},
        ]}
        specs = [s for s in heading_rows(flat, digest) if s["name"] == "topic"]
        self.assertEqual([s["produces"] for s in specs], ["subsection"])

    def test_lone_providecommand_is_kept(self):
        from src.headings import heading_rows
        flat = r"\documentclass{article}\providecommand{\topic}[2][]{\section{#2}}\begin{document}x\end{document}"
        digest = {"heading_commands": [{"name": "topic", "produces": "section", "nargs": 2, "default": "",
                                        "short_arg": True, "source": r"\providecommand{\topic}[2][]{\section{#2}}",
                                        "location": "main_flat.tex preamble"}]}
        self.assertEqual([s["produces"] for s in heading_rows(flat, digest) if s["name"] == "topic"], ["section"])

    def test_providecommand_of_standard_name_without_kind(self):
        from src.headings import heading_rows
        specs = heading_rows("", {"heading_commands": [{"name": "section", "produces": "section",
                                                         "source": r"\providecommand{\section}{\relax}"}]})
        self.assertEqual([s.get("origin") for s in specs if s["name"] == "section"], ["standard"])


class Schema4Reuse(unittest.TestCase):
    def test_schema_3_digest_is_not_reused(self):
        self.assertEqual(d.SCHEMA_VERSION, 4)
        with self.assertRaises(d.DigestStale) as ctx:
            d.reuse_ok({"schema_version": 3}, r"\documentclass{article}\begin{document}x\end{document}", None)
        self.assertIn("digest schema_version 3 is not 4; rerun with --update", str(ctx.exception))


class DigestNoModelHint(TempPaper):
    def test_hint_names_paid_update_then_free_replay(self):
        hint = d.digest_update_hint("1409.0473v7")
        self.assertIn("python3 -B scripts/pipeline.py 1409.0473v7 --only latex_digest --update", hint)
        self.assertIn("python3 -B scripts/pipeline.py 1409.0473v7 --from inventory --no-model ($0)", hint)

    def test_empty_digest_no_model_names_paid_update(self):
        src = self.dir / "01_sources"
        src.mkdir()
        (src / "main_flat.tex").write_text(
            r"\documentclass{article}\begin{document}Hi.\end{document}", encoding="utf-8")
        with mock.patch.dict(os.environ, {"LATEX_JATS_NO_MODEL": "1"}):
            with self.assertRaises(ModelBlocked) as ctx:
                d.run_digest(self.pid, "m", "medium", False)
        msg = str(ctx.exception)
        self.assertIn(f"python3 -B scripts/pipeline.py {self.pid} --only latex_digest --update", msg)
        self.assertIn(f"python3 -B scripts/pipeline.py {self.pid} --from inventory --no-model ($0)", msg)
        self.assertIn("no stub digest", msg)

    def test_stale_digest_no_model_names_paid_update(self):
        import io
        from contextlib import redirect_stderr
        src = self.dir / "01_sources"
        src.mkdir()
        (src / "main_flat.tex").write_text(
            r"\documentclass{article}\begin{document}Hi.\end{document}", encoding="utf-8")
        digest_dir = self.dir / "03_latex_digest"
        digest_dir.mkdir()
        (digest_dir / "latex_digest.json").write_text(
            json.dumps({"schema_version": 3}), encoding="utf-8")
        err = io.StringIO()
        with mock.patch.dict(os.environ, {"LATEX_JATS_NO_MODEL": "1"}), redirect_stderr(err):
            rc = d.run_digest(self.pid, "m", "medium", False)
        self.assertEqual(rc, 1)
        self.assertIn("--only latex_digest --update", err.getvalue())


class DigestBudgetStop(TempPaper):
    """R8 (review 2026-12-14): an unpriced-model refusal stays its own stop, not MODEL BLOCKED + paid --update."""

    def test_budget_stop_is_not_reported_as_model_blocked(self):
        import io
        from contextlib import redirect_stderr
        from src.llm import BudgetStop, _blocked_exit
        src = self.dir / "01_sources"
        src.mkdir()
        (src / "main_flat.tex").write_text(
            r"\documentclass{article}\newcommand{\foo}{x}\begin{document}Hi \foo.\end{document}", encoding="utf-8")

        def refuse(*_a, item="", **_k):
            raise BudgetStop(f"{item}: no price for model 'm'")

        with mock.patch("src.llm.ask", refuse):
            with self.assertRaises(BudgetStop) as ctx:
                d.run_digest(self.pid, "m", "medium", True)
        msg = str(ctx.exception)
        self.assertIn("cannot be priced", msg)
        self.assertNotIn("--update", msg)
        self.assertNotIn("no stub digest", msg)
        err = io.StringIO()
        with redirect_stderr(err), self.assertRaises(SystemExit) as code:
            _blocked_exit(type(ctx.exception), ctx.exception, None)
        self.assertEqual(code.exception.code, 3)  # pipeline.py: "no-model guard or unpriced model"
        self.assertTrue(err.getvalue().startswith("UNPRICED MODEL: "), err.getvalue())


if __name__ == "__main__":
    unittest.main()


class FixRoundDropsNamelessOther(unittest.TestCase):
    """Found on the first paid simxparse run: a nameless failing other_definitions entry could never be answered by a name,
    stayed, and failed in all 4 rounds ("names is empty")."""

    def test_nameless_failing_entry_is_dropped(self):
        import latex_digest as ld
        a = ld.OtherDefinition(names=["foo"], what="command", form="newif", file="main_flat.tex", source="\\newif\\iffoo")
        b = ld.OtherDefinition(names=[], what="other", form="other", file="main_flat.tex", source="\\x")
        c = ld.OtherDefinition(names=["bar"], what="command", form="newif", file="main_flat.tex", source="\\newif\\ifbar")
        out = ld.drop_answered_other([a, b, c], {0, 1, 2}, {"bar"})
        self.assertEqual([o.names for o in out], [["foo"]])   # b nameless: dropped; c answered by the reply: dropped; a stays and fails again
        self.assertEqual([o.names for o in ld.drop_answered_other([a, b, c], set(), {"bar"})], [["foo"], [], ["bar"]])


class LetSaveAndRestore(unittest.TestCase):
    """Found on the first paid `_lists` run: `\\let\\sim@acl\\addcontentsline` (save) then `\\let\\addcontentsline\\sim@acl`
    (restore) are both right, but following the chain to its end cycles back to the first name: the let probe failed
    4 rounds and the digest stopped."""

    def test_save_and_restore_pair_is_consistent(self):
        macros = [MacroDef(name="sim@acl", kind="let", let_target="addcontentsline", location="main_flat.tex preamble",
                           source=r"\let\sim@acl\addcontentsline"),
                  MacroDef(name="addcontentsline", kind="let", let_target="sim@acl", location="main_flat.tex preamble",
                           source=r"\let\addcontentsline\sim@acl")]
        cons = d.consistency_problems(macros, [])
        self.assertFalse([p for p in cons if "let probe" in p], cons)

    def test_a_package_definition_of_the_same_name_does_not_hide_the_let(self):
        """The model lists the preamble's `\\let\\addcontentsline\\sim@acl` before the style's `\\def\\addcontentsline#1#2#3{}`;
        the table keeps the def, the probe must still judge the let row on its own."""
        macros = [MacroDef(name="sim@acl", kind="let", let_target="addcontentsline", location="main_flat.tex preamble",
                           source=r"\let\sim@acl\addcontentsline"),
                  MacroDef(name="addcontentsline", kind="let", let_target="sim@acl", location="main_flat.tex preamble",
                           source=r"\let\addcontentsline\sim@acl"),
                  MacroDef(name="addcontentsline", kind="def", nargs=3, location="nips14submit_e.sty",
                           source=r"\def\addcontentsline#1#2#3{}")]
        cons = d.consistency_problems(macros, [])
        self.assertFalse([p for p in cons if "let probe" in p], cons)
