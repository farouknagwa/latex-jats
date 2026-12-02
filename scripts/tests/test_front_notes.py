"""Front-matter word accounting: \\hyperref labels and a \\thanks printed twice."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from front import FrontReply, make_check  # noqa: E402
from src.texutil import tex_words  # noqa: E402

NOTE_TEX = r"\thanks{Johns Hopkins University, OpenAI\newline\newline Author contributions \hyperref[sec:contributions]{listed at end of paper}.}"


class FrontNotes(unittest.TestCase):
    def test_hyperref_label_is_not_words(self):
        w = tex_words(r"see \hyperref[sec:contributions]{the list}")
        self.assertNotIn("sec", w)
        self.assertNotIn("contributions", w)

    def test_note_printed_twice_counts_twice(self):
        src = r"\title{A Study}" "\n" r"\author{Jared Kaplan" + NOTE_TEX + "}\n" + NOTE_TEX + "\n"
        reply = FrontReply(title_latex="A Study", authors=[{
            "given_names": "Jared", "surname": "Kaplan",
            "notes": ["Johns Hopkins University, OpenAI Author contributions listed at end of paper."]}])
        problems = make_check(src, src)(reply)
        self.assertFalse([p for p in problems if "in no field" in p], problems)


if __name__ == "__main__":
    unittest.main()


class UrlInNote(unittest.TestCase):
    def test_email_in_url_allowed(self):
        import front
        src = r"G.~Efstathiou\thanks{Corresponding author: G.~Efstathiou, \url{gpe@ast.cam.ac.uk}}"
        from src.texutil import tex_text
        check = front.make_check(tex_text(src), src)
        sub = [c.cell_contents for c in check.__closure__ if callable(c.cell_contents) and c.cell_contents.__name__ == "subset"]
        self.assertEqual(sub[0]("author note", "Corresponding author: G. Efstathiou, gpe@ast.cam.ac.uk"), [])
