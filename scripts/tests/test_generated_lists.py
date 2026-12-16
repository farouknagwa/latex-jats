"""Digest non_heading_commands reason generated_list: layout (dropped like \\tableofcontents) and structure markers."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import structure  # noqa: E402
from src import layout  # noqa: E402

DIGEST = {"non_heading_commands": [
    {"name": "printmylist", "source": "\\newcommand\\printmylist{\\listoffigures\\listoftables}", "reason": "generated_list"},
    {"name": "relwork", "source": "\\newcommand\\relwork{\\section{Related Work}}", "reason": "generated_list"}]}


class Layout(unittest.TestCase):
    def tearDown(self):
        layout.set_generated_list_commands(())

    def test_generated_list_command_is_layout_once_registered(self):
        self.assertFalse(layout.layout_only("\\printmylist"))
        layout.set_generated_list_commands(["printmylist"])
        self.assertTrue(layout.layout_only("\\printmylist"))
        self.assertTrue(layout.layout_only("\\vspace{1em}\\printmylist"))
        self.assertFalse(layout.layout_only("\\printmylist some words"))
        self.assertEqual(layout._drop_layout_names("a \\printmylist b"), "a  b")
        layout.set_generated_list_commands(())
        self.assertFalse(layout.layout_only("\\printmylist"))

    def test_register_for_paper_sets_every_registry_from_the_stored_digest(self):
        import json
        import tempfile
        from unittest import mock
        from src import digest_forms, texutil
        tmp = Path(tempfile.mkdtemp())
        digest = dict(DIGEST, other_definitions=[
            {"names": ["python"], "what": "environment", "form": "lstnewenvironment", "file": "main_flat.tex",
             "source": "\\lstnewenvironment{python}{}{}"}])
        (tmp / "latex_digest.json").write_text(json.dumps(digest), encoding="utf-8")
        try:
            with mock.patch("src.common.stage_dir", lambda *a, **k: tmp):
                self.assertEqual(digest_forms.register_for_paper("x"), digest)
            self.assertTrue(layout.layout_only("\\printmylist"))
            self.assertEqual(texutil.extra_verbatim_envs(), ("python",))
            (tmp / "latex_digest.json").unlink()
            with mock.patch("src.common.stage_dir", lambda *a, **k: tmp):
                self.assertIsNone(digest_forms.register_for_paper("x"))  # no digest: defaults again
            self.assertFalse(layout.layout_only("\\printmylist"))
            self.assertEqual(texutil.extra_verbatim_envs(), ())
        finally:
            texutil.set_extra_verbatim_envs(())
            digest_forms.set_registered_float_envs({})


class StructureMarkers(unittest.TestCase):
    def test_other_markers_default_and_extended(self):
        self.assertIs(structure.other_markers(None), structure.OTHER_MARKERS)
        self.assertIs(structure.other_markers({}), structure.OTHER_MARKERS)
        rx = structure.other_markers(DIGEST)
        body = "\\tableofcontents x \\printmylist y \\relwork \\appendix \\printmylistx"
        self.assertEqual([m.group(0) for m in rx.finditer(body)], ["\\tableofcontents", "\\printmylist", "\\appendix"])

    def test_payload_lists_the_marker(self):
        text = structure.payload("", "intro \\printmylist more", [], digest=DIGEST)
        self.assertIn("- \\printmylist at character 6", text)
        self.assertNotIn("printmylist", structure.payload("", "intro \\printmylist more", []))


if __name__ == "__main__":
    unittest.main()
