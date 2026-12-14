"""Structure payload includes whole heading-number settings (Issue example)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from structure import collect_heading_number_settings, payload, verbatim_labels  # noqa: E402


ISSUE_PREAMBLE = r"""
\documentclass{article}
\setcounter{secnumdepth}{1}
\makeatletter
\def\thesubsection{\arabic{subsection}}
\renewcommand\@seccntformat[1]{\S\csname the#1\endcsname.\quad}
\makeatother
\renewcommand{\thesection}%
  {\Roman{section}}
\usepackage[title]{appendix}
"""


class CollectSettings(unittest.TestCase):
    def test_issue_example_is_whole(self):
        rows = collect_heading_number_settings(ISSUE_PREAMBLE)
        blob = "\n".join(s for _, s in rows)
        self.assertIn(r"\setcounter{secnumdepth}{1}", blob)
        self.assertIn(r"\def\thesubsection{\arabic{subsection}}", blob)
        self.assertIn(r"\renewcommand\@seccntformat[1]{\S\csname the#1\endcsname.\quad}", blob)
        self.assertIn(r"\renewcommand{\thesection}", blob)
        self.assertIn(r"\Roman{section}", blob)
        self.assertIn(r"\usepackage[title]{appendix}", blob)
        self.assertNotIn(r"\renewcommand{\thesection}%", blob)

    def test_titleformat_star(self):
        src = r"\titleformat*{\section}{\large\bfseries}"
        rows = collect_heading_number_settings(src)
        self.assertEqual(len(rows), 1)
        self.assertIn(r"\titleformat*{\section}{\large\bfseries}", rows[0][1])

    def test_appendix_wrapper_is_one_unit(self):
        """REVIEW_2026-12-14 N9: settings inside \\renewcommand\\appendix{..} apply only there."""
        src = (r"\makeatletter\renewcommand\appendix{\par\setcounter{section}{0}"
               r"\renewcommand\thesection{\Alph{section}}}\makeatother")
        rows = collect_heading_number_settings(src)
        self.assertEqual(len(rows), 1, rows)
        self.assertEqual(rows[0][1], r"\renewcommand\appendix{\par\setcounter{section}{0}"
                                     r"\renewcommand\thesection{\Alph{section}}}")
        add = r"\g@addto@macro\appendix{\renewcommand\thesection{\Alph{section}}}\setcounter{secnumdepth}{2}"
        rows = collect_heading_number_settings(add)
        self.assertEqual([r for _, r in rows],
                         [r"\g@addto@macro\appendix{\renewcommand\thesection{\Alph{section}}}",
                          r"\setcounter{secnumdepth}{2}"])
        # a plain macro without heading settings is not shown
        self.assertEqual(collect_heading_number_settings(r"\newcommand\foo{\textbf{x}}"), [])

    def test_titleformat_does_not_swallow_next_heading(self):
        src = r"\titleformat*{\section}{\large\bfseries}\titleformat*{\subsection}{\it}"
        self.assertEqual([r for _, r in collect_heading_number_settings(src)],
                         [r"\titleformat*{\section}{\large\bfseries}", r"\titleformat*{\subsection}{\it}"])
        body = r"\titleformat*{\section}{\bf}\section{Intro} Text."
        self.assertEqual([r for _, r in collect_heading_number_settings(body)], [r"\titleformat*{\section}{\bf}"])
        full = r"\titleformat{\section}{\bf}{\thesection.}{1em}{}\section{Intro}"
        self.assertEqual([r for _, r in collect_heading_number_settings(full)],
                         [r"\titleformat{\section}{\bf}{\thesection.}{1em}{}"])
        full_opts = r"\titleformat{\section}[hang]{\bf}{\thesection}{1em}{}[\hrule] Text"
        self.assertEqual([r for _, r in collect_heading_number_settings(full_opts)],
                         [r"\titleformat{\section}[hang]{\bf}{\thesection}{1em}{}[\hrule]"])

    def test_addtoreset_collected(self):
        rows = collect_heading_number_settings(r"\makeatletter\@addtoreset{section}{part}\@addtoreset{figure}{section}")
        self.assertEqual([r for _, r in rows], [r"\@addtoreset{section}{part}"])

    def test_payload_shows_issue_settings_and_body_offset(self):
        body = r"\setcounter{section}{0}\section{Appendix}"
        text = payload(ISSUE_PREAMBLE, body, [{
            "id": "h01", "start": 20, "end": 40, "command": "section",
            "starred": False, "title": "Appendix",
        }])
        self.assertIn("HEADING-NUMBER SETTINGS", text)
        self.assertIn("secnumdepth", text)
        self.assertIn(r"\def\thesubsection{\arabic{subsection}}", text)
        self.assertIn(r"\S\csname the#1\endcsname", text)
        self.assertIn(r"\Roman{section}", text)
        self.assertIn("SETTINGS IN THE BODY", text)
        self.assertIn(r"\setcounter{section}{0}", text)

    def test_local_cls_settings(self):
        text = payload(
            r"\documentclass{dummycls}",
            r"\section{A}",
            [{"id": "h01", "start": 0, "end": 12, "command": "section", "starred": False, "title": "A"}],
            local_files={"dummycls.cls": r"\setcounter{secnumdepth}{3}\renewcommand{\thesection}{\arabic{section}}"},
        )
        self.assertIn("dummycls.cls", text)
        self.assertIn("secnumdepth", text)

    def test_prompt_does_not_ask_for_corrected_numbers(self):
        core = (Path(__file__).resolve().parents[2] / "prompts" / "structure" / "core.md").read_text(encoding="utf-8")
        self.assertNotIn("corrected number", core)
        self.assertNotIn("`III`", core)
        self.assertIn("do not invent", core)

    def test_verbatim_labels_still_copies_printed(self):
        d = {"id": "h1", "printed_label": "VI.", "label": "III"}
        changed = verbatim_labels([d])
        self.assertTrue(changed)
        self.assertEqual(d["label"], "VI")


if __name__ == "__main__":
    unittest.main()
