"""Placeholder until the publishing system sets the real dates. To change the policy,
change only this function.
"""
from __future__ import annotations

from datetime import date

LOCAL_PUB_DATE_SOURCE = "placeholder-run-date"


def local_publication_dates(pid: str, today: date | None = None) -> dict:
    """Run-date placeholder pub-date for a non-arXiv paper. `pid` is unused today."""
    day = today or date.today()
    return {"published": day.isoformat(), "published_source": LOCAL_PUB_DATE_SOURCE}


def placeholder_message(pid: str, published: str) -> str:
    return (
        f"{pid} is not an arXiv paper: pub-date set to the run date {published} "
        f"as a placeholder (the publishing system should set the real date)."
    )
