"""TeX compiles run in Docker: flags, fail-closed daemon, engine pick, path rewrite."""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.tex_docker import (  # noqa: E402
    DockerRequired,
    PENDING_NAME,
    container_env,
    docker_run_argv,
    engines_for,
    openout_any_for,
    rewrite_argv,
    write_pending,
)


class EnginePick(unittest.TestCase):
    def test_drawing_tries_pdflatex_then_lualatex(self):
        self.assertEqual(engines_for(r"\begin{tikzpicture}", "drawing"), ["pdflatex", "lualatex"])

    def test_directlua_is_lualatex_only(self):
        self.assertEqual(engines_for(r"\directlua{tex.print(1)}", "drawing"), ["lualatex"])

    def test_fontspec_prefers_lualatex(self):
        self.assertEqual(engines_for(r"\usepackage{fontspec}", "drawing"), ["lualatex", "xelatex"])

    def test_preview_starts_with_lualatex(self):
        self.assertEqual(engines_for("", "preview")[0], "lualatex")
        self.assertIn("lualatex", engines_for("", "preview"))


class RewriteArgv(unittest.TestCase):
    def test_host_paths_become_mount_points(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "work"
            work.mkdir()
            src = work / "for_pandoc.xml"
            src.write_text("x", encoding="utf-8")
            got = rewrite_argv(["/opt/homebrew/bin/pandoc", "-o", str(work / "article.pdf")],
                               [(work, "/work")])
            self.assertEqual(got[0], "pandoc")
            self.assertEqual(got[-1], "/work/article.pdf")


class DockerArgv(unittest.TestCase):
    def test_isolation_flags_and_no_secrets(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp)
            argv = docker_run_argv(
                "latex-jats-tex:1",
                ["lualatex", "-no-shell-escape", "doc.tex"],
                work,
                extra_mounts=[(work, "/files")],
                env={"GOOGLE_API_KEY": "secret", "LATEX_JATS_SIDECAR": "/work/meta.json"},
                docker="/usr/bin/docker",
            )
        joined = " ".join(argv)
        self.assertIn("--network=none", argv)
        self.assertIn("--read-only", argv)
        self.assertIn("--cap-drop", argv)
        self.assertIn("ALL", argv)
        self.assertIn("no-new-privileges", joined)
        self.assertIn("openin_any=p", joined)
        self.assertIn("openout_any=r", joined)
        self.assertIn("shell_escape=0", joined)
        self.assertIn("TEXMFCACHE=/work/.tex-cache/cache", joined)
        self.assertNotIn("secret", joined)
        self.assertNotIn("GOOGLE_API_KEY", joined)
        self.assertTrue(any(a.startswith("/tmp:rw") for a in argv))
        self.assertEqual(argv[-1], "doc.tex")
        self.assertIn("lualatex", argv)
        self.assertIn("sh", argv)

    def test_pdflatex_keeps_paranoid_openout(self):
        with tempfile.TemporaryDirectory() as tmp:
            argv = docker_run_argv(
                "latex-jats-tex:1",
                ["pdflatex", "-no-shell-escape", "doc.tex"],
                Path(tmp),
                docker="/usr/bin/docker",
            )
        self.assertIn("openout_any=p", " ".join(argv))
        self.assertEqual(openout_any_for(["pdflatex", "x.tex"]), "p")
        self.assertEqual(openout_any_for(["lualatex", "x.tex"]), "r")
        self.assertEqual(openout_any_for(["pandoc", "-o", "a.pdf"]), "r")

    def test_container_env_drops_api_keys(self):
        env = container_env({"GOOGLE_API_KEY": "x", "LATEX_JATS_SIDECAR": "/work/m.json"})
        self.assertNotIn("GOOGLE_API_KEY", env)
        self.assertEqual(env["LATEX_JATS_SIDECAR"], "/work/m.json")
        self.assertEqual(env["openin_any"], "p")
        self.assertEqual(env["openout_any"], "p")
        self.assertEqual(container_env(openout_any="r")["openout_any"], "r")
        self.assertEqual(env["HOME"], "/work")
        self.assertEqual(env["TEXMFCACHE"], "/work/.tex-cache/cache")


class Pending(unittest.TestCase):
    def test_write_pending(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            path = write_pending(d, "drawings", DockerRequired("docker CLI not found"), paper_id="p1")
            self.assertEqual(path.name, PENDING_NAME)
            text = path.read_text(encoding="utf-8")
            self.assertIn("docker_required", text)
            self.assertIn("drawings", text)
            self.assertIn("Start Docker Desktop", text)


class LiveLua(unittest.TestCase):
    def test_lualatex_tikz_in_docker(self):
        if os.environ.get("LATEX_JATS_DOCKER_TESTS") != "1" and os.environ.get("LATEX_JATS_PDF_TESTS") != "1":
            self.skipTest("set LATEX_JATS_DOCKER_TESTS=1 to compile with LuaLaTeX in Docker")
        from src.tex_docker import daemon_available, run_command
        if not daemon_available():
            self.skipTest("docker daemon is not running")
        tex = (
            r"\documentclass{standalone}" "\n"
            r"\usepackage{tikz}" "\n"
            r"\begin{document}" "\n"
            r"\begin{tikzpicture}\draw (0,0) -- (1,1);\end{tikzpicture}" "\n"
            r"\end{document}" "\n"
        )
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "doc.tex").write_text(tex, encoding="utf-8")
            proc = run_command(
                ["lualatex", "-interaction=nonstopmode", "-halt-on-error", "-no-shell-escape", "doc.tex"],
                cwd=d, timeout=120,
            )
            self.assertEqual(proc.returncode, 0, (proc.stderr or proc.stdout)[-800:])
            self.assertGreater((d / "doc.pdf").stat().st_size, 1000)


class DaemonMissing(unittest.TestCase):
    def test_run_command_raises_when_docker_missing(self):
        from src import tex_docker
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            with mock.patch.dict(os.environ, {"LATEX_JATS_DOCKER": str(d / "no-such-docker")}):
                with self.assertRaises(DockerRequired) as ctx:
                    tex_docker.run_command(
                        ["pdflatex", "x.tex"], cwd=d, timeout=5, pending_dir=d, stage="drawings"
                    )
            self.assertIn("docker CLI not found", str(ctx.exception))
            self.assertTrue((d / PENDING_NAME).is_file())


if __name__ == "__main__":
    unittest.main()
