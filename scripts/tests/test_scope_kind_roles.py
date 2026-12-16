"""jats_walk._scope_kind: a verified non-float role beats the name-substring guess; with no facts the guess stays."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import facts, jats_walk  # noqa: E402


def _row(name, role):
    return {"name": name, "role": role, "what": "environment", "origin": "local", "package": ""}


def test_guess_without_facts_is_unchanged():
    facts.clear()
    assert jats_walk._scope_kind([["", None], ["figurebox", None]], set()) == "fig"
    assert jats_walk._scope_kind([["", None], ["mytable", None]], set()) == "table"


def test_verified_text_role_stops_the_guess():
    try:
        facts.set_rows([_row("figurebox", "text")])
        assert jats_walk._scope_kind([["", None], ["figurebox", None]], set()) is None
        assert jats_walk._scope_kind([["", None], ["figure", None]], set()) == "fig"  # unlisted: guess stays
    finally:
        facts.clear()
