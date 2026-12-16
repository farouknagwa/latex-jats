import sys, unittest
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.latexfix import item_labels
from src.pandoc_ast import parse_latex
from src.jats_walk import ITEM_LABEL_RE


class CustomLists(unittest.TestCase):
    """enumitem \\newlist{steps}{enumerate}{1} (digest other_definitions): the new environment is its base list."""

    def test_custom_list_is_renamed_to_its_base_and_gets_item_labels(self):
        t = "\\begin{steps}\n\\item[i)] A\n\\item B\n\\end{steps}"
        out = item_labels(t, {"steps": "enumerate"})
        self.assertIn("\\begin{enumerate}", out)
        self.assertIn("\\end{enumerate}", out)
        self.assertNotIn("steps", out)
        self.assertIn("\\jatsitemlabel{i)}", out)

    def test_custom_description_keeps_the_term_and_inline_base_is_plain(self):
        t = "\\begin{terms}\\item[Term] x\\end{terms}\\begin{pts}\\item[a)] y\\end{pts}"
        out = item_labels(t, {"terms": "description", "pts": "itemize*"})
        self.assertIn("\\begin{description}\\item[Term]", out)
        self.assertIn("\\begin{itemize}", out)
        self.assertIn("\\jatsitemlabel{a)}", out)

    def test_without_digest_lists_nothing_changes(self):
        t = "\\begin{steps}\\item[i)] A\\end{steps}"
        self.assertEqual(item_labels(t), t)

    def test_only_whole_names_are_renamed(self):
        out = item_labels("\\begin{steps}\\item A\\end{steps}\\begin{stepsx}\\item B\\end{stepsx}", {"steps": "itemize"})
        self.assertIn("\\begin{stepsx}", out)
        self.assertIn("\\begin{itemize}", out)

    def test_survives_pandoc_as_a_real_list(self):
        ast = parse_latex(item_labels("\\begin{steps}\\item[ii)] Foo\\end{steps}", {"steps": "enumerate"}))
        blocks = ast["blocks"] if isinstance(ast, dict) else ast
        self.assertEqual(blocks[0]["t"], "OrderedList")


class ItemLabels(unittest.TestCase):
    def test_enumerate_labels_marked_description_kept(self):
        t = ("\\begin{enumerate}\n\\item[i)] A\n\\item[{[b]}] B\n\\end{enumerate}\n"
             "\\begin{description}\\item[Term] x\\end{description}")
        out = item_labels(t)
        self.assertIn("\\item \\jatsitemlabel{i)}  A", out)
        self.assertIn("\\jatsitemlabel{{[b]}}", out)
        self.assertIn("\\item[Term]", out)

    def test_label_survives_pandoc_as_raw(self):
        ast = parse_latex(item_labels("\\begin{enumerate}\\item[ii)] Foo\\end{enumerate}"))
        blocks = ast["blocks"] if isinstance(ast, dict) else ast
        first = blocks[0]["c"][1][0][0]["c"][0]
        self.assertEqual(first["t"], "RawInline")
        self.assertEqual(ITEM_LABEL_RE.fullmatch(first["c"][1]).group(1), "ii)")
