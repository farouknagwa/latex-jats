"""Table / figure caption labels: the arXiv PDF against the final JATS (fidelity check `pdf_labels`).

Why: the LaTeX-vs-XML checks count what the conversion read, so a float duplicated by the
conversion can pass them (2005.14165v4: the SuperGLUE table twice, XML Tables up to 3.13,
the PDF prints 3.1-3.12). The PDF is an independent witness.

The rule is: never stop a good paper on a doubtful PDF reading.
  * PDF caption labels are lines of `pdftotext` text that START with "Table 3.12:" / "Figure 2." /
    "TABLE IV" (label then ':', '.', '|' or end of line). Mentions in running text ("Table 2.1 shows")
    are not captions; a stray line-start mention can only add noise, and noise only makes the check
    more lenient (it can break "consistent" or add a "present" label, never create a failure).
  * Labels are grouped in series: "3.12" -> ("3.", 12), "G.4" -> ("G.", 4), "5" -> ("", 5),
    "S2" -> ("S", 2), "IV" -> roman 4. Anything else ("3a") is only noted.
  * A series is CONSISTENT in the PDF when its caption numbers are found once each, run 1..max with
    no gap, and every one of them is also an XML label.
  * FAIL (confirmed mismatch) only when, for one type (table / figure), every series that the XML and
    the PDF share is consistent, and the XML has a label in such a series that
      - is not a PDF caption, is not printed anywhere in the PDF text after that type's word
        (also ranges such as "Tables 3.11-3.13" count as printed), AND the extra is explained by a
        duplicated float: two XML floats of that type, in that series at or before the extra label,
        carry the same caption (6+ words) while the PDF text prints that caption fewer times (at
        least once, so a caption the PDF text does not show at all proves nothing), or
      - is used twice in the XML, both times with the same caption, which the PDF prints once.
    An extra label with no duplicated caption (e.g. an uncaptioned tabular inside a figure that took a
    table number, so the XML numbering runs ahead of the PDF's) is noted, never failed.
  * FAIL (confirmed shift) also when, in a shared series whose PDF captions run 1..max once each
    (other series of that type may be inconsistent), an XML float's caption
    (its first SHIFT_WORDS words) is the caption the PDF prints under ANOTHER number of that series,
    while the PDF's caption under the XML's own number is a different one. The caption must be
    unique on both sides (once among the XML floats of that type, once among the PDF caption lines),
    so repeated or short captions, continued floats and pdftotext noise can only skip the test.
    (1512.03385 before the fix: XML "Table 7: Classification error on the CIFAR-10 test set" is
    the PDF's Table 6, after a bare tabular took a table number.)
  * Everything else (no PDF text, no captions found, series only on one side, numbering schemes that
    differ, appendix/supplementary numbering, duplicated or gapped PDF captions) is an informational
    note: the check passes and the note is listed.
"""

from __future__ import annotations

import re
import unicodedata
from collections import Counter

TYPES = ("table", "fig")
WORDS = {"table": ("table", "tables", "tab.", "tab"),
         "fig": ("figure", "figures", "fig.", "figs.", "fig", "figs")}
NUM = r"(?:[A-Z]{1,2}\.?)?\d+(?:\.\d+)*|[IVXLC]+"
CAPTION_RE = {
    "table": re.compile(r"^(?:Table|TABLE|Tab\.|TAB\.)\s*(" + NUM + r")\s*(?:[:.|]|$)"),
    "fig": re.compile(r"^(?:Figure|FIGURE|Fig\.|FIG\.|Fig|FIG)\s*(" + NUM + r")\s*(?:[:.|]|$)"),
}
WORD_RE = {k: re.compile(r"(?<![A-Za-z])(?:" + "|".join(re.escape(w) for w in v) + r")(?![A-Za-z])", re.I)
           for k, v in WORDS.items()}
STYLE_KIND = {"table": "table", "fig": "figure"}   # this module's kinds -> src/style.py's


def _extra_words(kind: str) -> list[str]:
    """The words the paper's own \\figurename / \\tablename print (03_latex_digest/style.json: "Abb.", "Fig."), none without
    a verified row."""
    from src import style  # noqa: PLC0415
    return style.label_words(STYLE_KIND[kind])


def custom_types() -> dict[str, str]:
    """{kind key: printed name} of the paper's own float environments ("Supplementary Figure": the verified `<env>name` rows of
    style.json), each its own caption type: its numbers are a series of their own, apart from Figure and Table. None without
    a verified row."""
    from src import style  # noqa: PLC0415
    return {f"x:{env}": word for env, word in sorted(style.float_name_rows().items())}


def types() -> tuple[str, ...]:
    """table, fig, and one kind per custom float name."""
    return TYPES + tuple(custom_types())


def _word_pattern(word: str) -> str:
    return r"\s+".join(re.escape(w) for w in word.split())


def caption_re(kind: str):
    """CAPTION_RE[kind] that also starts with the paper's own caption word (a custom float: its own name)."""
    if kind in CAPTION_RE:
        extra = _extra_words(kind)
        if not extra:
            return CAPTION_RE[kind]
        words = "|".join(re.escape(w) for w in sorted(extra, key=len, reverse=True))
        return re.compile(CAPTION_RE[kind].pattern.replace("^(?:", "^(?:" + words + "|", 1))
    return re.compile(r"^" + _word_pattern(custom_types()[kind]) + r"\s*(" + NUM + r")\s*(?:[:.|]|$)", re.I)


def word_re(kind: str):
    """WORD_RE[kind] that also holds the paper's own caption word (a custom float: its own name)."""
    if kind in WORD_RE:
        extra = _extra_words(kind)
        if not extra:
            return WORD_RE[kind]
        return re.compile(WORD_RE[kind].pattern.replace("(?:", "(?:" + "|".join(re.escape(w) for w in extra) + "|", 1), re.I)
    return re.compile(r"(?<![A-Za-z])" + _word_pattern(custom_types()[kind]) + r"(?![A-Za-z])", re.I)


ROMAN = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100}
MIN_TEXT = 2000  # characters: less is a scanned / image PDF, nothing to compare
WINDOW = 60      # characters after "Table(s)" searched for a printed number (ranges, lists)


def normalize_text(text: str) -> str:
    t = unicodedata.normalize("NFKC", text or "")
    return t.replace("\u00a0", " ").replace("\u2013", "-").replace("\u2014", "-").replace("\u2212", "-")


def roman_value(s: str) -> int | None:
    if not re.fullmatch(r"M{0,3}(CM|CD|D?C{0,3})(XC|XL|L?X{0,3})(IX|IV|V?I{0,3})", s) or not s:
        return None
    total, prev = 0, 0
    for ch in reversed(s):
        v = ROMAN[ch]
        total += -v if v < prev else v
        prev = max(prev, v)
    return total


def series(num: str) -> tuple[str, int] | None:
    """'3.12' -> ('3.', 12); 'G.4' -> ('G.', 4); '5' -> ('', 5); 'S2' -> ('S', 2); 'IV' -> ('roman', 4)."""
    num = num.strip().rstrip(".:")
    m = re.fullmatch(r"((?:[A-Z]{1,2}\.?)?(?:\d+\.)*)(\d+)", num)
    if m:
        return m.group(1), int(m.group(2))
    r = roman_value(num)
    return ("roman", r) if r else None


def xml_label_kind(text: str, parent: str) -> tuple[str | None, str | None]:
    """(type, number) of one XML <label>; type follows the label's word, else the element. A label that starts with the
    printed name of one of the paper's own float environments is that type ("Supplementary Figure S1")."""
    t = " ".join(text.split())
    for key, word in sorted(custom_types().items(), key=lambda kv: -len(kv[1])):
        w = " ".join(word.split())
        if t.casefold().startswith(w.casefold() + " ") and re.fullmatch(r"\S+", t[len(w) + 1:].strip()):
            return key, t[len(w) + 1:].strip().rstrip(".:")
    m = re.match(r"^([A-Za-z]+\.?)\s*(\S+)$", t)
    if not m:
        return None, None
    word, num = m.group(1).casefold(), m.group(2).rstrip(".:")
    kind = next((k for k, v in WORDS.items() if word in v), None)
    if kind is None and word not in ("algorithm", "listing", "box", "scheme", "chart", "plate", "exhibit"):
        kind = "table" if parent in ("table-wrap", "table-wrap-group") else "fig"
    return kind, num


def caption_key(text: str) -> str:
    """First 12 words of a caption, lower case, punctuation dropped ('' when under 6 words)."""
    w = re.findall(r"\w+", normalize_text(text).casefold())
    return " ".join(w[:12]) if len(w) >= 6 else ""


def _caption_text(el) -> str:
    cap = el.find("caption")
    if cap is None:
        return ""
    return " ".join(t for t in cap.xpath(".//text()[not(ancestor::*[local-name()='tex-math']) and "
                                         "not(ancestor::*[namespace-uri()='http://www.w3.org/1998/Math/MathML'])]"))


def xml_floats(root) -> dict[str, list[tuple[str, str]]]:
    """{type: [(number, caption key)]} of the numbered tables and figures, in document order."""
    out: dict[str, list[tuple[str, str]]] = {k: [] for k in types()}
    for lab in root.iter("label"):
        p = lab.getparent()
        if p is None or p.tag not in ("table-wrap", "table-wrap-group", "fig", "fig-group"):
            continue
        if p.getparent() is not None and (p.tag, p.getparent().tag) in (("fig", "fig-group"), ("table-wrap", "table-wrap-group")):
            continue  # a sub-figure / sub-table (a), (b): not a numbered float
        kind, num = xml_label_kind("".join(lab.itertext()), p.tag)
        if kind in out and num:
            out[kind].append((num, caption_key(_caption_text(p))))
    return out


def xml_labels(root) -> dict[str, list[str]]:
    return {k: [n for n, _ in v] for k, v in xml_floats(root).items()}


def pdf_captions(text: str) -> dict[str, Counter]:
    caps = {k: Counter() for k in types()}
    for line in normalize_text(text).splitlines():
        s = line.strip()
        for k in caps:
            m = caption_re(k).match(s)
            if m:
                caps[k][m.group(1).rstrip(".")] += 1
    return caps


SHIFT_WORDS = 6  # caption words compared for a shifted label


def _words(text: str) -> list[str]:
    return re.findall(r"\w+", normalize_text(text).casefold())


def pdf_caption_heads(text: str) -> dict[str, dict[str, list[str]]]:
    """{type: {number: [first caption words, one entry per caption line]}}: the words after
    'Table 6:' on that line and the next two lines (a caption can wrap)."""
    out = {k: {} for k in types()}
    lines = [ln.strip() for ln in normalize_text(text).splitlines()]
    for i, s in enumerate(lines):
        for k in out:
            m = caption_re(k).match(s)
            if m:
                rest = " ".join([s[m.end():]] + lines[i + 1:i + 3])
                out[k].setdefault(m.group(1).rstrip("."), []).append(" ".join(_words(rest)[:SHIFT_WORDS]))
    return out


def shifted_labels(kind: str, key: str, xml_floats_of_kind: list[tuple[str, str]], heads: dict[str, list[str]]) -> list[str]:
    """Labels of series `key` whose caption the PDF prints under another number (see module doc)."""
    in_series = [(n, ck) for n, ck in xml_floats_of_kind if series(n) and series(n)[0] == key]
    xml_heads = Counter(" ".join(ck.split()[:SHIFT_WORDS]) for _, ck in xml_floats_of_kind if ck)
    pdf_at: dict[str, str] = {}
    pdf_count: Counter = Counter()
    for num, hs in heads.items():
        s = series(num)
        for h in hs:
            pdf_count[h] += 1
        if s and s[0] == key and len(hs) == 1:
            pdf_at[num] = hs[0]
    where = {h: num for num, h in pdf_at.items()}
    out = []
    for num, ck in in_series:
        head = " ".join(ck.split()[:SHIFT_WORDS])
        if len(head.split()) < SHIFT_WORDS or xml_heads[head] != 1 or pdf_count[head] != 1:
            continue
        other = where.get(head)
        own = pdf_at.get(num.rstrip("."))
        if other and other != num.rstrip(".") and ((own is not None and own != head) or (own is None and len(in_series) == len(pdf_at))):
            out.append(f"{num} carries the caption \"{head} ...\" that the PDF prints as {other}")
    return out


def printed(text_flat: str, kind: str, num: str) -> bool:
    """`num` appears within WINDOW characters after a word of this type (Table 3.13, Tables 3.11-3.13)."""
    pat = re.compile(r"(?<![\w.])" + re.escape(num) + r"(?![\w]|\.\d)")
    for m in word_re(kind).finditer(text_flat):
        if pat.search(text_flat, m.end(), m.end() + WINDOW):
            return True
    return False


def duplicated_captions(flat_words: str, floats: list[tuple[str, str]]) -> list[tuple[str, list[str]]]:
    """[(caption key, [numbers])]: a caption the XML carries more often than the PDF text prints it
    (and the PDF prints it at least once)."""
    by_key: dict[str, list[str]] = {}
    for num, key in floats:
        if key:
            by_key.setdefault(key, []).append(num)
    out = []
    for key, nums in by_key.items():
        if len(nums) > 1:
            in_pdf = len(re.findall(r"(?<!\w)" + re.escape(key) + r"(?!\w)", flat_words))
            if 1 <= in_pdf < len(nums):
                out.append((key, nums))
    return out


def compare(text: str, xml: dict[str, list[str]], captions: dict[str, list[tuple[str, str]]] | None = None) -> dict:
    """{"ok", "confirmed": [..], "notes": [..], "per_type": {..}}. ok is False only on a confirmed mismatch.
    `captions` ({type: [(number, caption key)]}, from xml_floats) is what lets an extra label be confirmed
    as a duplicated float; without it extra labels are only noted."""
    text = normalize_text(text)
    captions = captions or {}
    confirmed: list[str] = []
    notes: list[str] = []
    per_type: dict = {}
    if len(text.strip()) < MIN_TEXT:
        return {"ok": True, "confirmed": [], "notes": [f"PDF text too short ({len(text.strip())} characters): not compared"],
                "per_type": {}}
    flat = " ".join(text.split())
    flat_words = " ".join(re.findall(r"\w+", text.casefold()))
    caps = pdf_captions(text)
    name = {"table": "Table", "fig": "Figure", **custom_types()}
    for kind in types():
        xs, pc = xml.get(kind, []), caps[kind]
        info = {"xml": len(xs), "pdf_captions": sum(pc.values())}
        per_type[kind] = info
        if not xs:
            if pc:
                notes.append(f"{name[kind]}: PDF has {sum(pc.values())} caption line(s), XML has no {kind} labels (not compared)")
            continue
        if not pc:
            notes.append(f"{name[kind]}: no caption labels found in the PDF text: not compared")
            continue
        xser: dict[str, Counter] = {}
        for x in xs:
            s = series(x)
            if s is None:
                notes.append(f"{name[kind]} {x}: numbering not understood: not compared")
                continue
            xser.setdefault(s[0], Counter())[s[1]] += 1
        pser: dict[str, Counter] = {}
        for p, n in pc.items():
            s = series(p)
            if s is None:
                continue
            pser.setdefault(s[0], Counter())[s[1]] += n
        shared = sorted(set(xser) & set(pser))
        for key in sorted(set(pser) - set(xser)):
            notes.append(f"{name[kind]}: PDF caption series {key or '(plain)'}{sorted(pser[key])[:10]} not in the XML numbering (noise or a different scheme)")
        for key in sorted(set(xser) - set(pser)):
            notes.append(f"{name[kind]}: XML series {key or '(plain)'} ({sum(xser[key].values())} labels) has no caption found in the PDF: not compared")
        bad_series = []
        for key in shared:
            p, x = pser[key], xser[key]
            if any(v != 1 for v in p.values()):
                bad_series.append(f"{key or '(plain)'}: a caption number appears more than once in the PDF")
            elif set(p) != set(range(1, max(p) + 1)) and p != x:
                bad_series.append(f"{key or '(plain)'}: PDF captions have gaps")
            elif not set(p) <= set(x):
                bad_series.append(f"{key or '(plain)'}: PDF captions {sorted(set(p) - set(x))} not XML labels")
        info["shared_series"] = shared
        # a shifted label is judged per series: the PDF series captions must appear once each
        # (and either run 1..max or have the same float count as the XML)
        heads = pdf_caption_heads(text)[kind]
        for key in shared:
            p, x = pser[key], xser[key]
            if any(v != 1 for v in p.values()) or (set(p) != set(range(1, max(p) + 1)) and sum(p.values()) != sum(x.values())):
                continue
            for msg in shifted_labels(kind, key, captions.get(kind, []), heads):
                confirmed.append(f"{name[kind]} {msg} (PDF {name[kind].lower()} captions in this series run "
                                 f"{key}1-{key}{max(p)} once each): the XML numbering is shifted")
        if bad_series:
            notes += [f"{name[kind]}: PDF numbering not fully consistent ({b}): only noted" for b in bad_series]
            continue
        dups = duplicated_captions(flat_words, captions.get(kind, []))
        info["duplicated_captions"] = [{"labels": nums, "caption": key} for key, nums in dups]
        for key in shared:
            p, x = pser[key], xser[key]
            label = (lambda n: f"{key}{n}") if key != "roman" else (lambda n: next(v for v in xs if series(v) == ("roman", n)))
            for n in sorted(set(x) - set(p)):
                lab = label(n)
                if printed(flat, kind, lab):
                    notes.append(f"{name[kind]} {lab}: no caption line found in the PDF but the number is printed: only noted")
                    continue
                why = [(ck, nums) for ck, nums in dups
                       if any(series(v) and series(v)[0] == key and series(v)[1] <= n for v in nums)]
                if why:
                    ck, nums = why[0]
                    confirmed.append(f"{name[kind]} {lab} is in the XML but not in the PDF, whose {name[kind].lower()} captions "
                                     f"in this series run {key}1-{key}{max(p)} once each; the XML repeats one float "
                                     f"({', '.join(name[kind] + ' ' + v for v in nums)}: \"{ck} ...\") that the PDF prints once")
                else:
                    notes.append(f"{name[kind]} {lab}: in the XML but not printed in the PDF (PDF captions {key}1-{key}{max(p)}); "
                                 f"no duplicated float found, so the XML numbering differs from the PDF's: only noted")
            for n, k in sorted(x.items()):
                if k > 1 and n in p:
                    same = [nums for _, nums in dups if sum(1 for v in nums if v == label(n)) > 1]
                    if same:
                        confirmed.append(f"{name[kind]} {label(n)} is used {k} times in the XML with the same caption; "
                                         f"the PDF prints that caption once")
                    else:
                        notes.append(f"{name[kind]} {label(n)} is used {k} times in the XML (PDF caption once; e.g. a "
                                     f"continued float, captions differ): only noted")
    return {"ok": not confirmed, "confirmed": confirmed, "notes": notes, "per_type": per_type}


def detail(result: dict) -> str:
    pt = result.get("per_type", {})
    parts = [f"{k}: XML {v['xml']} labels, PDF {v['pdf_captions']} caption lines" for k, v in pt.items()]
    s = "; ".join(parts) or "not compared"
    if result["confirmed"]:
        return f"{s}; {len(result['confirmed'])} confirmed mismatch(es): " + "; ".join(result["confirmed"][:5])
    return s + (f"; no confirmed mismatch ({len(result['notes'])} informational note(s))" if result["notes"] else "; all consistent")
