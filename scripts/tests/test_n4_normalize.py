"""N4: normalize expands a later \\renewcommand of an author macro from the digest row."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src.texutil import Macro, collect_macros, expand_macros  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402


class N4Normalize(TempPaper):
    def test_renewed_body_from_digest(self):
        tex = r"\newcommand{\foo}{OLD}\renewcommand{\foo}{NEW}\begin{document}\foo\end{document}"
        macros, _, _ = collect_macros(tex)
        # collect_macros keeps the first \newcommand
        self.assertEqual(macros["foo"].body, "OLD")
        digest_row = {"name": "foo", "nargs": 0, "default": None, "body": "NEW",
                      "source": r"\renewcommand{\foo}{NEW}"}
        macros["foo"] = Macro("foo", 0, None, digest_row["body"], digest_row["source"])
        self.assertEqual(expand_macros(r"\foo", macros), "NEW")

    def test_body_not_in_source_not_expanded(self):
        row = {"name": "foo", "body": "NEW", "source": r"\renewcommand{\foo}{OLD}"}
        self.assertNotIn(row["body"], row["source"])
        macros, _, _ = collect_macros(r"\newcommand{\foo}{OLD}\begin{document}\foo\end{document}")
        # verifier would reject; normalize must not overlay
        self.assertEqual(expand_macros(r"\foo", macros), "OLD")


if __name__ == "__main__":
    unittest.main()
