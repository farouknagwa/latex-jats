"""Phase 4: the `counters` call (digest_counters.py), its reading side (src/counters.py, src/conditionals.py) and the
consumers it switches (live_text, equation numbers, float numbering, panel labels, footnote labels, theorem numbers).
All offline: the model is a stub."""
from __future__ import annotations

import io
import json
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import cost  # noqa: E402,F401  (ledger imports it lazily; first imported under TempPaper's paper_dir patch it would keep the temp folder)
import digest_counters as DC  # noqa: E402
from digest_counters import ConditionalRow, CounterRow, DigestCounters  # noqa: E402
from src import conditionals, counters as C, texutil  # noqa: E402
from src.llm import ModelBlocked, ModelFailed  # noqa: E402
from test_digest_facts import FakeAsk  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402

FLAT = r"""\documentclass[12pt]{article}
\newif\ifsimlong
\simlongfalse
\renewcommand{\theequation}{S\arabic{equation}}
\numberwithin{figure}{section}
\begin{document}
\section{Intro}
\begin{equation} x = 1 \end{equation}
\begin{figure}\caption{a}\end{figure}
\ifsimlong Long text. \else Short text. \fi
\appendix
\section{More}
\begin{equation} y = 2 \end{equation}
\end{document}
"""

DIGEST = {"macro_table": [], "heading_commands": [], "non_heading_commands": [], "theorems": [], "environments": [],
          "other_definitions": [], "external_names": []}

EQ = r"\renewcommand{\theequation}{S\arabic{equation}}"
FIG = r"\numberwithin{figure}{section}"


def good_counters():
    return [
        CounterRow(counter="equation", format=r"S\arabic{equation}", source=EQ),
        CounterRow(counter="figure", format=r"\thesection.\arabic{figure}", reset_by=["section"], source=FIG),
    ]


def good_conditionals():
    return [ConditionalRow(name="ifsimlong", kind="newif", value="false", source="\\newif\\ifsimlong\n\\simlongfalse")]


class Fixture(TempPaper):
    def setUp(self):
        super().setUp()
        C.clear()
        src = self.dir / "01_sources"
        (src / "files").mkdir(parents=True)
        (src / "main_flat.tex").write_text(FLAT, encoding="utf-8")
        (self.dir / "03_latex_digest").mkdir()
        self.digest_path = self.dir / "03_latex_digest" / "latex_digest.json"
        self.digest_path.write_text(json.dumps(DIGEST), encoding="utf-8")

    def tearDown(self):
        C.clear()
        super().tearDown()

    def paper(self):
        return DC.build_paper(self.pid)[0]

    def verify(self, counters=None, conds=None):
        p = self.paper()
        asked = DC.candidate_keys(p)
        return DC.verify(counters if counters is not None else good_counters(),
                         conds if conds is not None else good_conditionals(), asked, p)

    def problems(self, counters=None, conds=None):
        per, whole, _w, _a = self.verify(counters, conds)
        return whole + [p for ps in per.values() for p in ps]


class Census(Fixture):
    def test_candidates_are_measured_from_the_source(self):
        p = self.paper()
        self.assertEqual(DC.candidate_keys(p), [("counter", "equation"), ("counter", "figure"), ("cond", "if", "ifsimlong")])

    def test_measured_format_and_reset(self):
        p = self.paper()
        m = DC.measured_for(p, "equation", "body")
        self.assertEqual((m.fmt, m.status), (r"S\arabic{equation}", "source"))
        m = DC.measured_for(p, "figure", "body")
        self.assertEqual((m.fmt, m.resets, m.status), (r"\thesection.\arabic{figure}", {"section"}, "source"))

    def test_code_reads_the_conditional_value(self):
        cand = self.paper().conds[("if", "ifsimlong")]
        self.assertEqual((cand.value, cand.declared_in), (False, "main_flat.tex"))

    def test_unused_counters_are_not_asked(self):
        flat = FLAT.replace(r"\begin{figure}\caption{a}\end{figure}", "")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        self.assertNotIn(("counter", "table"), DC.candidate_keys(self.paper()))

    def test_hyperref_anchor_counter_is_not_a_candidate(self):
        flat = FLAT.replace(r"\numberwithin", r"\renewcommand{\theHalgorithm}{\arabic{algorithm}}" + "\n" + r"\numberwithin")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        self.assertNotIn(("counter", "Halgorithm"), DC.candidate_keys(self.paper()))


class Verification(Fixture):
    def test_good_rows_pass_with_a_witness(self):
        per, whole, wit, _ = self.verify()
        self.assertEqual((per, whole), ({}, []))
        self.assertIn("format as the paper writes it", wit["counter:equation:body"])
        self.assertIn("cond:if:ifsimlong", wit)

    def test_missing_counter_and_conditional(self):
        probs = self.problems(good_counters()[:1], [])
        self.assertTrue(any("missing body row(s) for counter(s): figure" in p for p in probs))
        self.assertTrue(any("missing row(s) for conditional(s): \\ifsimlong" in p for p in probs))

    def test_duplicate_rows(self):
        probs = self.problems(good_counters() + good_counters()[:1], good_conditionals() * 2)
        self.assertTrue(any("equation (body): 2 rows" in p for p in probs))
        self.assertTrue(any("ifsimlong: 2 rows" in p for p in probs))

    def test_extra_rows_are_not_asked(self):
        extra = CounterRow(counter="table", format=r"\arabic{table}")
        extra_k = ConditionalRow(name="ifother", kind="newif", value="unknown")
        probs = self.problems(good_counters() + [extra], good_conditionals() + [extra_k])
        self.assertTrue(any("counter table: not in the list asked" in p for p in probs))
        self.assertTrue(any("conditional ifother: not in the list asked" in p for p in probs))

    def test_conditional_value_must_agree_with_the_measurement(self):
        wrong = [ConditionalRow(name="ifsimlong", kind="newif", value="true", source="\\newif\\ifsimlong\n\\simlongfalse")]
        probs = self.problems(conds=wrong)
        self.assertTrue(any("ifsimlong" in p and "false" in p for p in probs), probs)

    def test_unknown_is_accepted_and_never_a_contradiction(self):
        unk = [ConditionalRow(name="ifsimlong", kind="newif", value="unknown")]
        self.assertEqual(self.problems(conds=unk), [])

    def test_conditional_source_must_be_verbatim(self):
        bad = [ConditionalRow(name="ifsimlong", kind="newif", value="false", source="\\simlongoff")]
        self.assertTrue(any("verbatim" in p for p in self.problems(conds=bad)))

    def test_counter_source_must_be_verbatim(self):
        rows = good_counters()
        rows[0] = CounterRow(counter="equation", format=r"S\arabic{equation}", source=r"\renewcommand{\theequation}{T\arabic{equation}}")
        self.assertTrue(any("verbatim" in p for p in self.problems(rows)))

    def test_format_must_say_what_the_source_sets(self):
        rows = good_counters()
        rows[0] = CounterRow(counter="equation", format=r"\arabic{equation}", source=EQ)
        self.assertTrue(any("S\\arabic{equation}" in p for p in self.problems(rows)))

    def test_format_probe_rejects_a_label_that_does_not_change(self):
        rows = good_counters()
        rows[0] = CounterRow(counter="equation", format="S", source=EQ)
        self.assertTrue(any("probe" in p for p in self.problems(rows)))

    def test_format_probe_rejects_an_unknown_command(self):
        rows = good_counters()
        rows[0] = CounterRow(counter="equation", format=r"\fancy{equation}", source=EQ)
        self.assertTrue(any("probe" in p for p in self.problems(rows)))

    def test_reset_by_must_name_an_existing_counter(self):
        rows = good_counters()
        rows[1] = CounterRow(counter="figure", format=r"\thesection.\arabic{figure}", reset_by=["section", "nosuch"], source=FIG)
        self.assertTrue(any("'nosuch' is not a counter" in p for p in self.problems(rows)))

    def test_reset_the_source_makes_cannot_be_left_out(self):
        rows = good_counters()
        rows[1] = CounterRow(counter="figure", format=r"\thesection.\arabic{figure}", source=FIG)
        self.assertTrue(any("reset_by must include" in p for p in self.problems(rows)))

    def test_changing_a_default_needs_a_source_or_an_origin(self):
        flat = FLAT.replace(EQ, "")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        rows = good_counters()
        rows[0] = CounterRow(counter="equation", format=r"S\arabic{equation}")
        self.assertTrue(any("nothing in the paper changes" in p for p in self.problems(rows)))
        rows[0] = CounterRow(counter="equation", format=r"S\arabic{equation}", origin="class-knowledge", reason="the class prefixes S")
        self.assertEqual(self.problems(rows), [])

    def test_package_origin_needs_a_loaded_package(self):
        flat = FLAT.replace(EQ, "")
        (self.dir / "01_sources" / "main_flat.tex").write_text(flat, encoding="utf-8")
        rows = good_counters()
        rows[0] = CounterRow(counter="equation", format=r"S\arabic{equation}", origin="package", package="nopkg", reason="x")
        self.assertTrue(any("not loaded" in p for p in self.problems(rows)))

    def test_failed_rows_are_dropped_not_defaulted(self):
        rows = good_counters()
        rows[0] = CounterRow(counter="equation", format="S", source=EQ)
        gc, gk, dropped = DC.accepted_rows(rows, good_conditionals(), DC.candidate_keys(self.paper()), self.paper())
        self.assertEqual([r["counter"] for r in gc], ["figure"])
        self.assertEqual([d["counter"] for d in dropped], ["equation"])
        self.assertEqual([r["name"] for r in gk], ["ifsimlong"])

    def test_merge_kept_row_verified_earlier_survives_a_later_regression(self):
        kept_c = {("equation", "body"): {"counter": "equation", "region": "body", "format": r"S\arabic{equation}"}}
        out_c, out_k, d = DC.merge_kept([], [], [{"kind": "counter", "counter": "equation", "region": "body", "problems": ["x"]}], kept_c, {})
        self.assertEqual([r["counter"] for r in out_c], ["equation"])
        self.assertEqual(d, [])


class Expander(unittest.TestCase):
    def test_numbers_and_styles(self):
        self.assertEqual(C.number_in("roman", 4), "iv")
        self.assertEqual(C.number_in("Roman", 9), "IX")
        self.assertEqual(C.number_in("alph", 3), "c")
        self.assertEqual(C.number_in("Alph", 2), "B")
        self.assertEqual(C.number_in("fnsymbol", 2), "†")

    def test_expand(self):
        self.assertEqual(C.expand_format(r"S\arabic{equation}", {"equation": 3}), "S3")
        self.assertEqual(C.expand_format(r"\thesection.\arabic{figure}", {"figure": 2, "section": 4}, "body", {"section": "4"}), "4.2")
        self.assertEqual(C.expand_format(r"(\alph{subfigure})", {"subfigure": 2}), "(b)")

    def test_unknown_command_is_not_guessed(self):
        with self.assertRaises(C.Unexpandable):
            C.expand_format(r"\fancy{equation}", {"equation": 1})

    def test_probe(self):
        self.assertEqual(C.probe(r"S\arabic{equation}", "equation")[0], "S3")
        self.assertIsNone(C.probe("S", "equation")[0])
        self.assertIsNone(C.probe(r"\arabic{equation}\arabic{equation", "equation")[0])

    def test_default_formats(self):
        self.assertEqual(C.default_format("equation"), r"\arabic{equation}")
        self.assertEqual(C.default_format("section", "appendix"), r"\Alph{section}")

    def test_style_readers(self):
        self.assertEqual(C.parse_style(r"\Roman{theorem}", "theorem"), "Roman")
        self.assertEqual(C.parse_prefixed(r"\thesection.\arabic{figure}", "figure"), (r"\thesection", "arabic"))
        self.assertIsNone(C.parse_style(r"S\arabic{equation}", "equation"))


class Registry(unittest.TestCase):
    def setUp(self):
        C.clear()
        C._LOGGED.clear()

    def tearDown(self):
        C.clear()

    def test_no_rows_answers_none_everywhere(self):
        self.assertFalse(C.has_rows())
        self.assertIsNone(C.row("equation"))
        self.assertIsNone(C.float_plan("figure"))
        self.assertIsNone(C.sub_style("figure"))
        self.assertEqual(C.footnote_styles(), {})
        self.assertIsNone(C.theorem_style("theorem"))
        self.assertFalse(conditionals.active())

    def test_float_plans(self):
        def plan(fmt, resets=(), app=None):
            rows = [{"counter": "figure", "region": "body", "format": fmt, "reset_by": list(resets)}]
            if app:
                rows.append({"counter": "figure", "region": "appendix", "format": app, "reset_by": []})
            C.set_rows(rows, [])
            return C.float_plan("figure")
        self.assertEqual(plan(r"\arabic{figure}"), "arabic")
        self.assertEqual(plan(r"\thesection.\arabic{figure}", ["section"]), ("section", "thesection", True))
        self.assertEqual(plan(r"A.\arabic{figure}"), ("prefix", "A"))
        self.assertEqual(plan(r"\roman{figure}"), "unknown")
        self.assertIsNone(plan(r"\arabic{figure}", app=r"A.\arabic{figure}"))   # appendix differs: static + status note

    def test_sub_styles(self):
        C.set_rows([{"counter": "subfigure", "region": "body", "format": r"(\alph{subfigure})"}], [])
        self.assertEqual(C.sub_style("figure"), "alph")
        C.set_rows([{"counter": "subfigure", "region": "body", "format": r"\alph{subfigure}"}], [])
        self.assertEqual(C.sub_style("figure"), "bare:alph")

    def test_footnote_and_theorem_rows(self):
        C.set_rows([{"counter": "footnote", "region": "title", "format": r"\fnsymbol{footnote}"},
                    {"counter": "footnote", "region": "body", "format": r"\arabic{footnote}"},
                    {"counter": "lemma", "region": "body", "format": r"\Roman{lemma}"},
                    {"counter": "claim", "region": "body", "format": r"\thesection.\arabic{claim}", "reset_by": ["section"]}], [])
        self.assertEqual(C.footnote_styles(), {"title": "fnsymbol", "body": "arabic"})
        self.assertEqual(C.theorem_style("lemma"), "Roman")
        self.assertEqual(C.theorem_within("claim", r"\thesection.\arabic{claim}"), "section")
        self.assertIsNone(C.theorem_within("claim", r"\thesection.\Roman{claim}"))   # not what the model verified

    def test_disagreement_is_logged_once(self):
        err = io.StringIO()
        with redirect_stderr(err):
            C.log_disagreement("equation", "S3", "3")
            C.log_disagreement("equation", "S3", "3")
            C.log_disagreement("same", "3", "3")
        self.assertEqual(err.getvalue().count("counters: equation model=S3 static=3"), 1)
        self.assertNotIn("same", err.getvalue())

    def test_bad_rows_are_ignored(self):
        C.set_rows([{"counter": "equation", "region": "nowhere", "format": "x"}, {"counter": "equation", "region": "body"},
                    "junk"], [{"name": "ifx", "kind": "bogus", "value": "true"}])
        self.assertFalse(C.has_rows())

    def test_conditional_values_by_group(self):
        C.set_rows([], [{"name": "ifa", "kind": "newif", "value": "true"}, {"name": "ifb", "kind": "class_option", "value": "false"},
                        {"name": "draft", "kind": "toggle", "value": "true"}, {"name": "cm", "kind": "comment_env", "value": "false"},
                        {"name": "foo", "kind": "ifdefined", "value": "true"}, {"name": "ifc", "kind": "other", "value": "unknown"}])
        self.assertEqual(C.conditional_values(), {"if": {"ifa": True, "ifb": False}, "toggle": {"draft": True},
                                                  "env": {"cm": False}, "defined": {"foo": True}})
        self.assertEqual(C.unknown_conditionals(), ["ifc"])
        self.assertIn("ifc", C.notes()[0])


class LiveText(unittest.TestCase):
    TEXT = (r"\newif\ifsimlong \simlongfalse" "\n"
            r"A \ifsimlong long \else short \fi B." "\n"
            r"\iftoggle{draft}{DRAFT}{FINAL} \ifdefined\foo FOO\else NOFOO\fi" "\n"
            r"\begin{hidden}secret\end{hidden}" "\n"
            r"\ifsimlong \ifx\a\b nested \fi \else keep \fi")

    def setUp(self):
        C.clear()

    def tearDown(self):
        C.clear()

    def set(self, **groups):
        rows = []
        kind = {"if": "newif", "toggle": "toggle", "env": "comment_env", "defined": "ifdefined"}
        for g, d in groups.items():
            rows += [{"name": n, "kind": kind[g], "value": "true" if v else "false"} for n, v in d.items()]
        C.set_rows([], rows)

    def test_no_digest_conditionals_is_exactly_drop_dead_code(self):
        self.assertEqual(texutil.live_text(self.TEXT), texutil.drop_dead_code(self.TEXT))
        C.set_rows([{"counter": "equation", "region": "body", "format": r"\arabic{equation}"}], [])   # counters alone change nothing
        self.assertEqual(texutil.live_text(self.TEXT), texutil.drop_dead_code(self.TEXT))
        C.clear()
        self.assertEqual(texutil.live_text(self.TEXT), texutil.drop_dead_code(self.TEXT))

    def test_false_branch(self):
        self.set(**{"if": {"ifsimlong": False}})
        out = texutil.live_text(self.TEXT)
        self.assertIn("short", out)
        self.assertNotIn("long ", out.replace("simlong", ""))
        self.assertIn("keep", out)
        self.assertNotIn("nested", out)

    def test_true_branch(self):
        self.set(**{"if": {"ifsimlong": True}})
        out = texutil.live_text(self.TEXT)
        self.assertIn("long", out)
        self.assertNotIn("short", out)
        self.assertIn("nested", out)    # the inner \ifx stays (not a model-known switch)
        self.assertNotIn("keep", out)

    def test_drops_are_recorded(self):
        self.set(**{"if": {"ifsimlong": False}})
        drops: list = []
        texutil.live_text(self.TEXT, drops)
        self.assertTrue(any("long" in d["text"] and d["what"] == "dead-code" for d in drops))

    def test_toggle_defined_and_environment(self):
        self.set(toggle={"draft": True}, defined={"foo": False}, env={"hidden": False})
        out = texutil.live_text(self.TEXT)
        self.assertIn("DRAFT", out)
        self.assertNotIn("FINAL", out)
        self.assertIn("NOFOO", out)
        self.assertNotIn("secret", out)

    def test_unknown_keeps_both_branches(self):
        C.set_rows([], [{"name": "ifsimlong", "kind": "newif", "value": "unknown"}])
        self.assertFalse(conditionals.active())
        self.assertEqual(texutil.live_text(self.TEXT), texutil.drop_dead_code(self.TEXT))

    def test_the_declaration_survives(self):
        self.set(**{"if": {"ifsimlong": False}})
        self.assertIn(r"\newif\ifsimlong", texutil.live_text(self.TEXT))


class StageFixture(Fixture):
    def run_stage(self, replies, update=False):
        fake = FakeAsk(replies)
        out = io.StringIO()
        stub_logger = mock.Mock(utc_now=lambda: __import__("datetime").datetime(2026, 12, 16, 10, 0))
        with mock.patch("src.llm.ask", fake), mock.patch("digest_counters.refresh_inventory", lambda pid: None), \
                mock.patch("src.llm.logger_for", lambda pid: stub_logger), \
                mock.patch("sys.stdout", out), redirect_stderr(io.StringIO()):
            code = DC.run(self.pid, "gemini-3.8-flash", "medium", update)
        return code, fake, out.getvalue()

    def reply(self, counters=None, conds=None):
        return DigestCounters(counters=counters if counters is not None else good_counters(),
                              conditionals=conds if conds is not None else good_conditionals())

    def counters_json(self):
        return json.loads((self.dir / "03_latex_digest" / "counters.json").read_text(encoding="utf-8"))


class StageRun(StageFixture):
    def test_accepted_reply_is_written_and_registered(self):
        code, fake, out = self.run_stage([self.reply()])
        self.assertEqual(code, 0)
        call = fake.calls[0]
        self.assertEqual((call["item"], call["step"], call["prompt_stage"], call["schema"]),
                         ("counters", "counters", "latex_digest/counters", "DigestCounters"))
        self.assertEqual(call["max_attempts"], DC.MAX_ATTEMPTS)
        self.assertEqual(call["thinking"], "medium")
        data = self.counters_json()
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["digest_sha256"], C.digest_hash(DIGEST))
        self.assertEqual(data["dropped"], [])
        self.assertEqual([r["counter"] for r in data["counters"]], ["equation", "figure"])
        self.assertEqual(data["conditionals"][0]["value"], "false")
        self.assertEqual(C.row("equation")["format"], r"S\arabic{equation}")         # registered for this process
        self.assertEqual(C.conditional_values()["if"], {"ifsimlong": False})

    def test_unresolved_row_is_dropped_and_the_rest_kept(self):
        bad = good_counters()
        bad[0] = CounterRow(counter="equation", format="S", source=EQ)
        code, fake, out = self.run_stage([self.reply(bad)] * DC.MAX_ATTEMPTS)
        self.assertEqual(code, 0)
        self.assertEqual(len(fake.calls), 1)       # the stub raises ModelFailed itself after the first bad reply
        data = self.counters_json()
        self.assertEqual([d["counter"] for d in data["dropped"]], ["equation"])
        self.assertEqual([r["counter"] for r in data["counters"]], ["figure"])
        self.assertIsNone(C.row("equation"))   # the consumer keeps its own reading
        self.assertEqual(data["calls"][0]["outcome"], "partial")

    def test_no_usable_reply_drops_everything(self):
        code, _, _ = self.run_stage([ModelFailed("counters: bad", call_id="c", reply=None)])
        self.assertEqual(code, 0)
        data = self.counters_json()
        self.assertEqual((data["counters"], data["conditionals"]), ([], []))
        self.assertEqual(len(data["dropped"]), 3)

    def test_api_failure_stops_the_stage(self):
        code, _, _ = self.run_stage([ModelFailed("counters: api", call_id="c", no_response=True)])
        self.assertEqual(code, 1)
        self.assertFalse((self.dir / "03_latex_digest" / "counters.json").exists())

    def test_no_model_skips_without_error_and_writes_nothing(self):
        code, _, out = self.run_stage([ModelBlocked("counters: model calls are switched off")])
        self.assertEqual(code, 0)
        self.assertIn("counters: skipped", out)
        self.assertFalse((self.dir / "03_latex_digest" / "counters.json").exists())

    def test_valid_file_is_reused_without_a_call(self):
        self.run_stage([self.reply()])
        code, fake, out = self.run_stage([])
        self.assertEqual((code, fake.calls), (0, []))
        self.assertIn("re-verified with current code", out)

    def test_changed_digest_asks_again(self):
        self.run_stage([self.reply()])
        self.digest_path.write_text(json.dumps(dict(DIGEST, theorems=[{"env": "thm", "counter": "thm"}])), encoding="utf-8")
        code, fake, out = self.run_stage([self.reply()])
        self.assertEqual(len(fake.calls), 1)

    def test_changed_source_asks_again(self):
        self.run_stage([self.reply()])
        (self.dir / "01_sources" / "main_flat.tex").write_text(FLAT + "\n% edit\n", encoding="utf-8")
        code, fake, out = self.run_stage([self.reply()])
        self.assertEqual(len(fake.calls), 1)

    def test_update_asks_again(self):
        self.run_stage([self.reply()])
        code, fake, out = self.run_stage([self.reply()], update=True)
        self.assertEqual(len(fake.calls), 1)

    def test_reuse_drops_rows_that_current_checks_reject(self):
        self.run_stage([self.reply()])
        path = self.dir / "03_latex_digest" / "counters.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        data["counters"][0]["format"] = "S"
        path.write_text(json.dumps(data), encoding="utf-8")
        code, fake, out = self.run_stage([])
        self.assertEqual(fake.calls, [])
        self.assertEqual([d["counter"] for d in self.counters_json()["dropped"]], ["equation"])

    def test_nothing_to_ask_writes_an_empty_file_without_a_call(self):
        (self.dir / "01_sources" / "main_flat.tex").write_text(r"\documentclass{article}\begin{document}hi\end{document}", encoding="utf-8")
        code, fake, out = self.run_stage([])
        self.assertEqual((code, fake.calls), (0, []))
        self.assertEqual(self.counters_json()["asked"], [])

    def test_estimate_has_no_model_call(self):
        with mock.patch("src.llm.ask", side_effect=AssertionError("a model call")):
            est = DC.estimate(self.pid, "medium")
        self.assertEqual((est["candidates"], est["counters"], est["conditionals"], est["calls"]), (3, 2, 1, 1))
        self.assertGreater(est["est_input_tokens"], 100)

    def test_payload_shows_what_code_found(self):
        code, fake, out = self.run_stage([self.reply()])
        payload = fake.calls[0]["payload"]
        self.assertIn(r"\renewcommand{\theequation}{S\arabic{equation}}", payload)
        self.assertIn("simlongfalse", payload)

    def test_slices(self):
        with mock.patch.object(DC, "chunks", lambda items, n=None: [items[:2], items[2:]]):
            code, fake, out = self.run_stage([self.reply(good_counters(), []), self.reply([], good_conditionals())])
        self.assertEqual([c["item"] for c in fake.calls], ["counters_01", "counters_02"])
        self.assertEqual(len(self.counters_json()["counters"]), 2)
        self.assertEqual(len(self.counters_json()["conditionals"]), 1)


class FileValidity(StageFixture):
    def test_valid_file_registers(self):
        self.run_stage([self.reply()])
        C.clear()
        self.assertIsNotNone(C.register_for_paper(self.pid, DIGEST))
        self.assertEqual(C.row("figure")["reset_by"], ["section"])

    def test_changed_digest_invalidates_and_clears(self):
        self.run_stage([self.reply()])
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertIsNone(C.register_for_paper(self.pid, dict(DIGEST, theorems=[{"env": "x"}])))
        self.assertFalse(C.has_rows())
        self.assertIn("counters: ignored", err.getvalue())

    def test_changed_source_invalidates(self):
        self.run_stage([self.reply()])
        (self.dir / "01_sources" / "main_flat.tex").write_text(FLAT + "x", encoding="utf-8")
        with redirect_stderr(io.StringIO()):
            self.assertIsNone(C.register_for_paper(self.pid, DIGEST))

    def test_missing_file_is_silent_and_a_v4_digest_changes_nothing(self):
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertIsNone(C.register_for_paper(self.pid, DIGEST))
            self.assertIsNone(C.register_for_paper(self.pid, None))
        self.assertEqual(err.getvalue(), "")
        self.assertFalse(C.has_rows())

    def test_digest_forms_hook_registers_counters(self):
        from src import digest_forms
        self.run_stage([self.reply()])
        C.clear()
        digest_forms.register_for_paper(self.pid)
        self.assertIsNotNone(C.row("equation"))


class Consumers(unittest.TestCase):
    def setUp(self):
        C.clear()
        C._LOGGED.clear()

    def tearDown(self):
        C.clear()

    def rows(self, *rows):
        C.set_rows(list(rows), [])

    # ---- equation numbers (normalize.Tokens)

    def tokens(self, pre=""):
        import normalize
        t = normalize.Tokens()
        t.track(pre)
        t.use_counters()
        return t

    def test_equation_numbers_without_rows_are_as_before(self):
        t = self.tokens()
        self.assertEqual(t.eq_number(3), "3")
        self.assertEqual(t.eq_number(3, "a"), "3a")

    def test_equation_format_from_the_model_row(self):
        self.rows({"counter": "equation", "region": "body", "format": r"S\arabic{equation}"})
        err = io.StringIO()
        with redirect_stderr(err):
            t = self.tokens()
        self.assertEqual(t.eq_number(3), "S3")
        self.assertEqual(t.eq_number(3, "b"), "S3b")
        self.assertIn("counters: equation numbers print as model=S3 static=3", err.getvalue())

    def test_equation_format_agrees_with_static_reading_when_the_source_says_the_same(self):
        pre = r"\renewcommand{\theequation}{\arabic{equation}}"
        before = self.tokens(pre).eq_number(5)
        self.rows({"counter": "equation", "region": "body", "format": r"\arabic{equation}"})
        self.assertEqual(self.tokens(pre).eq_number(5), before)

    def test_equation_prefix_the_static_reading_cannot_make(self):
        """Today's reading of `S\\arabic{equation}` is a plain number: the model row is what adds the S."""
        pre = r"\renewcommand{\theequation}{S\arabic{equation}}"
        self.assertEqual(self.tokens(pre).eq_number(5), "5")
        self.rows({"counter": "equation", "region": "body", "format": r"S\arabic{equation}"})
        with redirect_stderr(io.StringIO()):
            self.assertEqual(self.tokens(pre).eq_number(5), "S5")

    def test_equation_row_that_needs_an_untracked_counter_keeps_the_static_reading(self):
        self.rows({"counter": "equation", "region": "body", "format": r"\theparagraph.\arabic{equation}"})   # chapter and part are followed since the tracker reads heading commands
        err = io.StringIO()
        with redirect_stderr(err):
            t = self.tokens()
        self.assertEqual(t.eq_number(3), "3")
        self.assertIn("not renderable here", err.getvalue())

    def test_equation_reset_by_section_adds_the_reset(self):
        self.rows({"counter": "equation", "region": "body", "format": r"\thesection.\arabic{equation}", "reset_by": ["section"]})
        with redirect_stderr(io.StringIO()):
            t = self.tokens()
        self.assertEqual(t.eq_within, 1)

    def test_appendix_equation_row(self):
        import normalize
        self.rows({"counter": "equation", "region": "body", "format": r"\arabic{equation}"},
                  {"counter": "equation", "region": "appendix", "format": r"A\arabic{equation}"})
        with redirect_stderr(io.StringIO()):
            t = self.tokens()
        self.assertEqual(t.eq_number(2), "2")
        t.track(r"\appendix")
        self.assertEqual(t.eq_number(2), "A2")

    # ---- float numbering

    def test_thefloat_plan_model_refines_an_unreadable_source(self):
        from src.float_counters import thefloat_plan
        src = r"\documentclass{article}\begin{document}\begin{figure}\caption{x}\end{figure}\end{document}"
        self.assertEqual(thefloat_plan(src, "figure"), "default")
        self.rows({"counter": "figure", "region": "body", "format": r"\thesection.\arabic{figure}", "reset_by": ["section"]})
        err = io.StringIO()
        with redirect_stderr(err):
            self.assertEqual(thefloat_plan(src, "figure"), ("section", "thesection", True))
        self.assertIn("counters: figure numbers model=('section', 'thesection', True) static=default", err.getvalue())

    def test_thefloat_plan_equal_reading_keeps_the_static_value(self):
        from src.float_counters import thefloat_plan
        src = r"\renewcommand{\thefigure}{\arabic{figure}}"
        self.rows({"counter": "figure", "region": "body", "format": r"\arabic{figure}"})
        self.assertEqual(thefloat_plan(src, "figure"), "arabic")
        self.assertEqual(thefloat_plan("", "figure"), "default")   # model says arabic == the default: nothing to refine

    def test_thefloat_plan_without_rows_is_unchanged(self):
        from src.float_counters import thefloat_plan
        self.assertEqual(thefloat_plan(r"\renewcommand{\thefigure}{\thesection.\arabic{figure}}", "figure"),
                         ("section", "thesection", False))

    def test_subfloat_style_default_and_bare_label_format(self):
        from src.float_counters import format_panel_letter, subfloat_style
        self.assertEqual(subfloat_style("", "figure"), "alph")
        src = r"\captionsetup[subfigure]{labelformat=simple}"
        self.assertEqual(subfloat_style(src, "figure"), "unknown")      # no row: not guessed
        self.rows({"counter": "subfigure", "region": "body", "format": r"\alph{subfigure}"})
        self.assertEqual(subfloat_style(src, "figure"), "bare:alph")
        self.assertEqual(format_panel_letter(2, "bare:alph"), "b")
        self.assertEqual(format_panel_letter(2, "alph"), "(b)")

    def test_subfloat_continued_float_stays_unknown_even_with_a_row(self):
        from src.float_counters import subfloat_style
        self.rows({"counter": "subfigure", "region": "body", "format": r"(\alph{subfigure})"})
        self.assertEqual(subfloat_style(r"\ContinuedFloat", "figure"), "unknown")

    def test_footnote_label_plan_from_rows(self):
        from src.float_counters import footnote_label_plan
        src = r"\documentclass{nosuchclassfile}\begin{document}\maketitle\end{document}"
        base = footnote_label_plan(src)
        self.assertFalse(base.uses_fnsymbol)
        self.rows({"counter": "footnote", "region": "title", "format": r"\fnsymbol{footnote}"},
                  {"counter": "footnote", "region": "body", "format": r"\arabic{footnote}"})
        with redirect_stderr(io.StringIO()):
            plan = footnote_label_plan(src)
        self.assertTrue(plan.uses_fnsymbol)
        self.assertEqual(plan.style_after, "arabic")

    # ---- theorem numbers

    def _walker(self, thm_style=None):
        from src.jats_walk import Context, WalkResult, Walker
        thms = {"lemma": {"env": "lemma", "printed_name": "Lemma", "counter": "lemma", "within": "", "numbered": True, "style": "plain"}}
        ctx = Context(tokens={}, formulas={}, ref_ids={}, image_names={}, raw_decisions={}, theorems=thms)
        return Walker(ctx, WalkResult())

    def test_theorem_number_style_from_the_row(self):
        para = [{"t": "Para", "c": [{"t": "Str", "c": "x"}]}]
        w = self._walker()
        self.assertIn("Lemma 3", (w._statement("lemma", para) + w._statement("lemma", para) + w._statement("lemma", para)))
        self.rows({"counter": "lemma", "region": "body", "format": r"\Roman{lemma}"})
        w = self._walker()
        with redirect_stderr(io.StringIO()):
            xml = w._statement("lemma", para) + w._statement("lemma", para) + w._statement("lemma", para)
        self.assertIn("Lemma III", xml)

    def test_theorem_format_the_walker_cannot_read_uses_the_verified_row(self):
        fmt = r"\arabic{section}.\arabic{lemma}"
        w = self._walker()
        self.assertTrue(w._consume_thm_cnt(r"\jatsThmCnt{theformat}{lemma}{" + fmt + "}"))
        self.assertTrue(w.r.problems or w.ctx.theorems["lemma"]["within"] == "section")   # today's reading, whichever it is
        self.rows({"counter": "lemma", "region": "body", "format": r"\thesection.\arabic{lemma}"})
        w = self._walker()
        self.assertTrue(w._consume_thm_cnt(r"\jatsThmCnt{theformat}{lemma}{\fnsymbol{lemma}}"))
        self.assertTrue(w.r.problems)      # a format that is not the row's own is still not guessed
        self.assertIn("not guessed", w.r.problems[0])


class PipelineWiring(unittest.TestCase):
    def test_counters_runs_after_facts(self):
        import pipeline
        names = [s[0] for s in pipeline.with_sub_stages(pipeline.STAGES)]
        i = names.index("latex_digest")
        self.assertEqual(names[i + 1:i + 5], ["facts", "drawings", "counters", "style"])   # drawings: digest_drawings.py (no model)
        self.assertEqual(names[i + 5], "structure")
        self.assertNotIn("counters", [s[0] for s in pipeline.STAGES])
        self.assertEqual(pipeline.STEPS["counters"], "counters")

    def test_flags_reach_the_counters_script(self):
        import subprocess
        scripts = Path(__file__).resolve().parents[1]
        out = subprocess.run([sys.executable, "-B", str(scripts / "pipeline.py"), "9999.00001v1", "--only", "counters",
                              "--no-model", "--update", "--dry-run"], capture_output=True, text=True, check=True).stdout
        line = [x for x in out.splitlines() if "digest_counters.py" in x][0]
        self.assertIn("digest_counters.py 9999.00001v1", line)
        self.assertIn("--update", line)
        self.assertIn("--no-model", line)

    def test_prompt_is_separate_from_call_a_and_facts(self):
        from src.prompting import assemble
        a = assemble("latex_digest")
        f = assemble("latex_digest/facts")
        c = assemble("latex_digest/counters")
        self.assertEqual([p.name for p in a.paths], ["core.md"])
        self.assertEqual([p.name for p in c.paths], ["core.md"])
        self.assertNotEqual(a.text, c.text)
        self.assertNotEqual(f.text, c.text)
        self.assertIn("conditional", c.text)
        self.assertNotIn("conditional rows", a.text)

    def test_thinking_level_is_configured(self):
        self.assertEqual(DC.DEFAULT_THINKING, "medium")


class StatusProof(StageFixture):
    def test_later_counters_file_resolves_the_failed_call(self):
        import status
        (self.dir / "03_latex_digest" / "counters.json").write_text(json.dumps(
            {"written_at": "2026-12-16T10:05:00+00:00", "counters": [{}], "conditionals": [], "dropped": [{}, {}]}), encoding="utf-8")
        chain = {"attempts": [{"at": "2026-12-16T10:00:00+00:00"}], "label": "counters counters"}
        with mock.patch.object(status, "paper_dir", lambda pid: self.tmp / pid):
            self.assertIsNotNone(status.facts_superseded(self.pid, chain, "counters.json"))
            chain["attempts"][0]["at"] = "2026-12-16T10:09:00+00:00"
            self.assertIsNone(status.facts_superseded(self.pid, chain, "counters.json"))

    def test_notes_say_what_could_not_be_taken(self):
        C.set_rows([{"counter": "figure", "region": "body", "format": r"\arabic{figure}"},
                    {"counter": "figure", "region": "appendix", "format": r"A.\arabic{figure}"}],
                   [{"name": "ifx", "kind": "newif", "value": "unknown"}],
                   [{"kind": "counter", "counter": "table", "region": "body", "problems": ["x"]}])
        text = "\n".join(C.notes())
        self.assertIn("unknown value", text)
        self.assertIn("did not verify", text)
        self.assertNotIn("print differently in the appendix", text)    # code numbers each region from its row: nothing to say
        C.clear()
        self.assertEqual(C.notes(), [])

    def test_notes_say_when_a_region_format_cannot_be_linked(self):
        C.set_rows([{"counter": "figure", "region": "body", "format": r"\arabic{figure}"},
                    {"counter": "figure", "region": "appendix", "format": r"\Roman{figure}"}], [])
        text = "\n".join(C.notes())   # a literal prefix (S1) is a plan code links (2026-12-22); a roman numeral is not
        self.assertIn("figure numbers print differently in the appendix", text)
        self.assertIn("appendix: \\Roman{figure}", text)
        self.assertIn("links model decides", text)


if __name__ == "__main__":
    unittest.main()
