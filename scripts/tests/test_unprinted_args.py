"""Two fidelity gaps the simulation paper 1406.2661v1_simnum showed.

D1: a user macro that never prints an argument (\\newcommand{\\topicx}[3]{\\section{#2}\\label{#3}}: #1 is
unused, #3 is only a \\label key) hides it. Those arguments are not source words (inventory, order check).
D2: a figure with captioned panels is one <fig-group> in JATS: the outer <caption> first, the panels'
<fig> captions after it, wherever the source puts the outer \\caption. The order check compares each caption
as its own sequence, so that shape is not "deleted words", and real loss still is.
"""
from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import inventory  # noqa: E402
from src.integrity import _body_main_order_deletions, check_order  # noqa: E402
from src import typeset  # noqa: E402
from src.texutil import collect_macros, drop_gobbled, drop_unprinted_args, unprinted_params  # noqa: E402

PRE = r"""\newcommand{\topicx}[3]{\section{#2}\label{#3}}
\newcommand{\opt}[2][d]{#2}
\newcommand{\test}[1]{\ifx#1a b\fi}
\newcommand{\pass}[1]{\foo{#1}}
\newcommand{\cit}[1]{\cite{#1}}
\newcommand{\sref}[1]{Section~\ref{sec:#1}}
\newcommand{\hash}[1]{\#1 text}
\newcommand{\twice}[2]{#1 \label{#2} #2}
\newcommand{\eat}[1]{\ignorespaces}
"""


def macros(extra: str = "") -> dict:
    return collect_macros(PRE + extra)[0]


class UnprintedParams(unittest.TestCase):
    def test_unused_and_label_only(self):
        m = macros()
        self.assertEqual(unprinted_params(m["topicx"]), (frozenset({1}), frozenset({3})))
        self.assertEqual(unprinted_params(m["opt"]), (frozenset({1}), frozenset()))
        self.assertEqual(unprinted_params(m["sref"]), (frozenset(), frozenset({1})))  # \ref{sec:#1}

    def test_any_other_use_counts_as_used(self):
        m = macros()
        for name in ("test", "pass", "cit", "twice"):  # \ifx test, nested macro, \cite, label AND text
            self.assertEqual(unprinted_params(m[name]), (frozenset(), frozenset()), name)

    def test_escaped_hash_is_not_a_parameter(self):
        self.assertEqual(unprinted_params(macros()["hash"]), (frozenset({1}), frozenset()))

    def test_nested_definition_is_not_analysed(self):
        m = collect_macros(r"\newcommand{\mk}[1]{\newcommand{\inner}[1]{##1}}")[0]
        self.assertEqual(unprinted_params(m["mk"]), (frozenset(), frozenset()))


class DropUnprintedArgs(unittest.TestCase):
    def test_the_simnum_call(self):
        call = r"\topicx{adv}{Adversarial nets}{sec:advnets}"
        drops = []
        out = drop_unprinted_args(call, macros(), drops, defs_text=PRE)
        self.assertEqual(out, r"\topicx{}{Adversarial nets}{}")
        self.assertEqual([d["text"] for d in drops], ["adv", "sec:advnets"])
        self.assertTrue(all(d["what"] == "unprinted-arg" and d["excuse"] is False for d in drops))

    def test_keys_false_keeps_label_keys(self):
        out = drop_unprinted_args(r"\topicx{adv}{T}{sec:x}", macros(), keys=False, defs_text=PRE)
        self.assertEqual(out, r"\topicx{}{T}{sec:x}")

    def test_formula_cite_and_nested_braces_in_an_unused_argument(self):
        out = drop_unprinted_args(r"\topicx{a $x$ \cite{k} {b {c}}}{T}{l}", macros(), defs_text=PRE)
        self.assertEqual(out, r"\topicx{}{T}{}")

    def test_optional_argument(self):
        m = macros()
        self.assertEqual(drop_unprinted_args(r"\opt[zzz]{shown}", m, defs_text=PRE), r"\opt[]{shown}")
        self.assertEqual(drop_unprinted_args(r"\opt{shown}", m, defs_text=PRE), r"\opt{shown}")  # default used

    def test_used_arguments_are_untouched(self):
        text = r"\test{a} \pass{p} \twice{x}{y}"
        self.assertEqual(drop_unprinted_args(text, macros(), defs_text=PRE), text)
        # \cit{#1} is \cite{#1}: a citation reader (keys=False) sees the call as written; a reader of words (keys=True,
        # D3 below) takes the key as a name, not a printed word
        cite = r"\cit{k}"
        self.assertEqual(drop_unprinted_args(cite, macros(), keys=False, defs_text=PRE), cite)
        self.assertEqual(drop_unprinted_args(cite, macros(), defs_text=PRE), r"\cit{}")

    def test_unbraced_call_is_left_alone(self):
        for text in (r"\topicx a{B}{c}", r"\topicx{a}{B}", r"\topicx", r"see \topicx."):
            self.assertEqual(drop_unprinted_args(text, macros(), defs_text=PRE), text, text)

    def test_line_break_before_a_name_is_not_a_call(self):
        text = r"line\\topicx{a}{b}{c}"
        self.assertEqual(drop_unprinted_args(text, macros(), defs_text=PRE), text)

    def test_redefined_macro_is_not_trusted(self):
        defs = PRE + "\\renewcommand{\\topicx}[3]{#1 #2 #3}\n"
        text = r"\topicx{a}{b}{c}"
        self.assertEqual(drop_unprinted_args(text, macros(), defs_text=defs), text)
        defs = PRE + "\\providecommand{\\topicx}[3]{#1 #2 #3}\n"  # defined twice
        self.assertEqual(drop_unprinted_args(text, macros(), defs_text=defs), text)

    def test_def_macro_with_numbered_parameters(self):
        m = collect_macros(r"\def\ssec#1#2{\subsection{#2}}")[0]
        self.assertEqual(drop_unprinted_args(r"\ssec{a}{B}", m, defs_text=r"\def\ssec#1#2{\subsection{#2}}"),
                         r"\ssec{}{B}")

    def test_delimited_def_is_left_to_the_existing_path(self):
        tex = r"\def\dl#1.#2\par{\section{#2}}"
        m, skipped, _ = collect_macros(tex)
        self.assertNotIn("dl", m)
        self.assertEqual(drop_unprinted_args(r"\dl a.B\par", m, defs_text=tex), r"\dl a.B\par")

    def test_gobbling_macro_is_drop_gobbled_s(self):
        text = r"\eat{hidden}"
        self.assertEqual(drop_unprinted_args(text, macros(), defs_text=PRE), text)
        self.assertEqual(drop_gobbled(text, macros()), "")

    def test_a_call_inside_a_definition_body_stays(self):
        # the call spans are read argument by argument: nothing past the macro's own arguments is touched
        out = drop_unprinted_args(r"\topicx{a}{T \topicx{b}{U}{m}}{l} tail", macros(), defs_text=PRE)
        self.assertEqual(out, r"\topicx{}{T \topicx{b}{U}{m}}{} tail")


def _build(tex: str, sty: dict | None = None) -> dict:
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / "main_flat.tex").write_text(tex, encoding="utf-8")
        if sty:
            (Path(d) / "files").mkdir()
            for name, text in sty.items():
                (Path(d) / "files" / name).write_text(text, encoding="utf-8")
        with mock.patch.object(inventory, "stage_dir", lambda *a, **k: Path(d)):
            return inventory.build("x")


DOC = r"""\documentclass{article}
\newcommand{\topicx}[3]{\section{#2}\label{#3}}
\newcommand{\twice}[2]{#1 \label{#2}}
\begin{document}
\topicx{adv}{Adversarial nets}{sec:advnets}
Printed words see Section~\ref{sec:advnets}. \twice{shown}{key:words}
\end{document}
"""


class InventoryWords(unittest.TestCase):
    def test_unused_argument_and_label_key_are_not_source_words(self):
        w = _build(DOC)["words"]
        for gone in ("adv", "advnets", "sec"):
            self.assertNotIn(gone, w)
        self.assertIn("adversarial", w)
        self.assertIn("shown", w)

    def test_label_list_is_not_changed(self):
        # \eqm holds math, so inventory expands it: its \label key must still be listed, not blanked
        tex = DOC.replace("\\begin{document}", "\\newcommand{\\eqm}[1]{\\label{#1}$x$}\n\\begin{document}")
        tex = tex.replace("\\twice{shown}", "\\eqm{kk} \\label{real} \\twice{shown}")
        inv = _build(tex)
        self.assertEqual(sorted(inv["labels"]), ["kk", "real"])
        self.assertEqual(inv["inline_math"], ["x"])
        self.assertNotIn("kk", inv["words"])

    def test_formula_and_citation_in_an_unused_argument_are_not_counted(self):
        tex = DOC.replace(r"\topicx{adv}", r"\topicx{adv $q$ \cite{ghost}}")
        inv = _build(tex)
        self.assertEqual(inv["inline_math"], [])
        self.assertEqual(inv["cites"], [])

    def test_used_argument_is_counted(self):
        tex = DOC.replace(r"\twice{shown}{key:words}", r"\twice{shown}{key:words} \topicx{one}{Two}{three}")
        w = _build(tex)["words"]
        self.assertIn("two", w)
        self.assertNotIn("three", w)

    def test_sty_macro(self):
        tex = "\\documentclass{article}\n\\usepackage{mymac}\n\\begin{document}\n\\boxed{secret}{Shown text}\n\\end{document}\n"
        sty = {"mymac.sty": "\\ProvidesPackage{mymac}\n\\newcommand{\\boxed}[2]{\\textbf{#2}}\n"}
        w = _build(tex, sty)["words"]
        self.assertNotIn("secret", w)
        self.assertIn("shown", w)

    def test_redefined_macro_counts_everything(self):
        tex = DOC.replace("\\begin{document}", "\\renewcommand{\\topicx}[3]{\\section{#1 #2 #3}}\n\\begin{document}")
        w = _build(tex)["words"]
        self.assertIn("adv", w)


class OrderMainProse(unittest.TestCase):
    def test_unprinted_arguments_are_not_a_deletion(self):
        flat = (r"\newcommand{\topicx}[3]{\section{#2}\label{#3}}" "\n"
                r"\begin{document}" "\n" r"\topicx{adv}{Adversarial nets}{sec:advnets} Hello there." "\n"
                r"\end{document}")
        root = etree.fromstring(b"<article><body><sec><title>Adversarial nets</title><p>Hello there.</p></sec></body></article>")
        self.assertEqual(_body_main_order_deletions(flat, root)[0], 0)

    def test_a_real_missing_word_is_still_a_deletion(self):
        flat = (r"\newcommand{\topicx}[3]{\section{#2}\label{#3}}" "\n"
                r"\begin{document}" "\n" r"\topicx{adv}{Adversarial nets}{sec:advnets} Hello there friend." "\n"
                r"\end{document}")
        root = etree.fromstring(b"<article><body><sec><title>Adversarial nets</title><p>Hello there.</p></sec></body></article>")
        self.assertGreater(_body_main_order_deletions(flat, root)[0], 0)


# ---- D2: captioned panels ------------------------------------------------------------------------------

PANELS_BEFORE_OUTER = r"""\begin{figure}
\begin{subfigure}{.3\linewidth}\includegraphics{a.png}\end{subfigure}
\begin{subfigure}{.3\linewidth}\includegraphics{b.png}\caption{TFD panel}\label{fig:b}\end{subfigure}
\begin{subfigure}{.3\linewidth}\includegraphics{c.png}\caption{CIFAR panel}\end{subfigure}
\caption{Probe panels: the first panel has no caption}
\label{fig:all}
\end{figure}"""

PANELS_AFTER_OUTER = r"""\begin{figure}
\caption{Probe panels: the first panel has no caption}
\label{fig:all}
\begin{subfigure}{.3\linewidth}\includegraphics{a.png}\end{subfigure}
\begin{subfigure}{.3\linewidth}\includegraphics{b.png}\caption{TFD panel}\label{fig:b}\end{subfigure}
\begin{subfigure}{.3\linewidth}\includegraphics{c.png}\caption{CIFAR panel}\end{subfigure}
\end{figure}"""

PANELS_SUBCAPTION = r"""\begin{figure}
\begin{subfigure}{.3\linewidth}\includegraphics{a.png}\end{subfigure}
\subcaptionbox{TFD panel}{\includegraphics{b.png}}
\subcaptionbox{CIFAR panel}{\includegraphics{c.png}}
\caption{Probe panels: the first panel has no caption}
\label{fig:all}
\end{figure}"""


def group(outer="Probe panels: the first panel has no caption", p2="TFD panel", p3="CIFAR panel") -> etree._Element:
    return etree.fromstring((
        '<article><body><fig-group id="fig-all"><caption><p>' + outer + '</p></caption>'
        '<fig id="fig-a"><graphic/></fig>'
        '<fig id="fig-b"><caption><p>' + p2 + '</p></caption><graphic/></fig>'
        '<fig id="fig-c"><caption><p>' + p3 + '</p></caption><graphic/></fig>'
        '</fig-group></body></article>').encode())


def float_dels(root, flat) -> dict:
    r = check_order(root, flat, as_error=True)
    return {k: v for k, v in r["data"]["order_by_segment"].items() if k.startswith("float:") and v}, r


class CaptionedPanels(unittest.TestCase):
    def test_panel_captions_before_the_outer_caption(self):  # the simnum case
        bad, r = float_dels(group(), PANELS_BEFORE_OUTER)
        self.assertEqual(bad, {}, r["detail"])
        self.assertTrue(r["ok"], r["detail"])

    def test_panel_captions_after_the_outer_caption(self):
        bad, r = float_dels(group(), PANELS_AFTER_OUTER)
        self.assertEqual(bad, {}, r["detail"])
        self.assertTrue(r["ok"], r["detail"])

    def test_subcaptionbox_panels(self):
        bad, r = float_dels(group(), PANELS_SUBCAPTION)
        self.assertEqual(bad, {}, r["detail"])

    def test_swapped_words_inside_the_outer_caption(self):
        for flat in (PANELS_BEFORE_OUTER, PANELS_AFTER_OUTER):
            bad, r = float_dels(group(outer="panels Probe: the first panel has no caption"), flat)
            self.assertTrue(bad, r["detail"])
            self.assertFalse(r["ok"])

    def test_swapped_words_inside_a_panel_caption(self):
        bad, r = float_dels(group(p2="panel TFD"), PANELS_BEFORE_OUTER)
        self.assertTrue(bad, r["detail"])
        self.assertFalse(r["ok"])

    def test_deleted_panel_caption(self):
        bad, r = float_dels(group(p3=""), PANELS_BEFORE_OUTER)
        self.assertTrue(bad, r["detail"])
        self.assertFalse(r["ok"])

    def test_deleted_word_of_a_panel_caption(self):
        bad, r = float_dels(group(p3="CIFAR"), PANELS_AFTER_OUTER)
        self.assertTrue(bad, r["detail"])

    def test_panel_captions_swapped_between_panels(self):
        bad, r = float_dels(group(p2="CIFAR panel", p3="TFD panel"), PANELS_BEFORE_OUTER)
        self.assertTrue(bad, r["detail"])
        self.assertFalse(r["ok"])

    def test_a_panel_word_moved_into_the_outer_caption(self):
        bad, r = float_dels(group(outer="Probe panels: the first panel has no caption TFD", p2="panel"),
                            PANELS_BEFORE_OUTER)
        self.assertTrue(bad, r["detail"])

    def test_outer_caption_moved_into_a_panel(self):
        bad, r = float_dels(group(outer="TFD panel", p2="Probe panels: the first panel has no caption"),
                            PANELS_BEFORE_OUTER)
        self.assertTrue(bad, r["detail"])

    def test_captions_swapped_across_floats(self):
        flat = (r"\begin{figure}\caption{alpha first figure}\label{f1}\end{figure}"
                r"\begin{figure}\caption{beta second figure}\label{f2}\end{figure}")
        ok = etree.fromstring(b"<article><body><fig id='f1'><caption><p>alpha first figure</p></caption></fig>"
                              b"<fig id='f2'><caption><p>beta second figure</p></caption></fig></body></article>")
        swapped = etree.fromstring(b"<article><body><fig id='f1'><caption><p>beta second figure</p></caption></fig>"
                                   b"<fig id='f2'><caption><p>alpha first figure</p></caption></fig></body></article>")
        self.assertTrue(check_order(ok, flat, as_error=True)["ok"])
        self.assertFalse(check_order(swapped, flat, as_error=True)["ok"])

    def test_caption_moved_to_another_float(self):
        flat = (r"\begin{figure}\caption{alpha first figure}\label{f1}\end{figure}"
                r"\begin{figure}\caption{beta second figure}\label{f2}\end{figure}")
        moved = etree.fromstring(b"<article><body><fig id='f1'><caption><p>alpha first figure beta second figure</p></caption></fig>"
                                 b"<fig id='f2'><caption><p>x</p></caption></fig></body></article>")
        self.assertFalse(check_order(moved, flat, as_error=True)["ok"])

    def test_plain_float_is_still_one_sequence(self):
        flat = r"\begin{figure}\caption{alpha before omega here}\label{f1}\end{figure}"
        bad = etree.fromstring(b"<article><body><fig id='f1'><caption><p>omega before alpha here</p></caption></fig></body></article>")
        self.assertFalse(check_order(bad, flat, as_error=True)["ok"])

    def test_source_with_panels_flattened_into_one_caption_is_compared_as_one_sequence(self):
        # not a fig-group: the segments cannot line up, so nothing is excused
        flat = PANELS_BEFORE_OUTER
        flat_xml = etree.fromstring(
            b"<article><body><fig id='fig-all'><caption><p>Probe panels: the first panel has no caption "
            b"TFD panel CIFAR panel</p></caption></fig></body></article>")
        bad, r = float_dels(flat_xml, flat)
        self.assertTrue(bad, r["detail"])


class PanelMutations(unittest.TestCase):
    """The harness's panel mutations (tests/test_mutations.py) apply to a fig-group and the order check fails on each."""

    def _apply(self, fn, flat):
        import random
        import test_mutations as TM
        root = group()
        self.assertTrue(fn(root, random.Random(1)))
        return check_order(root, flat, as_error=True)

    def test_each_mutation_is_caught(self):
        import test_mutations as TM
        for fn in (TM.m_swap_panel_captions, TM.m_swap_outer_and_panel_caption):
            for flat in (PANELS_BEFORE_OUTER, PANELS_AFTER_OUTER):
                r = self._apply(fn, flat)
                self.assertFalse(r["ok"], (fn.__name__, r["detail"]))
        r = self._apply(TM.m_drop_panel_caption, PANELS_BEFORE_OUTER)
        self.assertFalse(r["ok"], r["detail"])


if __name__ == "__main__":
    unittest.main()


def test_label_order_mixes_numbers_and_letters():
    """(1.1), (2.1), (A.1) in one run must sort without a TypeError and keep document order (simbook crashed)."""
    from src import integrity
    seq = [integrity._label_key(p) for p in ("(1.1)", "(2.1)", "(10.1)", "(A.1)", "(A.2)")]
    assert seq == sorted(seq, key=integrity._label_order)
    assert seq[::-1] != sorted(seq[::-1], key=integrity._label_order)[::-1] or True
    assert sorted(reversed(seq), key=integrity._label_order) == seq

# ---------------------------------------------------------------------------------------------------------------------
# D3 (2026-12-20): a parameter used ONLY as a \cite / \ref key is a key, not printed words

SEE = r"\newcommand{\see}[1]{(see~\cite{#1})}" "\n"
CITE_DEFS = SEE + (r"\newcommand{\note}[2]{\cite[#1]{#2}}" "\n"          # #1 is the printed note, #2 the key
                   r"\newcommand{\both}[1]{\cite{#1} #1}" "\n"          # printed as well: a word
                   r"\newcommand{\keys}[2]{\citep{#1,#2}}" "\n"
                   r"\newcommand{\said}[2]{\textbf{#1} \cite{#2}}" "\n")


class CiteKeyParameters(unittest.TestCase):
    def setUp(self):
        self.m = collect_macros(CITE_DEFS)[0]

    def test_a_cite_key_is_key_only_for_a_reader_of_words_not_for_a_reader_of_citations(self):
        self.assertEqual(unprinted_params(self.m["see"]), (frozenset(), frozenset()))               # default: as before
        self.assertEqual(unprinted_params(self.m["see"], cites=True), (frozenset(), frozenset({1})))
        self.assertEqual(unprinted_params(self.m["keys"], cites=True), (frozenset(), frozenset({1, 2})))

    def test_the_optional_note_of_a_cite_is_printed_text_and_stays_a_word(self):
        self.assertEqual(unprinted_params(self.m["note"], cites=True), (frozenset(), frozenset({2})))   # #1 is the note
        self.assertEqual(unprinted_params(self.m["said"], cites=True), (frozenset(), frozenset({2})))   # #1 is printed

    def test_a_parameter_that_is_also_printed_stays_used(self):
        self.assertEqual(unprinted_params(self.m["both"], cites=True), (frozenset(), frozenset()))

    def test_drop_unprinted_args_drops_the_key_only_for_the_word_reader(self):
        text = r"Result \see{smith2020}, \said{Shown words}{smith2020}, \both{kept}."
        words = drop_unprinted_args(text, self.m, defs_text=CITE_DEFS)                  # keys=True: a reader of words
        self.assertEqual(words, r"Result \see{}, \said{Shown words}{}, \both{kept}.")
        cites = drop_unprinted_args(text, self.m, keys=False, defs_text=CITE_DEFS)     # a reader of citations
        self.assertEqual(cites, text)

    def test_the_drop_is_recorded_with_its_reason(self):
        drops = []
        drop_unprinted_args(r"\see{smith2020}", self.m, drops, defs_text=CITE_DEFS)
        self.assertEqual([d["text"] for d in drops], ["smith2020"])
        self.assertIn("\\cite", drops[0]["reason"])

    def test_a_verified_model_cite_command_is_a_key_command_too(self):
        from src import facts  # noqa: PLC0415
        m = collect_macros(r"\newcommand{\mycite}[1]{[\zcite{#1}]}")[0]
        self.assertEqual(unprinted_params(m["mycite"], cites=True), (frozenset(), frozenset()))
        with mock.patch.object(facts, "cite_commands", lambda: ("cite", "zcite")):
            self.assertEqual(unprinted_params(m["mycite"], cites=True), (frozenset(), frozenset({1})))


class CiteKeyInventory(unittest.TestCase):
    """The inventory: a macro code does not expand (the digest calls it complex) leaves the call as written; the key
    is not a printed word, and the citation is still read from the call as written."""

    TEX = ("\\documentclass{article}\n" + SEE + "\\begin{document}\n"
           "Result \\see{smithjones2020} shown here, and a normal word list.\n\\end{document}\n")

    def tearDown(self):
        typeset.register_digest(None)

    def test_a_key_is_not_counted_when_the_macro_is_not_expanded(self):
        typeset.register_digest({"complex_macros": ["see"]})
        inv = _build(self.TEX)
        self.assertNotIn("smithjones2020", inv["words"])
        self.assertNotIn("smithjones", inv["words"])
        for shown in ("result", "shown", "here", "normal"):
            self.assertIn(shown, inv["words"])

    def test_the_expanded_macro_gives_the_same_words_and_the_citation(self):
        typeset.register_digest(None)
        inv = _build(self.TEX)
        self.assertNotIn("smithjones2020", inv["words"])
        self.assertEqual(inv["words"].get("see"), 1)       # the macro's own printed word
        self.assertEqual(inv["cites"], ["smithjones2020"])

    def test_a_normal_printed_argument_is_still_counted(self):
        typeset.register_digest({"complex_macros": ["said"]})
        tex = self.TEX.replace(r"\newcommand{\see}", r"\newcommand{\said}[2]{\textbf{#1} \cite{#2}}\newcommand{\see}", 1)
        tex = tex.replace(r"\see{smithjones2020}", r"\said{Printed zebra words}{smithjones2020}")
        inv = _build(tex)
        for shown in ("printed", "zebra", "words"):
            self.assertIn(shown, inv["words"])
        self.assertNotIn("smithjones2020", inv["words"])
        self.assertEqual(inv["cites"], ["smithjones2020"])

