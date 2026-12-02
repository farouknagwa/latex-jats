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
INPUT_DIR = Path(os.environ.get("LATEX_JATS_INPUT", DATA_DIR / "input"))  # override for mature/read-only inputs
OUTPUT_DIR = Path(os.environ.get("LATEX_JATS_OUTPUT", DATA_DIR / "output"))  # override for tests / scratch reruns
VENDOR_DIR = SCRIPTS_DIR / "vendor"  # scripts/vendor (JATS DTD/XSD, PMC Style Checker, MathJax, pdf.js)
PRICES_PATH = SCRIPTS_DIR / "prices.json"

STAGE_DIRS = {  # one numbered folder per pipeline stage, in pipeline order (20_overview is global: data/20_overview)
    "sources": "01_sources",
    "inventory": "02_inventory",
    "latex_digest": "03_latex_digest",
    "structure": "04_structure",
    "front": "05_front",
    "references": "06_references",
    "doi": "07_doi",
    "normalize": "08_normalize",
    "formulas": "09_formulas",
    "body": "10_body",
    "links": "11_links",
    "assemble": "12_assemble",
    "validate": "13_validate",
    "fidelity": "14_fidelity",
    "pmc_style": "15_pmc_style",
    "package": "16_package",
    "status": "17_status",
    "cost": "18_cost",
    "preview": "19_preview",
}
OVERVIEW_DIR = Path(os.environ.get("LATEX_JATS_OVERVIEW", DATA_DIR / "20_overview"))  # override for tests only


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


LEGACY_DIRS = {"latex_digest": "03_macros",  # 2026-11: macros → latex_digest
               "structure": "03_structure", "front": "04_front", "references": "05_references",
               "doi": "05b_doi", "normalize": "06_normalize", "formulas": "07_formulas", "body": "08_body", "links": "09_links",
               "assemble": "10_assemble", "validate": "11_validate", "fidelity": "12_fidelity", "preview": "13_preview",
               "pmc_style": "14_pmc_style", "package": "package"}  # layout before 2026-10-29: renamed on first use
LEGACY_FILES = {"fidelity": "fidelity_report.html", "status": "status.json", "cost": "cost_report.html"}  # were at the paper root
LEGACY_INNER_FILES = {"latex_digest": ("macros.json", "latex_digest.json")}  # file name inside the renamed folder


def _migrate(paper_id: str, stage: str, path: Path) -> None:
    old = paper_dir(paper_id) / LEGACY_DIRS.get(stage, "")
    if stage in LEGACY_DIRS and old.is_dir() and not path.exists():
        old.rename(path)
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
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")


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
