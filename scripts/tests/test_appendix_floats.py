r"""Floats and equations of an appendix: the JATS container, the appendix numbering, and the links (2026-12-20).

Three layouts (tests/fixtures/appendix_floats/):
  appendix_cmd.tex            `\appendix` with sections, a subsection, figures, tables and an equation, the counters
                              printed `A1` / `A.1` after it
  appendices_env.tex          `\begin{appendices}` (the appendix package), the counters printed `S1`
  backmatter_then_appendix.tex `\section*{Acknowledgments}` back matter, then `\appendix` (counters `B.1`)

What is pinned:
  * the walker puts an appendix float in the <app> of its section, or in a <sec> INSIDE that <app> (an <app> never nests),
    never in a body <sec>; a back-matter section stays an <ack>;
  * links numbers the floats of each region by the plan of that region (the model's verified counter rows, region
    `appendix`: `A\arabic{figure}` = A1, `S\arabic{figure}` = S1, `B.\arabic{figure}` = B.1); the body keeps 1, 2, ...;
  * a hand-typed "Figure A1" / "Table S1" / "Eq. (A.1)" is linked to the float / formula that carries the number;
  * without a verified row the appendix stays unnumbered and the model decides (nothing is guessed), the body is not
    shifted by it.
All offline: pandoc for the walker, the model asked is a stub that fails the test (or counts the question)."""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src.tex_docker import image_name as _tex_image  # noqa: E402  (the pipeline's own image tag)
from lxml import etree  # noqa: E402

import links  # noqa: E402
import src.llm as llm  # noqa: E402
from src import counters as C  # noqa: E402
from src import facts, typeset  # noqa: E402
from src.float_counters import appendix_start, source_counters, subfloat_continues, subfloat_style  # noqa: E402
from src.jats_walk import Context, WalkResult, Walker  # noqa: E402
from src.latexfix import appendices_env  # noqa: E402

HAVE_PANDOC = bool(shutil.which("pandoc"))
FIX = Path(__file__).resolve().parent / "fixtures" / "appendix_floats"


def setUpModule():
    facts.clear()
    typeset.register_digest(None)


def rows(body_fmt: str, app_fmt: str, kind: str = "figure") -> list[dict]:
    return [{"counter": kind, "region": "body", "format": body_fmt, "reset_by": []},
            {"counter": kind, "region": "appendix", "format": app_fmt, "reset_by": []}]


def stub_normalize(tex: str, heads: list[tuple[str, str]], eq_tags: list[str], keep_env: bool = False) -> tuple[str, dict]:
    """What normalize hands pandoc, reduced to what the walker needs: every heading carries an XJATSHEAD token (role and
    printed label as the structure stage decided), `\\appendix` / the appendices environment are gone (the roles say it;
    `keep_env` leaves `\\begin{appendices}` .. `\\end{appendices}` as normalize does, pandoc then makes a Div of it),
    every displayed equation is a XJATSDISP token with its printed tag."""
    toks: dict[str, dict] = {}
    it = iter(heads)
    n = [0]

    def head(m: re.Match) -> str:
        role, label = next(it)
        n[0] += 1
        tok = f"XJATSHEAD{n[0]:04d}X"
        toks[tok] = {"heading": f"h{n[0]}", "label": label, "role": role, "level": m.group(1).count("sub") + 1,
                     "command": m.group(1) + "section"}
        return "\\" + m.group(1) + "section{" + tok + " "
    text = re.sub(r"\\((?:sub)*)section\*?\{", head, tex)
    text = re.sub(r"\\appendix\b" if keep_env else r"\\appendix\b|\\begin\{appendices\}|\\end\{appendices\}", "", text)
    labels = iter(eq_tags)
    k = [0]

    def eq(m: re.Match) -> str:
        k[0] += 1
        tok = f"XJATSDISP{k[0]:04d}X"
        lab = re.search(r"\\label\{([^}]*)\}", m.group(0))
        toks[tok] = {"tex": "x", "tags": [next(labels)], "labels": [lab.group(1)] if lab else []}
        return "\n\n" + tok + "\n\n"
    text = re.sub(r"\\begin\{equation\}.*?\\end\{equation\}", eq, text, flags=re.S)
    return text, toks


def walk_paper(name: str, heads: list[tuple[str, str]], eq_tags: list[str] = (), keep_env: bool = False) -> tuple[str, str, WalkResult]:
    """(the written source, the body XML, the walk result with back_app / back_ack) of one fixture."""
    from src.pandoc_ast import parse_latex

    class DropAll(dict):
        def get(self, key, default=None):
            return {"action": "drop", "value": ""}
    tex = (FIX / name).read_text(encoding="utf-8")
    body_tex, toks = stub_normalize(tex, heads, list(eq_tags), keep_env)
    body_tex = appendices_env(body_tex)       # what body.py hands pandoc
    ctx = Context(tokens=toks, formulas={}, ref_ids={}, image_names={}, raw_decisions=DropAll(),
                  subfig_style=subfloat_style(tex), subfig_continue=subfloat_continues(tex))
    result = WalkResult()
    body = Walker(ctx, result).body(parse_latex(body_tex)["blocks"])
    return tex, body, result


def run_links(flat: str, body: str, back: dict, *, model_reply: dict | None = None, no_model: bool = True):
    """links.main on one paper. Returns (links.json, body xml, back parts, the payloads the model was asked)."""
    tmp = Path(tempfile.mkdtemp())

    def stage(pid, name, create=True):
        d = tmp / name
        d.mkdir(parents=True, exist_ok=True)
        return d
    stage("p", "body").joinpath("body.xml").write_text(body, encoding="utf-8")
    stage("p", "body").joinpath("front_parts.json").write_text("{}", encoding="utf-8")
    stage("p", "body").joinpath("back_parts.json").write_text(json.dumps(back), encoding="utf-8")
    stage("p", "normalize").joinpath("tokens.json").write_text("{}", encoding="utf-8")
    stage("p", "references").joinpath("references.json").write_text(
        json.dumps({"refs": [], "cite_style": {"mode": "numeric"}}), encoding="utf-8")
    stage("p", "sources").joinpath("main_flat.tex").write_text(flat, encoding="utf-8")
    asked: list[str] = []

    def ask(*a, **k):
        asked.append(k["payload"])
        reply = model_reply or {}
        return links.LinksReply(figures=[links.FigLabel(fig_id=f, number=n) for f, n in reply.items()])
    argv = ["links.py", "p"] + (["--no-model"] if no_model else [])
    # register_for_paper would clear the verified rows the test set (the paper has no counters.json on disk)
    with mock.patch.object(links, "stage_dir", stage), mock.patch.object(llm, "ask", ask), mock.patch.object(sys, "argv", argv), \
            mock.patch.object(links.digest_forms, "register_for_paper", lambda pid: None):
        assert links.main() == 0
    data = json.loads((tmp / "links" / "links.json").read_text())
    out = (tmp / "links" / "body.xml").read_text()
    back_out = json.loads((tmp / "links" / "back_parts.json").read_text())
    return data, out, back_out, asked


def parse_out(xml: str):
    return etree.fromstring(f"<r xmlns:xlink='http://www.w3.org/1999/xlink'>{xml}</r>")


def ancestors(el) -> list[str]:
    return [etree.QName(a).localname for a in el.iterancestors()]


def tree(body: str, back: dict) -> etree._Element:
    parts = "".join(f"<part name='body'>{body}</part>") + "".join(
        f"<part name='back-{k}'>{''.join(v)}</part>" for k, v in back.items())
    return etree.fromstring(f"<whole xmlns:xlink='http://www.w3.org/1999/xlink'>{parts}</whole>")


class Cleared(unittest.TestCase):
    def setUp(self):
        C.clear()
        C._LOGGED.clear()

    def tearDown(self):
        C.clear()


class SourceRegions(Cleared):
    def test_the_appendix_start_of_each_layout(self):
        for name in ("appendix_cmd.tex", "appendices_env.tex", "backmatter_then_appendix.tex"):
            tex = (FIX / name).read_text(encoding="utf-8")
            at = appendix_start(tex, tex.index(r"\begin{document}"))
            self.assertIsNotNone(at, name)
            self.assertRegex(tex[at:], r"^\\appendix|^\\begin\{appendices\}")

    def test_source_regions_follow_the_appendix_start(self):
        c = source_counters((FIX / "appendix_cmd.tex").read_text(encoding="utf-8"))
        self.assertEqual(c.figure_regions, ["body", "appendix", "appendix"])
        self.assertEqual(c.table_regions, ["body", "appendix", "appendix"])
        self.assertEqual(c.figure_numbers, ["1", "1", "2"])          # \setcounter{figure}{0} after \appendix
        c = source_counters((FIX / "appendices_env.tex").read_text(encoding="utf-8"))
        self.assertEqual((c.figure_regions, c.figure_numbers), (["body", "appendix", "appendix"], ["1", "1", "2"]))
        self.assertEqual(c.table_regions, ["appendix"])
        c = source_counters((FIX / "backmatter_then_appendix.tex").read_text(encoding="utf-8"))
        self.assertEqual((c.figure_regions, c.table_regions), (["body", "appendix"], ["appendix"]))

    def test_the_region_plan_of_each_layout_from_the_source_alone(self):
        # a dotted prefix is read by code; the dotless A1 / S1 is left to the verified row (or the links model)
        from src.float_counters import _thefloat_plan_source
        for name, kind, plan in (("appendix_cmd.tex", "figure", "unknown"), ("appendix_cmd.tex", "table", "unknown"),
                                 ("appendices_env.tex", "figure", "unknown"),
                                 ("backmatter_then_appendix.tex", "figure", ("prefix", "B"))):
            tex = (FIX / name).read_text(encoding="utf-8")
            self.assertEqual(_thefloat_plan_source(tex, kind, "body"), "default", name)
            self.assertEqual(_thefloat_plan_source(tex, kind, "appendix"), plan, name)


@unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
class Containers(Cleared):
    def test_appendix_floats_are_in_the_app_not_in_a_body_section(self):
        _tex, body, r = walk_paper("appendix_cmd.tex", [("section", "1"), ("section", "2"), ("appendix", "A"),
                                                        ("appendix", "A.1"), ("appendix", "B")], ["(1)", "(A.1)"])
        root = tree(body, {"app": r.back_app})
        self.assertEqual([e.get("id") for e in root.xpath("//part[@name='body']//fig | //part[@name='body']//table-wrap")], ["fig1", "tab1"])
        in_app = root.xpath("//part[@name='back-app']//fig | //part[@name='back-app']//table-wrap")
        self.assertEqual(sorted(e.get("id") for e in in_app), ["fig2", "fig3", "tab2", "tab3"])
        for e in in_app:
            self.assertIn("app", ancestors(e))
        self.assertEqual(ancestors(root.xpath("//fig[@id='fig2']")[0])[:2], ["app", "part"])         # directly under the appendix
        self.assertEqual(ancestors(root.xpath("//fig[@id='fig3']")[0])[:3], ["sec", "app", "part"])  # a subsection: <sec> in <app>
        self.assertEqual(len(root.xpath("//app//app")), 0)                                       # an <app> never nests
        self.assertEqual(len(root.xpath("//part[@name='body']//app")), 0)

    def test_the_appendix_equation_keeps_its_tag(self):
        _tex, body, r = walk_paper("appendix_cmd.tex", [("section", "1"), ("section", "2"), ("appendix", "A"),
                                                        ("appendix", "A.1"), ("appendix", "B")], ["(1)", "(A.1)"])
        root = tree(body, {"app": r.back_app})
        labs = [(e.getparent().get("id") or "", e.text) for e in root.xpath("//disp-formula/label")]
        self.assertEqual([t for _p, t in labs], ["(1)", "(A.1)"])
        self.assertEqual(len(root.xpath("//part[@name='back-app']//disp-formula")), 1)

    def test_the_appendices_environment(self):
        _tex, body, r = walk_paper("appendices_env.tex", [("section", "1"), ("appendix", "A"), ("appendix", "B")])
        root = tree(body, {"app": r.back_app})
        self.assertEqual([e.get("id") for e in root.xpath("//part[@name='body']//fig")], ["fig1"])
        self.assertEqual(sorted(e.get("id") for e in root.xpath("//app//fig | //app//table-wrap")), ["fig2", "fig3", "tab1"])
        self.assertEqual(len(r.back_app), 2)

    def test_back_matter_then_appendix(self):
        _tex, body, r = walk_paper("backmatter_then_appendix.tex", [("section", "1"), ("ack", ""), ("appendix", "A")])
        root = tree(body, {"ack": r.back_ack, "app": r.back_app})
        self.assertEqual(len(r.back_ack), 1)
        self.assertEqual(len(root.xpath("//ack//fig | //ack//table-wrap")), 0)
        self.assertEqual(sorted(e.get("id") for e in root.xpath("//app//fig | //app//table-wrap")), ["fig2", "tab1"])
        self.assertEqual([e.get("id") for e in root.xpath("//part[@name='body']//fig")], ["fig1"])


@unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
class Linking(Cleared):
    def check(self, name, heads, eq_tags=()):
        flat, body, r = walk_paper(name, heads, list(eq_tags))
        return flat, body, {"app": r.back_app, **({"ack": r.back_ack} if r.back_ack else {})}

    def test_a_dotless_appendix_prefix_is_numbered_by_code(self):           # A1, A2 (appendix_cmd.tex)
        flat, body, back = self.check("appendix_cmd.tex", [("section", "1"), ("section", "2"), ("appendix", "A"),
                                                           ("appendix", "A.1"), ("appendix", "B")], ["(1)", "(A.1)"])
        C.set_rows(rows(r"\arabic{figure}", r"A\arabic{figure}") + rows(r"\arabic{table}", r"A\arabic{table}", "table"), [])
        data, out, back_out, asked = run_links(flat, body, back)
        self.assertEqual(asked, [])
        self.assertEqual(data["figure_numbers"], {"fig1": "1", "fig2": "A1", "fig3": "A2"})
        self.assertEqual(data["table_numbers"], {"tab1": "1", "tab2": "A1", "tab3": "A2"})
        self.assertEqual(data["float_numbering"]["appendix_prints_differently"]["figure"]["decided_by"], "code")
        labels = re.findall(r"<label>((?:Figure|Table) [A-Z0-9.]+)</label>", out + "".join(back_out["app"]))
        self.assertEqual(sorted(labels), ["Figure 1", "Figure A1", "Figure A2", "Table 1", "Table A1", "Table A2"])

    def test_hand_typed_mentions_are_linked_to_their_floats(self):
        flat, body, back = self.check("appendix_cmd.tex", [("section", "1"), ("section", "2"), ("appendix", "A"),
                                                           ("appendix", "A.1"), ("appendix", "B")], ["(1)", "(A.1)"])
        C.set_rows(rows(r"\arabic{figure}", r"A\arabic{figure}") + rows(r"\arabic{table}", r"A\arabic{table}", "table"), [])
        data, out, _back_out, _ = run_links(flat, body, back)
        refs = {(x.get("ref-type"), x.get("rid"), x.text) for x in parse_out(out).iter("xref")}
        self.assertIn(("fig", "fig1", "1"), refs)         # "Figure 1"
        self.assertIn(("fig", "fig2", "A1"), refs)        # "Figure A1"
        self.assertIn(("table", "tab1", "1"), refs)
        self.assertIn(("table", "tab2", "A1"), refs)      # "Table A1"
        self.assertIn(("disp-formula", "disp0002", "(A.1)"), refs)   # "Eq. (A.1)": a letter-prefixed number is an equation number

    def test_the_supplement_prefix_of_the_appendices_environment_is_S1(self):
        flat, body, back = self.check("appendices_env.tex", [("section", "1"), ("appendix", "A"), ("appendix", "B")])
        C.set_rows(rows(r"\arabic{figure}", r"S\arabic{figure}"), [])
        data, out, back_out, asked = run_links(flat, body, back)
        self.assertEqual(asked, [])
        self.assertEqual(data["figure_numbers"], {"fig1": "1", "fig2": "S1", "fig3": "S2"})
        refs = {(x.get("ref-type"), x.get("rid"), x.text) for x in parse_out(out).iter("xref")}
        self.assertIn(("fig", "fig1", "1"), refs)
        self.assertIn(("fig", "fig2", "S1"), refs)        # "Figure S1" in the body text

    def test_back_matter_then_appendix_keeps_the_dotted_prefix(self):
        flat, body, back = self.check("backmatter_then_appendix.tex", [("section", "1"), ("ack", ""), ("appendix", "A")])
        C.set_rows(rows(r"\arabic{figure}", r"B.\arabic{figure}"), [])
        data, out, _b, asked = run_links(flat, body, back)
        self.assertEqual(asked, [])
        self.assertEqual(data["figure_numbers"], {"fig1": "1", "fig2": "B.1"})
        refs = {(x.get("ref-type"), x.get("rid"), x.text) for x in parse_out(out).iter("xref")}
        self.assertIn(("fig", "fig2", "B.1"), refs)

    def test_without_a_verified_row_the_model_decides_and_nothing_is_guessed(self):
        flat, body, back = self.check("appendix_cmd.tex", [("section", "1"), ("section", "2"), ("appendix", "A"),
                                                           ("appendix", "A.1"), ("appendix", "B")], ["(1)", "(A.1)"])
        data, _out, _b, asked = run_links(flat, body, back)         # no counters rows: `A\arabic{figure}` after the first float
        self.assertEqual(data["figure_numbers"], {})                 # --no-model: unnumbered, never 1..n
        self.assertNotIn("appendix_prints_differently", data["float_numbering"])
        # and with the model it is asked once and its numbers are kept
        data, _out, _b, asked = run_links(flat, body, back, no_model=False,
                                          model_reply={"fig1": "1", "fig2": "A1", "fig3": "A2"})
        self.assertEqual(len(asked), 1)
        self.assertEqual(data["figure_numbers"], {"fig1": "1", "fig2": "A1", "fig3": "A2"})

    def test_a_region_row_that_code_cannot_link_is_left_to_the_model(self):
        flat, body, back = self.check("appendices_env.tex", [("section", "1"), ("appendix", "A"), ("appendix", "B")])
        C.set_rows(rows(r"\arabic{figure}", r"\Roman{figure}"), [])
        data, _out, _b, _asked = run_links(flat, body, back)
        self.assertEqual(data["figure_numbers"], {})
        self.assertIn("links model", data["float_numbering"]["appendix_prints_differently"]["figure"]["decided_by"])

    def test_the_xml_and_the_source_must_agree_on_the_appendix_floats(self):
        # the structure stage called the appendix a plain section: the XML has no <app>, the source's region says appendix
        flat, body, r = walk_paper("appendix_cmd.tex", [("section", "1"), ("section", "2"), ("section", "A"),
                                                        ("section", "A.1"), ("section", "B")], ["(1)", "(A.1)"])
        C.set_rows(rows(r"\arabic{figure}", r"A\arabic{figure}"), [])
        data, _out, _b, _ = run_links(flat, body, {})
        self.assertEqual(r.back_app, [])
        self.assertEqual(data["figure_numbers"], {"fig1": "1", "fig2": "A1", "fig3": "A2"})   # regions from the source, counts agree


class AppendicesEnd(Cleared):
    r"""`\end{appendices}` (the appendix package) ends the appendix region (REVIEW section 13, b7): the floats after it are
    body floats again, in the source counters, the float plans, the walker's containers, links and the equation format."""
    HEADS = [("section", "1"), ("appendix", "A"), ("appendix", "B"), ("section", "2")]

    def tex(self):
        return (FIX / "appendices_end.tex").read_text(encoding="utf-8")

    def test_pandoc_gets_the_environment_opened_with_a_marker_at_its_end(self):
        from src.latexfix import APPENDICES_END_MARK
        t = "a\\begin{appendices}\\section{A} x\\end{appendices}\\section{B}"
        out = appendices_env(t)
        self.assertEqual(out, "a\\section{A} x\n\n" + APPENDICES_END_MARK + "\n\n\\section{B}")
        self.assertIs(appendices_env("no environment here"), "no environment here")
        self.assertIs(appendices_env("\\appendix and \\begin{appendix}x\\end{appendix}"), "\\appendix and \\begin{appendix}x\\end{appendix}")

    def test_the_end_of_the_environment(self):
        from src.texutil import appendices_end
        t = r"a\begin{appendices}b\begin{appendices}c\end{appendices}d\end{appendices}e"
        at = t.index(r"\begin{appendices}")
        self.assertEqual(appendices_end(t, at), t.rindex(r"\end{appendices}"))      # nested ones pair up
        self.assertIsNone(appendices_end(t, None))
        self.assertIsNone(appendices_end(r"\appendix text", 0))                       # \appendix has no end
        self.assertIsNone(appendices_end(r"\begin{appendices} never closed", 0))

    def test_source_regions_end_with_the_environment(self):
        c = source_counters(self.tex())
        self.assertEqual(c.figure_regions, ["body", "appendix", "appendix", "body"])
        self.assertEqual(c.figure_numbers, ["1", "1", "2", "3"])   # \setcounter is global: the counter goes on after the group

    def test_the_plans_of_the_two_regions(self):
        from src.float_counters import _thefloat_plan_source
        self.assertEqual(_thefloat_plan_source(self.tex(), "figure", "body"), "default")
        self.assertEqual(_thefloat_plan_source(self.tex(), "figure", "appendix"), "unknown")   # the dotless S1: a verified row's
        # a setting made after the environment belongs to the body again (and a late one defers); inside it never does
        late = self.tex().replace(r"\end{appendices}", r"\end{appendices}\renewcommand{\thefigure}{Z.\arabic{figure}}")
        self.assertEqual(_thefloat_plan_source(late, "figure", "body"), "unknown")
        inside = self.tex().replace(r"\setcounter{figure}{0}", r"\renewcommand{\thefigure}{Z.\arabic{figure}}")
        self.assertEqual(_thefloat_plan_source(inside, "figure", "body"), "default")
        self.assertEqual(_thefloat_plan_source(inside, "figure", "appendix"), ("prefix", "Z"))

    @unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
    def test_the_walker_puts_the_floats_after_the_environment_in_the_body(self):
        _tex, body, r = walk_paper("appendices_end.tex", self.HEADS, keep_env=True)
        root = tree(body, {"app": r.back_app, "sec": r.back_sec})
        self.assertEqual(len(r.back_app), 2)
        self.assertEqual(r.back_sec, [])                      # not a post-appendix declaration: the body goes on
        self.assertEqual([e.get("id") for e in root.xpath("//part[@name='body']//fig")], ["fig1", "fig4"])
        self.assertEqual(sorted(e.get("id") for e in root.xpath("//app//fig")), ["fig2", "fig3"])
        self.assertEqual([t.text for t in root.xpath("//part[@name='body']/sec/title")], ["Introduction", "Discussion"])

    @unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
    def test_the_walker_reads_the_environment_as_it_read_the_stripped_one(self):
        # pandoc (raw_tex) keeps the whole environment as one raw block: latexfix.appendices_env opens it, the containers
        # are those of the stub that removes the markers
        for keep in (False, True):
            _tex, body, r = walk_paper("appendices_env.tex", [("section", "1"), ("appendix", "A"), ("appendix", "B")], keep_env=keep)
            root = tree(body, {"app": r.back_app})
            self.assertEqual([e.get("id") for e in root.xpath("//part[@name='body']//fig")], ["fig1"], keep)
            self.assertEqual(sorted(e.get("id") for e in root.xpath("//app//fig | //app//table-wrap")), ["fig2", "fig3", "tab1"], keep)
        _tex, body, r = walk_paper("appendix_cmd.tex", [("section", "1"), ("section", "2"), ("appendix", "A"), ("appendix", "A.1"),
                                                        ("appendix", "B")], ["(1)", "(A.1)"])
        self.assertEqual(len(r.back_app), 2)                    # \appendix has no end: unchanged

    @unittest.skipUnless(HAVE_PANDOC, "pandoc not installed")
    def test_links_numbers_each_region_by_its_plan(self):
        flat, body, r = walk_paper("appendices_end.tex", self.HEADS, keep_env=True)
        C.set_rows(rows(r"\arabic{figure}", r"S\arabic{figure}"), [])
        data, out, _b, asked = run_links(flat, body, {"app": r.back_app})
        self.assertEqual(asked, [])
        self.assertEqual(data["figure_numbers"], {"fig1": "1", "fig2": "S1", "fig3": "S2", "fig4": "3"})
        self.assertEqual(data["float_numbering"]["appendix_prints_differently"]["figure"]["decided_by"], "code")
        refs = {(x.get("ref-type"), x.get("rid"), x.text) for x in parse_out(out).iter("xref")}
        self.assertIn(("fig", "fig2", "S1"), refs)              # "Figure S1" in the introduction
        self.assertIn(("fig", "fig4", "3"), refs)               # "Figure 3": after the appendices, a body number again

    def test_the_equation_format_follows_the_region(self):
        import normalize
        C.set_rows([{"counter": "equation", "region": "body", "format": r"\arabic{equation}", "reset_by": []},
                    {"counter": "equation", "region": "appendix", "format": r"A.\arabic{equation}", "reset_by": []}], [])
        t = normalize.Tokens()
        t.use_counters()
        self.assertEqual(t.eq_number(1), "1")
        t.track(r"\begin{appendices}\section{A}")
        self.assertEqual(t.eq_number(1), "A.1")
        t.track(r"x\end{appendices}\section{After}")
        self.assertEqual(t.eq_number(1), "1")                   # the environment ended: the body's format again
        t.track(r"\appendix")
        self.assertEqual(t.eq_number(1), "A.1")                 # \appendix has no end

    def test_the_counters_digest_measures_each_region_without_the_other(self):
        import digest_counters as D
        ev = lambda pos, fmt: D.Event(pos=pos, counter="figure", op="the", fmt=fmt, text=f"at {pos}")   # noqa: E731
        try:
            events = [ev(10, r"\arabic{figure}"), ev(30, r"S\arabic{figure}"), ev(60, r"Z\arabic{figure}")]
        except TypeError:
            self.skipTest("Event signature changed")
        body = D.apply_events("figure", "body", events, app_pos=20, title_pos=None, app_end=50)
        app = D.apply_events("figure", "appendix", events, app_pos=20, title_pos=None, app_end=50)
        self.assertEqual((body.fmt, app.fmt), (r"Z\arabic{figure}", r"S\arabic{figure}"))


class Static(Cleared):
    def test_the_static_reading_leaves_a_dotless_prefix_to_the_verified_row(self):
        from src.float_counters import thefloat_plan
        doc = r"\renewcommand\thefigure{S\arabic{figure}}\begin{document}\begin{figure}\caption{x}\end{figure}\end{document}"
        self.assertEqual(thefloat_plan(doc, "figure"), "unknown")
        self.assertEqual(thefloat_plan(doc.replace("S\\arabic", "S.\\arabic"), "figure"), ("prefix", "S"))
        C.set_rows(rows(r"S\arabic{figure}", r"S\arabic{figure}"), [])           # the same in both regions: one plan
        self.assertEqual(thefloat_plan(doc, "figure"), ("prefix", "S", ""))       # the row adds what code leaves open

    def test_a_verified_dotless_row(self):
        C.set_rows(rows(r"\arabic{figure}", r"S\arabic{figure}"), [])
        self.assertEqual(C.float_plans("figure"), {"body": "arabic", "appendix": ("prefix", "S", "")})
        C.set_rows([{"counter": "figure", "region": "body", "format": r"S\arabic{figure}", "reset_by": ["section"]}], [])
        self.assertEqual(C.float_plan("figure"), "unknown")          # a reset without a heading prefix: not a number code can link

    def test_the_prefix_numbers_join_with_their_separator(self):
        items = [etree.fromstring(f"<fig id='f{i}'/>") for i in (1, 2)]
        self.assertEqual(links.prefix_float_numbers(items, "S", ["1", "2"]), {"f1": "S.1", "f2": "S.2"})
        self.assertEqual(links.prefix_float_numbers(items, "S", ["1", "2"], ""), {"f1": "S1", "f2": "S2"})
        self.assertIsNone(links.prefix_float_numbers(items, "S", ["1"], ""))

    def test_an_equation_number_with_a_letter_prefix_is_an_equation_mention(self):
        for text, nums in (("see (A.1) and (S2).", ["A.1", "S2"]), ("see (3.2a) and (4)", ["3.2a", "4"]), ("the (A) case", []),
                           ("in (B1)", ["B1"])):
            self.assertEqual([m.group(1) for m in links.EQ_RE.finditer(text)], nums, text)


@unittest.skipUnless(os.environ.get("LATEX_JATS_DOCKER_TESTS") == "1" and shutil.which("docker") and shutil.which("pdftotext"),
                     "set LATEX_JATS_DOCKER_TESTS=1 (the latex-jats-tex Docker image and pdftotext) to compile the fixture")
class AppendicesEndDockerProof(unittest.TestCase):
    def test_the_counter_after_end_appendices_is_arabic_and_goes_on(self):
        """LaTeX itself: S1, S2 inside `appendices`, then Figure 3 (the group ended, \\thefigure is arabic, \\setcounter is global)."""
        doc = ("\\documentclass{article}\\usepackage[toc,page]{appendix}\\usepackage{graphicx}\\begin{document}\n"
               "\\section{Body}\\begin{figure}[h]\\fbox{a}\\caption{Body fig words}\\end{figure}\n"
               "\\begin{appendices}\\renewcommand{\\thefigure}{S\\arabic{figure}}\\setcounter{figure}{0}\n"
               "\\section{One}\\begin{figure}[h]\\fbox{b}\\caption{First appendix fig words}\\end{figure}\n"
               "\\section{Two}\\begin{figure}[h]\\fbox{c}\\caption{Second appendix fig words}\\end{figure}\n"
               "\\end{appendices}\n\\section{After}\\begin{figure}[h]\\fbox{d}\\caption{After fig words}\\end{figure}\\end{document}\n")
        tmp = Path(tempfile.mkdtemp())
        try:
            (tmp / "t.tex").write_text(doc, encoding="utf-8")
            subprocess.run(["docker", "run", "--rm", "--network", "none", "-v", f"{tmp}:/work", "-w", "/work", _tex_image(), "sh", "-c",
                            "pdflatex -interaction=nonstopmode t.tex >/dev/null; pdflatex -interaction=nonstopmode t.tex >/dev/null"],
                           capture_output=True, timeout=300)
            text = re.sub(r"\s+", " ", subprocess.run(["pdftotext", str(tmp / "t.pdf"), "-"], capture_output=True, text=True).stdout)
            self.assertEqual(re.findall(r"Figure (S?\d+):", text), ["1", "S1", "S2", "3"], text)
            region = source_counters(doc)
            self.assertEqual(list(region.figure_regions), ["body", "appendix", "appendix", "body"])
        finally:
            shutil.rmtree(tmp)


if __name__ == "__main__":
    unittest.main()


class AppendicesEnvironmentOrder(unittest.TestCase):
    """Found on the first paid simappend run: fidelity read the source in file order, but the XML holds the appendix
    (`\\begin{appendices}`) in <back>, after the body: order, graphics and sec_membership failed on a paper that is right."""

    FLAT = ("\\documentclass{article}\\begin{document}\n\\section{One}\nWords one.\n"
            "\\begin{appendices}\n\\section{Extra}\nAppendix words.\\includegraphics{app}\n\\end{appendices}\n"
            "\\section{Two}\nWords two.\\includegraphics{two}\n\\begin{thebibliography}{1}\\bibitem{a} A.\\end{thebibliography}\n"
            "\\end{document}")

    def test_appendices_last(self):
        from src.texutil import appendices_last
        out = appendices_last(self.FLAT)
        self.assertLess(out.index("Words two."), out.index("Appendix words."))
        self.assertLess(out.index("Appendix words."), out.index("\\begin{thebibliography}"))
        self.assertEqual(sorted(out.split()), sorted((self.FLAT + "\n").split()))   # nothing lost or duplicated
        plain = "\\begin{document}\\section{One}\\begin{appendices}\\section{Extra}\\end{appendices}\\end{document}"
        self.assertEqual(appendices_last(plain), plain)          # nothing after it: already last
        self.assertEqual(appendices_last("\\begin{document}x\\end{document}"), "\\begin{document}x\\end{document}")

    def test_titles_after_the_end_are_body_again(self):
        from src import integrity
        self.assertEqual(integrity.body_again_titles(self.FLAT), {"two"})
        structure = {"headings": [{"title": "One", "level": 1, "role": "section"}, {"title": "Extra", "level": 1, "role": "appendix"},
                                  {"title": "Two", "level": 1, "role": "section"}]}
        streams = [e["stream"] for e in integrity._expected_headings(structure, {"two"})[0]]
        self.assertEqual(streams, ["body", "back-app", "body"])
        self.assertEqual([e["stream"] for e in integrity._expected_headings(structure)[0]], ["body", "back-app", "back-sec"])
