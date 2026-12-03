"""Run history that survives call-log clearing.

Each pipeline run appends one line (JSON) to data/output/<id>/run_history.jsonl
and to data/output/run_history.jsonl (respects LATEX_JATS_OUTPUT): when, which stages, how long, final status, and
the cost of the model calls made in this run only (call logs whose timestamp is
at or after the run start). Logs reused from cached stages are not counted.

Lines are only ever appended. A run priced by the old batch rule (references chunk numbers in
the "batch" field read as Batch-API calls) gets one extra line, "event": "cost_correction",
with the same "started" (so per-run sums include it), "usd" = the missing
difference, "corrects_started" naming the run, "stages": [] and "seconds": 0.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from . import common
from .common import PRICES_PATH, paper_dir, read_call_logs, read_json


def run_cost(pid: str, since: datetime) -> dict:
    """Cost of the call logs dated at or after `since`. A log that cannot be read (cut by a kill)
    or priced is not counted and is named in "skipped_logs"."""
    import cost  # scripts/cost.py (scripts/ is on sys.path)
    prices = read_json(PRICES_PATH)
    steps: dict[str, dict] = {}
    calls, unreadable = read_call_logs(paper_dir(pid) / "00_api_call_logs")
    skipped = [f"{p.parent.name}: call.json unreadable" for p in unreadable]
    for path, call in calls:
        try:
            if _ts(call["timestamp"]) < since:
                continue
            usd = cost.call_cost(prices, call)
        except (KeyError, ValueError, TypeError) as error:  # cost.PriceMissing is a ValueError
            skipped.append(f"{path.parent.name}: not priced ({error})")
            continue
        row = steps.setdefault(call.get("step", "?"), {"calls": 0, "rejected": 0, "usd": 0.0})
        row["calls"] += 1
        row["rejected"] += call.get("status") != "success"
        row["usd"] += usd
    for row in steps.values():
        row["usd"] = round(row["usd"], 4)
    out = {"steps": steps, "usd": round(sum(r["usd"] for r in steps.values()), 4)}
    if skipped:
        out["skipped_logs"] = skipped
    return out


def record(pid: str, started: datetime, stages: list[str], seconds: float, status: str | None,
           stopped: str | None, argv: list[str]) -> dict:
    entry = {"paper_id": pid, "started": started.isoformat(timespec="seconds"),
             "seconds": round(seconds), "stages": stages, "stopped_at": stopped,
             "status": status, "args": argv, **run_cost(pid, started)}
    try:  # cumulative spend for the paper so far (never reset by the tool), see src/ledger.py
        from .ledger import total_usd  # noqa: PLC0415
        entry["paper_total_usd"] = total_usd(pid)
    except Exception:  # noqa: BLE001 - history must never break a run
        pass
    line = json.dumps(entry, ensure_ascii=False) + "\n"
    for path in (paper_dir(pid) / "run_history.jsonl", common.OUTPUT_DIR / "run_history.jsonl"):
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as f:
            f.write(line)
    return entry


def _ts(value: str) -> datetime:
    t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def correct_history(pid: str) -> list[dict]:
    """Append a cost_correction line for each run whose recorded usd used the old batch rule (idempotent).

    The run's calls are the call logs dated from its start to its end (start + seconds + 60 s,
    capped at the next run's start). Only surviving logs can be repriced; runs whose logs were
    cleared keep their line as written, and so does a run whose recorded usd the old rule does not
    reproduce from these logs. Written to the paper's and the global run_history."""
    import cost  # scripts/cost.py (scripts/ is on sys.path)
    path = paper_dir(pid) / "run_history.jsonl"
    if not path.exists():
        return []
    lines = []
    for raw in path.read_text(encoding="utf-8").splitlines():
        try:
            lines.append(json.loads(raw))
        except json.JSONDecodeError:
            continue
    fixed = {r.get("corrects_started") for r in lines if r.get("event") == "cost_correction"}
    runs = sorted((r for r in lines if not r.get("event") and r.get("started")), key=lambda r: _ts(r["started"]))
    if not runs or all(r["started"] in fixed for r in runs):
        return []
    prices = read_json(PRICES_PATH)
    calls = []
    for _p, call in read_call_logs(paper_dir(pid) / "00_api_call_logs")[0]:
        try:
            calls.append((_ts(call["timestamp"]), call))
        except (KeyError, ValueError, TypeError):
            continue
    added = []
    for i, run in enumerate(runs):
        if run["started"] in fixed:
            continue
        start = _ts(run["started"])
        end = start + timedelta(seconds=float(run.get("seconds") or 0) + 60)
        if i + 1 < len(runs):
            end = min(end, _ts(runs[i + 1]["started"]))
        steps: dict[str, float] = {}
        old_rule = 0.0
        for ts, call in calls:
            if start <= ts < end:
                try:
                    legacy = cost.legacy_call_cost(prices, call)
                    d = cost.call_cost(prices, call) - legacy
                except (KeyError, ValueError, TypeError):  # an unpriced log cannot be repriced
                    continue
                old_rule += legacy
                if d > 1e-12:
                    steps[call["step"]] = steps.get(call["step"], 0.0) + d
        delta = round(sum(steps.values()), 4)
        # only when these logs are exactly what the run recorded (old rule reproduces its usd);
        # otherwise (logs cleared, written after a kill, ...) the line is left as written
        if delta <= 0 or abs(old_rule - float(run.get("usd") or 0)) > 0.0005:
            continue
        entry = {"paper_id": pid, "started": run["started"], "event": "cost_correction", "kind": "batch_rate_fix",
                 "corrects_started": run["started"], "seconds": 0, "stages": [], "status": None,
                 "usd": delta, "steps": {k: {"usd": round(v, 4)} for k, v in sorted(steps.items())},
                 "recorded_usd": run.get("usd"), "corrected_usd": round(float(run.get("usd") or 0) + delta, 4),
                 "corrected_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                 "note": "references calls were priced at Batch-API rates (chunk number in \"batch\"); "
                         "this line adds the difference, the run line is left as written"}
        line = json.dumps(entry, ensure_ascii=False) + "\n"
        for target in (path, common.OUTPUT_DIR / "run_history.jsonl"):
            with open(target, "a", encoding="utf-8") as f:
                f.write(line)
        added.append(entry)
    return added
