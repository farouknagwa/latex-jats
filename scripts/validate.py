#!/usr/bin/env python3
"""Validate the article against the official JATS 1.4 DTD and XSD (tag set from config.json).

Both schemas come from NLM (scripts/setup.py downloads them into vendor/).
If either reports errors, the smallest enclosing block of each error (a <p>,
<ref>, <fig>, <title>, <aff>, ...) is sent to the model with the messages and
must come back fixed, under checks that nothing changed but the markup:

* same words (all text outside formulas),
* same formulas (every tex-math identical),
* same ids,
* well-formed.

Then the whole article is validated again (at most 3 rounds). The final file
is written to the paper folder only when both schemas accept it.

Output: 12_validate/validation.json, data/output/<paper_id>/<paper_id>.xml
"""

from __future__ import annotations

import argparse
import copy
import re
import sys
from collections import Counter
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lxml import etree  # noqa: E402
from pydantic import BaseModel  # noqa: E402

from src.integrity import mathml_signature  # noqa: E402
from src.common import DEFAULT_MODEL, THINKING_LEVELS, VENDOR_DIR, final_xml_sha256, need, paper_dir, read_json, rel, stage_dir, write_json, write_text  # noqa: E402
from src.texutil import words  # noqa: E402
from src.xmlpretty import indent  # noqa: E402

from src.config import SCHEMA, thinking_for, batch_size  # noqa: E402
STEP = "validate_fix"
GROUP = batch_size("validate")  # items per model call (config.json concurrency.batch_size, default 1); all calls run concurrently under the global cap, so a rejected item is retried alone
DEFAULT_THINKING = thinking_for(STEP)  # scripts/config.json
JATS = VENDOR_DIR / SCHEMA["dir"]
BLOCKS = {"p", "ref", "fig", "table-wrap", "title", "aff", "contrib", "disp-formula", "list", "fn",
          "abstract", "kwd-group", "caption", "def-list", "disp-quote", "mixed-citation", "app", "ack"}
MML = "http://www.w3.org/1998/Math/MathML"
XLINK = "http://www.w3.org/1999/xlink"


def schemas():
    dtds = list((JATS / "dtd").rglob(SCHEMA["dtd"]))
    xsds = list((JATS / "xsd").rglob(SCHEMA["xsd"]))
    if not dtds or not xsds:
        sys.exit("FAILED: JATS schemas missing; run python3 -B scripts/setup.py")
    return etree.DTD(str(dtds[0])), etree.XMLSchema(etree.parse(str(xsds[0])))


def parse(path: Path):
    return etree.parse(str(path), etree.XMLParser(load_dtd=False, no_network=True, resolve_entities=False, huge_tree=True))


def errors(doc, dtd, xsd) -> list[dict]:
    out = []
    if not dtd.validate(doc):
        out += [{"schema": "DTD", "line": e.line, "message": e.message} for e in dtd.error_log]
    if not xsd.validate(doc):
        out += [{"schema": "XSD", "line": e.line, "message": e.message} for e in xsd.error_log]
    return out


def fingerprint(el) -> tuple[Counter, list[str], list[str], list[str]]:
    """Bag of words, tex-math list, sorted ids, and ordered word/formula/xref sequence (FIX-14f)."""
    texts = []
    tex = []
    for node in el.iter():
        if not isinstance(node.tag, str):
            continue
        q = etree.QName(node)
        if q.localname == "tex-math":
            tex.append("".join(node.itertext()))
            continue
    for t in el.xpath(".//text()[not(ancestor::*[local-name()='tex-math']) and not(ancestor::*[namespace-uri()=$m])]", m=MML):
        texts.append(str(t))
    if el.text and not texts:
        texts.append(el.text)
    ids = sorted(x.get("id") for x in el.iter() if isinstance(x.tag, str) and x.get("id"))
    # Ordered sequence: walk document order; emit words, formula markers, xref rid markers.
    seq: list[str] = []

    def _walk(node):
        if not isinstance(node.tag, str):
            return
        q = etree.QName(node)
        ln = q.localname
        if ln == "tex-math":
            seq.append("TEX:" + "".join(node.itertext()))
            return  # skip descendants
        if q.namespace == MML or (q.namespace and "MathML" in (q.namespace or "")):
            return
        if ln == "xref":
            rid = node.get("rid") or ""
            seq.append("XREF:" + rid)
            # still count visible text of the xref as words after the marker
            for w in words("".join(node.itertext())).elements():
                seq.append(w)
            return
        if node.text:
            for w in words(node.text).elements():
                seq.append(w)
        for child in node:
            _walk(child)
            if child.tail:
                for w in words(child.tail).elements():
                    seq.append(w)

    _walk(el)
    return words(" ".join(texts)), tex, ids, seq


# wrappers a schema fix may add, drop or rename without changing content (REVIEW 2.11)
FORMATTING = frozenset({"p", "bold", "italic", "sc", "monospace", "underline", "sup", "sub", "styled-content",
                        "named-content", "break", "roman", "sans-serif", "overline", "strike", "x"})
XLINK_HREF = "{http://www.w3.org/1999/xlink}href"


def structure_fingerprint(el) -> tuple[Counter, list[tuple], list[str]]:
    """What words cannot show (REVIEW 2.11): the multiset of content element names (formatting
    wrappers aside), every link in order (element, ref-type, rid, xlink:href) and each MathML
    formula serialized. A fix that drops a <graphic>, re-points a link or edits MathML changes it."""
    names: Counter = Counter()
    links: list[tuple] = []
    maths: list[str] = []
    for node in el.iter():
        if not isinstance(node.tag, str):
            continue
        q = etree.QName(node)
        if q.namespace == MML:
            if q.localname == "math":
                maths.append(repr(mathml_signature(node)))
            continue
        if q.localname not in FORMATTING:
            names[q.localname] += 1
        if node.get("rid") is not None or node.get(XLINK_HREF) is not None or node.get("ref-type") is not None:
            links.append((q.localname, node.get("ref-type") or "", node.get("rid") or "", node.get(XLINK_HREF) or ""))
    return names, links, maths


class Fix(BaseModel):
    block_id: str
    fixed_xml: str


class FixReply(BaseModel):
    fixes: list[Fix]


# ids the pipeline numbers in document order (tables, figures, validate's own block ids): an
# earlier fix of the same block under shifted numbers is reused (src/llm.replay)
GENERATED_ID = re.compile(r'(?<=")(?:tab|fig|vfix)\d+(?=\\?")|(?<=\[)(?:tab|fig|vfix)\d+(?=\])')


FLOATS = ("fig", "fig-group", "table-wrap", "table-wrap-group")
BLOCK_RE = re.compile(r"^\[([^\]\n]+)\] errors:\n.*?\nXML:\n(.*?)(?=\n\n\[[^\]\n]+\] errors:\n|\Z)", re.S | re.M)


def _wrap(xml: str):
    return etree.fromstring(f'<w xmlns:mml="{MML}" xmlns:xlink="{XLINK}">{xml}</w>')


def _floats(root) -> list:
    return [el for el in root.iter() if isinstance(el.tag, str) and etree.QName(el).localname in FLOATS]


def _unlabelled(root) -> str:
    """The XML with the <label> of every figure / table float removed (with its tail)."""
    root = etree.fromstring(etree.tostring(root))
    for f in _floats(root):
        for lab in [k for k in f if isinstance(k.tag, str) and etree.QName(k).localname == "label"]:
            f.remove(lab)
    return etree.tostring(root, encoding="unicode")


def relabel_reply(old_payload: str, new_payload: str, reply_text: str) -> str | None:
    """An earlier validate fix carried over to the same blocks with other float labels.

    links.py numbers figures and tables and writes their <label>; when that numbering is
    corrected (a tabular inside a figure no longer takes a table number), the block sent here
    differs only by those labels, and the earlier fix (an empty tbody, a doubled caption) still
    applies. Each block must have the same id and the same XML once float labels are removed;
    the fixed XML then gets the new block's float labels (matched by id, else by position).
    Today's check() still compares the text, formulas and ids of the result with the new block."""
    import json  # noqa: PLC0415
    from src.llm import id_mapping  # noqa: PLC0415
    old_b, new_b = BLOCK_RE.findall(old_payload), BLOCK_RE.findall(new_payload)
    if not new_b or len(old_b) != len(new_b):
        return None
    try:
        o_un = "\n".join(f'[{bid}]\n{_unlabelled(_wrap(x))}' for bid, x in old_b)
        n_un = "\n".join(f'[{bid}]\n{_unlabelled(_wrap(x))}' for bid, x in new_b)
        news = {bid: _wrap(x) for bid, x in new_b}
    except etree.XMLSyntaxError:
        return None
    if o_un != n_un:
        # the same blocks under generated ids shifted upstream as well (see GENERATED_ID)
        mapping = id_mapping(o_un, n_un, GENERATED_ID)
        if mapping is None:
            return None
        reply_text = GENERATED_ID.sub(lambda m: mapping.get(m.group(0), m.group(0)), reply_text)
    try:
        reply = json.loads(reply_text)
        for fix in reply["fixes"]:
            n = news.get(fix["block_id"])
            if n is None:
                return None
            fixed = _wrap(fix["fixed_xml"])
            for f in _floats(fixed):
                for lab in [k for k in f if isinstance(k.tag, str) and etree.QName(k).localname == "label"]:
                    f.remove(lab)
            targets = _floats(fixed)
            by_id = {f.get("id"): f for f in targets if f.get("id")}
            for pos, f in enumerate(_floats(n)):
                labs = [k for k in f if isinstance(k.tag, str) and etree.QName(k).localname == "label"]
                if not labs:
                    continue
                dest = by_id.get(f.get("id")) if f.get("id") else (targets[pos] if pos < len(targets) else None)
                if dest is None or etree.QName(dest).localname != etree.QName(f).localname:
                    return None
                for lab in reversed(labs):
                    new = copy.deepcopy(lab)
                    new.tail = dest.text if len(dest) else new.tail
                    dest.insert(0, new)
            fix["fixed_xml"] = "".join(etree.tostring(k, encoding="unicode") for k in fixed if isinstance(k.tag, str))
            fix["fixed_xml"] = re.sub(r' xmlns:(mml|xlink)="[^"]*"', "", fix["fixed_xml"])
    except (ValueError, KeyError, TypeError, etree.XMLSyntaxError):
        return None
    return json.dumps(reply, ensure_ascii=False)


def block_for(doc, line: int):
    best = None
    for el in doc.getroot().iter():
        if isinstance(el.tag, str) and el.sourceline == line:
            best = el
            break
    if best is None:
        return None
    while best is not None and etree.QName(best).localname not in BLOCKS:
        best = best.getparent()
    return best


def no_progress(history: list[dict]) -> bool:
    """True when the last fix round did not lower the schema error count (stop paying)."""
    return len(history) >= 2 and history[-1]["errors"] >= history[-2]["errors"]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    parser.add_argument("--no-model", action="store_true")
    parser.add_argument("--rounds", type=int, default=3)
    parser.add_argument("--recheck", action="store_true",
                        help="only re-validate the existing final <id>.xml (keeps earlier model fixes, no model)")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking-level", default=DEFAULT_THINKING, choices=THINKING_LEVELS)
    args = parser.parse_args()
    pid = args.paper_id

    if args.recheck:
        final = need(paper_dir(pid) / f"{pid}.xml", "validate")
        dtd, xsd = schemas()
        errs = errors(parse(final), dtd, xsd)
        vpath = stage_dir(pid, "validate") / "validation.json"
        old = read_json(vpath) if vpath.exists() else {}
        write_json(vpath, {**old, "valid": not errs, "xml_sha256": final_xml_sha256(pid),
                           "recheck": {"errors": len(errs), "sample": errs[:20]}})
        print(f"{'OK' if not errs else 'FAILED'}: recheck of {rel(final)}: {len(errs)} schema error(s)")
        return 0 if not errs else 1

    source = need(stage_dir(pid, "assemble", create=False) / f"{pid}.xml", "assemble")
    work = stage_dir(pid, "validate") / f"{pid}.xml"
    text = source.read_text(encoding="utf-8")
    header = text[:text.index("<article")]
    write_text(work, text)
    dtd, xsd = schemas()
    history = []
    for round_no in range(0, args.rounds + 1):
        # pretty-print one element per line so error lines map to blocks
        doc = parse(work)
        errs = errors(doc, dtd, xsd)
        history.append({"round": round_no, "errors": len(errs), "sample": errs[:20]})
        print(f"  round {round_no}: {len(errs)} schema error(s)")
        if not errs or round_no == args.rounds:
            break
        if no_progress(history):
            # the last fix round did not lower the error count: another round would pay for nothing
            print(f"  stopping: round {round_no} did not reduce the errors ({history[-2]['errors']} -> {len(errs)})")
            history[-1]["stopped"] = "no progress"
            break
        from src.config import workers_for
        from src.llm import BudgetStop, Degenerate, ModelBlocked, ModelFailed, ask
        from src.parallel import ordered_map

        blocks = {}
        for e in errs:
            b = block_for(doc, e["line"])
            if b is None:
                continue
            if b.get("id") is None:
                b.set("id", f"vfix{len(blocks) + 1}")
            blocks.setdefault(b.get("id"), {"el": b, "errors": []})["errors"].append(f"{e['schema']}: {e['message']}")
        if not blocks:
            break
        items = list(blocks.items())[:40]
        prints = {bid: fingerprint(info["el"]) for bid, info in items}
        shapes = {bid: structure_fingerprint(info["el"]) for bid, info in items}
        # block XML is serialised here, in this thread; workers only see strings
        texts = {bid: (
            f"[{bid}] errors:\n- " + "\n- ".join(sorted(set(info["errors"]))[:8]) + "\nXML:\n"
            + re.sub(r' xmlns:(mml|xlink)="[^"]*"', "", etree.tostring(info["el"], encoding="unicode", with_tail=False)))
            for bid, info in items}
        groups = [[bid for bid, _ in items[i:i + GROUP]] for i in range(0, len(items), GROUP)]

        def one(job, round_no=round_no):
            g, bids = job
            parsed: dict = {}  # this group only

            def check(reply: FixReply) -> list[str]:
                problems = []
                parsed.clear()
                for f in reply.fixes:
                    if f.block_id not in bids:
                        problems.append(f"unknown block {f.block_id}")
                        continue
                    try:
                        el = etree.fromstring(f"<w xmlns:mml=\"{MML}\" xmlns:xlink=\"{XLINK}\">{f.fixed_xml}</w>")
                    except etree.XMLSyntaxError as error:
                        problems.append(f"{f.block_id}: not well-formed: {error}")
                        continue
                    kids = [k for k in el if isinstance(k.tag, str)]
                    if len(kids) != 1:
                        problems.append(f"{f.block_id}: return exactly one element (got {len(kids)})")
                        continue
                    w0, t0, i0, s0 = prints[f.block_id]
                    w1, t1, i1, s1 = fingerprint(kids[0])
                    if w0 != w1:
                        problems.append(f"{f.block_id}: text changed (lost {sorted((w0 - w1).elements())[:10]}, added {sorted((w1 - w0).elements())[:10]})")
                    if t0 != t1:
                        problems.append(f"{f.block_id}: a tex-math formula changed")
                    if i0 != i1:
                        problems.append(f"{f.block_id}: ids changed")
                    if s0 != s1:
                        problems.append(f"{f.block_id}: word/formula/xref order changed")
                    n0, l0, m0 = shapes[f.block_id]
                    n1, l1, m1 = structure_fingerprint(kids[0])
                    if n0 != n1:
                        problems.append(f"{f.block_id}: elements changed (lost {sorted((n0 - n1).elements())[:10]}, "
                                        f"added {sorted((n1 - n0).elements())[:10]})")
                    if l0 != l1:
                        problems.append(f"{f.block_id}: a link target (rid / ref-type / xlink:href) changed")
                    if m0 != m1:
                        problems.append(f"{f.block_id}: MathML changed")
                    parsed[f.block_id] = kids[0]
                return problems

            item = f"round{round_no + 1}" if len(groups) == 1 else f"round{round_no + 1}_{g:02d}"
            try:
                ask(pid, item=item, step=STEP, prompt_stage="validate_fix", payload="\n\n".join(texts[b] for b in bids),
                    schema=FixReply, check=check, model=args.model, thinking=args.thinking_level, renumber=GENERATED_ID, adapt=relabel_reply)
            except ModelFailed as error:
                print(f"  {item}: model could not fix: {error}")
                return []
            except ModelBlocked as error:
                # --no-model / kill switch: only identical earlier fixes (replayed by ask) can be used
                if isinstance(error, BudgetStop) or not args.no_model:
                    raise
                print(f"  {item}: no earlier fix for this exact block and the model is off: {error}")
                return []
            return [(bid, parsed[bid]) for bid in bids if bid in parsed]

        # groups in parallel; fixes applied in block order (same as a sequential run)
        try:
            fixes = [fx for part in ordered_map(one, list(enumerate(groups, start=1)), workers=workers_for("validate")) for fx in part]
        except Degenerate as error:
            print(f"FAILED: reply degenerated twice in {error.section}.{error.field} (call {error.call_id})", file=sys.stderr)
            return 1
        if not fixes:
            break
        for bid, new in fixes:
            old = blocks[bid]["el"]
            if old.getparent() is None:
                continue
            new.tail = old.tail
            old.getparent().replace(old, new)
        for el in doc.getroot().iter():
            if isinstance(el.tag, str) and (el.get("id") or "").startswith("vfix"):
                del el.attrib["id"]
        indent(doc.getroot())
        body = etree.tostring(doc.getroot(), encoding="unicode")
        write_text(work, header + body + "\n")

    final_errors = history[-1]["errors"]
    final = paper_dir(pid) / f"{pid}.xml"
    if final_errors == 0:
        write_text(final, work.read_text(encoding="utf-8"))
    elif final.exists():
        final.unlink()  # never leave an older valid file that later gates would check instead
        # ...and never leave a status.json that still says ACCEPTED for the file just removed
        import subprocess  # noqa: PLC0415
        subprocess.call([sys.executable, "-B", str(Path(__file__).resolve().parent / "status.py"), pid,
                         "--stopped", "validate"])
    write_json(stage_dir(pid, "validate") / "validation.json", {"valid": final_errors == 0, "rounds": history,
                                                                 "xml_sha256": final_xml_sha256(pid)})
    if final_errors == 0:
        print(f"OK: valid against {SCHEMA['name']} (MathML3) DTD and XSD -> {rel(final)}")
        return 0
    print(f"FAILED: {final_errors} schema error(s) remain; see {rel(stage_dir(pid, 'validate') / 'validation.json')}")
    return 1


if __name__ == "__main__":
    sys.exit(main())
