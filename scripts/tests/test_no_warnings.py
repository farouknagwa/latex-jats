"""Our modules must compile without SyntaxWarning; pdf_outline must not warn from our code."""
from __future__ import annotations

import ast
import sys
import unittest
import warnings
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1]
ROOT = SCRIPTS.parent
sys.path.insert(0, str(SCRIPTS))


class NoSyntaxWarnings(unittest.TestCase):
    def test_scripts_compile_without_syntaxwarning(self):
        files = [
            p for p in SCRIPTS.rglob("*.py")
            if "vendor" not in p.parts
        ]
        self.assertGreater(len(files), 20)
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("error", SyntaxWarning)
            for p in files:
                source = p.read_text(encoding="utf-8")
                ast.parse(source, filename=str(p))
                compile(source, str(p), "exec")
        syn = [w for w in caught if issubclass(w.category, SyntaxWarning)]
        self.assertEqual(syn, [], syn)

    def test_em_etal_raw_string_equals_escaped(self):
        self.assertEqual("{\\em et~al.}", r"{\em et~al.}")

    def test_pdf_outline_import_warns_only_third_party(self):
        pdfs = list((ROOT / "data" / "output").glob("*/*.xml"))
        pdf = None
        for xml in pdfs:
            cand = ROOT / "data" / "input" / f"{xml.parent.name}.pdf"
            if cand.is_file():
                pdf = cand
                break
        if pdf is None:
            self.skipTest("no paper PDF in data/input")
        with warnings.catch_warnings(record=True) as caught:
            warnings.simplefilter("always")
            from src import pdf_outline
            pdf_outline.read_outline(pdf)
        ours = [
            w for w in caught
            if "src/pdf_outline.py" in (w.filename or "")
            or Path(getattr(w, "filename", "")).name == "pdf_outline.py"
        ]
        self.assertEqual(ours, [], ours)


if __name__ == "__main__":
    unittest.main()
