"""1406.2661v1 front: rejected 4 times in two runs ($0.45).

* the model filled `country` ("Canada", printed only in the acknowledgements) -> the affiliation
  check rejected the whole reply; an unprinted structured part is now blanked instead;
* the model wrote "Universit\\u0000e9" (NUL + "e9") for "Universit\\u00e9" -> repaired before the check;
* an author note with invented labels ("roll-out/visiting note plain text:") is still rejected.
Fixtures are the logged payload and replies of the 2026-11-19 run (a1, a4: only the country was wrong;
a2: broken escape; a3: invented note labels).
"""
import io
import re
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import front  # noqa: E402
from front import FrontReply, make_check  # noqa: E402

FIX = Path(__file__).resolve().parent / "fixtures" / "front_clean" / "1406.2661v1"


def _checker():
    payload = (FIX / "payload.txt").read_text(encoding="utf-8")
    m = re.search(r"PREAMBLE FRONT-MATTER COMMANDS:\n(.*?)\n\nFRONT MATTER \(from[^\n]*\n(.*?)\n\nACKNOWLEDGEMENTS[^\n]*\n(.*)",
                  payload, re.S)
    pre, region, ack = m.group(1), m.group(2), m.group(3).rstrip("\n")
    src_latex = pre + "\n" + region
    return make_check(src_latex, src_latex, ack, paper_id="1406.2661v1")


def logged(n: int) -> FrontReply:
    return FrontReply.model_validate_json((FIX / f"a{n}_response.json").read_text(encoding="utf-8"))


def run(check, reply):
    front._dropped_noted.clear()  # the note is printed once per value and process
    out = io.StringIO()
    with redirect_stdout(out):
        problems = check(reply)
    return problems, out.getvalue()



def hard(problems):
    """Problems other than the one-time affiliation placement advice (tested in test_aff_parts)."""
    return [p for p in problems if not p.startswith("advice: affiliation")]

class UnprintedPart(unittest.TestCase):
    def test_logged_replies_with_canada_pass_and_country_is_blank(self):
        check = _checker()
        for n in (1, 4):
            reply = logged(n)
            self.assertEqual(reply.affiliations[0].country, "Canada")  # the logged reply, as the model wrote it
            problems, printed = run(check, reply)
            self.assertEqual(hard(problems), [], f"a{n}")
            self.assertTrue(any("is in no part" in p for p in problems), f"a{n}: the empty institution is advised")
            self.assertEqual(reply.affiliations[0].country, "")
            self.assertIn("note: 1406.2661v1: affiliation aff1 country 'Canada' dropped", printed)

    def test_printed_country_is_kept(self):
        src = r"\title{T}" "\n" r"\author{A B}" "\n" r"\affiliation{Univ of X, Montreal, Canada}" "\n" r"\maketitle"
        check = make_check(src, src)
        reply = FrontReply(title_latex="T", authors=[{"given_names": "A", "surname": "B", "aff_ids": ["aff1"]}],
                           affiliations=[{"id": "aff1", "text": "Univ of X, Montreal, Canada",
                                          "institution": "Univ of X", "city": "Montreal", "country": "Canada"}])
        problems, printed = run(check, reply)
        self.assertEqual([p for p in problems if "affiliation" in p], [])
        self.assertEqual(reply.affiliations[0].country, "Canada")
        self.assertEqual(printed, "")

    def test_unprinted_text_is_still_rejected(self):
        # only the structured parts are blanked: the whole-affiliation text must still be the source's words
        check = _checker()
        reply = logged(1)
        reply.affiliations[0].text += " Canada"
        problems, _ = run(check, reply)
        self.assertTrue(any("affiliation aff1" in p and "canada" in p for p in problems), problems)


class BrokenEscape(unittest.TestCase):
    def test_repair_escapes(self):
        self.assertEqual(front.repair_escapes("Universit\x00e9 de Montr\x00e9al"), "Université de Montréal")
        self.assertEqual(front.repair_escapes("a\x01b\x7fc"), "abc")
        self.assertEqual(front.repair_escapes("keep\nline\ttab"), "keep\nline\ttab")
        self.assertEqual(front.repair_escapes("Université"), "Université")

    def test_logged_a2_escape_is_repaired_and_passes_the_word_check(self):
        check = _checker()
        reply = logged(2)
        self.assertIn("\x00", reply.affiliations[0].text)
        problems, _ = run(check, reply)
        self.assertIn("Université de Montréal", reply.affiliations[0].text)
        # no problem left that names the repaired words (a2 has other real defects: no abstract)
        self.assertFalse([p for p in problems if "universit" in p or "'e9'" in p], problems)

    def test_repair_is_checked_not_trusted(self):
        # a repaired word that is not in the source is still rejected
        check = _checker()
        reply = logged(1)
        reply.affiliations[0].text = reply.affiliations[0].text.replace("Université", "Universit\x00e8x")
        problems, _ = run(check, reply)
        self.assertTrue(any("affiliation aff1" in p for p in problems), problems)


class AuthorNote(unittest.TestCase):
    def test_roll_out_note_is_still_rejected(self):
        check = _checker()
        reply = logged(3)
        problems, _ = run(check, reply)
        notes = [p for p in problems if p.startswith("author note")]
        self.assertEqual(len(notes), 2, problems)
        self.assertTrue(all("roll" in p for p in notes))


if __name__ == "__main__":
    unittest.main()
