"""Structured reference checks against what element_from + assemble really print (review 2026-12-14
R1 math in titles, R6 arXiv id rule, R11 non-Latin scripts, R13 math as inline-formula)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import assemble  # noqa: E402
from src import integrity as I  # noqa: E402
from src.bibtex import element_from  # noqa: E402


def built(entry: dict):
    """The <ref> assemble writes for this .bib entry."""
    rec = element_from("k", entry)
    xml = assemble.element_citation({"id": "r1", "element": rec, "raw": entry})
    return etree.fromstring(f'<ref id="bib1" xmlns:xlink="http://www.w3.org/1999/xlink">{xml}</ref>'.encode())


def problems(entry: dict, el=None):
    el = built(entry) if el is None else el
    return I.structured_ref_field_problems(entry, el) + [f"lost {w}" for w in I.structured_ref_lost({}, entry, el)]


class MathInTitles(unittest.TestCase):
    def test_sin2theta_title_passes(self):
        entry = {"type": "article", "fields": {"title": r"Measurement of $\sin^2\theta_W$ at LEP",
                                               "journal": "Phys. Lett. B", "year": "1990"}}
        self.assertEqual(problems(entry), [])

    def test_alpha_stable_title_passes(self):
        entry = {"type": "article", "fields": {"title": r"The $\alpha$-stable law", "journal": "Ann. Prob.",
                                               "year": "1980"}}
        self.assertEqual(problems(entry), [])

    def test_math_in_journal_passes(self):
        entry = {"type": "article", "fields": {"title": "On nets", "journal": r"J. $C^*$-algebras",
                                               "year": "1980"}}
        self.assertEqual(problems(entry), [])

    def test_changed_math_is_caught(self):
        entry = {"type": "article", "fields": {"title": r"Measurement of $\sin^2\theta_W$ at LEP",
                                               "journal": "Phys. Lett. B", "year": "1990"}}
        el = built({"type": "article", "fields": {"title": r"Measurement of $\cos^2\theta_W$ at LEP",
                                                  "journal": "Phys. Lett. B", "year": "1990"}})
        self.assertTrue(any(p.startswith("article-title") for p in I.structured_ref_field_problems(entry, el)))

    def test_escaped_dollar_is_not_math(self):
        entry = {"type": "article", "fields": {"title": r"Costs \$5 and \$10", "journal": "J", "year": "1980"}}
        self.assertEqual(I.structured_ref_field_problems(entry, built(entry)), [])


class MathAsInlineFormula(unittest.TestCase):
    """R13: a .bib title's math is inline-formula/tex-math in the JATS, never raw $..$ text."""

    TITLES = (r"Measurement of $\sin^2\theta_W$ in a simulated likelihood",
              r"Robust regression with $\alpha$-stable errors")

    def test_titles_carry_tex_math_not_dollars(self):
        for title, tex in zip(self.TITLES, (r"\sin^2\theta_W", r"\alpha")):
            entry = {"type": "article", "fields": {"title": title, "journal": "J. Sim.", "year": "2026"}}
            el = built(entry)
            at = el.find(".//article-title")
            self.assertNotIn("$", "".join(t for t in at.itertext() if t != tex), title)
            self.assertEqual([t.text for t in at.iter("tex-math")], [tex])
            self.assertEqual(at.find("inline-formula").get("id"), "r1-rm1")
            self.assertEqual(problems(entry, el), [])

    def test_pmc_wrapped_tex_math_still_matches(self):
        # package wraps each tex-math as a minimal LaTeX document (PMC style); 2610.35187v1_simrefs
        from src.texutil import wrap_tex
        for title in self.TITLES:
            entry = {"type": "article", "fields": {"title": title, "journal": "J. Sim.", "year": "2026"}}
            el = built(entry)
            for tm in el.iter("tex-math"):
                tm.text = wrap_tex(tm.text, False)
            self.assertEqual(problems(entry, el), [], title)

    def test_book_title_math_goes_to_source(self):
        entry = {"type": "book", "fields": {"title": r"Lectures on $C^*$-algebras", "publisher": "P", "year": "2000"}}
        el = built(entry)
        self.assertEqual([t.text for t in el.find(".//source").iter("tex-math")], ["C^*"])
        self.assertEqual(problems(entry, el), [])

    def test_escaped_dollars_stay_text(self):
        entry = {"type": "article", "fields": {"title": r"Costs \$5 and \$10", "journal": "J", "year": "1980"}}
        el = built(entry)
        self.assertIsNone(el.find(".//inline-formula"))
        self.assertEqual("".join(el.find(".//article-title").itertext()), "Costs $5 and $10")


class ArxivIdRule(unittest.TestCase):
    def test_eprint_keeps_the_id_in_the_journal(self):
        entry = {"type": "article", "fields": {"title": "Adam", "journal": "arXiv preprint arXiv:1412.6980",
                                               "eprint": "1412.6980", "archiveprefix": "arXiv", "year": "2014"}}
        self.assertIn("1412.6980", "".join(built(entry).find(".//source").itertext()))
        self.assertEqual(problems(entry), [])

    def test_no_eprint_moves_the_id(self):
        entry = {"type": "article", "fields": {"title": "Adam", "journal": "arXiv preprint arXiv:1412.6980",
                                               "year": "2014"}}
        self.assertEqual("".join(built(entry).find(".//source").itertext()), "arXiv preprint")
        self.assertEqual(problems(entry), [])

    def test_id_in_journal_moved_wrongly_is_caught(self):
        entry = {"type": "article", "fields": {"title": "Adam", "journal": "arXiv preprint arXiv:1412.6980",
                                               "eprint": "1412.6980", "archiveprefix": "arXiv", "year": "2014"}}
        el = built({"type": "article", "fields": {"title": "Adam", "journal": "arXiv preprint arXiv:1412.6980",
                                                  "year": "2014"}})
        self.assertTrue(any(p.startswith("source ") for p in I.structured_ref_field_problems(entry, el)))


class NonLatinScripts(unittest.TestCase):
    def test_fold_keeps_letters_of_any_script(self):
        self.assertEqual(I._fold_plain("Über   Méthode"), "ubermethode")
        self.assertNotEqual(I._fold_plain("深度学习"), "")
        self.assertNotEqual(I._fold_plain("深度学习"), I._fold_plain("机器学习"))
        self.assertNotEqual(I._fold_plain("Теория поля"), I._fold_plain("Теория струн"))
        self.assertNotEqual(I._fold_plain("α-decay"), I._fold_plain("β-decay"))

    def test_cyrillic_title_swap_is_caught(self):
        entry = {"type": "article", "fields": {"title": "Теория поля", "journal": "ЖЭТФ", "year": "1980"}}
        self.assertEqual(problems(entry), [])
        el = built({"type": "article", "fields": {"title": "Теория струн", "journal": "ЖЭТФ", "year": "1980"}})
        self.assertTrue(any(p.startswith("article-title") for p in I.structured_ref_field_problems(entry, el)))


if __name__ == "__main__":
    unittest.main()


class BabelLanguageCommands(unittest.TestCase):
    """R14 (found by the simrefs simulation paper): \\foreignlanguage{russian}{...} in a .bib title
    printed "russian" into the article-title."""

    def test_foreignlanguage_prints_only_its_text(self):
        from src.bibtex import latex_to_text
        self.assertEqual(latex_to_text(r"\foreignlanguage{russian}{Байесовский вывод}"), "Байесовский вывод")
        self.assertEqual(latex_to_text(r"A \foreignlanguage[variant=x]{german}{Studie} here"), "A Studie here")

    def test_selectlanguage_prints_nothing(self):
        from src.bibtex import latex_to_text
        self.assertEqual(latex_to_text(r"\selectlanguage{english}Title").strip(), "Title")

    def test_source_side_reading_drops_the_language_name_too(self):
        from src.texutil import tex_text
        self.assertEqual(tex_text(r"\foreignlanguage{russian}{Байесовский вывод}"), "Байесовский вывод")
