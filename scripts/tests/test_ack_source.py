"""Regression (1406.2661, 1609.02907, 1710.10903): \\subsubsection*{Acknowledgments} was never
found (ACK_RE knew only \\section/\\subsection/\\paragraph), so the funding stated there
(Google Fellowship, SAP, Horizon 2020) never reached `front`. The acknowledgements are now
read from structure's role "ack" headings (any level), else any sectioning command titled
Acknowledg(e)ment(s)/Funding, an acknowledgements environment, or a run-in head."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from front import ack_source, ack_spans, trim_layout  # noqa: E402
from src.texutil import split_document  # noqa: E402

DOC = "\\documentclass{article}\n\\begin{document}\n%s\n\\end{document}\n"


def structure_for(flat, title_cmd):
    """A structure.json with the ack heading at `title_cmd` (offsets into the body)."""
    _, body, _ = split_document(flat)
    start = body.index(title_cmd)
    return {"headings": [{"id": "h1", "command": title_cmd[1:title_cmd.index("{")].rstrip("*"),
                          "start": start, "end": start + len(title_cmd), "role": "ack"}]}


class StructureHeadings(unittest.TestCase):
    def test_subsubsection_from_structure(self):
        head = "\\subsubsection*{Acknowledgments}"
        flat = DOC % ("\\section{Conclusion}\nDone.\n" + head + "\nWe thank CIFAR for funding. "
                      "I. G. is supported by the 2013 Google Fellowship.\n\\bibliography{refs}")
        ack = ack_source(flat, structure_for(flat, head))
        self.assertIn("Google Fellowship", ack)
        self.assertNotIn("bibliography", ack)
        self.assertNotIn("Conclusion", ack)

    def test_ends_at_same_or_higher_level_heading(self):
        head = "\\subsection{Acknowledgements}"
        flat = DOC % (head + "\nFunded by SAP.\n\\subsubsection{Details}\nstill ack\n"
                      "\\subsection{Next}\nnot ack\n\\section{Other}\nno")
        ack = ack_source(flat, structure_for(flat, head))
        self.assertIn("Funded by SAP.", ack)
        self.assertIn("still ack", ack)  # a lower-level heading stays inside
        self.assertNotIn("not ack", ack)

    def test_structure_without_ack_falls_back(self):
        flat = DOC % "\\section{Intro}\nx\n\\section*{Acknowledgements}\nGrant 7."
        self.assertEqual(ack_source(flat, {"headings": [{"role": "section", "command": "section",
                                                          "start": 0, "end": 5}]}), "Grant 7.")


class RegexFallback(unittest.TestCase):
    def check(self, head, text="Supported by grant 42.", after="\\section{Next}\nno"):
        flat = DOC % ("Body.\n" + head + "\n" + text + "\n" + after)
        self.assertEqual(ack_source(flat), text, head)

    def test_levels_and_spellings(self):
        for head in ("\\section{Acknowledgements}", "\\section*{Acknowledgments}",
                     "\\subsection*{Acknowledgement}", "\\subsubsection*{Acknowledgments}",
                     "\\paragraph{Acknowledgements.}", "\\paragraph*{Funding}",
                     "\\section*{Acknowlegements}",  # misspelled (1505.04597)
                     "\\section{Funding information}", "\\section*[Ack]{Acknowledgments}"):
            self.check(head)
        # a chapter-level block runs over sections, up to the next chapter
        self.check("\\chapter*{Acknowledgments}", after="\\chapter{Next}\nno")

    def test_paragraph_ends_at_next_paragraph(self):
        flat = DOC % ("\\paragraph{Funding.}\nJSPS KAKENHI 23K12507.\n\\paragraph{Data.}\nnot funding")
        self.assertEqual(ack_source(flat), "JSPS KAKENHI 23K12507.")

    def test_environment(self):
        for env in ("acknowledgments", "acknowledgements", "acks", "funding"):
            flat = DOC % (f"Body.\n\\begin{{{env}}}\nThanks to NSF.\n\\end{{{env}}}\nAfter.")
            self.assertEqual(ack_source(flat), "Thanks to NSF.", env)

    def test_bibliography_and_appendix_end(self):
        for end in ("\\bibliographystyle{plain}", "\\begin{thebibliography}{9}", "\\appendix",
                    "\\printbibliography"):
            self.check("\\section*{Acknowledgments}", after=end + "\nrest")

    def test_none(self):
        self.assertEqual(ack_source(DOC % "\\section{Intro}\nNo thanks here."), "")


class RunInHeads(unittest.TestCase):
    def test_run_in_forms(self):
        for head in ("\\emph{Acknowledgements:}", "{\\bf Acknowledgements.}", "\\textbf{Funding}",
                     "{\\bfseries Acknowledgments}"):
            flat = DOC % ("Body.\n\n" + head + " Supported by INdAM.\n\n"
                          "{\\bf Competing interests.} None.")
            self.assertEqual(ack_source(flat), "Supported by INdAM.", head)

    def test_acks_macro(self):
        flat = DOC % "Body.\n\n\\acks{We thank the Google Brain team.}\n\n\\section{Next}"
        self.assertEqual(ack_source(flat), "We thank the Google Brain team.")

    def test_run_in_only_without_heading(self):
        flat = DOC % ("\\section*{Acknowledgments}\nGrant 1.\n\n\\section{X}\n\\emph{Acknowledgements:} mention")
        self.assertEqual(ack_source(flat), "Grant 1.")


class Layout(unittest.TestCase):
    def test_trailing_and_leading_layout(self):
        self.assertEqual(trim_layout("Thanks.   \\renewcommand{\\thesection}{APPENDIX A"), "Thanks.")
        self.assertEqual(trim_layout("\\addcontentsline{toc}{section}{Acknowledgements}  Thanks. "
                                     "\\addcontentsline{toc}{section}{References} \\renewcommand{\\bibname}{References}"),
                         "Thanks.")
        self.assertEqual(trim_layout("{\\small Thanks to NSF. \\newpage"), "Thanks to NSF.")
        self.assertEqual(trim_layout("Thanks.\n\\vspace{2mm}\n\\clearpage"), "Thanks.")
        self.assertEqual(trim_layout("Thanks \\emph{all}."), "Thanks \\emph{all}.")

    def test_spans_merge(self):
        flat = DOC % "\\section*{Acknowledgments}\n\\begin{acknowledgments}\nA.\n\\end{acknowledgments}"
        _, spans = ack_spans(flat)
        self.assertEqual(len(spans), 1)


class CacheKey(unittest.TestCase):
    def test_front_records_and_compares_ack_words(self):
        src = (Path(__file__).resolve().parents[1] / "front.py").read_text(encoding="utf-8")
        self.assertIn('"ack_words": ack_words', src)
        # review 5.7 (3 Dec 2026): the acknowledgements are compared by content hash; the word count
        # only judges a reply recorded before the hash existed
        self.assertIn('"ack_sha256": hashlib.sha256((ack or "").encode("utf-8")).hexdigest()', src)
        self.assertIn('same_ack = cached["ack_sha256"] == hashlib.sha256(ack.encode("utf-8")).hexdigest()', src)


if __name__ == "__main__":
    unittest.main()
