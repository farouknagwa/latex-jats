"""algorithm2e: the SIMPLE forms convert and verify (REVIEW r3-2, owner decision 2026-12-24); the rest fails loud naming the command.

The converter (src/algo2e.py) reads an `algorithm` float written with \\KwIn / \\For / \\uIf / \\Repeat / \\KwRet{x}\\; into the steps the
algorithmic path renders; the keyword words are the verified style rows (`kind: keyword`); fidelity's outline compare, the order check
and style_words verify the result. Expected line numbers and `end` words below were read from PDFs compiled with algorithm2e.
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


def flat(opts: str = "", pre: str = "", body: str = "") -> str:
    return (f"\\documentclass{{article}}\\usepackage[{opts}]{{algorithm2e}}\n{pre}\n\\begin{{document}}\n{body}\n\\end{{document}}\n")


def alg(inner: str) -> str:
    return "\\begin{algorithm}[ht]\n\\caption{Cap}\\label{a:1}\n" + inner + "\n\\end{algorithm}"


def lines(tex: str) -> list[str]:
    """The `\\item \\jatsalgline{n} text` lines of a converted float, as 'depth|n|text'."""
    out, depth = [], 0
    for ln in tex.replace("\\begin{itemize}", "\n\\begin{itemize}\n").replace("\\end{itemize}", "\n\\end{itemize}\n").splitlines():
        if ln == "\\begin{itemize}":
            depth += 1
        elif ln == "\\end{itemize}":
            depth -= 1
        elif ln.startswith("\\item \\jatsalgline{"):
            lab, _, text = ln[len("\\item \\jatsalgline{"):].partition("}")
            out.append(f"{depth - 1}|{lab}|{text.strip()}")
    return out


class Fixture(unittest.TestCase):
    def setUp(self):
        S.clear()

    def tearDown(self):
        S.clear()

    def conv(self, inner: str, opts: str = "", pre: str = "") -> list[str]:
        f = flat(opts, pre, alg(inner))
        return lines(algorithms(alg(inner), f))


class Forms(Fixture):
    def test_blocks_nest_like_the_algorithmic_path(self):
        got = self.conv("\\For{$i$ in 1..n}{\n a\\;\n \\If{c}{ b\\; }\n}\n")
        self.assertEqual(got, ["0||\\textbf{for} $i$ in 1..n \\textbf{do}", "1||a;", "1||\\textbf{if} c \\textbf{then}", "2||b;",
                               "1||\\textbf{end}", "0||\\textbf{end}"])

    def test_if_chain_closes_once(self):
        got = self.conv("\\uIf{a}{x\\;}\\uElseIf{b}{y\\;}\\Else{z\\;}")
        self.assertEqual([g.split("|", 2)[2] for g in got],
                         ["\\textbf{if} a \\textbf{then}", "x;", "\\textbf{else if} b \\textbf{then}", "y;", "\\textbf{else}", "z;", "\\textbf{end}"])

    def test_eif_and_repeat(self):
        got = self.conv("\\eIf{c}{p\\;}{q\\;}\\Repeat{done}{r\\;}")
        self.assertEqual([g.split("|", 2)[2] for g in got], ["\\textbf{if} c \\textbf{then}", "p;", "\\textbf{else}", "q;", "\\textbf{end}",
                                                              "\\textbf{repeat}", "r;", "\\textbf{until} done;"])

    def test_foreach_forall_while_and_the_one_line_forms(self):
        got = self.conv("\\ForEach{e}{a\\;}\\While{w}{b\\;}\\lIf{c}{d}\\lElse{e}\\lFor{i}{j}\\leIf{c}{a}{b}\\lRepeat{s}{t}")
        texts = [g.split("|", 2)[2] for g in got]
        self.assertEqual(texts[0], "\\textbf{foreach} e \\textbf{do}")
        self.assertIn("\\textbf{if} c \\textbf{then} d;", texts)
        self.assertIn("\\textbf{else} e;", texts)
        self.assertIn("\\textbf{for} i \\textbf{do} j;", texts)
        self.assertIn("\\textbf{if} c \\textbf{then} a \\textbf{else} b;", texts)
        self.assertIn("\\textbf{repeat} t \\textbf{until} s;", texts)
        self.assertEqual(texts[2], "\\textbf{end}")   # \ForEach closes (so does \While), the one-line forms do not
        self.assertEqual(texts.count("\\textbf{end}"), 2)

    def test_a_formula_with_a_thin_space_is_not_a_line_end(self):
        got = self.conv("\\If{$a\\;b$}{ x }")
        self.assertEqual(got[0], "0||\\textbf{if} $a\\;b$ \\textbf{then}")

    def test_comments_and_blank_lines(self):
        got = self.conv("\\tcc{block}\\BlankLine a \\tcp{side}\n b\\;")
        self.assertEqual([g.split("|", 2)[2] for g in got], ["/* block */", "a // side", "b;"])

    def test_text_without_a_line_end_is_still_a_line(self):
        self.assertEqual(self.conv("a\\;\n\\Return{y}\nlast"), ["0||a;", "0||\\textbf{return} y last"])

    def test_layout_commands_are_dropped(self):
        got = self.conv("\\small\\SetAlgoLined\\DontPrintSemicolon\\KwIn{x}\nstep\\;")
        self.assertEqual(got, ["0||\\textbf{Input:} x", "0||step"])


class Numbers(Fixture):
    BODY = "\\KwIn{x}\\For{c}{a\\;\\If{d}{b\\;}}\\Return{y}"

    def test_linesnumbered_counts_every_printed_line_like_the_pdf(self):
        # the PDF of this body (compiled): 1 for, 2 a, 3 if, 4 b, 5 end, 6 end, 7 return; \KwIn is not numbered
        got = self.conv(self.BODY, "linesnumbered")
        self.assertEqual([g.split("|")[1] for g in got], ["", "1", "2", "3", "4", "5", "6", "7"])

    def test_vlined_prints_no_end_and_numbers_what_is_left(self):
        got = self.conv(self.BODY, "linesnumbered,vlined")
        self.assertEqual([g.split("|")[1] for g in got], ["", "1", "2", "3", "4", "5"])
        self.assertFalse([g for g in got if g.endswith("\\textbf{end}")])

    def test_longend_names_the_block(self):
        got = self.conv("\\While{w}{a\\;}\\ForEach{e}{b\\;}", "longend")
        self.assertEqual([g.split("|", 2)[2] for g in got if "end" in g], ["\\textbf{end while}", "\\textbf{end foreach}"])

    def test_noend_and_the_commands_that_say_the_same(self):
        self.assertFalse([g for g in self.conv("\\While{w}{a\\;}", "noend") if "end" in g])
        self.assertFalse([g for g in self.conv("\\SetAlgoNoEnd\\While{w}{a\\;}") if "end" in g])
        self.assertTrue([g for g in self.conv("\\SetAlgoVlined\\SetAlgoLined\\While{w}{a\\;}") if "end" in g])

    def test_an_empty_line_without_a_semicolon_still_takes_a_number(self):
        # compiled: `x \\tcp{c}\\;` with \DontPrintSemicolon prints "23 x // c" and then numbers the empty line 24
        got = self.conv("x \\tcp{c}\\;\nreturn y\\;", "linesnumbered,nosemicolon")
        self.assertEqual([g.split("|", 2)[1] for g in got], ["1", "3"])

    def test_semicolons_follow_dontprintsemicolon_in_the_preamble_and_the_body(self):
        self.assertEqual(self.conv("a\\;", "nosemicolon"), ["0||a"])
        self.assertEqual(self.conv("a\\;", "", "\\DontPrintSemicolon"), ["0||a"])
        self.assertEqual(self.conv("\\DontPrintSemicolon a\\;\\PrintSemicolon b\\;"), ["0||a", "0||b;"])

    def test_toggles_between_two_floats_apply_to_the_next(self):
        body = alg("a\\;") + "\n\\LinesNumbered\n" + alg("b\\;")
        out = algorithms(body, flat(body=body))
        self.assertNotIn("LinesNumbered", out)
        self.assertEqual([ln.split("|")[1] for ln in lines(out)], ["", "1"])


class Keywords(Fixture):
    PRE = "\\SetKwInOut{KwIn}{Given}\\SetKw{KwRet}{give back}\\SetKw{KwGive}{hand over}"
    BODY = "\\KwIn{a}\\KwOut{b}\\KwData{c}\\KwRet{d}\\;\\Return{e}\\For{$i$ \\KwTo $n$}{x\\;}"

    def rows(self, **over):
        words = {"KwIn": "Given", "KwRet": "give back", "KwGive": "hand over", "KwOut": "Output", "KwData": "Data", "Return": "return"}
        words.update(over)
        S.set_rows(None, [], [{"name": n, "text": t, "kind": "keyword"} for n, t in words.items()])

    def test_without_rows_the_package_defaults_print(self):
        got = self.conv("\\KwIn{a}\\KwOut{b}\\KwData{c}\\KwResult{d}\\KwRet{e}\\;\\Return{f}\\For{$i$ \\KwTo $n$}{x\\;}")
        self.assertEqual([g.split("|", 2)[2] for g in got[:6]],
                         ["\\textbf{Input:} a", "\\textbf{Output:} b", "\\textbf{Data:} c", "\\textbf{Result:} d",
                          "\\textbf{return} e;", "\\textbf{return} f"])
        self.assertIn("\\textbf{for} $i$ \\textbf{to} $n$ \\textbf{do}", got[6])

    def test_the_verified_rows_print(self):
        self.rows()
        got = [g.split("|", 2)[2] for g in self.conv(self.BODY, "", self.PRE)]
        self.assertEqual(got[:5], ["\\textbf{Given:} a", "\\textbf{Output:} b", "\\textbf{Data:} c", "\\textbf{give back} d;",
                                   "\\textbf{return} e"])

    def test_the_papers_own_keyword_command_takes_its_row(self):
        self.rows()
        got = self.conv("\\KwGive{x}\\;", "", self.PRE)
        self.assertEqual(got, ["0||\\textbf{hand over} x;"])

    def test_a_renamed_keyword_without_a_row_is_not_guessed(self):
        """The paper says KwRet prints 'give back'; no verified row: the default 'return' would be wrong, so nothing is converted."""
        f = flat("", self.PRE, alg("\\KwRet{x}\\;"))
        self.assertEqual(algorithms(alg("\\KwRet{x}\\;"), f), algorithms(alg("\\KwRet{x}\\;"), f))
        self.assertIn("\\KwRet{x}", algorithms(alg("\\KwRet{x}\\;"), f))
        self.assertTrue(any("\\KwRet" in p for p in detect_unsupported_pseudocode(f)), detect_unsupported_pseudocode(f))
        self.rows()
        self.assertEqual(detect_unsupported_pseudocode(f), [])

    def test_a_word_of_the_papers_own_without_a_row_fails_loud_naming_it(self):
        f = flat("", "\\SetKw{KwGive}{hand over}", alg("\\KwGive{x}\\;"))
        self.assertIn("\\KwGive", " ".join(detect_unsupported_pseudocode(f)))


class FailLoud(Fixture):
    def problems(self, opts="", pre="", inner="a\\;"):
        return detect_unsupported_pseudocode(flat(opts, pre, alg(inner)))

    def test_the_package_and_the_simple_forms_alone_are_fine(self):
        self.assertEqual(self.problems(), [])
        self.assertEqual(self.problems("ruled,vlined,linesnumbered", "\\SetAlgoLined\\DontPrintSemicolon", "\\KwIn{x}\\If{a}{b\\;}"), [])

    def test_a_paper_without_the_package_has_nothing_to_report(self):
        self.assertEqual(detect_unsupported_pseudocode("\\documentclass{article}\\begin{document}x\\end{document}"), [])
        self.assertEqual(detect_unsupported_pseudocode(
            "\\begin{document}\\begin{algorithmic}\\STATE x\\end{algorithmic}\\end{document}"), [])

    def test_multi_word_forms_name_the_command(self):
        for cmd in ("SetKwIF", "SetKwFor", "SetKwBlock", "SetKwRepeat", "SetAlgorithmName", "SetKwProg", "SetKwFunction", "SetKwData"):
            got = self.problems(pre=f"\\{cmd}{{A}}{{a}}{{b}}{{c}}")
            self.assertTrue(any(f"\\{cmd} " in p for p in got), (cmd, got))

    def test_commands_inside_the_float_that_are_not_read(self):
        for cmd in ("Begin{x\\;}", "Switch{a}{b}", "Indp", "nl"):
            name = cmd.split("{")[0]
            got = self.problems(inner=f"\\{cmd}")
            self.assertTrue(any(f"\\{name} " in p for p in got), (cmd, got))

    def test_an_option_that_changes_the_words_fails(self):
        got = self.problems("german")
        self.assertEqual(len(got), 1)
        self.assertIn("[german]", got[0])

    def test_the_wrong_shape_of_a_definition_fails(self):
        self.assertTrue(self.problems(pre="\\SetKwInOut*{Input}{Input}"))

    def test_a_float_that_is_not_converted_stays_as_it_was(self):
        f = flat("", "\\SetKwFor{Fr}{for}{do}{end}", alg("\\Fr{a}{b\\;}\\KwIn{x}"))
        out = algorithms(alg("\\Fr{a}{b\\;}\\KwIn{x}"), f)
        self.assertIn("\\Fr{a}{b\\;}", out)
        self.assertNotIn("jatsalgline", out)
        self.assertTrue(detect_unsupported_pseudocode(f))

    def test_a_keyword_command_outside_a_float_is_reported(self):
        got = detect_unsupported_pseudocode(flat(body="\\KwIn{x}"))
        self.assertTrue(any("\\KwIn" in p and "outside" in p for p in got), got)

    def test_the_package_alone_is_no_longer_a_problem_but_an_algorithmic_body_is_untouched(self):
        f = flat(body="\\begin{algorithm}\\begin{algorithmic}\\State x\\end{algorithmic}\\end{algorithm}")
        self.assertEqual(detect_unsupported_pseudocode(f), [])
        self.assertIn("jatsalgline", algorithms("\\begin{algorithm}\\begin{algorithmic}\\State x\\end{algorithmic}\\end{algorithm}", f))


def xml_list(*rows) -> etree._Element:
    """A <list list-content='algorithm'> from (depth, label, text) rows, nested like the walker writes it."""
    root = etree.fromstring("<article><body><statement content-type='algorithm'><label>Algorithm 1</label></statement></body></article>")
    st = root.find(".//statement")
    stack = [etree.SubElement(st, "list", {"list-type": "simple", "list-content": "algorithm"})]
    last = None
    for depth, label, text in rows:
        while len(stack) > depth + 1:
            stack.pop()
        while len(stack) < depth + 1:
            sub = etree.SubElement(last, "list", {"list-type": "simple", "list-content": "algorithm"})
            stack.append(sub)
        last = etree.SubElement(stack[-1], "list-item")
        if label:
            etree.SubElement(last, "label").text = label
        etree.SubElement(last, "p").text = text
    return root


class Fidelity(Fixture):
    SRC = flat("linesnumbered", "", alg("\\KwIn{x}\\For{c}{a\\;}"))

    def test_the_outline_of_the_source_is_compared_with_the_xml(self):
        ok = xml_list((0, "", "Input: x"), (0, "1", "for c do"), (1, "2", "a;"), (0, "3", "end"))
        res = check_algorithm(self.SRC, ok, {})
        self.assertTrue(res["ok"], res["detail"])
        self.assertIn("1 algorithm(s) in source, 1 in JATS", res["detail"])

    def test_a_missing_step_a_flat_list_and_missing_numbers_are_caught(self):
        for rows, word in (((( 0, "", "Input: x"), (0, "1", "for c do"), (1, "2", "a;")), "steps"),
                           (((0, "", "Input: x"), (0, "1", "for c do"), (0, "2", "a;"), (0, "3", "end")), "nesting"),
                           (((0, "", "Input: x"), (0, "", "for c do"), (1, "", "a;"), (0, "", "end")), "numbering")):
            res = check_algorithm(self.SRC, xml_list(*rows), {})
            self.assertFalse(res["ok"], rows)
            self.assertIn(word, res["detail"])

    def test_an_algorithm2e_float_that_was_not_converted_fails_loud(self):
        src = flat("", "\\SetKwFor{Fr}{for}{do}{end}", alg("\\Fr{a}{b\\;}"))
        res = check_algorithm(src, etree.fromstring("<article><body><p>x</p></body></article>"), {})
        self.assertFalse(res["ok"])
        self.assertIn("unsupported pseudocode", res["detail"])
        self.assertIn("\\SetKwFor", res["detail"])

    def test_the_stored_problems_of_normalize_win(self):
        res = check_algorithm(flat(), etree.fromstring("<article><body><p>x</p></body></article>"),
                              {"unsupported_pseudocode": ["algorithm2e command \\SetKwFor (a multi-word keyword form: not supported)"]})
        self.assertFalse(res["ok"])


class StyleWords(Fixture):
    SRC = flat("", "\\SetKwInOut{KwIn}{Given}\\SetKw{KwRet}{give back}", alg("\\KwIn{x}\\KwRet{y}\\;\\Return{z}"))
    ROWS = [{"name": "KwIn", "text": "Given", "kind": "keyword"}, {"name": "KwRet", "text": "give back", "kind": "keyword"},
            {"name": "Return", "text": "return", "kind": "keyword"}]

    def check(self, *bold):
        body = "".join(f"<p><bold>{b}</bold> text</p>" for b in bold)
        root = etree.fromstring(f"<article><body><statement content-type='algorithm'><list list-content='algorithm'>"
                                f"<list-item>{body}</list-item></list></statement></body></article>")
        return integrity.check_style_words(root, self.SRC)

    def test_the_renamed_keyword_and_the_unchanged_return_stand_together(self):
        S.set_rows(None, [], self.ROWS)
        res = self.check("Given:", "give back", "return")
        self.assertTrue(res["ok"], res["detail"])

    def test_the_default_of_the_renamed_keyword_is_caught_when_return_is_not_what_prints_it(self):
        S.set_rows(None, [], self.ROWS)
        res = self.check("Given:", "return", "return")   # two "return": the source calls \Return once
        self.assertFalse(res["ok"])
        self.assertIn("KwRet", res["detail"])

    def test_the_word_the_paper_prints_must_stand_in_the_xml(self):
        S.set_rows(None, [], self.ROWS)
        res = self.check("Input:", "give back", "return")
        self.assertFalse(res["ok"])
        self.assertIn("KwIn", res["detail"])
        res = self.check("Given:", "return")
        self.assertFalse(res["ok"])

    def test_the_words_used_are_counted_from_the_source(self):
        S.set_rows(None, [], self.ROWS)
        self.assertEqual(dict(algo2e.words_used(self.SRC)), {"KwIn": 1, "KwRet": 1, "Return": 1})


class OrderCheck(Fixture):
    def test_end_words_and_keywords_do_not_count_as_changed_words(self):
        src = flat("", "", alg("\\KwData{minibatches of data}\\For{number of steps}{ update the net\\; }\\KwRet{the net}\\;"))
        xml = etree.fromstring(
            "<article><body><statement id='st1' content-type='algorithm'><label>Algorithm 1</label><title>Cap</title>"
            "<p><list list-type='simple' list-content='algorithm'>"
            "<list-item><p><bold>Data:</bold> minibatches of data</p></list-item>"
            "<list-item><p><bold>for</bold> number of steps <bold>do</bold></p><list list-type='simple' list-content='algorithm'>"
            "<list-item><p>update the net;</p></list-item></list></list-item>"
            "<list-item><p><bold>end</bold></p></list-item>"
            "<list-item><p><bold>return</bold> the net;</p></list-item></list></p></statement></body></article>")
        self.assertEqual(integrity.algorithm_order_deletions(src, xml), 0)

    def test_a_dropped_step_is_still_a_deletion(self):
        src = flat("", "", alg("\\For{number of steps}{ update the net\\; \\Return{the net} }"))
        xml = etree.fromstring(
            "<article><body><statement id='st1' content-type='algorithm'><label>Algorithm 1</label><title>Cap</title>"
            "<p><list list-type='simple' list-content='algorithm'>"
            "<list-item><p><bold>for</bold> number of steps <bold>do</bold></p><list list-type='simple' list-content='algorithm'>"
            "<list-item><p>update the net;</p></list-item></list></list-item></list></p></statement></body></article>")
        self.assertGreater(integrity.algorithm_order_deletions(src, xml), 0)


@unittest.skipUnless(shutil.which("pandoc"), "pandoc not installed")
class WalkToXml(Fixture):
    """The converted float goes through protect, pandoc and the walker: a nested <list list-content='algorithm'> with the
    printed words, the numbers as labels, and fidelity's outline compare passes on it."""

    def walk(self, body: str, f: str) -> etree._Element:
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
        return etree.fromstring(f"<article><body>{xml}</body></article>")

    def test_the_sim_alg2_float_becomes_the_nested_list(self):
        S.set_rows(None, [], [{"name": "KwIn", "text": "Given", "kind": "keyword"}, {"name": "KwRet", "text": "give back", "kind": "keyword"},
                              {"name": "Return", "text": "return", "kind": "keyword"}])
        inner = ("\\KwIn{the number of steps $k$}\n\\For{number of iterations}{\n  \\For{$k$ steps}{\n    Sample a minibatch\\;\n  }\n"
                 "  Update the generator\\;\n}\n\\KwRet{the generator}\\;\n\\Return{the pair}")
        f = flat("ruled,vlined,linesnumbered", "\\SetKwInOut{KwIn}{Given}\\SetKw{KwRet}{give back}", alg(inner))
        root = self.walk(alg(inner), f)
        bolds = ["".join(b.itertext()) for b in root.iter("bold")]
        self.assertEqual(bolds, ["Given:", "for", "do", "for", "do", "give back", "return"])
        lists = root.findall(".//list[@list-content='algorithm']")
        self.assertEqual(len(lists), 3)
        self.assertEqual(["".join(l.itertext()).strip() for l in root.findall(".//list-item/label")], ["1", "2", "3", "4", "5", "6"])
        res = check_algorithm(f, root, {})
        self.assertTrue(res["ok"], res["detail"])
        self.assertTrue(integrity.check_style_words(root, f)["ok"])
        self.assertEqual(integrity.algorithm_order_deletions(f, root), 0)


class Alg2Sim(Fixture):
    """The stored `_alg2` sim (data/input): its algorithm2e body converts, and with the verified rows of its paid style run it prints
    'Given:', 'give back' and the default 'return' of \\Return (the second is what REVIEW f-series found missing in the XML)."""

    def source(self) -> str:
        import tarfile  # noqa: PLC0415
        path = Path(__file__).resolve().parents[2] / "data" / "input" / "1406.2661v1_alg2.tar.gz"
        if not path.exists():
            self.skipTest("no _alg2 archive in data/input")
        with tarfile.open(path) as tf:
            return tf.extractfile("adversarial.tex").read().decode("utf-8")

    def test_nothing_is_reported_and_the_words_are_the_rows(self):
        src = self.source()
        S.set_rows(None, [], [{"name": "KwIn", "text": "Given", "kind": "keyword"}, {"name": "KwOut", "text": "Result", "kind": "keyword"},
                              {"name": "KwRet", "text": "give back", "kind": "keyword"}, {"name": "KwData", "text": "Data", "kind": "keyword"},
                              {"name": "Return", "text": "return", "kind": "keyword"}])
        self.assertEqual(detect_unsupported_pseudocode(src), [])
        body = src.split("\\begin{document}", 1)[1]
        got = lines(algorithms(body, src))
        texts = [g.split("|", 2)[2] for g in got]
        self.assertEqual(texts[:3], ["\\textbf{Given:} the number of discriminator steps $k$", "\\textbf{Result:} the trained generator $G$",
                                     "\\textbf{Data:} minibatches of noise and of data"])
        self.assertIn("\\textbf{give back} the generator $G$;", texts)
        self.assertIn("\\textbf{return} the trained pair", texts)
        self.assertEqual(max(int(g.split("|")[0]) for g in got), 2)      # for { for { step } }

    def test_without_the_rows_the_renamed_keywords_are_not_guessed(self):
        src = self.source()
        problems = detect_unsupported_pseudocode(src)
        self.assertTrue(any("\\KwRet" in p for p in problems) and any("\\KwIn" in p for p in problems), problems)


if __name__ == "__main__":
    unittest.main()
