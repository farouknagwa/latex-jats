"""Figure / table numbering follows LaTeX's counters (src/float_counters.py, links.counted_floats).

Regressions: 1406.2661 and 2005.14165 (G.*, H.*) gave "Table N" to tabulars placed inside
figure environments; 1512.03385 and 2005.14165 (Table 6.2/6.3) to a bare tabular without a
caption, shifting every later table; 2005.14165 Figure H.2 is a \\captionof{figure} on a
minipage inside another figure, so the later H figures were one short."""
import json
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lxml import etree  # noqa: E402

import links  # noqa: E402
import validate  # noqa: E402
from src.float_counters import caption_words, match_caption, source_counters, thefloat_plan  # noqa: E402

DOC = r"""\documentclass{article}
\newcommand{\x}{\caption{Not in the document body}}
\begin{document}
\begin{table}\caption{Parzen window based estimates}\begin{tabular}{c}a\end{tabular}\end{table}
\begin{tabular}{c}bare tabular in the text\end{tabular}
\begin{figure}\begin{tabular}{c}\includegraphics{a}\end{tabular}\caption{Visualization of samples from the model}\end{figure}
\begin{table}\caption{}\begin{tabular}{c}empty caption still counts\end{tabular}\end{table}
\begin{table}\caption*{Unnumbered caption is not counted}\end{table}
% \begin{table}\caption{Commented out table caption here}\end{table}
\begin{longtable}{c} no caption but numbered \end{longtable}
\begin{longtable*}{c} not numbered \end{longtable*}
\begin{figure}
  \begin{minipage}{.5\linewidth}\includegraphics{s}\captionof{figure}{Results for SAT task}\end{minipage}
  \begin{subfigure}{.5\linewidth}\includegraphics{t}\caption{Sub caption of a panel}\end{subfigure}
  \caption{All results for all Winograd tasks}
\end{figure}
\begin{figure}\begin{tabular}{c}x\end{tabular}\captionof{table}{Challenges in generative modeling}\end{figure}
\end{document}
"""


class SourceCounters(unittest.TestCase):
    def setUp(self):
        self.c = source_counters(DOC)

    def test_counts(self):
        # tables: Parzen, \caption{}, longtable, \captionof{table}; figures: samples, SAT, Winograd
        self.assertEqual(self.c.table_steps, 4)
        self.assertEqual(self.c.figure_steps, 3)

    def test_kinds(self):
        kinds = {" ".join(c.words[:3]): (c.kind, c.counted) for c in self.c.captions if c.words}
        self.assertEqual(kinds["results for sat"], ("figure", True))
        self.assertEqual(kinds["sub caption of"], ("sub", False))
        self.assertEqual(kinds["unnumbered caption is"], ("table", False))
        self.assertEqual(kinds["challenges in generative"], ("table", True))
        self.assertNotIn("commented out table", kinds)
        self.assertNotIn("not in the", kinds)

    def test_match_caption(self):
        m = match_caption(self.c, "Figure: Results for SAT task.")
        self.assertEqual((m.kind, m.counted), ("figure", True))
        self.assertIsNone(match_caption(self.c, "Pre-training Steps vs. Accuracy"))  # an axis label
        self.assertIsNone(match_caption(self.c, "Too short"))
        self.assertEqual(caption_words("Table: Results $x^2$ \\textbf{bold} caption"), ["results", "bold", "caption"])


def article(body: str):
    return etree.fromstring(f"<article><body>{body}</body></article>")


def tw(i, cap=None):
    c = f"<caption><p>{cap}</p></caption>" if cap else ""
    return f"<table-wrap id='tab{i}'>{c}<table><tbody><tr><td>x</td></tr></tbody></table></table-wrap>"


def floats(root):
    figs = [f for f in root.iter("fig", "fig-group") if not links.in_figure(f)]
    return figs, list(root.iter("table-wrap"))


def ids(items):
    return [e.get("id") for e in items]


class CountedFloats(unittest.TestCase):
    def test_tables_in_figures_and_bare_tabulars_take_no_number(self):
        src = (r"\begin{document}\begin{figure}\begin{tabular}{c}x\end{tabular}\caption{Samples from the model here}\end{figure}"
               r"\begin{table}\caption{Parzen window based estimates}\end{table}\begin{tabular}{c}bare\end{tabular}"
               r"\begin{table}\caption{Challenges in generative modeling}\end{table}\end{document}")
        root = article(f"<fig id='fig1'><caption><p>Samples from the model here</p></caption>{tw(1)}</fig>"
                       f"{tw(2, 'Parzen window based estimates')}{tw(3)}{tw(4, 'Challenges in generative modeling')}")
        figs, tables = floats(root)
        fig_items, tab_items, report = links.counted_floats(figs, tables, source_counters(src))
        self.assertEqual(ids(tab_items), ["tab2", "tab4"])
        self.assertEqual(ids(fig_items), ["fig1"])
        self.assertEqual(report["unnumbered_tables"], ["tab1", "tab3"])

    def test_uncaptioned_tables_count_when_the_source_numbers_them(self):
        # \caption{} and longtable step the counter (2001.08361, 2203.02155)
        src = (r"\begin{document}\begin{table}\caption{First table of results here}\end{table}"
               r"\begin{table}\caption{}\end{table}\begin{longtable}{c}x\end{longtable}\end{document}")
        root = article(tw(1, "First table of results here") + tw(2) + tw(3))
        _, tab_items, report = links.counted_floats(*floats(root), source_counters(src))
        self.assertEqual(ids(tab_items), ["tab1", "tab2", "tab3"])
        self.assertEqual(report["tables"], "every table outside figures")

    def test_fallback_numbers_everything(self):
        root = article(tw(1, "First table of results here") + tw(2))
        _, tab_items, report = links.counted_floats(*floats(root), source_counters(r"\begin{document}\end{document}"))
        self.assertEqual(ids(tab_items), ["tab1", "tab2"])
        self.assertTrue(report["tables"].startswith("fallback"))

    def test_captionof_figure_inside_a_figure_is_a_figure(self):
        # 2005.14165 H.2: the converter leaves the minipage caption as a second <caption> of the figure
        src = (r"\begin{document}\begin{figure}\caption{All results for all Cloze tasks}\end{figure}"
               r"\begin{figure}\begin{minipage}{1cm}\captionof{figure}{Results for SAT task}\end{minipage}"
               r"\caption{All results for all Winograd tasks}\end{figure}"
               r"\begin{figure}\caption{All results for all QA tasks}\end{figure}\end{document}")
        root = article("<fig id='fig1'><caption><p>All results for all Cloze tasks</p></caption></fig>"
                       "<fig id='fig2'><caption><p>All results for all Winograd tasks</p></caption>"
                       f"{tw(1)}<caption><p><bold>Figure:</bold> Results for SAT task.</p></caption>{tw(2)}</fig>"
                       "<fig id='fig3'><caption><p>All results for all QA tasks</p></caption></fig>")
        fig_items, tab_items, _ = links.counted_floats(*floats(root), source_counters(src))
        self.assertEqual(ids(fig_items), ["fig1", "tab1", "fig2", "fig3"])  # SAT comes before Winograd
        self.assertEqual(tab_items, [])

    def test_inner_figure_ignored_when_counts_disagree(self):
        src = r"\begin{document}\captionof{figure}{Results for SAT task}\end{document}"
        root = article(f"<fig id='fig1'><caption><p>Something else entirely here</p></caption>{tw(1, 'Results for SAT task')}</fig>"
                       "<fig id='fig2'><caption><p>One more figure here</p></caption></fig>")
        fig_items, _, report = links.counted_floats(*floats(root), source_counters(src))
        self.assertEqual(ids(fig_items), ["fig1", "fig2"])
        self.assertEqual(report["figures"], "every figure float")

    def test_strip_kind_prefix(self):
        el = etree.fromstring("<table-wrap><caption><p><bold>Figure:</bold> Results for SAT task.</p></caption></table-wrap>")
        links.strip_kind_prefix(el)
        self.assertEqual("".join(el.find("caption").itertext()), "Results for SAT task.")

    def test_setcounter_addtocounter_stepcounter_tracked_deterministically(self):
        src = (
            r"\begin{document}\begin{table}\caption{First table}\end{table}"
            r"\addtocounter{table}{1}\begin{table}\caption{Third table}\end{table}"
            r"\setcounter{figure}{4}\begin{figure}\caption{Fifth figure}\end{figure}"
            r"\stepcounter{figure}\begin{figure}\caption{Seventh figure}\end{figure}\end{document}"
        )
        sc = source_counters(src)
        self.assertEqual(sc.table_numbers, ["1", "3"])
        self.assertEqual(sc.figure_numbers, ["5", "7"])


class TheFloatFormat(unittest.TestCase):
    def test_plan_family(self):
        self.assertEqual(thefloat_plan("", "figure"), "default")
        self.assertEqual(thefloat_plan(r"\renewcommand{\thefigure}{\arabic{figure}}", "figure"), "arabic")
        self.assertEqual(
            thefloat_plan(r"\renewcommand{\thefigure}{\thesection.\arabic{figure}}", "figure"),
            ("section", "thesection", False),
        )
        self.assertEqual(
            thefloat_plan(r"\renewcommand{\thefigure}{\arabic{section}.\arabic{figure}}", "figure"),
            ("section", "arabic", False),
        )
        self.assertEqual(thefloat_plan(r"\renewcommand{\thefigure}{B.\arabic{figure}}", "figure"), ("prefix", "B"))
        self.assertEqual(thefloat_plan(r"\renewcommand{\thetable}{S\arabic{table}}", "table"), "unknown")
        self.assertEqual(thefloat_plan(r"\renewcommand{\thefigure}{\Alph{figure}}", "figure"), "unknown")
        self.assertEqual(thefloat_plan(r"\numberwithin{figure}{section}", "figure"), ("section", "thesection", True))
        self.assertEqual(thefloat_plan(r"\numberwithin{figure}{chapter}", "figure"), "unknown")
        self.assertEqual(thefloat_plan(r"\counterwithin{table}{section}", "table"), ("section", "thesection", True))

    def test_last_event_wins(self):
        # the reset from \numberwithin stays: 1, 2, 1, 2 is not a number code can link
        src = r"\numberwithin{figure}{section}\renewcommand{\thefigure}{\arabic{figure}}"
        self.assertEqual(thefloat_plan(src, "figure"), "unknown")
        src = r"\renewcommand{\thefigure}{\arabic{figure}}\numberwithin{figure}{section}"
        self.assertEqual(thefloat_plan(src, "figure"), ("section", "thesection", True))

    def test_comment_ignored(self):
        src = "% \\renewcommand{\\thefigure}{\\Alph{figure}}\n\\renewcommand{\\thefigure}{\\arabic{figure}}"
        self.assertEqual(thefloat_plan(src, "figure"), "arabic")

    def test_section_prefix_from_thefigure(self):
        root = article(
            "<sec id='s1'><label>1</label><fig id='f1'/></sec>"
            "<sec id='s3'><label>3</label><fig id='f2'/><fig id='f3'/></sec>"
        )
        figs = [f for f in root.iter("fig")]
        src = r"\numberwithin{figure}{section}\renewcommand{\thefigure}{\thesection.\arabic{figure}}"
        self.assertEqual(
            links.within_section_numbers(figs, "figure", src),
            {"f1": "1.1", "f2": "3.1", "f3": "3.2"},
        )

    def test_arabic_section_needs_digit_label(self):
        root = article("<sec id='s1'><label>II</label><fig id='f1'/></sec>")
        figs = list(root.iter("fig"))
        src = r"\counterwithin*{figure}{section}\renewcommand{\thefigure}{\arabic{section}.\arabic{figure}}"
        self.assertIsNone(links.within_section_numbers(figs, "figure", src))
        root2 = article("<sec id='s1'><label>2</label><fig id='f1'/></sec>")
        self.assertEqual(
            links.within_section_numbers(list(root2.iter("fig")), "figure", src),
            {"f1": "2.1"},
        )

    def test_prefix_uses_source_counter(self):
        src = (
            r"\renewcommand{\thefigure}{B.\arabic{figure}}"
            r"\begin{document}\setcounter{figure}{0}"
            r"\begin{figure}\caption{First appendix figure here}\end{figure}"
            r"\begin{figure}\caption{Second appendix figure here}\end{figure}\end{document}"
        )
        root = article("<fig id='f1'/><fig id='f2'/>")
        figs = list(root.iter("fig"))
        sc = source_counters(src)
        self.assertEqual(sc.figure_numbers, ["1", "2"])
        self.assertEqual(
            links.prefix_float_numbers(figs, "B", sc.figure_numbers),
            {"f1": "B.1", "f2": "B.2"},
        )

    def test_unknown_stays_unmapped(self):
        root = article("<sec id='s1'><label>1</label><fig id='f1'/></sec>")
        src = r"\renewcommand{\thefigure}{\Alph{figure}}"
        self.assertEqual(thefloat_plan(src, "figure"), "unknown")
        self.assertIsNone(links.within_section_numbers(list(root.iter("fig")), "figure", src))


class FloatPlanReview1214(unittest.TestCase):
    """REVIEW_2026-12-14 N1-N3: code prints a float number only when it is sure of it."""

    SECS = ("<sec id='s1'><label>1</label><fig id='f1'/></sec>"
            "<sec id='s3'><label>3</label><fig id='f2'/><fig id='f3'/></sec>")

    def test_n1_prefix_without_reset_keeps_one_running_counter(self):
        figs = list(article(self.SECS).iter("fig"))
        src = r"\renewcommand{\thefigure}{\thesection.\arabic{figure}}"
        self.assertEqual(thefloat_plan(src, "figure"), ("section", "thesection", False))
        self.assertEqual(links.within_section_numbers(figs, "figure", src, ["1", "2", "3"]),
                         {"f1": "1.1", "f2": "3.2", "f3": "3.3"})
        for reset in (r"\numberwithin{figure}{section}", r"\counterwithin{figure}{section}",
                      r"\makeatletter\@addtoreset{figure}{section}\makeatother",
                      r"\usepackage{chngcntr}\counterwithin*{figure}{section}"):
            self.assertEqual(links.within_section_numbers(figs, "figure", reset + src, ["1", "2", "3"]),
                             {"f1": "1.1", "f2": "3.1", "f3": "3.2"}, reset)

    def test_n1_reset_without_prefix_or_by_other_counter_is_unknown(self):
        self.assertEqual(thefloat_plan(r"\counterwithin*{figure}{section}", "figure"), "unknown")
        self.assertEqual(thefloat_plan(r"\makeatletter\@addtoreset{table}{section}", "table"), "unknown")
        self.assertEqual(thefloat_plan(r"\numberwithin[\roman]{figure}{section}", "figure"), "unknown")
        self.assertEqual(thefloat_plan(r"\counterwithin{figure}{section}\counterwithout{figure}{section}",
                                       "figure"), "arabic")

    def test_n2_unsure_section_numbers_return_none(self):
        # teaser figure before section 1 under \numberwithin: printed 0.1, not ours to guess
        teaser = article("<fig id='f0'/>" + self.SECS)
        self.assertIsNone(links.within_section_numbers(list(teaser.iter("fig")), "figure",
                                                       r"\numberwithin{figure}{section}"))
        # appendix label "A" under \arabic{section}
        app = article("<sec id='s1'><label>1</label><fig id='f1'/></sec><app id='a'><label>A</label><fig id='f2'/></app>")
        src = r"\numberwithin{figure}{section}\renewcommand{\thefigure}{\arabic{section}.\arabic{figure}}"
        self.assertIsNone(links.within_section_numbers(list(app.iter("fig")), "figure", src))
        # B.\arabic{figure} with a source counter that does not match the floats: no 1..n
        figs = list(article("<fig id='f1'/><fig id='f2'/>").iter("fig"))
        self.assertIsNone(links.prefix_float_numbers(figs, "B", ["1"]))
        self.assertIsNone(links.code_float_numbers(figs, "figure", r"\renewcommand{\thefigure}{B.\arabic{figure}}", ["1"]))

    def test_n3_redefinition_after_first_float_is_positional(self):
        body = r"\begin{document}\begin{figure}\caption{Body figure one here}\end{figure}"
        src = body + r"\appendix\renewcommand\thefigure{A.\arabic{figure}}\begin{figure}\caption{Appendix one}\end{figure}\end{document}"
        self.assertEqual(thefloat_plan(src, "figure"), "unknown")
        # the same in the preamble applies to every figure
        pre = r"\renewcommand\thefigure{A.\arabic{figure}}" + body + r"\end{document}"
        self.assertEqual(thefloat_plan(pre, "figure"), ("prefix", "A"))
        # inside \renewcommand\appendix{..} or \AtBeginDocument{..}: not a global setting
        wrapped = r"\renewcommand\appendix{\setcounter{figure}{0}\renewcommand\thefigure{A.\arabic{figure}}}" + body
        self.assertEqual(thefloat_plan(wrapped, "figure"), "unknown")
        # a table-only change after the first figure does not touch figures
        tab = body + r"\renewcommand\thetable{B.\arabic{table}}\begin{table}\caption{T}\end{table}"
        self.assertEqual(thefloat_plan(tab, "figure"), "default")
        self.assertEqual(thefloat_plan(tab, "table"), ("prefix", "B"))
        self.assertEqual(thefloat_plan(r"\def\thefigure{S\arabic{figure}}", "figure"), "unknown")
        # a float environment inside a preamble definition is not the first float
        env = (r"\newenvironment{myfig}{\begin{figure}}{\end{figure}}\renewcommand\thefigure{S.\arabic{figure}}"
               + body + r"\end{document}")
        self.assertEqual(thefloat_plan(env, "figure"), ("prefix", "S"))


class LinksMainDefersToModel(unittest.TestCase):
    """N2/N3 through links.main: an unsure section / positional plan asks the model, never 1..n."""

    def run_links(self, flat: str, body: str, reply_numbers: dict):
        import tempfile
        from unittest import mock
        import src.llm as llm
        tmp = Path(tempfile.mkdtemp())

        def stage(pid, name, create=True):
            d = tmp / name
            d.mkdir(parents=True, exist_ok=True)
            return d
        stage("p", "body").joinpath("body.xml").write_text(body, encoding="utf-8")
        for name in ("front_parts.json", "back_parts.json"):
            stage("p", "body").joinpath(name).write_text("{}", encoding="utf-8")
        stage("p", "normalize").joinpath("tokens.json").write_text("{}", encoding="utf-8")
        stage("p", "references").joinpath("references.json").write_text(
            json.dumps({"refs": [], "cite_style": {"mode": "numeric"}}), encoding="utf-8")
        stage("p", "sources").joinpath("main_flat.tex").write_text(flat, encoding="utf-8")
        asked = []

        def fake_ask(*a, **k):
            asked.append(k["payload"])
            return links.LinksReply(figures=[links.FigLabel(fig_id=f, number=n) for f, n in reply_numbers.items()])
        with mock.patch.object(links, "stage_dir", stage), mock.patch.object(llm, "ask", fake_ask), \
                mock.patch.object(sys, "argv", ["links.py", "p"]):
            self.assertEqual(links.main(), 0)
        return asked, json.loads((tmp / "links" / "links.json").read_text())["figure_numbers"]

    def test_teaser_figure_under_numberwithin_goes_to_model(self):
        flat = (r"\numberwithin{figure}{section}\begin{document}"
                r"\begin{figure}\caption{Teaser figure before any section}\end{figure}"
                r"\section{Intro}\begin{figure}\caption{Intro figure in section one}\end{figure}\end{document}")
        body = ("<fig id='f0'><caption><p>Teaser figure before any section</p></caption></fig>"
                "<sec id='s1'><label>1</label><title>Intro</title>"
                "<fig id='f1'><caption><p>Intro figure in section one</p></caption></fig></sec>")
        asked, nums = self.run_links(flat, body, {"f0": "0.1", "f1": "1.1"})
        self.assertEqual(len(asked), 1)
        self.assertEqual(nums, {"f0": "0.1", "f1": "1.1"})

    def test_appendix_redefinition_goes_to_model(self):
        flat = (r"\begin{document}\section{Intro}\begin{figure}\caption{Body figure in section one}\end{figure}"
                r"\appendix\renewcommand\thefigure{A.\arabic{figure}}\setcounter{figure}{0}"
                r"\section{More}\begin{figure}\caption{Appendix figure in section A}\end{figure}\end{document}")
        body = ("<sec id='s1'><label>1</label><title>Intro</title>"
                "<fig id='f1'><caption><p>Body figure in section one</p></caption></fig></sec>"
                "<app id='a1'><label>A</label><title>More</title>"
                "<fig id='f2'><caption><p>Appendix figure in section A</p></caption></fig></app>")
        asked, nums = self.run_links(flat, body, {"f1": "1", "f2": "A.1"})
        self.assertEqual(len(asked), 1)
        self.assertIn(r"\appendix", asked[0])
        self.assertEqual(nums, {"f1": "1", "f2": "A.1"})

    def test_running_section_prefix_numbered_by_code(self):
        flat = (r"\renewcommand{\thefigure}{\thesection.\arabic{figure}}\begin{document}"
                r"\section{A}\begin{figure}\caption{First figure in section one}\end{figure}"
                r"\section{B}\begin{figure}\caption{Second figure in section two}\end{figure}\end{document}")
        body = ("<sec id='s1'><label>1</label><title>A</title>"
                "<fig id='f1'><caption><p>First figure in section one</p></caption></fig></sec>"
                "<sec id='s2'><label>2</label><title>B</title>"
                "<fig id='f2'><caption><p>Second figure in section two</p></caption></fig></sec>")
        asked, nums = self.run_links(flat, body, {})
        self.assertEqual(asked, [])
        self.assertEqual(nums, {"f1": "1.1", "f2": "2.2"})


def payload(*blocks):
    return "\n\n".join(f"[{bid}] errors:\n- DTD: some error\nXML:\n{xml}" for bid, xml in blocks)


class RelabelReply(unittest.TestCase):
    """validate.py reuses an earlier schema fix when only links.py's float labels changed."""

    OLD = ("<fig id=\"fig80\"><label>Figure H.2</label><caption><p>Winograd</p></caption>"
           "<table-wrap id=\"tab76\"><label>Table H.3</label><table><tbody/></table></table-wrap></fig>")
    NEW = ("<fig id=\"fig80\"><label>Figure H.3</label><caption><p>Winograd</p></caption>"
           "<table-wrap id=\"tab76\"><label>Figure H.2</label><table><tbody/></table></table-wrap></fig>")
    FIX = ("<fig id=\"fig80\"><label>Figure H.2</label><caption><p>Winograd</p></caption>"
           "<table-wrap id=\"tab76\"><label>Table H.3</label><table><tbody><tr><td/></tr></tbody></table></table-wrap></fig>")

    def reply(self, bid, xml):
        return json.dumps({"fixes": [{"block_id": bid, "fixed_xml": xml}]})

    def test_labels_follow_the_new_block(self):
        out = validate.relabel_reply(payload(("fig80", self.OLD)), payload(("fig80", self.NEW)), self.reply("fig80", self.FIX))
        fixed = etree.fromstring(json.loads(out)["fixes"][0]["fixed_xml"])
        self.assertEqual([lab.text for lab in fixed.iter("label")], ["Figure H.3", "Figure H.2"])
        self.assertIsNotNone(fixed.find(".//tr"))  # the fix itself is kept

    def test_label_removed(self):
        new = self.NEW.replace("<label>Figure H.2</label>", "")
        out = validate.relabel_reply(payload(("fig80", self.OLD)), payload(("fig80", new)), self.reply("fig80", self.FIX))
        fixed = etree.fromstring(json.loads(out)["fixes"][0]["fixed_xml"])
        self.assertEqual([lab.text for lab in fixed.iter("label")], ["Figure H.3"])

    def test_with_shifted_ids(self):
        old = self.OLD.replace("tab76", "tab77").replace("fig80", "fig81")
        fix = self.FIX.replace("tab76", "tab77").replace("fig80", "fig81")
        out = validate.relabel_reply(payload(("fig81", old)), payload(("fig80", self.NEW)), self.reply("fig81", fix))
        rep = json.loads(out)["fixes"][0]
        self.assertEqual(rep["block_id"], "fig80")
        self.assertIn('id="tab76"', rep["fixed_xml"])

    def test_other_changes_are_not_reused(self):
        new = self.NEW.replace("Winograd", "Something else")
        self.assertIsNone(validate.relabel_reply(payload(("fig80", self.OLD)), payload(("fig80", new)), self.reply("fig80", self.FIX)))


if __name__ == "__main__":
    unittest.main()
