r"""Two small follow-ups of the roles-consumed round (REVIEW_2026-12-14.md section 13, items a6 and a8).

a8: a `facts:` disagreement line (`facts: newcolumntype model=no_print not used ...`) was printed by every stage process
    of a pipeline run. Now each distinct line is printed ONCE per paper per run (the run is pipeline.py's
    LATEX_JATS_PIPELINE_RUN; a stage run alone is its own run) and every stage that meets it is still recorded in
    03_latex_digest/facts_notes.jsonl (the stage log: the latest run only).
a6: `inventory.register_facts` and `digest_forms.register_for_paper` register the verbatim, generated-list and float
    registries through ONE function (digest_forms.register_registries), so the same digest and facts give the same registry.
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import inventory  # noqa: E402
from src import common, digest_forms, facts, layout, texutil  # noqa: E402

PID = "logpaper"


def clear_registries():
    facts.clear()
    facts._LOGGED.clear()
    texutil.set_extra_verbatim_envs(())
    layout.set_generated_list_commands(())
    digest_forms.set_registered_float_envs({})


@pytest.fixture
def paper(tmp_path, monkeypatch):
    monkeypatch.setattr(common, "OUTPUT_DIR", tmp_path)
    (tmp_path / PID / "03_latex_digest").mkdir(parents=True)
    monkeypatch.setattr(facts, "_PAPER_ID", PID)
    monkeypatch.delenv(facts.RUN_ENV, raising=False)
    clear_registries()
    yield tmp_path / PID / "03_latex_digest"
    clear_registries()


def notes(folder: Path) -> list[dict]:
    path = folder / facts.NOTES_FILE
    return [json.loads(x) for x in path.read_text().splitlines()] if path.exists() else []


def as_new_process(stage: str, monkeypatch):
    """What the next stage of the same run sees: an empty per-process set and its own program name."""
    facts._LOGGED.clear()
    monkeypatch.setattr(sys, "argv", [f"/x/scripts/{stage}.py", PID])
    monkeypatch.setattr("os.getpid", lambda c=iter(range(1000, 9999)): next(c))   # a new process id: a stage run alone is its own run


LINE = "facts: newcolumntype model=no_print not used (its argument words are printed in the paper's PDF)"


# ---------------------------------------------------------------- a8
def test_a_line_is_printed_once_per_run_across_stage_processes_and_every_stage_is_recorded(paper, monkeypatch, capsys):
    monkeypatch.setenv(facts.RUN_ENV, "run-1")
    for stage in ("inventory", "normalize", "body"):
        as_new_process(stage, monkeypatch)
        facts.log_once(LINE)
        facts.log_once(LINE)                      # the same process again: not printed
    assert capsys.readouterr().err == LINE + "\n"
    assert [(r["run"], r["stage"], r["line"]) for r in notes(paper)] == [("run-1", s, LINE) for s in ("inventory", "normalize", "body")]


def test_two_distinct_lines_both_print_once_and_a_new_run_prints_again_and_replaces_the_notes(paper, monkeypatch, capsys):
    other = "facts: nocite model=text static=citation"
    monkeypatch.setenv(facts.RUN_ENV, "run-1")
    as_new_process("inventory", monkeypatch)
    facts.log_once(LINE)
    facts.log_once(other)
    as_new_process("front", monkeypatch)
    facts.log_once(LINE)
    facts.log_once(other)
    assert capsys.readouterr().err.splitlines() == [LINE, other]
    monkeypatch.setenv(facts.RUN_ENV, "run-2")
    as_new_process("inventory", monkeypatch)
    facts.log_once(LINE)
    assert capsys.readouterr().err == LINE + "\n"
    assert {r["run"] for r in notes(paper)} == {"run-2"}                  # the file keeps the latest run only


def test_a_stage_run_alone_prints_its_lines_and_without_a_paper_folder_only_the_process_set_dedupes(paper, monkeypatch, capsys):
    facts.log_once(LINE)
    as_new_process("normalize", monkeypatch)                              # no pipeline: another process is another run
    facts.log_once(LINE)
    assert capsys.readouterr().err == LINE + "\n" + LINE + "\n"
    monkeypatch.setattr(facts, "_PAPER_ID", "no-such-paper")
    facts._LOGGED.clear()
    facts.log_once(LINE)
    facts.log_once(LINE)
    assert capsys.readouterr().err == LINE + "\n"
    monkeypatch.setattr(facts, "_PAPER_ID", None)
    facts._LOGGED.clear()
    facts.log_once(LINE)
    assert capsys.readouterr().err == LINE + "\n"


def test_every_facts_line_goes_through_log_once(paper, monkeypatch, capsys):
    """the registry's own disagreement line, the float one, the no_print / fixed_text ones: one path."""
    monkeypatch.setenv(facts.RUN_ENV, "run-1")
    rows = [{"name": "cite", "what": "command", "role": "text", "origin": "package", "package": "natbib"}]
    for stage in ("normalize", "body", "links"):
        as_new_process(stage, monkeypatch)
        facts.set_rows(rows)
    assert capsys.readouterr().err == "facts: cite model=text static=citation\n"
    assert len(notes(paper)) == 3


def test_the_pipeline_gives_every_stage_one_run_id():
    import pipeline
    src = Path(pipeline.__file__).read_text()
    assert "os.environ[\"LATEX_JATS_PIPELINE_RUN\"]" in src and facts.RUN_ENV == "LATEX_JATS_PIPELINE_RUN"


def test_the_typeset_view_uses_the_same_logger(paper, monkeypatch, capsys):
    from src import typeset
    monkeypatch.setenv(facts.RUN_ENV, "run-1")
    for stage in ("inventory", "fidelity"):
        as_new_process(stage, monkeypatch)
        typeset._log_once("facts: myfig model=graphic file_arg=1, but no definition of it")
    assert capsys.readouterr().err.count("facts: myfig") == 1 and len(notes(paper)) == 2


# ---------------------------------------------------------------- a6
DIGEST = {"macro_table": [], "heading_commands": [], "non_heading_commands": [], "theorems": [], "environments": [],
          "other_definitions": [], "external_names": []}


def facts_file(folder: Path, rows: list[dict]) -> None:
    (folder / "latex_digest.json").write_text(json.dumps(DIGEST), encoding="utf-8")
    (folder / "facts.json").write_text(json.dumps({"schema_version": 1, "digest_sha256": facts.digest_hash(DIGEST),
                                                   "main_flat_sha256": None, "roles": rows}), encoding="utf-8")


ROWS = [
    {"name": "mycode", "what": "environment", "role": "verbatim", "origin": "package", "package": "fancyvrb"},
    {"name": "printmylist", "what": "command", "role": "generated_list", "origin": "package", "package": "mylists"},
    {"name": "tableofcontents", "what": "command", "role": "generated_list", "origin": "latex-kernel"},
]


def registry() -> dict:
    return {"verbatim": texutil.extra_verbatim_envs(), "generated": sorted(layout._GENERATED_LISTS),
            "floats": dict(digest_forms.registered_float_envs())}


def test_both_registration_paths_give_the_same_registry_for_the_same_facts(paper):
    facts_file(paper, ROWS)
    with mock.patch.object(digest_forms, "verbatim_env_names", lambda d: ("codeblock",)), \
            mock.patch.object(digest_forms, "generated_list_commands", lambda d: ("printdigestlist",)), \
            mock.patch.object(digest_forms, "float_envs", lambda d: {"scheme": {"label": "Scheme"}}):
        digest_forms.register_for_paper(PID)
        via_stage = registry()
        clear_registries()
        with mock.patch.object(inventory, "typeset"):   # the stage also hands the digest to the typeset view: not the registry
            inventory.register_facts(PID)
        via_inventory = registry()
    assert via_stage == via_inventory
    assert via_stage["verbatim"] == ("codeblock", "mycode")                  # the digest's UNION the model's
    assert via_stage["generated"] == ["printdigestlist", "printmylist", "tableofcontents"]
    assert via_stage["floats"] == {"scheme": {"label": "Scheme"}}


def test_without_a_digest_the_inventory_registers_nothing_extra(paper):
    inventory.register_facts(PID)                                              # a first run: nothing exists yet
    assert registry() == {"verbatim": (), "generated": [], "floats": {}}


def test_the_inventory_records_which_registries_it_read_and_the_facts_stage_rebuilds_it_when_they_change(paper):
    import digest_facts
    facts_file(paper, ROWS)
    digest_forms.register_for_paper(PID)
    assert inventory.facts_registries() == {"verbatim": ["mycode"], "generated_lists": ["printmylist", "tableofcontents"]}
    inv = paper.parent / "02_inventory"
    inv.mkdir()
    (inv / "source_inventory.json").write_text(json.dumps({"words_total": 1}), encoding="utf-8")
    with mock.patch("digest_facts.subprocess.call") as call:
        digest_facts.refresh_inventory(PID)
        assert call.call_count == 1                                            # stored without the key: rebuilt once
        (inv / "source_inventory.json").write_text(json.dumps({"facts_registries": inventory.facts_registries()}), encoding="utf-8")
        call.reset_mock()
        digest_facts.refresh_inventory(PID)
        assert call.call_count == 0                                            # the same registries: left alone
    clear_registries()
    with mock.patch("digest_facts.subprocess.call") as call:
        digest_facts.refresh_inventory(PID)
        assert call.call_count == 1                                            # facts gone: its count is stale the other way
