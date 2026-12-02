"""Issue 1: nested front-matter commands, double-held leftovers, replay adapt, front_dupes."""
from __future__ import annotations

import hashlib
import json
import os
import sys
import unittest
from pathlib import Path
from unittest import mock

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import front  # noqa: E402
from fidelity import check_front_dupes  # noqa: E402
from src import llm, texutil  # noqa: E402
from src.texutil import tex_words  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402

PINNED_FRONT_RE = (
    r"\\(title|subtitle|author|date|affiliation|affil|address|institute|"
    r"institution|email|thanks|keywords|keyword|orcid|orcidID|corresp|"
    r"correspondingauthor|received|accepted|published|dedicatory|subjclass|"
    r"pacs|PACS|msc|titlerunning|authorrunning|shorttitle|shortauthors)\*?(?![A-Za-z])"
)

NEST_FLAT = r"""\documentclass{article}
\title{Test Paper}
\author{Yoshua Bengio\thanks{CIFAR Senior Fellow}}
\begin{document}
\maketitle
\section{Intro}
Hello.
\end{document}
"""
NEST_STRUCT = {"first_body_heading": "h01", "headings": [
    {"id": "h01", "start": 0, "end": 16, "title": "Intro", "role": "section"},
]}


def _reply(**over):
    base = {
        "title_latex": "Test Paper",
        "authors": [{"given_names": "Yoshua", "surname": "Bengio", "notes": ["CIFAR Senior Fellow"]}],
        "affiliations": [],
        "other_metadata": [],
        "unused": [],
        "permissions": [],
    }
    base.update(over)
    return front.FrontReply.model_validate(base)


class FrontCommandsMove(unittest.TestCase):
    def test_front_re_unchanged(self):
        self.assertEqual(front.FRONT_RE.pattern, PINNED_FRONT_RE)
        self.assertIs(front.FRONT_COMMANDS, texutil.FRONT_COMMANDS)


class FrontSourceNesting(unittest.TestCase):
    def test_nested_thanks_sent_once_with_parent(self):
        src = front.front_source(NEST_FLAT, NEST_STRUCT)
        cmds = src["preamble_commands"]
        self.assertEqual(sum(c.startswith(r"\thanks") for c in cmds), 0)
        self.assertTrue(any(c.startswith(r"\author") and r"\thanks" in c for c in cmds))
        self.assertTrue(any(c.startswith(r"\title") for c in cmds))

    def test_keep_nested_reproduces_old_list(self):
        nested = front.front_source(NEST_FLAT, NEST_STRUCT, keep_nested=True)
        cmds = nested["preamble_commands"]
        self.assertTrue(any(c.startswith(r"\thanks") for c in cmds))
        self.assertTrue(any(c.startswith(r"\author") and r"\thanks" in c for c in cmds))
        self.assertGreater(len(cmds), len(front.front_source(NEST_FLAT, NEST_STRUCT)["preamble_commands"]))


class DropDoubleHeld(unittest.TestCase):
    SRC = r"\title{Test Paper}\author{Yoshua Bengio\thanks{CIFAR Senior Fellow}}"

    def test_drops_other_metadata_equal_to_author_note(self):
        r = _reply(other_metadata=[{"text": "CIFAR Senior Fellow", "reason": "duplicate thanks"}])
        front.drop_double_held(r, self.SRC)
        self.assertEqual(r.other_metadata, [])

    def test_keeps_when_source_prints_more_often(self):
        src = self.SRC + r"\thanks{CIFAR Senior Fellow}"
        r = _reply(other_metadata=[{"text": "CIFAR Senior Fellow", "reason": "second copy"}])
        front.drop_double_held(r, src)
        self.assertEqual(len(r.other_metadata), 1)

    def test_drops_unused_and_permissions_too(self):
        r = _reply(
            unused=[{"text": "CIFAR Senior Fellow", "reason": "leftover"}],
            permissions=[{"text": "CIFAR Senior Fellow", "kind": "license"}],
        )
        front.drop_double_held(r, self.SRC)
        self.assertEqual(r.unused, [])
        self.assertEqual(r.permissions, [])


class NearDuplicateRule(unittest.TestCase):
    SRC = r"\title{Test Paper}\author{Yoshua Bengio\thanks{CIFAR Senior Fellow}}"

    def test_three_word_contiguous_overlap_fails(self):
        r = _reply(other_metadata=[{
            "text": "Yoshua Bengio, CIFAR Senior Fellow",
            "reason": "duplicate thanks",
        }])
        problems = front.make_check(self.SRC, self.SRC)(r)
        self.assertTrue(any("near-duplicate" in p for p in problems), problems)

    def test_one_word_does_not_fail(self):
        r = _reply(other_metadata=[{"text": "Fellow", "reason": "word"}])
        problems = front.make_check(self.SRC, self.SRC)(r)
        self.assertFalse(any("near-duplicate" in p for p in problems), problems)

    def test_two_word_does_not_fail(self):
        r = _reply(other_metadata=[{"text": "Senior Fellow", "reason": "words"}])
        problems = front.make_check(self.SRC, self.SRC)(r)
        self.assertFalse(any("near-duplicate" in p for p in problems), problems)

    def test_ratio_below_half_does_not_fail(self):
        long_note = "CIFAR Senior Fellow of the University of Montreal extra extra extra extra"
        src = r"\title{Test Paper}\author{Yoshua Bengio\thanks{" + long_note + "}}"
        r = _reply(
            authors=[{"given_names": "Yoshua", "surname": "Bengio", "notes": [long_note]}],
            other_metadata=[{"text": "CIFAR Senior Fellow", "reason": "short"}],
        )
        problems = front.make_check(src, src)(r)
        self.assertFalse(any("near-duplicate" in p for p in problems), problems)

    def test_exact_duplicate_is_dropped_not_near_dup(self):
        r = _reply(other_metadata=[{"text": "CIFAR Senior Fellow", "reason": "duplicate thanks"}])
        problems = front.make_check(self.SRC, self.SRC)(r)
        self.assertFalse(any("near-duplicate" in p for p in problems), problems)
        self.assertEqual(r.other_metadata, [])


class FrontDedupeAdapt(unittest.TestCase):
    def test_new_payload_must_equal_text(self):
        adapt = front.make_front_dedupe_adapt("today", "nested")
        self.assertIsNone(adapt("nested", "other", '{"ok": 1}'))

    def test_old_payload_must_equal_nested(self):
        adapt = front.make_front_dedupe_adapt("today", "nested")
        self.assertIsNone(adapt("something-else", "today", '{"ok": 1}'))

    def test_matching_payloads_return_reply(self):
        adapt = front.make_front_dedupe_adapt("today\n", "nested\n")
        self.assertEqual(adapt("nested", "today", '{"ok": 1}'), '{"ok": 1}')


class FrontReplayMain(TempPaper):
    def setUp(self):
        super().setUp()
        self._no_model = os.environ.get("LATEX_JATS_NO_MODEL")
        os.environ["LATEX_JATS_NO_MODEL"] = "1"
        src_dir = self.dir / "01_sources"
        src_dir.mkdir()
        (src_dir / "main_flat.tex").write_text(NEST_FLAT)
        struct_dir = self.dir / "04_structure"
        struct_dir.mkdir()
        (struct_dir / "structure.json").write_text(json.dumps(NEST_STRUCT))
        front_dir = self.dir / "05_front"
        front_dir.mkdir()
        src = front.front_source(NEST_FLAT, NEST_STRUCT)
        nested = front.front_source(NEST_FLAT, NEST_STRUCT, keep_nested=True)
        ack = front.ack_source(NEST_FLAT, NEST_STRUCT)
        self.text = front.front_payload(self.pid, src, ack)
        self.nested_payload = front.front_payload(self.pid, nested, ack)
        src_latex = "\n".join(src["preamble_commands"]) + "\n" + src["region"]
        (front_dir / "front.json").write_text(json.dumps({
            "title_latex": "Test Paper",
            "authors": [{"given_names": "Yoshua", "surname": "Bengio", "notes": ["CIFAR Senior Fellow"]}],
            "source_words": sum(tex_words(src_latex).values()) + 10,
            "ack_words": 0,
            "region_end": 0,
        }))
        self.prompt = llm.assemble("front").text

    def tearDown(self):
        if self._no_model is None:
            os.environ.pop("LATEX_JATS_NO_MODEL", None)
        else:
            os.environ["LATEX_JATS_NO_MODEL"] = self._no_model
        super().tearDown()

    def _log(self, payload, reply_obj, name="2026-11-03T10-17-07.323Z_paper_x-a1_front"):
        d = self.dir / "00_api_call_logs" / name
        d.mkdir(parents=True)
        (d / "call.json").write_text(json.dumps({
            "status": "success",
            "payload_sha256": hashlib.sha256(payload.encode()).hexdigest()[:16],
        }))
        (d / "contents_01_prompt.txt").write_text(self.prompt + "\n")
        (d / "contents_02_text.txt").write_text(payload + "\n")
        (d / "response_text.txt").write_text(json.dumps(reply_obj))

    def _run_main(self):
        with mock.patch.object(sys, "argv", ["front.py", self.pid]):
            return front.main()

    def test_cached_reply_passes_reused_no_ledger(self):
        self._log(self.nested_payload, {
            "title_latex": "Test Paper",
            "authors": [{"given_names": "Yoshua", "surname": "Bengio", "notes": ["CIFAR Senior Fellow"]}],
            "other_metadata": [{"text": "CIFAR Senior Fellow", "reason": "duplicate thanks command in preamble"}],
        })
        self.assertEqual(self._run_main(), 0)
        ledger = self.dir / "cost_ledger.jsonl"
        self.assertFalse(ledger.exists() and ledger.read_text().strip())
        kept = json.loads((self.dir / "05_front" / "front.json").read_text())
        self.assertEqual(kept["other_metadata"], [])
        self.assertIn("reply_from", kept)

    def test_cached_reply_fails_fresh_call_path(self):
        self._log(self.nested_payload, {
            "title_latex": "Test Paper",
            "authors": [{"given_names": "Yoshua", "surname": "Bengio", "notes": ["CIFAR Senior Fellow"]}],
            "other_metadata": [{"text": "Yoshua Bengio, CIFAR Senior Fellow", "reason": "duplicate thanks"}],
        })
        with self.assertRaises(llm.ModelBlocked):
            self._run_main()

    def test_other_payload_change_no_carry_over(self):
        other = self.nested_payload.replace("Test Paper", "Other Title")
        self._log(other, {
            "title_latex": "Test Paper",
            "authors": [{"given_names": "Yoshua", "surname": "Bengio", "notes": ["CIFAR Senior Fellow"]}],
        })
        with self.assertRaises(llm.ModelBlocked):
            self._run_main()


class FrontDupesFidelity(unittest.TestCase):
    SRC = r"\title{Test Paper}\author{Yoshua Bengio\thanks{CIFAR Senior Fellow}}"

    def test_duplicate_custom_meta_fails(self):
        xml = """<article><front><article-meta>
          <author-notes><fn><p>CIFAR Senior Fellow</p></fn></author-notes>
          <custom-meta-group><custom-meta>
            <meta-name>duplicate thanks</meta-name>
            <meta-value>CIFAR Senior Fellow</meta-value>
          </custom-meta></custom-meta-group>
        </article-meta></front></article>"""
        res = check_front_dupes(etree.fromstring(xml), self.SRC)
        self.assertFalse(res["ok"])
        self.assertEqual(res["data"]["level"], "error")
        self.assertTrue(res["data"]["duplicates"])

    def test_unique_custom_meta_passes(self):
        xml = """<article><front><article-meta>
          <author-notes><fn><p>CIFAR Senior Fellow</p></fn></author-notes>
          <custom-meta-group><custom-meta>
            <meta-name>PACS</meta-name>
            <meta-value>PACS 12.34</meta-value>
          </custom-meta></custom-meta-group>
        </article-meta></front></article>"""
        src = self.SRC + r"\pacs{PACS 12.34}"
        res = check_front_dupes(etree.fromstring(xml), src)
        self.assertTrue(res["ok"])
        self.assertEqual(res["data"]["duplicates"], [])

    def test_missing_from_source_fails(self):
        xml = """<article><front><article-meta>
          <custom-meta-group><custom-meta>
            <meta-name>invented</meta-name>
            <meta-value>Completely Invented Phrase Here</meta-value>
          </custom-meta></custom-meta-group>
        </article-meta></front></article>"""
        res = check_front_dupes(etree.fromstring(xml), self.SRC)
        self.assertFalse(res["ok"])
        self.assertTrue(res["data"]["missing"])

    def test_containment_without_full_equality_passes(self):
        xml = """<article><front><article-meta>
          <author-notes><fn><p>Yoshua Bengio CIFAR Senior Fellow</p></fn></author-notes>
          <custom-meta-group><custom-meta>
            <meta-name>note</meta-name>
            <meta-value>CIFAR Senior Fellow</meta-value>
          </custom-meta></custom-meta-group>
        </article-meta></front></article>"""
        res = check_front_dupes(etree.fromstring(xml), self.SRC)
        self.assertTrue(res["ok"], res)
        self.assertEqual(res["data"]["duplicates"], [])


if __name__ == "__main__":
    unittest.main()
