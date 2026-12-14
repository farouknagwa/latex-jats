"""Shared heading finder and consumers."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import structure  # noqa: E402
from src.headings import find_heading_calls, find_headings, heading_rows  # noqa: E402
from src.texutil import split_document  # noqa: E402


BODY = r"""
\section{Intro}
\subsection*{Star}
\section[short]{Long title}
\mysection{Related work}
\heading*{X}
\acksec
\section{Later}
"""

DIGEST = {
    "heading_commands": [
        {"name": "mysection", "produces": "section", "nargs": 1, "title_arg": True, "short_arg": False,
         "source": r"\newcommand{\mysection}[1]{\section{#1}}", "prefix": "", "suffix": r"\label{sec:#1}",
         "location": "main_flat.tex preamble", "star_from_call": True},
        {"name": "heading", "produces": "section", "nargs": 0, "title_arg": False, "title_after_call": True,
         "short_arg": True, "source": r"\let\heading\section", "location": "main_flat.tex preamble",
         "star_from_call": True},
        {"name": "acksec", "produces": "subsubsection", "nargs": 0, "title_arg": False,
         "fixed_title": "Acknowledgments", "starred": True, "star_from_call": False,
         "source": r"\newcommand{\acksec}{\subsubsection*{Acknowledgments}}",
         "location": "main_flat.tex preamble"},
    ]
}

FLAT = r"\documentclass{article}\newcommand{\mysection}[1]{\section{#1}}\let\heading\section" \
       r"\newcommand{\acksec}{\subsubsection*{Acknowledgments}}\begin{document}" + BODY + r"\end{document}"


class FinderForms(unittest.TestCase):
    def test_offsets_body_relative_and_star_and_optional(self):
        _, body, _ = split_document(FLAT)
        rows = find_headings(body, DIGEST, flat=FLAT)
        cmds = [r for r in rows if "command" in r]
        intro = next(r for r in cmds if r["title"] == "Intro")
        self.assertEqual(intro["command"], "section")
        self.assertFalse(intro["starred"])
        self.assertGreaterEqual(intro["end"] - intro["start"], len(r"\section{Intro}"))
        star = next(r for r in cmds if r["title"] == "Star")
        self.assertTrue(star["starred"])
        long = next(r for r in cmds if r["title"] == "Long title")
        self.assertEqual(long.get("short_title"), "short")
        via = next(r for r in cmds if r.get("via") == "mysection")
        self.assertEqual(via["command"], "section")
        self.assertEqual(via["title"], "Related work")
        self.assertIn(r"\label{sec:Related work}", via.get("suffix") or "")
        bare = next(r for r in cmds if r.get("via") == "heading")
        self.assertEqual(bare["title"], "X")
        self.assertTrue(bare["starred"])
        ack = next(r for r in cmds if r.get("via") == "acksec")
        self.assertEqual(ack["title"], "Acknowledgments")
        self.assertEqual(ack["command"], "subsubsection")

    def test_no_heading_commands_matches_today(self):
        _, body, _ = split_document(r"\documentclass{article}\begin{document}\section{A}\subsection{B}\end{document}")
        today = structure.find_headings(body)
        ours = find_headings(body, None)
        keys = ("command", "starred", "start", "end", "title", "short_title")
        self.assertEqual([{k: r[k] for k in keys} for r in today],
                         [{k: r[k] for k in keys} for r in ours])

    def test_skip_body_definition_phantom(self):
        flat = r"\documentclass{article}\begin{document}" \
               r"\newcommand{\mysection}[1]{\section{#1}}\mysection{Real}" \
               r"\end{document}"
        _, body, _ = split_document(flat)
        digest = {"heading_commands": [{
            "name": "mysection", "produces": "section", "nargs": 1, "title_arg": True,
            "source": r"\newcommand{\mysection}[1]{\section{#1}}",
            "location": "main_flat.tex body",
        }]}
        rows = [r for r in find_headings(body, digest, flat=flat) if "command" in r]
        titles = [r["title"] for r in rows]
        self.assertIn("Real", titles)
        self.assertNotIn("#1", titles)

    def test_providecommand_does_not_override(self):
        specs = heading_rows(FLAT, {
            "heading_commands": [
                {"name": "section", "produces": "section", "kind": "providecommand",
                 "source": r"\providecommand{\section}{\relax}", "location": "main_flat.tex preamble"},
            ]
        })
        # standard section spec remains
        std = [s for s in specs if s["name"] == "section" and s.get("origin") == "standard"]
        self.assertTrue(std)

    def test_new_level_mapping(self):
        specs = heading_rows("", {"heading_commands": [{
            "name": "topic", "produces": "new-level", "startsection_level": 3,
            "source": r"\newcommand{\topic}{\@startsection{topic}{3}}",
        }]})
        row = next(s for s in specs if s["name"] == "topic")
        self.assertEqual(row["produces"], "subsection")

    def test_unused_optional_arg_is_consumed_when_short_arg_false(self):
        """\\topic[2][]{\\section{#2}}: [nets] is not a heading short title, but it is still #1."""
        flat = (
            r"\documentclass{article}\providecommand{\topic}[2][]{\section{#2}}"
            r"\begin{document}\topic[nets]{Adversarial nets}\end{document}"
        )
        _, body, _ = split_document(flat)
        digest = {"heading_commands": [{
            "name": "topic", "produces": "section", "nargs": 2, "default": "",
            "title_arg": True, "short_arg": False, "star_from_call": False,
            "source": r"\providecommand{\topic}[2][]{\section{#2}}",
            "location": "main_flat.tex preamble",
        }]}
        rows = [r for r in find_headings(body, digest, flat=flat) if "command" in r]
        topic = next(r for r in rows if r.get("via") == "topic")
        self.assertEqual(topic["title"], "Adversarial nets")
        self.assertIsNone(topic.get("short_title"))
        self.assertEqual(topic.get("optional_arg"), "nets")

    def test_arguments_after_the_title_are_part_of_the_call(self):
        """REVIEW_2026-12-14 N12: \\topic{gan}{Adversarial nets}{sec:a} -- {sec:a} is not body text."""
        flat = (r"\documentclass{article}\newcommand{\topic}[3]{\section{#2}}"
                r"\newcommand{\relwork}[1]{\section{Related Work}}"
                r"\begin{document}\topic{gan}{Adversarial nets}{sec:a} Text.\relwork{x} More.\end{document}")
        _, body, _ = split_document(flat)
        digest = {"heading_commands": [
            {"name": "topic", "produces": "section", "nargs": 3, "title_arg": True, "title_arg_n": 2,
             "short_arg": False, "star_from_call": False, "source": r"\newcommand{\topic}[3]{\section{#2}}",
             "location": "main_flat.tex preamble"},
            {"name": "relwork", "produces": "section", "nargs": 1, "title_arg": False,
             "fixed_title": "Related Work", "short_arg": False, "star_from_call": False,
             "source": r"\newcommand{\relwork}[1]{\section{Related Work}}", "location": "main_flat.tex preamble"},
        ]}
        rows = [r for r in find_headings(body, digest, flat=flat) if "command" in r]
        topic = next(r for r in rows if r.get("via") == "topic")
        self.assertEqual(topic["title"], "Adversarial nets")
        self.assertEqual(body[topic["end"]:].lstrip()[:5], "Text.")
        rel = next(r for r in rows if r.get("via") == "relwork")
        self.assertEqual(body[rel["end"]:].lstrip()[:5], "More.")

    def test_refresh_offsets_copies_via(self):
        old = {"headings": [{"id": "h01", "command": "section", "title": "Related work",
                             "start": 0, "end": 1}]}
        new = [{"id": "h01", "command": "section", "title": "Related work",
                "start": 10, "end": 40, "via": "mysection", "prefix": r"\clearpage",
                "suffix": "", "runs_appendix": False}]
        self.assertTrue(structure.refresh_offsets(old, new))
        self.assertEqual(old["headings"][0]["start"], 10)
        self.assertEqual(old["headings"][0]["via"], "mysection")
        self.assertEqual(old["headings"][0]["prefix"], r"\clearpage")

    def test_title_is_second_mandatory_argument(self):
        flat = (
            r"\documentclass{article}\newcommand{\topic}[2]{\section{#2}}"
            r"\begin{document}\topic{gan}{Adversarial nets}\end{document}"
        )
        _, body, _ = split_document(flat)
        digest = {"heading_commands": [{
            "name": "topic", "produces": "section", "nargs": 2, "title_arg": True, "title_arg_n": 2,
            "short_arg": False, "star_from_call": False,
            "source": r"\newcommand{\topic}[2]{\section{#2}}",
            "location": "main_flat.tex preamble",
        }]}
        rows = [r for r in find_headings(body, digest, flat=flat) if "command" in r]
        topic = next(r for r in rows if r.get("via") == "topic")
        self.assertEqual(topic["title"], "Adversarial nets")

    def test_class_knowledge_addsec_is_found(self):
        flat = (
            r"\documentclass{scrartcl}\begin{document}\addsec{Unnumbered}\section{Numbered}\end{document}"
        )
        _, body, _ = split_document(flat)
        digest = {"heading_commands": [{
            "name": "addsec", "produces": "section", "nargs": 1, "title_arg": True,
            "starred": True, "star_from_call": False, "origin": "class-knowledge",
            "package": "scrartcl", "source": "", "reason": "KOMA-Script unnumbered section",
        }]}
        rows = [r for r in find_headings(body, digest, flat=flat) if "command" in r]
        add = next(r for r in rows if r.get("via") == "addsec")
        self.assertEqual(add["title"], "Unnumbered")
        self.assertEqual(add["command"], "section")
        self.assertTrue(add["starred"])


class FrontAck(unittest.TestCase):
    def test_ack_spans_without_heading_commands_unchanged(self):
        import front
        flat = r"\documentclass{article}\begin{document}\section{A}\section{Acknowledgements}Thanks.\section{B}\end{document}"
        b1, s1 = front.ack_spans(flat, None)
        b2, s2 = front.ack_spans(flat, None, heading_commands=None)
        self.assertEqual(s1, s2)


if __name__ == "__main__":
    unittest.main()
