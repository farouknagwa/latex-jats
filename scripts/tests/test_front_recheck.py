"""Task 13 (2610.36326 front, rejected 3 times on 2026-11-02): the checks, not the replies, were wrong.

* a name printed twice (author line + an ORCID list) is one author: credited once per printed copy;
* a title line break `\\\\` written back with one backslash (JSON escaping) is the same title;
  the kept value is the exact source passage;
* an affiliation marker glued to the text ("1Department") is stripped (unless the source prints it);
* feedback lists every earlier attempt's problems, not only the last one's;
* a reply rejected by the old checks is reused at $0 when today's checks pass it (front),
  and status.py accepts that output on the log it names (reply_from).
"""
import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import front  # noqa: E402
import status  # noqa: E402
from src import llm  # noqa: E402
from src.common import STAGE_DIRS  # noqa: E402
from test_handover_fixes import MODEL, TempPaper  # noqa: E402

SRC = r"""\title{Random Operators:\\
Tree Spectra}
\author{
Nino Nagata$^{1}$ and Ryoichi Suzuki$^{2}$\\
\small $^{1}$Department of Mathematics, Kyoto University, Japan\\
\small $^{2}$School of Management, Tokyo University, Japan\\
\footnotesize ORCID: Nino Nagata 0009-0009-5064-0499;\\
\footnotesize Ryoichi Suzuki 0000-0001-9979-1882}
"""


def reply(**over):
    base = {
        "title_latex": "Random Operators:\\\\\nTree Spectra",
        "authors": [{"given_names": "Nino", "surname": "Nagata", "orcid": "0009-0009-5064-0499", "aff_ids": ["aff1"]},
                    {"given_names": "Ryoichi", "surname": "Suzuki", "orcid": "0000-0001-9979-1882", "aff_ids": ["aff2"]}],
        "affiliations": [{"id": "aff1", "text": "Department of Mathematics, Kyoto University, Japan"},
                         {"id": "aff2", "text": "School of Management, Tokyo University, Japan"}],
        "unused": [{"text": "ORCID", "reason": "label"}],
    }
    base.update(over)
    return front.FrontReply.model_validate(base)



def hard(problems):
    """Problems other than the one-time affiliation placement advice (tested in test_aff_parts)."""
    return [p for p in problems if not p.startswith("advice: affiliation")]

class FrontChecks(unittest.TestCase):
    def setUp(self):
        self.check = front.make_check(SRC, SRC)

    def test_name_printed_twice_counts_twice(self):
        self.assertEqual(hard(self.check(reply())), [])

    def test_missing_name_still_rejected(self):
        r = reply(authors=[{"given_names": "Nino", "surname": "Nagata", "aff_ids": ["aff1"]}])
        self.assertTrue(any("ryoichi" in p for p in self.check(r)))

    def test_single_backslash_line_break_is_the_source_title(self):
        r = reply(title_latex="Random Operators:\\\nTree Spectra")
        self.assertEqual(hard(self.check(r)), [])
        self.assertEqual(r.title_latex, "Random Operators:\\\\\nTree Spectra")  # the source's own passage

    def test_other_title_still_rejected(self):
        self.assertTrue(any("title_latex" in p for p in self.check(reply(title_latex="Random Operator Tree Spectra"))))

    def test_glued_affiliation_marker_is_stripped(self):
        r = reply(affiliations=[{"id": "aff1", "text": "1Department of Mathematics, Kyoto University, Japan"},
                                {"id": "aff2", "text": "2School of Management, Tokyo University, Japan"}])
        self.assertEqual(hard(self.check(r)), [])
        self.assertEqual(r.affiliations[0].text, "Department of Mathematics, Kyoto University, Japan")

    def test_printed_leading_number_is_kept(self):
        self.assertEqual(front.strip_aff_marker("3M Company, St Paul", {"3m", "company", "st", "paul"}), "3M Company, St Paul")
        self.assertEqual(front.strip_aff_marker("2,*School of X", {"school", "of", "x"}), "School of X")


class FundingWords(unittest.TestCase):
    ACK = r"S. Moon was  supported by the National Research Foundation of Korea(NRF) grant (No. RS-2022-NR072398, \ No. 12)."

    def test_spacing_and_punctuation_differences_pass(self):
        check = front.make_check(SRC, SRC, self.ACK)
        r = reply(funding={"statement": "S. Moon was supported by the National Research Foundation of Korea (NRF) grant (No. RS-2022-NR072398, No. 12).",
                           "awards": [{"funder": "National Research Foundation of Korea (NRF)", "award_ids": ["RS-2022-NR072398", "12"]}]})
        self.assertEqual(hard(check(r)), [])

    def test_unprinted_funder_rejected(self):
        check = front.make_check(SRC, SRC, self.ACK)
        r = reply(funding={"statement": "Supported by the National Science Foundation.", "awards": []})
        self.assertTrue(any("funding statement" in p for p in check(r)))
        r = reply(funding={"statement": "", "awards": [{"funder": "NSF", "award_ids": ["RS-2022-NR072398"]}]})
        self.assertTrue(any("'NSF'" in p for p in check(r)))


class ClassPrintedText(unittest.TestCase):
    def test_escaped_email_and_class_label(self):
        src = SRC + "\n\\email{zhengni\\_hu@sjtu.edu.cn}\n\\subjclass[2020]{35J50, 35J61}\n"
        check = front.make_check(src, src)
        r = reply()
        r.authors[0].emails = ["zhengni_hu@sjtu.edu.cn"]
        r.other_metadata = [front.Unused(text="2020 Mathematics Subject Classification: 35J50, 35J61", reason="MSC")]
        probs = check(r)
        self.assertFalse(any("e-mail" in p or "classification" in p for p in probs), probs)

    def test_label_not_credited_without_command(self):
        check = front.make_check(SRC, SRC)
        r = reply()
        r.authors[0].emails = ["nobody_x@example.org"]
        self.assertTrue(any("e-mail" in p for p in check(r)))


class Feedback(unittest.TestCase):
    def test_cumulative(self):
        text = llm.cumulative_feedback(["title wrong"], ["names missing", "title wrong"])
        self.assertIn("title wrong", text)
        self.assertIn("keep them fixed:\n- names missing", text)
        self.assertEqual(text.count("title wrong"), 1)
        self.assertNotIn("Earlier replies", llm.cumulative_feedback(["a"], []))

    def test_max_attempts_env(self):
        with mock.patch.dict(os.environ, {"LATEX_JATS_MAX_ATTEMPTS": "1"}):
            self.assertEqual(llm.max_attempts_allowed(), 1)
        with mock.patch.dict(os.environ, {"LATEX_JATS_MAX_ATTEMPTS": "99"}):
            self.assertEqual(llm.max_attempts_allowed(), llm.MAX_ATTEMPTS)
        with mock.patch.dict(os.environ, {"LATEX_JATS_MAX_ATTEMPTS": ""}):
            self.assertEqual(llm.max_attempts_allowed(), llm.MAX_ATTEMPTS)

    def test_one_attempt_means_one_call(self):
        from pydantic import BaseModel  # noqa: PLC0415

        class R(BaseModel):
            x: int
        calls = []
        with tempfile.TemporaryDirectory() as tmp, \
                mock.patch.dict(os.environ, {"LATEX_JATS_MAX_ATTEMPTS": "1", "LATEX_JATS_NO_MODEL": ""}), \
                mock.patch.object(llm, "generate", side_effect=lambda *a, **k: calls.append(1) or object()), \
                mock.patch.object(llm, "genai_answer_text", return_value='{"x": 1}'), \
                mock.patch.object(llm, "safe_log"), mock.patch.object(llm, "genai_usage", return_value={}), \
                mock.patch.object(llm, "finish_reason", return_value="STOP"), \
                mock.patch("src.ledger.paper_dir", lambda pid: Path(tmp) / pid), \
                mock.patch.object(llm, "paper_dir", lambda pid: Path(tmp) / pid):
            (Path(tmp) / "p").mkdir()
            with self.assertRaises(llm.ModelFailed):
                llm.ask("p", item="paper", step="front", prompt_stage="front", payload="x", schema=R,
                        check=lambda r: ["bad"], model=MODEL, thinking="medium", report=None)
        self.assertEqual(len(calls), 1)


class ReuseRejected(TempPaper):
    def _log(self, name, payload, prompt, text, status):
        d = self.dir / "00_api_call_logs" / name
        d.mkdir(parents=True)
        (d / "call.json").write_text(json.dumps({"status": status,
                                                 "payload_sha256": hashlib.sha256(payload.encode()).hexdigest()[:16]}))
        (d / "contents_01_prompt.txt").write_text(prompt + "\n")
        (d / "contents_02_text.txt").write_text(payload + "\n")
        (d / "response_text.txt").write_text(text)

    def test_rejected_reply_reused_only_when_asked_and_passing(self):
        from pydantic import BaseModel  # noqa: PLC0415

        class R(BaseModel):
            x: int
        prompt = llm.assemble("front").text
        self._log("2026-11-02T06-43-55.453Z_paper_c-a3_front", "P", prompt, '{"x": 3}', "error")
        self._log("2026-11-02T06-41-51.118Z_paper_c-a2_front", "P", prompt, '{"x": 2}', "error")
        sha = hashlib.sha256(b"P").hexdigest()[:16]
        self.assertIsNone(llm.replay(self.pid, "front", sha, prompt, R, lambda r: []))  # default: never
        got = llm.replay(self.pid, "front", sha, prompt, R, lambda r: [], reuse_rejected=True)
        self.assertEqual(got.x, 3)  # newest
        self.assertEqual(llm.reused_reply(self.pid, "front")["log"], "2026-11-02T06-43-55.453Z_paper_c-a3_front")
        got = llm.replay(self.pid, "front", sha, prompt, R, lambda r: [] if r.x == 2 else ["no"], reuse_rejected=True)
        self.assertEqual(got.x, 2)
        self.assertIsNone(llm.replay(self.pid, "front", sha, prompt, R, lambda r: ["no"], reuse_rejected=True))
        self.assertIsNone(llm.replay(self.pid, "front", sha, "another prompt", R, lambda r: [], reuse_rejected=True))
        # an accepted reply wins over a newer rejected one
        self._log("2026-11-01T00-00-00.000Z_paper_d-a1_front", "P", prompt, '{"x": 9}', "success")
        self.assertEqual(llm.replay(self.pid, "front", sha, prompt, R, lambda r: [], reuse_rejected=True).x, 9)

    def test_status_accepts_output_named_by_reply_from(self):
        chain = {"step": "front", "item": "paper", "label": "front paper",
                 "attempts": [{"folder": f"f{a}", "attempt": a, "status": "error", "at": "2026-11-02T06:4%d:00+00:00" % a}
                              for a in (1, 2, 3)]}
        out = self.dir / STAGE_DIRS["front"] / "front.json"
        out.parent.mkdir(parents=True)
        with mock.patch.object(status, "paper_dir", lambda pid: self.tmp / pid):
            out.write_text(json.dumps({"reply_from": {"log": "f3", "status_then": "error"}}))
            self.assertIn("reused", status.reused_rejected(self.pid, chain)["how"])
            out.write_text(json.dumps({"reply_from": {"log": "other", "status_then": "error"}}))
            self.assertIsNone(status.reused_rejected(self.pid, chain))
            out.write_text("{}")
            self.assertIsNone(status.reused_rejected(self.pid, chain))


class AbstractAndNames(unittest.TestCase):
    SRC_ABS = SRC + r"\begin{abstract}Hello world abstract text here.\end{abstract}"

    def test_empty_abstract_rejected_when_source_has_env(self):
        check = front.make_check(self.SRC_ABS, self.SRC_ABS)
        self.assertTrue(any("abstract_latex is empty" in p for p in check(reply())))

    def test_abstract_in_other_metadata_rejected(self):
        check = front.make_check(self.SRC_ABS, self.SRC_ABS)
        r = reply(abstract_latex="Hello world abstract text here.")
        r.other_metadata = [front.Unused(text="Hello world abstract text here.", reason="abstract")]
        self.assertTrue(any("other_metadata" in p for p in check(r)))

    def test_swapped_given_surname_rejected(self):
        r = reply(authors=[
            {"given_names": "Nagata", "surname": "Nino", "orcid": "0009-0009-5064-0499", "aff_ids": ["aff1"]},
            {"given_names": "Ryoichi", "surname": "Suzuki", "orcid": "0000-0001-9979-1882", "aff_ids": ["aff2"]},
        ])
        self.assertTrue(any("swapped" in p for p in front.make_check(SRC, SRC)(r)))

    def test_date_iso_must_match_date_text(self):
        r = reply(date_text="30 July 2018", date_iso="2018-07-31")
        self.assertTrue(any("date_iso" in p for p in front.make_check(SRC, SRC)(r)))

    def test_same_length_front_edit_is_not_reusable(self):
        a = r"\title{Hello world title here}"
        b = r"\title{Hallo world title here}"
        cached = {
            "source_sha256": hashlib.sha256(a.encode("utf-8")).hexdigest(),
            "source_words": 4,
            "ack_words": 0,
        }
        self.assertTrue(front.front_cache_reusable(cached, a, 0))
        self.assertFalse(front.front_cache_reusable(cached, b, 0))


if __name__ == "__main__":
    unittest.main()
