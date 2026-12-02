"""Rerun6 (2610.35037): \\mynewtheorem{#1}{#2} = \\newaliascnt{#1}{dummy}\\newtheorem{#1}[#1]{#2},
so every wrapper-made theorem shares the dummy counter. Code now reads that itself."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from latex_digest import (  # noqa: E402
    MacroDef, TheoremDef, code_theorems, locate_all, standard_preamble, theorem_problems, wrapper_theorems,
)
from src.texutil import split_document  # noqa: E402

FLAT = r"""\documentclass{article}
\usepackage{aliascnt}
\newtheorem{dummy}{***}
\newcommand{\mynewtheorem}[2]{
  \newaliascnt{#1}{dummy}
  \newtheorem{#1}[#1]{#2}
  \aliascntresetthe{#1}
}
\theoremstyle{plain}
  \mynewtheorem{theorem}{Theorem}
  \newtheorem{thm}{Theorem}
\theoremstyle{definition}
  \mynewtheorem{definition}{Definition}
\newaliascnt{lemma}{thm}
\newtheorem{lemma}[lemma]{Lemma}
\newtheorem*{rem}{Remark}
\begin{document}
x
\end{document}
"""
WRAP = MacroDef(name="mynewtheorem", kind="newcommand", nargs=2,
                body="\n  \\newaliascnt{#1}{dummy}\n  \\newtheorem{#1}[#1]{#2}\n  \\aliascntresetthe{#1}\n",
                source="\\newcommand{\\mynewtheorem}[2]{\n  \\newaliascnt{#1}{dummy}\n  \\newtheorem{#1}[#1]{#2}\n  \\aliascntresetthe{#1}\n}",
                location="main_flat.tex preamble")


def thm(env, name, counter, style="plain", numbered=True, source=""):
    return TheoremDef(env=env, printed_name=name, counter=counter, numbered=numbered, style=style,
                      source=source or f"\\mynewtheorem{{{env}}}{{{name}}}")


class Counters(unittest.TestCase):
    def setUp(self):
        self.pre, _b, _ = split_document(FLAT)
        self.sites = locate_all(FLAT, {})
        self.direct = code_theorems(self.pre)
        self.wrapped = wrapper_theorems(self.pre, [WRAP], self.direct, self.sites)

    def test_direct_alias_is_resolved(self):
        by = {t["env"]: t for t in self.direct}
        self.assertEqual(by["lemma"]["counter"], "thm")  # \newaliascnt{lemma}{thm}
        self.assertEqual(by["thm"]["counter"], "thm")
        self.assertFalse(by["rem"]["numbered"])

    def test_wrapper_theorems_read_by_code(self):
        by = {t["env"]: t for t in self.wrapped}
        self.assertEqual(set(by), {"theorem", "definition"})
        self.assertEqual(by["theorem"]["counter"], "dummy")
        self.assertEqual(by["definition"]["counter"], "dummy")
        self.assertEqual(by["definition"]["style"], "definition")
        self.assertEqual(by["theorem"]["printed_name"], "Theorem")

    def model(self, theorem_counter):
        return [
            TheoremDef(env="dummy", printed_name="***", counter="dummy", source=r"\newtheorem{dummy}{***}"),
            thm("theorem", "Theorem", theorem_counter),
            TheoremDef(env="thm", printed_name="Theorem", counter="thm", source=r"\newtheorem{thm}{Theorem}"),
            thm("definition", "Definition", "dummy", style="definition"),
            TheoremDef(env="lemma", printed_name="Lemma", counter="thm", style="definition",
                       source=r"\newtheorem{lemma}[lemma]{Lemma}"),
            TheoremDef(env="rem", printed_name="Remark", counter="", numbered=False, style="definition",
                       source=r"\newtheorem*{rem}{Remark}"),
        ]

    def test_wrong_counter_is_hard(self):
        probs = theorem_problems(self.model("theorem"), self.direct + self.wrapped, self.sites)
        self.assertEqual(probs, ["theorem theorem: counter model='theorem' code='dummy'"])

    def test_right_counter_passes_and_preamble_shares_it(self):
        rows = self.model("dummy")
        self.assertEqual(theorem_problems(rows, self.direct + self.wrapped, self.sites), [])
        pre = standard_preamble([r.model_dump() for r in rows])
        self.assertIn(r"\newtheorem{theorem}[dummy]{Theorem}", pre)
        self.assertIn(r"\newtheorem{lemma}[thm]{Lemma}", pre)

    def test_missing_wrapper_theorem_is_reported(self):
        rows = [r for r in self.model("dummy") if r.env != "definition"]
        probs = theorem_problems(rows, self.direct + self.wrapped, self.sites)
        self.assertIn("theorem definition: only code has it (the model must give the full table)", probs)

    def test_no_wrapper_no_rows(self):
        self.assertEqual(wrapper_theorems(self.pre, [], self.direct, self.sites), [])


if __name__ == "__main__":
    unittest.main()
