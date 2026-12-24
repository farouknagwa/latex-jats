"""`algorithm*` (the two-column float) behaves exactly like `algorithm` everywhere (found by the owner's review: neither the
algorithmic path nor the algorithm2e path converted or counted the starred float, so the float stayed as an unconverted LaTeX
node and fidelity failed loud on the paper).

Every test builds the unstarred float and the starred one from the same body and asserts the SAME result; the unstarred side is
the byte-identical behaviour that must not move.
"""
import shutil
import sys
import unittest
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from fidelity import check_algorithm  # noqa: E402
from normalize import Tokens, protect  # noqa: E402
from src import algo2e, integrity, style as S  # noqa: E402
from src.jats_walk import Context, WalkResult, Walker  # noqa: E402
from src.latexfix import algorithms, detect_unsupported_pseudocode  # noqa: E402
from src.pandoc_ast import parse_latex  # noqa: E402


def flat(pkg: str, pre: str, body: str) -> str:
    return f"\\documentclass{{article}}{pkg}\n{pre}\n\\begin{{document}}\n{body}\n\\end{{document}}\n"


E2E = "\\usepackage[ruled,vlined,linesnumbered]{algorithm2e}"
ALGORITHMIC = "\\usepackage{algorithm}\\usepackage{algorithmic}"


def fl(env: str, inner: str, opt: str = "[ht]") -> str:
    return f"\\begin{{{env}}}{opt}\n\\caption{{Cap}}\\label{{a:1}}\n{inner}\n\\end{{{env}}}"


INNER_2E = "\\KwIn{$k$ steps}\n\\For{number of iterations}{\n  \\For{$k$ steps}{\n    Sample a minibatch\\;\n  }\n  Update\\;\n}\n\\KwRet{the pair}\\;"
INNER_ALG = ("\\begin{algorithmic}[1]\n\\REQUIRE the number of steps $k$\n\\FOR{number of iterations}\n\\FOR{$k$ steps}\n\\STATE sample a minibatch\n"
             "\\ENDFOR\n\\STATE update\n\\ENDFOR\n\\end{algorithmic}")


class Fixture(unittest.TestCase):
    def setUp(self):
        S.clear()

    def tearDown(self):
        S.clear()


class Conversion(Fixture):
    def test_algorithm2e_float_converts_like_the_unstarred_one(self):
        f = flat(E2E, "", fl("algorithm", INNER_2E))
        plain = algorithms(fl("algorithm", INNER_2E), f)
        self.assertIn("jatsalgline", plain)
        self.assertEqual(algorithms(fl("algorithm*", INNER_2E), f), plain)

    def test_algorithmic_float_converts_like_the_unstarred_one(self):
        f = flat(ALGORITHMIC, "", fl("algorithm", INNER_ALG))
        plain = algorithms(fl("algorithm", INNER_ALG), f)
        self.assertIn("\\begin{algorithm}[Cap]\\label{a:1}", plain)       # caption -> title option, label moved: the unstarred shape
        self.assertEqual(algorithms(fl("algorithm*", INNER_ALG), f), plain)

    def test_the_starred_float_is_written_back_as_algorithm(self):
        out = algorithms(fl("algorithm*", INNER_ALG), flat(ALGORITHMIC, "", ""))
        self.assertNotIn("algorithm*", out)
        self.assertTrue(out.startswith("\\begin{algorithm}[Cap]") and out.rstrip().endswith("\\end{algorithm}"))

    def test_without_the_flat_source_too(self):
        self.assertEqual(algorithms(fl("algorithm*", INNER_ALG)), algorithms(fl("algorithm", INNER_ALG)))

    def test_a_star_mismatch_is_not_one_float(self):
        # `\begin{algorithm*}` ends at `\end{algorithm*}` only (a stray unstarred end is not its end)
        body = "\\begin{algorithm*}\\caption{A}x\\end{algorithm}\\begin{algorithm*}\\caption{B}\\KwIn{y}\\end{algorithm*}"
        f = flat(E2E, "", body)
        found, _ = algo2e.floats(body, algo2e.Setup.from_flat(f))
        self.assertEqual(len(found), 1)

    def test_option_state_carries_across_a_starred_and_an_unstarred_float(self):
        # \DontPrintSemicolon between two floats changes the next float's state: it must be read for a starred float too
        a = fl("algorithm", "a\\;\n\\KwRet{x}\\;")
        b = "\\DontPrintSemicolon\n" + fl("algorithm*", "a\\;\n\\KwRet{x}\\;")
        c = "\\DontPrintSemicolon\n" + fl("algorithm", "a\\;\n\\KwRet{x}\\;")
        f = flat(E2E, "", a + b)
        self.assertEqual(algorithms(a + b, f), algorithms(a + c, f))
        self.assertNotIn("\\DontPrintSemicolon", algorithms(a + b, f))

    def test_a_mix_of_both_floats_converts_both(self):
        f = flat(E2E, "", fl("algorithm", INNER_2E) + fl("algorithm*", INNER_2E))
        out = algorithms(fl("algorithm", INNER_2E) + "\ntext\n" + fl("algorithm*", INNER_2E), f)
        self.assertEqual(out.count("\\begin{algorithm}"), 2)
        self.assertNotIn("\\KwIn", out)
        one = algorithms(fl("algorithm", INNER_2E), f)
        self.assertEqual(out, one + "\ntext\n" + one)


class Detect(Fixture):
    def test_floats_and_words_used_count_the_starred_float(self):
        f = flat(E2E, "", fl("algorithm*", INNER_2E))
        body = f.split("\\begin{document}", 1)[1]
        found, outside = algo2e.floats(body, algo2e.Setup.from_flat(f))
        self.assertEqual((len(found), outside), (1, []))
        self.assertEqual(algo2e.words_used(f), algo2e.words_used(flat(E2E, "", fl("algorithm", INNER_2E))))
        self.assertGreater(sum(algo2e.words_used(f).values()), 0)

    def test_a_command_that_is_not_read_is_named_inside_the_starred_float(self):
        for env in ("algorithm", "algorithm*"):
            f = flat(E2E, "", fl(env, "\\Switch{a}{b}\\KwIn{x}"))
            got = detect_unsupported_pseudocode(f)
            self.assertTrue(any("\\Switch" in p for p in got), (env, got))
            self.assertFalse(any("outside an algorithm float" in p for p in got), (env, got))

    def test_the_commands_of_a_starred_float_are_not_reported_as_outside(self):
        self.assertEqual(detect_unsupported_pseudocode(flat(E2E, "", fl("algorithm*", INNER_2E))), [])

    def test_the_algorithmic_body_of_a_starred_float_is_no_problem(self):
        self.assertEqual(detect_unsupported_pseudocode(flat(ALGORITHMIC, "", fl("algorithm*", INNER_ALG))), [])


class Counted(Fixture):
    """The integrity words and the order check see the starred float (they already did: a regression guard)."""

    def test_source_words_of_a_starred_float_equal_the_unstarred_ones(self):
        for pkg, inner in ((E2E, INNER_2E), (ALGORITHMIC, INNER_ALG)):
            a = integrity.source_algorithm_words(flat(pkg, "", fl("algorithm", inner)))
            b = integrity.source_algorithm_words(flat(pkg, "", fl("algorithm*", inner)))
            self.assertTrue(a and a[0])
            self.assertEqual(a, b)


@unittest.skipUnless(shutil.which("pandoc"), "pandoc not installed")
class WalkToXml(Fixture):
    """The converted starred float goes through protect, pandoc and the walker: the same XML as the unstarred one, and fidelity's
    outline compare and the order check pass on it."""

    def walk(self, body: str, f: str) -> str:
        toks = Tokens()
        norm = protect(algorithms(body, f), toks, {}, "body")
        doc = ("\\documentclass{article}\\usepackage{amsthm}\\theoremstyle{definition}\\newtheorem{algorithm}{Algorithm}\n"
               "\\begin{document}\n" + norm + "\n\\end{document}")
        ctx = Context(tokens=toks.items, formulas={}, ref_ids={}, image_names={}, raw_decisions={},
                      theorems={"algorithm": {"env": "algorithm", "printed_name": "Algorithm", "counter": "algorithm",
                                              "within": "", "numbered": True, "style": "definition"}})
        res = WalkResult()
        xml = Walker(ctx, res).body(parse_latex(doc)["blocks"])
        self.assertEqual(res.problems, [])
        self.assertEqual(res.raw, [])
        return xml

    def test_same_xml_and_checks_pass(self):
        for pkg, inner in ((E2E, INNER_2E), (ALGORITHMIC, INNER_ALG)):
            S.set_rows(None, [], [])
            plain_src, star_src = fl("algorithm", inner), fl("algorithm*", inner)
            f = flat(pkg, "", star_src)
            plain, star = self.walk(plain_src, flat(pkg, "", plain_src)), self.walk(star_src, f)
            self.assertEqual(star, plain)
            self.assertIn("list-content=\"algorithm\"", star)
            root = etree.fromstring(f"<article><body>{star}</body></article>")
            res = check_algorithm(f, root, {})
            self.assertTrue(res["ok"], res["detail"])
            self.assertIn("1 algorithm(s) in source, 1 in JATS", res["detail"])
            self.assertEqual(integrity.algorithm_order_deletions(f, root), 0)


class ExternalName(Fixture):
    def test_a_model_row_naming_the_starred_environment_gives_the_theorem_of_the_base_name(self):
        import latex_digest as D  # noqa: PLC0415
        row = D.ExternalName(name="algorithm*", what="environment", origin="package", package="algorithm",
                             numbered_block=True, printed_name="Algorithm", counter="algorithm")
        for used in ({"algorithm*"}, {"algorithm"}):
            got = D.external_theorems([row], set(), used)
            self.assertEqual([t["env"] for t in got], ["algorithm"], used)
        self.assertEqual(D.external_theorems([row], {"algorithm"}, {"algorithm*"}), [])


if __name__ == "__main__":
    unittest.main()
