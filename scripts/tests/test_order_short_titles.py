"""v8.3: heading short titles are dropped in CHK-02 and excused in words."""
from __future__ import annotations

import json
import re
import sys
import tarfile
import unittest
from collections import Counter
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from latex_digest import HeadingCommand, MacroDef, consistency_problems  # noqa: E402
from src.headings import find_headings, short_arg_spans, short_title_excuses  # noqa: E402
from src.integrity import _body_main_order_deletions  # noqa: E402
from src.texutil import tex_text, words  # noqa: E402

ROOT = Path(__file__).resolve().parents[2]
ARCHIVE = ROOT / "data" / "input" / "1406.2661v1_authorheads.tar.gz"
FLAT_1406 = ROOT / "data" / "output" / "1406.2661v1" / "01_sources" / "main_flat.tex"
XML_1406 = ROOT / "data" / "output" / "1406.2661v1" / "1406.2661v1.xml"
STRUCT_1406 = ROOT / "data" / "output" / "1406.2661v1" / "04_structure" / "structure.json"
FIXTURE = Path(__file__).resolve().parent / "fixtures" / "author_headings" / "digest_reply.json"

TOPIC_ROW = {
    "name": "topic", "produces": "section", "nargs": 2, "default": "",
    "title_arg": True, "short_arg": True, "star_from_call": True,
    "source": r"\providecommand{\topic}[2][]{\section{#2}}",
    "location": "main_flat.tex preamble",
}
HEADING_ROW = {
    "name": "heading", "produces": "section", "nargs": 0, "title_arg": False,
    "title_after_call": True, "short_arg": True, "star_from_call": True,
    "source": r"\let\heading\section",
    "location": "main_flat.tex preamble",
}


def _xml(title: str, prose: str) -> etree._Element:
    return etree.fromstring(
        f"<article><body><sec><title>{title}</title><p>{prose}</p></sec></body></article>".encode()
    )


def _parse(path: Path):
    return etree.parse(str(path), etree.XMLParser(load_dtd=False, no_network=True, huge_tree=True)).getroot()


class ShortArgSpans(unittest.TestCase):
    def test_standard_starred_and_unstarred(self):
        body = r"\section[short]{Long}\section*[s2]{Starred}\section{NoShort}"
        rows = find_headings(body)
        spans = short_arg_spans(body, rows)
        self.assertEqual(len(spans), 2)
        self.assertEqual(body[spans[0][0]:spans[0][1]], "[short]")
        self.assertEqual(body[spans[1][0]:spans[1][1]], "[s2]")
        none = [r for r in rows if r["title"] == "NoShort"][0]
        self.assertIsNone(none.get("short_title"))
        self.assertEqual(short_arg_spans(body, [none]), [])

    def test_author_and_bare_alias(self):
        body = r"\topic[nets]{Adversarial nets}\heading[s]{T}"
        digest = {"heading_commands": [TOPIC_ROW, HEADING_ROW]}
        dummy = r"\begin{document}" + body + r"\end{document}"
        rows = find_headings(body, digest, flat=dummy)
        spans = short_arg_spans(body, rows)
        texts = [body[a:b] for a, b in spans]
        self.assertIn("[nets]", texts)
        self.assertIn("[s]", texts)


class Chk02ShortTitles(unittest.TestCase):
    def test_section_short_zero_deletions(self):
        src = r"\section[nets]{Adversarial nets} Hello there"
        d, _ = _body_main_order_deletions(src, _xml("Adversarial nets", "Hello there"))
        self.assertEqual(d, 0)

    def test_topic_short_zero_deletions(self):
        src = r"\topic[nets]{Adversarial nets} Hello there"
        d, _ = _body_main_order_deletions(
            src, _xml("Adversarial nets", "Hello there"),
            heading_commands=[TOPIC_ROW],
        )
        self.assertEqual(d, 0)

    def test_topic_unused_optional_zero_deletions(self):
        """\\topic[2][]{\\section{#2}}: #1 is absent from the body, so [nets] is excused."""
        src = r"\topic[nets]{Adversarial nets} Hello there"
        row = dict(TOPIC_ROW)
        row["short_arg"] = False
        row["body"] = r"\section{#2}"
        d, _ = _body_main_order_deletions(
            src, _xml("Adversarial nets", "Hello there"),
            heading_commands=[row],
        )
        self.assertEqual(d, 0)

    def test_optional_printed_via_hash1_not_excused(self):
        """When the verified body prints #1, [zebra] still counts in CHK-02."""
        src = r"\topic[zebra]{Adversarial nets} Hello there"
        row = dict(TOPIC_ROW)
        row["short_arg"] = False
        row["body"] = r"\section{#1}"
        d, _ = _body_main_order_deletions(
            src, _xml("Adversarial nets", "Hello there"),
            heading_commands=[row],
        )
        self.assertEqual(d, 1)

    def test_bare_alias_short_zero_deletions(self):
        src = r"\heading[s]{T} Hello there"
        d, _ = _body_main_order_deletions(
            src, _xml("T", "Hello there"),
            heading_commands=[HEADING_ROW],
        )
        self.assertEqual(d, 0)

    def test_no_short_same_as_plain(self):
        src = r"\section{Adversarial nets} Hello there"
        d, _ = _body_main_order_deletions(src, _xml("Adversarial nets", "Hello there"))
        self.assertEqual(d, 0)

    def test_really_missing_word_still_counted(self):
        src = r"\section[nets]{Adversarial nets} Hello zebra there"
        d, _ = _body_main_order_deletions(src, _xml("Adversarial nets", "Hello there"))
        self.assertEqual(d, 1)


class WordsExcuse(unittest.TestCase):
    def test_zebra_summary_excused(self):
        body = r"\section[Zebra summary]{Adversarial nets} Hello world"
        rows = find_headings(body)
        excuses = short_title_excuses(rows)
        self.assertTrue(excuses)
        self.assertEqual(excuses[0]["stage"], "headings")
        self.assertIn("optional short title of \\section", excuses[0]["reason"])
        source = words(tex_text(body))
        got = words("Adversarial nets Hello world")
        excused = Counter()
        for item in excuses:
            excused += words(item["text"])
        self.assertFalse(source - got - excused)
        got_miss = words("Adversarial nets Hello")
        self.assertTrue(source - got_miss - excused)


class RealData(unittest.TestCase):
    def test_1406_injected_section_short(self):
        if not FLAT_1406.exists():
            self.skipTest("1406.2661v1 output missing")
        flat = FLAT_1406.read_text(encoding="utf-8")
        injected = flat.replace(r"\section{Adversarial nets}", r"\section[nets]{Adversarial nets}", 1)
        self.assertIn(r"\section[nets]{Adversarial nets}", injected)
        root = _parse(XML_1406)
        struct = json.loads(STRUCT_1406.read_text(encoding="utf-8"))
        d, _ = _body_main_order_deletions(
            injected, root, structure=struct, heading_commands=[],
        )
        self.assertEqual(d, 0)

    def test_authorheads_flat_with_fixture(self):
        if not ARCHIVE.exists():
            self.skipTest("test archive absent")
        if not XML_1406.exists() or not STRUCT_1406.exists():
            self.skipTest("1406.2661v1 output missing")
        import shutil
        import tempfile
        import sources
        tmp = Path(tempfile.mkdtemp(prefix="short_titles_flat_"))
        try:
            with tarfile.open(ARCHIVE) as tar:
                tar.extractall(tmp)
            names = [p.name for p in tmp.iterdir()]
            main = sources.find_main(tmp, names)
            log: list[str] = []
            flat = sources.flatten(main, tmp, {main.resolve()}, log)
            flat, _bbl = sources.inline_bbl(flat, main, log)
            flat = sources.resolve_toggles(flat)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
        # Fidelity-promise probes (theorem counters, minipage figure) are extra vs 1406 XML.
        # This test is heading-command word identity with the original paper.
        flat = re.sub(
            r"\\numberwithin\{probelemma\}\{section\}\s*"
            r"\\setcounter\{probelemma\}\{4\}\s*"
            r"\\begin\{probelemma\}.*?\\end\{probelemma\}\s*"
            r"\\begin\{probetheorem\}.*?\\end\{probetheorem\}\s*"
            r"See Lemma~\\ref\{lem:probe-counter\} and Theorem~\\ref\{thm:probe-counter\}\.\s*",
            "",
            flat,
            flags=re.S,
        )
        flat = re.sub(
            r"\\begin\{figure\}\[h\].*?\\label\{fig:probe-minipage\}.*?\\end\{figure\}",
            "",
            flat,
            flags=re.S,
        )
        flat = re.sub(r"\\newtheorem\{probelemma\}\{ProbeLemma\}\s*", "", flat)
        flat = re.sub(r"\\newtheorem\{probetheorem\}\[probelemma\]\{ProbeTheorem\}\s*", "", flat)
        flat = re.sub(
            r"\\newcommand\{\\skipeq\}\{\\addtocounter\{equation\}\{1\}\}\s*"
            r"\\setcounter\{equation\}\{99\}\s*"
            r"\\skipeq\s*"
            r"\\begin\{equation\}\\tag\{ProbeA\}.*?\\end\{equation\}\s*"
            r"\\footnote\[9\]\{Probe explicit footnote mark\.\}\s*"
            r"\\begin\{verbatim\}.*?\\end\{verbatim\}\s*",
            "",
            flat,
            flags=re.S,
        )
        fixture = json.loads(FIXTURE.read_text(encoding="utf-8"))
        root = _parse(XML_1406)
        struct = json.loads(STRUCT_1406.read_text(encoding="utf-8"))
        d, _ = _body_main_order_deletions(
            flat, root, structure=struct, heading_commands=fixture["heading_commands"],
        )
        self.assertEqual(d, 0)


class ShortArgVerifier(unittest.TestCase):
    def test_zzshort_in_title_is_problem(self):
        mac = MacroDef(
            name="badtopic", kind="newcommand", nargs=2, default="",
            body=r"\section{#1}", source=r"\newcommand{\badtopic}[2][]{\section{#1}}",
        )
        h = HeadingCommand(
            name="badtopic", produces="section", nargs=2, default="",
            title_arg=True, short_arg=True,
            source=r"\newcommand{\badtopic}[2][]{\section{#1}}",
        )
        p = consistency_problems([mac], [h])
        self.assertTrue(any("ZZSHORT" in x for x in p), p)

    def test_topic_dropped_optional_passes(self):
        mac = MacroDef(
            name="topic", kind="providecommand", nargs=2, default="",
            body=r"\section{#2}", source=r"\providecommand{\topic}[2][]{\section{#2}}",
        )
        h = HeadingCommand(
            name="topic", produces="section", nargs=2, default="",
            title_arg=True, short_arg=True,
            source=r"\providecommand{\topic}[2][]{\section{#2}}",
        )
        p = consistency_problems([mac], [h])
        self.assertFalse(any("ZZSHORT" in x for x in p), p)

    def test_let_heading_inherits_short_slot(self):
        mac = MacroDef(
            name="heading", kind="let", nargs=0, let_target="section",
            body="", source=r"\let\heading\section",
        )
        h = HeadingCommand(
            name="heading", produces="section", nargs=0, title_arg=False,
            title_after_call=True, short_arg=True, source=r"\let\heading\section",
        )
        p = consistency_problems([mac], [h])
        self.assertFalse(any("ZZSHORT" in x for x in p), p)


if __name__ == "__main__":
    unittest.main()
