"""Run untrusted TeX (drawings and the preview PDF) inside Docker.

Host pdflatex/lualatex/xelatex are never invoked. LuaLaTeX stays a first-class
engine. If Docker is missing or the daemon is down, raise DockerRequired, write
docker_pending.json, and stop: do not compile on the host, do not skip, do not
fall back to --no-pdf.
"""

from __future__ import annotations

import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from src.common import SCRIPTS_DIR, write_json
from src.config import CONFIG

DOCKER_EXIT = 5  # pipeline / CLI: Docker required (not a LaTeX error)
PENDING_NAME = "docker_pending.json"
IMAGE_NAME = "latex-jats-tex:1"
DOCKERFILE = SCRIPTS_DIR / "docker" / "texlive.Dockerfile"
BUILD_SECONDS = 3600
INFO_SECONDS = 15

_SECRET_ENV = ("GOOGLE_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY")
# luaotfload asks kpse for $TEXMFCACHE (always absolute) then lfs.iswritablefile.
# openout_any=p rejects absolute paths, so Lua/Xe/pandoc use restricted instead.
_OPENOUT_RESTRICTED = {"lualatex", "luatex", "xelatex", "xetex", "pandoc"}

_LUA_ENGINE = re.compile(
    r"\\directlua\b|%!?\s*TEX program\s*=\s*lualatex", re.I
)
_XE_ENGINE = re.compile(
    r"%!?\s*TEX program\s*=\s*xelatex", re.I
)
_FONTSPEC = re.compile(r"\\usepackage\s*(?:\[[^\]]*\])?\s*\{[^}]*fontspec|\setmainfont\b")


class DockerRequired(RuntimeError):
    """Docker CLI or daemon is not available. Do not compile TeX on the host."""

    def __init__(self, detail: str):
        self.detail = detail
        self.hint = (
            "Start Docker Desktop and wait until it is running, then rerun the same command. "
            "The job was not compiled on the host."
        )
        super().__init__(f"Docker is required for TeX compiles ({detail}). {self.hint}")


def _tex_cfg() -> dict:
    return CONFIG.get("tex") or {}


def docker_bin() -> str:
    """Path of the docker CLI, or DockerRequired."""
    found = os.environ.get("LATEX_JATS_DOCKER") or shutil.which("docker")
    if not found or not Path(found).is_file():
        raise DockerRequired("docker CLI not found")
    return found


def engines_for(tex: str, role: str) -> list[str]:
    """Engines to try, in order. LuaLaTeX is never dropped.

    role is 'drawing' or 'preview'. A document that needs Lua/Xe is not forced
    onto pdfLaTeX. Drawings still try pdfLaTeX first when the source does not
    require Lua/Xe (simple TikZ), then LuaLaTeX.
    """
    lua = bool(_LUA_ENGINE.search(tex or ""))
    xe = bool(_XE_ENGINE.search(tex or ""))
    fonts = bool(_FONTSPEC.search(tex or ""))
    if lua and not xe:
        return ["lualatex"]
    if xe and not lua:
        return ["xelatex", "lualatex"]
    if fonts:
        return ["lualatex", "xelatex"]
    if role == "preview":
        return ["lualatex", "xelatex"]
    return ["pdflatex", "lualatex"]


def write_pending(directory: Path, stage: str, err: DockerRequired,
                  paper_id: str | None = None) -> Path:
    """Record a stopped TeX job so the same command retries once Docker is up."""
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / PENDING_NAME
    write_json(path, {
        "error": "docker_required",
        "stage": stage,
        "paper_id": paper_id,
        "detail": err.detail,
        "hint": err.hint,
        "image": _tex_cfg().get("docker_image") or IMAGE_NAME,
        "message": str(err),
    })
    return path


def clear_pending(directory: Path) -> None:
    path = directory / PENDING_NAME
    path.unlink(missing_ok=True)


def ensure_daemon(pending_dir: Path | None = None, stage: str = "tex",
                  paper_id: str | None = None) -> str:
    """Return the docker CLI path, or raise DockerRequired (and write pending)."""
    try:
        exe = docker_bin()
    except DockerRequired as err:
        if pending_dir is not None:
            write_pending(pending_dir, stage, err, paper_id=paper_id)
        raise
    try:
        info = subprocess.run(
            [exe, "info"], capture_output=True, text=True, timeout=INFO_SECONDS
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        wrapped = DockerRequired(str(err))
        if pending_dir is not None:
            write_pending(pending_dir, stage, wrapped, paper_id=paper_id)
        raise wrapped from err
    if info.returncode != 0:
        detail = (info.stderr or info.stdout or "docker info failed").strip().splitlines()
        wrapped = DockerRequired(detail[-1] if detail else "daemon is not running")
        if pending_dir is not None:
            write_pending(pending_dir, stage, wrapped, paper_id=paper_id)
        raise wrapped
    return exe


def image_name() -> str:
    return str(_tex_cfg().get("docker_image") or IMAGE_NAME)


def ensure_image(exe: str | None = None) -> str:
    """Build or reuse the pinned TeX image. Pulls the base image on first build."""
    exe = exe or docker_bin()
    name = image_name()
    inspect = subprocess.run(
        [exe, "image", "inspect", name], capture_output=True, text=True, timeout=INFO_SECONDS
    )
    if inspect.returncode == 0:
        return name
    if not DOCKERFILE.is_file():
        raise DockerRequired(f"TeX image {name} is missing and {DOCKERFILE} is not in the checkout")
    print(f"building TeX image {name} from {DOCKERFILE} (first run pulls TeX Live; this can take a while)")
    sys.stdout.flush()
    built = subprocess.run(
        [exe, "build", "-t", name, "-f", str(DOCKERFILE), str(DOCKERFILE.parent)],
        timeout=BUILD_SECONDS,
    )
    if built.returncode != 0:
        raise DockerRequired(f"docker build of {name} failed (exit {built.returncode})")
    return name


def openout_any_for(argv: list[str]) -> str:
    """pdfLaTeX stays paranoid; Lua/Xe/pandoc need restricted so font caches work."""
    name = Path(argv[0]).name.lower() if argv else ""
    return "r" if name in _OPENOUT_RESTRICTED else "p"


def container_env(extra: dict | None = None, *, openout_any: str = "p") -> dict[str, str]:
    """Sanitized environment for the container. API keys are never copied."""
    env = {
        "HOME": "/work",
        "openin_any": "p",
        "openout_any": openout_any,
        "shell_escape": "0",
        "TEXMFVAR": "/work/.tex-cache/var",
        "TEXMFCONFIG": "/work/.tex-cache/config",
        "TEXMFCACHE": "/work/.tex-cache/cache",
        "LANG": "C.UTF-8",
    }
    for key, value in (extra or {}).items():
        if key in _SECRET_ENV:
            continue
        env[key] = value
    return env


def rewrite_argv(argv: list[str], mapping: list[tuple[Path, str]]) -> list[str]:
    """Replace host prefixes with container mount points. Longest host path first.

    Arguments are resolved (macOS `/var` vs `/private/var`) so they match the
    resolved mount sources.
    """
    pairs = sorted(
        ((str(host.resolve()), cont.rstrip("/")) for host, cont in mapping),
        key=lambda x: -len(x[0]),
    )

    def resolved(arg: str) -> str:
        if arg.startswith("/") or (len(arg) > 1 and arg[1] == ":"):
            try:
                return str(Path(arg).resolve())
            except OSError:
                return arg
        return arg

    out = []
    for arg in argv:
        candidate = resolved(arg)
        rewritten = arg
        for host, cont in pairs:
            if candidate == host or candidate.startswith(host + "/"):
                rewritten = cont + candidate[len(host):]
                break
        out.append(rewritten)
    if out:
        base = Path(out[0]).name
        if base in {"pandoc", "pdflatex", "lualatex", "xelatex", "latexmk"}:
            out[0] = base
    return out


def docker_run_argv(
    image: str,
    argv: list[str],
    cwd: Path,
    extra_mounts: list[tuple[Path, str]] | None = None,
    env: dict[str, str] | None = None,
    docker: str = "docker",
) -> list[str]:
    """`docker run` argv: no network, read-only root, drop caps, resource caps."""
    cfg = _tex_cfg()
    cwd = cwd.resolve()
    uid, gid = os.getuid(), os.getgid()
    cmd = [
        docker, "run", "--rm", "--init",
        "--network=none",
        "--read-only",
        "--tmpfs", "/tmp:rw,exec,nosuid,size=512m",
        "--tmpfs", "/var/tmp:rw,exec,nosuid,size=64m",
        "--security-opt", "no-new-privileges",
        "--cap-drop", "ALL",
        "--pids-limit", str(int(cfg.get("pids", 256))),
        "--memory", str(cfg.get("memory", "2g")),
        "--memory-swap", str(cfg.get("memory", "2g")),
        "--cpus", str(cfg.get("cpus", "2")),
        "--user", f"{uid}:{gid}",
        "-w", "/work",
        "-v", f"{cwd}:/work:rw",
    ]
    for host, dest in extra_mounts or []:
        cmd += ["-v", f"{host.resolve()}:{dest}:ro"]
    for key, value in container_env(env, openout_any=openout_any_for(argv)).items():
        cmd += ["-e", f"{key}={value}"]
    mapping = [(cwd, "/work"), *((host, dest) for host, dest in extra_mounts or [])]
    inner = rewrite_argv(argv, mapping)
    # Font caches live under /work/.tex-cache (writable bind, read-only rootfs).
    cmd += [image, "sh", "-c",
            'mkdir -p "$TEXMFVAR" "$TEXMFCONFIG" "$TEXMFCACHE" && exec "$@"',
            "tex", *inner]
    return cmd


def run_command(
    argv: list[str],
    *,
    cwd: Path,
    timeout: float,
    env: dict | None = None,
    extra_mounts: list[tuple[Path, str]] | None = None,
    pending_dir: Path | None = None,
    stage: str = "tex",
    paper_id: str | None = None,
) -> subprocess.CompletedProcess:
    """Run argv in the TeX container. Raises DockerRequired if Docker is down."""
    exe = ensure_daemon(pending_dir=pending_dir, stage=stage, paper_id=paper_id)
    try:
        image = ensure_image(exe)
    except DockerRequired as err:
        if pending_dir is not None:
            write_pending(pending_dir, stage, err, paper_id=paper_id)
        raise
    cmd = docker_run_argv(
        image, argv, cwd, extra_mounts=extra_mounts, env=env, docker=exe
    )
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired:
        raise
    except OSError as err:
        wrapped = DockerRequired(str(err))
        if pending_dir is not None:
            write_pending(pending_dir, stage, wrapped, paper_id=paper_id)
        raise wrapped from err
    if pending_dir is not None and proc.returncode == 0:
        clear_pending(pending_dir)
    return proc


def daemon_available() -> bool:
    """True when the docker CLI can talk to a running daemon (for live tests)."""
    try:
        ensure_daemon()
        return True
    except DockerRequired:
        return False
