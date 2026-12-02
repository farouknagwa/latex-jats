"""rerun7 2106: a reference's <comment> is printed text and counts in the CHK-01 ref word bag."""
import sys
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import integrity  # noqa: E402

XML = """<article xmlns:mml="http://www.w3.org/1998/Math/MathML"><back><ref-list>
<ref id="r3"><label>Allen-Zhu &amp; Li, 2020a</label><mixed-citation publication-type="preprint">
<article-title>Backward feature correction</article-title>. arXiv preprint arXiv:<pub-id pub-id-type="arxiv">2001.04413</pub-id>, <year>2020</year><comment>a</comment>.</mixed-citation></ref>
<ref id="r9"><mixed-citation>Some title. <source>Proc.</source>, <year>1999</year>. <comment>in Hungarian</comment></mixed-citation></ref>
</ref-list></back></article>"""


def bags():
    return integrity.xml_zone_bags(etree.fromstring(XML.encode()))


def test_year_letter_in_comment_joins_the_year():
    b = bags()["ref:r3"]
    assert b[integrity.normalize_word("2020a")] == 1
    assert b[integrity.normalize_word("2020")] == 0


def test_comment_words_are_counted():
    b = bags()["ref:r9"]
    assert b["in"] == 1 and b["hungarian"] == 1


def test_identifiers_still_left_out():
    b = bags()["ref:r3"]
    assert not any("2001" in w for w in b)
