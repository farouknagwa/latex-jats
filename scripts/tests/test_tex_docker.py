"""TeX compiles run in Docker: flags, fail-closed daemon, engine pick, path rewrite."""
from __future__ import annotations

import csv
import os
import re
import subprocess
import sys
import tempfile
from contextlib import redirect_stdout
from io import StringIO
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

    def test_setmainfont_prefers_lualatex(self):  # S8: the regex had `\s` + `etmainfont`
        self.assertEqual(engines_for(r"\setmainfont{STIX Two Text}", "drawing"), ["lualatex", "xelatex"])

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
                "latex-jats-tex:test",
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
                "latex-jats-tex:test",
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


class Mounts(unittest.TestCase):
    def test_colon_and_comma_in_host_path(self):  # S10: `-v a:b:ro` splits at every ':'
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "a:b,c"
            work.mkdir()
            argv = docker_run_argv("img", ["pdflatex", "x.tex"], work,
                                   extra_mounts=[(work, "/files")], docker="/usr/bin/docker")
            self.assertNotIn("-v", argv)
            specs = [argv[i + 1] for i, a in enumerate(argv) if a == "--mount"]
            self.assertEqual(len(specs), 2)
            self.assertIn(f'"source={work.resolve()}"', specs[0])
            self.assertTrue(specs[0].endswith('"target=/work"'))
            self.assertTrue(specs[1].endswith('"target=/files",readonly'))
            self.assertEqual(next(csv.reader([specs[1]])),
                             ["type=bind", f"source={work.resolve()}", "target=/files", "readonly"])


class Timeouts(unittest.TestCase):
    """S2: subprocess.run(timeout=) kills the docker client, not the container."""

    def _run(self, error):
        from src import tex_docker
        calls = []

        def fake(cmd, **kw):
            calls.append(list(cmd))
            if cmd[1] == "run":
                raise error
            return subprocess.CompletedProcess(cmd, 0, "", "")

        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.object(tex_docker, "ensure_daemon", return_value="/usr/bin/docker"), \
                mock.patch.object(tex_docker, "ensure_image", return_value="img:x"), \
                mock.patch.object(tex_docker.subprocess, "run", side_effect=fake):
            with self.assertRaises(type(error)):
                tex_docker.run_command(["lualatex", "x.tex"], cwd=Path(tmp), timeout=7)
        run = next(c for c in calls if c[1] == "run")
        name = run[run.index("--name") + 1]
        return run, name, calls

    def test_timeout_removes_the_named_container(self):
        run, name, calls = self._run(subprocess.TimeoutExpired(["docker"], 7))
        self.assertIn(["/usr/bin/docker", "rm", "-f", name], calls)
        # and the container carries its own kill timer, should this process die first
        self.assertEqual(run[run.index("timeout"):run.index("timeout") + 4], ["timeout", "-s", "KILL", "37"])

    def test_ctrl_c_removes_the_named_container(self):
        _run, name, calls = self._run(KeyboardInterrupt())
        self.assertIn(["/usr/bin/docker", "rm", "-f", name], calls)

    def test_live_runaway_tex_is_killed(self):
        if os.environ.get("LATEX_JATS_DOCKER_TESTS") != "1":
            self.skipTest("set LATEX_JATS_DOCKER_TESTS=1 to run TeX in Docker")
        from src.tex_docker import daemon_available, docker_bin, run_command
        if not daemon_available():
            self.skipTest("docker daemon is not running")
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / "loop.tex").write_text("\\def\\a{\\a}\\a\n", encoding="utf-8")
            with self.assertRaises(subprocess.TimeoutExpired):
                run_command(["pdflatex", "-interaction=nonstopmode", "loop.tex"], cwd=d, timeout=8)
        left = subprocess.run([docker_bin(), "ps", "-a", "-q", "--filter", f"name=latex-jats-tex-{os.getpid()}-"],
                              capture_output=True, text=True, timeout=30)
        self.assertEqual(left.stdout.strip(), "", "the TeX container outlived its timeout")


class Image(unittest.TestCase):
    """S6: build failure is not 'start Docker'; timeouts are caught; the tag follows the Dockerfile."""

    def test_tag_is_the_dockerfile_hash(self):
        from src import tex_docker
        with tempfile.TemporaryDirectory() as tmp:
            df = Path(tmp) / "texlive.Dockerfile"
            df.write_text("FROM a\n", encoding="utf-8")
            with mock.patch.object(tex_docker, "DOCKERFILE", df), \
                    mock.patch.object(tex_docker, "_tex_cfg", return_value={"docker_image": "latex-jats-tex"}):
                first = tex_docker.image_name()
                df.write_text("FROM b\n", encoding="utf-8")
                second = tex_docker.image_name()
            self.assertTrue(first.startswith("latex-jats-tex:"))
            self.assertNotEqual(first, second)
            with mock.patch.object(tex_docker, "_tex_cfg", return_value={"docker_image": "mine:7"}):
                self.assertEqual(tex_docker.image_name(), "mine:7")
            with mock.patch.object(tex_docker, "_tex_cfg", return_value={"docker_image": "host:5000/mine"}), \
                    mock.patch.object(tex_docker, "DOCKERFILE", df):
                self.assertRegex(tex_docker.image_name(), r"^host:5000/mine:[0-9a-f]{12}$")

    def test_config_name_has_no_fixed_tag(self):
        from src.config import CONFIG
        self.assertNotIn(":", CONFIG["tex"]["docker_image"])

    def _ensure(self, results):
        from src import tex_docker
        it = iter(results)

        def fake(cmd, **kw):
            r = next(it)
            if isinstance(r, BaseException):
                raise r
            return subprocess.CompletedProcess(cmd, r, "", "")

        with mock.patch.object(tex_docker.subprocess, "run", side_effect=fake), redirect_stdout(StringIO()):
            return tex_docker.ensure_image("/usr/bin/docker")

    def test_failed_build_is_its_own_error(self):
        from src.tex_docker import DockerImageFailed
        with self.assertRaises(DockerImageFailed) as ctx:
            self._ensure([1, 2])
        self.assertNotIn("Start Docker Desktop", str(ctx.exception))
        self.assertIn("build", str(ctx.exception))
        with tempfile.TemporaryDirectory() as tmp:
            text = write_pending(Path(tmp), "preview", ctx.exception).read_text(encoding="utf-8")
        self.assertIn("docker_image_failed", text)

    def test_build_timeout_is_caught(self):
        from src.tex_docker import DockerImageFailed
        with self.assertRaises(DockerImageFailed):
            self._ensure([1, subprocess.TimeoutExpired(["docker", "build"], 3600)])

    def test_inspect_timeout_means_docker_is_not_answering(self):
        from src.tex_docker import DockerImageFailed
        with self.assertRaises(DockerRequired) as ctx:
            self._ensure([subprocess.TimeoutExpired(["docker", "image"], 15)])
        self.assertNotIsInstance(ctx.exception, DockerImageFailed)
        self.assertIn("Start Docker Desktop", str(ctx.exception))


class Dockerfile(unittest.TestCase):
    """S7: the pandoc tarball is checksummed; the architecture comes from BuildKit, not a default."""

    TEXT = (Path(__file__).resolve().parents[1] / "docker" / "texlive.Dockerfile").read_text(encoding="utf-8")

    def test_no_architecture_default(self):
        self.assertRegex(self.TEXT, r"(?m)^ARG TARGETARCH\s*$")
        self.assertNotRegex(self.TEXT, r"TARGETARCH=")
        self.assertIn("FROM pandoc-${TARGETARCH}", self.TEXT)

    def test_arm64_tarball_has_a_checksum(self):
        adds = re.findall(r"(?m)^ADD (.*?)(?<!\\)$", self.TEXT.replace("\\\n", " "))
        arm = [a for a in adds if "linux-arm64" in a]
        self.assertEqual(len(arm), 1)
        self.assertRegex(arm[0], r"--checksum=sha256:[0-9a-f]{64} ")


class Pending(unittest.TestCase):
    def test_cleared_once_docker_is_up_even_if_tex_fails(self):  # S10: it went stale
        from src import tex_docker
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_pending(d, "preview", DockerRequired("daemon is not running"))
            with mock.patch.object(tex_docker, "ensure_daemon", return_value="/usr/bin/docker"), \
                    mock.patch.object(tex_docker, "ensure_image", return_value="img:x"), \
                    mock.patch.object(tex_docker.subprocess, "run",
                                      return_value=subprocess.CompletedProcess([], 1, "", "! LaTeX Error")):
                tex_docker.run_command(["lualatex", "x.tex"], cwd=d, timeout=5, pending_dir=d)
            self.assertFalse((d / PENDING_NAME).exists())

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
