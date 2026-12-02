"""Regression (2112.10752): figure macros whose body \\renewcommand-s a path helper were
treated as complex, never expanded, and 14 figures vanished."""
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import latex_digest as digest_stage  # noqa: E402
from src.texutil import collect_macros, expand_macros  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402

PRE = r"""\newcommand{\impath}{x}
\newcommand{\cows}{
\begin{figure}
\renewcommand{\impath}[1]{img/##1}
\includegraphics{\impath{cow}}
\caption{C}
\end{figure}
}
\newcommand{\mkthm}[1]{\newtheorem{#1}{T}}
"""


class LocalDefs(unittest.TestCase):
    def test_figure_macro_inlined(self):
        macros = collect_macros(PRE)[0]
        body = macros["cows"].body
        self.assertNotIn("renewcommand", body)
        self.assertIn("\\includegraphics{img/cow}", body)
        self.assertIn("\\begin{figure}", expand_macros("\\cows", macros))

    def test_defining_macro_untouched(self):
        self.assertIn("newtheorem", collect_macros(PRE)[0]["mkthm"].body)


class DigestReuse(TempPaper):
    def test_existing_digest_without_update_is_reused(self):
        src = self.dir / "01_sources"
        src.mkdir()
        (src / "main_flat.tex").write_text(
            r"\documentclass{article}\begin{document}x\end{document}", encoding="utf-8"
        )
        digest_dir = self.dir / "03_latex_digest"
        digest_dir.mkdir()
        digest = digest_dir / "latex_digest.json"
        digest.write_text(json.dumps({"schema_version": 4, "simple_macros": {}, "marker": "keep"}, indent=2) + "\n")
        with mock.patch.object(sys, "argv", ["latex_digest.py", self.pid]), \
                mock.patch("src.llm.ask", side_effect=AssertionError("no ask")):
            self.assertEqual(digest_stage.main(), 0)
        data = json.loads(digest.read_text())
        self.assertEqual(data.get("marker"), "keep")

    def test_update_asks_again(self):
        src = self.dir / "01_sources"
        src.mkdir()
        (src / "main_flat.tex").write_text(
            "\\documentclass{article}\\newcommand{\\mkthm}[1]{\\newtheorem{#1}{T}}"
            "\\begin{document}\\mkthm{lemma}\\end{document}",
            encoding="utf-8",
        )
        digest_dir = self.dir / "03_latex_digest"
        digest_dir.mkdir()
        (digest_dir / "latex_digest.json").write_text(
            json.dumps({"schema_version": 4, "simple_macros": {}, "marker": "keep"}, indent=2) + "\n"
        )
        with mock.patch.object(sys, "argv", ["latex_digest.py", self.pid, "--update"]), \
                mock.patch("src.llm.ask", side_effect=AssertionError("asked")):
            with self.assertRaises(AssertionError) as ctx:
                digest_stage.main()
        self.assertEqual(str(ctx.exception), "asked")


if __name__ == "__main__":
    unittest.main()
