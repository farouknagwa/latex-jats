"""Run settings from scripts/config.json (model, thinking per call, tag set, journal, Crossref).

    from src.config import CONFIG, thinking_for
    thinking_for("latex_digest")  # -> "medium"

Command-line flags (--model, --thinking-level) override what is here.
"""

from __future__ import annotations

import json
from pathlib import Path

CONFIG_PATH = Path(__file__).resolve().parent.parent / "config.json"


def load() -> dict:
    with open(CONFIG_PATH, encoding="utf-8") as handle:
        return json.load(handle)


CONFIG = load()


def thinking_for(step: str) -> str:
    t = CONFIG.get("thinking", {})
    return t.get("per_call", {}).get(step, t.get("default", "medium"))


def escalation() -> tuple[int, str]:
    t = CONFIG.get("thinking", {})
    return int(t.get("escalate_after_rejections", 2)), t.get("escalate_to", "high")


def workers_for(stage: str, default: int = 4) -> int:
    """Thread-pool size for a stage (config.json concurrency.stages), at least 1."""
    c = CONFIG.get("concurrency", {})
    return max(1, int(c.get("stages", {}).get(stage, c.get("max_workers", default))))


def batch_size(stage: str, default: int = 1) -> int:
    """Items per model call for a stage (config.json concurrency.batch_size.<stage>, else .default); 1 = one item per call."""
    b = CONFIG.get("concurrency", {}).get("batch_size", {})
    return max(1, int(b.get(stage, b.get("default", default))))


def concurrency() -> dict:
    c = CONFIG.get("concurrency", {})
    return {"max_workers": max(1, int(c.get("max_workers", 15))),
            "retries": int(c.get("rate_limit_retries", 6)),
            "base": float(c.get("backoff_base_seconds", 2)),
            "cap": float(c.get("backoff_max_seconds", 60))}


TAG_SET = CONFIG.get("tag_set", "publishing")
JOURNAL = CONFIG.get("journal", {})

# JATS 1.4 tag sets with MathML 3 (NLM): where setup.py gets them, where they live, which DOCTYPE to write
SCHEMA_SETS = {
    "archiving": {"name": "JATS 1.4 Archiving", "dir": "jats-archiving-1.4-mathml3",
                  "dtd_zip": "https://public.nlm.nih.gov/projects/jats/archiving/1.4/JATS-Archiving-1-4-MathML3-DTD.zip",
                  "xsd_zip": "https://public.nlm.nih.gov/projects/jats/archiving/1.4/xsd/JATS-Archiving-1-4-MathML3-XSD.zip",
                  "dtd_zip_sha256": "fb91b6afecc1c9e5c008906dcf947265378f822b8789f6980f8186fb2f71f6de",
                  "xsd_zip_sha256": "53d4d4793e683a23b9a1fd804aa2bf3ef24add846e39568bf165fc8d4cd0cf6c",
                  "public": "-//NLM//DTD JATS (Z39.96) Journal Archiving and Interchange DTD with MathML3 v1.4 20241031//EN",
                  "dtd": "JATS-archivearticle1-4-mathml3.dtd", "xsd": "JATS-archivearticle1-4-mathml3.xsd"},
    "publishing": {"name": "JATS 1.4 Publishing", "dir": "jats-publishing-1.4-mathml3",
                   "dtd_zip": "https://public.nlm.nih.gov/projects/jats/publishing/1.4/JATS-Publishing-1-4-MathML3-DTD.zip",
                   "xsd_zip": "https://public.nlm.nih.gov/projects/jats/publishing/1.4/xsd/JATS-Publishing-1-4-MathML3-XSD.zip",
                   "dtd_zip_sha256": "d61a6f46e15508416168fda48de0f88c20bdb43ed09eb39c416a21dbafa79fda",
                   "xsd_zip_sha256": "7ccf4aa85554d967959dbecc30574b554e893eeca146ba920d66f964a471042b",
                   "public": "-//NLM//DTD JATS (Z39.96) Journal Publishing DTD with MathML3 v1.4 20241031//EN",
                   "dtd": "JATS-journalpublishing1-4-mathml3.dtd", "xsd": "JATS-journalpublishing1-4-mathml3.xsd"},
}
SCHEMA = SCHEMA_SETS[TAG_SET]
