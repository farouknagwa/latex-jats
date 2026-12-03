"""Review 2026-12-02 items 5.3, 5.4, 5.7 (front) and 5.8.

5.3  the front check rejects an abstract environment left out of abstract_latex, and given/surname
     swapped against the printed "Given Surname" / "Surname, Given";
5.4  a note becomes editor contribs only when its text minus the label is person names;
5.7  a kept front reply is reused only for the same content (hash), not the same word count;
5.8  an MSC/PACS label is the kwd-group title, not part of the first kwd; date_iso must match date_text;
"""
from __future__ import annotations

import hashlib
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from assemble import class_kwd_group, editor_names  # noqa: E402
from front import FrontReply, date_problems, front_cache_reusable, front_source, make_check  # noqa: E402

FLAT = r"""\documentclass{article}
\title{Deep Widgets}
\author{Ann Lee \and Bob Stone}
\begin{document}
\maketitle
\begin{abstract}
We propose deep widgets and show they are fast.
\end{abstract}
\section{Intro}
Text.
\end{document}
"""


def _check():
    body = FLAT.split(r"\begin{document}")[1]
    src = front_source(FLAT, {"first_body_heading": "s1", "headings": [{"id": "s1", "start": body.find(r"\section")}]})
    src_latex = "\n".join(src["preamble_commands"]) + "\n" + src["region"]
    return make_check(src_latex, src_latex, "", flat=FLAT)


GOOD = dict(title_latex="Deep Widgets", authors=[{"given_names": "Ann", "surname": "Lee"},
                                                 {"given_names": "Bob", "surname": "Stone"}],
            abstract_latex="We propose deep widgets and show they are fast.")


def test_good_reply_passes():
    assert _check()(FrontReply(**GOOD)) == []


def test_abstract_in_other_metadata_rejected():
    bad = dict(GOOD, abstract_latex="", other_metadata=[{"text": "We propose deep widgets and show they are fast.",
                                                         "reason": "summary"}])
    assert any("abstract environment" in p for p in _check()(FrontReply(**bad)))


def test_swapped_names_rejected():
    bad = dict(GOOD, authors=[{"given_names": "Lee", "surname": "Ann"}, {"given_names": "Stone", "surname": "Bob"}])
    problems = _check()(FrontReply(**bad))
    assert sum("swapped" in p for p in problems) == 2


def test_date_iso_against_date_text():
    assert date_problems("30 July 2018", "2018-07-30") == []
    assert date_problems("July 2018", "2018-07") == []
    assert date_problems("2018", "2018") == []
    assert date_problems("30 July 2018", "2018-06-30")  # month
    assert date_problems("30 July 2018", "2017-07-30")  # year
    assert date_problems("30 July 2018", "2018-07-03")  # day
    assert date_problems("", "2018-07-30")  # nothing printed
    assert date_problems("\\today", "") == []


def test_editor_only_for_names():
    assert editor_names("Kevin Murphy and Bernhard Schölkopf") == [("Kevin", "Murphy"), ("Bernhard", "Schölkopf")]
    assert editor_names("Editor: Jane Doe") == [("Jane", "Doe")]
    assert editor_names("Edited by Ann van der Berg, Bob Lee") == [("Ann", "van der Berg"), ("Bob", "Lee")]
    assert editor_names("Submitted to the Editor 2020") == []
    assert editor_names("Version 2 of the editorial board list") == []


def test_class_label_is_the_group_title():
    assert class_kwd_group("PACS", "PACS: 03.65.-w; 05.30.Jp") == (
        '<kwd-group kwd-group-type="PACS"><title>PACS</title><kwd>03.65.-w</kwd><kwd>05.30.Jp</kwd></kwd-group>')
    assert "<title>2010 Mathematics Subject Classification</title><kwd>60G15</kwd><kwd>62F15</kwd>" in \
        class_kwd_group("MSC", "2010 Mathematics Subject Classification: 60G15, 62F15")
    assert class_kwd_group("MSC", "60G15; 62F15") == (
        '<kwd-group kwd-group-type="MSC"><kwd>60G15</kwd><kwd>62F15</kwd></kwd-group>')


def test_front_reuse_compares_the_acknowledgements_by_hash():
    src = r"\title{Deep Widgets}"
    sha = lambda t: hashlib.sha256(t.encode("utf-8")).hexdigest()  # noqa: E731
    cached = {"source_sha256": sha(src), "ack_words": 3, "ack_sha256": sha("We thank Ann.")}
    assert front_cache_reusable(cached, src, 3, "We thank Ann.")
    # same number of words in the acknowledgements, other words: asked again
    assert not front_cache_reusable(cached, src, 3, "We thank Bob.")
