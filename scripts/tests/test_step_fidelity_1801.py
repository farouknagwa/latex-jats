"""Two fidelity blockers of a paper with a published version and URL-form DOIs.

1. assemble adds <article-version>preprint</article-version> when arXiv records a published
   DOI; CHK-01 counted that fixed word as an unexplained extra in front-other.
2. The model tags "https://doi.org/10.x" as one pub-id-doi; assemble prints a URL-form
   value as text, so the DOI stayed outside any <pub-id> (fidelity ref_ids).
   The ref_ids check also skipped the text after a closing </pub-id> (lxml tail parent).
"""
from __future__ import annotations

import sys
import unittest
from collections import Counter
from pathlib import Path

from lxml import etree

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import assemble  # noqa: E402
import references  # noqa: E402
from fidelity import check_ref_ids  # noqa: E402
from src.integrity import allowlist, allowed_bag_for_zone  # noqa: E402


def _segs(*pairs):
    return [{"text": t, "field": f, "person": 0, "role": "none"} for t, f in pairs]


class ArticleVersionExcuse(unittest.TestCase):
    ART = ("<article><front><article-meta>"
           "<article-version article-version-type=\"status\">preprint</article-version>"
           "</article-meta></front><body><p>x</p></body></article>")

    def bag(self, meta):
        root = etree.fromstring(self.ART)
        ex = allowlist(root, {"arxiv_meta": meta})
        return allowed_bag_for_zone(ex, "front-other")

    def test_published_doi_excuses_the_status_word(self):
        # the zone bag counts a JOURNAL_META excuse twice (zone match + journal-meta rule)
        self.assertGreaterEqual(self.bag({"published_doi": "10.22331/q-2018-08-06-79"})["preprint"], 1)

    def test_no_published_doi_no_excuse(self):
        self.assertEqual(self.bag({})["preprint"], 0)

    def test_assemble_emits_it_only_with_published_doi(self):
        src = Path(assemble.__file__).read_text(encoding="utf-8")
        self.assertIn('if arxiv.get("published_doi"):\n        # a related published-article marks this as a preprint', src)


class UnprefixPubIds(unittest.TestCase):
    def test_url_doi_becomes_prefix_and_bare_id(self):
        got = references.split_identifiers(_segs(
            ("Shor", "surname"), (", ", "none"), ("https://doi.org/10.1137/S0036144598347011", "pub-id-doi"), (".", "none")))
        self.assertEqual([(s["text"], s["field"]) for s in got], [
            ("Shor", "surname"), (", ", "none"), ("https://doi.org/", "none"),
            ("10.1137/S0036144598347011", "pub-id-doi"), (".", "none")])
        self.assertEqual("".join(s["text"] for s in got), "Shor, https://doi.org/10.1137/S0036144598347011.")

    def test_other_prefix_forms(self):
        for text, prefix in (("http://dx.doi.org/10.1000/a.b", "http://dx.doi.org/"),
                             ("doi.org/10.1000/a.b", "doi.org/"), ("doi:10.1000/a.b", "doi:"),
                             ("DOI 10.1000/a.b", "DOI ")):
            got = references.unprefix_pub_ids(_segs((text, "pub-id-doi")))
            self.assertEqual([(s["text"], s["field"]) for s in got],
                             [(prefix, "none"), ("10.1000/a.b", "pub-id-doi")], text)

    def test_bare_doi_and_non_doi_unchanged(self):
        for text in ("10.1000/a.b", "https://doi.org/ATL-LARG-PUB-2008-002",
                     "10.1000/a and 10.1000/b", "https://doi.org/10.1000/a extra words"):
            segs = _segs((text, "pub-id-doi"))
            self.assertEqual(references.unprefix_pub_ids(segs), segs, text)

    def test_any_prefix_before_one_trailing_doi_is_split(self):
        # rerun6 1801 r16: the paper's own one-slash typo, tagged whole as pub-id-doi
        for text, prefix in (("https:/doi.org/10.1007/978-3-540-88702-7", "https:/doi.org/"),
                             ("see https://doi.org/10.1000/a", "see https://doi.org/"),
                             ("doi.org:10.1000/a.b", "doi.org:")):
            got = references.split_identifiers(_segs(("Ref. ", "source"), (text, "pub-id-doi"), (".", "none")))
            self.assertEqual([(s["text"], s["field"]) for s in got][1:3],
                             [(prefix, "none"), (text[len(prefix):], "pub-id-doi")], text)
            self.assertEqual("".join(s["text"] for s in got), "Ref. " + text + ".")
            xml = assemble.mixed_citation({"key": "k", "id": "r1", "label": "1", "publication_type": "book",
                                           "text": "x", "segments": got}, {})
            self.assertIn(f'<pub-id pub-id-type="doi">{text[len(prefix):]}</pub-id>', xml)

    def test_arxiv_prefix(self):
        got = references.split_identifiers(_segs(("arXiv:1708.01044", "pub-id-arxiv")))
        self.assertEqual([(s["text"], s["field"]) for s in got], [("arXiv:", "none"), ("1708.01044", "pub-id-arxiv")])

    def test_prefix_segment_carries_no_person_or_role(self):
        seg = {"text": "https://doi.org/10.1000/a", "field": "pub-id-doi", "person": 2, "role": "author"}
        got = references.unprefix_pub_ids([seg])
        self.assertEqual((got[0]["person"], got[0]["role"]), (0, "none"))

    def test_assemble_emits_pub_id_with_bare_doi(self):
        ref = {"key": "k", "id": "r1", "label": "1", "publication_type": "journal", "text": "x",
               "segments": references.split_identifiers(_segs(
                   ("SIAM Rev. ", "source"), ("https://doi.org/10.1137/S0036144598347011", "pub-id-doi"), (".", "none")))}
        xml = assemble.mixed_citation(ref, {})
        self.assertIn('https://doi.org/<pub-id pub-id-type="doi">10.1137/S0036144598347011</pub-id>.', xml)

    def test_text_is_unchanged(self):
        segs = _segs(("A", "source"), (" (2017), ", "none"), ("https://doi.org/10.1038/x1", "pub-id-doi"), (".", "none"))
        got = references.split_identifiers(segs)
        self.assertEqual("".join(s["text"] for s in got), "".join(s["text"] for s in segs))


class RefIdsTail(unittest.TestCase):
    def leaks(self, cite):
        root = etree.fromstring(f"<article><back><ref-list><ref id=\"r1\">{cite}</ref></ref-list></back></article>")
        return check_ref_ids(root)["data"]["leaks"]

    def test_doi_after_arxiv_pub_id_is_seen(self):
        cite = ('<mixed-citation>X, arXiv:<pub-id pub-id-type="arxiv">1702.03061</pub-id>, '
                'https://doi.org/10.1038/s41534-017-0018-2.</mixed-citation>')
        self.assertEqual(self.leaks(cite), ["r1: 10.1038/s41534-017-0018-2"])

    def test_doi_inside_pub_id_is_not_a_leak(self):
        cite = ('<mixed-citation>X, https://doi.org/<pub-id pub-id-type="doi">10.1038/x1</pub-id>.</mixed-citation>')
        self.assertEqual(self.leaks(cite), [])

    def test_tail_of_ext_link_is_seen(self):
        cite = ('<mixed-citation>X <ext-link ext-link-type="uri" xlink:href="u" '
                'xmlns:xlink="http://www.w3.org/1999/xlink">u</ext-link> arXiv:1111.11111</mixed-citation>')
        self.assertEqual(self.leaks(cite), ["r1: 1111.11111"])


if __name__ == "__main__":
    unittest.main()
