"""The pipeline's HELD NOTES header is not the paper's text (1801.00862v3: rejected 4 times).

A top-level \\thanks gets the note listed under a header line the pipeline appends to the front
payload. The word check used to require that header's words, and `unused` refused them as no
allowed excuse class, so no reply could pass.
"""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import front  # noqa: E402
from front import FrontReply, make_check  # noqa: E402

NOTE = "Based on a Keynote Address at Quantum Computing for Business, 5 December 2017."
REGION = (r"\title{Quantum Computing}" "\n" r"\author{John Preskill}" "\n"
          r"\affiliation{California Institute of Technology, Pasadena CA, USA}" "\n"
          r"\thanks{" + NOTE + "}\n" r"\maketitle" "\n" r"\begin{abstract}Noisy devices are useful.\end{abstract}" "\n")


def payload() -> str:
    notes = front.extract_title_author_notes(REGION)
    return front.apply_held_marking(REGION, notes)


def reply(**extra) -> FrontReply:
    base = {"title_latex": "Quantum Computing",
            "authors": [{"given_names": "John", "surname": "Preskill", "notes": [NOTE]}],
            "affiliations": [{"id": "aff1", "text": "California Institute of Technology, Pasadena CA, USA"}],
            "abstract_latex": "Noisy devices are useful."}
    base["authors"][0]["aff_ids"] = ["aff1"]
    base.update(extra)
    return FrontReply(**base)



def hard(problems):
    """Problems other than the one-time affiliation placement advice (tested in test_aff_parts)."""
    return [p for p in problems if not p.startswith("advice: affiliation")]

class HeaderTest(unittest.TestCase):
    def test_payload_has_the_header_and_the_note(self):
        text = payload()
        self.assertIn(front.HELD_HEADER, text)
        self.assertIn("- " + NOTE, text)

    def test_strip_removes_only_the_header(self):
        stripped = front.strip_held_header(payload())
        self.assertNotIn("HELD NOTES", stripped)
        self.assertNotIn("already extracted", stripped)
        self.assertIn(NOTE, stripped)
        # whitespace in the header may differ (a re-wrapped payload)
        wrapped = "x " + front.HELD_HEADER.replace(" (", "\n(") + " y"
        self.assertNotIn("HELD", front.strip_held_header(wrapped))

    def test_header_words_are_not_required(self):
        src = payload()
        problems = make_check(src, src)(reply())
        self.assertEqual([p for p in problems if "in no field" in p], [], problems)

    def test_echo_in_unused_is_cleaned_not_rejected(self):
        for reason in ("dead-code", "held-duplicate", "held notes header artifact"):
            src = payload()
            r = reply(unused=[{"text": front.HELD_HEADER, "reason": reason}])
            problems = make_check(src, src)(r)
            self.assertEqual(hard(problems), [], (reason, problems))
            self.assertEqual(r.unused, [], "the echo must not stay in the kept reply")

    def test_echo_in_other_metadata_and_pieces_of_the_header(self):
        src = payload()
        r = reply(other_metadata=[{"text": "HELD NOTES (already extracted;", "reason": "x"}],
                  unused=[{"text": "do not put in other_metadata or unused", "reason": "x"}])
        self.assertEqual(hard(make_check(src, src)(r)), [])
        self.assertEqual((r.other_metadata, r.unused), ([], []))

    def test_header_inside_a_longer_item_is_cut_out_and_the_rest_kept(self):
        r = reply(unused=[{"text": front.HELD_HEADER + " Contents", "reason": "heading"}])
        front.drop_held_header_echo(r)
        self.assertEqual([u.text for u in r.unused], ["Contents"])

    def test_real_unused_items_are_untouched(self):
        r = reply(unused=[{"text": "Contents", "reason": "heading"},
                          {"text": "do not do this", "reason": "x"},
                          {"text": "held notes", "reason": "x"}])  # < 3 words: not the header
        front.drop_held_header_echo(r)
        self.assertEqual([u.text for u in r.unused], ["Contents", "do not do this", "held notes"])

    def test_words_the_paper_prints_are_still_required(self):
        src = payload()
        r = reply(abstract_latex="Noisy devices are useful.")
        r.authors[0].notes = []  # the note is printed in the source and held nowhere: still caught
        problems = make_check(src, src)(r)
        self.assertTrue([p for p in problems if "in no field" in p], problems)

    def test_no_notes_no_header(self):
        self.assertEqual(front.apply_held_marking(REGION, []), REGION)


class LoggedRepliesOf1801(unittest.TestCase):
    """The four rejected replies of the real run now pass the check (skipped without the data)."""

    def test_logged_front_replies_pass(self):
        D = ROOT / "data" / "output" / "1801.00862v3"
        logs = sorted((D / "00_api_call_logs").glob("*_front")) if D.is_dir() else []
        if not logs:
            self.skipTest("no data/output/1801.00862v3 front logs")
        flat = (D / "01_sources" / "main_flat.tex").read_text(encoding="utf-8")
        structure = json.loads((D / "04_structure" / "structure.json").read_text(encoding="utf-8"))
        src = front.front_source(flat, structure)
        text = "\n".join(src["preamble_commands"]) + "\n" + src["region"]
        self.assertIn(front.HELD_HEADER, text)
        check = make_check(text, text, front.ack_source(flat, structure), flat=flat)
        for log in logs:
            r = FrontReply(**json.loads((log / "response_text.txt").read_text(encoding="utf-8")))
            self.assertEqual(hard(check(r)), [], log.name)


if __name__ == "__main__":
    unittest.main()
