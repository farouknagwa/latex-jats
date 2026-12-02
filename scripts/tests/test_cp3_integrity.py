"""CP3 gates: FIX-14a/b/d/e/f/g, N-03, paid lock, budget foresight, CHK-03/06/09/10."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT_DIR = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(SCRIPT_DIR))

from src.integrity import ExcuseReason, classify_unused  # noqa: E402
from src.formula_symbols import symbol_problems  # noqa: E402
from src.texutil import INTERNAL_RX, collect_macros  # noqa: E402
from body import (  # noqa: E402
    CodeError, LEAK_RX, check_fragment, decision_problems, n03_precheck,
    paid_regate_allowed, printed_words, recheck_cache, sanitize_hidden_markup,
)
from links import EQ_RE, enumerator_rule  # noqa: E402
from validate import fingerprint  # noqa: E402
from lxml import etree  # noqa: E402
from src import ledger  # noqa: E402


class ClassifyUnused(unittest.TestCase):
    def test_heading_accepted(self):
        self.assertEqual(classify_unused("Abstract", "heading"), ExcuseReason.HEADING_WORD)

    def test_content_rejected(self):
        self.assertIsNone(classify_unused("We propose a new method for X.", "duplicate"))

    def test_float_caption_from_source(self):
        caps = ["A long caption about the model architecture and results on GLUE."]
        text = "A long caption about the model architecture and results"
        self.assertEqual(
            classify_unused(text, "figure caption", captions=caps),
            ExcuseReason.FLOAT_CAPTION,
        )

    def test_float_caption_not_from_xml_alone(self):
        # Front gate: float-caption requires a source \caption; XML alone must not yield FLOAT_CAPTION
        cls = classify_unused("A long caption about the model", "figure caption",
                              xml_texts=["A long caption about the model architecture"],
                              captions=[])
        self.assertIsNot(cls, ExcuseReason.FLOAT_CAPTION)


class AuthorOrderFront(unittest.TestCase):
    def test_swapped_authors_rejected(self):
        import re
        region = r"\author{Alice Smith \and Bob Jones}"
        stripped = re.sub(r"\\(?:thanks|footnote)\s*\{(?:[^{}]|\{[^{}]*\})*\}", " ", region)
        authors = [{"given": "Bob", "surname": "Jones"}, {"given": "Alice", "surname": "Smith"}]
        positions = []
        for a in authors:
            full = f"{a['given']} {a['surname']}"
            m = re.search(re.escape(full), stripped, re.I)
            positions.append(m.start() if m else -1)
        located = [p for p in positions if p >= 0]
        self.assertNotEqual(located, sorted(located))


class Fix14dPrintedWords(unittest.TestCase):
    def test_multicolumn_keeps_content_only(self):
        need = printed_words(r"\multicolumn{2}{l}{\textbf{Prompt}}")
        self.assertEqual(sorted(need.elements()), ["prompt"])

    def test_display_none_rejected(self):
        probs = check_fragment(
            '<styled-content style="display:none">r</styled-content>', False)
        self.assertTrue(any("hidden" in p for p in probs))

    def test_extra_plot_rejected(self):
        probs = decision_problems(
            r"\begin{tikzpicture} \end{tikzpicture}",
            "plot coordinates of the figure",
            "text",
        )
        self.assertTrue(any("extra" in p for p in probs))

    def test_formula_expansion_not_extra(self):
        # MathML / tex-math bodies are expansions of XJATS tokens, not prose extras.
        src = r"XJATSINL0001X Sample minibatch."
        xml = (
            '<inline-formula><tex-math><![CDATA[x]]></tex-math>'
            '<mml:math><mml:mi>x</mml:mi></mml:math></inline-formula> Sample minibatch.'
        )
        probs = decision_problems(src, xml, "xml")
        self.assertFalse(any("extra" in p for p in probs), probs)

    def test_recheck_quarantines_bad_cache(self):
        cache = {
            "k1": {"source": r"\makebox[0pt][r]{}", "value": '<styled-content style="display:none">r</styled-content>', "action": "xml"},
            "k2": {"source": "Hello world", "value": "Hello world", "action": "text"},
        }
        keep = recheck_cache(cache)
        self.assertNotIn("k1", keep)
        self.assertIn("k2", keep)

    def test_braced_glue_drop_ok(self):
        self.assertEqual(decision_problems(r"\vspace{1 cm}", "", "drop"), [])
        self.assertEqual(decision_problems(r"\hspace{0.8 ex}", "", "drop"), [])

    def test_hskip_glue_text_rejected(self):
        probs = decision_problems(
            r"\hskip 0.9em plus 0.3em minus 0.3em",
            "0.9em plus 0.3em minus 0.3em",
            "text",
        )
        self.assertTrue(any("extra" in p for p in probs), probs)

    def test_abbrev_and_greek_glyph_ok(self):
        self.assertEqual(decision_problems(r"\eg", "e.g.", "text"), [])
        self.assertEqual(decision_problems(r"\Phi{}", "\u03a6", "text"), [])

    def test_textls_amount_not_a_word(self):
        self.assertEqual(decision_problems(r"\textls[200]{SPACED WORDS}", "SPACED WORDS", "text"), [])

    def test_latex_action_uses_printed_words(self):
        src = r"\begin{table*}[t]\begin{tabular}{cc} A & B \\\end{tabular}"
        val = r"\begin{table}\begin{tabular}{cc} A & B \\\end{tabular}"
        probs = decision_problems(src, val, "latex")
        self.assertFalse(any("extra" in p for p in probs), probs)


class Fix14eSymbols(unittest.TestCase):
    def test_index_swap_rejected(self):
        self.assertTrue(symbol_problems(r"a_{ij}", r"a_{ji}"))

    def test_script_canon_accepted(self):
        self.assertEqual(symbol_problems(r"x^2_i", r"x_i^2"), [])

    def test_limits_move_accepted(self):
        self.assertEqual(symbol_problems(r"\sum\limits_{j}^{2}", r"\sum^2\limits_{j}"), [])


class Fix14fFingerprint(unittest.TestCase):
    def test_order_change_detected(self):
        MML = "http://www.w3.org/1998/Math/MathML"
        a = etree.fromstring(f'<p xmlns:mml="{MML}">Hello world. Goodbye moon.</p>')
        b = etree.fromstring(f'<p xmlns:mml="{MML}">Goodbye moon. Hello world.</p>')
        wa, ta, ia, sa = fingerprint(a)
        wb, tb, ib, sb = fingerprint(b)
        self.assertEqual(wa, wb)
        self.assertNotEqual(sa, sb)


class Fix14gMacros(unittest.TestCase):
    def test_internal_rx_sees_at(self):
        self.assertTrue(INTERNAL_RX.search(r"\protected@xdef\x{y}"))

    def test_footnoteref_rewritten(self):
        src = r"\newcommand{\footnoteref}[1]{\protected@xdef\@thefnmark{\ref{#1}}\@footnotemark}"
        macros, skipped, _ = collect_macros(src)
        self.assertIn("footnoteref", macros)
        self.assertEqual(macros["footnoteref"].body, r"\textsuperscript{\ref{#1}}")


class N03Precheck(unittest.TestCase):
    def test_split_at_internal(self):
        nodes = [{"key": "k", "text": r"\protected", "before": "", "after": "@xdefthefnmark{1}"}]
        with self.assertRaises(CodeError):
            n03_precheck(nodes)

    def test_leak_context(self):
        nodes = [{"key": "k", "text": "x", "before": "protected@xdef", "after": ""}]
        with self.assertRaises(CodeError):
            n03_precheck(nodes)


class PaidLock(unittest.TestCase):
    """The paid re-ask of undecided raw nodes is open by default, bounded by the run caps."""

    def test_open_by_default_with_the_configured_caps(self):
        from src.config import CONFIG
        self.assertIs(CONFIG["body_raw_regate_paid"], True)
        self.assertTrue(paid_regate_allowed())

    def test_config_false_closes_it(self):
        from src.config import CONFIG
        with mock.patch.dict(CONFIG, {"body_raw_regate_paid": False}):
            self.assertFalse(paid_regate_allowed())
            with mock.patch.dict(os.environ, {"LATEX_JATS_APPROVE_PAID_REGATE": "1"}, clear=False):
                self.assertFalse(paid_regate_allowed(), "the old env key must not reopen a closed config")

    def test_missing_config_key_means_open(self):
        from src.config import CONFIG
        cfg = {k: v for k, v in CONFIG.items() if k != "body_raw_regate_paid"}
        with mock.patch("src.config.CONFIG", cfg):
            self.assertTrue(paid_regate_allowed())

    def test_a_missing_run_cap_closes_it(self):
        from src.config import CONFIG
        for missing in ("max_usd_per_paper_run", "max_usd_run"):
            bud = {k: v for k, v in CONFIG["budget"].items() if k != missing}
            with mock.patch.dict(CONFIG, {"budget": bud}), mock.patch.dict(os.environ, {}, clear=False):
                for var in ("LATEX_JATS_MAX_USD_PER_PAPER_RUN", "LATEX_JATS_MAX_USD_RUN"):
                    os.environ.pop(var, None)
                self.assertFalse(paid_regate_allowed(), missing)

    def test_old_env_key_is_ignored(self):
        with mock.patch.dict(os.environ, {"LATEX_JATS_APPROVE_PAID_REGATE": "0"}, clear=False):
            self.assertTrue(paid_regate_allowed())
        with mock.patch.dict(os.environ, {"LATEX_JATS_APPROVE_PAID_REGATE": "1"}, clear=False):
            self.assertTrue(paid_regate_allowed())

    def test_flag_is_an_accepted_no_op_with_a_note(self):
        import subprocess
        import sys
        from pathlib import Path
        script = Path(__file__).resolve().parents[1] / "body.py"
        helptext = subprocess.run([sys.executable, "-B", str(script), "-h"], capture_output=True, text=True).stdout
        self.assertIn("--approve-paid-regate", " ".join(helptext.split()))
        self.assertIn("no longer needed", " ".join(helptext.split()))
        src = script.read_text(encoding="utf-8")
        self.assertNotIn('environ["LATEX_JATS_APPROVE_PAID_REGATE"]', src)  # the flag sets nothing
        self.assertIn("close it with body_raw_regate_paid=false", src)

    def test_quarantine_message_names_the_real_switch(self):
        from pathlib import Path
        src = (Path(__file__).resolve().parents[1] / "body.py").read_text(encoding="utf-8")
        self.assertIn("quarantined (paid re-ask closed: ", src)
        self.assertIn("set body_raw_regate_paid to true and keep budget.max_usd_per_paper_run", src)
        self.assertNotIn("need body_raw_regate_paid + --approve-paid-regate", src)


class BudgetForesight(unittest.TestCase):
    def test_projected_over_run_cap_refused(self):
        rid = "test-run-cp3-budget"
        with mock.patch.dict(os.environ, {
            "LATEX_JATS_RUN_ID": rid,
            "LATEX_JATS_MAX_USD_RUN": "0.01",
            "LATEX_JATS_MAX_USD_PER_PAPER_RUN": "0.80",
            "LATEX_JATS_MAX_USD_PER_PAPER": "100.0",
        }, clear=False):
            with tempfile.TemporaryDirectory() as td:
                with mock.patch.object(ledger, "spend_report_dir", return_value=Path(td)):
                    Path(td).mkdir(parents=True, exist_ok=True)
                    (Path(td) / "spend_report.jsonl").write_text(
                        json.dumps({"run_id": rid, "usd": 0.009, "paper": "x"}) + "\n",
                        encoding="utf-8",
                    )
                    with mock.patch.object(ledger, "total_usd", return_value=0.0):
                        with mock.patch.object(ledger, "seed_if_missing", return_value=None):
                            with mock.patch.object(ledger, "run_spend_from_ledger", return_value=0.0):
                                with self.assertRaises(ledger.BudgetExceeded):
                                    ledger.check_budget("dummy-paper-cp3", projected=0.005)

    def test_lifetime_above_run_cap_still_allows_run_spend(self):
        rid = "test-run-cp3-lifetime"
        with mock.patch.dict(os.environ, {
            "LATEX_JATS_RUN_ID": rid,
            "LATEX_JATS_MAX_USD_PER_PAPER_RUN": "0.80",
            "LATEX_JATS_MAX_USD_RUN": "5.00",
            "LATEX_JATS_MAX_USD_PER_PAPER": "100.0",
        }, clear=False):
            with tempfile.TemporaryDirectory() as td:
                with mock.patch.object(ledger, "spend_report_dir", return_value=Path(td)):
                    with mock.patch.object(ledger, "total_usd", return_value=26.0):
                        with mock.patch.object(ledger, "seed_if_missing", return_value=None):
                            with mock.patch.object(ledger, "run_spend_from_ledger", return_value=0.0):
                                ledger.check_budget("1910.10683v4", projected=0.05)
                                with self.assertRaises(ledger.BudgetExceeded):
                                    with mock.patch.object(ledger, "run_spend_from_ledger", return_value=0.0):
                                        ledger.check_budget("1910.10683v4", projected=0.81)


class Chk10Enumerator(unittest.TestCase):
    def test_same_function_as_fix09(self):
        text = "Part (1) of the proof and Part (2) follow."
        m = EQ_RE.search(text)
        self.assertTrue(enumerator_rule(text, m))



class Chk06AuthorsGivenNames(unittest.TestCase):
    def test_given_names_field_used(self):
        """front.json uses given_names; surname-only must not match inside colorlinks."""
        from fidelity import check_authors
        from lxml import etree
        front = {"authors": [
            {"given_names": "Wei", "surname": "Li"},
            {"given_names": "Peter J.", "surname": "Liu"},
        ]}
        flat = (
            r"\hypersetup{colorlinks=true, linkcolor=blue}"
            r"\author{Wei Li and Peter J. Liu}"
        )
        root = etree.fromstring(
            b"<article><contrib-group>"
            b"<contrib contrib-type=\"author\"><name><surname>Li</surname>"
            b"<given-names>Wei</given-names></name></contrib>"
            b"<contrib contrib-type=\"author\"><name><surname>Liu</surname>"
            b"<given-names>Peter J.</given-names></name></contrib>"
            b"</contrib-group></article>"
        )
        r = check_authors(front, flat, root)
        self.assertTrue(r["ok"], r)


class LeakRegex(unittest.TestCase):
    def test_tight_pattern(self):
        self.assertTrue(LEAK_RX.search("xdefthefnmark"))
        self.assertTrue(LEAK_RX.search("protected@xdef"))
        self.assertFalse(LEAK_RX.search("user@example.com"))


    def test_recheck_sanitizes_layout_display_none(self):
        """2203.02155v1 fig8: DN wrapping column-spec residue is stripped; table kept at $0."""
        src = (
            r"\begin{tabular}{p{0.48\linewidth} p{0.48\linewidth}}"
            r"\multicolumn{2}{p{0.95\linewidth}}{Prompt text here for the table cell content.}"
            r"\end{tabular}"
        )
        # enough overlapping words so bag check passes after strip
        val = (
            '<table-wrap><table><tbody><tr><td>'
            '<styled-content style="display:none">2 p 0.95</styled-content>'
            '<p>Prompt text here for the table cell content.</p>'
            '</td></tr></tbody></table></table-wrap>'
        )
        self.assertTrue(any("hidden" in p for p in decision_problems(src, val, "xml")))
        cleaned = sanitize_hidden_markup(val)
        self.assertNotIn("display:none", cleaned)
        self.assertEqual(decision_problems(src, cleaned, "xml"), [])
        keep = recheck_cache({"k": {"source": src, "value": val, "action": "xml"}})
        self.assertIn("k", keep)
        self.assertEqual(keep["k"].get("sanitized"), "stripped-hidden-styled-content")
        self.assertNotIn("display:none", keep["k"]["value"])


if __name__ == "__main__":
    unittest.main()
