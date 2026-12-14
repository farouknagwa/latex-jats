"""Run untrusted TeX (drawings and the preview PDF) inside Docker.

Host pdflatex/lualatex/xelatex are never invoked. LuaLaTeX stays a first-class
engine. If Docker is missing or the daemon is down, raise DockerRequired, write
docker_pending.json, and stop: do not compile on the host, do not skip, do not
fall back to --no-pdf. A TeX image that does not build raises DockerImageFailed
(a DockerRequired with its own hint: Docker runs, the build is what failed).

The image tag is the Dockerfile's content hash, so an edited Dockerfile is built
again. Every container is named and removed on timeout or Ctrl-C, and carries
its own kill timer, so no TeX run outlives the job that started it.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import subprocess
import sys
import uuid
from pathlib import Path

from src.common import SCRIPTS_DIR, write_json
from src.config import CONFIG

DOCKER_EXIT = 5  # pipeline / CLI: Docker required (not a LaTeX error)
PENDING_NAME = "docker_pending.json"
IMAGE_REPO = "latex-jats-tex"  # tagged with the Dockerfile's content hash (image_name)
DOCKERFILE = SCRIPTS_DIR / "docker" / "texlive.Dockerfile"
BUILD_SECONDS = 3600
INFO_SECONDS = 15
KILL_GRACE_SECONDS = 30  # the in-container timer fires this long after the host timeout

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
_FONTSPEC = re.compile(r"\\usepackage\s*(?:\[[^\]]*\])?\s*\{[^}]*fontspec|\\setmainfont\b")


class DockerRequired(RuntimeError):
    """Docker CLI or daemon is not available. Do not compile TeX on the host."""

    error = "docker_required"
    lead = "Docker is required for TeX compiles"
    hint = ("Start Docker Desktop and wait until it is running, then rerun the same command. "
            "The job was not compiled on the host.")

    def __init__(self, detail: str):
        self.detail = detail
        super().__init__(f"{self.lead} ({detail}). {self.hint}")


class DockerImageFailed(DockerRequired):
    """Docker runs, but the TeX image could not be built: starting Docker will not help."""

    error = "docker_image_failed"
    lead = "The TeX Docker image could not be built"
    hint = ("Read the docker build output above, fix its cause (network, disk space, the Dockerfile), "
            "then rerun the same command. The job was not compiled on the host.")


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
        "error": err.error,
        "stage": stage,
        "paper_id": paper_id,
        "detail": err.detail,
        "hint": err.hint,
        "image": image_name(),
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
    """The configured image. A name without a tag gets the Dockerfile's content hash as
    tag, so an edited Dockerfile is built again; a name with a tag is used as it is."""
    name = str(_tex_cfg().get("docker_image") or IMAGE_REPO)
    if ":" in name.rsplit("/", 1)[-1]:
        return name
    digest = hashlib.sha256(DOCKERFILE.read_bytes()).hexdigest()[:12] if DOCKERFILE.is_file() else "no-dockerfile"
    return f"{name}:{digest}"


def ensure_image(exe: str | None = None) -> str:
    """Build or reuse the pinned TeX image. Pulls the base image on first build.

    A daemon that does not answer is DockerRequired; a build that fails or times out
    is DockerImageFailed."""
    exe = exe or docker_bin()
    name = image_name()
    try:
        inspect = subprocess.run(
            [exe, "image", "inspect", name], capture_output=True, text=True, timeout=INFO_SECONDS
        )
    except (OSError, subprocess.TimeoutExpired) as err:
        raise DockerRequired(f"docker image inspect: {err}") from err
    if inspect.returncode == 0:
        return name
    if not DOCKERFILE.is_file():
        raise DockerImageFailed(f"TeX image {name} is missing and {DOCKERFILE} is not in the checkout")
    print(f"building TeX image {name} from {DOCKERFILE} (first run pulls TeX Live; this can take a while)")
    sys.stdout.flush()
    try:
        built = subprocess.run(
            [exe, "build", "-t", name, "-f", str(DOCKERFILE), str(DOCKERFILE.parent)],
            timeout=BUILD_SECONDS,
        )
    except subprocess.TimeoutExpired as err:
        raise DockerImageFailed(f"docker build of {name} timed out after {BUILD_SECONDS} s") from err
    except OSError as err:
        raise DockerRequired(f"docker build: {err}") from err
    if built.returncode != 0:
        raise DockerImageFailed(f"docker build of {name} failed (exit {built.returncode})")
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


def bind_mount(host: Path, dest: str, *, read_only: bool) -> list[str]:
    """`--mount` for a bind. Unlike `-v host:dest`, a ':' in the host path is fine; the
    fields are CSV, so each is quoted (a ',' or '"' in the path is fine too)."""
    def field(text: str) -> str:
        return '"' + text.replace('"', '""') + '"'
    spec = ",".join([field("type=bind"), field(f"source={host.resolve()}"), field(f"target={dest}")])
    return ["--mount", spec + (",readonly" if read_only else "")]


def docker_run_argv(
    image: str,
    argv: list[str],
    cwd: Path,
    extra_mounts: list[tuple[Path, str]] | None = None,
    env: dict[str, str] | None = None,
    docker: str = "docker",
    name: str | None = None,
    timeout: float | None = None,
) -> list[str]:
    """`docker run` argv: no network, read-only root, drop caps, resource caps.

    name lets the caller kill the container; timeout arms a kill timer inside it, so it
    stops even if the host process dies without cleaning up."""
    cfg = _tex_cfg()
    cwd = cwd.resolve()
    uid, gid = os.getuid(), os.getgid()
    cmd = [
        docker, "run", "--rm", "--init",
        *(["--name", name] if name else []),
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
        *bind_mount(cwd, "/work", read_only=False),
    ]
    for host, dest in extra_mounts or []:
        cmd += bind_mount(host, dest, read_only=True)
    for key, value in container_env(env, openout_any=openout_any_for(argv)).items():
        cmd += ["-e", f"{key}={value}"]
    mapping = [(cwd, "/work"), *((host, dest) for host, dest in extra_mounts or [])]
    inner = rewrite_argv(argv, mapping)
    timer = ["timeout", "-s", "KILL", str(int(timeout + KILL_GRACE_SECONDS))] if timeout else []
    # Font caches live under /work/.tex-cache (writable bind, read-only rootfs).
    cmd += [image, "sh", "-c",
            'mkdir -p "$TEXMFVAR" "$TEXMFCONFIG" "$TEXMFCACHE" && exec "$@"',
            "tex", *timer, *inner]
    return cmd


def kill_container(exe: str, name: str) -> None:
    """Stop and remove a named container (killing the docker client leaves it running)."""
    try:
        subprocess.run([exe, "rm", "-f", name], capture_output=True, text=True, timeout=INFO_SECONDS)
    except (OSError, subprocess.TimeoutExpired):
        pass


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
    """Run argv in the TeX container. Raises DockerRequired if Docker is down.

    On timeout (TimeoutExpired is re-raised) or Ctrl-C the container is removed, not
    just the docker client. A pending record is cleared once Docker and the image are
    ready, whatever TeX then does."""
    exe = ensure_daemon(pending_dir=pending_dir, stage=stage, paper_id=paper_id)
    try:
        image = ensure_image(exe)
    except DockerRequired as err:
        if pending_dir is not None:
            write_pending(pending_dir, stage, err, paper_id=paper_id)
        raise
    if pending_dir is not None:
        clear_pending(pending_dir)
    name = f"latex-jats-tex-{os.getpid()}-{uuid.uuid4().hex[:12]}"
    cmd = docker_run_argv(
        image, argv, cwd, extra_mounts=extra_mounts, env=env, docker=exe, name=name, timeout=timeout
    )
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except (subprocess.TimeoutExpired, KeyboardInterrupt):
        kill_container(exe, name)
        raise
    except OSError as err:
        wrapped = DockerRequired(str(err))
        if pending_dir is not None:
            write_pending(pending_dir, stage, wrapped, paper_id=paper_id)
        raise wrapped from err
    return proc


def daemon_available() -> bool:
    """True when the docker CLI can talk to a running daemon (for live tests)."""
    try:
        ensure_daemon()
        return True
    except DockerRequired:
        return False
