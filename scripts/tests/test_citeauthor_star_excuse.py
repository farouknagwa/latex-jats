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
