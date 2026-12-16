"""R15: \\citeauthor*{key} in numeric mode prints the cited authors inside the xref; those words are not extras."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from collections import Counter  # noqa: E402

from lxml import etree  # noqa: E402

from src import integrity  # noqa: E402

XML = ("<article><body><p>See <xref ref-type='bibr' rid='B1'>Hinton, Osindero and Teh</xref> and "
       "<xref ref-type='bibr' rid='B1'>Bengio</xref> and <xref ref-type='bibr' rid='B1'>[1]</xref></p></body>"
       "<back><ref-list><ref id='B1'><mixed-citation><person-group person-group-type='author'>"
       "<name><surname>Hinton</surname><given-names>Geoffrey</given-names></name>"
       "<name><surname>Osindero</surname><given-names>Simon</given-names></name>"
       "<name><surname>Teh</surname><given-names>Yee</given-names></name></person-group></mixed-citation></ref>"
       "</ref-list></back></article>")


def test_names_of_cited_refs():
    root = etree.fromstring(XML)
    bag = integrity._names_of_cited_refs(root, "B1")
    assert Counter(["hinton", "osindero", "teh"]) <= bag
    assert Counter(integrity.word_list("Hinton, Osindero and Teh")) - bag == Counter()
    assert integrity._names_of_cited_refs(root, "nope") == Counter()


def test_xref_numbers_catches_a_retargeted_typed_link():
    xml = ("<article><body><p>See <xref ref-type='fig' rid='f1'>2.1</xref> and <xref ref-type='fig' rid='f2'>2.1</xref>"
           " and <xref ref-type='disp-formula' rid='e1'>(3)</xref>.</p>"
           "<fig id='f1'><label>Supplementary Figure 2.1</label></fig><fig id='f2'><label>Figure 1</label></fig>"
           "<disp-formula id='e1'><label>(3)</label></disp-formula></body></article>")
    res = integrity.check_xref_numbers(etree.fromstring(xml))
    assert not res["ok"] and len(res["data"]["bad"]) == 1 and "f2" in res["data"]["bad"][0]
    ok = integrity.check_xref_numbers(etree.fromstring(xml.replace("rid='f2'>2.1", "rid='f1'>2.1")))
    assert ok["ok"]


def test_xref_numbers_panel_target_uses_the_floats_number():
    xml = ("<article><body><p><xref ref-type='fig' rid='g1-a'>2.1</xref></p>"
           "<fig-group id='g1'><label>Figure 1</label><fig id='g1-a'><label>(a)</label></fig></fig-group>"
           "<fig-group id='g2'><label>Supplementary Figure 2.1</label><fig id='g2-a'><label>(a)</label></fig></fig-group>"
           "</body></article>")
    assert not integrity.check_xref_numbers(etree.fromstring(xml))["ok"]
    assert integrity.check_xref_numbers(etree.fromstring(xml.replace("rid='g1-a'", "rid='g2-a'")))["ok"]
