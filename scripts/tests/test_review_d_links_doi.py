"""Review 2026-12-02 items 5.2, 5.6, 5.8 (links) and the DOI design gap.

5.2  a saved links decision is reused by mention text + context, only for a target that is still a
     candidate; cached figure/table numbers only for floats with the same id and caption;
5.8  two tables with one number link nothing (the dict used to keep the last one silently);
5.6  a doi.json flagged "_disabled" (crossref.enabled false) is read again once the lookup is on;
DOI  an author check when both sides list authors; a reference with no year needs an author match.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from lxml import etree  # noqa: E402

import assemble  # noqa: E402
import doi  # noqa: E402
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


def _seg_ref(title, year="", surnames=()):
    segs = [{"text": s, "field": "surname", "person": i + 1, "role": "author"} for i, s in enumerate(surnames)]
    segs += [{"text": title, "field": "article-title", "person": 0}]
    if year:
        segs.append({"text": year, "field": "year", "person": 0})
    return {"id": "r1", "publication_type": "journal", "segments": segs, "text": " ".join(s["text"] for s in segs)}


def _cand(title, year, authors=None, doi_="10.1/x"):
    c = {"doi": doi_, "title": title, "year": str(year), "type": "journal-article"}
    if authors is not None:
        c["authors"] = authors
    return c


def test_author_check():
    title = "Attention is all you need"
    assert doi.pick([_cand(title, 2017, ["Vaswani", "Shazeer"])], title, "2017", surnames=["Vaswani"])
    assert doi.pick([_cand(title, 2017, ["Smith"])], title, "2017", surnames=["Vaswani"]) is None
    # a particle or accent printed on one side only
    assert doi.pick([_cand(title, 2017, ["Van der Waals"])], title, "2017", surnames=["Waals"])
    assert doi.pick([_cand(title, 2017, ["Schölkopf"])], title, "2017", surnames=["Scholkopf"])
    # a cache from before candidate authors were recorded: judged as before
    assert doi.pick([_cand(title, 2017)], title, "2017", surnames=["Vaswani"])


def test_no_year_needs_an_author_match():
    title = "Attention is all you need"
    assert doi.pick([_cand(title, 2017)], title, "", surnames=["Vaswani"]) is None
    assert doi.pick([_cand(title, 2017, [])], title, "") is None
    assert doi.pick([_cand(title, 2017, ["Vaswani"])], title, "", surnames=["Vaswani"])


def test_ref_surnames_both_paths():
    assert doi.ref_surnames(_seg_ref("T", "2017", ["Lee", "Stone"])) == ["Lee", "Stone"]
    el = {"element": {"authors": [{"surname": "Lee", "given": "A"}, {"collab": "ATLAS Collaboration"}]}}
    assert doi.ref_surnames(el) == ["Lee", "ATLAS Collaboration"]


def test_reenabled_lookup_reads_a_cache_marked_disabled():
    """doi.json written while crossref.enabled was false holds a "_disabled": true flag; the next
    enabled run re-judges the cached entries and drops the flag instead of failing on it."""
    ref = _seg_ref("Attention is all you need", "2017", ["Vaswani"])
    entry = {"format": doi.CACHE_FORMAT, "query_title": "Attention is all you need", "query_text": ref["text"],
             "book": False, "doi": "10.1/a", "candidates": [_cand("Attention is all you need", 2017, ["Vaswani"], "10.1/a")]}
    with tempfile.TemporaryDirectory() as t:
        t = Path(t)
        (t / "refs").mkdir()
        (t / "doi").mkdir()
        (t / "refs" / "references.json").write_text(json.dumps({"refs": [ref]}))
        (t / "doi" / "doi.json").write_text(json.dumps({"r1": entry, "_disabled": True}))
        with mock.patch.object(doi, "stage_dir", lambda pid, name, create=True: t / ("refs" if name == "references" else "doi")), \
                mock.patch.dict(doi.CFG, {"enabled": True}), mock.patch.object(doi, "query", lambda text: 1 / 0), \
                mock.patch.object(sys, "argv", ["doi.py", "x"]), mock.patch("builtins.print"):
            doi.main()
        got = json.loads((t / "doi" / "doi.json").read_text())
    assert got == {"r1": {**entry, "title": "Attention is all you need", "year": "2017",
                           "type": "journal-article", "similarity": 1.0}}
    assert assemble.keep_crossref_doi(ref, got["r1"])
