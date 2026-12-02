"""Shared letters() and query cases for Python and node PreviewSearch tests."""

LETTERS_CASES = [
    ("I NTRODUCTION", "introduction"),
    ("ﬁrst", "first"),
    ("Naïve", "naive"),
    ("encoder-", "encoder"),
    ("Fig. 3(a)", "fig3a"),
    ("α-β", "αβ"),
    ("e\u0301", "e"),
    ("ﬃ", "ffi"),
    ("Straße", "straße"),
    ("İstanbul", "istanbul"),
    ("ΑΣ", "ας"),
    ("x²", "x2"),
    ("ＡＢＣ１", "abc1"),
    ("٣٤", "٣٤"),
    ("ΟΔΟΣ", "οδος"),
    ("ǅ", "dz"),
    ("ŉ", "ʼn"),
    ("ᾼ", "α"),
    ("𝒜", "a"),
    ("ﷺ", "صلىاللهعليهوسلم"),
    ("①②", "12"),
    ("Ⅻ", "xii"),
    ("a\u200db", "ab"),
    ("I\u0307", "i"),
    ("", ""),
    ("...!!!", ""),
]

# query, should_hit (on the synthetic two-page index t of page 0)
QUERY_CASES = [
    ("introduction", True),
    ("introd", True),
    ("generative adversarial", True),
    ("encoder-decoder", True),
    ("encoder decoder", True),
    ("nerative", False),  # not a word start
    ("ga", False),  # < 3 letters after letters()
    ("xyzzynotfound", False),
]

# (cur, n, dir, expected)
NAV_CASES = [
    (0, 0, 1, -1),
    (0, 0, -1, -1),
    (-1, 5, 1, 0),
    (-1, 5, -1, 4),
    (0, 5, -1, 4),
    (4, 5, 1, 0),
    (2, 5, 1, 3),
    (2, 5, -1, 1),
    (0, 1, 1, 0),
    (0, 1, -1, 0),
]

# (cur, n, text)
COUNTER_CASES = [
    (0, 0, "0 / 0"),
    (-1, 0, "0 / 0"),
    (0, 5, "1 / 5"),
    (4, 5, "5 / 5"),
    (0, 1, "1 / 1"),
]

# (hash, q, hit)
HASH_CASES = [
    ("#q=encoder-decoder", "encoder-decoder", 0),
    ("#q=a+b%20c&hit=3", "a b c", 3),
    ("#hit=2&q=x", "x", 2),
    ("#q=foo&hit=abc", "foo", 0),
    ("#q=foo&hit=", "foo", 0),
    ("q=bar", "bar", 0),
]
