"""pytest hooks: Swig exit warning filter, mutation catch table on pass, spend isolation,
os.environ restored after each test module, the kill switch lifted only per test
(fixture `model_calls_allowed`)."""
from __future__ import annotations

import atexit
import os
import shutil
import tempfile
import warnings

import pytest

os.environ.pop("LATEX_JATS_RUN_ID", None)
os.environ.pop("LATEX_JATS_PIPELINE_RUN", None)
_SESSION_SPEND = tempfile.mkdtemp(prefix="latex_jats_test_spend_")
os.environ["LATEX_JATS_SPEND_DIR"] = _SESSION_SPEND
atexit.register(shutil.rmtree, _SESSION_SPEND, True)  # the session's spend folder is removed at exit


@pytest.fixture
def model_calls_allowed(monkeypatch):
    """For tests that stub the network call (llm.generate / the client): LATEX_JATS_NO_MODEL is
    removed for this one test and restored after it. A module must use this fixture
    (pytestmark = pytest.mark.usefixtures("model_calls_allowed")), never os.environ.pop at
    import time, which removed the kill switch for the whole session."""
    monkeypatch.delenv("LATEX_JATS_NO_MODEL", raising=False)

_SWIG_MSG = r"builtin type swigvarlink has no __module__ attribute"


@pytest.fixture(autouse=True)
def _isolate_spend(tmp_path, monkeypatch):
    monkeypatch.delenv("LATEX_JATS_RUN_ID", raising=False)
    monkeypatch.delenv("LATEX_JATS_PIPELINE_RUN", raising=False)
    monkeypatch.setenv("LATEX_JATS_SPEND_DIR", str(tmp_path / "spend"))


@pytest.fixture(autouse=True, scope="module")
def _restore_environ_per_module():
    """Each test module gets os.environ back as it found it, so a module that sets a switch
    (e.g. LATEX_JATS_NO_MODEL=1 in test_mutations' setUpModule) cannot leak it into later
    modules (rerun6: 3 false ModelBlocked failures in test_parallel / test_scale_resilience /
    test_truncated_reply). Wraps setUpModule/tearDownModule (outer, module-scoped fixture)."""
    saved = dict(os.environ)
    yield
    if dict(os.environ) != saved:
        os.environ.clear()
        os.environ.update(saved)


def _ignore_swigvarlink() -> None:
    warnings.filterwarnings("ignore", message=_SWIG_MSG, category=DeprecationWarning)


_ignore_swigvarlink()
atexit.register(_ignore_swigvarlink)


def pytest_terminal_summary(terminalreporter, exitstatus, config):  # noqa: ARG001
    try:
        import test_mutations
    except ImportError:
        return
    report = getattr(test_mutations, "CATCH_REPORT", "")
    if report and exitstatus == 0:
        terminalreporter.write_sep("=", "mutation catch table")
        terminalreporter.write_line(report)
