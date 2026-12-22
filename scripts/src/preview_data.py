"""Data for the `preview` page: status badges and review overlays.

Read-only: reads stage outputs, returns JSON-serialisable dicts, writes nothing.
Hrefs are relative to data/output/<pid>/18_preview/index.html.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from .common import PRICES_PATH, paper_dir, stage_dir


def _load(path: Path):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def local(el) -> str:
    from lxml import etree
    return etree.QName(el).localname if isinstance(el.tag, str) else ""


# ---------------------------------------------------------------- status
def status(pid: str) -> dict:
    pdir = paper_dir(pid)
    out: dict = {}
    fid = _load(stage_dir(pid, "fidelity", create=False) / "fidelity.json")
    if fid is None:
        out["fidelity"] = {"missing": True}
    else:
        checks = [{"check": c["check"], "ok": bool(c["ok"]), "detail": c.get("detail", "")} for c in fid.get("checks", [])]
        out["fidelity"] = {"passed": bool(fid.get("passed")), "failed_checks": [c["check"] for c in checks if not c["ok"]],
                           "checks": checks, "href": "../13_fidelity/fidelity_report.html"}
    val = _load(stage_dir(pid, "validate", create=False) / "validation.json")
    if val is None:
        out["schema"] = {"missing": True}
    else:
        rounds = val.get("rounds") or [{}]
        out["schema"] = {"valid": bool(val.get("valid")), "errors": int(rounds[-1].get("errors", 0) or 0),
                         "href": "../12_validate/validation.json"}
    pmc = _load(stage_dir(pid, "pmc_style", create=False) / "pmc_style.json")
    if pmc is None:
        out["pmc"] = {"missing": True}
    else:
        out["pmc"] = {"errors": len(pmc.get("errors", [])), "accepted": len(pmc.get("accepted_errors", [])),
                      "warnings": len(pmc.get("warnings", [])), "version": pmc.get("checker_version", ""),
                      "href": "../14_pmc_style/pmc_style_report.html"}
    out["cost"] = {"usd": None, "href": "../17_cost/cost_report.html"}
    if any((pdir / "00_api_call_logs").glob("*/call.json")):
        try:
            import cost  # scripts/cost.py (read-only use of its summarize())
            _steps, total = cost.summarize(pid, json.loads(PRICES_PATH.read_text(encoding="utf-8")))
            out["cost"]["usd"] = round(total, 4)
        except (Exception, SystemExit) as error:  # noqa: BLE001
            out["cost"]["error"] = str(error)
    out["cost"]["has_report"] = (stage_dir(pid, "cost", create=False) / "cost_report.html").exists()
    return out


# ---------------------------------------------------------------- review
EXPECT = {"bibr": {"ref"}, "fig": {"fig", "fig-group"}, "table": {"table-wrap", "table-wrap-group"}, "disp-formula": {"disp-formula"},
          "sec": {"sec", "app"}, "app": {"app"}, "fn": {"fn"}, "table-fn": {"fn"}, "aff": {"aff"},
          "author-notes": {"author-notes", "fn"}, "supplementary-material": {"supplementary-material"},
          "list": {"list", "list-item"}}
PREFIX = {"fig": {"fig"}, "tab": {"table", "table-wrap", "table-wrap-group"}, "sec": {"sec", "app"}, "eq": {"disp-formula"},
          "app": {"app", "sec"}}


def review(pid: str, root, blocks: dict) -> dict:
    items: list[dict] = []
    ids = {e.get("id"): local(e) for e in root.iter() if isinstance(e.tag, str) and e.get("id")}

    def add(id_, kind, title, detail="", severity="red"):
        items.append({"id": id_, "kind": kind, "severity": severity, "title": title, "detail": detail})

    fid = _load(stage_dir(pid, "fidelity", create=False) / "fidelity.json") or {}
    for c in fid.get("checks", []):
        if not c.get("ok"):
            add(None, "fidelity", f"fidelity check failed: {c['check']}", c.get("detail", ""))
        data = c.get("data") or {}
        if c["check"] == "formulas":
            for x in data.get("absent", []) + data.get("changed", []):
                tid = _token_to_id(x) if isinstance(x, str) else None
                add(tid if tid in ids else None, "fidelity", "formula absent/changed", json.dumps(x, ensure_ascii=False)[:500])
        if c["check"] == "raw":
            for x in data.get("problems", []):
                add(None, "fidelity", "walker problem", json.dumps(x, ensure_ascii=False)[:500])
        if c["check"] == "printed":
            for x in data.get("not_found", []):
                num = x.split(" ", 1)[-1].strip()
                hit = None
                for e in root.iter("disp-formula", "fig", "fig-group", "table-wrap", "table-wrap-group", "sec", "app"):
                    lab = e.find("label")
                    if lab is not None and "".join(lab.itertext()).strip() in (num, x) and e.get("id"):
                        hit = e.get("id")
                        break
                add(hit, "fidelity", "printed number not found in the arXiv PDF", x)
        if c["check"] == "words" and data.get("missing"):
            add(None, "fidelity", "source words missing from the JATS", ", ".join(f"{w}×{n}" for w, n in data["missing"].items())[:2000])
    if fid.get("excused"):
        add(None, "excused", f"{len(fid['excused'])} excused text pieces",
            "\n".join(f"[{x.get('stage')}] {x.get('text')!r}: {x.get('reason')}" for x in fid["excused"]), "info")
    if fid.get("dropped_layout"):
        add(None, "dropped", f"{len(fid['dropped_layout'])} dropped layout commands", "\n".join(fid["dropped_layout"]), "info")

    # cross-references
    for xid, x in (blocks.get("_xrefs") or {}).items():
        for rid in (x["rid"] or "").split():
            if rid not in ids:
                add(xid, "xref", "unresolved cross-reference", f"rid={rid} (ref-type={x['ref_type']}) has no target")
            elif x["ref_type"] in EXPECT and ids[rid] not in EXPECT[x["ref_type"]]:
                add(xid, "xref", "cross-reference type mismatch",
                    f"ref-type={x['ref_type']} but target {rid} is <{ids[rid]}>")
    walk = _load(stage_dir(pid, "body", create=False) / "walk_report.json") or {}
    xrefs_by_rid: dict = {}
    for xid, x in (blocks.get("_xrefs") or {}).items():
        for rid in (x["rid"] or "").split():
            xrefs_by_rid.setdefault(rid, []).append(xid)
    for key, lab in (walk.get("labels") or {}).items():
        m = re.match(r"(fig|tab|sec|eq|app):", key)
        if m and lab.get("type") not in PREFIX[m.group(1)]:
            detail = f"\\label{{{key}}} points to <{lab.get('type')}> {lab.get('id')}"
            add(lab.get("id") if lab.get("id") in ids else None, "xref", "label prefix differs from target type", detail)
            for xid in xrefs_by_rid.get(lab.get("id"), []):
                add(xid, "xref", "link to a target whose label prefix differs from its type", detail)
    links = _load(stage_dir(pid, "links", create=False) / "links.json") or {}
    for key, target in (links.get("decisions") or {}).items():
        add(target if target in ids else None, "link-decision", "link target chosen by the model", f"{key} → {target}")
        for xid in xrefs_by_rid.get(target, []):
            add(xid, "link-decision", "link chosen by the model", f"{key} → {target}")
    if links.get("ambiguous_equations"):
        add(None, "link-decision", f"{links['ambiguous_equations']} ambiguous equation reference(s)",
            "see 10_links/links.json", "red")

    for name in sorted(set(blocks.get("_unknown") or [])):
        add(None, "render", f"element <{name}> shown without special formatting",
            f"{(blocks.get('_unknown') or []).count(name)} occurrence(s)")
    for tid in blocks.get("_tex_only") or []:
        add(tid, "render", "formula has tex-math only (no MathML)")
    for href in blocks.get("_missing_images") or []:
        add(None, "render", "image file missing", href)
    summary = {"red": sum(1 for i in items if i["severity"] == "red"),
               "info": sum(1 for i in items if i["severity"] != "red"),
               "on_text": sum(1 for i in items if i["id"] and i["severity"] == "red")}
    return {"items": items, "summary": summary}


def _token_to_id(token: str) -> str | None:
    m = re.match(r"XJATS(DISP|INL)(\d+)X$", token or "")
    return f"{'disp' if m.group(1) == 'DISP' else 'inl'}{m.group(2)}" if m else None
