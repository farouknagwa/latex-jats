"""Paths, stage folders and small file helpers shared by every stage.

Every stage reads and writes under data/output/<paper_id>/. A stage folder is
numbered in pipeline order so a listing reads like the pipeline does.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPTS_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = SCRIPTS_DIR.parent
PROMPTS_DIR = PROJECT_ROOT / "prompts"
DATA_DIR = PROJECT_ROOT / "data"
# overrides are made absolute here: a relative one means the same folder in every stage and message
INPUT_DIR = Path(os.environ.get("LATEX_JATS_INPUT", DATA_DIR / "input")).absolute()  # mature/read-only inputs
OUTPUT_DIR = Path(os.environ.get("LATEX_JATS_OUTPUT", DATA_DIR / "output")).absolute()  # tests / scratch reruns
VENDOR_DIR = SCRIPTS_DIR / "vendor"  # scripts/vendor (JATS DTD/XSD, PMC Style Checker, MathJax, pdf.js)
PRICES_PATH = SCRIPTS_DIR / "prices.json"

STAGE_DIRS = {  # one numbered folder per pipeline stage, in pipeline order (19_overview is global: data/19_overview)
    "sources": "01_sources",
    "inventory": "02_inventory",
    "latex_digest": "03_latex_digest",
    "structure": "04_structure",
    "front": "05_front",
    "references": "06_references",
    "normalize": "07_normalize",
    "formulas": "08_formulas",
    "body": "09_body",
    "links": "10_links",
    "assemble": "11_assemble",
    "validate": "12_validate",
    "fidelity": "13_fidelity",
    "pmc_style": "14_pmc_style",
    "package": "15_package",
    "status": "16_status",
    "cost": "17_cost",
    "preview": "18_preview",
}
OVERVIEW_NAME = "19_overview"
LEGACY_OVERVIEW_NAMES = ("20_overview",)  # before 2026-12-14 (07_doi removed): renamed by migrate_overview()


def overview_dir() -> Path:
    """Where overview.py writes index.html.

    LATEX_JATS_OVERVIEW wins. Else a scratch LATEX_JATS_OUTPUT writes next to that
    folder (not into the live data/19_overview). Unset both: data/19_overview.
    """
    env = os.environ.get("LATEX_JATS_OVERVIEW")
    if env:
        return Path(env).absolute()
    out = os.environ.get("LATEX_JATS_OUTPUT")
    if out:
        return Path(out).absolute().parent / OVERVIEW_NAME
    return DATA_DIR / OVERVIEW_NAME


def migrate_overview(path: Path) -> None:
    """A numbered overview folder (not one named by LATEX_JATS_OVERVIEW) takes over its old name's
    folder, e.g. data/20_overview -> data/19_overview, when the new one does not exist yet."""
    if path.name != OVERVIEW_NAME or path.exists():
        return
    for name in LEGACY_OVERVIEW_NAMES:
        old = path.with_name(name)
        if old.is_dir():
            old.rename(path)
            return


OVERVIEW_DIR = overview_dir()


def status_file(paper_id: str) -> Path:
    return stage_dir(paper_id, "status", create=False) / "status.json"

from src.config import CONFIG as _CONFIG  # noqa: E402

DEFAULT_MODEL = _CONFIG.get("model", "gemini-3.8-flash")
THINKING_LEVELS = ("minimal", "low", "medium", "high")

ARXIV_ID = re.compile(r"^(\d{4}\.\d{4,5}|[a-z\-]+(\.[A-Z]{2})?/\d{7})(v\d+)?$")


def is_arxiv_id(pid: str) -> bool:
    """True for an arXiv id, including test variants `<arxiv id>_<tag>` (sources.py:194)."""
    return bool(ARXIV_ID.match((pid or "").split("_")[0]))


def paper_dir(paper_id: str) -> Path:
    return OUTPUT_DIR / paper_id


# Earlier names of each stage folder, newest first; renamed to STAGE_DIRS on first use (stage_dir).
# 2026-12-14: 07_doi removed, 08_normalize .. 19_preview renumbered to 07_normalize .. 18_preview.
# Before 2026-10-29: the first layout (03_macros, 05_references, 06_normalize ..., package).
# An old 07_doi (or 05b_doi) folder is left where it is: nothing reads it any more.
LEGACY_DIRS = {
    "latex_digest": ("03_macros",),  # 2026-11: macros → latex_digest
    "structure": ("03_structure",),
    "front": ("04_front",),
    "references": ("05_references",),
    "normalize": ("08_normalize", "06_normalize"),
    "formulas": ("09_formulas", "07_formulas"),
    "body": ("10_body", "08_body"),
    "links": ("11_links", "09_links"),
    "assemble": ("12_assemble", "10_assemble"),
    "validate": ("13_validate", "11_validate"),
    "fidelity": ("14_fidelity", "12_fidelity"),
    "pmc_style": ("15_pmc_style",),  # the first layout's 14_pmc_style is today's name
    "package": ("16_package", "package"),
    "status": ("17_status",),
    "cost": ("18_cost",),
    "preview": ("19_preview", "13_preview"),
}
LEGACY_FILES = {"fidelity": "fidelity_report.html", "status": "status.json", "cost": "cost_report.html"}  # were at the paper root
LEGACY_INNER_FILES = {"latex_digest": ("macros.json", "latex_digest.json")}  # file name inside the renamed folder


def _migrate_dirs(paper_id: str) -> None:
    """Rename every stage folder that still has an earlier name (all stages at once, so code that
    joins paper_dir / STAGE_DIRS[...] directly sees the new names too). A stage whose new folder
    exists keeps it; its old folders stay untouched. No legacy name is another stage's new name
    (tests/test_layout.py), so a rename never lands on a folder in use."""
    base = paper_dir(paper_id)
    if not base.is_dir():
        return
    for stage, names in LEGACY_DIRS.items():
        new = base / STAGE_DIRS[stage]
        if new.exists():
            continue
        old = next((base / n for n in names if (base / n).is_dir()), None)
        if old is not None:
            old.rename(new)


def _migrate(paper_id: str, stage: str, path: Path) -> None:
    _migrate_dirs(paper_id)
    loose = paper_dir(paper_id) / LEGACY_FILES.get(stage, "")
    if stage in LEGACY_FILES and loose.is_file():
        path.mkdir(parents=True, exist_ok=True)
        loose.replace(path / loose.name)
    inner = LEGACY_INNER_FILES.get(stage)
    if inner:
        src, dest = path / inner[0], path / inner[1]
        if src.is_file() and not dest.exists():
            src.replace(dest)


def stage_dir(paper_id: str, stage: str, create: bool = True) -> Path:
    path = paper_dir(paper_id) / STAGE_DIRS[stage]
    _migrate(paper_id, stage, path)
    if create:
        path.mkdir(parents=True, exist_ok=True)
    return path


def read_json(path: Path):
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: Path, data) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(data, handle, indent=2, ensure_ascii=False)
        handle.write("\n")
    tmp.replace(path)


def write_text(path: Path, text: str) -> None:
    """Write atomically (a temporary file in the same folder, then os.replace): a kill mid-write
    leaves the old file or the new one, never half of one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    import threading  # noqa: PLC0415
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            tmp.unlink()


def read_call_logs(logs: Path) -> tuple[list[tuple[Path, dict]], list[Path]]:
    """Every <logs>/*/call.json, sorted: ([(path, call)], [unreadable paths]). A log cut by a kill
    (or not a JSON object) is returned in the second list so callers report it instead of crashing."""
    calls: list[tuple[Path, dict]] = []
    bad: list[Path] = []
    for path in sorted(logs.glob("*/call.json")) if logs.is_dir() else []:
        try:
            call = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError):
            bad.append(path)
            continue
        if isinstance(call, dict):
            calls.append((path, call))
        else:
            bad.append(path)
    return calls, bad


def need(path: Path, stage: str) -> Path:
    """Fail with a clear message when an earlier stage has not produced its file."""
    if not path.exists():
        sys.exit(f"FAILED: {rel(path)} is missing; run the `{stage}` stage first")
    return path


def pandoc_bin() -> str:
    found = os.environ.get("PANDOC") or shutil.which("pandoc")
    if not found:
        sys.exit("FAILED: pandoc not found (brew install pandoc)")
    return found


def pandoc_version() -> tuple[int, ...]:
    out = subprocess.run([pandoc_bin(), "--version"], capture_output=True, text=True).stdout
    match = re.search(r"pandoc(?:\.exe)?\s+([\d.]+)", out)
    return tuple(int(x) for x in match.group(1).split(".")) if match else (0,)


def run_pandoc(args: list[str], stdin: str | None = None, timeout: int = 600) -> subprocess.CompletedProcess:
    return subprocess.run(
        [pandoc_bin(), *args], input=stdin, capture_output=True, text=True, timeout=timeout
    )


def one_line(text: str, limit: int = 160) -> str:
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def rel(path: Path) -> str:
    """A path as shown to the user: relative to the project when it is inside it."""
    try:
        return str(Path(path).relative_to(PROJECT_ROOT))
    except ValueError:
        return str(path)


def final_xml_sha256(paper_id: str) -> str | None:
    """sha256 of data/output/<id>/<id>.xml; gates record it so a stale result is never trusted."""
    import hashlib  # noqa: PLC0415
    path = paper_dir(paper_id) / f"{paper_id}.xml"
    return hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
