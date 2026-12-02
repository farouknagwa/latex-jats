"""Assemble a stage's instructions from prompts/<stage>/*.md.

Every .md file in the stage folder is joined in file-name order (core.md
first by convention: name later parts 10_*.md, 20_*.md ...). The call log
records which files went in, so a reply can always be traced to the exact
wording that produced it.

    python3 -B scripts/src/prompting.py          # print every stage's prompt size
"""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path

if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from src.common import PROMPTS_DIR  # noqa: E402


@dataclass
class Prompt:
    stage: str
    text: str
    paths: list[Path]


def assemble(stage: str) -> Prompt:
    folder = PROMPTS_DIR / stage
    if not folder.is_dir():
        raise FileNotFoundError(f"no prompt folder prompts/{stage}/")
    paths = sorted(folder.glob("*.md"), key=lambda p: (p.name != "core.md", p.name))
    if not paths:
        raise FileNotFoundError(f"prompts/{stage}/ has no .md files")
    text = "\n\n".join(p.read_text(encoding="utf-8").strip() for p in paths)
    return Prompt(stage, text, paths)


def main() -> int:
    for folder in sorted(p for p in PROMPTS_DIR.iterdir() if p.is_dir()):
        prompt = assemble(folder.name)
        print(f"{folder.name:12s} {len(prompt.text):6d} chars  {', '.join(p.name for p in prompt.paths)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
