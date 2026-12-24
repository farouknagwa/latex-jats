#!/usr/bin/env python3
"""Second drawings pass: render the drawings the model's verified `drawing` rows name (sub-step `drawings`).

    python3 -B scripts/digest_drawings.py 1406.2661v1 [--force]

`sources` (stage 1) renders the drawings of its static table (tikzpicture, circuitikz, tikzcd, chemfig) BEFORE the digest
and the facts exist. A package or class environment / command the table does not know (`\\begin{myplot}`, a
pstricks-like `\\drawgraph{..}{..}`) can only be named once `facts` has run, so this pass runs right after it
(pipeline order: latex_digest, facts, drawings, counters, structure, ...), with the same compile
(src/drawings.py `render_drawings`, Docker, pdflatex then lualatex) and the same failure path: a drawing that does
not compile stays as LaTeX, with one line in the log. No model call, no network.

What the model decides and what code decides (the principle: the model says what a name means, code verifies):

  * the model's row says `myplot` is a drawing (role `drawing`); only package / class / kernel names are read
    (`facts.drawing_candidates`: a name the archive defines is read from its definition by code);
  * a name the ARCHIVE defines that the model calls a drawing (a local wrapper of non-static drawing code such as
    `pgfpicture`; `facts.local_drawing_candidates`, open item e5) is offered too, with its definition written again in the
    standalone document, but it is only a claim: code uses it when the compile succeeds AND the witness agrees (the same
    two checks every candidate passes), else the call stays LaTeX. The wrappers the first pass reads by code are skipped;
  * code finds the calls in the body: an environment by its balanced \\begin / \\end; a command only when every call of it
    has the same number k >= 1 of braced arguments (the call is the command, its optional groups and those k
    groups; a command whose calls differ is not used: where its arguments end would be a guess);
  * code compiles the call in a `standalone` document with the paper's preamble, and measures the result
    (`src/drawings.py drawing_witness`): it must draw a line, shape or image, and its own text must stay short. A model
    row alone never turns words into an image: a block that only typesets prose compiles fine and is refused here.

The replacement is written to 01_sources/main_flat.tex. The text the facts were asked about is kept beside it as
01_sources/main_flat_pre_drawings.tex, which `digest_facts` reads (so a rerun finds the same names and the same
rows, and `--from sources` starts clean: `sources` removes the copy). 01_sources/sources.json gets the new files,
assets and converted PNGs, and the drawings records tagged `"pass": 2`, all removed again before the next pass; the
inventory is rebuilt ($0) so every later stage counts the text as it now stands.

Exit 5: Docker is down (docker_pending.json in 01_sources; rerun with `--from drawings` once it is up). A paper
without a verified drawing name never needs Docker here.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from src.common import rel, read_json, stage_dir, write_json, write_text  # noqa: E402
from src import drawings  # noqa: E402
from src.drawings import OUT_DIR, PRE_FLAT, drawing_witness, render_drawings  # noqa: E402
from src.tex_docker import DOCKER_EXIT, DockerRequired, clear_pending  # noqa: E402

PREFIX = "drawing-v"       # files of this pass: jats-drawings/drawing-v1.pdf ... (the first pass: drawing-1.pdf ...)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def command_arities(body: str, names) -> tuple[dict[str, int], list[str]]:
    """({command: k}, notes): k = the number of braced arguments every call of the command has, when it is the same
    in all of them and at least 1. A command with no call, or whose calls differ, is left out with a note."""
    from src import facts  # noqa: PLC0415
    out: dict[str, int] = {}
    notes: list[str] = []
    for name in names:
        counts = set()
        n_calls = 0
        for m in re.finditer(r"\\" + re.escape(name) + r"(?![A-Za-z@])\*?", body):
            args, _end = facts.call_args(body, m.end())
            counts.add(len(args))
            n_calls += 1
        if not n_calls:
            continue
        if len(counts) == 1 and min(counts) >= 1:
            out[name] = counts.pop()
        else:
            notes.append(f"facts: \\{name} model=drawing not used (its calls have {sorted(counts)} braced argument(s); "
                         "a call's extent is only certain when every call has the same number, at least one)")
    return out, notes


def candidates_in(body: str, skip=()) -> tuple[list[str], dict[str, int], list[str]]:
    """(environments, {command: k}, notes) of the verified drawing names that the body actually calls: the package / class
    names first, then the names the archive defines that the model calls drawings (`facts.local_drawing_candidates`, which
    are used only when the compile and the witness agree; `skip`: the local names the first pass already read by code,
    `drawings.drawing_wrappers`, a failed one is not compiled again)."""
    from src import facts  # noqa: PLC0415
    cand = facts.drawing_candidates()
    loc = facts.local_drawing_candidates()
    skip = set(skip or ())
    env_names = list(cand["environment"]) + [n for n in loc["environment"] if n not in skip and n not in cand["environment"]]
    cmd_names = list(cand["command"]) + [n for n in loc["command"] if n not in skip and n not in cand["command"]]
    envs = [n for n in env_names if re.search(r"\\begin\s*\{" + re.escape(n) + r"\}", body)]
    cmds, notes = command_arities(body, cmd_names)
    return envs, cmds, notes


def strip_pass_two(meta: dict) -> dict:
    """sources.json without what an earlier run of this pass added."""
    prev = meta.pop("drawings_verified", None) or {}
    gone = set(prev.get("files") or [])
    meta["files"] = [f for f in meta.get("files") or [] if f not in gone]
    meta["assets"] = [a for a in meta.get("assets") or [] if a not in set(prev.get("assets") or [])]
    conv = dict(meta.get("converted_figures") or {})
    for k in prev.get("converted") or {}:
        conv.pop(k, None)
    meta["converted_figures"] = conv
    meta["drawings"] = [r for r in meta.get("drawings") or [] if r.get("pass") != 2]
    lines = set(prev.get("log") or [])
    meta["log"] = [x for x in meta.get("log") or [] if x not in lines]
    return meta


def rebuild_inventory(pid: str) -> None:
    print("drawings: main_flat.tex changed; rebuilding 02_inventory ($0)")
    subprocess.call([sys.executable, "-B", str(SCRIPT_DIR / "inventory.py"), pid])


def run(pid: str, force: bool = False) -> int:
    from src import digest_forms, facts  # noqa: PLC0415
    digest_forms.register_for_paper(pid)   # the verified rows (none: the static pass was all there was)
    src = stage_dir(pid, "sources", create=False)
    flat_path, pre_path, meta_path = src / "main_flat.tex", src / PRE_FLAT, src / "sources.json"
    files_dir = src / "files"
    if not flat_path.is_file() or not files_dir.is_dir():
        print("FAILED: 01_sources is missing; run sources first", file=sys.stderr)
        return 1
    current = flat_path.read_text(encoding="utf-8")
    base = pre_path.read_text(encoding="utf-8") if pre_path.is_file() else current
    from src.texutil import split_document  # noqa: PLC0415
    body = split_document(base)[1]
    first_pass: set[str] = set()
    if any(facts.local_drawing_candidates().values()):
        wrap_envs, wrap_cmds, _p, _b = drawings.drawing_wrappers(base, files_dir)   # read by code in the first pass: not offered again
        first_pass = set(wrap_envs) | set(wrap_cmds)
    envs, cmds, notes = candidates_in(body, first_pass)
    for line in notes:
        facts.log_once(line)
    meta = read_json(meta_path) if meta_path.exists() else {}
    sig = sha(json.dumps([sha(base), envs, sorted(cmds.items())], sort_keys=True))
    done = meta.get("drawings_verified") or {}
    if (not force and envs + list(cmds) and done.get("sig") == sig and done.get("flat_sha") == sha(current)
            and all((files_dir / f).is_file() for f in done.get("files") or [])):
        print(f"OK: {len(done.get('files') or [])} drawing file(s) of the model's verified names are already rendered "
              f"for this source ({rel(flat_path)}; --force renders again)")
        return 0

    log: list[str] = []
    drawn: list[str] = []
    records: list[dict] = []
    new = base
    if envs or cmds:
        clear_pending(src)
        loc = facts.local_drawing_candidates()      # names the archive defines: their definitions go into the standalone document
        define = drawings.local_definitions(base, [n for n in envs if n in loc["environment"]],
                                            [n for n in cmds if n in loc["command"]])
        try:
            new, drawn, records = render_drawings(base, files_dir, log, pending_dir=src, extra_envs=envs,
                                                  extra_cmds=cmds, name_prefix=PREFIX, check=drawing_witness,
                                                  static=False, define=define)
        except DockerRequired as err:
            print(f"FAILED: {err}")
            return DOCKER_EXIT
    if not drawn:
        new = base          # nothing was replaced: the flat file is the one the facts were asked about
    for line in log:
        print(f"  {line}")

    meta = strip_pass_two(meta)
    if drawn:
        from sources import convert_figures  # noqa: PLC0415
        converted = convert_figures(files_dir, drawn, log)
        if not pre_path.is_file():
            write_text(pre_path, base)
        write_text(flat_path, new)
        names = [str(Path(a)) for a in drawn]
        meta["files"] = sorted(set(meta.get("files") or []) | set(names))
        meta["assets"] = sorted(set(meta.get("assets") or []) | set(names))
        meta["converted_figures"] = {**(meta.get("converted_figures") or {}), **converted}
        meta["drawings"] = (meta.get("drawings") or []) + [{**r, "pass": 2} for r in records]
        meta["log"] = (meta.get("log") or []) + [f"drawings pass 2: {line}" for line in log]
        meta["drawings_verified"] = {"sig": sig, "flat_sha": sha(new), "files": names, "assets": names,
                                     "converted": converted, "log": [f"drawings pass 2: {line}" for line in log]}
    else:
        if pre_path.is_file():
            write_text(flat_path, base)
            pre_path.unlink()
        if log:
            meta["log"] = (meta.get("log") or []) + [f"drawings pass 2: {line}" for line in log]
    if meta_path.exists():
        write_json(meta_path, meta)
    if new != current:
        rebuild_inventory(pid)
    if drawn:
        print(f"OK: {len(drawn)} drawing(s) rendered from the model's verified names "
              f"({', '.join(envs + [chr(92) + c for c in cmds])}) -> {rel(flat_path)}")
    elif envs or cmds:
        print("OK: no drawing of the model's verified names could be used; they stay LaTeX (see the lines above)")
    else:
        print("OK: no verified drawing name the static table lacks is called in the body; nothing to render")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    parser.add_argument("--force", action="store_true", help="render again even when the stored result is current")
    args = parser.parse_args()
    return run(args.paper_id, args.force)


if __name__ == "__main__":
    sys.exit(main())
