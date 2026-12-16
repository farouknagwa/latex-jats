"""pdf_words: advisory stretches of PDF words missing from the XML (src/pdf_words.py)."""
import collections
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from lxml import etree  # noqa: E402

from src import pdf_words  # noqa: E402

LOST = "corresponding author funding supported example science foundation grant details".split()


def _stream(extra=()):
    prose = ("adversarial networks estimate generative models through opposing training procedures "
             "discriminator learns distinguish samples").split()
    words = prose * 3 + list(extra) + prose * 3
    return [(1, w) for w in words]


def test_lost_stretch_is_reported():
    stream = _stream(LOST)
    xml = collections.Counter(w for _, w in _stream())
    n, found = pdf_words.clusters(stream, xml)
    assert n == len(LOST) and len(found) == 1
    assert "foundation" in found[0]["words"]


def test_scattered_noise_is_not_reported():
    stream = _stream()
    noise = collections.Counter({"adversarial": 2, "models": 1})  # a few scattered words only
    n, found = pdf_words.clusters(stream, noise + collections.Counter({w: 9 for _, w in stream}))
    assert found == []


def test_running_header_is_not_reported():
    stream = []
    header = "published conference paper iclr annual meeting review proceedings".split()
    for page in range(1, 6):
        stream += [(page, w) for w in header] + [(page, "filler")] * 60
    n, found = pdf_words.clusters(stream, collections.Counter({"filler": 999}))
    assert found == []


def test_xml_counter_skips_math():
    root = etree.fromstring(
        '<article xmlns:mml="http://www.w3.org/1998/Math/MathML"><p>Visible words</p>'
        '<tex-math>hidden formula</tex-math><mml:math><mml:mi>mathletters</mml:mi></mml:math></article>')
    c = pdf_words.xml_counter(root)
    assert c["visible"] == 1 and c["words"] == 1 and "hidden" not in c and "mathletters" not in c


def test_missing_pdf_is_not_checked(tmp_path):
    r = pdf_words.compare(etree.fromstring("<article/>"), tmp_path / "nope.pdf")
    assert r["ok"] and r["clusters"] == [] and r["detail"].startswith("NOT CHECKED")


def test_author_order_ignores_email_addresses():
    import fidelity
    tex = "\\emailAdd{bengio@example.org}\n\\author{Goodfellow, Bengio}"
    front = {"authors": [{"given_names": "", "surname": "Goodfellow"}, {"given_names": "", "surname": "Bengio"}]}
    res = fidelity.check_authors(front, tex, None)
    assert res["ok"], res
