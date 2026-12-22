"""Per-paper cost ledger: every model call attempt, append-only, never reset by the tool.

    data/output/<id>/cost_ledger.jsonl

One JSON line per event:
  {"event": "start", ...}   written BEFORE a request is sent (call_id, attempt, step, item,
                            model, est_input_tokens, max_output_tokens, projected_usd), in the
                            same lock (reserve()). A start with no matching
                            "done" is a call still in flight, or one whose run was killed or
                            crashed mid-request: it is charged at an estimate (input estimate +
                            its max_output_tokens, which also bound thinking, at the output rate;
                            ESTIMATED_LOST_OUTPUT tokens for older lines without that field), so
                            an interrupted run is never free and parallel calls see each other.
  {"event": "done", ...}    after the reply (or error): usage tokens and usd, also for
                            rejected attempts (they are paid too).
  {"event": "seed", ...}    once, when a paper that already has call logs or run history
                            from before the ledger existed (LEDGER_SINCE) gets its first ledger:
                            the historical cost known so far, marked by its "source": "from call
                            logs" (priced from 00_api_call_logs) or, when no call logs survive,
                            "from run_history".
  {"event": "correction", ...} appended (never a rewrite) when a seed was priced by an older,
                            wrong rule: "kind": "batch_rate_fix" adds what the seed missed
                            because references chunk numbers ("batch": n) were priced at
                            Batch-API rates. Its "usd" is the difference; "seed_at" names the seed.

Nothing in the tool deletes or rewrites this file (clear_logs removes call-log folders,
never the ledger). To start a paper's spending from zero, delete the file by hand: the next
call seeds only call logs and runs older than the ledger itself (LEDGER_SINCE), which no ledger
ever counted, so for a paper converted since then the count really starts again at $0.

There is NO spending cap, at any level (owner decision 2026-12-17): the ledger records and reports cost, it never refuses a
call because of how much has been spent. Every call writes a "start" line before it is sent (a run killed mid-call still shows an
estimate of what it cost) under one lock (a thread lock plus flock on a lock file for the paper's ledger, and one for the run's
spend report when LATEX_JATS_RUN_ID is set; lock files live in the system temp folder, named by the guarded file's path, so
nothing is added to data/). The one refusal left is not a cap: a call whose model or date prices.json does not price
is refused (Unpriced), because it would be paid and recorded as $0.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from .common import PRICES_PATH, paper_dir, read_json

LEDGER_NAME = "cost_ledger.jsonl"
# seeds written under this rule are already right; older seeds (no "pricing") get a correction line
PRICING_RULE = "batch_api flag only (2026-11-01)"
ESTIMATED_LOST_OUTPUT = 4000  # output tokens charged for an old start line that does not record max_output_tokens
# the first ledger line ever written (a seed, 2026-11-01 21:11 UTC): every call since went through the
# ledger, so a later call log is never seeded again into a ledger that was deleted by hand
LEDGER_SINCE = "2026-11-01T21:11:00+00:00"
_thread_lock = threading.RLock()
_held: dict[str, list] = {}  # lock file -> [fd, depth]; only touched under _thread_lock


@contextmanager
def _locked(*paths: Path):
    """Thread lock + exclusive flock on each lock file (shared by every process), re-entrant within
    a thread. Lock files are taken in sorted order, so two processes never wait on each other."""
    with _thread_lock:
        taken: list[str] = []
        try:
            for path in sorted({Path(p) for p in paths}, key=str):
                key = str(path)
                if key in _held:
                    _held[key][1] += 1
                else:
                    path.parent.mkdir(parents=True, exist_ok=True)
                    fd = os.open(path, os.O_RDWR | os.O_CREAT, 0o644)
                    try:
                        import fcntl  # noqa: PLC0415 - POSIX: front and references write from two processes
                        fcntl.flock(fd, fcntl.LOCK_EX)
                    except ImportError:
                        pass
                    _held[key] = [fd, 1]
                taken.append(key)
            yield
        finally:
            for key in reversed(taken):
                entry = _held[key]
                entry[1] -= 1
                if entry[1] == 0:
                    del _held[key]
                    os.close(entry[0])  # closing the descriptor releases its flock


def ledger_path(pid: str) -> Path:
    return paper_dir(pid) / LEDGER_NAME


def _lock_file(guarded: Path) -> Path:
    """The lock file for `guarded` (shared by every process of this user): in the system temp
    folder, named by the guarded file's absolute path, so locking never writes into data/."""
    key = hashlib.sha256(str(Path(guarded).resolve()).encode("utf-8")).hexdigest()[:32]
    return Path(tempfile.gettempdir()) / "latex-jats-locks" / f"{key}.lock"


def _paper_lock(pid: str) -> Path:
    return _lock_file(ledger_path(pid))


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
    with _locked(_paper_lock(pid)):
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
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
    """A start with no done (in flight, or killed): input estimate + max_output_tokens (thinking
    included) at the output rate, i.e. its projection. Old lines without max_output_tokens keep
    the ESTIMATED_LOST_OUTPUT rule they were written under."""
    out = start.get("max_output_tokens")
    call = {"model": start.get("model", ""), "timestamp": start.get("at", _now()),
            "usage": {"input_tokens": int(start.get("est_input_tokens") or 0),
                      "output_tokens": int(out) if out is not None else ESTIMATED_LOST_OUTPUT}}
    try:
        return usd_for(call, prices)
    except _cost_module().PriceMissing:  # unknown model in old lines (new calls are refused before sending)
        return float(start.get("projected_usd") or 0.0)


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
    out = {"usd": round(usd, 4), "calls": calls, "lost_calls": lost, "lost_usd": round(lost_usd, 4),
           "seed_usd": round(seed, 4), "corrections_usd": round(corr, 4), "historical_usd": round(seed + corr, 4),
           "historical_source": "; ".join(sources) or None, "new_calls_usd": round(total + lost_usd, 4),
           "by_step": {k: round(v, 4) for k, v in sorted(by_step.items())}}
    return out


def total_usd(pid: str) -> float:
    return summary(pid)["usd"]


def _before_ledger(stamp) -> bool:
    """True for a call or run dated before the ledger existed (an undated old line counts as before)."""
    if not stamp:
        return True
    try:
        return _ts(stamp) < _ts(LEDGER_SINCE)
    except ValueError:
        return True


def seed_if_missing(pid: str) -> None:
    """First ledger for a paper that already spent money: record what is known (lower bound).

    Only calls and runs from before LEDGER_SINCE are seeded: anything later was in a ledger, so a
    ledger deleted by hand (the documented reset) is not rebuilt from the surviving call logs.
    Runs under the paper's ledger lock, so two processes cannot both seed."""
    with _locked(_paper_lock(pid)):
        if ledger_path(pid).exists():
            correct_seed_pricing(pid)
            return
        _seed(pid)


def _seed(pid: str) -> None:
    out = paper_dir(pid)
    hist = out / "run_history.jsonl"
    hist_usd = 0.0
    if hist.exists():
        for line in hist.read_text(encoding="utf-8").splitlines():
            try:
                run = json.loads(line)
                if _before_ledger(run.get("started")):
                    hist_usd += float(run.get("usd") or 0)
            except (json.JSONDecodeError, ValueError, AttributeError):
                continue
    logs_usd = 0.0
    n_logs = 0
    logs = out / "00_api_call_logs"
    if logs.is_dir():
        prices = _prices()
        for path in logs.glob("*/call.json"):
            try:
                call = json.loads(path.read_text(encoding="utf-8"))
                if not _before_ledger(call.get("timestamp")):
                    continue
                logs_usd += usd_for(call, prices)
                n_logs += 1
            except Exception:  # noqa: BLE001 - a broken or unpriced old log must not block the ledger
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
            except (KeyError, ValueError, TypeError):  # cost.PriceMissing is a ValueError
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
    """A call refused before sending for a cost-bookkeeping reason (today only Unpriced). Never raised for a spending cap:
    the tool has none."""


class Unpriced(BudgetExceeded):
    """The model (or today's date) has no rate in prices.json: the call could not be priced (it
    would be recorded as $0). It is refused before anything is sent. This is the only refusal the
    ledger makes; it is not a spending cap."""


def run_id() -> str | None:
    return os.environ.get("LATEX_JATS_RUN_ID", "").strip() or None


def spend_report_dir() -> Path:
    """data/spend/<run id>/ inside the project (data/spend/<date>/ when no run id is set), or
    LATEX_JATS_SPEND_DIR. Keyed by the run id, not by the date: a run that goes on past midnight
    keeps one spend file, so its run-wide total does not start again from $0."""
    env = os.environ.get("LATEX_JATS_SPEND_DIR", "").strip()
    if env:
        return Path(env)
    from .common import PROJECT_ROOT
    rid = run_id()
    if rid:
        return PROJECT_ROOT / "data" / "spend" / (re.sub(r"[^A-Za-z0-9._-]", "_", rid).lstrip(".") or "_")
    from datetime import date
    return PROJECT_ROOT / "data" / "spend" / date.today().isoformat()


def spend_report_path() -> Path:
    return spend_report_dir() / "spend_report.jsonl"


def _spend_lock() -> Path:
    return _lock_file(spend_report_path())


def _run_usd(rows: list[dict], rid: str) -> float:
    """Paid usd of run `rid` + each of its starts with no done (in flight or killed) at its projection."""
    done = {(r.get("paper"), r.get("call_id"), r.get("attempt")) for r in rows
            if r.get("run_id") == rid and r.get("event") != "start"}
    total = 0.0
    prices = None
    for r in rows:
        if r.get("run_id") != rid:
            continue
        if r.get("event") != "start":
            total += float(r.get("usd") or 0.0)
        elif (r.get("paper"), r.get("call_id"), r.get("attempt")) not in done:
            if "model" in r:  # a ledger start line: its lost-call estimate
                prices = prices or _prices()
                total += lost_estimate(r, prices)
            else:
                total += float(r.get("projected_usd") or 0.0)
    return total


def run_spend_from_ledger(pid: str, rid: str | None = None) -> float:
    """USD spent on this paper during the current run_id (cost_ledger.jsonl done lines, plus the
    calls of this run still in flight, at their projection)."""
    rid = rid or run_id()
    if not rid:
        return 0.0
    rows = [{**r, "paper": pid} for r in entries(pid) if r.get("event") in ("start", "done")]
    return _run_usd(rows, rid)


def _spend_rows() -> list[dict]:
    path = spend_report_path()
    rows = []
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError:
                    continue  # a line cut by a kill mid-write
    return rows


def run_total_usd(rid: str | None = None) -> float:
    """USD of this run_id over every paper (spend_report.jsonl, read under the run's lock): paid
    calls plus the calls still in flight ("start" lines with no done line) at their projection."""
    rid = rid or run_id()
    if not rid:
        return 0.0
    with _locked(_spend_lock()):
        return _run_usd(_spend_rows(), rid)


def _append_spend_line(entry: dict) -> None:
    path = spend_report_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"at": _now(), **entry}, ensure_ascii=False) + "\n"
    with _locked(_spend_lock()):
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())


def append_spend_report(entry: dict) -> None:
    """Append one call's line (its "done") under the run's lock; also refresh spend_report.md."""
    with _locked(_spend_lock()):
        _append_spend_line(entry)
        try:
            write_spend_report_md()
        except Exception:  # noqa: BLE001 - never fail the call on report rendering
            pass


def write_spend_report_md() -> Path:
    """Render spend_report.md from jsonl (written at the end of a run)."""
    from .common import write_text  # noqa: PLC0415
    path = spend_report_path()
    md = path.with_suffix(".md")
    if not md.parent.is_dir():  # no spend folder yet (no run id, nothing reserved): nothing to report
        return md
    # paid calls only: "start" reservations and attempts that cost nothing are not listed
    rows = [r for r in _spend_rows() if r.get("event") != "start" and float(r.get("usd") or 0) > 0]
    rid = run_id() or "(no run_id)"
    total = sum(float(r.get("usd") or 0) for r in rows if (not run_id() or r.get("run_id") == run_id()))
    lines = [
        f"# Spend report — run `{rid}`",
        "",
        f"Total USD (this run): **${total:.4f}**",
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
    write_text(md, "\n".join(lines) + "\n")
    return md


def project_call_usd(model: str, est_input_tokens: int, max_output_tokens: int) -> float:
    """Projected cost before a call: input × input rate + max_output × output rate.

    A model (or date) that prices.json does not price raises Unpriced: such a call would be paid
    and recorded as $0."""
    prices = _prices()
    ts = datetime.now(timezone.utc).isoformat(timespec="seconds")
    cost = _cost_module()
    try:
        rate = cost.rate_for(prices, model, ts, False)
    except cost.PriceMissing as error:
        raise Unpriced(f"{error}: the call was refused before sending (a call that cannot be priced "
                       f"would be recorded as $0); add its rate to scripts/prices.json") from None
    return (est_input_tokens * rate["input_per_million"]
            + max_output_tokens * rate["output_per_million"]) / 1e6


def reserve(pid: str, start: dict, projected: float) -> None:
    """Write the call's "start" line under one lock (atomic across threads and processes), so a run killed
    mid-call still shows an estimate of what it cost and calls in flight are visible to each other. Nothing
    is checked against a cap: the tool has none."""
    rid = run_id()
    with _locked(_paper_lock(pid), *([_spend_lock()] if rid else [])):
        seed_if_missing(pid)
        entry = {**start, "event": "start", "projected_usd": round(projected, 6)}
        append(pid, entry)
        if rid:
            _append_spend_line({"event": "start", "run_id": rid, "paper": pid, "call_id": entry.get("call_id"),
                                "attempt": entry.get("attempt"), "stage": entry.get("step"),
                                "batch": entry.get("item"), "projected_usd": entry["projected_usd"]})
