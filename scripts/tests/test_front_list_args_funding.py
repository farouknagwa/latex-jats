r"""Two verifier rounds the paid `_envs` run spent on the front stage (REVIEW_2026-12-14.md g6: 4 calls, $0.34 of them at
thinking `high`, for a reply that was fine in the first one).

1. `\listof{suppfigure}{List of Supplementary Figures}`: the arguments of a generated-list call are the float's name and the
   list's title; the command prints the list. The check still asked the model to account for `suppfigure` (and then refused
   its `unused` entries as "not an allowed excuse class"). Now they are allowed in `unused` (any reason, one entry or
   several) and never required, the same reading `inventory` has had since f6.
2. A funding statement written in two places of the source (the thanks paragraph and a funding note) is one statement made of
   whole sentences each printed in the source: accepted. A sentence the source does not print, and LaTeX where the plain text
   is printed, are still refused."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import front  # noqa: E402
from front import FrontReply, make_check  # noqa: E402
from src import layout  # noqa: E402

REGION = (r"\title{Generative Adversarial Nets}" "\n" r"\author{Ian Goodfellow}" "\n"
          r"\affiliation{Universit\'e de Montr\'eal, Montreal, Canada}" "\n"
          r"\maketitle" "\n"
          r"\listoffigures" "\n" r"\listof{suppfigure}{List of Supplementary Figures}" "\n"
          r"\begin{abstract}Two models play a game.\end{abstract}" "\n")
ACK = ("We thank CIFAR for funding, and Calcul Qu\\'ebec for computing. Ian Goodfellow is supported by a Google Fellowship.\n"
       "Finally, we thank the brewers for stimulating our creativity.\n"
       "\\begin{fundingnote}This probe work was funded by a grant that does not exist.\\end{fundingnote}\n")


def reply(**extra) -> FrontReply:
    base = {"title_latex": "Generative Adversarial Nets",
            "authors": [{"given_names": "Ian", "surname": "Goodfellow", "aff_ids": ["aff1"]}],
            "affiliations": [{"id": "aff1", "text": "Université de Montréal, Montreal, Canada"}],
            "abstract_latex": "Two models play a game."}
    base.update(extra)
    return FrontReply(**base)


def hard(problems):
    return [p for p in problems if not p.startswith("advice:")]


class GeneratedListArguments(unittest.TestCase):
    def setUp(self):
        layout.set_generated_list_commands(("listof",))
        self.addCleanup(layout.set_generated_list_commands, ())

    def check(self, r):
        return hard(make_check(REGION, REGION, ACK)(r))

    def test_the_arguments_are_not_required(self):
        self.assertEqual(self.check(reply()), [])

    def test_they_may_be_listed_as_unused_in_one_entry_or_two_with_any_reason(self):
        for unused in ([{"text": "suppfigure List of Supplementary Figures", "reason": "layout-arg"}],
                       [{"text": "suppfigure", "reason": "whatever"}, {"text": "List of Supplementary Figures", "reason": "list title"}],
                       [{"text": "List of Supplementary Figures", "reason": "list of supplementary figures heading"}]):
            self.assertEqual(self.check(reply(unused=unused)), [], unused)

    def test_a_word_that_is_not_an_argument_is_still_required_and_still_classified(self):
        region = REGION.replace(r"\maketitle", r"\maketitle Preprint")
        problems = hard(make_check(region, region, ACK)(reply()))
        self.assertTrue(any("in no field" in p and "preprint" in p for p in problems), problems)
        self.assertFalse(any("suppfigure" in p for p in problems), problems)
        entry = [{"text": "Preprint List of Supplementary Figures", "reason": "layout-arg"}]   # one word is not an argument
        problems = hard(make_check(region, region, ACK)(reply(unused=entry)))
        self.assertTrue(any("not an allowed excuse class" in p for p in problems), problems)

    def test_without_the_registered_command_the_words_are_required_as_before(self):
        layout.set_generated_list_commands(())
        problems = self.check(reply())
        self.assertTrue(any("in no field" in p and "suppfigure" in p for p in problems), problems)


class FundingInTwoPlaces(unittest.TestCase):
    def setUp(self):
        layout.set_generated_list_commands(("listof",))
        self.addCleanup(layout.set_generated_list_commands, ())

    def funding(self, statement):
        r = reply(funding={"statement": statement, "awards": [{"funder": "CIFAR"}]},
                  unused=[{"text": "List of Supplementary Figures", "reason": "heading"}])
        return [p for p in hard(make_check(REGION, REGION, ACK)(r)) if p.startswith("funding statement")]

    def test_one_passage_as_before(self):
        self.assertEqual(self.funding("We thank CIFAR for funding, and Calcul Québec for computing."), [])

    def test_sentences_from_two_places_of_the_source_are_one_statement(self):
        self.assertEqual(self.funding("We thank CIFAR for funding, and Calcul Québec for computing. Ian Goodfellow is supported by a Google "
                                      "Fellowship. This probe work was funded by a grant that does not exist."), [])

    def test_a_sentence_the_source_does_not_print_is_refused(self):
        problems = self.funding("We thank CIFAR for funding, and Calcul Québec for computing. This work was also funded by NASA.")
        self.assertEqual(len(problems), 1)
        self.assertIn("whole sentences each copied exactly", problems[0])

    def test_latex_where_the_plain_text_is_printed_is_refused(self):
        self.assertEqual(len(self.funding(r"We thank CIFAR for funding, and Calcul Qu\'ebec for computing.")), 1)

    def test_a_single_unprinted_statement_is_refused(self):
        self.assertEqual(len(self.funding("NASA paid for everything.")), 1)


if __name__ == "__main__":
    unittest.main()
