"""A paragraph holding only a footnote mark is merged into the next ordinary paragraph.

2106.09685v2: `\footnotetext{...}` right after the abstract has no \footnotemark, so the walker emitted
<p><xref ref-type="fn">1</xref></p>, and the PDF showed a lone "1" above "1 Introduction"."""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from body import attach_lone_footnote_marks as attach  # noqa: E402

MARK = '<xref ref-type="fn" rid="fn1">1</xref>'


class LoneFootnoteMarkTest(unittest.TestCase):
    def test_mark_moves_into_next_paragraph(self):
        out = attach(f"<p>{MARK}</p><sec><title>T</title><p>Text.</p></sec>")
        self.assertEqual(out, f"<sec><title>T</title><p>{MARK}Text.</p></sec>")

    def test_skips_paragraphs_inside_captions_notes_and_lists(self):
        x = (f"<p>{MARK}</p><sec><fig><caption><p>cap</p></caption></fig>"
             "<list><list-item><p>item</p></list-item></list><p>Real.</p></sec>")
        out = attach(x)
        self.assertNotIn(f"<p>{MARK}</p>", out)
        self.assertIn(f"<p>{MARK}Real.</p>", out)
        self.assertIn("<caption><p>cap</p></caption>", out)
        self.assertIn("<list-item><p>item</p></list-item>", out)

    def test_no_empty_paragraph_is_left_and_the_xref_is_kept(self):
        out = attach(f"<p>{MARK}</p><p>Next.</p>")
        self.assertEqual(out.count("<xref"), 1)
        self.assertNotIn("<p></p>", out)

    def test_two_marks_in_one_paragraph_both_move(self):
        two = MARK + '<xref ref-type="fn" rid="fn2">2</xref>'
        self.assertEqual(attach(f"<p>{two}</p><p>Next.</p>"), f"<p>{two}Next.</p>")

    def test_ordinary_paragraphs_are_untouched(self):
        x = f"<p>Words {MARK}</p><p>{MARK} more</p><p>Plain.</p>"
        self.assertEqual(attach(x), x)

    def test_no_following_paragraph_leaves_it(self):
        x = f"<p>{MARK}</p><sec><title>T</title></sec>"
        self.assertEqual(attach(x), x)


if __name__ == "__main__":
    unittest.main()
