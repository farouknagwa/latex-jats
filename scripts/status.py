#!/usr/bin/env python3
"""Decide whether a paper is ACCEPTED (publish without review) or QUARANTINED.

    python3 -B scripts/status.py 2609.38199v1
    python3 -B scripts/status.py 2609.38199v1 --stopped body   # pipeline stopped there

ACCEPTED only when every gate holds:
  * fidelity passed                       (13_fidelity/fidelity.json)
  * schema valid                          (12_validate/validation.json)
  * PMC style: 0 errors that are not in pmc_style.ACCEPTED_ERRORS
  * every model call (each ask(), never collapsed by item name) succeeded, or
    its content was provably produced later (recorded in resolved_calls)
  * the pipeline did not stop early
Anything missing counts as failed. Output: data/output/<id>/16_status/status.json
Exit 0 = ACCEPTED, 1 = QUARANTINED.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from src.common import STAGE_DIRS, final_xml_sha256, is_arxiv_id, paper_dir, read_call_logs, read_json, status_file, write_json  # noqa: E402
from src.pubdate import placeholder_message  # noqa: E402

MAX_ATTEMPTS = 4  # same as src/llm.py


TOKEN = re.compile(r"\[(XJATS[A-Z]+\d+X)\]")
DETERMINISTIC = {"pandoc", "latexmlmath", "rule"}


def call_chains(pid: str) -> list[dict]:
    """Every model call (all its attempts), never collapsed: one chain per ask().

    New logs carry call_id; older ones are split by (step, item, payload hash) and a
    new chain starts whenever the attempt number does not go up."""
    logs = paper_dir(pid) / "00_api_call_logs"
    rows = []
    for path, call in read_call_logs(logs)[0]:  # unreadable logs: unreadable_logs(), a reason of their own
        payload = path.parent / "contents_02_text.txt"
        text = payload.read_text(encoding="utf-8", errors="replace") if payload.exists() else ""
        sha = call.get("payload_sha256") or hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]
        rows.append((call.get("timestamp", path.parent.name), call, sha, text, path.parent.name))
    rows.sort(key=lambda r: r[0])
    chains: list[dict] = []
    open_: dict[tuple, dict] = {}
    for ts, call, sha, text, folder in rows:
        key = (call.get("call_id"),) if call.get("call_id") else (call.get("step", "?"), str(call.get("page_number", "?")), sha)
        attempt = call.get("attempt") or 0
        chain = open_.get(key)
        if chain is None or attempt <= chain["attempts"][-1]["attempt"]:
            chain = {"step": call.get("step", "?"), "item": str(call.get("page_number", "?")), "payload": sha,
                     "tokens": sorted(set(TOKEN.findall(text))), "attempts": [], "first": folder}
            chains.append(chain)
            open_[key] = chain
        chain["attempts"].append({"attempt": attempt, "status": call.get("status"), "folder": folder, "at": ts,
                                  "max": call.get("max_attempts", MAX_ATTEMPTS)})
    for c in chains:
        last = c["attempts"][-1]
        c["ok"] = last["status"] == "success"
        c["exhausted"] = not c["ok"] and last["attempt"] >= last["max"]
        c["label"] = f"{step_label(c['step'])} {c['item']} ({c['first']}, {len(c['attempts'])} attempt(s))"
    return chains


def resolution(pid: str, chain: dict, chains: list[dict]) -> dict | None:
    """Proof that a failed call's content was produced later, or None."""
    if chain["step"] == "formulas" and chain["tokens"]:
        out = paper_dir(pid)
        fpath, tpath = out / STAGE_DIRS["formulas"] / "formulas.json", out / STAGE_DIRS["normalize"] / "tokens.json"
        if not (fpath.exists() and tpath.exists()):
            return None
        formulas, tokens = read_json(fpath), read_json(tpath)
        engines = {}
        for t in chain["tokens"]:
            f = formulas.get(t) or {}
            if not f.get("mathml") or t not in tokens:
                return None
            if f.get("engine") in ("model", "rule") and f.get("source_tex") != tokens[t]["tex"]:
                return None  # produced for a different formula text
            if f.get("engine") == "model" and not any(
                    c["ok"] and c["step"] == "formulas" and t in c["tokens"] and c["attempts"][0]["at"] > chain["attempts"][-1]["at"]
                    for c in chains):
                return None  # no later successful call answered this formula
            engines[t] = f["engine"]
        kind = "deterministic fallback" if set(engines.values()) <= DETERMINISTIC else "later validated model call"
        return {"call": chain["label"], "how": kind, "engines": engines,
                "proof": f"{STAGE_DIRS['formulas']}/formulas.json has MathML for every formula of this call, from the current source TeX"}
    later = [c for c in chains if c["ok"] and c["step"] == chain["step"] and c["item"] == chain["item"]
             and c["payload"] == chain["payload"] and c["attempts"][0]["at"] > chain["attempts"][-1]["at"]]
    if later:
        return {"call": chain["label"], "how": "same request later succeeded", "by": later[-1]["first"]}
    if chain["step"] == "references" and chain["item"].startswith("refs_") and not chain["item"].endswith("_fix"):
        # a chunk reply with a few bad entries is not asked again as a whole: the stage re-asks just those entries
        # (`refs_NN_fix`, subset_retry) and merges them; the chunk's own failed call is resolved by that later success
        fix = [c for c in chains if c["ok"] and c["step"] == "references" and c["item"] == chain["item"] + "_fix"
               and c["attempts"][0]["at"] > chain["attempts"][-1]["at"]]
        if fix and (paper_dir(pid) / STAGE_DIRS["references"] / "references.json").exists():
            return {"call": chain["label"], "how": "failed entries re-asked in a later successful subset call",
                    "by": fix[-1]["first"]}
    if chain["step"] == "facts":
        return facts_superseded(pid, chain)
    if chain["step"] == "counters":
        return facts_superseded(pid, chain, "counters.json")
    if chain["step"] == "style":
        return facts_superseded(pid, chain, "style.json")
    if step_output_parts(chain["step"]):
        return reused_rejected(pid, chain) or unused_interrupted(pid, chain, chains) or digest_superseded(pid, chain)
    if chain["step"] == "body_raw":
        return obsolete_raw(pid, chain)
    if chain["step"] == "validate_fix":
        return obsolete_validate_fix(pid, chain)
    return None


STEP_OUTPUT = {"latex_digest": "latex_digest.json", "structure": "structure.json", "front": "front.json",
               "references": "references.json"}
# Old ledger rows keep step "macros". Read-only: never migrated, never rewritten.
LEGACY_STEPS = {"macros": ("03_macros", "macros.json")}


def step_label(step: str) -> str:
    return "macros (before latex_digest)" if step in LEGACY_STEPS else step


def step_output_parts(step: str) -> tuple[str, str] | None:
    """(folder, filename) for a one-file stage, including pre-rename macros rows."""
    if step in STEP_OUTPUT and step in STAGE_DIRS:
        return STAGE_DIRS[step], STEP_OUTPUT[step]
    return LEGACY_STEPS.get(step)


def _epoch(stamp: str) -> float | None:
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00")).timestamp()
    except (AttributeError, ValueError):
        return None


def reused_rejected(pid: str, chain: dict) -> dict | None:
    """A failed call one of whose rejected replies is the stage output now: it was reused at $0
    because today's (corrected) checks accept it (llm.replay reuse_rejected; the output's
    `reply_from` names the log folder). 2610.36326 front, Task 13."""
    parts = step_output_parts(chain["step"])
    if not parts:
        return None
    folder, fname = parts
    out = paper_dir(pid) / folder / fname
    if not out.exists():
        return None
    try:
        src = (read_json(out) or {}).get("reply_from") or {}
    except Exception:  # noqa: BLE001
        return None
    if not isinstance(src, dict) or src.get("log") not in {a["folder"] for a in chain["attempts"]}:
        return None
    return {"call": chain["label"], "how": "rejected reply accepted by today's checks (reused, $0)", "by": src["log"],
            "proof": f"{folder}/{fname} reply_from names this call's "
                     f"attempt {src['log']}, re-checked and accepted by the current checks"}


def digest_superseded(pid: str, chain: dict) -> dict | None:
    """A failed latex_digest call whose latex_digest.json was written after it (written_at)."""
    if chain.get("step") != "latex_digest":
        return None
    parts = step_output_parts("latex_digest")
    if not parts:
        return None
    folder, fname = parts
    out = paper_dir(pid) / folder / fname
    if not out.exists():
        return None
    try:
        written_at = (read_json(out) or {}).get("written_at")
    except Exception:  # noqa: BLE001
        return None
    file_t = _epoch(written_at) if isinstance(written_at, str) else None
    last_t = _epoch(chain["attempts"][-1]["at"])
    if file_t is None or last_t is None:
        return None
    if file_t <= last_t:
        return None
    return {
        "call": chain["label"],
        "how": "later digest file",
        "proof": (
            f"latex_digest.json written_at {written_at} is after this call's last attempt "
            f"{chain['attempts'][-1]['at']}; the digest writes it only after every row is "
            "verified, and never uses a cut or rejected reply"
        ),
    }


def facts_superseded(pid: str, chain: dict, file: str = "facts.json") -> dict | None:
    """A failed `facts` (or `counters`, `style`) call (a rejected reply after the fix rounds) whose facts.json / counters.json
    was written after it: the digest sub-step keeps only the rows that passed every check and lists the others under
    `dropped`; their consumers fall back to their own reading, so nothing of the rejected reply is used."""
    out = paper_dir(pid) / STAGE_DIRS["latex_digest"] / file
    if not out.exists():
        return None
    try:
        data = read_json(out) or {}
    except Exception:  # noqa: BLE001
        return None
    file_t = _epoch(data.get("written_at")) if isinstance(data.get("written_at"), str) else None
    last_t = _epoch(chain["attempts"][-1]["at"])
    if file_t is None or last_t is None or file_t <= last_t:
        return None
    if file == "facts.json":
        kept = len(data.get("roles") or [])
    elif file == "style.json":
        kept = int(bool(data.get("cite_style"))) + len(data.get("ref_names") or []) + len(data.get("printed_text") or [])
    else:
        kept = len(data.get("counters") or []) + len(data.get("conditionals") or [])
    return {"call": chain["label"], "how": {"facts.json": "later facts file", "style.json": "later style file"}.get(file, "later counters file"),
            "proof": (f"{file} written_at {data['written_at']} is after this call's last attempt "
                      f"{chain['attempts'][-1]['at']}; it holds only rows that passed every check "
                      f"({kept} kept, {len(data.get('dropped') or [])} dropped from use)")}


def unused_interrupted(pid: str, chain: dict, chains: list[dict]) -> dict | None:
    """A failed (or interrupted) call of a one-file stage whose output is still the one an
    earlier successful call wrote: the file was last written after that success and before
    this call started, so nothing of the failed call is in it (2610.36326 front, Task 7:
    a re-ask stopped after 3 rejected attempts; front.json stayed the accepted one)."""
    if chain.get("step") == "latex_digest":
        return None
    parts = step_output_parts(chain["step"])
    if not parts:
        return None
    folder, fname = parts
    out = paper_dir(pid) / folder / fname
    started = _epoch(chain["attempts"][0]["at"])
    if not out.exists() or started is None:
        return None
    written = out.stat().st_mtime
    if written >= started:
        return None
    earlier = [c for c in chains if c["ok"] and c["step"] == chain["step"] and c["item"] == chain["item"]
               and (_epoch(c["attempts"][-1]["at"]) or written + 1) <= written]
    if not earlier:
        return None
    return {"call": chain["label"], "how": "output kept from an earlier successful call", "by": earlier[-1]["first"],
            "proof": f"{folder}/{fname} was last written after "
                     f"{earlier[-1]['first']} succeeded and before this call started"}


def obsolete_validate_fix(pid: str, chain: dict) -> dict | None:
    """A failed validate_fix call is not in the output when the current assembled XML was valid
    as built (round 0, 0 errors: no fix applied) and the final XML is that file, byte for byte."""
    out = paper_dir(pid)
    vpath = out / STAGE_DIRS["validate"] / "validation.json"
    assembled = out / STAGE_DIRS["assemble"] / f"{pid}.xml"
    final = out / f"{pid}.xml"
    if not (vpath.exists() and assembled.exists() and final.exists()):
        return None
    val = read_json(vpath)
    rounds = val.get("rounds") or []
    if not (val.get("valid") and len(rounds) == 1 and rounds[0].get("round") == 0 and rounds[0].get("errors") == 0):
        return None
    if val.get("xml_sha256") != final_xml_sha256(pid) or assembled.read_bytes() != final.read_bytes():
        return None
    return {"call": chain["label"], "how": "obsolete validate fix",
            "proof": f"{STAGE_DIRS['validate']}/validation.json: the assembled XML was valid at round 0 and the final "
                     f"{pid}.xml is that file unchanged, so no model fix is in the output"}


RAW_KEY = re.compile(r"^\[([0-9a-f]{16})\]", re.M)


def obsolete_raw(pid: str, chain: dict) -> dict | None:
    """A failed body_raw call whose every raw node is now answered in raw_decisions.json or no
    longer exists in the body (a code fix converts it): its answer is not in the output."""
    folder = paper_dir(pid) / "00_api_call_logs" / chain["first"] / "contents_02_text.txt"
    body = paper_dir(pid) / STAGE_DIRS["body"]
    walk_path, dec_path = body / "walk_report.json", body / "raw_decisions.json"
    if not (folder.exists() and walk_path.exists() and dec_path.exists()):
        return None
    walk = json.loads(walk_path.read_text(encoding="utf-8"))
    if "raw_keys" not in walk or walk.get("unresolved_raw"):
        return None
    keys = RAW_KEY.findall(folder.read_text(encoding="utf-8", errors="replace"))
    decided = json.loads(dec_path.read_text(encoding="utf-8"))
    current = set(walk["raw_keys"])
    if not keys or any(k in current and k not in decided for k in keys):
        return None
    gone = [k for k in keys if k not in current]
    return {"call": chain["label"], "how": "obsolete raw nodes",
            "proof": f"{len(gone)} of its {len(keys)} raw node(s) no longer in the body, the rest decided later "
                     f"({STAGE_DIRS['body']}/walk_report.json raw_keys, raw_decisions.json)"}


FIX_ROUND = re.compile(r"^fix_\d+[ab]?$")


def exhausted_message(chain: dict, chains: list[dict]) -> str:
    """What really happened to a failed call, from the call logs.

    A call allowed several attempts says how many it used. A call asked once (max_attempts 1:
    latex_digest fix rounds; A/B paper and digest_* calls use ask() up to 4) is not "1 attempt
    of the stage": the message says so and counts that step's calls, rejections and fix rounds in
    the logs (rerun6 2106 read "exhausted 1 attempts" although the stage had made 17 calls)."""
    used, allowed = len(chain["attempts"]), chain["attempts"][-1]["max"]
    if allowed and allowed > 1:
        return f"model call exhausted {used} of {allowed} attempts: {chain['label']}"
    mine = [c for c in chains if c["step"] == chain["step"]]
    rejected = sum(1 for c in mine if not c["ok"])
    rounds = len({c["item"] for c in mine if FIX_ROUND.match(c["item"])})
    return (f"model call rejected on its only attempt ({step_label(chain['step'])} fix rounds use one attempt; "
            f"A/B paper and digest_* calls use up to 4; in the call logs: {len(mine)} {step_label(chain['step'])} call(s), "
            f"{rejected} rejected, {rounds} fix round(s)): {chain['label']}")


def failed_calls(pid: str) -> tuple[list[str], list[dict]]:
    """(unresolved failures, explicitly resolved failures)."""
    chains = call_chains(pid)
    bad, resolved = [], []
    for c in chains:
        if c["ok"]:
            continue
        proof = resolution(pid, c, chains)
        if proof:
            resolved.append(proof)
        elif c["exhausted"]:
            bad.append(exhausted_message(c, chains))
        else:
            bad.append(f"model call never succeeded (run interrupted?): {c['label']}")
    return bad, resolved


def unreadable_logs(pid: str) -> list[str]:
    """One reason per call.json that cannot be read (cut by a kill mid-write): that call's outcome
    is unknown, so it cannot be proved to have succeeded."""
    return [f"call log {p.parent.name}/call.json is unreadable (cut by a kill?): the outcome of that "
            "model call is unknown; rerun the stage" for p in read_call_logs(paper_dir(pid) / "00_api_call_logs")[1]]


def not_compared(fid: dict | None) -> list[str]:
    """A PDF check that could not run is not a pass (README: a check that cannot run fails):
    pdf_heading_recall "not compared" (model calls off, no PDF, no pdftotext/pdftoppm, nothing
    to compare) is a reason of its own."""
    out = []
    for c in (fid or {}).get("checks") or []:
        detail = str(c.get("detail") or "")
        if c.get("check") == "pdf_heading_recall" and detail.startswith("not compared:"):
            out.append("fidelity check pdf_heading_recall could not run: " + detail[len("not compared:"):].strip()
                       + " (rerun `fidelity` with the PDF, pdftoppm and model calls on, or replay its logged calls)")
    return out


def exhausted_calls(pid: str) -> list[str]:  # kept for callers/tests
    return failed_calls(pid)[0]


def decide(pid: str, stopped: str | None = None) -> dict:
    out = paper_dir(pid)
    reasons: list[str] = []
    if stopped:
        reasons.append(f"pipeline stopped at `{stopped}`")

    def load(stage: str, name: str):
        path = out / STAGE_DIRS[stage] / name
        return read_json(path) if path.exists() else None

    fid = load("fidelity", "fidelity.json")
    if fid is None:
        reasons.append("no fidelity result")
    elif not fid.get("passed"):
        failed = [c.get("check") for c in fid.get("checks", []) if not c.get("ok")]
        reasons.append("fidelity failed: " + ", ".join(map(str, failed)))
    val = load("validate", "validation.json")
    if val is None:
        reasons.append("no schema validation result")
    elif not val.get("valid"):
        reasons.append("schema invalid")
    pmc = load("pmc_style", "pmc_style.json")
    if pmc is None:
        reasons.append("no PMC style result")
    elif pmc.get("errors"):
        msgs = sorted({e.get("message", "?") for e in pmc["errors"]})
        reasons.append(f"PMC style: {len(pmc['errors'])} errors not accepted: " + "; ".join(msgs[:5]))
    current = final_xml_sha256(pid)
    if current is None:
        reasons.append(f"no final XML {pid}.xml")
    for name, data in (("schema validation", val), ("fidelity", fid), ("PMC style", pmc)):
        if data is not None and data.get("xml_sha256") != current:
            reasons.append(f"{name} result is for a different XML (stale or from before this check existed); rerun it")
    if pmc is not None and not pmc.get("checker_ran"):
        reasons.append("PMC style checker did not report that it ran")
    if fid is not None and not fid.get("checks"):
        reasons.append("fidelity ran no checks")
    from package import verify  # noqa: PLC0415
    if not (out / STAGE_DIRS["package"] / "manifest.json").is_file():
        reasons.append("no PMC package")
    else:
        reasons += [f"package: {p}" for p in sorted(set(verify(pid)) | set(read_json(out / STAGE_DIRS["package"] / "manifest.json").get("problems") or []))]
    bad_calls, resolved_calls = failed_calls(pid)
    reasons += bad_calls
    reasons += unreadable_logs(pid)
    reasons += not_compared(fid)
    status = "QUARANTINED" if reasons else "ACCEPTED"
    # the input LaTeX itself is broken: say so first, so nobody pays to "fix" a tool that is fine
    source = load("inventory", "source_check.json")
    if source is not None and source.get("errors"):
        status = "SOURCE_ERROR"
        reasons = [f"source error: {e}" for e in source["errors"]] + reasons
    from src import ledger  # noqa: PLC0415
    ledger.seed_if_missing(pid)  # a paper with old call logs but no ledger gets its historical cost
    spent = ledger.summary(pid)
    if status != "ACCEPTED" and spent.get("cap_usd") is not None and spent["usd"] >= spent["cap_usd"] and (
        spent.get("calls", 0) > 0 or spent.get("lost_calls", 0) > 0 or (stopped and "budget" in str(stopped).lower())
    ):
        reasons.append(f"budget cap reached: ${spent['usd']:.4f} of ${spent['cap_usd']:.2f} (cost_ledger.jsonl); "
                       "no more model calls for this paper")
    # CHK-15: integrity summary from 13_fidelity/integrity_report.json
    irep = load("fidelity", "integrity_report.json") or {}
    from src import integrity as integrity_mod  # noqa: PLC0415
    integrity_fields = integrity_mod.integrity_status_fields(irep) if irep else {
        "errors": 0, "warns": 0, "extras": 0, "order_deletions": 0,
        "report": "13_fidelity/integrity_report.json",
    }

    warnings: list[str] = []
    arxiv = load("sources", "arxiv_meta.json") or {}
    lic = arxiv.get("license")
    if is_arxiv_id(pid) and not (isinstance(lic, str) and lic.strip()):
        warnings.append(
            "no license: arXiv's license could not be fetched (arxiv_meta.json license_error); "
            "the XML has no <license>; rerun `sources` when arXiv is reachable"
        )
    elif not is_arxiv_id(pid) and arxiv.get("source") == "local" and arxiv.get("published"):
        warnings.append(placeholder_message(pid, arxiv["published"]))

    # information only, never a reason: names latex_digest could not resolve (stages that use them are not gated)
    notes: list[str] = []
    digest = load("latex_digest", "latex_digest.json")
    if isinstance(digest, dict):
        from src import digest_forms  # noqa: PLC0415
        notes = digest_forms.unresolved_notes(digest)
        from src import counters as counters_mod  # noqa: PLC0415
        counters_mod.register_for_paper(pid, digest)   # counters.json when it is valid for this digest and source
        notes = notes + counters_mod.notes()
        from src import style as style_mod  # noqa: PLC0415
        style_mod.register_for_paper(pid, digest)      # style.json when it is valid for this digest and source
        notes = notes + style_mod.notes()
    flat_path = paper_dir(pid) / STAGE_DIRS["sources"] / "main_flat.tex"
    if flat_path.exists():   # what the sub-float / float-number readers leave unsaid on purpose (\ContinuedFloat, ...)
        from src.float_counters import subfloat_notes  # noqa: PLC0415
        notes = notes + subfloat_notes(flat_path.read_text(encoding="utf-8"))

    # a custom float environment (\newfloat, \DeclareFloatingEnvironment, \DeclareCaptionType) whose floats got no
    # number is otherwise only in links.json: say which environment, so a person looks (a note, never a reason)
    links_json = load("links", "links.json")
    for env, u in sorted((((links_json or {}).get("float_numbering") or {}).get("unnumbered_custom_floats") or {}).items()):
        notes.append(f"floats: custom float environment `{env}`"
                     + (f" ({u.get('label')})" if u.get("label") else "")
                     + f": {len(u.get('floats') or [])} float(s) ({', '.join((u.get('floats') or [])[:6])}) got no number, "
                       f"so no label and no link ({str(u.get('why') or '').strip('()')}); see 10_links/links.json float_numbering")

    # PDF words the XML lacks (advisory check, src/pdf_words.py): shown so a person looks, never a reason
    for c in (fid.get("checks", []) if isinstance(fid, dict) else []):
        clusters = (c.get("data") or {}).get("clusters") if c.get("check") == "pdf_words" else None
        if clusters:
            notes.append(f"pdf_words: {len(clusters)} stretch(es) of printed words not found in the XML "
                         f"(PDF pages {', '.join(str(x['page']) for x in clusters[:8])}; e.g. "
                         f"\"{' '.join(clusters[0]['words'][:8])}\"); math, figure text and accents also show here")

    result = {
        "paper_id": pid,
        "status": status,
        "xml_sha256": current,
        "cost_usd_total": spent["usd"],
        "cost": {"total_usd": spent["usd"], "historical_usd": spent["historical_usd"],
                 "historical_corrections_usd": spent.get("corrections_usd", 0.0),
                 "historical_source": spent["historical_source"], "new_calls_usd": spent["new_calls_usd"],
                 "new_calls": spent["calls"], "record": "cost_ledger.jsonl"},
        "reasons": reasons,
        "pmc": None if pmc is None else {"errors": len(pmc.get("errors", [])),
                                         "accepted": len(pmc.get("accepted_errors", [])),
                                         "warnings": len(pmc.get("warnings", []))},
        "integrity": integrity_fields,
        "resolved_calls": resolved_calls,
        "decided_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
    }
    if warnings:
        result["warnings"] = warnings
    if notes:
        result["notes"] = notes
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    parser.add_argument("--stopped", help="stage where the pipeline stopped")
    args = parser.parse_args()
    result = decide(args.paper_id, args.stopped)
    from package import stamp  # noqa: PLC0415
    stamp(args.paper_id, result["status"])
    # written last: a fresh status.json means status.py finished (pipeline.py checks its date)
    write_json(status_file(args.paper_id), result)
    print(f"{result['status']}: {args.paper_id}")
    for r in result["reasons"]:
        print(f"  - {r}")
    for w in result.get("warnings") or []:
        print(f"WARNING: {w}")
    for n in result.get("notes") or []:
        print(f"NOTE: {n}")
    return 0 if result["status"] == "ACCEPTED" else 1


if __name__ == "__main__":
    sys.exit(main())
