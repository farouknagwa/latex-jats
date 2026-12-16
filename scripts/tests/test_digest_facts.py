"""Phase 3: the `facts` call (digest_facts.py) and its reading side (src/facts.py). All offline: the model is a stub."""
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
import digest_facts as DF  # noqa: E402
from digest_facts import DigestFacts, RoleRow  # noqa: E402
from src import facts  # noqa: E402
from src.llm import ModelBlocked, ModelFailed  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402

FLAT = r"""\documentclass{article}
\usepackage{natbib}
\usepackage{newfloat}
\newcommand{\citefullauthor}[1]{\citeauthor*{#1}}
\DeclareFloatingEnvironment[name=Scheme]{scheme}
\title{On facts}
\emailAdd{a@b.org}
\begin{document}
\maketitle
\section{Intro}\label{sec:intro}
Hinton \citefullauthor{Hinton06} wrote \citep{Bengio09,Hinton06}; see Section~\ref{sec:intro}.
\begin{scheme}
\includegraphics{fig1.pdf}
\caption{A scheme.}\label{sch:a}
\end{scheme}
\textbf{Bold Bengio09} and \etal{} text.
\begin{thebibliography}{9}
\bibitem{Hinton06} G. Hinton. 2006.
\bibitem{Bengio09} Y. Bengio. 2009.
\end{thebibliography}
\end{document}
"""

DIGEST = {
    "macro_table": [{"name": "citefullauthor", "nargs": 1, "source": r"\newcommand{\citefullauthor}[1]{\citeauthor*{#1}}"}],
    "heading_commands": [], "non_heading_commands": [], "theorems": [], "environments": [],
    "other_definitions": [{"names": ["scheme"], "what": "environment", "form": "DeclareFloatingEnvironment",
                           "file": "main_flat.tex", "source": r"\DeclareFloatingEnvironment[name=Scheme]{scheme}"}],
    "external_names": [],
}


def row(name, role, what="command", origin="latex-kernel", **kw):
    return RoleRow(name=name, what=what, role=role, origin=origin, **kw)


def good_rows():
    """One acceptable row per asked name of FLAT (code decides which names are asked: see ask_names)."""
    return {
        ("command", "citefullauthor"): row("citefullauthor", "citation", origin="local", cite_form="author", key_arg=1),
        ("command", "citep"): row("citep", "citation", origin="package", package="natbib", cite_form="paren", key_arg=1),
        ("command", "ref"): row("ref", "reference", ref_form="plain", label_arg=1),
        ("command", "label"): row("label", "no_print"),
        ("command", "title"): row("title", "front", part="title", content_arg=1),
        ("command", "emailAdd"): row("emailAdd", "front", origin="class", package="article", part="email", content_arg=1),
        ("command", "includegraphics"): row("includegraphics", "graphic", origin="package", package="natbib", file_arg=1),
        ("environment", "scheme"): row("scheme", "float", what="environment", origin="local", float_kind="scheme",
                                       counter="scheme", printed_name="Scheme"),
    }


class Fixture(TempPaper):
    def setUp(self):
        super().setUp()
        facts.clear()
        src = self.dir / "01_sources"
        (src / "files").mkdir(parents=True)
        (src / "main_flat.tex").write_text(FLAT, encoding="utf-8")
        (src / "files" / "fig1.pdf").write_bytes(b"%PDF")
        (self.dir / "03_latex_digest").mkdir()
        self.digest_path = self.dir / "03_latex_digest" / "latex_digest.json"
        self.digest_path.write_text(json.dumps(DIGEST), encoding="utf-8")

    def tearDown(self):
        facts.clear()
        super().tearDown()

    def paper(self):
        return DF.build_paper(self.pid)[0]


class Census(Fixture):
    def test_asked_names_are_what_the_paper_calls(self):
        names = set(self.paper().names)
        self.assertIn(("command", "citefullauthor"), names)
        self.assertIn(("command", "emailAdd"), names)   # a preamble call: front matter is written there
        self.assertIn(("command", "title"), names)
        self.assertIn(("environment", "scheme"), names)
        self.assertNotIn(("command", "section"), names)  # a standard heading: the digest decides it
        self.assertNotIn(("command", "newcommand"), names)  # a definition site, blanked
        self.assertNotIn(("environment", "document"), names)

    def test_digest_decided_names_are_not_asked(self):
        d = dict(DIGEST, heading_commands=[{"name": "citep"}], theorems=[{"env": "scheme"}])
        self.digest_path.write_text(json.dumps(d), encoding="utf-8")
        names = set(self.paper().names)
        self.assertNotIn(("command", "citep"), names)
        self.assertNotIn(("environment", "scheme"), names)

    def test_measured_facts(self):
        p = self.paper()
        self.assertEqual(p.bib_keys, {"Hinton06", "Bengio09"})
        self.assertIn("sec:intro", p.labels)
        info = p.names[("command", "citefullauthor")]
        self.assertEqual(info.calls, [["Hinton06"]])
        self.assertTrue(info.defs and "citeauthor" in info.defs[0])
        self.assertEqual(p.names[("command", "citep")].calls, [["Bengio09,Hinton06"]])


class Verification(Fixture):
    def verify(self, rows):
        p = self.paper()
        asked = list(p.names)
        return DF.verify(rows, asked, p), asked

    def rows_for(self, p, extra=None):
        base = good_rows()
        base.update(extra or {})
        out = []
        for k in p.names:
            out.append(base.get(k) or row(k[1], "no_print" if k[0] == "command" else "text", what=k[0]))
        return out

    def test_good_rows_pass_with_a_witness(self):
        p = self.paper()
        per, whole, wit = DF.verify(self.rows_for(p), list(p.names), p)
        self.assertEqual(whole, [])
        self.assertEqual({k: v for k, v in per.items() if any(not x.startswith("advice:") for x in v)}, {})
        self.assertIn("bibliography keys", wit["command:citefullauthor"])
        self.assertIn("\\label keys", wit["command:ref"])

    def test_wrong_key_arg(self):
        p = self.paper()
        bad = row("citefullauthor", "citation", origin="local", cite_form="author", key_arg=2)
        per, _, _ = DF.verify(self.rows_for(p, {("command", "citefullauthor"): bad}), list(p.names), p)
        self.assertIn("key_arg 2", per["command:citefullauthor"][0])

    def test_key_group_that_is_not_a_bibliography_key(self):
        p = self.paper()
        bad = row("label", "citation", cite_form="paren", key_arg=1)  # \label{sec:intro} holds no bib key
        per, _, _ = DF.verify(self.rows_for(p, {("command", "label"): bad}), list(p.names), p)
        self.assertIn("not a bibliography key group", per["command:label"][0])

    def test_unknown_duplicate_and_missing_names(self):
        p = self.paper()
        rows = self.rows_for(p)
        rows.append(row("citep", "citation", cite_form="paren", key_arg=1, origin="package", package="natbib"))  # duplicate
        rows.append(row("nonesuch", "text"))                                                                       # not asked
        rows = [r for r in rows if r.name != "title"]                                                              # missing
        _, whole, _ = DF.verify(rows, list(p.names), p)
        text = "\n".join(whole)
        self.assertIn("\\citep: 2 rows", text)
        self.assertIn("\\nonesuch: not in the list", text)
        self.assertIn("missing rows for 1 name(s): \\title", text)

    def test_reference_label_arg_must_hold_labels(self):
        p = self.paper()
        bad = row("ref", "reference", ref_form="plain", label_arg=2)
        per, _, _ = DF.verify(self.rows_for(p, {("command", "ref"): bad}), list(p.names), p)
        self.assertIn("label_arg 2", per["command:ref"][0])
        bad = row("ref", "reference", ref_form="plain")  # no label_arg at all
        per, _, _ = DF.verify(self.rows_for(p, {("command", "ref"): bad}), list(p.names), p)
        self.assertIn("needs ref_form and label_arg", per["command:ref"][0])

    def test_front_content_arg_beyond_the_calls(self):
        p = self.paper()
        bad = row("emailAdd", "front", origin="class", package="article", part="email", content_arg=3)
        per, _, _ = DF.verify(self.rows_for(p, {("command", "emailAdd"): bad}), list(p.names), p)
        self.assertIn("content_arg 3", per["command:emailAdd"][0])
        bad = row("emailAdd", "front", origin="class", package="article", content_arg=1)  # no part
        per, _, _ = DF.verify(self.rows_for(p, {("command", "emailAdd"): bad}), list(p.names), p)
        self.assertIn("needs part", per["command:emailAdd"][0])

    def test_float_is_for_environments(self):
        p = self.paper()
        bad = row("label", "float", float_kind="figure")
        per, _, _ = DF.verify(self.rows_for(p, {("command", "label"): bad}), list(p.names), p)
        self.assertTrue(any("is for environments" in x for x in per["command:label"]))

    def test_origin_checks(self):
        p = self.paper()
        # local without a definition; package that is not loaded; a defined name claimed as kernel
        cases = {
            ("command", "label"): row("label", "no_print", origin="local"),
            ("command", "ref"): row("ref", "reference", origin="package", package="cleveref", ref_form="plain", label_arg=1),
            ("command", "citefullauthor"): row("citefullauthor", "citation", origin="package", package="natbib",
                                               cite_form="author", key_arg=1),
        }
        per, _, _ = DF.verify(self.rows_for(p, cases), list(p.names), p)
        self.assertIn("origin local", per["command:label"][0])
        self.assertIn("not loaded", per["command:ref"][0])
        # a defined name claimed as package/kernel is corrected to local by the code's own measurement, not re-asked
        self.assertNotIn("command:citefullauthor", per)
        self.assertEqual(cases[("command", "citefullauthor")].origin, "local")

    def test_graphic_file_must_resolve(self):
        p = self.paper()
        per, _, wit = DF.verify(self.rows_for(p), list(p.names), p)
        self.assertNotIn("command:includegraphics", per)
        bad = row("includegraphics", "graphic", origin="package", package="natbib", file_arg=2)
        per, _, _ = DF.verify(self.rows_for(p, {("command", "includegraphics"): bad}), list(p.names), p)
        self.assertIn("file_arg 2", per["command:includegraphics"][0])

    def test_converse_check_is_advice_only(self):
        p = self.paper()
        wrong = row("citefullauthor", "text", origin="local")  # its argument is a bib key in every call
        per, _, _ = DF.verify(self.rows_for(p, {("command", "citefullauthor"): wrong}), list(p.names), p)
        self.assertTrue(per["command:citefullauthor"][0].startswith("advice:"))
        rows = self.rows_for(p, {("command", "citefullauthor"): wrong})
        good, dropped = DF.accepted_rows(rows, list(p.names), p)
        self.assertIn("citefullauthor", [g["name"] for g in good])  # advice never drops a row
        self.assertEqual(dropped, [])

    def test_failed_rows_are_dropped_not_defaulted(self):
        p = self.paper()
        bad = row("citefullauthor", "citation", origin="local", cite_form="author", key_arg=2)
        good, dropped = DF.accepted_rows(self.rows_for(p, {("command", "citefullauthor"): bad}), list(p.names), p)
        self.assertNotIn("citefullauthor", [g["name"] for g in good])
        self.assertEqual([d["name"] for d in dropped], ["citefullauthor"])
        self.assertTrue(dropped[0]["problems"])

    def test_fixed_text_for_a_local_name(self):
        p = self.paper()
        info = p.names[("command", "emailAdd")]
        self.assertEqual(info.defs, [])  # package name: unchecked; the local check is on definitions only
        r = row("citefullauthor", "fixed_text", origin="local", text="Hinton")
        probs, _ = DF.row_problems(r, p.names[("command", "citefullauthor")], p)
        self.assertTrue(any("does not occur in the local definition" in x for x in probs))


class Registry(unittest.TestCase):
    def setUp(self):
        facts.clear()

    def tearDown(self):
        facts.clear()

    def test_no_facts_is_exactly_the_static_tables(self):
        from src import texutil
        self.assertEqual(facts.cite_commands(), tuple(texutil.CITE_COMMANDS))
        self.assertEqual(facts.ref_commands(), tuple(texutil.REF_COMMANDS))
        self.assertEqual(facts.front_commands(), tuple(texutil.FRONT_COMMANDS))
        self.assertEqual(facts.cite_equivalent("citep"), "citep")
        self.assertEqual(facts.ref_equivalent("cref"), "cref")
        self.assertIsNone(facts.role_of("citep"))
        self.assertEqual(facts.float_kind("figure*"), "figure")
        self.assertEqual(facts.float_kind("SCtable"), "table")
        self.assertIsNone(facts.float_kind("scheme"))
        self.assertIsNone(facts.walk_kind("figure"))  # only a model row decides here

    def test_model_rows_add_and_never_remove(self):
        from src import texutil
        facts.set_rows([
            {"name": "citefullauthor", "what": "command", "role": "citation", "cite_form": "author", "key_arg": 1},
            {"name": "parencites", "what": "command", "role": "citation", "cite_form": "paren", "key_arg": 2},  # not arg 1: not merged
            {"name": "subref", "what": "command", "role": "reference", "ref_form": "sub", "label_arg": 1},
            {"name": "emailAdd", "what": "command", "role": "front", "part": "email", "content_arg": 1},
            {"name": "scheme", "what": "environment", "role": "float", "float_kind": "scheme"},
            {"name": "cite", "what": "command", "role": "text"},   # disagrees with the static table
        ])
        self.assertEqual(facts.cite_commands(), tuple(texutil.CITE_COMMANDS) + ("citefullauthor",))
        self.assertIn("cite", facts.cite_commands())              # a model fact never removes a static entry
        self.assertEqual(facts.ref_commands()[-1], "subref")
        self.assertEqual(facts.front_commands()[-1], "emailAdd")
        self.assertEqual(facts.role_of("citefullauthor"), "citation")
        self.assertEqual(facts.names_with("citation", key_arg=1), ("citefullauthor",))
        self.assertEqual(facts.names_with("float", "environment"), ("scheme",))
        self.assertEqual(facts.cite_equivalent("citefullauthor"), "citeauthor")
        self.assertEqual(facts.cite_equivalent("citefullauthor*"), "citeauthor*")
        self.assertEqual(facts.ref_equivalent("subref"), "ref")
        self.assertEqual(facts.float_kind("scheme"), "scheme")
        self.assertEqual(facts.walk_kind("scheme"), "fig")

    def test_disagreement_is_logged_once(self):
        buf = io.StringIO()
        with redirect_stderr(buf):
            facts.set_rows([{"name": "cite", "what": "command", "role": "text"}])
        self.assertIn("facts: cite model=text static=citation", buf.getvalue())

    def test_bad_rows_are_ignored(self):
        facts.set_rows([{"name": "bad name!", "what": "command", "role": "text"},
                        {"name": "x", "what": "thing", "role": "text"},
                        {"name": "y", "what": "command", "role": "nonsense"}, "junk", None])
        self.assertFalse(facts.has_facts())

    def test_compile_names_is_cached_by_names(self):
        a = facts.compile_names(r"\\(@NAMES@)\*?", ("cite", "citep"))
        self.assertIs(a, facts.compile_names(r"\\(@NAMES@)\*?", ("cite", "citep")))
        self.assertTrue(a.match(r"\citep*"))

    def test_float_kind_refines_the_name_guess(self):
        buf = io.StringIO()
        with redirect_stderr(buf):
            facts.set_rows([{"name": "suppfigure", "what": "environment", "role": "float", "float_kind": "table"}])
            self.assertEqual(facts.float_kind("suppfigure"), "table")
        self.assertIn("facts: suppfigure model=float:table static=float:figure", buf.getvalue())


class FileValidity(Fixture):
    def facts_doc(self, **kw):
        doc = {"schema_version": 1, "digest_sha256": facts.digest_hash(DIGEST), "main_flat_sha256": None,
               "roles": [{"name": "citefullauthor", "what": "command", "role": "citation", "cite_form": "author",
                          "key_arg": 1}]}
        doc.update(kw)
        (self.dir / "03_latex_digest" / "facts.json").write_text(json.dumps(doc), encoding="utf-8")

    def test_valid_file_registers(self):
        self.facts_doc()
        self.assertIsNotNone(facts.register_for_paper(self.pid, DIGEST))
        self.assertIn("citefullauthor", facts.cite_commands())

    def test_changed_digest_invalidates(self):
        self.facts_doc()
        changed = dict(DIGEST, macro_table=[])
        buf = io.StringIO()
        with redirect_stderr(buf):
            self.assertIsNone(facts.register_for_paper(self.pid, changed))
        self.assertNotIn("citefullauthor", facts.cite_commands())
        self.assertIn("latex_digest.json changed", buf.getvalue())

    def test_bookkeeping_of_the_digest_does_not_invalidate(self):
        self.facts_doc()
        again = dict(DIGEST, written_at="later", calls=[{"item": "paper"}], model="other")
        self.assertIsNotNone(facts.register_for_paper(self.pid, again))

    def test_other_schema_and_missing_file(self):
        self.assertIsNone(facts.register_for_paper(self.pid, DIGEST))      # no facts.json: silent, static
        self.facts_doc(schema_version=2)
        with redirect_stderr(io.StringIO()):
            self.assertIsNone(facts.register_for_paper(self.pid, DIGEST))
        self.assertEqual(facts.cite_commands()[-1], "cites")

    def test_digest_forms_hook_registers_facts(self):
        from src import digest_forms
        self.facts_doc()
        digest_forms.register_for_paper(self.pid)
        self.assertEqual(facts.role_of("citefullauthor"), "citation")


class FakeAsk:
    """llm.ask stand-in: the reply goes through the caller's `check`; a reply that keeps failing raises
    ModelFailed carrying it, as the real ask() does after its attempts."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def __call__(self, pid, *, item, step, prompt_stage, payload, schema, check, model, thinking,
                 max_attempts=None, max_output_tokens=None, **kw):
        self.calls.append({"item": item, "step": step, "prompt_stage": prompt_stage, "payload": payload,
                           "schema": schema.__name__, "max_attempts": max_attempts, "thinking": thinking,
                           "ceiling": max_output_tokens})
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        hard = [p for p in check(reply) if not p.startswith("advice:")]
        if hard:
            raise ModelFailed(f"{item}: {hard[0]}", call_id="cid", reply=reply, problems=hard)
        return reply


class StageRun(Fixture):
    def run_stage(self, replies, update=False):
        fake = FakeAsk(replies)
        out = io.StringIO()
        stub_logger = mock.Mock(utc_now=lambda: __import__("datetime").datetime(2026, 12, 16, 10, 0))
        with mock.patch("src.llm.ask", fake), mock.patch("digest_facts.refresh_inventory", lambda pid: None), \
                mock.patch("src.llm.logger_for", lambda pid: stub_logger), \
                mock.patch("sys.stdout", out), redirect_stderr(io.StringIO()):
            code = DF.run(self.pid, "gemini-3.8-flash", "medium", update)
        return code, fake, out.getvalue()

    def reply(self, rows=None, drop=()):
        p = self.paper()
        base = good_rows()
        base.update(rows or {})
        out = []
        for k in p.names:
            if k in drop:
                continue
            out.append(base.get(k) or row(k[1], "no_print" if k[0] == "command" else "text", what=k[0]))
        return DigestFacts(roles=out)

    def facts_json(self):
        return json.loads((self.dir / "03_latex_digest" / "facts.json").read_text(encoding="utf-8"))

    def test_accepted_reply_is_written_and_registered(self):
        code, fake, out = self.run_stage([self.reply()])
        self.assertEqual(code, 0)
        call = fake.calls[0]
        self.assertEqual((call["item"], call["step"], call["prompt_stage"], call["schema"]),
                         ("facts", "facts", "latex_digest/facts", "DigestFacts"))
        self.assertEqual(call["max_attempts"], DF.MAX_ATTEMPTS)
        self.assertEqual(call["thinking"], "medium")
        self.assertIn("NAMES TO CLASSIFY", call["payload"])
        self.assertIn("local definition: \\newcommand{\\citefullauthor}", call["payload"])
        self.assertIn("BIBLIOGRAPHY KEYS IN THE ARCHIVE (code measured): 2", call["payload"])
        data = self.facts_json()
        self.assertEqual(data["schema_version"], 1)
        self.assertEqual(data["digest_sha256"], facts.digest_hash(DIGEST))
        self.assertEqual(data["dropped"], [])
        roles = {(r["what"], r["name"]): r for r in data["roles"]}
        self.assertEqual(roles[("command", "citefullauthor")]["key_arg"], 1)
        self.assertIn("witness", roles[("command", "citefullauthor")])
        self.assertEqual(facts.role_of("citefullauthor"), "citation")  # registered for this process
        self.assertIn("citefullauthor", facts.cite_commands())

    def test_unresolved_row_is_dropped_and_the_rest_kept(self):
        bad = row("citefullauthor", "citation", origin="local", cite_form="author", key_arg=2)
        code, fake, out = self.run_stage([self.reply({("command", "citefullauthor"): bad})])
        self.assertEqual(code, 0)
        data = self.facts_json()
        self.assertEqual([d["name"] for d in data["dropped"]], ["citefullauthor"])
        self.assertIn("title", [r["name"] for r in data["roles"]])
        self.assertNotIn("citefullauthor", [r["name"] for r in data["roles"]])
        self.assertNotIn("citefullauthor", facts.cite_commands())   # the consumer falls back
        self.assertEqual(data["calls"][0]["outcome"], "partial")

    def test_missing_name_is_dropped(self):
        code, fake, out = self.run_stage([self.reply(drop=[("command", "title")])])
        data = self.facts_json()
        self.assertEqual([(d["name"], d["problems"]) for d in data["dropped"]], [("title", ["no row"])])

    def test_no_usable_reply_drops_the_whole_slice(self):
        err = ModelFailed("facts: bad", call_id="c", reply=None)
        code, _, _ = self.run_stage([err])
        self.assertEqual(code, 0)
        data = self.facts_json()
        self.assertEqual(data["roles"], [])
        self.assertEqual(len(data["dropped"]), len(self.paper().names))

    def test_api_failure_stops_the_stage(self):
        err = ModelFailed("facts: api", call_id="c", no_response=True)
        code, _, _ = self.run_stage([err])
        self.assertEqual(code, 1)
        self.assertFalse((self.dir / "03_latex_digest" / "facts.json").exists())

    def test_no_model_skips_without_error_and_writes_nothing(self):
        code, fake, out = self.run_stage([ModelBlocked("facts: model calls are switched off")])
        self.assertEqual(code, 0)
        self.assertIn("facts: skipped", out)
        self.assertFalse((self.dir / "03_latex_digest" / "facts.json").exists())

    def test_valid_facts_are_reused_without_a_call(self):
        self.run_stage([self.reply()])
        code, fake, out = self.run_stage([])          # no reply queued: a call would fail the test
        self.assertEqual((code, fake.calls), (0, []))
        self.assertIn("re-verified with current code", out)

    def test_reuse_drops_rows_that_current_checks_reject(self):
        self.run_stage([self.reply()])
        path = self.dir / "03_latex_digest" / "facts.json"
        data = self.facts_json()
        for r in data["roles"]:
            if r["name"] == "citefullauthor":
                r["key_arg"] = 3
        path.write_text(json.dumps(data), encoding="utf-8")
        code, fake, out = self.run_stage([])
        self.assertEqual(fake.calls, [])
        self.assertNotIn("citefullauthor", [r["name"] for r in self.facts_json()["roles"]])
        self.assertIn("rewritten", out)

    def test_names_the_stored_call_never_saw_use_the_static_tables(self):
        self.run_stage([self.reply()])
        path = self.dir / "03_latex_digest" / "facts.json"
        data = self.facts_json()   # as if the census had grown since the call: \\label was never asked
        data["asked"] = [a for a in data["asked"] if a["name"] != "label"]
        data["roles"] = [r for r in data["roles"] if r["name"] != "label"]
        path.write_text(json.dumps(data), encoding="utf-8")
        code, fake, out = self.run_stage([])
        self.assertEqual(fake.calls, [])
        data = self.facts_json()
        self.assertEqual([(d["name"], d["problems"][0][:9]) for d in data["dropped"]], [("label", "not asked")])
        self.assertNotIn("label", [a["name"] for a in data["asked"]])
        before = path.read_text()
        self.run_stage([])                                           # a second run changes nothing
        self.assertEqual(path.read_text(), before)

    def test_changed_digest_asks_again(self):
        self.run_stage([self.reply()])
        self.digest_path.write_text(json.dumps(dict(DIGEST, macro_table=[])), encoding="utf-8")
        code, fake, out = self.run_stage([self.reply()])
        self.assertEqual(len(fake.calls), 1)
        self.assertIn("not usable", out)

    def test_update_asks_again(self):
        self.run_stage([self.reply()])
        code, fake, out = self.run_stage([self.reply()], update=True)
        self.assertEqual(len(fake.calls), 1)

    def test_slices_are_asked_one_item_each(self):
        with mock.patch.object(DF, "NAMES_PER_CALL", 4):
            names_all = list(self.paper().names)
            slices = DF.chunks(names_all)
            k = len(slices)
            self.assertEqual((k, [len(x) for x in slices]), (4, [4, 4, 4, 5]))  # a last slice of under 10 joins the one before
            replies = []
            for names in slices:
                base = good_rows()
                replies.append(DigestFacts(roles=[
                    base.get(x) or row(x[1], "no_print" if x[0] == "command" else "text", what=x[0]) for x in names]))
            code, fake, _ = self.run_stage(replies)
        self.assertEqual([c["item"] for c in fake.calls], [f"facts_{i:02d}" for i in range(1, k + 1)])

    def test_estimate_has_no_model_call(self):
        with mock.patch("src.llm.ask", side_effect=AssertionError("no call")):
            est = DF.estimate(self.pid, "medium")
        self.assertEqual(est["names"], len(self.paper().names))
        self.assertGreater(est["est_input_tokens"], 0)
        self.assertGreater(est["projected_usd_cap"], 0)


class Consumers(unittest.TestCase):
    """Each consumer with a custom command: with the model row it acts, without it nothing changes."""

    def setUp(self):
        facts.clear()

    def tearDown(self):
        facts.clear()

    CITE = {"name": "citefullauthor", "what": "command", "role": "citation", "cite_form": "author", "key_arg": 1}

    def test_normalize_cite_command(self):
        import normalize
        from src.citestyle import CiteStyle
        text = r"As \citefullauthor{Hinton06} showed."
        without = normalize.protect(text, normalize.Tokens(), {}, "body", CiteStyle())
        self.assertNotIn("XJATSCITE", without)
        facts.set_rows([self.CITE])
        toks = normalize.Tokens()
        out = normalize.protect(text, toks, {}, "body", CiteStyle())
        self.assertIn("XJATSCITE0001X", out)
        tok = next(iter(toks.items.values()))
        self.assertEqual((tok["key"], tok["command"], tok["form"]), ("Hinton06", "citefullauthor", "author"))

    def test_normalize_nocite_like_command_prints_nothing(self):
        import normalize
        from src.citestyle import CiteStyle
        facts.set_rows([{"name": "silentcite", "what": "command", "role": "citation", "cite_form": "nocite", "key_arg": 1}])
        out = normalize.protect(r"A\silentcite{k1} B", normalize.Tokens(), {}, "body", CiteStyle())
        self.assertNotIn("silentcite", out)
        self.assertNotIn("XJATSCITE", out)

    def test_normalize_reference_command_becomes_a_standard_one(self):
        import normalize
        from src.citestyle import CiteStyle
        text = r"see \subref{fig:a} and \cpageref{fig:b}"
        out = normalize.protect(text, normalize.Tokens(), {}, "body", CiteStyle())
        self.assertNotIn("XJATSREF", out)
        facts.set_rows([{"name": "subref", "what": "command", "role": "reference", "ref_form": "sub", "label_arg": 1},
                        {"name": "cpageref", "what": "command", "role": "reference", "ref_form": "page", "label_arg": 1}])
        toks = normalize.Tokens()
        out = normalize.protect(text, toks, {}, "body", CiteStyle())
        cmds = sorted((t["command"], t["key"]) for t in toks.items.values())
        self.assertEqual(cmds, [("pageref", "fig:b"), ("ref", "fig:a")])

    def test_normalize_front_command_args(self):
        import normalize
        text = r"\title{T}\emailAdd{a@b.org}"
        self.assertEqual(len(normalize.front_command_args(text)), 1)
        facts.set_rows([{"name": "emailAdd", "what": "command", "role": "front", "part": "email", "content_arg": 1}])
        self.assertEqual(len(normalize.front_command_args(text)), 2)

    def test_front_stage_sends_the_new_command_to_the_model(self):
        import front
        flat = ("\\documentclass{article}\n\\title{T}\n\\emailAdd{a@b.org}\n\\affil[1]{Dept}{Univ}\n"
                "\\begin{document}\\maketitle\\section{A}x\\end{document}")
        structure = {"first_body_heading": "h1", "headings": [{"id": "h1", "start": flat.index("\\section")
                                                              - flat.index("\\begin{document}") - len("\\begin{document}")}]}
        cmds = front.front_source(flat, structure)["preamble_commands"]
        self.assertEqual(cmds, ["\\title{T}", "\\affil[1]{Dept}"])
        facts.set_rows([{"name": "emailAdd", "what": "command", "role": "front", "part": "email", "content_arg": 1},
                        {"name": "affil", "what": "command", "role": "front", "part": "affiliation", "content_arg": 2}])
        cmds = front.front_source(flat, structure)["preamble_commands"]
        self.assertEqual(cmds, ["\\title{T}", "\\emailAdd{a@b.org}", "\\affil[1]{Dept}"])  # affil is static: arg 1 as before
        facts.set_rows([{"name": "emailAdd", "what": "command", "role": "front", "part": "email", "content_arg": 1},
                        {"name": "fancyaff", "what": "command", "role": "front", "part": "affiliation", "content_arg": 2}])
        flat2 = flat.replace("\\affil[1]{Dept}{Univ}", "\\fancyaff[1]{Dept}{Univ}")
        cmds = front.front_source(flat2, structure)["preamble_commands"]
        self.assertIn("\\fancyaff[1]{Dept}{Univ}", cmds)   # a model command is read up to its content_arg

    def test_references_and_inventory_cite_keys(self):
        import inventory
        import references
        body = r"x \citefullauthor{Hinton06} y \citep[p.~2]{A,B}"
        self.assertEqual(inventory.cite_keys(body), ["A", "B"])
        self.assertEqual([m.group(2) for m in references.cite_re().finditer(body)], ["A,B"])
        facts.set_rows([self.CITE])
        self.assertEqual(inventory.cite_keys(body), ["Hinton06", "A", "B"])
        self.assertEqual([m.group(2) for m in references.cite_re().finditer(body)], ["Hinton06", "A,B"])

    def test_inventory_nocite_like_command_adds_no_key(self):
        import inventory
        facts.set_rows([{"name": "silentcite", "what": "command", "role": "citation", "cite_form": "nocite", "key_arg": 1}])
        self.assertEqual(inventory.cite_keys(r"\silentcite{k1} \cite{k2}"), ["k2"])

    def test_integrity_source_xref_targets(self):
        from src.integrity import source_xref_targets
        xref = {"cite": {"Hinton06": "r1"}, "label": {"fig:b": "f2"}}
        tex = r"\citefullauthor{Hinton06} and \cpageref{fig:b}"
        self.assertEqual(source_xref_targets(tex, xref), [])
        facts.set_rows([self.CITE, {"name": "cpageref", "what": "command", "role": "reference",
                                    "ref_form": "page", "label_arg": 1}])
        got = source_xref_targets(tex, xref)
        self.assertEqual([g[2] for g in got], [["r1"], ["f2"]])

    def test_tex_words_skip_model_cite_keys(self):
        from src.texutil import tex_words
        self.assertIn("hinton06", tex_words(r"as \citefullauthor{Hinton06} showed"))
        facts.set_rows([self.CITE])
        w = tex_words(r"as \citefullauthor{Hinton06} showed")
        self.assertNotIn("hinton06", w)
        self.assertIn("showed", w)

    def test_stymacros_deny_model_names(self):
        from src.stymacros import _name_denied
        self.assertIsNone(_name_denied("emailAdd"))
        facts.set_rows([{"name": "emailAdd", "what": "command", "role": "front", "part": "email", "content_arg": 1}])
        self.assertIn("model role", _name_denied("emailAdd"))

    def test_jats_walk_float_kind_from_facts(self):
        from src.jats_walk import label_kinds
        tex = r"\begin{scheme}\label{sch:a}\end{scheme}\begin{suppfigure}\label{s:b}\end{suppfigure}"
        got = label_kinds(tex)
        self.assertEqual((got["sch:a"], got["s:b"]), (None, "fig"))           # the name guess knows only "figure"
        facts.set_rows([{"name": "scheme", "what": "environment", "role": "float", "float_kind": "scheme"}])
        got = label_kinds(tex)
        self.assertEqual((got["sch:a"], got["s:b"]), ("fig", "fig"))
        facts.set_rows([{"name": "suppfigure", "what": "environment", "role": "float", "float_kind": "table"}])
        with redirect_stderr(io.StringIO()):
            self.assertEqual(label_kinds(tex)["s:b"], "table")                 # the model refines the guess


class PipelineWiring(unittest.TestCase):
    def test_facts_runs_right_after_latex_digest(self):
        import pipeline
        names = [s[0] for s in pipeline.with_sub_stages(pipeline.STAGES)]
        self.assertEqual(names[names.index("latex_digest") + 1], "facts")
        self.assertNotIn("facts", [s[0] for s in pipeline.STAGES])           # STAGES and STAGE_DIRS keep one folder per stage
        self.assertEqual(pipeline.STEPS["facts"], "facts")

    def test_flags_reach_the_facts_script(self):
        import subprocess
        scripts = Path(__file__).resolve().parents[1]
        out = subprocess.run([sys.executable, "-B", str(scripts / "pipeline.py"), "9999.00001v1", "--only", "facts",
                              "--no-model", "--update", "--dry-run"], capture_output=True, text=True, check=True).stdout
        line = [x for x in out.splitlines() if x.endswith("--update --no-model") or "digest_facts.py" in x][0]
        self.assertIn("digest_facts.py 9999.00001v1", line)
        self.assertIn("--update", line)
        self.assertIn("--no-model", line)

    def test_prompt_is_separate_from_call_a(self):
        from src.prompting import assemble
        a = assemble("latex_digest")
        f = assemble("latex_digest/facts")
        self.assertEqual([p.name for p in a.paths], ["core.md"])
        self.assertNotIn("NAMES TO CLASSIFY", a.text)
        self.assertIn("NAMES TO CLASSIFY", f.text)


class StatusProof(Fixture):
    def test_later_facts_file_resolves_the_failed_call(self):
        import status
        (self.dir / "03_latex_digest" / "facts.json").write_text(json.dumps(
            {"written_at": "2026-12-16T10:05:00+00:00", "roles": [{}], "dropped": [{}, {}]}), encoding="utf-8")
        chain = {"attempts": [{"at": "2026-12-16T10:00:00+00:00"}], "label": "facts facts"}
        with mock.patch.object(status, "paper_dir", lambda pid: self.tmp / pid):
            proof = status.facts_superseded(self.pid, chain)
            self.assertIn("1 kept, 2 dropped", proof["proof"])
            chain["attempts"][0]["at"] = "2026-12-16T10:09:00+00:00"   # the call is newer than the file
            self.assertIsNone(status.facts_superseded(self.pid, chain))


if __name__ == "__main__":
    unittest.main()


class MergeKeptRows(unittest.TestCase):
    def test_row_verified_earlier_survives_a_later_regression(self):
        kept = {("command", "corrauthor"): {"name": "corrauthor", "what": "command", "role": "front", "origin": "local"}}
        good = [{"name": "other", "what": "command", "role": "no_print"}]
        dropped = [{"name": "corrauthor", "what": "command", "problems": ["origin"]}]
        out, d = DF.merge_kept(good, dropped, kept)
        self.assertEqual({r["name"] for r in out}, {"other", "corrauthor"})
        self.assertEqual(d, [])
