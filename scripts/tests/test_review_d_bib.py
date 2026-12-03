"""Review 2026-12-02 items 5.5 and 5.7 (references).

5.5: a .bib is numbered as its BibTeX style sorts it (plain/abbrv/alpha sorted, unsrt as cited), alpha
labels are alpha.bst's ([Abe02a], [ABC+10], [Alp03]), biblatex labelalpha is read, contributed biblatex
styles are mapped by family, and a braced group author ({ATLAS Collaboration}) stays one collab.
The expected orders and labels below are what bibtex 0.99d printed for the same .bib (TeX Live 2025).

5.7: a kept references.json answers only for entries with the same key AND text, and a partial rerun
keeps today's ids (an old record's id must not come back as a second rN).
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from references import alpha_labels, bib_order, reusable_tagged, stale_entries, structured_refs  # noqa: E402
from src.bibtex import element_from, parse_bib, parse_biblatex_bbl, split_names  # noqa: E402
from src.citestyle import detect  # noqa: E402

BIB = r"""
@article{zeta, author={Zed, Zoe}, title={Zeta paper on things}, journal={J}, year={2001}}
@article{alpha, author={Abel, Ann}, title={Alpha paper on things}, journal={J}, year={2002}}
@misc{scheme, author={{Alphabet Collaboration}}, title={Third}, year={2003}}
@article{vdw, author={van der Waals, J. D. and {\"O}zt{\"u}rk, Ahmet}, title={T}, journal={J}, year={1900}}
@article{many, author={A. Aa and B. Bb and C. Cc and D. Dd and E. Ee}, title={Many}, journal={J}, year={2010}}
@article{four, author={A. Abel and B. Bb and C. Cc and D. Dd}, title={Four}, journal={J}, year={2010}}
@article{two1, author={Ann Abel and Bob Bee}, title={Second two}, journal={J}, year={2002}}
@article{two2, author={Ann Abel and Bob Bee}, title={First two}, journal={J}, year={2002}}
@article{etal, author={Ann Abel and others}, title={Etal}, journal={J}, year={2002}}
@book{noauth, editor={Eve Editor}, title={Edited}, year={1999}}
@misc{nothing, title={No author}, year={1998}, key={Key}}
@article{abel2, author={Abel, Zack}, title={Alpha again}, journal={J}, year={2002}}
"""
CITED = ["zeta", "alpha", "scheme", "vdw", "many", "four", "two1", "two2", "etal", "noauth", "nothing", "abel2"]


def entries():
    allbib = parse_bib(BIB)
    return [(k, allbib[k]) for k in CITED]


def test_plain_and_abbrv_order_as_bibtex():
    assert [k for k, _ in bib_order(entries(), "sorted", "plain")] == [
        "many", "four", "alpha", "two2", "two1", "etal", "abel2", "scheme", "noauth", "nothing", "vdw", "zeta"]
    assert [k for k, _ in bib_order(entries(), "sorted", "abbrv")] == [
        "many", "alpha", "four", "two2", "two1", "etal", "abel2", "scheme", "noauth", "nothing", "vdw", "zeta"]


def test_alpha_labels_and_order_as_bibtex():
    ordered = bib_order(entries(), "alpha", "alpha")
    labels = alpha_labels(ordered)
    assert [(k, labels[k]) for k, _ in ordered] == [
        ("etal", "A+02"), ("two2", "AB02a"), ("two1", "AB02b"), ("many", "ABC+10"), ("four", "ABCD10"),
        ("alpha", "Abe02a"), ("abel2", "Abe02b"), ("scheme", "Alp03"), ("noauth", "Edi99"),
        ("nothing", "Key98"), ("vdw", "vdWÖ00"), ("zeta", "Zed01")]


def _structured(tex: str, bib: str = BIB, bbl: str | None = None):
    with tempfile.TemporaryDirectory() as d:
        root = Path(d)
        (root / "files").mkdir()
        meta = {"bib_files": [], "biblatex_bbl": []}
        if bbl is None:
            (root / "files" / "refs.bib").write_text(bib, encoding="utf-8")
            meta["bib_files"] = ["refs.bib"]
        else:
            (root / "files" / "main.bbl").write_text(bbl, encoding="utf-8")
            meta["biblatex_bbl"] = ["main.bbl"]
        (root / "sources.json").write_text(json.dumps(meta), encoding="utf-8")
        with mock.patch("references.stage_dir", lambda *a, **k: root):
            return structured_refs("x", tex)


def test_plain_numbered_in_sorted_order():
    tex = r"\documentclass{article}\begin{document}\cite{zeta}\cite{alpha}\bibliographystyle{plain}\bibliography{refs}\end{document}"
    refs = _structured(tex)
    assert [(r["key"], r["label"]) for r in refs] == [("alpha", "1"), ("zeta", "2")]
    unsrt = _structured(tex.replace("{plain}", "{unsrt}"))
    assert [(r["key"], r["label"]) for r in unsrt] == [("zeta", "1"), ("alpha", "2")]


def test_alpha_style_labels_from_bib():
    tex = (r"\documentclass{article}\begin{document}\cite{zeta} \cite{alpha} \cite{scheme}"
           r"\bibliographystyle{alpha}\bibliography{refs}\end{document}")
    refs = _structured(tex)
    assert [(r["key"], r["label"]) for r in refs] == [("alpha", "Abe02"), ("scheme", "Alp03"), ("zeta", "Zed01")]
    assert refs[1]["element"]["authors"] == [{"collab": "Alphabet Collaboration"}]


def test_biblatex_labelalpha():
    bbl = r"""
\entry{abel}{article}{}
  \name{author}{1}{}{{{hash=1}{family={Abel},familyi={A\bibinitperiod},given={Ann},giveni={A\bibinitperiod}}}}
  \field{labelalpha}{Abe02}
  \field{extraalpha}{1}
  \field{title}{One}
  \field{year}{2002}
\endentry
\entry{atlas}{article}{}
  \name{author}{1}{}{{{hash=2}{family={{ATLAS Collaboration}},familyi={A\bibinitperiod}}}}
  \field{labelalpha}{ATL12}
  \field{title}{Observation}
  \field{year}{2012}
\endentry
"""
    tex = r"\documentclass{article}\usepackage[style=alphabetic]{biblatex}\begin{document}\cite{abel,atlas}\end{document}"
    refs = _structured(tex, bbl=bbl)
    assert [r["label"] for r in refs] == ["Abe02a", "ATL12"]
    assert parse_biblatex_bbl(bbl)[1][1]["people"]["author"] == [{"collab": "ATLAS Collaboration"}]


def test_biblatex_contributed_styles_by_family():
    for opt, mode in [("ext-numeric-comp", "numeric"), ("trad-plain", "numeric"), ("trad-alpha", "alpha"),
                      ("ext-authoryear-comp", "authoryear"), ("ext-alphabetic", "alpha")]:
        tex = r"\documentclass{article}\usepackage[style=%s]{biblatex}\begin{document}\cite{a}\end{document}" % opt
        assert detect(tex, None, []).mode == mode, opt


def test_group_authors_stay_one_collab():
    bib = parse_bib(r"""@article{atlas, author={{ATLAS Collaboration}}, title={T}, journal={J}, year={2012}}
@book{bn, author={{Barnes and Noble}}, title={C}, year={1999}}
@article{fr, author={Fran{\c c}ois Dupont and Smith, Ann}, title={T}, journal={J}, year={1999}}""")
    assert element_from("atlas", bib["atlas"])["authors"] == [{"collab": "ATLAS Collaboration"}]
    assert element_from("bn", bib["bn"])["authors"] == [{"collab": "Barnes and Noble"}]
    assert element_from("fr", bib["fr"])["authors"] == [
        {"surname": "Dupont", "given": "François", "suffix": ""}, {"surname": "Smith", "given": "Ann", "suffix": ""}]
    assert split_names("{ATLAS Collaboration} and Ann Lee")[0][0] == {"collab": "ATLAS Collaboration"}


def test_reuse_needs_same_text_and_keeps_todays_ids():
    old = [{"key": "a", "id": "r1", "label": "1", "text": "A. Old title. 2001.",
            "segments": [{"text": "A. Old title. 2001.", "field": "none", "person": 0}], "publication_type": "journal"},
           {"key": "b", "id": "r2", "label": "2", "text": "B. Same. 2002.",
            "segments": [{"text": "B. Same. 2002.", "field": "none", "person": 0}], "publication_type": "book"}]
    items = [{"key": "new", "text": "N. 2000."}, {"key": "a", "text": "A. New title. 2001."},
             {"key": "b", "text": "B. Same. 2002."}]
    kept = reusable_tagged(old, items)
    assert list(kept) == ["b"]  # "a" changed its text: asked again
    assert set(kept["b"]) == {"publication_type", "segments"}  # never the old id "r2" or label "2"


def test_stale_entries_seen_without_model():
    flat = (r"\documentclass{article}\begin{document}\begin{thebibliography}{9}"
            r"\bibitem{a} A. New title. 2001.\bibitem{b} B. Same. 2002.\end{thebibliography}\end{document}")
    old = [{"key": "a", "text": "A. Old title. 2001.", "segments": [{"text": "A. Old title. 2001.", "field": "none"}]},
           {"key": "b", "text": "B. Same. 2002.", "segments": [{"text": "B. Same. 2002.", "field": "none"}]}]
    assert stale_entries(flat, old) == ["a"]
