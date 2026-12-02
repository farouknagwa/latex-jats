"""Grouped e-mail lists (2106.09685v2 front, 2026-11-19): the check, not the reply, was wrong.

`\\{edwardhu, yeshe\\}@microsoft.com` prints one address per name. The model gave each author
their own address and the literal check rejected all 8; the accepted retry dropped them.
printed_emails() expands the group, so the right reply passes and an invented address still fails.
"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import front  # noqa: E402
from src import integrity  # noqa: E402

# 2106.09685v2 (LoRA): the group runs over two \texttt lines
LORA = r"""\title{LoRA: Low-Rank Adaptation of Large Language Models}
\author{Edward Hu\thanks{Equal contribution.} \quad Yelong Shen\footnotemark[1] \quad Yuanzhi Li \\
  Microsoft Corporation \\
  \texttt{\{edwardhu, yeshe, phwallis, zeyuana,} \\
  \texttt{yuanzhil, swang, luw, wzchen\}@microsoft.com} \\
  \texttt{yuanzhil@andrew.cmu.edu} \\
  (Version 2)}
"""
# 1512.03385v1 (ResNet): ~ between the names
RESNET = r"""\author{Kaiming He \qquad Xiangyu Zhang \qquad Shaoqing Ren \qquad Jian Sun\\
Microsoft Research\\
{\tt\small \{kahe,~v-xiangz,~v-shren,~jiansun\}@microsoft.com}}"""
# 1810.04805v2 (BERT): {\tt ...} grouping
BERT = r"""\author{Jacob Devlin \quad Ming-Wei Chang \quad Kenton Lee \quad Kristina Toutanova \\
Google AI Language\\
{\tt \{jacobdevlin,mingweichang,kentonl,kristout\}@google.com}}"""


class PrintedEmails(unittest.TestCase):
    def test_lora_group_over_two_lines(self):
        self.assertEqual(front.printed_emails(LORA), {
            "edwardhu@microsoft.com", "yeshe@microsoft.com", "phwallis@microsoft.com", "zeyuana@microsoft.com",
            "yuanzhil@microsoft.com", "swang@microsoft.com", "luw@microsoft.com", "wzchen@microsoft.com",
            "yuanzhil@andrew.cmu.edu"})

    def test_resnet_tildes(self):
        self.assertEqual(front.printed_emails(RESNET), {
            "kahe@microsoft.com", "v-xiangz@microsoft.com", "v-shren@microsoft.com", "jiansun@microsoft.com"})

    def test_bert_tt_group(self):
        self.assertEqual(front.printed_emails(BERT), {
            "jacobdevlin@google.com", "mingweichang@google.com", "kentonl@google.com", "kristout@google.com"})

    def test_escaped_underscore_and_textbrace_and_math_braces(self):
        self.assertEqual(front.printed_emails(r"\email{zhengni\_hu@sjtu.edu.cn}"), {"zhengni_hu@sjtu.edu.cn"})
        self.assertEqual(front.printed_emails(r"\textbraceleft{}ann, bob\textbraceright{}@x.org"),
                         {"ann@x.org", "bob@x.org"})
        self.assertEqual(front.printed_emails(r"$\{$ann, bob$\}$@x.org"), {"ann@x.org", "bob@x.org"})

    def test_bare_braces_only_group_and_comments_print_nothing(self):
        # {ann, bob}@x.org without \{ prints "ann, bob@x.org": only bob's address
        self.assertEqual(front.printed_emails(r"{ann, bob}@x.org"), {"bob@x.org"})
        self.assertEqual(front.printed_emails("% \\{ann, bob\\}@x.org\n"), set())


def lora_reply(emails):
    names = [("Edward", "Hu"), ("Yelong", "Shen"), ("Yuanzhi", "Li")]
    return front.FrontReply.model_validate({
        "title_latex": "LoRA: Low-Rank Adaptation of Large Language Models",
        "authors": [{"given_names": g, "surname": s, "emails": e, "aff_ids": ["aff1"]}
                    for (g, s), e in zip(names, emails)],
        "affiliations": [{"id": "aff1", "text": "Microsoft Corporation", "institution": "Microsoft Corporation"}],
    })


def email_problems(problems):
    return [p for p in problems if p.startswith("e-mail ")]


class FrontCheck(unittest.TestCase):
    def setUp(self):
        self.check = front.make_check(LORA, LORA)

    def test_each_author_gets_the_address_from_the_group(self):
        reply = lora_reply([["edwardhu@microsoft.com"], ["yeshe@microsoft.com"],
                            ["yuanzhil@microsoft.com", "yuanzhil@andrew.cmu.edu"]])
        self.assertEqual(email_problems(self.check(reply)), [])

    def test_a_name_not_in_the_group_is_still_rejected(self):
        reply = lora_reply([["ehu@microsoft.com"], [], []])
        self.assertEqual(email_problems(self.check(reply)), ["e-mail 'ehu@microsoft.com' is not in the source"])

    def test_a_wrong_domain_is_still_rejected(self):
        reply = lora_reply([["edwardhu@google.com"], [], []])
        self.assertEqual(email_problems(self.check(reply)), ["e-mail 'edwardhu@google.com' is not in the source"])


class ChkWords(unittest.TestCase):
    """CHK-01 reads the group the same way: the XML's 8 <email> values are printed words, not extras."""

    def test_each_grouped_address_counts_its_words(self):
        bag = integrity.s2_url_href_email_words(LORA)
        self.assertEqual(bag["edwardhu"], 1)
        self.assertEqual(bag["yuanzhil"], 2)          # the group and the cmu line
        self.assertGreaterEqual(bag["microsoft"], 8)  # one per grouped address

    def test_no_group_adds_nothing_new(self):
        self.assertEqual(integrity.s2_url_href_email_words(r"{ann, bob}@x.org")["ann"], 0)


if __name__ == "__main__":
    unittest.main()
