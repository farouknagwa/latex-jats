"""Affiliation parts filed in the wrong field (src/affparts.py), shared by front and assemble.

Regressions: 1406.2661v1 (2026-11-19 accepted reply: "Université de Montréal\\nMontréal, QC H3C 3J7" as
`country`, written as one <institution> by the old org-word move in assemble), 1710.10903 "University of
Cambridge" and 2610.35187 "Keio University" as `country`. A misfiled part is blanked, never moved: its
words stay in the <aff> as plain text, so nothing printed is lost.
Fixture front_affiliations_20261123.json: the kept affiliations of 1406, 1801 and 1409 (2026-11-19 runs).
"""
import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

import assemble  # noqa: E402
from lxml import etree  # noqa: E402
import front  # noqa: E402
from src.affparts import is_country, misfiled_reason, placement_advice, unplaced_pieces, valid_parts  # noqa: E402
from test_front_clean_parts import _checker, logged  # noqa: E402

AFFS = json.loads((Path(__file__).resolve().parent / "fixtures" / "aff_parts" /
                   "front_affiliations_20261123.json").read_text(encoding="utf-8"))


def words(text):
    return "".join(ch if ch.isalnum() else " " for ch in text).split()


class Rules(unittest.TestCase):
    def test_countries(self):
        for c in ("USA", "U.S.A.", "United States", "UK", "Germany", "Canada", "P.R. China", "South Korea",
                  "The Netherlands", "Côte d'Ivoire", "Cote d’Ivoire", "Deutschland", "Türkiye", "Russia"):
            self.assertTrue(is_country(c), c)
        for c in ("Keio University", "University of Cambridge", "CA", "QC", "Montréal", "Pasadena CA 91125"):
            self.assertFalse(is_country(c), c)

    def test_reasons(self):
        self.assertTrue(misfiled_reason("country", "Université de Montréal\nMontréal, QC H3C 3J7"))
        self.assertTrue(misfiled_reason("institution", "Université de Montréal\nMontréal"))
        self.assertTrue(misfiled_reason("city", "Pasadena CA 91125"))
        self.assertTrue(misfiled_reason("postal_code", "Montréal"))
        for part, value in (("city", "Montréal"), ("postal_code", "H3C 3J7"), ("country", "USA"),
                            ("institution", "Keio University"), ("country", "")):
            self.assertEqual(misfiled_reason(part, value), "", (part, value))


class Assemble(unittest.TestCase):
    def test_1406_lines_are_not_tagged_and_no_word_is_lost(self):
        aff = AFFS["1406.2661v1"][0]
        xml = assemble.aff_xml(aff)
        self.assertNotIn("<country>", xml)
        self.assertNotIn("<institution>Université de Montréal\nMontréal", xml)
        self.assertIn('<institution content-type="dept">Département', xml)
        self.assertEqual(words(aff["text"]), words("".join(etree.fromstring(xml).itertext())))

    def test_good_parts_are_kept(self):
        self.assertIn("<country>USA</country>", assemble.aff_xml(AFFS["1801.00862v3"][0]))
        xml = assemble.aff_xml(AFFS["1409.0473v7"][0])
        self.assertIn("<institution>Jacobs University Bremen</institution>", xml)
        self.assertIn("<country>Germany</country>", xml)
        for paper in ("1801.00862v3", "1409.0473v7"):
            for aff in AFFS[paper]:
                self.assertEqual(valid_parts(aff), aff, paper)

class Placement(unittest.TestCase):
    def test_city_is_the_address_occurrence_not_the_one_in_the_name(self):
        # 1406.2661v1, 2026-11-23 rerun: the model left `institution` empty and gave city "Montréal"
        aff = {"id": "aff1", "text": "Département d'informatique et de recherche opérationnelle Université de "
               "Montréal Montréal, QC H3C 3J7", "institution": "",
               "department": "Département d'informatique et de recherche opérationnelle",
               "city": "Montréal", "postal_code": "H3C 3J7", "country": ""}
        xml = assemble.aff_xml(aff)
        self.assertIn("Université de Montréal <city>Montréal</city>, QC <postal-code>H3C 3J7</postal-code>", xml)

    def test_whole_words_only(self):
        xml = assemble.aff_xml({"id": "a", "text": "Moscow State University, Russia", "country": "Russia",
                                "city": "Mos"})
        self.assertNotIn("<city>", xml)
        self.assertIn("<country>Russia</country>", xml)


class Front(unittest.TestCase):
    def test_logged_1406_reply_country_is_blanked_with_a_note(self):
        check = _checker()
        reply = logged(5)  # the reply kept on 2026-11-19
        self.assertIn("\n", reply.affiliations[0].country)
        front._dropped_noted.clear()
        out = io.StringIO()
        with redirect_stdout(out):
            problems = check(reply)
        self.assertEqual([p for p in problems if "affiliation" in p and not p.startswith("advice: affiliation")], [], problems)
        self.assertTrue(any("cannot be the country" in p for p in problems), problems)
        self.assertEqual(reply.affiliations[0].country, "")
        self.assertIn("country", out.getvalue())
        self.assertIn("more than one printed line", out.getvalue())
        self.assertTrue(reply.affiliations[0].department)  # a good part stays


class Advice(unittest.TestCase):
    """Misfiled or unplaced printed pieces give a one-time "advice:" line (the model is asked once more)."""

    def test_1406_misfiled_country_and_missing_institution_are_advised(self):
        adv = placement_advice(AFFS["1406.2661v1"][0])
        self.assertTrue(all(a.startswith("advice: affiliation aff1") for a in adv), adv)
        self.assertTrue(any("cannot be the country" in a for a in adv), adv)

    def test_1801_empty_institution_is_advised(self):
        a = dict(AFFS["1801.00862v3"][0], institution="")
        self.assertTrue(any("California Institute of Technology" in x for x in placement_advice(a)))

    def test_fully_placed_affiliation_gets_no_advice(self):
        a = {"id": "a", "text": "School of Physics, University of Bristol, Bristol BS8 1TL, UK",
             "department": "School of Physics", "institution": "University of Bristol",
             "city": "Bristol", "postal_code": "BS8 1TL", "country": "UK"}
        self.assertEqual(placement_advice(a), [])
        self.assertEqual(unplaced_pieces(a), [])

    def test_city_inside_organisation_name_counts_for_both(self):
        a = {"id": "a", "text": "Université de Montréal\nMontréal, QC H3C 3J7",
             "institution": "Université de Montréal", "city": "Montréal", "postal_code": "H3C 3J7"}
        self.assertEqual(placement_advice(a), [])

    def test_current_outputs_of_other_papers_get_no_advice(self):
        for pid in ("1409.0473v7", "2106.09685v2", "2610.35037v1", "2610.35187v1"):
            f = ROOT_OUT / pid / "05_front" / "front.json"
            if not f.is_file():
                continue
            for a in json.loads(f.read_text(encoding="utf-8")).get("affiliations", []):
                self.assertEqual(placement_advice(a), [], pid)


ROOT_OUT = Path(__file__).resolve().parents[2] / "data" / "output"


if __name__ == "__main__":
    unittest.main()


class Schema(unittest.TestCase):
    def test_model_must_write_every_part_but_old_replies_still_parse(self):
        props = front.Affiliation.model_json_schema()
        self.assertEqual(set(props["required"]), {"id", "text", "institution", "department", "city",
                                                  "postal_code", "country"})
        self.assertEqual(front.Affiliation(id="a", text="x").institution, "")

    def test_organisation_advice_names_institution(self):
        a = {"id": "a", "text": "Université de Montréal\nMontréal", "department": "", "country": ""}
        self.assertTrue(any("names an organisation: copy it into institution" in x for x in placement_advice(a)))
