import unittest

import normalize


class CiteAlias(unittest.TestCase):
    def test_defcitealias_read(self):
        flat = "\\defcitealias{Hinton06}{HOT06}\n% \\defcitealias{x}{no}\n\\begin{document}"
        self.assertEqual(normalize.cite_aliases(flat), {"Hinton06": "HOT06"})


if __name__ == "__main__":
    unittest.main()
