#!/usr/bin/env python3
"""The one overview page over every paper in data/output (no model): data/19_overview/index.html.

    python3 -B scripts/overview.py            # also run by pipeline.py (stage overview) and by preview.py

Per paper: status and its reasons, schema validity, PMC style errors / accepted /
warnings, failed fidelity checks, formulas with MathML, figures, references with
DOIs (as printed in the source), model cost, when the preview was built, and links to
the preview (paper name), the XML, the reports and the package zip. Rows that fail
fidelity, schema or PMC are shaded. Read only: it changes nothing else.
"""

from __future__ import annotations

import datetime
import html
import json
import os
import re
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from cost import PRICES_PATH, summarize_logs  # noqa: E402
from src.common import OUTPUT_DIR, OVERVIEW_DIR, STAGE_DIRS, migrate_overview, read_json, rel, stage_dir, status_file, write_text  # noqa: E402


def load(path: Path):
    try:
        return read_json(path)
    except Exception:  # noqa: BLE001
        return None


BASE = Path(os.path.relpath(OUTPUT_DIR, OVERVIEW_DIR)).as_posix()  # links are relative to data/19_overview/index.html


def row(pid: str, prices: dict) -> dict:
    d = OUTPUT_DIR / pid
    st = load(status_file(pid)) or {}
    val = load(d / STAGE_DIRS["validate"] / "validation.json") or {}
    fid = load(d / STAGE_DIRS["fidelity"] / "fidelity.json") or []
    checks = fid if isinstance(fid, list) else fid.get("checks", [])
    xml_path = d / f"{pid}.xml"
    xml = xml_path.read_text(encoding="utf-8") if xml_path.is_file() else ""
    # a script-mark <sup>/<sub> (src/script_marks) is an inline formula of the source
    n_math = (xml.count("<inline-formula") + xml.count("<disp-formula")
              + len(re.findall(r'<su[pb] id="[^"]*inl\d+"', xml)))
    n_mml = len(re.findall(r"<mml:math\b", xml))
    refs = xml.count("<ref ")
    dois = len(re.findall(r'<pub-id pub-id-type="doi"', xml))
    skipped: list[str] = []
    try:
        _steps, usd, skipped = summarize_logs(pid, prices)  # unreadable / unpriced logs are listed, never fatal
    except Exception:  # noqa: BLE001
        usd = None
    pmc = st.get("pmc") or {}
    status = st.get("status", "—")
    from src.common import final_xml_sha256  # noqa: PLC0415
    current = final_xml_sha256(pid)
    if status == "ACCEPTED" and (current is None or ("xml_sha256" in st and st["xml_sha256"] != current)
                                 or (val.get("xml_sha256") not in (None, current))):
        status = "STALE"  # status.json says ACCEPTED but the final XML is gone or changed since
        st = {**st, "reasons": ["status.json is older than the final XML (or the XML is missing): rerun from `validate`"]}
    usd_source = "from call logs" if usd is not None else None
    try:
        from src import ledger  # noqa: PLC0415
        if ledger.ledger_path(pid).exists():
            led = ledger.summary(pid)
            usd = led["usd"]  # cumulative, never reset
            usd_source = ("ledger" if not led["historical_source"] else
                          led["historical_source"] if not led["new_calls_usd"] else f"ledger, incl. {led['historical_source']}")
    except Exception:  # noqa: BLE001
        pass
    return {"id": pid, "status": status, "reasons": st.get("reasons", []), "notes": st.get("notes", []),
            "valid": val.get("valid"), "pmc": pmc,
            "fidelity_failed": [c.get("check") for c in checks if not c.get("ok", True)],
            "math": n_math, "mathml": n_mml, "figs": xml.count("<fig ") + xml.count("<fig>"),
            "groups": xml.count("<fig-group"), "tables": xml.count("<table-wrap>") + xml.count("<table-wrap "),
            "refs": refs, "dois": dois, "usd": usd, "usd_source": usd_source, "cost_skipped": skipped,
            "preview": f"{BASE}/{pid}/{STAGE_DIRS['preview']}/index.html" if (d / STAGE_DIRS["preview"] / "index.html").exists() else None,
            "built": (datetime.datetime.fromtimestamp((d / STAGE_DIRS["preview"] / "index.html").stat().st_mtime).strftime("%Y-%m-%d %H:%M")
                      if (d / STAGE_DIRS["preview"] / "index.html").exists() else ""),
            "links": {k: f"{BASE}/{v}" for k, v in {"fidelity": f"{pid}/{STAGE_DIRS['fidelity']}/fidelity_report.html",
                                         "pmc": f"{pid}/{STAGE_DIRS['pmc_style']}/pmc_style_report.html",
                                         "cost": f"{pid}/{STAGE_DIRS['cost']}/cost_report.html", "zip": f"{pid}/{pid}.zip",
                                         "xml": f"{pid}/{pid}.xml"}.items() if (OUTPUT_DIR / v).exists()}}


def write_overview() -> Path:
    prices = read_json(PRICES_PATH)
    ids = sorted(p.name for p in OUTPUT_DIR.iterdir() if p.is_dir()
                 and ((p / f"{p.name}.xml").exists() or stage_dir(p.name, "assemble", create=False).is_dir())) if OUTPUT_DIR.exists() else []
    rows = [row(pid, prices) for pid in ids]
    e = html.escape
    color = {"ACCEPTED": "#1a7f37", "QUARANTINED": "#b42318", "SOURCE_ERROR": "#9a6700", "STALE": "#9a6700"}
    body = []
    for r in rows:
        pmc = r["pmc"]
        usd = "—" if r["usd"] is None else f"${r['usd']:.4f}"
        bad = r["valid"] is False or bool(r["fidelity_failed"]) or bool(pmc.get("errors"))
        name = f'<a href="{e(r["preview"])}">{e(r["id"])}</a>' if r["preview"] else f"{e(r['id'])} <i>(no preview)</i>"
        links = " · ".join(f'<a href="{e(v)}">{e(k)}</a>' for k, v in r["links"].items())
        body.append(
            f"<tr{' class=bad' if bad else ''}><td><b>{name}</b></td>"
            f"<td style='color:{color.get(r['status'], '#555')}'><b>{e(r['status'])}</b>"
            + (f"<div class=r>{'<br>'.join(e(x) for x in r['reasons'][:6])}</div>" if r["reasons"] else "")
            + (f"<div class=r><i>note:</i> {'<br><i>note:</i> '.join(e(x) for x in r['notes'][:4])}</div>" if r["notes"] else "") + "</td>"
            f"<td>{'✔' if r['valid'] else ('✘' if r['valid'] is False else '—')}</td>"
            f"<td>{pmc.get('errors', '—')} / {pmc.get('accepted', '—')} / {pmc.get('warnings', '—')}</td>"
            f"<td>{e(', '.join(r['fidelity_failed'])) or '—'}</td>"
            f"<td>{r['mathml']}/{r['math']}</td><td>{r['figs']} ({r['groups']} groups)</td><td>{r['tables']}</td>"
            f"<td>{r['dois']}/{r['refs']}</td>"
            f"<td>{usd}" + (f"<div class=r>{e(r['usd_source'])}</div>" if r.get("usd_source") else "")
            + (f"<div class=r>{len(r['cost_skipped'])} call log(s) not priced or unreadable: see the cost report</div>"
               if r.get("cost_skipped") else "") + "</td>"
            f"<td>{e(r['built'])}</td><td>{links}</td></tr>")
    total = sum(r["usd"] or 0 for r in rows)
    ok = sum(r["status"] == "ACCEPTED" for r in rows)
    data = json.dumps(rows).replace("</", "<\\/")  # a "</script>" inside a reason must not end the script
    page = f"""<!doctype html><html><head><meta charset="utf-8"><title>latex-jats: all papers</title>
<style>body{{font-family:system-ui,sans-serif;margin:2rem}}table{{border-collapse:collapse;width:100%}}
td,th{{border-bottom:1px solid #ddd;padding:.45rem .6rem;text-align:left;vertical-align:top;font-size:14px}}
th{{background:#f6f8fa}}tr.bad td{{background:#fff0f0}}.r{{color:#666;font-size:12px;font-weight:normal;max-width:28rem}}</style></head><body>
<h1>latex-jats — all papers</h1>
<p>Paper name opens its preview (JATS beside the arXiv PDF). {len(rows)} papers · {ok} accepted · {len(rows) - ok} not accepted · model cost ${total:.4f}</p>
<table><tr><th>paper</th><th>status</th><th>schema</th><th>PMC err / accepted / warn</th><th>fidelity failed</th>
<th>MathML</th><th>figures</th><th>tables</th><th>DOIs / refs</th><th>cost</th><th>preview built (local time)</th><th>open</th></tr>
{''.join(body)}</table><script>window.DATA={data}</script></body></html>"""
    migrate_overview(OVERVIEW_DIR)  # data/19_overview (before 2026-12-14) -> data/19_overview
    out = OVERVIEW_DIR / "index.html"
    write_text(out, page)
    for old in (OUTPUT_DIR / "dashboard.html", OUTPUT_DIR / "index.html"):  # former overview locations
        if old.exists():
            old.unlink()
    print(f"OK: {len(rows)} papers, {ok} accepted, ${total:.4f} -> {rel(out)}")
    return out


def main() -> int:
    write_overview()
    return 0


if __name__ == "__main__":
    sys.exit(main())
