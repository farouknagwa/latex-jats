"""PDF words vs XML words: an advisory check for text the XML silently lacks (REVIEW_2026-12-14 F1).

Nothing in the other checks compares the words the arXiv PDF prints with the words of the XML. A front-matter
note, a footnote, a box or a whole paragraph that no stage placed is invisible to every source-side check
(they only count what the source text *lists*). This module measures from the other side.

It is advisory, never a gate: pdftotext splits accented words, joins words in tables, reads text inside vector
figures, repeats running headers and prints math as letters, so a PDF-minus-XML word count is noisy (about
6-17 clusters on an unmodified paper). A hard failure would quarantine good papers. What is reliable is a
*cluster*: several distinct prose words missing within a short stretch of the PDF reading order, which is what
a lost note or paragraph looks like. The report lists those clusters so a human or a later stage can look.
"""

from __future__ import annotations

import collections
import re
import shutil
import subprocess
from pathlib import Path

MIN_LETTERS = 4
MAX_LETTERS = 24     # longer "words" are pdftotext run-togethers ("thenumberoftrainable...")
WINDOW = 40          # PDF words (4+ letters) a cluster must fall inside
MIN_MISSING = 6      # missing word occurrences in the window
MIN_DISTINCT = 5     # ... of at least this many distinct words
REPEAT_PAGES = 3     # a cluster whose words recur on this many pages is a running header/footer
MML = "http://www.w3.org/1998/Math/MathML"


def tokens(text: str) -> list[str]:
    text = (text or "").replace("­", "")
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    return [w.casefold() for w in re.findall(r"[^\W\d_]{%d,%d}" % (MIN_LETTERS, MAX_LETTERS), text, re.U)]


def xml_counter(root) -> collections.Counter:
    texts = root.xpath(
        "//text()[not(ancestor::*[local-name()='tex-math']) and not(ancestor::*[namespace-uri()=$m])]", m=MML)
    return collections.Counter(tokens(" ".join(str(t) for t in texts)))


def pdf_stream(pdf: Path) -> list[tuple[int, str]]:
    out = subprocess.run(["pdftotext", "-raw", str(pdf), "-"], capture_output=True, text=True).stdout
    return [(pi, w) for pi, page in enumerate(out.split("\f"), 1) for w in tokens(page)]


def clusters(stream: list[tuple[int, str]], xml_count: collections.Counter) -> tuple[int, list[dict]]:
    pdf_count = collections.Counter(w for _, w in stream)
    deficit = {w: c - xml_count.get(w, 0) for w, c in pdf_count.items() if c > xml_count.get(w, 0)}
    missing: list[int] = []
    for i, (_, w) in enumerate(stream):
        if deficit.get(w, 0) > 0:
            deficit[w] -= 1
            missing.append(i)
    found: list[dict] = []
    i = 0
    while i < len(missing):
        j = i
        while j + 1 < len(missing) and missing[j + 1] - missing[i] < WINDOW:
            j += 1
        words = [stream[k][1] for k in missing[i:j + 1]]
        if len(words) >= MIN_MISSING and len(set(words)) >= MIN_DISTINCT:
            found.append({"page": stream[missing[i]][0], "words": words})
            i = j + 1
        else:
            i += 1
    # a running header/footer: the same missing words on many pages
    by_word_pages: dict[str, set[int]] = collections.defaultdict(set)
    for c in found:
        for w in set(c["words"]):
            by_word_pages[w].add(c["page"])
    kept = []
    for c in found:
        distinct = set(c["words"])
        repeating = sum(1 for w in distinct if len(by_word_pages[w]) >= REPEAT_PAGES)
        if repeating * 2 < len(distinct):
            kept.append(c)
    return len(missing), kept


COPY_SHARE = 0.9     # a stretch whose distinct words are this share present in the XML repeats XML text


def split_generated(found: list[dict], xml_count: collections.Counter) -> tuple[list[dict], list[dict]]:
    """(real, copies): when the source calls a generated-list command, a stretch whose distinct words are (nearly)
    all words the XML prints elsewhere is that list (headings or captions printed again), not text the XML lacks.
    A stretch with words the XML never prints stays a real one, so a lost paragraph is never excused."""
    real, copies = [], []
    for c in found:
        distinct = set(c["words"])
        if distinct and sum(1 for w in distinct if xml_count.get(w, 0) > 0) >= COPY_SHARE * len(distinct):
            copies.append(c)
        else:
            real.append(c)
    return real, copies


def compare(root, pdf: Path, generated: list[str] | None = None) -> dict:
    """{ok, detail, missing, clusters: [{page, words}]}; ok is always True (advisory). `generated`: the
    generated-list commands the source calls (layout.generated_list_calls); with any, stretches that only
    repeat XML words are set aside as `generated_list_copies` (not counted, still listed)."""
    if not pdf.exists() or not shutil.which("pdftotext"):
        return {"ok": True, "detail": "NOT CHECKED: no arXiv PDF in data/input/ or no pdftotext", "missing": 0, "clusters": []}
    xml_count = xml_counter(root)
    n_missing, found = clusters(pdf_stream(pdf), xml_count)
    copies: list[dict] = []
    if generated and found:
        found, copies = split_generated(found, xml_count)
    extra = {"generated_list_copies": copies[:20], "generated_lists": list(generated)} if copies else {}
    if copies and not found:
        printed = ", ".join("\\" + g for g in generated)
        return {"ok": True, "missing": n_missing, "clusters": [], **extra,
                "detail": f"no stretch of the PDF reading order is missing from the XML ({len(copies)} stretch(es) only repeat "
                          f"XML text: the paper prints {printed})"}
    if not found:
        return {"ok": True, "detail": f"no stretch of the PDF reading order is missing from the XML ({n_missing} scattered words, noise)",
                "missing": n_missing, "clusters": []}
    pages = ", ".join(str(c["page"]) for c in found[:12])
    return {"ok": True, "missing": n_missing, "clusters": found, **extra,
            "detail": f"{len(found)} stretch(es) of printed words not found in the XML (pages {pages}); advisory: "
                      "math, figure text and accents also show here"}
