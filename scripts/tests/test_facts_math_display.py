"""facts role math_display: a verified display-math environment the archive does not define (IEEEeqnarray, empheq, ...)
is display math for scan_math, the PMC wrapper and the label scanner; the static table stays, a local name is the
code's own reading, and with no facts everything is as before."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import facts, jats_walk, texutil  # noqa: E402


def _row(name, numbering=None, origin="package", **kw):
    r = {"name": name, "what": "environment", "role": "math_display", "origin": origin,
         "package": "" if origin in ("local", "latex-kernel") else "IEEEtrantools"}
    if numbering:
        r["numbering"] = numbering
    return {**r, **kw}


TEXT = (r"A \begin{IEEEeqnarray}{rCl} x &=& 1 \label{a}\\ y &=& 2 \nonumber \end{IEEEeqnarray} B "
        r"\begin{myeq} z \end{myeq} C $q$")


def setup_function(_f):
    facts.clear()


def teardown_function(_f):
    facts.clear()


def test_no_facts_is_the_static_table():
    assert texutil.math_envs() is texutil.MATH_ENVS
    assert [s.env for s in texutil.scan_math(TEXT)] == ["$"]  # only the inline formula: the environments are not math
    assert not texutil.is_display_env(r"\begin{IEEEeqnarray}{r}x\end{IEEEeqnarray}")


def test_rows_numbering_gives_one_number_per_numbered_row():
    facts.set_rows([_row("IEEEeqnarray", "rows")])
    spans = [s for s in texutil.scan_math(TEXT) if s.env == "IEEEeqnarray"]
    assert len(spans) == 1 and spans[0].display
    assert spans[0].rows == [(["a"], None)]       # row 1 numbered with its label, row 2 has \nonumber
    assert spans[0].numbered
    assert texutil.clean_formula(spans[0]).startswith(r"\begin{IEEEeqnarray}{rCl}")  # kept whole in tex-math
    assert texutil.is_display_env(r"\begin{IEEEeqnarray}{r}x\end{IEEEeqnarray}")     # no $$ wrapper around it


def test_whole_numbering_is_one_row_and_none_is_no_number():
    facts.set_rows([_row("IEEEeqnarray", "whole"), _row("myeq", "none")])
    spans = {s.env: s for s in texutil.scan_math(TEXT.replace(r"\nonumber", ""))}
    assert len(spans["IEEEeqnarray"].rows) == 1
    assert spans["myeq"].rows == [] and not spans["myeq"].numbered


def test_a_row_without_numbering_invents_no_number():
    facts.set_rows([_row("IEEEeqnarray")])
    s = [x for x in texutil.scan_math(TEXT) if x.env == "IEEEeqnarray"][0]
    assert s.display and s.rows == [] and not s.numbered


def test_local_names_are_the_codes_reading():
    facts.set_rows([_row("IEEEeqnarray", "rows", origin="local")])
    assert texutil.math_envs() is texutil.MATH_ENVS
    assert [s.env for s in texutil.scan_math(TEXT)] == ["$"]


def test_static_names_and_core_environments_are_untouched():
    facts.set_rows([_row("align", "none", origin="latex-kernel"), _row("equation", "none", origin="latex-kernel")])
    assert texutil.math_envs() is texutil.MATH_ENVS
    s = texutil.scan_math(r"\begin{align} a &= b \end{align}")[0]
    assert len(s.rows) == 1  # the model's `none` does not remove a static number


def test_label_scanner_calls_the_environment_a_formula():
    facts.clear()
    tex = r"\begin{IEEEeqnarray}{r} x \label{k} \end{IEEEeqnarray}"
    assert jats_walk.label_kinds(tex).get("k") is None
    facts.set_rows([_row("IEEEeqnarray", "whole")])
    assert jats_walk.label_kinds(tex).get("k") == "disp-formula"
