"""references.py chunk plumbing (review 2026-12-14 R2, R9, R10, R12): a chunk stores only its own
keys, real bib keys get a subset retry, the subset retry replaces the whole-chunk re-sends, and the
year guard does not read pages or ids as years. $0: llm.generate is stubbed."""
from __future__ import annotations

import io
import json
import os
import re
import sys
import types as pytypes
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import references  # noqa: E402
from references import RefsReply, Segment, TaggedRef, make_check, subset_retry_keys  # noqa: E402
from src import llm  # noqa: E402
from src.llm import ModelFailed  # noqa: E402
from test_handover_fixes import MODEL, TempPaper  # noqa: E402

# these tests stub the network call: the kill switch is lifted per test (conftest), never for the session
pytestmark = pytest.mark.usefixtures("model_calls_allowed")

BIB = r"""\documentclass{article}\begin{document}Text \cite{a1,b2,c3,d4}.
\begin{thebibliography}{9}
\bibitem{a1} A. Smith, First title, J. One 1 (2001).
\bibitem{b2} B. Jones, Second title, J. Two 2 (2002).
\bibitem{c3} C. Brown, Third title, J. Three 3 (2003).
\bibitem{d4} D. White, Fourth title, J. Four 4 (2004).
\end{thebibliography}
\end{document}
"""

ENTRY = re.compile(r"^\[([^\]]+)\] (.*)$", re.M)


def _whole(key: str, text: str, ptype: str = "journal") -> dict:
    return {"key": key, "publication_type": ptype, "language": "",
            "segments": [{"text": text, "field": "none", "person": 0, "role": "none"}]}


class _Run(TempPaper):
    def setUp(self):
        super().setUp()
        src = self.dir / "01_sources"
        src.mkdir()
        (src / "main_flat.tex").write_text(BIB, encoding="utf-8")
        self.calls: list[list[str]] = []  # keys asked per generate() call

    def reply_for(self, keys_texts: list[tuple[str, str]], contents: list) -> dict:
        raise NotImplementedError

    def run_refs(self, *argv: str) -> tuple[int, dict, str]:
        def gen(model, contents, config, report):
            payload = contents[1]
            asked = ENTRY.findall(payload.split("\n\nKeys of all entries")[0])
            self.calls.append([k for k, _ in asked])
            return pytypes.SimpleNamespace(text=json.dumps(self.reply_for(asked, contents)), finish="STOP")

        out = io.StringIO()
        with mock.patch.dict(os.environ, {"LATEX_JATS_NO_MODEL": ""}), \
             mock.patch.object(llm, "generate", gen), \
             mock.patch.object(llm, "genai_answer_text", lambda r: r.text), \
             mock.patch.object(llm, "finish_reason", lambda r: r.finish), \
             mock.patch.object(llm, "genai_usage", lambda r: {"input_tokens": 100, "output_tokens": 100}), \
             mock.patch.object(llm, "safe_log", lambda *a, **k: None), \
             mock.patch.object(sys, "argv", ["references.py", self.pid, "--model", MODEL, *argv]), \
             redirect_stdout(out):
            rc = references.main()
        data = json.loads((self.dir / "06_references" / "references.json").read_text(encoding="utf-8"))
        return rc, {r["key"]: r for r in data["refs"]}, out.getvalue()


class ChunkStoresOnlyItsOwnKeys(_Run):
    """R2: chunk 2's reply also carries a1 (a chunk-1 key): it must not overwrite chunk 1's a1."""

    def reply_for(self, asked, contents):
        refs = [_whole(k, t) for k, t in asked]
        if [k for k, _ in asked] == ["c3", "d4"]:
            refs.append(_whole("a1", "WRONG TEXT FROM ANOTHER CHUNK", ptype="book"))
        return {"refs": refs}

    def test_extra_key_of_another_chunk_is_ignored(self):
        rc, refs, out = self.run_refs("--batch", "2", "--workers", "1")
        self.assertEqual(rc, 0, out)
        self.assertEqual("".join(s["text"] for s in refs["a1"]["segments"]), refs["a1"]["text"])
        self.assertEqual(refs["a1"]["publication_type"], "journal")
        self.assertIn("refs_02: 2 entries tagged", out)


class SubsetRetryReplacesWholeChunkResends(_Run):
    """R10: one bad entry in a 4-entry chunk is asked again on its own at once: 2 calls, not
    max_attempts whole-chunk re-sends followed by the subset call."""

    def reply_for(self, asked, contents):
        keys = [k for k, _ in asked]
        refs = []
        for k, t in asked:
            if k == "b2" and len(keys) > 1:  # the whole chunk always gets b2 wrong
                refs.append(_whole(k, t[:-1]))
            else:
                refs.append(_whole(k, t))
        return {"refs": refs}

    def test_one_whole_chunk_call_then_the_subset(self):
        rc, refs, out = self.run_refs("--batch", "4", "--workers", "1")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.calls, [["a1", "b2", "c3", "d4"], ["b2"]])
        for key in ("a1", "b2", "c3", "d4"):
            self.assertFalse(refs[key].get("untagged"), key)
            self.assertEqual("".join(s["text"] for s in refs[key]["segments"]), refs[key]["text"])
        # ledger: every attempt made was reserved and charged
        from src import ledger
        self.assertEqual(ledger.summary(self.pid)["calls"], 2)


class ChunkLevelFailureStillResendsChunk(_Run):
    """A reply that does not parse is a chunk-level failure: the whole chunk is asked again."""

    def reply_for(self, asked, contents):
        if len(self.calls) == 1:
            return {"refs": "not a list"}
        return {"refs": [_whole(k, t) for k, t in asked]}

    def test_unparsable_reply_resends_the_chunk(self):
        rc, refs, out = self.run_refs("--batch", "4", "--workers", "1")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.calls, [["a1", "b2", "c3", "d4"]] * 2)


class AskStopEarly(TempPaper):
    def _ask(self, stop_early, replies):
        sent = []

        def gen(model, contents, config, report):
            sent.append(contents)
            return pytypes.SimpleNamespace(text=replies.pop(0), finish="STOP")

        with mock.patch.dict(os.environ, {"LATEX_JATS_NO_MODEL": ""}), \
             mock.patch.object(llm, "generate", gen), \
             mock.patch.object(llm, "genai_answer_text", lambda r: r.text), \
             mock.patch.object(llm, "finish_reason", lambda r: r.finish), \
             mock.patch.object(llm, "genai_usage", lambda r: {"input_tokens": 10, "output_tokens": 10}), \
             mock.patch.object(llm, "safe_log", lambda *a, **k: None):
            try:
                return llm.ask(self.pid, item="refs_01", step="references", prompt_stage="references",
                               payload="P", schema=RefsReply, check=lambda r: ["a1: bad"], model=MODEL,
                               thinking="low", report=None, stop_early=stop_early), sent
            except ModelFailed as error:
                return error, sent

    def test_stop_early_ends_after_one_attempt_with_the_reply(self):
        reply = json.dumps({"refs": [_whole("a1", "x")]})
        err, sent = self._ask(lambda r, p: True, [reply] * 4)
        self.assertIsInstance(err, ModelFailed)
        self.assertEqual(len(sent), 1)
        self.assertEqual(err.reply.refs[0].key, "a1")
        self.assertEqual(err.problems, ["a1: bad"])

    def test_without_stop_all_attempts_are_used_and_last_reply_kept(self):
        reply = json.dumps({"refs": [_whole("a1", "x")]})
        err, sent = self._ask(lambda r, p: False, [reply] * llm.max_attempts_allowed())
        self.assertIsInstance(err, ModelFailed)
        self.assertEqual(len(sent), llm.max_attempts_allowed())
        self.assertIsNotNone(err.reply)


class RealBibKeys(unittest.TestCase):
    """R9: subset retry for keys that start with digits or hold + & / . :"""

    def test_ads_bibcodes_and_plus_keys(self):
        batch = {"2019ApJ...882L..12S", "1998A&A...331..L41S", "Smith+2019", "hep-th/9802109", "ok"}
        problems = ["2019ApJ...882L..12S: missing from the reply",
                    "1998A&A...331..L41S: segments joined do not equal the entry text; first difference at character 3",
                    "Smith+2019: appears more than once",
                    "hep-th/9802109: empty source segment",
                    "advice: ok: source 'X, NY' ends with 'NY'"]
        self.assertEqual(subset_retry_keys(problems, batch),
                         {"2019ApJ...882L..12S", "1998A&A...331..L41S", "Smith+2019", "hep-th/9802109"})

    def test_key_with_colon_space_prefix_takes_longest(self):
        self.assertEqual(subset_retry_keys(["a: b: missing from the reply"], {"a", "a: b", "c"}), {"a: b"})

    def test_unknown_key_is_chunk_level(self):
        self.assertIsNone(subset_retry_keys(["zz: missing from the reply"], {"a", "b"}))


def _seg(text: str, field: str = "none", person: int = 0) -> Segment:
    return Segment(text=text, field=field, person=person, role="none")


class YearGuard(unittest.TestCase):
    """R12: the one-year guard must not read pages, longer numbers or arXiv ids as years."""

    def _problems(self, text, segs):
        reply = RefsReply(refs=[TaggedRef(key="a", publication_type="journal", language="", segments=segs)])
        return [p for p in make_check([{"key": "a", "text": text}])(reply) if not p.startswith("advice:")]

    def test_pages_are_not_a_second_year(self):
        text = "Smith, Phys. Rev. 12, 1234-1240 (2001)."
        segs = [_seg("Smith", "surname", 1), _seg(", Phys. Rev. 12, 1234-1240 ("), _seg("1999", "year"), _seg(").")]
        self.assertTrue(any("is not the entry's year 2001" in p for p in self._problems(text, segs)))

    def test_page_number_is_not_the_year(self):
        text = "Smith, Phys. Rev. 12, 1890 (2001)."
        segs = [_seg("Smith", "surname", 1), _seg(", Phys. Rev. 12, 1890 ("), _seg("2001", "year"), _seg(").")]
        # 1890 is a real-looking year: two years, no guess (unchanged behaviour)
        self.assertEqual(self._problems(text, segs), [])

    def test_arxiv_id_and_long_number_not_years(self):
        self.assertEqual(references.YEAR_IN_TEXT.findall("arXiv:1706.03762, 12345, pp. 2001-2010, 2017"), ["2017"])
        self.assertEqual(references.YEAR_IN_TEXT.findall("hep-th/9802109 (1998)"), ["1998"])


if __name__ == "__main__":
    unittest.main()
