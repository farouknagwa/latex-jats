r"""A title written through a macro reaches the front model as the macro prints it (REVIEW_2026-12-14 item e2, owner
decision 2026-12-24).

`\title{\mytitle}` with `\newcommand{\mytitle}{A \emph{Real} Title with $\alpha$}`: the request used to carry the title
as written (`\mytitle`), so the model could not read the title the macro prints. `front_source` now expands the
argument of \title / \subtitle through the typeset view (src/typeset.py), the reply check accepts a title copied from
the expanded text AND one copied from the written text (a reply built before), `preamble_title_math` counts the formula
the macro prints, and a logged request built with the title as written is still matched by the composed adapt, so a
stored reply is reused at $0. A title without a macro reads byte for byte as before. All offline, no model."""
import hashlib
import json
import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import front  # noqa: E402
import inventory  # noqa: E402
from src import facts, llm, typeset  # noqa: E402
from src.common import stage_dir  # noqa: E402
from test_handover_fixes import TempPaper  # noqa: E402

MACRO_TITLE = "A \\emph{Real} Title with $\\alpha$"
BODY = ("\\maketitle\n\\begin{abstract}We study a thing.\\end{abstract}\n"
        "\\section{Introduction}\nSome words.\n\\end{document}\n")


def paper(defs: str = "\\newcommand{\\mytitle}{" + MACRO_TITLE + "}\n", title: str = "\\title{\\mytitle}\n") -> str:
    return ("\\documentclass{article}\n" + defs + title + "\\author{Ada Example}\n\\begin{document}\n" + BODY)


def structure_of(flat: str) -> dict:
    body = flat.split("\\begin{document}\n", 1)[1]
    return {"headings": [{"id": "h1", "start": body.index("\\section")}], "first_body_heading": "h1"}


def reply(title: str, **over) -> front.FrontReply:
    base = {"title_latex": title, "authors": [{"given_names": "Ada", "surname": "Example"}],
            "abstract_latex": "We study a thing."}
    base.update(over)
    return front.FrontReply.model_validate(base)


def problems(check, r) -> list[str]:
    return [p for p in check(r) if not p.startswith("advice:")]


class Request(unittest.TestCase):
    def setUp(self):
        facts.clear()
        typeset.register_digest(None)

    def test_the_request_carries_the_expanded_title(self):
        flat = paper()
        src = front.front_source(flat, structure_of(flat))
        self.assertIn("\\title{" + MACRO_TITLE + "}", src["preamble_commands"])
        self.assertNotIn("\\mytitle", front.front_payload("1.1", src, ""))
        written = front.front_source(flat, structure_of(flat), expand_title=False)
        self.assertEqual(written["preamble_commands"][0], "\\title{\\mytitle}")
        self.assertEqual(written["region"], src["region"])

    def test_thanks_next_to_the_macro_and_a_short_title_and_subtitle(self):
        flat = paper("\\newcommand{\\papertitle}{Real title}\\newcommand{\\sub}{Real \\emph{sub}}\n",
                     "\\title[Short]{\\papertitle\\thanks{Funded.}}\\subtitle{\\sub}\n")
        cmds = front.front_source(flat, structure_of(flat))["preamble_commands"]
        self.assertEqual(cmds[0], "\\title[Short]{Real title\\thanks{Funded.}}")
        self.assertEqual(cmds[1], "\\subtitle{Real \\emph{sub}}")

    def test_authors_written_through_a_macro_are_expanded_too(self):
        """(was: authors stay as written; the owner decided on 2026-12-24 to expand them too, see AuthorMacro below)"""
        flat = paper("\\newcommand{\\mytitle}{T}\\newcommand{\\auth}{Ada Example}\n", "\\title{\\mytitle}\\author{\\auth}\n")
        cmds = front.front_source(flat, structure_of(flat))["preamble_commands"]
        self.assertEqual(cmds, ["\\title{T}", "\\author{Ada Example}", "\\author{Ada Example}"])

    def test_identity_without_a_macro_in_the_title(self):
        for flat in (paper("", "\\title{A \\emph{plain} title}\n"),
                     paper("\\newcommand{\\sh}[1]{\\textbf{#1}}\n", "\\title{A \\sh{plain} title}\n"),
                     paper("\\newcommand{\\mytitle}{T}\n", "\\title{Written\\footnote{Own.}}\n")):
            st = structure_of(flat)
            self.assertEqual(front.front_source(flat, st), front.front_source(flat, st, expand_title=False))
            self.assertNotIn("title_args", front.front_source(flat, st))


class Check(unittest.TestCase):
    def setUp(self):
        facts.clear()
        typeset.register_digest(None)
        flat = paper()
        st = structure_of(flat)
        src, written = front.front_source(flat, st), front.front_source(flat, st, expand_title=False)
        self.src_latex = "\n".join(src["preamble_commands"]) + "\n" + src["region"]
        self.written = "\n".join(written["preamble_commands"]) + "\n" + written["region"]
        self.args = src["title_args"]

    def test_a_reply_built_from_the_expanded_title_passes(self):
        check = front.make_check(self.src_latex, self.src_latex, written_latex=self.written, title_args=self.args)
        self.assertEqual(problems(check, reply(MACRO_TITLE)), [])

    def test_a_reply_built_from_the_written_title_is_handled_as_before(self):
        """Accepted, as before; the kept title is the passage the request shows (the macro's printed words)."""
        check = front.make_check(self.src_latex, self.src_latex, written_latex=self.written, title_args=self.args)
        r = reply("\\mytitle")
        self.assertEqual(problems(check, r), [])
        self.assertEqual(r.title_latex, MACRO_TITLE)
        before = front.make_check(self.written, self.written)          # the check of the code before this item
        self.assertEqual(problems(before, reply("\\mytitle")), [])
        # without the repair the written title leaves the printed words unaccounted for: the written text alone is not enough
        no_fix = front.make_check(self.src_latex, self.src_latex, written_latex=self.written)
        self.assertTrue(any("no field" in p for p in problems(no_fix, reply("\\mytitle"))))

    def test_the_expanded_title_needs_the_expanded_source(self):
        """Without it (the old check) the expanded title is not a passage of the source: the item is what lets it in."""
        before = front.make_check(self.written, self.written)
        self.assertTrue(any("title_latex" in p for p in problems(before, reply(MACRO_TITLE))))

    def test_another_title_is_still_rejected(self):
        check = front.make_check(self.src_latex, self.src_latex, written_latex=self.written, title_args=self.args)
        self.assertTrue(any("title_latex" in p for p in problems(check, reply("A Different Title"))))


class Stage(TempPaper):
    """front.main() with a stub in place of the model: the request it builds, the check, the stored record."""

    def setUp(self):
        super().setUp()
        facts.clear()
        typeset.register_digest(None)

    def run_main(self, flat: str, title: str, stored: dict | None = None):
        (stage_dir(self.pid, "sources") / "main_flat.tex").write_text(flat, encoding="utf-8")
        (stage_dir(self.pid, "structure") / "structure.json").write_text(json.dumps(structure_of(flat)), encoding="utf-8")
        if stored is not None:
            (stage_dir(self.pid, "front") / "front.json").write_text(json.dumps(stored), encoding="utf-8")
        seen = {}

        def stub(paper_id, **kw):
            seen.update(kw)
            r = reply(title)
            self.assertEqual([p for p in kw["check"](r) if not p.startswith("advice:")], [])
            return r

        with mock.patch.object(sys, "argv", ["front.py", self.pid]), mock.patch.object(llm, "ask", stub):
            self.assertEqual(front.main(), 0)
        return seen, json.loads((stage_dir(self.pid, "front", create=False) / "front.json").read_text(encoding="utf-8"))

    def test_expanded_title_in_the_request_and_the_reply_is_accepted(self):
        seen, record = self.run_main(paper(), MACRO_TITLE)
        self.assertIn("\\title{" + MACRO_TITLE + "}", seen["payload"])
        self.assertNotIn("\\mytitle", seen["payload"])
        self.assertEqual(record["title_latex"], MACRO_TITLE)

    def test_a_reply_built_from_the_unexpanded_title_is_handled_as_before(self):
        seen, record = self.run_main(paper(), "\\mytitle")
        self.assertEqual(record["title_latex"], MACRO_TITLE)

    def test_a_stored_reply_read_with_the_written_title_is_current(self):
        """No new request for a paper whose stored front.json was read before (its source sha is the written one)."""
        flat = paper()
        st = structure_of(flat)
        w = front.front_source(flat, st, expand_title=False)
        old = "\n".join(w["preamble_commands"]) + "\n" + w["region"]
        stored = {**reply("\\mytitle").model_dump(), "region_end": w["region_end"], "source_words": 1,
                  "source_sha256": hashlib.sha256(old.encode()).hexdigest(), "ack_words": 0, "title_notes": []}
        with mock.patch.object(sys, "argv", ["front.py", self.pid]), \
                mock.patch.object(llm, "ask", side_effect=AssertionError("must not ask")):
            (stage_dir(self.pid, "sources") / "main_flat.tex").write_text(flat, encoding="utf-8")
            (stage_dir(self.pid, "structure") / "structure.json").write_text(json.dumps(st), encoding="utf-8")
            (stage_dir(self.pid, "front") / "front.json").write_text(json.dumps(stored), encoding="utf-8")
            self.assertEqual(front.main(), 0)
        kept = json.loads((stage_dir(self.pid, "front", create=False) / "front.json").read_text(encoding="utf-8"))
        self.assertEqual(kept["source_sha256"], stored["source_sha256"])
        self.assertEqual(kept["title_latex"], "\\mytitle")

    def test_a_logged_request_with_the_written_title_is_matched_by_the_adapt(self):
        flat = paper()
        st = structure_of(flat)
        today = front.front_payload("1.1", front.front_source(flat, st), "")
        old = front.front_payload("1.1", front.front_source(flat, st, expand_title=False), "")
        self.assertNotEqual(today, old)
        adapt = front.make_composed_front_adapt("1.1", flat, st, "", today, [])
        logged = json.dumps(reply("\\mytitle").model_dump())
        self.assertEqual(json.loads(adapt(old, today, logged))["title_latex"], "\\mytitle")
        self.assertIsNone(adapt("something else", today, logged))

    def test_the_request_of_a_paper_without_a_title_macro_is_unchanged(self):
        flat = paper("", "\\title{A \\emph{plain} title}\n")
        st = structure_of(flat)
        self.assertEqual(front.front_payload("1.1", front.front_source(flat, st), ""),
                         front.front_payload("1.1", front.front_source(flat, st, expand_title=False), ""))


class InventoryMath(TempPaper):
    def setUp(self):
        super().setUp()
        facts.clear()
        typeset.register_digest(None)

    def count(self, flat: str) -> int:
        (stage_dir(self.pid, "sources") / "main_flat.tex").write_text(flat, encoding="utf-8")
        return inventory.build(self.pid)["preamble_title_math"]

    def test_the_formula_a_title_macro_prints_is_counted(self):
        self.assertEqual(self.count(paper()), 1)

    def test_a_written_title_formula_and_no_macro_count_as_before(self):
        self.assertEqual(self.count(paper("", "\\title{About $\\beta$ and $\\gamma$}\\subtitle{With $\\delta$}\n")), 3)
        self.assertEqual(self.count(paper("", "\\title{No formula}\n")), 0)
        # a macro definition's own formula is not a title formula when the title does not call it
        self.assertEqual(self.count(paper("\\newcommand{\\mytitle}{$\\alpha$}\n", "\\title{Plain}\n")), 0)


if __name__ == "__main__":
    unittest.main()


class AuthorMacro(unittest.TestCase):
    """Owner decision 2026-12-24: an `\\author` written through a macro the paper defines is sent as the macro prints it."""

    def setUp(self):
        facts.clear()
        typeset.register_digest(None)

    def flat(self, author: str, defs: str = "\\newcommand{\\auth}{Ada Example\\thanks{Funded by X.}}\n") -> str:
        return ("\\documentclass{article}\n" + defs + "\\title{A title}\n" + author + "\n\\begin{document}\n" + BODY)

    def commands(self, flat, **kw):
        return front.front_source(flat, structure_of(flat), **kw)["preamble_commands"]

    def test_an_author_macro_is_expanded(self):
        flat = self.flat("\\author{\\auth}")
        self.assertIn("\\author{Ada Example\\thanks{Funded by X.}}", self.commands(flat))
        self.assertIn("\\author{\\auth}", self.commands(flat, expand_title=False))
        self.assertNotIn("title_args", front.front_source(flat, structure_of(flat)))   # not a title

    def test_a_plain_author_is_sent_as_written(self):
        flat = self.flat("\\author{Ada Example\\thanks{Funded by X.} \\and Bo Other\\\\Some Institute}")
        self.assertEqual(self.commands(flat), self.commands(flat, expand_title=False))

    def test_an_author_calling_only_kernel_commands_is_not_touched(self):
        flat = self.flat("\\author{Ada \\textsc{Example}}", defs="\\newcommand{\\unused}{x}\n")
        self.assertEqual(self.commands(flat), self.commands(flat, expand_title=False))


class DigestSetsTheMacroAside(unittest.TestCase):
    """Found on the first paid `_simtitle` run: the digest sets `\\papertitle` aside as "name does not occur in the document
    body" (only the preamble's \\title uses it), so the shared table did not hold it and the model got `\\title{\\papertitle}` as
    written; the title came back as `\\papertitle` and normalize stopped. A macro defined with a front command inside it
    (`\\thanks` in `\\leadauthors`) was also sent as a front command of its own."""

    def setUp(self):
        facts.clear()
        typeset.register_digest({"not_expanded": [{"name": "papertitle", "reason": "name does not occur in the document body"},
                                                  {"name": "leadauthors", "reason": "name does not occur in the document body"}]})

    def tearDown(self):
        typeset.register_digest(None)

    DEFS = ("\\newcommand{\\papertitle}{Generative \\emph{Adversarial} Nets}\n"
            "\\newcommand{\\leadauthors}{Ian Goodfellow\\thanks{Visiting.}}\n")

    def flat(self):
        return ("\\documentclass{article}\n" + self.DEFS + "\\title{\\papertitle}\n\\author{\\leadauthors, Bo Other}\n"
                "\\begin{document}\n" + BODY)

    def test_unused_in_body_macros_are_still_expanded_in_the_front_matter(self):
        flat = self.flat()
        cmds = front.front_source(flat, structure_of(flat))["preamble_commands"]
        self.assertIn("\\title{Generative \\emph{Adversarial} Nets}", cmds)
        self.assertIn("\\author{Ian Goodfellow\\thanks{Visiting.}, Bo Other}", cmds)

    def test_a_front_command_inside_a_definition_is_not_sent_alone(self):
        flat = self.flat()
        cmds = front.front_source(flat, structure_of(flat))["preamble_commands"]
        self.assertNotIn("\\thanks{Visiting.}", cmds)
        self.assertEqual(len(cmds), 2)

    def test_the_body_table_is_unchanged(self):
        """normalize and the readers keep the digest's rule: the macro is not in paper_table."""
        self.assertNotIn("papertitle", typeset.paper_table(self.flat())[0])
        self.assertIn("papertitle", typeset.front_table(self.flat())[0])

    def test_title_block_readers_see_the_macro_too(self):
        """fidelity front_order and the inventory's title formulas read the title block with front_table (found on `_simtitle`)."""
        from lxml import etree
        from src import integrity
        flat = ("\\documentclass{article}\n\\newcommand{\\papertitle}{Real $\\alpha$ Title}\n\\title{\\papertitle}\n"
                "\\begin{document}\n" + BODY)
        self.assertIn("Real $\\alpha$ Title", typeset.printed_title_block(flat))
        root = etree.fromstring("<article><front><article-meta><title-group><article-title>Real "
                                "<inline-formula><tex-math>\\alpha</tex-math></inline-formula> Title</article-title></title-group>"
                                "</article-meta></front></article>")
        res = integrity.check_front_order(root, {"title_latex": "Real $\\alpha$ Title"}, flat)
        self.assertTrue(res["ok"], res["detail"])
