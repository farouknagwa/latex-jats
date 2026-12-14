#!/usr/bin/env python3
"""Price the model calls of a paper (or of every paper) from its call logs.

    python3 -B scripts/cost.py 2609.38199v1
    python3 -B scripts/cost.py --all

Rates come from scripts/prices.json (same table and rule as NovaStax):
    uncached input × input rate + cached input × cached rate
    + (output + thinking) × output rate
chosen by the call's timestamp. Rejected attempts are paid too and are shown.
Batch-API rates (prices.json "batch_periods") apply only to a call whose log says
"batch_api": true, i.e. a real Batch-API request. The tool sends none today. The old
"batch" field of references logs is the chunk number (now "refs_chunk"), never a flag.

A call log that cannot be read (cut by a kill) or priced (a model or date prices.json does not
cover) is skipped, counted and named in the report; it never stops the report.

Output: data/output/<paper_id>/17_cost/cost_report.html
"""

from __future__ import annotations

import argparse
import html
import sys
from collections import defaultdict
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from src.common import OUTPUT_DIR, PRICES_PATH, paper_dir, read_call_logs, read_json, rel, stage_dir, write_text  # noqa: E402

# Old ledger / call-log rows keep step "macros". Read-only: never rewritten.
LEGACY_STEPS = {"macros": ("03_macros", "macros.json")}


def step_label(step: str) -> str:
    return "macros (before latex_digest)" if step in LEGACY_STEPS else step


class PriceMissing(ValueError):
    """prices.json has no rate for this model, or none covering the call's date."""


def rate_for(prices: dict, model: str, timestamp: str, batch: bool) -> dict:
    entry = prices["models"].get(model)
    if entry is None:
        raise PriceMissing(f"no price for model {model!r} in {rel(PRICES_PATH)}")
    day = timestamp[:10]
    for period in entry.get("batch_periods" if batch else "periods", []):
        if period["effective_from"] <= day and (not period.get("effective_to") or day <= period["effective_to"]):
            return period
    raise PriceMissing(f"no {model} rate covering {day} in {rel(PRICES_PATH)}")


def is_batch_api(call: dict) -> bool:
    """True only for an explicitly flagged real Batch-API call ("batch_api": true).

    Not the "batch" field: references.py stored its chunk number there (1, 2, ...), which the
    old rule bool(call.get("batch")) mistook for a Batch-API flag and priced at half rate."""
    return call.get("batch_api") is True


def call_cost(prices: dict, call: dict) -> float:
    return _priced(prices, call, is_batch_api(call))


def legacy_call_cost(prices: dict, call: dict) -> float:
    """The price the old rule gave (any truthy "batch" = Batch API); used only to size corrections."""
    return _priced(prices, call, is_batch_api(call) or bool(call.get("batch")))


def _priced(prices: dict, call: dict, batch: bool) -> float:
    usage = call.get("usage") or {}
    if not usage:
        return 0.0
    rate = rate_for(prices, call["model"], call["timestamp"], batch)
    cached = usage.get("cached_input_tokens", 0) or 0
    uncached = (usage.get("input_tokens", 0) or 0) - cached
    out = (usage.get("output_tokens", 0) or 0) + (usage.get("thinking_tokens", 0) or 0)
    return (uncached * rate["input_per_million"] + cached * rate.get("cached_input_per_million", rate["input_per_million"])
            + out * rate["output_per_million"]) / 1e6


def summarize(pid: str, prices: dict) -> tuple[dict, float]:
    steps, total, _skipped = summarize_logs(pid, prices)
    return steps, total


def summarize_logs(pid: str, prices: dict) -> tuple[dict, float, list[str]]:
    """(per-step rows, total usd, skipped): `skipped` names each call log that could not be read
    or priced (it is not in the total)."""
    steps = defaultdict(lambda: {"calls": 0, "rejected": 0, "input": 0, "thinking": 0, "output": 0, "usd": 0.0, "seconds": 0.0})
    total = 0.0
    calls, unreadable = read_call_logs(paper_dir(pid) / "00_api_call_logs")
    skipped = [f"{p.parent.name}: call.json unreadable (cut by a kill?)" for p in unreadable]
    for path, call in calls:
        try:
            cost = call_cost(prices, call)
        except (PriceMissing, KeyError, TypeError) as error:
            skipped.append(f"{path.parent.name}: not priced ({error})")
            continue
        row = steps[call.get("step", "?")]
        usage = call.get("usage") or {}
        row["calls"] += 1
        row["rejected"] += call.get("status") != "success"
        row["input"] += usage.get("input_tokens", 0) or 0
        row["thinking"] += usage.get("thinking_tokens", 0) or 0
        row["output"] += usage.get("output_tokens", 0) or 0
        row["usd"] += cost
        row["seconds"] += call.get("duration_seconds", 0) or 0
        total += cost
    return dict(steps), total, skipped


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id", nargs="?")
    parser.add_argument("--all", action="store_true", help="every paper under data/output")
    args = parser.parse_args()
    prices = read_json(PRICES_PATH)
    ids = sorted(p.name for p in OUTPUT_DIR.iterdir() if (p / "00_api_call_logs").is_dir()) if args.all else [args.paper_id]
    if not ids or ids == [None]:
        parser.error("give a paper_id or --all")
    grand = 0.0
    for pid in ids:
        steps, total, skipped = summarize_logs(pid, prices)
        from src import ledger  # noqa: PLC0415
        ledger.seed_if_missing(pid)  # old call logs, no ledger yet: record them as historical cost
        from src import runlog  # noqa: PLC0415
        runlog.correct_history(pid)  # runs once priced by the old batch rule get an appended correction line
        led = ledger.summary(pid)
        grand += total
        cap = f"cap ${led['cap_usd']:.2f}" if led.get("cap_usd") is not None else f"cap invalid: {led.get('cap_error')}"
        print(f"{pid}: ${total:.4f} in the surviving call logs; ${led['usd']:.4f} cumulative (cost_ledger.jsonl, "
              f"{cap}" + (f"; {led['lost_calls']} interrupted call(s) estimated at ${led['lost_usd']:.4f}"
                          if led['lost_calls'] else "") + ")")
        for s in skipped:
            print(f"  WARNING: call log skipped, not in the total: {s}")
        for step, r in steps.items():
            label = step_label(step)
            print(f"  {label:14s} {r['calls']:3d} calls ({r['rejected']} rejected)  in {r['input']:8d}  think {r['thinking']:7d}  "
                  f"out {r['output']:7d}  ${r['usd']:.4f}  {r['seconds']:.0f}s")
        rows = "".join(
            f"<tr><td>{html.escape(step_label(s))}</td><td>{r['calls']}</td><td>{r['rejected']}</td><td>{r['input']:,}</td>"
            f"<td>{r['thinking']:,}</td><td>{r['output']:,}</td><td>${r['usd']:.4f}</td><td>{r['seconds']:.0f}s</td></tr>"
            for s, r in steps.items())
        skipped_html = (f"<p><b>{len(skipped)} call log(s) skipped, not in the total:</b></p><ul>"
                        + "".join(f"<li>{html.escape(s)}</li>" for s in skipped) + "</ul>") if skipped else ""
        cap_html = (f"${led['cap_usd']:.2f} cap" if led.get("cap_usd") is not None
                    else f"cap (invalid: {html.escape(str(led.get('cap_error')))})")
        write_text(stage_dir(pid, "cost") / "cost_report.html", f"""<!doctype html><html><head><meta charset="utf-8">
<title>Cost {html.escape(pid)}</title><style>body{{font-family:system-ui,sans-serif;max-width:900px;margin:2rem auto}}
td,th{{border-bottom:1px solid #ddd;padding:.4rem .6rem;text-align:right}}td:first-child,th:first-child{{text-align:left}}</style></head>
<body><h1>Model cost — {html.escape(pid)}</h1><p>Cumulative spend on this paper (cost_ledger.jsonl, every attempt incl. killed runs; never reset by the tool): <b>${led['usd']:.4f}</b> of the {cap_html}{f" (historical ${led['historical_usd']:.4f} {html.escape(led['historical_source'])}; new calls ${led['new_calls_usd']:.4f})" if led['historical_source'] else ""}.</p><p>Calls in the current call logs: <b>${total:.4f}</b> (prices: {html.escape(rel(PRICES_PATH))}, checked {html.escape(prices.get('checked_on', '?'))})</p>
<table><tr><th>step</th><th>calls</th><th>rejected</th><th>input</th><th>thinking</th><th>output</th><th>USD</th><th>time</th></tr>{rows}</table>{skipped_html}</body></html>""")
    if len(ids) > 1:
        print(f"ALL PAPERS: ${grand:.4f}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
