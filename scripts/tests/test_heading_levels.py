import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import structure  # noqa: E402
from src import pdf_outline  # noqa: E402


def H(i, level, label="", role="section", title="T"):
    return {"id": i, "role": role, "level": level, "label": label, "title_latex": title, "printed_label": label}


class RepairLevels(unittest.TestCase):
    def test_skipped_level_closed_with_its_subtree(self):
        hs = [H("a", 1), H("b", 2), H("c", 4), H("d", 4), H("e", 5), H("x", 6, role="drop"), H("f", 2)]
        moved = structure.repair_levels(hs)
        self.assertEqual([h["level"] for h in hs], [1, 2, 3, 3, 4, 6, 2])
        self.assertEqual(len(moved), 3)

    def test_good_levels_untouched(self):
        hs = [H("a", 1), H("b", 2), H("c", 3), H("d", 1)]
        self.assertEqual(structure.repair_levels(hs), [])

    def test_check_repairs_instead_of_rejecting(self):
        heads = [{"id": "h01", "title": "Intro", "starred": False, "command": "section"},
                 {"id": "h02", "title": "Detail", "starred": False, "command": "paragraph"}]
        reply = structure.StructureReply(headings=[
            structure.HeadingDecision(id="h01", role="section", level=1, printed_label="1", label="1", title_latex="Intro"),
            structure.HeadingDecision(id="h02", role="section", level=3, printed_label="", label="", title_latex="Detail")],
            first_body_heading="h01")
        self.assertEqual(structure.make_check(heads)(reply), [])
        self.assertEqual(reply.headings[1].level, 2)


class LabelDepth(unittest.TestCase):
    def test_appendix_at_other_depth_rejected(self):
        hs = [H("a", 1, "1"), H("b", 2, "1.1"), H("c", 1, "A", "appendix"), H("d", 3, "A.1", "appendix")]
        hs[3]["level"] = 3
        probs = structure.level_depth_problems(hs)
        self.assertEqual(len(probs), 1)
        self.assertIn("d 'A.1' at level 3", probs[0])

    def test_consistent_offset_and_restarting_labels_pass(self):
        # chapters I, II with "§ 1" restarting under each, then "1.1" one level down: offset 1 throughout
        hs = [H("a", 1, "I"), H("b", 2, "§ 1"), H("c", 3, "1.1"), H("d", 1, "II"), H("e", 2, "§ 2"), H("f", 3, "2.1"),
              H("g", 1, "A", "appendix"), H("h", 2, "B", "appendix")]
        self.assertEqual(structure.level_depth_problems(hs), [])


class TitleLayout(unittest.TestCase):
    def test_centering_removed(self):
        self.assertEqual(structure.strip_title_layout(r"\centering Proof of Lemma 1"), "Proof of Lemma 1")
        self.assertEqual(structure.strip_title_layout(r"\vspace{2mm}\large Intro \hfill"), "Intro")
        self.assertEqual(structure.strip_title_layout(r"\centeringx A"), r"\centeringx A")
        self.assertEqual(structure.strip_title_layout(r"On $\centering$"), r"On $\centering$")


class Outline(unittest.TestCase):
    def test_informational_notes(self):
        hs = [H("a", 1, title="Introduction"), H("b", 2, title="Setting the stage"), H("c", 1, title="Results")]
        r = pdf_outline.compare(hs, [(1, "1 Introduction"), (2, "1.1 Setting the stage"), (2, "Results")])
        self.assertTrue(r["compared"])
        self.assertEqual(r["matched"], 3)
        self.assertEqual(len(r["notes"]), 1)

    def test_no_outline_not_compared(self):
        self.assertFalse(pdf_outline.compare([H("a", 1)], [])["compared"])
        self.assertFalse(pdf_outline.compare([H("a", 1)], None)["compared"])


if __name__ == "__main__":
    unittest.main()
