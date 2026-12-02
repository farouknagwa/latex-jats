"""Per-paper cost ledger: every model call attempt, append-only, never reset by the tool.

    data/output/<id>/cost_ledger.jsonl

One JSON line per event:
  {"event": "start", ...}   written BEFORE a request is sent (call_id, attempt, step, item,
                            model, est_input_tokens). A start with no matching "done" is a call
                            whose run was killed or crashed mid-request: it is charged at an
                            estimate (input estimate + ESTIMATED_LOST_OUTPUT tokens), so an
                            interrupted run is never free in the books.
  {"event": "done", ...}    after the reply (or error): usage tokens and usd, also for
                            rejected attempts (they are paid too).
  {"event": "seed", ...}    once, when a paper that already has call logs or run history
                            gets its first ledger: the historical cost known so far, marked by
                            its "source": "from call logs" (priced from 00_api_call_logs) or,
                            when no call logs survive, "from run_history".
  {"event": "correction", ...} appended (never a rewrite) when a seed was priced by an older,
                            wrong rule: "kind": "batch_rate_fix" adds what the seed missed
                            because references chunk numbers ("batch": n) were priced at
                            Batch-API rates. Its "usd" is the difference; "seed_at" names the seed.

Nothing in the tool deletes or rewrites this file (clear_logs removes call-log folders,
never the ledger). To start a paper's spending from zero, delete the file by hand.

The per-paper budget cap (config.json budget.max_usd_per_paper, default 2.00; override with
LATEX_JATS_MAX_USD_PER_PAPER or `pipeline.py --max-usd`) is checked before every attempt:
when the ledger total has reached it, the call is refused (BudgetExceeded) and nothing is sent.
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

from .common import PRICES_PATH, paper_dir, read_json
from .config import CONFIG

LEDGER_NAME = "cost_ledger.jsonl"
DEFAULT_CAP = 2.00
# seeds written under this rule are already right; older seeds (no "pricing") get a correction line
PRICING_RULE = "batch_api flag only (2026-11-01)"
ESTIMATED_LOST_OUTPUT = 4000  # tokens charged for a request whose reply was never recorded
_lock = threading.Lock()


def ledger_path(pid: str) -> Path:
    return paper_dir(pid) / LEDGER_NAME


def cap_usd() -> float:
    env = os.environ.get("LATEX_JATS_MAX_USD_PER_PAPER", "").strip()
    if env:
        return float(env)
    return float((CONFIG.get("budget") or {}).get("max_usd_per_paper", DEFAULT_CAP))


def _prices() -> dict:
    return read_json(PRICES_PATH)


def _cost_module():
    import sys  # noqa: PLC0415
    scripts = str(Path(__file__).resolve().parent.parent)
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    import cost  # noqa: PLC0415  scripts/cost.py
    return cost


def usd_for(call: dict, prices: dict | None = None) -> float:
    """Cost of one call record (model, timestamp, usage) by scripts/prices.json."""
    return _cost_module().call_cost(prices or _prices(), call)


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def append(pid: str, entry: dict) -> None:
    path = ledger_path(pid)
    path.parent.mkdir(parents=True, exist_ok=True)
    rid = run_id()
    if rid and "run_id" not in entry:
        entry = {**entry, "run_id": rid}
    line = json.dumps({"at": _now(), **entry}, ensure_ascii=False) + "\n"
    with _lock:
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            try:
                import fcntl  # noqa: PLC0415 - POSIX: front and references write from two processes
                fcntl.flock(fd, fcntl.LOCK_EX)
            except ImportError:
                pass
            os.write(fd, line.encode("utf-8"))
        finally:
            os.close(fd)


def entries(pid: str) -> list[dict]:
    path = ledger_path(pid)
    if not path.exists():
        return []
    out = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line:
            try:
                out.append(json.loads(line))
            except json.JSONDecodeError:
                continue  # a line cut by a kill mid-write: the start/done pairing still holds
    return out


def lost_estimate(start: dict, prices: dict | None = None) -> float:
    call = {"model": start.get("model", ""), "timestamp": start.get("at", _now()),
            "usage": {"input_tokens": int(start.get("est_input_tokens") or 0),
                      "output_tokens": ESTIMATED_LOST_OUTPUT}}
    try:
        return usd_for(call, prices)
    except SystemExit:  # unknown model in prices.json
        return 0.0


def summary(pid: str) -> dict:
    """{"usd": total, "calls": n, "lost": n starts with no done, "seed_usd": .., "by_step": {..}}"""
    prices = None
    rows = entries(pid)
    done = {(r.get("call_id"), r.get("attempt")) for r in rows if r.get("event") == "done"}
    total = seed = lost_usd = corr = 0.0
    lost = calls = 0
    sources: list[str] = []
    by_step: dict[str, float] = {}
    for r in rows:
        ev = r.get("event")
        if ev == "seed":
            seed += float(r.get("usd") or 0)
            src = r.get("source") or "seed (larger of run_history and call logs)"
            if src not in sources:
                sources.append(src)
        elif ev == "correction":
            corr += float(r.get("usd") or 0)
        elif ev == "done":
            calls += 1
            u = float(r.get("usd") or 0)
            total += u
            by_step[r.get("step", "?")] = by_step.get(r.get("step", "?"), 0.0) + u
        elif ev == "start" and (r.get("call_id"), r.get("attempt")) not in done:
            prices = prices or _prices()
            u = lost_estimate(r, prices)
            lost += 1
            lost_usd += u
            by_step[r.get("step", "?")] = by_step.get(r.get("step", "?"), 0.0) + u
    usd = total + seed + corr + lost_usd
    return {"usd": round(usd, 4), "calls": calls, "lost_calls": lost, "lost_usd": round(lost_usd, 4),
            "seed_usd": round(seed, 4), "corrections_usd": round(corr, 4), "historical_usd": round(seed + corr, 4),
            "historical_source": "; ".join(sources) or None, "new_calls_usd": round(total + lost_usd, 4),
            "by_step": {k: round(v, 4) for k, v in sorted(by_step.items())},
            "cap_usd": cap_usd()}


def total_usd(pid: str) -> float:
    return summary(pid)["usd"]


def seed_if_missing(pid: str) -> None:
    """First ledger for a paper that already spent money: record what is known (lower bound)."""
    if ledger_path(pid).exists():
        correct_seed_pricing(pid)
        return
    out = paper_dir(pid)
    hist = out / "run_history.jsonl"
    hist_usd = 0.0
    if hist.exists():
        for line in hist.read_text(encoding="utf-8").splitlines():
            try:
                hist_usd += float(json.loads(line).get("usd") or 0)
            except (json.JSONDecodeError, ValueError):
                continue
    logs_usd = 0.0
    n_logs = 0
    logs = out / "00_api_call_logs"
    if logs.is_dir():
        prices = _prices()
        for path in logs.glob("*/call.json"):
            try:
                logs_usd += usd_for(json.loads(path.read_text(encoding="utf-8")), prices)
                n_logs += 1
            except Exception:  # noqa: BLE001 - a broken old log must not block the ledger
                continue
    if hist_usd or logs_usd:
        # the call logs are priced call by call, so they are the record; run_history is the
        # fallback only when no call log survives (its sums can include cleared or repeated runs)
        source = "from call logs" if logs_usd else "from run_history"
        append(pid, {"event": "seed", "historical": True, "source": source,
                     "usd": round(logs_usd if logs_usd else hist_usd, 6),
                     "calls": n_logs, "run_history_usd": round(hist_usd, 6), "call_logs_usd": round(logs_usd, 6),
                     "pricing": PRICING_RULE,
                     "note": f"historical cost spent before the ledger existed ({source})"})


def _ts(value: str) -> datetime:
    t = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    return t if t.tzinfo else t.replace(tzinfo=timezone.utc)


def correct_seed_pricing(pid: str) -> list[dict]:
    """Append one "correction" line per seed priced by the old batch rule (idempotent).

    A seed "from call logs" written before PRICING_RULE priced every log with a truthy "batch"
    field at Batch-API rates; references logs carry their chunk number there. The correction is
    the sum over the call logs that existed at seed time (timestamp <= seed "at") of
    true price - old price. Nothing is rewritten; a zero difference appends nothing."""
    rows = entries(pid)
    done_for = {r.get("seed_at") for r in rows if r.get("event") == "correction" and r.get("kind") == "batch_rate_fix"}
    todo = [r for r in rows if r.get("event") == "seed" and not r.get("pricing")
            and r.get("source") == "from call logs" and r.get("at") not in done_for]
    if not todo:
        return []
    logs = paper_dir(pid) / "00_api_call_logs"
    calls = []
    for path in sorted(logs.glob("*/call.json")) if logs.is_dir() else []:
        try:
            calls.append(json.loads(path.read_text(encoding="utf-8")))
        except Exception:  # noqa: BLE001 - a broken old log is skipped, as in the seed
            continue
    prices = _prices()
    cost = _cost_module()
    added = []
    for seed in todo:
        at = _ts(seed["at"])
        n = 0
        old = new = 0.0
        for call in calls:
            try:
                if _ts(call["timestamp"]) > at:
                    continue
                o, t = cost.legacy_call_cost(prices, call), cost.call_cost(prices, call)
            except (KeyError, ValueError, SystemExit):
                continue
            old += o
            new += t
            if abs(t - o) > 1e-12:
                n += 1
        delta = new - old
        if round(delta, 6) <= 0:
            continue
        entry = {"event": "correction", "historical": True, "kind": "batch_rate_fix", "source": "from call logs",
                 "seed_at": seed["at"], "usd": round(delta, 6), "seed_usd": seed.get("usd"),
                 "call_logs_usd_old_rule": round(old, 6), "call_logs_usd": round(new, 6), "calls_repriced": n,
                 "pricing": PRICING_RULE,
                 "note": ("the seed priced references calls at Batch-API rates because their chunk number sat in "
                          "the \"batch\" field; this line adds the difference (seed line left as written)")}
        append(pid, entry)
        added.append(entry)
    return added


class BudgetExceeded(RuntimeError):
    pass


DEFAULT_PAPER_RUN_CAP = 0.80
DEFAULT_RUN_CAP = 5.00


def run_id() -> str | None:
    return os.environ.get("LATEX_JATS_RUN_ID", "").strip() or None


def paper_run_cap_usd() -> float | None:
    """Per-paper cap for THIS run (None = unset / not enforcing the paid-regate key)."""
    env = os.environ.get("LATEX_JATS_MAX_USD_PER_PAPER_RUN", "").strip()
    if env:
        return float(env)
    bud = CONFIG.get("budget") or {}
    if "max_usd_per_paper_run" in bud:
        return float(bud["max_usd_per_paper_run"])
    return None


def run_cap_usd() -> float | None:
    """Run-wide cap across all papers (None = unset)."""
    env = os.environ.get("LATEX_JATS_MAX_USD_RUN", "").strip()
    if env:
        return float(env)
    bud = CONFIG.get("budget") or {}
    if "max_usd_run" in bud:
        return float(bud["max_usd_run"])
    return None


def spend_report_dir() -> Path:
    """data/spend/<date>/ inside the project, or LATEX_JATS_SPEND_DIR."""
    env = os.environ.get("LATEX_JATS_SPEND_DIR", "").strip()
    if env:
        return Path(env)
    from .common import PROJECT_ROOT
    from datetime import date
    return PROJECT_ROOT / "data" / "spend" / date.today().isoformat()


def spend_report_path() -> Path:
    return spend_report_dir() / "spend_report.jsonl"


def run_spend_from_ledger(pid: str, rid: str | None = None) -> float:
    """USD spent on this paper during the current run_id (from cost_ledger.jsonl done lines)."""
    rid = rid or run_id()
    if not rid:
        return 0.0
    total = 0.0
    for row in entries(pid):
        if row.get("event") == "done" and row.get("run_id") == rid:
            total += float(row.get("usd") or 0.0)
    return total


def run_total_usd(rid: str | None = None) -> float:
    """Sum of usd in spend_report.jsonl for this run_id (file-locked read)."""
    rid = rid or run_id()
    path = spend_report_path()
    if not rid or not path.exists():
        return 0.0
    total = 0.0
    try:
        import fcntl
    except ImportError:
        fcntl = None  # type: ignore
    with open(path, "r", encoding="utf-8") as fh:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_SH)
        try:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    row = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if row.get("run_id") == rid:
                    total += float(row.get("usd") or 0.0)
        finally:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    return total


def append_spend_report(entry: dict) -> None:
    """Append one paid-call line under an exclusive flock; also refresh spend_report.md."""
    path = spend_report_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"at": _now(), **entry}, ensure_ascii=False) + "\n"
    try:
        import fcntl
    except ImportError:
        fcntl = None  # type: ignore
    with open(path, "a", encoding="utf-8") as fh:
        if fcntl is not None:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        try:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())
        finally:
            if fcntl is not None:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
    try:
        write_spend_report_md()
    except Exception:  # noqa: BLE001 - never fail the call on report rendering
        pass


def write_spend_report_md() -> Path:
    """Render spend_report.md from jsonl (written even on BudgetExceeded stop)."""
    path = spend_report_path()
    md = path.with_suffix(".md")
    rows = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rows.append(json.loads(line))
            except json.JSONDecodeError:
                continue
    rid = run_id() or "(no run_id)"
    total = sum(float(r.get("usd") or 0) for r in rows if (not run_id() or r.get("run_id") == run_id()))
    lines = [
        f"# Spend report — run `{rid}`",
        "",
        f"Total USD (this run): **${total:.4f}** / cap ${run_cap_usd() or 0:.2f}",
        "",
        "| paper | stage | batch | attempt | reason | projected | usd | tokens |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for r in rows:
        if run_id() and r.get("run_id") != run_id():
            continue
        lines.append(
            f"| {r.get('paper','')} | {r.get('stage','')} | {r.get('batch','')} | "
            f"{r.get('attempt','')} | {r.get('reason','')} | "
            f"{r.get('projected_usd',0):.4f} | {r.get('usd',0):.4f} | {r.get('tokens','')} |"
        )
    md.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return md


def project_call_usd(model: str, est_input_tokens: int, max_output_tokens: int) -> float:
    """Projected cost before a call: input × input rate + max_output × output rate.

    Unknown models (tests / stubs) project 0.0 — same tolerance as lost_estimate —
    so foresight never crashes a non-priced ask; real models always have prices.
    """
    from datetime import datetime, timezone
    prices = _prices()
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    cost = _cost_module()
    try:
        rate = cost.rate_for(prices, model, ts, False)
    except SystemExit:
        return 0.0
    return (est_input_tokens * rate["input_per_million"]
            + max_output_tokens * rate["output_per_million"]) / 1e6


def check_budget(pid: str, projected: float | None = None, model: str | None = None) -> None:
    """Refuse when lifetime, per-paper-run, or run-wide caps would be exceeded.

    `projected` is the foresight cost of the next call (required for run caps).
    Lifetime cap is unchanged (spent >= cap). Run caps use spent_so_far + projected.
    """
    seed_if_missing(pid)
    spent, cap = total_usd(pid), cap_usd()
    if spent >= cap:
        raise BudgetExceeded(
            f"{pid}: per-paper budget reached: ${spent:.4f} spent of ${cap:.2f} "
            f"(cost_ledger.jsonl). Raise budget.max_usd_per_paper / --max-usd to continue"
        )
    proj = float(projected or 0.0)
    rid = run_id()
    paper_run_cap = paper_run_cap_usd()
    if rid and paper_run_cap is not None and proj > 0:
        run_spent = run_spend_from_ledger(pid, rid)
        if run_spent + proj > paper_run_cap + 1e-12:
            raise BudgetExceeded(
                f"{pid}: per-paper RUN budget would exceed: "
                f"${run_spent:.4f} + projected ${proj:.4f} > ${paper_run_cap:.2f} "
                f"(run_id={rid})."
            )
    wide = run_cap_usd()
    if rid and wide is not None and proj > 0:
        # Lock the spend file while checking + reserving? check then call then append.
        total = run_total_usd(rid)
        if total + proj > wide + 1e-12:
            try:
                write_spend_report_md()
            except Exception:  # noqa: BLE001
                pass
            raise BudgetExceeded(
                f"run-wide budget would exceed: ${total:.4f} + projected ${proj:.4f} > ${wide:.2f} "
                f"(run_id={rid}). Stopping."
            )
