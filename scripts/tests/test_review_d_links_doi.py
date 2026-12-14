"""Review 2026-12-02 items 5.2 and 5.8 (links). The DOI parts (5.6, author check) went with the
07_doi stage (removed 2026-12-14).

5.2  a saved links decision is reused by mention text + context, only for a target that is still a
     candidate; cached figure/table numbers only for floats with the same id and caption;
5.8  two tables with one number link nothing (the dict used to keep the last one silently);
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lxml import etree  # noqa: E402

from links import mention_fingerprint, mention_key, resolve_mention_decisions, reused_numbers, unique_numbers  # noqa: E402


def _mention(before, text, after, cands):
    m = {"before": before, "text": text, "after": after, "candidates": cands, "section": "s1"}
    m["mention_id"] = mention_key(m)
    return m


def test_decision_follows_the_mention_not_its_position():
    old = [_mention("by ", "(2)", " we get", ["e2a", "e2b"]), _mention("and ", "(3)", " holds", ["e3a", "e3b"])]
    # a cache from before content ids: positional m1, m2 with their context
    cache = {"mentions": {"m1": "e2b", "m2": "e3a"},
             "mention_texts": {"m1": mention_fingerprint(old[0]), "m2": mention_fingerprint(old[1])}}
    now = [_mention("see ", "(1)", " first", ["e1a", "e1b"]),
           _mention("by ", "(2)", " we get", ["e2a", "e2b"]),
           _mention("and ", "(3)", " holds", ["e3b", "e3c"])]
    got = resolve_mention_decisions(now, cache)
    # the new mention is asked; the third's old target e3a is no longer a candidate
    assert got == {now[1]["mention_id"]: "e2b"}
    # same rule for a decision stored under today's content id
    assert resolve_mention_decisions(now, {"mentions": {now[2]["mention_id"]: "e3a"}}) == {}


def test_cached_numbers_only_for_the_same_float():
    figs = [etree.fromstring('<fig id="fig1"><caption><p>Loss curve</p></caption></fig>'),
            etree.fromstring('<fig id="fig2"><caption><p>New plot</p></caption></fig>')]
    cached = {"fig1": "1", "fig2": "2", "fig9": "9"}
    assert reused_numbers(cached, {"fig1": "Loss curve", "fig2": "Old plot"}, figs) == {"fig1": "1"}
    assert reused_numbers(cached, {}, figs) == {"fig1": "1", "fig2": "2"}


def test_duplicate_table_numbers_link_nothing(capsys):
    got = unique_numbers({"tab1": "1", "tab2": "2", "tab3": "2"}, "table")
    assert got == {"1": "tab1"}
    assert "table number 2 is given to 2 floats" in capsys.readouterr().out

