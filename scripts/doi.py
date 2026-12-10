#!/usr/bin/env python3
"""Stage 07_doi: find missing reference DOIs on Crossref (no model).

    python3 -B scripts/doi.py 1706.03762v7

For each reference without a DOI, one Crossref bibliographic query. A match is
kept only when
  - its title is EXACTLY the reference's title after norm()/match_key() (TeX
    math and commands, HTML/MathML tags, accents, Greek letters, unicode math,
    dashes, hyphen vs space, punctuation and case are ignored; nothing else is),
    i.e. crossref.min_score 1.0 in config.json;
  - the years agree within +-1 when both are known; a reference with no year
    matches only a candidate whose authors confirm it (below);
    - when the reference has author surnames and the candidate lists authors, at
    least one surname is the same (a cache from before format 3 recorded no
    candidate authors: those rows are queried again);
    - when require_journal is true (config default), a journal name present on
    both sides must agree after match_key / short-container / token-prefix;
    empty either side, or a preprint venue (arxiv/preprint/corr), skips;
  - its Crossref `type` fits: a book (no article/chapter title, publication
    type book, queried by its `source` title) only matches a book type, and no
    reference matches a component, peer review, `other` or a container
    (journal, issue, series ...).
So a wrong DOI is far less likely than a missed one. Crossref's candidates are
cached in 07_doi/doi.json and re-judged with the current rules on every run
(no new query); entries from an older cache format are asked again. assemble
adds the kept DOIs as <pub-id pub-id-type="doi" assigning-authority="crossref">.
"""

from __future__ import annotations

import argparse
import difflib
import html
import json
import os
import random
import re
import sys
import time
import unicodedata
import urllib.parse
import urllib.error
import urllib.request
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from src.common import SCRIPTS_DIR, rel, read_json, stage_dir, write_json  # noqa: E402
from src.config import CONFIG, workers_for  # noqa: E402
from src.ledger import _lock_file, _locked  # noqa: E402
from src.parallel import ordered_map  # noqa: E402

_CROSSREF_LOCK = _lock_file(SCRIPTS_DIR / "crossref-api")

CFG = CONFIG.get("crossref", {})
CACHE_FORMAT = 3  # 3: candidates store authors + container + container_short; older formats are asked again

# Crossref work types a book reference may match (book reviews are journal-article)
BOOK_TYPES = {"book", "monograph", "edited-book", "reference-book", "book-set"}
# never a citable work for a reference title: parts of a work, reviews, containers
REJECT_TYPES = {"component", "peer-review", "other", "journal", "journal-issue", "journal-volume",
                "book-series", "proceedings-series", "report-series", "grant"}

GREEK = ("alpha beta gamma delta epsilon zeta eta theta iota kappa lambda mu nu xi omicron pi rho "
         "sigma tau upsilon phi chi psi omega").split()
GREEK_TEX = {**{g: g for g in GREEK}, **{g.capitalize(): g for g in GREEK},
             "varepsilon": "epsilon", "vartheta": "theta", "varpi": "pi", "varrho": "rho",
             "varsigma": "sigma", "varphi": "phi", "Varepsilon": "epsilon", "Vartheta": "theta",
             "Varpi": "pi", "Varrho": "rho", "Varsigma": "sigma", "Varphi": "phi", "digamma": "digamma"}
# words a title keeps when written as a TeX command
TEX_WORDS = {"&": "and", "textendash": "", "textemdash": ""}
TAG = re.compile(r"</?[A-Za-z][\w:.-]*(?:\s[^<>]*)?/?>")  # <sup>, <i>, <mml:math ...>, <jats:italic>
TEX_CMD = re.compile(r"\\([A-Za-z]+|.)")


def _tex(match: re.Match) -> str:
    name = match.group(1)
    if name in GREEK_TEX:
        return f" {GREEK_TEX[name]} "
    if name in TEX_WORDS:
        return f" {TEX_WORDS[name]} " if TEX_WORDS[name] else " "
    if len(name) == 1 and name.isalpha() and name.isupper():
        return name  # \R, \C, \N ... blackboard aliases: the letter is the content ($\R^3$ = R^3 = R<sup>3</sup>)
    if name in ("\\", " ", ",", ";", ":", "!", "/"):
        return " "  # TeX spaces and line breaks
    if len(name) == 1 and not name.isalpha():
        return ""  # accents \" \' \` \^ \~ and \-: Schr\"{o}dinger = Schrödinger
    return " "  # \mathcal, \Bbb, \rightarrow, \emph ...: the command itself carries no title text


def _greek(ch: str) -> str:
    if not ("\u0370" <= ch <= "\u03ff" or "\u1f00" <= ch <= "\u1fff"):
        return ch
    name = unicodedata.name(ch, "")
    word = next((w.lower() for w in reversed(name.split()) if w.lower() in GREEK), None)
    return f" {word} " if word else " "


def norm(s: str) -> str:
    """Title words for comparison: lower case, letters and digits only, formatting removed."""
    s = html.unescape(s or "")
    s = TAG.sub("", s)  # Crossref HTML/MathML: Role of<i>W</i>condensation, R<sup>3</sup>
    s = TEX_CMD.sub(_tex, s)  # $\Bbb R$, \mathcal A, \R^3, {\Delta}, \C^2\rightarrow\C^3
    s = s.replace("&", " and ").replace("{", "").replace("}", "")  # TeX groups: Schr{o}dinger, {\Delta}
    s = unicodedata.normalize("NFKD", s)  # ℝ -> R, ³ -> 3, 𝒜 -> A, é -> e + accent
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = "".join(_greek(c) for c in s)  # δ, Δ -> delta (as \delta, \Delta)
    return re.sub(r"[\W_]+", " ", s.casefold()).strip()  # dashes, −, →, hyphens, punctuation, trailing period


def match_key(s: str) -> str:
    """norm() without spaces: hyphen, space and nothing are the same (U-net, U net; String-like, Stringlike)."""
    return norm(s).replace(" ", "")


PREPRINT_VENUE_TOKENS = frozenset({"arxiv", "preprint", "corr"})
_REQUIRE_JOURNAL_CLI: bool | None = None


def journal_required() -> bool:
    """config crossref.require_journal (default true), LATEX_JATS_REQUIRE_JOURNAL, then CLI flags."""
    env = os.environ.get("LATEX_JATS_REQUIRE_JOURNAL")
    if env is not None and env.strip() != "":
        return env.strip().lower() not in {"0", "false", "no", "off"}
    if _REQUIRE_JOURNAL_CLI is not None:
        return _REQUIRE_JOURNAL_CLI
    return bool(CFG.get("require_journal", True))


def is_preprint_venue(name: str) -> bool:
    """True when the reference venue is only preprint tokens (arxiv / preprint / corr)."""
    toks = [t for t in norm(name).split() if t]
    return bool(toks) and all(t in PREPRINT_VENUE_TOKENS for t in toks)


def token_prefix_match(a: str, b: str) -> bool:
    """Every token of the shorter name is a prefix of an unused token of the longer.

    Phys. Rev. Lett. vs Physical Review Letters. A single token is not enough
    (Nature must not match Nature Communications).
    """
    ta = [t for t in norm(a).split() if t]
    tb = [t for t in norm(b).split() if t]
    if not ta or not tb:
        return False
    short, long_ = (ta, tb) if len(ta) <= len(tb) else (tb, ta)
    if len(short) < 2:
        return False
    used = [False] * len(long_)
    for s in short:
        hit = next((i for i, L in enumerate(long_) if not used[i] and L.startswith(s)), None)
        if hit is None:
            return False
        used[hit] = True
    return True


def journals_agree(ref_journal: str, container: str, container_short: str = "") -> tuple[bool, str]:
    """Whether a present journal name on both sides agrees. Empty either side skips (ok).

    Returns (ok, reason). ok True: match or skip. ok False: reject.
    """
    if is_preprint_venue(ref_journal):
        ref_journal = ""
    if not (ref_journal or "").strip() or not (container or "").strip():
        return True, "skip_empty"
    if match_key(ref_journal) == match_key(container):
        return True, "match_key"
    if container_short and match_key(ref_journal) == match_key(container_short):
        return True, "short_container"
    if token_prefix_match(ref_journal, container) or (
            container_short and token_prefix_match(ref_journal, container_short)):
        return True, "token_prefix"
    return False, "journal_mismatch"


def ref_fields(ref: dict) -> tuple[str, str, bool, bool]:
    """(title to look up, year, already has a DOI, is a book looked up by its `source` title).

    Same rule for structured (.bib) and model-tagged references: the article or
    chapter title; with neither, the `source` of a book (a journal name is never a title)."""
    e = ref.get("element") or {}
    if e:
        get = lambda f: str(e.get(f) or "")  # noqa: E731
        ptype, has = e.get("publication_type") or ref.get("publication_type") or "", bool(e.get("doi"))
    else:
        segs = ref.get("segments") or []
        get = lambda f: next((s["text"] for s in segs if s.get("field") == f), "")  # noqa: E731
        ptype = ref.get("publication_type") or ""
        has = any(s.get("field") == "pub-id-doi" for s in segs) or "doi.org/" in ref.get("text", "")
    title = get("article-title") or get("chapter-title")
    book = not title and ptype == "book" and bool(get("source"))
    return (get("source") if book else title), get("year"), has, book


def ref_journal(ref: dict) -> str:
    """The reference's container name (`source`: journal, proceedings, book series)."""
    e = ref.get("element") or {}
    if e:
        return str(e.get("source") or "")
    segs = ref.get("segments") or []
    return next((s["text"] for s in segs if s.get("field") == "source" and s.get("text", "").strip()), "")


def ref_surnames(ref: dict) -> list[str]:
    """The reference's author (else editor) surnames and group authors, for the author rule."""
    e = ref.get("element") or {}
    if e:
        people = e.get("authors") or e.get("editors") or []
        return [p.get("surname") or p.get("collab") or "" for p in people if p.get("surname") or p.get("collab")]
    segs = ref.get("segments") or []
    return [s["text"] for s in segs if s.get("field") in ("surname", "collab") and s.get("text", "").strip()]


def authors_agree(surnames: list[str], authors: list[str]) -> bool:
    """One reference surname is one candidate author's family name (match_key: case, accents and
    hyphens ignored; a particle or a double name may be printed on one side only: "van der Waals")."""
    want = [k for k in (match_key(x) for x in surnames) if len(k) >= 2]
    got = [k for k in (match_key(x) for x in authors) if len(k) >= 2]
    return any(w == g or (min(len(w), len(g)) >= 4 and (w.endswith(g) or g.endswith(w) or w in g or g in w))
               for w in want for g in got)


# Crossref answers that are worth asking again in the same run: rate limit and transient server errors
RETRY_HTTP = {429, 500, 502, 503, 504}


def retry_after_seconds(error: urllib.error.HTTPError) -> float | None:
    """Seconds asked for by a Retry-After header (delta-seconds or an HTTP date), or None."""
    value = (error.headers or {}).get("Retry-After") if getattr(error, "headers", None) is not None else None
    if not value:
        return None
    value = str(value).strip()
    if value.isdigit():
        return float(value)
    try:
        from email.utils import parsedate_to_datetime  # noqa: PLC0415
        from datetime import datetime, timezone  # noqa: PLC0415
        when = parsedate_to_datetime(value)
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return max(0.0, (when - datetime.now(timezone.utc)).total_seconds())
    except (TypeError, ValueError, IndexError):
        return None


def transient(error: Exception) -> bool:
    """A failure a later identical request may not have: 429/5xx, a timeout, a dropped connection.
    A 4xx other than 429, or a broken answer, is not retried."""
    if isinstance(error, urllib.error.HTTPError):
        return error.code in RETRY_HTTP
    if isinstance(error, urllib.error.URLError):
        return True  # DNS hiccup, refused/reset connection, or a timeout wrapped by urllib
    return isinstance(error, (TimeoutError, ConnectionError))


def backoff_seconds(attempt: int, error: Exception) -> float:
    """Wait before attempt `attempt + 1`: Retry-After when Crossref sends it, else exponential
    base * 2**attempt with jitter; both capped by crossref.max_wait_seconds (default 60)."""
    cap = float(CFG.get("max_wait_seconds", 60))
    if isinstance(error, urllib.error.HTTPError):
        asked = retry_after_seconds(error)
        if asked is not None:
            return min(cap, asked)
    base = float(CFG.get("backoff_seconds", 2))
    return min(cap, base * (2 ** attempt) + random.uniform(0, 1))


def query(text: str) -> list[dict]:
    q = {"query.bibliographic": text[:500], "rows": str(CFG.get("rows", 5)),
         "select": "DOI,title,issued,type,score,author,container-title,short-container-title"}
    if CFG.get("mailto"):
        q["mailto"] = CFG["mailto"]
    req = urllib.request.Request("https://api.crossref.org/works?" + urllib.parse.urlencode(q),
                                 headers={"User-Agent": "latex-jats/1.0 (doi stage" + (f"; mailto:{CFG['mailto']})" if CFG.get("mailto") else ")")})
    attempts = max(1, int(CFG.get("max_attempts", 6)))
    for attempt in range(attempts):
        try:
            with _locked(_CROSSREF_LOCK):
                with urllib.request.urlopen(req, timeout=CFG.get("timeout_seconds", 20)) as r:
                    return json.loads(r.read().decode("utf-8"))["message"]["items"]
        except Exception as error:  # noqa: BLE001  (classified by transient(); anything else is raised at once)
            if not transient(error) or attempt == attempts - 1:
                error.crossref_attempts = attempt + 1  # recorded with the error in doi.json
                raise
            time.sleep(backoff_seconds(attempt, error))
    return []


def candidates(items: list[dict]) -> list[dict]:
    """The part of Crossref's answer the rules need (kept in the cache)."""
    out = []
    for it in items:
        parts = (it.get("issued") or {}).get("date-parts") or [[None]]
        out.append({"doi": it.get("DOI"), "title": " ".join(it.get("title") or []),
                    "year": str((parts[0] or [None])[0] or ""), "type": it.get("type") or "",
                    "authors": [a.get("family") or a.get("name") or "" for a in it.get("author") or []],
                    "container": " ".join(it.get("container-title") or []),
                    "container_short": " ".join(it.get("short-container-title") or [])})
    return out


def type_ok(ctype: str, book: bool) -> bool:
    if ctype in REJECT_TYPES:
        return False
    return ctype in BOOK_TYPES if book else True


def pick(items: list[dict], title: str, year: str, book: bool = False,
         surnames: list[str] | None = None, journal: str | None = None) -> dict | None:
    """First candidate whose title is the reference title (exact after match_key), year +-1, type fits,
    and authors agree (review 2026-12-02 design gap: title, year and type only matched any work of
    that title). With no reference year the authors must confirm the match.
    When crossref.require_journal is true, a present journal name on both sides must match;
    an empty side is skipped (not a reject).

    `items` are raw Crossref items or cached candidates()."""
    cands = candidates(items) if any("DOI" in it for it in items) else items
    want = match_key(title)
    min_score = float(CFG.get("min_score", 1.0))
    for c in cands:
        got = match_key(c["title"])
        if not want or not got or not c.get("doi"):
            continue
        sim = 1.0 if got == want else difflib.SequenceMatcher(None, want, got).ratio()
        if sim < min_score or (min_score >= 1.0 and got != want):
            continue
        y = c.get("year") or ""
        if year and y and re.match(r"\d{4}", year) and abs(int(year[:4]) - int(y)) > 1:
            continue
        if not type_ok(c.get("type") or "", book):
            continue
        authors = c.get("authors")  # None: cached before candidate authors were recorded
        if surnames and authors and not authors_agree(surnames, authors):
            continue
        if not re.match(r"\d{4}", year or "") and not (surnames and authors and authors_agree(surnames, authors)):
            continue  # no year to check: only an author match confirms the title
        if journal_required():
            ok, reason = journals_agree(journal or "", c.get("container") or "", c.get("container_short") or "")
            if not ok:
                c["rejected_reason"] = reason
                print(f"  doi: reject {c.get('doi')} ({reason}): ref journal {journal!r} vs "
                      f"{c.get('container')!r}", file=sys.stderr)
                continue
        return {"doi": c["doi"], "title": c["title"], "year": y, "type": c.get("type") or "", "similarity": round(sim, 3)}
    return None


def judge(entry: dict, year: str, book: bool, surnames: list[str] | None = None,
          journal: str = "") -> dict:
    """Re-apply the current rules to a cached entry's candidates."""
    hit = pick(entry.get("candidates") or [], entry["query_title"], year, book, surnames, journal)
    keep = {k: entry[k] for k in ("format", "query_title", "query_text", "book", "candidates") if k in entry}
    return {**keep, **(hit or {"doi": None})}


def _cache_fresh(old: dict, title: str, text: str) -> bool:
    """Format-3 row with authors recorded on every candidate; else re-query."""
    if old.get("format") != CACHE_FORMAT or old.get("error"):
        return False
    if old.get("query_title") != title or old.get("query_text") != text:
        return False
    return all("authors" in c for c in (old.get("candidates") or []))


def main() -> int:
    global _REQUIRE_JOURNAL_CLI
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    g = parser.add_mutually_exclusive_group()
    g.add_argument("--require-journal", action="store_true",
                   help="require a normalized journal match when both sides name one (default: config)")
    g.add_argument("--no-require-journal", action="store_true",
                   help="do not reject on journal mismatch")
    args = parser.parse_args()
    _REQUIRE_JOURNAL_CLI = True if args.require_journal else (False if args.no_require_journal else None)
    out = stage_dir(args.paper_id, "doi")
    cache_path = out / "doi.json"
    cache = read_json(cache_path) if cache_path.exists() else {}
    # "_disabled" (written while crossref.enabled was false) is a flag, not an entry
    cache = {k: v for k, v in cache.items() if isinstance(v, dict)}
    refs = read_json(stage_dir(args.paper_id, "references", create=False) / "references.json")["refs"]
    if not CFG.get("enabled", True):
        write_json(cache_path, {**cache, "_disabled": True})
        print("SKIPPED: crossref.enabled is false")
        return 0
    asked = found = errors = 0
    new_cache, todo = {}, []
    for ref in refs:
        title, year, has, book = ref_fields(ref)
        key = ref["id"]
        if has or len(norm(title).split()) < 3:
            continue  # only references looked up this run stay in the cache (assemble adds every cached DOI)
        text = ref.get("text") or title
        old = cache.get(key) or {}
        if old.get("query_title") != title:
            old = next((v for v in cache.values() if v.get("query_title") == title and not v.get("error")), {})
        if _cache_fresh(old, title, text):
            new_cache[key] = judge(old, year, book, ref_surnames(ref), ref_journal(ref))
            found += bool(new_cache[key].get("doi"))
            continue
        todo.append((key, text, title, year, book, ref_surnames(ref), ref_journal(ref)))

    def one(job):
        key, text, title, year, book, surnames, journal = job
        base = {"format": CACHE_FORMAT, "query_title": title, "query_text": text, "book": book}
        try:
            cands = candidates(query(text))
            return judge({**base, "candidates": cands}, year, book, surnames, journal)
        except Exception as error:  # noqa: BLE001  (network: the paper still builds without DOIs)
            tries = getattr(error, "crossref_attempts", 1)
            return {**base, "doi": None, "error": f"{type(error).__name__}: {error}"
                    + (f" (after {tries} attempts)" if tries > 1 else "")}

    # a small pool (config.json concurrency.stages.doi, polite pool via crossref.mailto); results in reference order
    for (key, *_), entry in zip(todo, ordered_map(one, todo, workers=workers_for("doi", 6))):
        new_cache[key] = entry
        asked += 1
        found += bool(entry.get("doi"))
        errors += bool(entry.get("error"))
    order = {r["id"]: i for i, r in enumerate(refs)}
    write_json(cache_path, dict(sorted(new_cache.items(), key=lambda kv: order[kv[0]])))
    failed = [(k, v["error"]) for k, v in new_cache.items() if v.get("error")]
    for key, err in failed:
        print(f"warning: Crossref lookup for {key} failed after retries: {err} "
              "(no DOI added; asked again on the next run)", file=sys.stderr)
    print(f"OK: {found} DOI(s) matched for {len(refs)} references ({asked} Crossref queries, {errors} errors) -> {rel(out)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
