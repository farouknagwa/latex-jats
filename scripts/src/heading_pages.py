"""PDF heading recall: the model lists headings printed on page images; code verifies.

Called from fidelity.py. Default: every page, 8 per call. Option --unsure-pages-only
sends only the pages code is unsure about.
"""

from __future__ import annotations

import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, Callable, Literal

from pydantic import BaseModel, Field

from src.config import thinking_for
from src.common import DEFAULT_MODEL, INPUT_DIR, stage_dir, write_json

PAGES_PER_CALL = 8
UNSURE_PAGE_LIMIT = 24
COST_PER_PAGE_LO = 0.004
COST_PER_PAGE_HI = 0.005
RENDER_SCALE = 2048
_RENDER_CACHE: dict[tuple, bytes] = {}

CAND_RE = re.compile(
    r"^\s*(\d{1,2}(?:\.\d{1,2}){0,3})\.?\s+([A-Z].*)$"
)
LEADING_LABEL_RE = re.compile(
    r"^(?:appendix|section|§)\s+", re.I
)


class PageHeading(BaseModel):
    kind: Literal["section", "abstract", "appendix-group", "run-in", "keywords"]
    label: str = ""
    title: str = ""


class UnsureLine(BaseModel):
    line: str
    is_heading: bool
    reason: str = ""


class PageEntry(BaseModel):
    page: int
    headings: list[PageHeading] = Field(default_factory=list)
    lines: list[UnsureLine] = Field(default_factory=list)


class HeadingPagesReply(BaseModel):
    pages: list[PageEntry]


def pdf_pages_text(pdf: Path) -> list[str]:
    """pdftotext -layout pages; the empty piece after the last form feed is not a page."""
    run = subprocess.run(
        ["pdftotext", "-layout", str(pdf), "-"],
        capture_output=True, text=True, check=False,
    )
    parts = (run.stdout or "").split("\f")
    if parts and parts[-1] == "":
        parts = parts[:-1]
    return parts


def letters_digits(text: str) -> str:
    return "".join(c for c in (text or "").casefold() if c.isalnum())


def word_set(text: str) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").casefold()) if len(w) >= 3}


def strip_texmath_wrapper(text: str) -> str:
    return re.sub(
        r"\\documentclass(?:\[[^\]]*\])?\{minimal\}.*?\\begin\{document\}|\\end\{document\}",
        " ",
        text or "",
        flags=re.S,
    )


def strip_dollar_math(text: str) -> str:
    """Drop leftover $...$ / $$...$$ after tex-math wrappers are stripped."""
    t = text or ""
    t = re.sub(r"\$\$[^$]*\$\$", " ", t)
    t = re.sub(r"\$[^$]*\$", " ", t)
    return t


def drop_tex_controls(text: str) -> str:
    return re.sub(r"\\[A-Za-z]+", " ", text or "")


def ascii_letters_digits(text: str) -> str:
    """letters_digits with every non-ASCII character dropped as well."""
    return "".join(c for c in letters_digits(text) if c.isascii())


def titles_agree(a: str, b: str) -> bool:
    """Equal under letters_digits, or equal after also dropping every non-ASCII
    character, provided that ASCII remainder is non-empty on both sides (a math
    symbol in the PDF text layer, such as U+2206, against a letter in the XML,
    such as U+0394, must not decide the comparison)."""
    if letters_digits(a) == letters_digits(b):
        return True
    ra, rb = ascii_letters_digits(a), ascii_letters_digits(b)
    return bool(ra) and bool(rb) and ra == rb


def title_match(a: str, b: str) -> bool:
    return bool(letters_digits(a)) and titles_agree(a, b)


def parse_numeric_label(lab: str) -> tuple[int, ...] | None:
    s = (lab or "").rstrip(".")
    parts = s.split(".")
    if not parts or not all(p.isdigit() and 1 <= len(p) <= 2 for p in parts):
        return None
    if len(parts) > 4:
        return None
    nums = tuple(int(p) for p in parts)
    if nums[0] < 1:
        return None
    return nums


def candidate_lines(page_text: str) -> list[tuple[str, str, str]]:
    """(label, rest, full line) for numeric dotted labels on the page."""
    out = []
    for line in (page_text or "").splitlines():
        s = line.rstrip()
        if s.endswith("."):
            continue
        m = CAND_RE.match(s)
        if not m:
            continue
        lab, rest = m.group(1), m.group(2)
        if parse_numeric_label(lab) is None:
            continue
        token = rest.lstrip()
        if not token or not token[0].isupper():
            continue
        out.append((lab, rest, s.strip()))
    return out


def lis_keep(cands: list[tuple[tuple[int, ...], Any]]) -> list[Any]:
    """Longest increasing subsequence of label tuples; keep the associated payloads."""
    if not cands:
        return []
    n = len(cands)
    lengths = [1] * n
    prev = [-1] * n
    for i in range(n):
        for j in range(i):
            if cands[j][0] < cands[i][0] and lengths[j] + 1 > lengths[i]:
                lengths[i] = lengths[j] + 1
                prev[i] = j
    k = max(range(n), key=lambda i: lengths[i])
    seq = []
    while k >= 0:
        seq.append(cands[k][1])
        k = prev[k]
    seq.reverse()
    return seq


def kept_candidates(pages: list[str]) -> list[dict]:
    """LIS of numeric labels in reading order. Each item: page (1-based), label, line."""
    tagged: list[tuple[tuple[int, ...], dict]] = []
    for i, text in enumerate(pages, 1):
        for lab, _rest, line in candidate_lines(text):
            key = parse_numeric_label(lab)
            if key is None:
                continue
            tagged.append((key, {"page": i, "label": lab, "line": line}))
    return lis_keep(tagged)


def norm_label(lab: str) -> str:
    s = (lab or "").strip()
    s = LEADING_LABEL_RE.sub("", s)
    s = re.sub(r"\s+", "", s).rstrip(".")
    return s.casefold()


def xml_heading_nodes(root) -> list[dict]:
    """<sec>, <app>, <ack>, <ref-list> with label and title text."""
    if root is None:
        return []
    rows = []
    ns = {"m": "http://www.w3.org/1998/Math/MathML"}
    for tag in ("sec", "app", "ack", "ref-list"):
        for el in root.xpath(f"//*[local-name()='{tag}']"):
            lab_el = el.find("label")
            title_el = el.find("title")
            lab = "".join(lab_el.itertext()) if lab_el is not None else ""
            title = ""
            if title_el is not None:
                title = "".join(title_el.itertext()).replace("\n", " ")
            title = drop_tex_controls(strip_dollar_math(strip_texmath_wrapper(title)))
            rows.append({"el": el, "tag": tag, "label": lab, "title": title,
                         "child_title": _first_child_title(el)})
    return rows


def _first_child_title(el) -> str:
    for ch in list(el):
        if ch.tag in ("sec", "app") or (isinstance(ch.tag, str) and ch.tag.split("}")[-1] in ("sec", "app")):
            t = ch.find("title")
            if t is not None:
                return drop_tex_controls(strip_texmath_wrapper("".join(t.itertext())))
    return ""


def xml_flags(root) -> dict:
    if root is None:
        return {"abstract": False, "app": False, "kwd": False}
    return {
        "abstract": bool(root.xpath("//*[local-name()='abstract']")),
        "app": bool(root.xpath("//*[local-name()='app-group'] | //*[local-name()='app']")),
        "kwd": bool(root.xpath("//*[local-name()='kwd-group']")),
    }


def locate_xml_heading_page(pages: list[str], label: str, title: str, start_page: int) -> int | None:
    """First page from start_page (1-based) whose line starts with the label (or after 3+ spaces)."""
    want = letters_digits(label)
    first_word = ""
    for w in re.findall(r"[A-Za-z0-9]+", title or ""):
        if w.isalpha() or w[0].isalpha():
            first_word = letters_digits(w)
            if first_word:
                break
    if not first_word:
        return None
    lab_pat = re.compile(
        r"(?:^|\s{3,})" + re.escape(label.rstrip(".")) + r"\.?(?:\s+|$)",
        re.I,
    )
    for i in range(start_page - 1, len(pages)):
        for line in pages[i].splitlines():
            if not lab_pat.search(line):
                continue
            rest = letters_digits(line)
            # drop the label from the start of rest if present
            rest_wo = rest
            if rest.startswith(want):
                rest_wo = rest[len(want):]
            if rest_wo.startswith(first_word) or first_word in rest_wo[: max(len(first_word) + 20, 40)]:
                return i + 1
    return None


def outline_word_set(title: str) -> tuple[set[str], str]:
    t = title or ""
    t = re.sub(r"^(?:\d{1,2}(?:\.\d{1,2}){0,3}|[IVXLCDM]+|appendix\s+[A-Z]\w*)\.?\s+", "", t, flags=re.I)
    return word_set(t), t


def unsure_pages(pages: list[str], root, pdf: Path | None, *, outline=None) -> tuple[list[int], dict]:
    """Trigger pages for --unsure-pages-only. Returns (sorted unique pages, info)."""
    kept = kept_candidates(pages)
    kept_labs = {norm_label(k["label"]) for k in kept}
    xml = xml_heading_nodes(root)
    info: dict[str, Any] = {"candidates": kept, "triggers": [], "not_located": [], "outline_unmatched": []}
    pages_set: set[int] = set()
    reasons: dict[int, list[str]] = {}

    def add(p: int, reason: str):
        pages_set.add(p)
        reasons.setdefault(p, []).append(reason)

    xml_labs = [norm_label(x["label"]) for x in xml if x["label"]]
    for k in kept:
        if norm_label(k["label"]) not in xml_labs:
            add(k["page"], f"(a) a numbered line that code did not match: {k['line'][:80]}")
            info["triggers"].append({"type": "a", "page": k["page"], "label": k["label"]})

    prev_page = 1
    for x in xml:
        lab = x["label"]
        nlab = norm_label(lab)
        if not nlab or not re.fullmatch(r"[\d.]+", nlab):
            continue
        if nlab in kept_labs:
            for k in kept:
                if norm_label(k["label"]) == nlab:
                    prev_page = k["page"]
                    break
            continue
        loc = locate_xml_heading_page(pages, lab, x["title"], prev_page)
        if loc is None:
            info["not_located"].append({"label": lab, "title": x["title"]})
            continue
        add(loc, f"(b) check whether the heading '{x['title']}' is printed on this page")
        info["triggers"].append({"type": "b", "page": loc, "label": lab, "title": x["title"]})
        prev_page = loc

    if outline is None and pdf is not None:
        from src import pdf_outline  # noqa: PLC0415
        outline = pdf_outline.read_outline_pages(pdf) or []
    xml_word_sets = [word_set(x["title"]) for x in xml]
    xml_exact = [letters_digits(x["title"]) for x in xml]
    for lv, title, page in outline or []:
        ws, stripped = outline_word_set(title)
        if not ws:
            exact = letters_digits(title)
            if exact and exact in xml_exact:
                continue
            if page:
                add(int(page), f"(c) the PDF outline entry '{title}' points to this page")
                info["outline_unmatched"].append(title)
                info["triggers"].append({"type": "c", "page": int(page), "title": title})
            continue
        if any(ws <= xw for xw in xml_word_sets if xw):
            continue
        p = int(page) if page else None
        if not p:
            needle = letters_digits(title)
            for i, t in enumerate(pages, 1):
                if needle and needle in letters_digits(t):
                    p = i
                    break
            if not p:
                info["not_located"].append({"outline": title})
                continue
        add(p, f"(c) the PDF outline entry '{title}' points to this page")
        info["outline_unmatched"].append(title)
        info["triggers"].append({"type": "c", "page": p, "title": title})

    info["reasons"] = reasons
    return sorted(pages_set), info


def render_page_png(pdf: Path, page: int, scale: int = RENDER_SCALE) -> bytes:
    st = pdf.stat()
    key = (str(pdf.resolve()), st.st_size, st.st_mtime_ns, page, scale)
    if key in _RENDER_CACHE:
        return _RENDER_CACHE[key]
    tmp = tempfile.mkdtemp(prefix="heading_pages_")
    try:
        out = Path(tmp) / "p"
        subprocess.run(
            ["pdftoppm", "-png", "-scale-to", str(scale), "-f", str(page), "-l", str(page),
             "-singlefile", str(pdf), str(out)],
            check=True, capture_output=True,
        )
        data = Path(str(out) + ".png").read_bytes()
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    _RENDER_CACHE[key] = data
    return data


def chunk_pages(nums: list[int], size: int = PAGES_PER_CALL) -> list[list[int]]:
    return [nums[i:i + size] for i in range(0, len(nums), size)]


def expected_cost(n_pages: int) -> tuple[int, float, float]:
    n_calls = (n_pages + PAGES_PER_CALL - 1) // PAGES_PER_CALL if n_pages else 0
    return n_calls, n_pages * COST_PER_PAGE_LO, n_pages * COST_PER_PAGE_HI


def build_payload(pages: list[str], page_nums: list[int], n_total: int,
                  reasons: dict[int, list[str]] | None = None) -> str:
    blocks = []
    for k, n in enumerate(page_nums, 1):
        text = pages[n - 1] if 0 < n <= len(pages) else ""
        lines = [f"PAGE {n} OF {n_total} (image {k})", text]
        if reasons and n in reasons:
            lines.append("LINES CODE IS UNSURE ABOUT:")
            for r in reasons[n]:
                lines.append(f"- {r}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def words_in_order(title: str, text: str) -> bool:
    words = re.findall(r"[a-z0-9]{1,}", letters_digits(title) and title.casefold() or "")
    words = [w for w in re.findall(r"[a-z0-9]+", (title or "").casefold()) if w]
    hay = letters_digits(text)
    pos = 0
    for w in words:
        i = hay.find(w, pos)
        if i < 0:
            return False
        pos = i + len(w)
    return True if words else not letters_digits(title)


def make_page_check(page_nums: list[int], pages: list[str], reasons: dict[int, list[str]] | None):
    want = list(page_nums)
    unsure = {n: list(reasons.get(n) or []) for n in want} if reasons else {n: [] for n in want}

    def check(reply: HeadingPagesReply) -> list[str]:
        problems = []
        got = [p.page for p in reply.pages]
        if got != want:
            problems.append(f"pages answered {got} but requested {want}")
        by = {p.page: p for p in reply.pages}
        for n in want:
            p = by.get(n)
            if p is None:
                problems.append(f"page {n} not answered")
                continue
            text = pages[n - 1] if 0 < n <= len(pages) else ""
            compact = re.sub(r"\s+", "", text)
            listed = unsure.get(n) or []
            if listed:
                answered = [ln.line for ln in p.lines]
                if sorted(answered) != sorted(listed) and len(answered) != len(listed):
                    problems.append(f"page {n}: unsure line not answered")
                seen_lines = set(answered)
                for ln in listed:
                    if ln not in seen_lines and not any(ln in a or a in ln for a in answered):
                        problems.append(f"page {n}: unsure line {ln[:60]!r} not answered")
                for ln in p.lines:
                    if ln.is_heading:
                        titles = [h.title for h in p.headings]
                        if not any(title_match(ln.line, t) or letters_digits(ln.line) in letters_digits(t)
                                   or letters_digits(t) in letters_digits(ln.line) for t in titles):
                            problems.append(f"page {n}: line marked is_heading is not in headings")
            for h in p.headings:
                if h.label and re.sub(r"\s+", "", h.label) not in compact:
                    problems.append(f"page {n}: label {h.label!r} not found in page text")
                rest = text
                if h.label:
                    rest = text  # in-order after label is allowed to be interleaved
                if h.title and not words_in_order(h.title, rest):
                    problems.append(f"page {n}: title {h.title!r} not found in page text")
        return problems

    return check


def unique_label_node(listed: PageHeading, xml: list[dict]) -> dict | None:
    """The one XML heading with this normalised label, or None if missing or not unique."""
    nl = norm_label(listed.label)
    if not nl:
        return None
    same = [y for y in xml if norm_label(y["label"]) == nl]
    if len(same) != 1:
        return None
    return same[0]


def match_listed_to_xml(listed: PageHeading, xml: list[dict]) -> list[dict]:
    hits = []
    for x in xml:
        combos_l = [listed.title, ((listed.label or "") + " " + listed.title).strip()]
        combos_x = [x["title"], ((x["label"] or "") + " " + x["title"]).strip()]
        if any(title_match(a, b) for a in combos_l for b in combos_x if a and b):
            hits.append(x)
            continue
        nl, nx = norm_label(listed.label), norm_label(x["label"])
        if nl and nx and nl == nx:
            same = [y for y in xml if norm_label(y["label"]) == nl]
            # Unique label is a hit only when the normalised titles also agree.
            # A unique label with a different title is a hard "title differs" in
            # compare_with_xml, not a silent match.
            if len(same) == 1 and titles_agree(listed.title, x["title"]):
                hits.append(x)
                continue
        joined = (x["title"] + " " + (x.get("child_title") or "")).strip()
        if listed.title and title_match(listed.title, joined):
            hits.append(x)
            if x.get("child_title"):
                for y in xml:
                    if y["title"] == x.get("child_title"):
                        hits.append(y)
    return hits


def compare_with_xml(replies: list[HeadingPagesReply], root, *,
                     unsure_only: bool = False, b_headings: list[dict] | None = None) -> dict:
    xml = xml_heading_nodes(root)
    flags = xml_flags(root)
    hard: list[str] = []
    info: list[str] = []
    listed_all: list[tuple[int, PageHeading]] = []
    for reply in replies:
        for p in reply.pages:
            for h in p.headings:
                listed_all.append((p.page, h))

    matched_xml: set[int] = set()
    saw_abstract = saw_appgroup = saw_kwd = False
    for page, h in listed_all:
        if h.kind == "abstract":
            saw_abstract = True
            if not flags["abstract"]:
                hard.append(f"abstract printed on page {page}, missing from the XML")
            continue
        if h.kind == "appendix-group":
            saw_appgroup = True
            if not flags["app"]:
                hard.append(f"appendix-group printed on page {page}, missing from the XML")
            continue
        if h.kind == "keywords":
            saw_kwd = True
            if not flags["kwd"]:
                hard.append(f"keyword block printed on page {page}, no <kwd-group> in the XML")
            continue
        x_lab = unique_label_node(h, xml)
        if x_lab is not None and not titles_agree(h.title, x_lab["title"]):
            hard.append(
                f"title differs on page {page}, label {h.label}: "
                f"PDF {h.title!r} vs XML {x_lab['title']!r}"
            )
            matched_xml.add(id(x_lab["el"]))
            continue
        hits = match_listed_to_xml(h, xml)
        if hits:
            for x in hits:
                matched_xml.add(id(x["el"]))
            continue
        if h.kind == "run-in":
            info.append(f"run-in on page {page}: {h.label} {h.title}".strip())
            continue
        hard.append(f"printed on page {page}, missing from the XML: {h.label} {h.title}".strip())

    if flags["abstract"] and not saw_abstract:
        info.append("XML has <abstract> and no page lists abstract")
    if flags["app"] and not saw_appgroup:
        info.append("XML has <app-group>/<app> and no page lists appendix-group")
    if flags["kwd"] and not saw_kwd:
        info.append("XML has <kwd-group> and no page lists keywords")
    for x in xml:
        if id(x["el"]) not in matched_xml:
            info.append(f"XML heading listed on no page: {x['label']} {x['title']}".strip())

    if unsure_only and b_headings:
        for b in b_headings:
            found = False
            for page, h in listed_all:
                if page == b.get("page") and (title_match(h.title, b.get("title") or "") or
                                              norm_label(h.label) == norm_label(b.get("label") or "")):
                    found = True
                    break
            if not found:
                hard.append(f"(b) heading {b.get('title')!r} not listed on its page")

    ok = not hard
    detail_parts = []
    if hard:
        detail_parts.append("; ".join(hard[:8]))
    if info:
        detail_parts.append("info: " + "; ".join(info[:8]))
    if not hard and not info:
        detail_parts.append(f"{len(listed_all)} listed headings compared with the XML")
    return {"ok": ok, "hard": hard, "info": info, "detail": " | ".join(detail_parts)}


def failed_message(problems: list[str]) -> str:
    text = " ".join(problems)
    if "not answered" in text or "pages answered" in text:
        return ("page N: the model's reply is incomplete (page or unsure line "
                f"{problems[0]!r} not answered)" if problems else
                "page N: the model's reply is incomplete (page or unsure line not answered)")
    return ("page N: the model's reply could not be verified against the page text "
            f"(label/title not found); this is a copying failure, not a heading finding"
            + (f": {problems[0]}" if problems else ""))


def run_recall(pid: str, root, pdf: Path, *, unsure_only: bool = False,
               model: str | None = None, thinking: str | None = None,
               write_marker: bool = True, xml_path: Path | None = None) -> dict:
    """Run pdf_heading_recall. Returns a fidelity check dict. Raises BudgetStop / ModelFailed."""
    from src import llm  # noqa: PLC0415

    model = model or DEFAULT_MODEL
    thinking = thinking or thinking_for("heading_pages")
    if not pdf.exists() or not shutil.which("pdftotext") or not shutil.which("pdftoppm"):
        return {"check": "pdf_heading_recall", "ok": True,
                "detail": "not compared: no arXiv PDF in data/input/ or no pdftotext/pdftoppm",
                "data": {"level": "info"}}
    pages = pdf_pages_text(pdf)
    n_total = len(pages)
    reasons: dict[int, list[str]] | None = None
    extra_info: list[str] = []
    if unsure_only:
        from src import pdf_outline  # noqa: PLC0415
        outline = pdf_outline.read_outline_pages(pdf) or []
        nums, meta = unsure_pages(pages, root, pdf, outline=outline)
        reasons = meta.get("reasons") or {}
        extra_info.extend(
            f"not located in the PDF text: {x}" for x in meta.get("not_located") or []
        )
        if not nums:
            if not meta.get("candidates") and not outline:
                return {"check": "pdf_heading_recall", "ok": True,
                        "detail": "not compared: 0 candidates and no outline",
                        "data": {"level": "info"}}
            return {"check": "pdf_heading_recall", "ok": True,
                    "detail": "0 unsure pages; candidates or outline compared, no call",
                    "data": {"level": "info", "unsure_pages": 0, "candidates": len(meta.get("candidates") or [])}}
        if len(nums) > UNSURE_PAGE_LIMIT:
            return {"check": "pdf_heading_recall", "ok": False,
                    "detail": f"candidate rule too loose for this PDF ({len(nums)} unsure pages)",
                    "data": {"level": "error", "unsure_pages": nums}}
        b_headings = [t for t in meta.get("triggers") or [] if t.get("type") == "b"]
    else:
        nums = list(range(1, n_total + 1))
        b_headings = []
        meta = {}

    n_calls, lo, hi = expected_cost(len(nums))
    plan = {
        "mode": "unsure-pages-only" if unsure_only else "every-page",
        "pages": nums, "n_pages": len(nums), "n_calls": n_calls,
        "expected_cost_usd": [lo, hi],
    }
    print(f"pdf_heading_recall: {len(nums)} pages, {n_calls} calls, expected ${lo:.3f}-${hi:.3f}")
    # Marker before the page-call step so a stop keeps 14_fidelity/ and paid logs.
    if write_marker:
        stage_dir(pid, "fidelity").mkdir(parents=True, exist_ok=True)
        write_json(stage_dir(pid, "fidelity") / "heading_pages_plan.json", plan)

    chunks = chunk_pages(nums)
    replies: list[HeadingPagesReply] = []
    for i, chunk in enumerate(chunks, 1):
        item = f"pages_{i:02d}"
        payload = build_payload(pages, chunk, n_total, reasons)
        attachments = [(render_page_png(pdf, p), "image/png") for p in chunk]
        check = make_page_check(chunk, pages, reasons)
        try:
            reply = llm.ask(
                pid, item=item, step="heading_pages", prompt_stage="heading_pages",
                payload=payload, schema=HeadingPagesReply, check=check,
                model=model, thinking=thinking, attachments=attachments,
            )
        except llm.BudgetStop as err:
            err.recall_at = (i, n_calls)
            raise
        except llm.ModelBlocked:
            return {"check": "pdf_heading_recall", "ok": True,
                    "detail": f"not compared: model calls off ({len(nums)} pages, {n_calls} calls)",
                    "data": {"level": "info", "n_pages": len(nums), "n_calls": n_calls}}
        except llm.Degenerate:
            raise
        except llm.ModelFailed as err:
            msg = failed_message([str(err)])
            raise llm.ModelFailed(msg, call_id=getattr(err, "call_id", None)) from err
        replies.append(reply)

    cmp = compare_with_xml(replies, root, unsure_only=unsure_only, b_headings=b_headings)
    info = list(cmp["info"]) + extra_info
    if unsure_only:
        for reply in replies:
            for p in reply.pages:
                for ln in p.lines:
                    if not ln.is_heading:
                        info.append(f"unsure line answered as not a heading: {ln.line[:80]} ({ln.reason})")
    ok = cmp["ok"]
    detail = cmp["detail"]
    if info and ok:
        detail = (detail + " | info: " + "; ".join(info[:8])) if "info:" not in detail else detail
    return {
        "check": "pdf_heading_recall",
        "ok": ok,
        "detail": detail,
        "data": {"level": "error" if not ok else "info", "hard": cmp["hard"], "info": info,
                 "n_pages": len(nums), "n_calls": n_calls},
    }
