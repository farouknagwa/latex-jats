"""Tests for P10b A, B, and E in scripts/latex_digest.py ($0, no model)."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

from pydantic import ValidationError

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import latex_digest as ld  # noqa: E402
from latex_digest import (  # noqa: E402
    DigestMacrosReply,
    DigestReply,
    DigestStale,
    HeadingCommand,
    MacroDef,
    SCHEMA_VERSION,
    TheoremDef,
    Unresolved,
    build_payload,
    check_unresolved_row,
    consistency_problems,
    coverage_problems,
    heading_coverage_problems,
    required_sites,
    reuse_ok,
    trim_and_build_unresolved,
)
from src.llm import ModelFailed, Truncated  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402
from test_latex_digest_calls import FakeAsk, _src  # noqa: E402


class TestP10bAUnresolvedAndLeftover(unittest.TestCase):
    def test_code_writes_leftover_and_empty_model_unresolved_passes(self):
        import tempfile
        local = {"mypkg.sty": r"\newcommand{\a}{\b}\newcommand{\b}{Z}\newcommand{\@hid}{H}\def\@ internal{I}"}
        main = r"\documentclass{article}\usepackage{mypkg}\begin{document}\a\end{document}"
        req, leftover = required_sites(main, local, {"mypkg"})
        with tempfile.TemporaryDirectory() as td:
            fdir = Path(td)
            (fdir / "mypkg.sty").write_text(local["mypkg.sty"], encoding="utf-8")
            payload = build_payload(main, fdir, req, leftover, ["mypkg"])
        self.assertIn("[internal: listed by code, no row]", payload)
        self.assertNotIn("goes into the file's unresolved name list", payload)

        macros = [
            MacroDef(name="a", kind="newcommand", source=r"\newcommand{\a}{\b}", body=r"\b", location="mypkg.sty"),
            MacroDef(name="b", kind="newcommand", source=r"\newcommand{\b}{Z}", body="Z", location="mypkg.sty"),
        ]
        self.assertEqual(coverage_problems(req, leftover, macros, [], [], [], [], main), [])

        merged, ignored = trim_and_build_unresolved(leftover, [])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["file"], "mypkg.sty")
        self.assertEqual(merged[0]["by"], "code")
        self.assertEqual(merged[0]["reason"], "internal, not reached by user-level names")
        self.assertIn("@hid", merged[0]["names"])
        self.assertEqual(ignored, [])

    def test_valid_and_invalid_model_unresolved_rows(self):
        local = {"mypkg.sty": r"\newcommand{\@hid}{H}" + "\n" + r"\expandafter\def\csname foo\endcsname{bar}"}
        main = r"\documentclass{article}\usepackage{mypkg}\begin{document}x\end{document}"
        _req, leftover = required_sites(main, local, {"mypkg"})

        valid_u = Unresolved(
            source=r"\expandafter\def\csname foo\endcsname{bar}",
            reason="cannot_tell_meaning",
            file="mypkg.sty",
            names=["expandafter", "foo"],
            note="csname construct",
        )
        self.assertEqual(check_unresolved_row(valid_u, main, local, {"mypkg"}), [])

        bad_src = Unresolved(
            source=r"\not_in_file{xyz}",
            reason="cannot_tell_meaning",
            file="mypkg.sty",
            names=["not_in_file"],
        )
        probs_src = check_unresolved_row(bad_src, main, local, {"mypkg"})
        self.assertTrue(any("not verbatim" in p for p in probs_src), probs_src)

        bad_name = Unresolved(
            source=r"\expandafter\def\csname foo\endcsname{bar}",
            reason="cannot_tell_meaning",
            file="mypkg.sty",
            names=["nonexistent_name"],
        )
        probs_name = check_unresolved_row(bad_name, main, local, {"mypkg"})
        self.assertTrue(any("does not occur in source" in p for p in probs_name), probs_name)

        # Trimming names that repeat code's leftover list for that file
        u_with_dup = Unresolved(
            source=r"\newcommand{\@hid}{H}",
            reason="cannot_tell_meaning",
            file="mypkg.sty",
            names=["@hid", "newcommand"],
        )
        merged, ignored = trim_and_build_unresolved(leftover, [u_with_dup])
        self.assertEqual(ignored, [{"file": "mypkg.sty", "name": "@hid"}])
        model_rows = [r for r in merged if r["by"] == "model"]
        self.assertEqual(len(model_rows), 1)
        self.assertEqual(model_rows[0]["names"], ["newcommand"])


class TestP10bBEnumsBoundsAndSchemaVersion(unittest.TestCase):
    def test_enums_reject_invalid_values(self):
        with self.assertRaises(ValidationError):
            MacroDef(name="x", kind="invented_kind")
        with self.assertRaises(ValidationError):
            HeadingCommand(name="x", produces="subsubparagraph")
        with self.assertRaises(ValidationError):
            HeadingCommand(name="x", produces="section", origin="other-origin")
        with self.assertRaises(ValidationError):
            Unresolved(source="x", reason="internal, not reached by user-level names", file="a.sty")

    def test_max_length_bounds_reject_overlong_fields(self):
        with self.assertRaises(ValidationError):
            MacroDef(name="x", meaning="a" * 301)
        with self.assertRaises(ValidationError):
            MacroDef(name="x", location="a" * 201)
        with self.assertRaises(ValidationError):
            HeadingCommand(name="x", produces="section", reason="a" * 301)
        with self.assertRaises(ValidationError):
            HeadingCommand(name="x", produces="section", location="a" * 201)
        with self.assertRaises(ValidationError):
            TheoremDef(env="thm", printed_name="Theorem", counter="thm", style="a" * 41, source="x")
        with self.assertRaises(ValidationError):
            Unresolved(source="x", reason="cannot_tell_meaning", file="a.sty", note="a" * 201)
        with self.assertRaises(ValidationError):
            Unresolved(source="x", reason="cannot_tell_meaning", file="a.sty", names=["n"] * 51)

    def test_t_schema_has_enums_max_items_and_no_unresolved_kind(self):
        from google.genai._transformers import t_schema

        s_full = t_schema(None, DigestReply).model_dump(exclude_none=True)
        s_mac = t_schema(None, DigestMacrosReply).model_dump(exclude_none=True)
        for s in (s_full, s_mac):
            m_props = s["properties"]["macros"]["items"]["properties"]
            self.assertEqual(len(m_props["kind"]["enum"]), 15)
            u_props = s["properties"]["unresolved"]["items"]["properties"]
            self.assertEqual(
                u_props["reason"]["enum"],
                ["cannot_tell_meaning", "depends_on_runtime_state", "defined_outside_archive"],
            )
            self.assertEqual(str(u_props["names"]["max_items"]), "50")
            self.assertNotIn("kind", u_props)
        h_props = s_full["properties"]["heading_commands"]["items"]["properties"]
        self.assertEqual(
            h_props["produces"]["enum"],
            ["part", "chapter", "section", "subsection", "subsubsection", "paragraph", "subparagraph", "new-level"],
        )
        self.assertEqual(h_props["origin"]["enum"], ["class-knowledge"])

    def test_test_paper_nips14_27_leftover_names_in_site_order(self):
        root = Path(__file__).resolve().parents[2]
        out_src = root / "data" / "output" / "1406.2661v1_authorheads" / "01_sources"
        flat = (out_src / "main_flat.tex").read_text(encoding="utf-8")
        files_dir = out_src / "files"
        local = ld.file_texts(flat, files_dir)
        loaded = ld.scan_loaded_files(flat, files_dir)
        _req, leftover = required_sites(flat, local, set(loaded))
        merged, _ign = trim_and_build_unresolved(leftover, [])
        self.assertEqual(len(merged), 1)
        self.assertEqual(merged[0]["file"], "nips14submit_e.sty")
        self.assertEqual(merged[0]["by"], "code")
        self.assertEqual(len(merged[0]["names"]), 27)
        req_marker = json.loads(
            (root / "data" / "output" / "1406.2661v1_authorheads" / "03_latex_digest" / "required_sites.json").read_text(encoding="utf-8")
        )
        self.assertEqual(merged[0]["names"], req_marker["unresolved"]["nips14submit_e.sty"])


    def test_schema_version_is_4_and_reuse_rejects_v1(self):
        self.assertEqual(SCHEMA_VERSION, 4)
        flat = r"\documentclass{article}\begin{document}hi\end{document}"
        with self.assertRaises(DigestStale) as ctx:
            reuse_ok({"schema_version": 1}, flat, None)
        self.assertIn("digest schema_version 1 is not 4; rerun with --update", str(ctx.exception))

    def test_ceiling_medium_45_and_high_10(self):
        self.assertEqual(ld.digest_output_ceiling("medium", 45), 39500)
        self.assertEqual(ld.digest_output_ceiling("high", 10), 65536)


class TestP10bESectionsCallBoundedFixesAndHeadingCoverage(TempPaper):
    def _write_src_with_heading(self, n_macros: int = 5):
        defs = [r"\newcommand{\mysection}[1]{\section{#1}}"]
        defs += [rf"\newcommand{{\m{i:03d}}}{{x{i}}}" for i in range(n_macros)]
        body = r"\mysection{Intro} " + " ".join(rf"\m{i:03d}" for i in range(n_macros))
        tex = "\\documentclass{article}\n" + "\n".join(defs) + "\n\\begin{document}\n" + body + "\n\\end{document}\n"
        src = self.dir / "01_sources"
        src.mkdir(exist_ok=True)
        (src / "main_flat.tex").write_text(tex, encoding="utf-8")
        return tex

    def test_e1_call_a_truncated_with_macro_slice_runs_sections_and_b(self):
        self._write_src_with_heading(5)
        fake = FakeAsk()
        fake.raise_for["paper"] = Truncated("cut on A", call_id="cid-a")
        fake.by_item["sections"] = DigestReply(
            macros=[],
            heading_commands=[
                HeadingCommand(
                    name="mysection",
                    produces="section",
                    nargs=1,
                    title_arg=True,
                    star_from_call=False,  # schema 4: checked against the definition (not a bare alias)
                    source=r"\newcommand{\mysection}[1]{\section{#1}}",
                    location="main_flat.tex preamble",
                )
            ],
        )
        rows = [
            MacroDef(
                name="mysection",
                kind="newcommand",
                nargs=1,
                body=r"\section{#1}",
                source=r"\newcommand{\mysection}[1]{\section{#1}}",
                location="main_flat.tex preamble",
            )
        ] + [
            MacroDef(
                name=f"m{i:03d}",
                kind="newcommand",
                nargs=0,
                body=f"x{i}",
                source=rf"\newcommand{{\m{i:03d}}}{{x{i}}}",
                location="main_flat.tex preamble",
            )
            for i in range(5)
        ]
        fake.by_item["digest_01"] = DigestMacrosReply(macros=rows)

        with mock.patch("src.llm.ask", fake):
            rc = ld.run_digest(self.pid, "m", "medium", True)
        self.assertEqual(rc, 0)
        items = [c["item"] for c in fake.calls]
        self.assertEqual(items, ["paper", "sections", "digest_01"])
        sec_call = fake.calls[1]
        self.assertEqual(sec_call["schema"], "DigestReply")
        self.assertIn(ld.NO_MACROS_EXTRA, sec_call["payload"])  # rerun6: also names non_heading_commands
        stored = json.loads((self.dir / "03_latex_digest" / "latex_digest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(stored["heading_commands"]), 1)
        self.assertEqual(stored["heading_commands"][0]["name"], "mysection")
        paper_rec = stored["calls"][0]
        self.assertEqual(paper_rec["item"], "paper")
        self.assertEqual(paper_rec["outcome"], "truncated")
        self.assertEqual(paper_rec["superseded_by"], ["sections", "digest_01"])

    def test_e1_sections_truncated_raises_model_failed(self):
        self._write_src_with_heading(5)
        fake = FakeAsk()
        fake.raise_for["paper"] = Truncated("cut on A", call_id="cid-a")
        fake.raise_for["sections"] = Truncated("cut on sections", call_id="cid-sec")
        with mock.patch("src.llm.ask", fake):
            with self.assertRaises(ModelFailed) as ctx:
                ld.run_digest(self.pid, "m", "medium", True)
        self.assertIn("sections: reply cut at MAX_TOKENS", str(ctx.exception))

    def test_e2_call_a_truncated_without_macro_slice_raises_model_failed(self):
        src = self.dir / "01_sources"
        src.mkdir(exist_ok=True)
        (src / "main_flat.tex").write_text(_src(150), encoding="utf-8")
        fake = FakeAsk()
        fake.raise_for["paper"] = Truncated("cut on A", call_id="cid-a")
        fake.raise_for["paper_lower"] = Truncated("cut again", call_id="cid-a2")  # rerun6: one retry, less thinking
        with mock.patch("src.llm.ask", fake):
            with self.assertRaises(ModelFailed) as ctx:
                ld.run_digest(self.pid, "m", "medium", True)
        self.assertIn("call A truncated with no macro slice", str(ctx.exception))
        self.assertEqual([(c["item"], c["thinking"]) for c in fake.calls], [("paper", "medium"), ("paper_lower", "low")])
        for c in fake.calls:  # without a macro slice call A is told to send no macro rows
            self.assertIn(ld.NO_MACROS_EXTRA, c["payload"])

    def test_e3_global_problem_stops_after_4_attempts(self):
        self._write_src_with_heading(1)
        fake = FakeAsk()
        # Return macros without mysection's heading_commands row on paper and every fix round
        macros = [
            MacroDef(
                name="mysection",
                kind="newcommand",
                nargs=1,
                body=r"\section{#1}",
                source=r"\newcommand{\mysection}[1]{\section{#1}}",
                location="main_flat.tex preamble",
            ),
            MacroDef(
                name="m000",
                kind="newcommand",
                nargs=0,
                body="x0",
                source=r"\newcommand{\m000}{x0}",
                location="main_flat.tex preamble",
            ),
        ]
        fake.by_item["paper"] = DigestReply(macros=macros, heading_commands=[])
        for i in range(1, 6):
            fake.by_item[f"fix_{i:02d}"] = DigestReply(macros=[], heading_commands=[])
        with mock.patch("src.llm.ask", fake):
            with self.assertRaises(ModelFailed) as ctx:
                ld.run_digest(self.pid, "m", "medium", True)
        self.assertIn("still failing after 4 attempts", str(ctx.exception))
        fix_items = [c["item"] for c in fake.calls if c["item"].startswith("fix_")]
        self.assertEqual(fix_items, ["fix_01", "fix_02", "fix_03"])

    def test_e4_heading_coverage_cases(self):
        # 1. Direct wrapper \newcommand{\mysec}[1]{\section{#1}}
        m_mysec = MacroDef(
            name="mysec", kind="newcommand", nargs=1, body=r"\section{#1}",
            source=r"\newcommand{\mysec}[1]{\section{#1}}", location="main_flat.tex preamble",
        )
        self.assertEqual(
            heading_coverage_problems([m_mysec], []),
            [r"\mysec expands to \section but has no heading_commands or non_heading_commands row"],
        )

        # 2. Two-step wrapper \a -> \b -> \subsection
        m_a = MacroDef(name="a", kind="newcommand", nargs=1, body=r"\b{#1}", source=r"\newcommand{\a}[1]{\b{#1}}")
        m_b = MacroDef(name="b", kind="newcommand", nargs=1, body=r"\subsection{#1}", source=r"\newcommand{\b}[1]{\subsection{#1}}")
        probs_2step = heading_coverage_problems([m_a, m_b], [])
        self.assertIn(r"\a expands to \subsection but has no heading_commands or non_heading_commands row", probs_2step)
        self.assertIn(r"\b expands to \subsection but has no heading_commands or non_heading_commands row", probs_2step)

        # 3. \def\ssec#1{\subsubsection*{#1}} and \acksec -> \ssec{Acknowledgments}
        m_ssec = MacroDef(name="ssec", kind="def", nargs=1, body=r"\subsubsection*{#1}", source=r"\def\ssec#1{\subsubsection*{#1}}")
        m_ack = MacroDef(name="acksec", kind="newcommand", nargs=0, body=r"\ssec{Acknowledgments}", source=r"\newcommand{\acksec}{\ssec{Acknowledgments}}")
        h_ack = HeadingCommand(name="acksec", produces="subsubsection", starred=True, title_arg=False, fixed_title="Acknowledgments", source=r"\newcommand{\acksec}{\ssec{Acknowledgments}}")
        self.assertEqual(
            heading_coverage_problems([m_ssec, m_ack], [h_ack]),
            [r"\ssec expands to \subsubsection but has no heading_commands or non_heading_commands row"],
        )
        h_ssec = HeadingCommand(name="ssec", produces="subsubsection", starred=True, title_arg=True, nargs=1, source=r"\def\ssec#1{\subsubsection*{#1}}")
        self.assertEqual(heading_coverage_problems([m_ssec, m_ack], [h_ack, h_ssec]), [])

        # 4. \let\heading\section
        m_let = MacroDef(name="heading", kind="let", nargs=0, let_target="section", source=r"\let\heading\section")
        self.assertEqual(
            heading_coverage_problems([m_let], []),
            [r"\heading expands to \section but has no heading_commands or non_heading_commands row"],
        )

        # 5. \renewcommand\section{...} (standard name) -> NOT flagged
        m_std = MacroDef(name="section", kind="renewcommand", nargs=1, body=r"\@startsection{section}{1}{0pt}{1ex}{1ex}{\normalfont}", source=r"\renewcommand{\section}[1]{}")
        self.assertEqual(heading_coverage_problems([m_std], []), [])

        # 6. \newcommand{\tocline}{\addcontentsline{toc}{section}{X}} -> NOT flagged
        m_toc = MacroDef(name="tocline", kind="newcommand", nargs=0, body=r"\addcontentsline{toc}{section}{X}", source=r"\newcommand{\tocline}{\addcontentsline{toc}{section}{X}}")
        self.assertEqual(heading_coverage_problems([m_toc], []), [])


if __name__ == "__main__":
    unittest.main()
