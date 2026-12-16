"""texutil verbatim registry: environments the digest says are code (lstnewenvironment, \\newminted, ...)
are verbatim for strip_comments / mask_verbatim / collect_macros; the module-level defaults are unchanged."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import texutil  # noqa: E402
from src.texutil import (VERB_ENV_NAMES, VERBATIM_SPAN_RE, collect_macros, mask_verbatim,  # noqa: E402
                         register_digest_verbatim, set_extra_verbatim_envs, strip_comments)

CODE = "\\begin{python}\nx = 5  # 50%\ny = 6\n\\end{python} tail % comment\nnext"


class Registry(unittest.TestCase):
    def tearDown(self):
        set_extra_verbatim_envs(())

    def test_defaults_unchanged(self):
        self.assertEqual(texutil.extra_verbatim_envs(), ())
        self.assertIn("lstlisting", VERB_ENV_NAMES)
        self.assertEqual(texutil.verbatim_span_re().pattern, VERBATIM_SPAN_RE.pattern)
        self.assertNotIn("python", VERBATIM_SPAN_RE.pattern)

    def test_unknown_env_loses_its_percent_without_registry(self):
        out = strip_comments(CODE)
        self.assertNotIn("50%", out)       # the % started a comment: the rest of the line is gone
        self.assertIn("x = 5  # 50y = 6", out)  # and the next line joined this one

    def test_registered_env_keeps_percent_and_lines(self):
        set_extra_verbatim_envs(["python"])
        out = strip_comments(CODE)
        self.assertIn("x = 5  # 50%\ny = 6", out)
        self.assertTrue(out.endswith("\\end{python} tail next"))

    def test_registry_replaces_and_clears(self):
        self.assertEqual(set_extra_verbatim_envs(["python", "python", "bad name", "verbatim", 7]), ("python",))
        self.assertEqual(set_extra_verbatim_envs(["cppcode"]), ("cppcode",))
        self.assertEqual(set_extra_verbatim_envs(None), ())
        self.assertNotIn("python", texutil.verbatim_span_re().pattern)

    def test_mask_and_macros_skip_registered_env(self):
        tex = "\\begin{python}\n\\def\\baz{Z} $a$\n\\end{python}\n\\def\\real{R}"
        set_extra_verbatim_envs(["python"])
        masked, restore = mask_verbatim(tex)
        self.assertNotIn("$a$", masked)
        self.assertEqual(restore(masked), tex)
        macros, _, _ = collect_macros(tex)
        self.assertEqual(set(macros), {"real"})
        set_extra_verbatim_envs(())
        macros, _, _ = collect_macros(tex)
        self.assertEqual(set(macros), {"baz", "real"})

    def test_register_from_digest(self):
        digest = {"other_definitions": [{"names": ["python"], "what": "environment", "form": "lstnewenvironment",
                                         "file": "main_flat.tex",
                                         "source": "\\lstnewenvironment{python}{\\lstset{language=Python}}{}"}]}
        self.assertEqual(register_digest_verbatim(digest), ("python",))
        self.assertEqual(register_digest_verbatim({}), ())
        self.assertEqual(register_digest_verbatim(None), ())

    def test_normalize_leftover_check_sees_registered_env(self):
        import normalize
        self.assertIsNone(normalize.verbatim_re().search("\\begin{python}\\foo\\end{python}"))
        set_extra_verbatim_envs(["python"])
        self.assertIsNotNone(normalize.verbatim_re().search("\\begin{python}\\foo\\end{python}"))


if __name__ == "__main__":
    unittest.main()
