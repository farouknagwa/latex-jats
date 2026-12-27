#!/usr/bin/env python3
"""Run the whole LaTeX -> JATS pipeline for one arXiv paper, stage by stage.

    python3 -B scripts/pipeline.py 2609.38199v1 --tar ~/Downloads/arXiv-2609.38199v1.tar.gz
    python3 -B scripts/pipeline.py 2609.38199v1                 # downloads from arXiv
    python3 -B scripts/pipeline.py 2609.38199v1 --from body     # resume
    python3 -B scripts/pipeline.py 2609.38199v1 --only fidelity preview
    python3 -B scripts/pipeline.py --list

The last stages, `preview` (18_preview/index.html and article.pdf, the pandoc re-typeset
of the XML) and `overview`, cost nothing. article.pdf is built by default through
scripts/preview.py inside Docker (LuaLaTeX). A LaTeX error still prints a `warning:`
line, writes the HTML preview and does not fail. If Docker is down, the stage stops
(exit 5) with docker_pending.json; it does not compile on the host. At `sources` that
stops the run; at `preview` (after `status`) the verdict stands, `overview` still runs,
and the run ends with exit 5.
(`python3 -B scripts/preview.py <id> --no-pdf` skips the PDF.)

`facts`, `drawings`, `counters` and `style` are sub-steps of latex_digest: they run right after it (in that order), write
03_latex_digest/facts.json (the model's verified role of every command and environment name the body uses:
citation, reference, front, float, ...), 03_latex_digest/counters.json (how each counter prints and what
each conditional is at \\begin{document}) and 03_latex_digest/style.json (how citations print, the words
\\autoref / \\cref print, the words LaTeX prints for names and algorithm keywords), and are addressed like stages
(`--only facts`, `--skip counters`, `--from style`). Every consumer reads them through src/facts.py /
src/counters.py / src/style.py and falls back to its old
reading when the file is missing or stale, so a paper without them behaves as before. `drawings` (digest_drawings.py, no
model, Docker only when there is something to compile) renders the drawings the verified facts name and the static table
lacks (`\\begin{myplot}`), as `sources` does for tikzpicture; exit 5 when Docker is down (resume with `--from drawings`). With --no-model a
sub-step reuses its file when it is valid and is skipped (one log line, no error) when it is not.

Model stages fall into three groups. latex_digest, facts, counters, style, structure, front and references skip
work already on disk unless --update is given, which asks (and pays) again. body
and links always run; --update discards their cached model decisions and asks
again. formulas, validate and fidelity take no --update: formulas and validate
recompute on every run and reuse the earlier accepted answer per formula / block;
fidelity replays an identical request. Every model call first
looks for an identical earlier request (replay) and pays only when there is none;
replay finds nothing when that stage's old call logs are cleared, which happens
for a model stage in the run list when --update is given and the stage accepts
it, or its output folder is missing or empty. Cleared logs are moved, never deleted,
to <id>/00_api_call_logs_archive/<UTC time>_<stage>/ (no reader looks there, so they
neither count nor replay). Deterministic stages always run.
"""

from __future__ import annotations

import argparse
import os
import signal
import shutil
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

# (stage, script, uses the model, accepts --update, accepts --no-model)
STAGES = [
    ("sources", "sources.py", False, False, False),
    ("inventory", "inventory.py", False, False, False),
    ("latex_digest", "latex_digest.py", True, True, False),
    ("structure", "structure.py", True, True, False),
    ("front", "front.py", True, True, False),
    ("references", "references.py", True, True, False),
    ("normalize", "normalize.py", False, False, False),
    ("formulas", "formulas.py", True, False, True),
    ("body", "body.py", True, True, True),
    ("links", "links.py", True, True, True),
    ("assemble", "assemble.py", False, False, False),
    ("validate", "validate.py", True, False, True),
    ("fidelity", "fidelity.py", True, False, True),
    ("pmc_style", "pmc_style.py", False, False, False),
    ("package", "package.py", False, False, False),
    ("status", "status.py", False, False, False),
    ("cost", "cost.py", False, False, False),
    ("preview", "preview.py", False, False, False),
    ("overview", "overview.py", False, False, False),
]
NAMES = [s[0] for s in STAGES]
# A sub-step runs right after its parent stage, in the parent's output folder (03_latex_digest/facts.json), and is
# addressed like a stage on the command line. STAGES (and STAGE_DIRS, one numbered folder per stage) stay as they are.
SUB_STAGES = {"latex_digest": (("facts", "digest_facts.py", True, True, True),
                               ("drawings", "digest_drawings.py", False, False, False),
                               ("counters", "digest_counters.py", True, True, True),
                               ("style", "digest_style.py", True, True, True))}


def with_sub_stages(stages) -> list:
    out = []
    for st in stages:
        out.append(st)
        if st[0] in SUB_STAGES:
            out.extend(SUB_STAGES[st[0]])
    return out
# after `status` has decided: their failure is reported but never changes the verdict
AFTER_STATUS = ("cost", "preview", "overview")

STEPS = {"latex_digest": "latex_digest", "facts": "facts", "counters": "counters", "style": "style", "structure": "structure", "front": "front", "references": "references", "formulas": "formulas",
         "body": "body_raw", "links": "links", "validate": "validate_fix", "fidelity": "heading_pages"}


LOG_ARCHIVE = "00_api_call_logs_archive"


def archive_logs(out: Path, name: str, folders: list[Path]) -> Path:
    """Move a stage's old call-log folders out of 00_api_call_logs into
    <paper>/00_api_call_logs_archive/<UTC time>_<stage>/ instead of deleting them. Every reader of
    call logs (status, cost, ledger, replay, runlog, preview) looks only at 00_api_call_logs/*, so an
    archived call neither counts nor replays, exactly as a deleted one did, but stays on disk."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    dest = out / LOG_ARCHIVE / f"{stamp}_{name}"
    n = 1
    while dest.exists():
        n += 1
        dest = out / LOG_ARCHIVE / f"{stamp}_{name}_{n}"
    dest.mkdir(parents=True)
    for d in folders:
        shutil.move(str(d), str(dest / d.name))
    return dest


def clear_logs(paper_id: str, names: list[str], update: bool) -> None:
    from src.common import paper_dir, stage_dir
    out = paper_dir(paper_id)  # honours LATEX_JATS_OUTPUT, like every stage (a scratch run must not clear the real cache)
    logs = out / "00_api_call_logs"
    if not logs.is_dir():
        return
    for name, _script, model, has_update, _nm in with_sub_stages(STAGES):
        if not model or name not in names:
            continue
        if name in ("facts", "counters", "style"):  # a sub-step: its output is one file in its parent's folder
            stage_out = stage_dir(paper_id, "latex_digest", create=False)
            fresh = (update and has_update) or not (stage_out / f"{name}.json").exists()
        else:
            stage_out = stage_dir(paper_id, name, create=False)  # renames a folder with an earlier name first
            # validate's logs are its cache (llm.replay reuses an accepted fix for an identical block),
            # so they are only cleared like every other stage: with --update or when the output is gone
            fresh = (update and has_update) or not (stage_out.is_dir() and any(stage_out.iterdir()))
        old = [d for d in logs.iterdir() if d.name.endswith("_" + STEPS[name])]
        if not old:
            continue
        if fresh:
            dest = archive_logs(out, name, old)
            print(f"archived {len(old)} old `{name}` call logs to {dest.relative_to(out)}: "
                  "cost shows this run only (nothing deleted)")
        else:
            print(f"note: `{name}` folder is not empty; its {len(old)} earlier call logs are kept "
                  "(replayed at $0 for an identical request) and cost still counts them "
                  "(use --update to re-ask and reset)")


def _usd(text: str) -> float:
    """--max-usd: a finite number >= 0 (nan or inf would switch the cap off)."""
    import math  # noqa: PLC0415
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"not a number: {text!r}") from None
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError(f"must be a finite number >= 0, not {text!r}")
    return value


def _reject_old_stage_name(argv: list[str]) -> None:
    """`--only/--from/--to/--skip macros` (renamed) or `doi` (removed) is rejected before argparse (choices=NAMES)."""
    flags = {"--only", "--from", "--to", "--skip"}
    i = 0
    while i < len(argv):
        if argv[i] in flags:
            i += 1
            while i < len(argv) and not argv[i].startswith("-"):
                if argv[i] == "macros":
                    print("stage renamed: use latex_digest", file=sys.stderr)
                    sys.exit(2)
                if argv[i] == "doi":
                    print("stage removed: doi (Crossref lookup, 07_doi removed 2026-12-14); "
                          "source DOIs come with `references`", file=sys.stderr)
                    sys.exit(2)
                i += 1
            continue
        i += 1


def main() -> int:
    _reject_old_stage_name(sys.argv[1:])
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id", nargs="?")
    parser.add_argument("--tar", help="local arXiv source archive (for `sources`)")
    stages = with_sub_stages(STAGES)
    names_all = [s[0] for s in stages]
    parser.add_argument("--from", dest="start", choices=names_all)
    parser.add_argument("--to", dest="end", choices=names_all)
    parser.add_argument("--only", nargs="+", choices=names_all)
    parser.add_argument("--skip", nargs="+", choices=names_all, default=[])
    parser.add_argument("--update", action="store_true",
                        help="latex_digest facts counters style structure front references body links: ask the model again even if their output exists; formulas, validate and fidelity ignore it")
    parser.add_argument("--no-model", action="store_true", help="never call the model (stages that can do without)")
    parser.add_argument("--model", help="model for every model stage")
    parser.add_argument("--thinking-level", choices=("minimal", "low", "medium", "high"))
    parser.add_argument("--max-usd", type=_usd,
                        help="removed: the tool has no spending cap; accepted and ignored so old commands still run")
    parser.add_argument("--unsure-pages-only", action="store_true",
                        help="fidelity: send only pages code is unsure about (default: every page)")
    parser.add_argument("--list", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    if args.list:
        for name, script, model, *_ in stages:
            print(f"{name:11s} {'model' if model else '     '}  scripts/{script}")
        return 0
    if not args.paper_id:
        parser.error("paper_id is required")

    names = names_all
    if args.start:
        names = names[names.index(args.start):]
    if args.end:
        names = names[:names.index(args.end) + 1]
    if args.only:
        names = [n for n in names_all if n in args.only]
    names = [n for n in names if n not in args.skip]

    # Cost must reflect the latest run only. cost.py sums every call log, so the
    # logs of a model stage are removed when this run will call the model for it
    # again: with --update (stages that accept it), when its output folder is
    # empty (fresh run, e.g. from `sources`). `validate` keeps its logs too: they
    # are its cache (src/llm.replay reuses the accepted fix of an identical block,
    # so a rerun of an unchanged paper pays nothing). Stages that reuse their
    # cached output keep their logs, so cost still shows what that output cost;
    # a note says so. The per-paper money truth is cost_ledger.jsonl.
    if args.max_usd is not None:
        print("note: --max-usd is ignored: the tool has no spending cap (cost is recorded in cost_ledger.jsonl)", flush=True)
    if not args.no_model and not args.dry_run and "inventory" not in names:
        blocked = source_error(args.paper_id)
        if blocked:
            print(f"SOURCE_ERROR: {args.paper_id}: the input LaTeX has errors; model stages refused until the "
                  f"source is fixed and the run restarts from `sources`:\n  - " + "\n  - ".join(blocked))
            subprocess.call([sys.executable, "-B", str(SCRIPT_DIR / "status.py"), args.paper_id, "--stopped", "inventory"])
            return 4
    if not args.dry_run and not args.no_model:
        clear_logs(args.paper_id, names, args.update)
    if args.no_model:
        # every stage (child process) refuses model calls: src/llm.py raises ModelBlocked
        # before anything is sent, so a stage that would need the model stops instead of paying
        os.environ["LATEX_JATS_NO_MODEL"] = "1"

    started = time.time()
    started_at = datetime.now(timezone.utc)
    # every stage of this run shares one id: src/facts.py prints each `facts:` disagreement line once per paper per run
    os.environ["LATEX_JATS_PIPELINE_RUN"] = started_at.strftime("%Y%m%dT%H%M%S%fZ")
    stopped = None
    if not args.dry_run:
        def killed(signum, _frame):
            # Ctrl-C / kill: pass the signal on to the running stage(s) and let the main loop
            # record the run (run_history) once they exit. No wait() here: the main thread may be
            # inside Popen.wait(), and waiting again from the handler deadlocks. A second signal
            # kills the stages outright. Every request already sent is in cost_ledger.jsonl.
            first = KILLED["signal"] is None
            KILLED["signal"] = KILLED["signal"] or signal.Signals(signum).name
            for proc in (CURRENT.get("proc"), CURRENT.get("refs")):
                if proc is not None and proc.poll() is None:
                    (proc.terminate if first else proc.kill)()
        signal.signal(signal.SIGINT, killed)
        signal.signal(signal.SIGTERM, killed)
    parallel_refs = None
    after_status_failed: list[str] = []
    for name, script, model, has_update, has_no_model in stages:
        if name not in names:
            continue
        if KILLED["signal"]:  # the signal came between two stages
            print(f"\nKILLED by {KILLED['signal']} before `{name}`: run recorded in run_history.jsonl", flush=True)
            finish(args.paper_id, started_at, names, time.time() - started, f"{name} (killed by {KILLED['signal']})")
            return 130
        cmd = [sys.executable, "-B", str(SCRIPT_DIR / script), args.paper_id]
        if name == "sources" and args.tar:
            cmd += ["--tar", args.tar]
        if name == "fidelity" and args.unsure_pages_only:
            cmd += ["--unsure-pages-only"]
        if model and args.model:
            cmd += ["--model", args.model]
        if model and args.thinking_level:
            cmd += ["--thinking-level", args.thinking_level]
        if has_update and args.update:
            cmd += ["--update"]
        if has_no_model and args.no_model:
            cmd += ["--no-model"]
        print(f"\n=== {name} ===", flush=True)
        if args.dry_run:
            print(" ".join(cmd))
            continue
        t0 = time.time()
        if name == "front" and "references" in names:
            # front and references read only earlier stages: run references alongside front
            ref_cmd = [c if c != str(SCRIPT_DIR / "front.py") else str(SCRIPT_DIR / "references.py") for c in cmd]
            parallel_refs = subprocess.Popen(ref_cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            CURRENT["refs"] = parallel_refs
        if name == "references" and parallel_refs is not None:
            output, _ = parallel_refs.communicate()
            print(output, end="", flush=True)
            code = parallel_refs.returncode
            parallel_refs = CURRENT["refs"] = None
        else:
            CURRENT["proc"] = subprocess.Popen(cmd)
            code = CURRENT["proc"].wait()
            CURRENT["proc"] = None
        if KILLED["signal"]:
            if parallel_refs is not None:
                parallel_refs.terminate()
                output, _ = parallel_refs.communicate()
                print(output or "", end="", flush=True)
            print(f"\nKILLED by {KILLED['signal']} during `{name}`: run recorded in run_history.jsonl", flush=True)
            finish(args.paper_id, started_at, names, time.time() - started, f"{name} (killed by {KILLED['signal']})")
            return 130
        print(f"--- {name}: {'ok' if code == 0 else f'exit {code}'} ({time.time() - t0:.0f}s)", flush=True)
        if code == 5 and name in AFTER_STATUS:
            # the verdict is already written: Docker being down is loud, but never turns it into QUARANTINED
            after_status_failed.append(f"{name} (Docker required)")
            print(f"FAILED: `{name}` needs Docker for TeX (exit 5); status.json is unchanged. "
                  f"Start Docker Desktop, then rerun with --only {name}", flush=True)
            continue
        if code == 5:
            stopped = f"{name} (Docker required)"
            print(f"\nSTOPPED at `{name}`: Docker is required for TeX compiles. "
                  f"Start Docker Desktop, then resume with --from {name}", flush=True)
            t1 = time.time()
            subprocess.call([sys.executable, "-B", str(SCRIPT_DIR / "status.py"), args.paper_id, "--stopped", stopped])
            if not status_fresh(args.paper_id, t1):
                no_verdict(args.paper_id, f"{stopped}; then status.py crashed")
            break
        if name == "status" and not status_fresh(args.paper_id, t0):
            # QUARANTINED exits 1 too: only a status.json written by this stage proves it decided
            print(f"\nSTOPPED at `status`: status.py crashed (exit {code}) before writing status.json. "
                  "Fix it, then resume with --from status")
            stopped = f"status (crashed, exit {code})"
            no_verdict(args.paper_id, stopped)
            code = code or 1
            break
        if code != 0 and name in AFTER_STATUS:
            # the verdict is already written: a report/preview failure must not turn it into QUARANTINED
            after_status_failed.append(f"{name} (exit {code})")
            print(f"warning: `{name}` failed (exit {code}); status.json is unchanged", flush=True)
            continue
        skip_stop = name in ("pmc_style", "package", "status") or (name == "fidelity" and code == 1)
        if code != 0 and not skip_stop:
            stopped = name
            if code == 3:
                stopped = f"{name} (no-model guard or unpriced model)"
            elif code == 4:
                stopped = f"{name} (SOURCE_ERROR)"
            if parallel_refs is not None:  # references ran beside the failed stage: show what it said
                output, _ = parallel_refs.communicate()
                print(output or "", end="", flush=True)
                parallel_refs = CURRENT["refs"] = None
            print(f"\nSTOPPED at `{name}`. Fix it, then resume with --from {name}")
            t1 = time.time()
            subprocess.call([sys.executable, "-B", str(SCRIPT_DIR / "status.py"), args.paper_id, "--stopped", stopped])
            if not status_fresh(args.paper_id, t1):
                no_verdict(args.paper_id, f"{stopped}; then status.py crashed")
            break
    if not args.dry_run:
        finish(args.paper_id, started_at, names, time.time() - started, stopped)
    if stopped:
        return code
    if after_status_failed:
        print(f"\nDONE in {time.time() - started:.0f}s, but failed after `status`: {', '.join(after_status_failed)} "
              "(the verdict in status.json stands)")
        return 5 if any("Docker required" in f for f in after_status_failed) else 1
    print(f"\nDONE in {time.time() - started:.0f}s")
    return 0


CURRENT: dict = {"proc": None, "refs": None}
KILLED: dict = {"signal": None}


def source_error(paper_id: str) -> list[str]:
    """Errors of the last source check, if it is for the current flattened source."""
    from src.common import read_json, stage_dir
    from src.source_check import sha256
    check = stage_dir(paper_id, "inventory", create=False) / "source_check.json"
    flat = stage_dir(paper_id, "sources", create=False) / "main_flat.tex"
    if not check.exists() or not flat.exists():
        return []
    data = read_json(check)
    if data.get("errors") and data.get("main_flat_sha256") == sha256(flat.read_text(encoding="utf-8", errors="replace")):
        return list(data["errors"])
    return []


def status_fresh(paper_id: str, since: float) -> bool:
    """True when status.json was written at or after `since` (epoch seconds), i.e. in this run."""
    from src.common import status_file
    path = status_file(paper_id)
    try:
        return path.stat().st_mtime >= since - 1  # 1 s of file-system timestamp rounding
    except OSError:
        return False


def no_verdict(paper_id: str, stopped: str) -> None:
    """status.py crashed: replace the older verdict on disk by a QUARANTINED one that says so, so
    no earlier ACCEPTED outlives this run (pipeline-written, the reason names the crash)."""
    from src.common import status_file, write_json
    write_json(status_file(paper_id), {
        "paper_id": paper_id, "status": "QUARANTINED",
        "reasons": [f"pipeline stopped at `{stopped}`: status.py did not decide, so there is no verdict "
                    "for this run; fix the crash and rerun with --from status"],
        "decided_at": datetime.now(timezone.utc).isoformat(timespec="seconds"), "written_by": "pipeline.py"})
    print(f"QUARANTINED: {paper_id} (status.py crashed; status.json now says so)")


def finish(paper_id: str, started_at, names: list[str], seconds: float, stopped: str | None) -> None:
    """Append this run (cost of this run's calls only) to run_history.jsonl. The verdict is
    recorded only from a status.json this run wrote: a killed run, or a status.py crash, must not
    copy an older verdict into the history."""
    from src.common import read_json, status_file
    from src.runlog import record
    status_path = status_file(paper_id)
    status = None
    if ("status" in names or stopped) and status_fresh(paper_id, started_at.timestamp()):
        try:
            status = read_json(status_path).get("status")
        except Exception:  # noqa: BLE001 - history must never break a run
            status = None
    try:
        entry = record(paper_id, started_at, names, seconds, status, stopped, sys.argv[1:])
        print(f"run cost ${entry['usd']:.4f} (this run's calls only) -> run_history.jsonl")
    except Exception as error:  # noqa: BLE001 - history must never break a run
        print(f"warning: run history not written: {error}")


if __name__ == "__main__":
    sys.exit(main())
