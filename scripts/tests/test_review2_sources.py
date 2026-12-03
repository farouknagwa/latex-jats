"""REVIEW 2 Track C1: LaTeX input that silently lost text or numbers."""
from __future__ import annotations

import io
import json
import sys
import tarfile
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import inventory  # noqa: E402
import latex_digest as digest  # noqa: E402
import sources  # noqa: E402
import structure  # noqa: E402
from src import drawings, headings, source_check  # noqa: E402
from src.texutil import collect_macros  # noqa: E402

SCRIPTS = Path(__file__).resolve().parents[1]
ROOT = SCRIPTS.parent


class SubfileAndImport(unittest.TestCase):
    def _tree(self, files: dict[str, str]) -> Path:
        d = Path(tempfile.mkdtemp())
        for name, text in files.items():
            p = d / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        return d

    def test_subfile_end_document_does_not_cut_the_paper(self):
        d = self._tree({
            "main.tex": ("\\documentclass{article}\\begin{document}\n"
                         "BEFORE\\subfile{chap}\\AFTER\n\\end{document}\n"),
            "chap.tex": ("\\documentclass[main.tex]{subfiles}\\begin{document}\n"
                         "MID\\end{document}\n"),
        })
        log = []
        out = sources.flatten(d / "main.tex", d, set(), log)
        self.assertIn("BEFORE", out)
        self.assertIn("MID", out)
        self.assertIn("AFTER", out)
        self.assertTrue(any("whole document" in x for x in log), log)

    def test_input_twice_is_kept_twice(self):
        d = self._tree({
            "main.tex": ("\\documentclass{article}\\begin{document}\n"
                         "\\input{bit} and \\input{bit}\n\\end{document}\n"),
            "bit.tex": "X",
        })
        out = sources.flatten(d / "main.tex", d, set(), [])
        self.assertEqual(out.count("X"), 2)

    def test_subimport(self):
        d = self._tree({
            "main.tex": ("\\documentclass{article}\\begin{document}\n"
                         "\\subimport{ch/}{a}\\end{document}\n"),
            "ch/a.tex": "INNER",
        })
        out = sources.flatten(d / "main.tex", d, set(), [])
        self.assertIn("INNER", out)


class ReadTexEncoding(unittest.TestCase):
    def test_latin1_is_not_read_as_cp1251(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "a.tex"
            p.write_bytes(b"caf\xe9")  # latin-1 é; cp1251 would be й
            text = sources.read_tex(p)
            self.assertIn("é", text)
            self.assertNotIn("й", text)


class DeadHeadings(unittest.TestCase):
    def test_iffalse_heading_absent(self):
        body = r"A \iffalse \section{Secret} \fi \section{Real}"
        rows = headings.find_headings(body)
        titles = [r.get("title") for r in rows if "command" in r]
        self.assertNotIn("Secret", titles)
        self.assertTrue(any("Real" in (t or "") for t in titles), titles)


class DigestOtherAndSites(unittest.TestCase):
    def test_jats_drawings_not_other_tex(self):
        with tempfile.TemporaryDirectory() as tmp:
            files = Path(tmp) / "files"
            files.mkdir()
            (files / "main.tex").write_text(
                "\\documentclass{article}\\begin{document}Hi\\end{document}\n", encoding="utf-8")
            draw = files / "jats-drawings"
            draw.mkdir()
            (draw / "drawing-1.tex").write_text("% copy of preamble\n", encoding="utf-8")
            (Path(tmp) / "sources.json").write_text(json.dumps({"main": "main.tex"}))
            others = digest.other_tex_not_inlined(files)
            names = [n for n, _ in others]
            self.assertFalse(any("drawing-" in n or n.startswith("jats-drawings") for n in names), names)

    def test_newcommand_in_verbatim_is_not_a_site(self):
        text = r"\begin{verbatim}\newcommand{\shown}{x}\end{verbatim}"
        sites = digest.locate_sites(text, "main.tex")
        self.assertFalse(any(s.name == "shown" for s in sites), sites)

    def test_line_break_university_is_not_a_command(self):
        # TeX `\\University` is a line break plus the word, not the command \University
        flat = ("\\documentclass{article}\\begin{document}\n"
                "Foo\\\\University of X\n\\end{document}\n")
        cmds, _ = digest.body_names(flat, [])
        self.assertNotIn("University", cmds)


class SourceCheckDead(unittest.TestCase):
    def test_iffalse_figure_is_not_source_error(self):
        flat = ("\\documentclass{article}\\begin{document}\n"
                "\\iffalse\\begin{figure}\\includegraphics{missing.pdf}\\end{figure}\\fi\n"
                "ok\\end{document}\n")
        errors, _ = source_check.check(flat, files=[])
        self.assertFalse(any("missing" in e for e in errors), errors)


class InventorySpans(unittest.TestCase):
    def test_overlapping_def_does_not_eat_body(self):
        body = r"\newcommand{\a}{\def\b{1} hello} kept"
        spans = collect_macros(body)[2]
        self.assertGreaterEqual(len(spans), 2, spans)
        merged = inventory.merge_spans(spans)
        cut = body
        for start, end in reversed(merged):
            cut = cut[:start] + cut[end:]
        self.assertIn("kept", cut)
        naive = body
        for start, end in sorted(spans, reverse=True):
            naive = naive[:start] + naive[end:]
        self.assertNotIn("kept", naive)


class StarredLabel(unittest.TestCase):
    def test_title_words_are_not_a_printed_label(self):
        self.assertTrue(structure.label_like("A.2"))
        self.assertTrue(structure.label_like("3"))
        self.assertFalse(structure.label_like("Introduction"))
        self.assertFalse(structure.label_like("Related Work"))


class TarAndInputSafety(unittest.TestCase):
    def test_tar_member_escaping_files_fails(self):
        buf = io.BytesIO()
        with tarfile.open(fileobj=buf, mode="w:gz") as tar:
            data = b"evil"
            info = tarfile.TarInfo("../files_evil")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        buf.seek(0)
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "p.tar.gz"
            archive.write_bytes(buf.getvalue())
            dest = Path(tmp) / "out"
            dest.mkdir()
            with self.assertRaises(SystemExit) as err:
                sources.safe_extract(archive, dest)
            self.assertIn("unsafe path", str(err.exception))

    def test_absolute_input_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "main.tex").write_text(
                "\\documentclass{article}\\begin{document}\\input{/etc/passwd}\\end{document}\n",
                encoding="utf-8")
            log = []
            out = sources.flatten(d / "main.tex", d, set(), log)
            self.assertTrue(any("outside the archive" in x for x in log), log)
            self.assertIn("\\input{/etc/passwd}", out)


class DrawingTimeCap(unittest.TestCase):
    def test_cap_skips_compile(self):
        flat = ("\\documentclass{article}\\begin{document}\n"
                "\\begin{tikzpicture}\\draw(0,0)--(1,1);\\end{tikzpicture}\n"
                "\\end{document}\n")
        with tempfile.TemporaryDirectory() as tmp:
            files = Path(tmp)
            log = []
            with mock.patch.object(drawings.time, "monotonic", side_effect=[0.0, 901.0, 901.0]):
                with mock.patch.object(drawings, "_compile", side_effect=AssertionError("pdflatex")):
                    out, assets, recs = drawings.render_drawings(flat, files, log)
            self.assertTrue(any("time cap" in x for x in log), log)
            self.assertEqual(assets, [])
            self.assertIn("tikzpicture", out)


class DeadMacrosPrompt(unittest.TestCase):
    def test_macros_prompt_removed(self):
        self.assertFalse((ROOT / "prompts" / "macros" / "core.md").is_file())


if __name__ == "__main__":
    unittest.main()
