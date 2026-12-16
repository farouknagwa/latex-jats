"""src/digest_forms.py: verified readers for latex_digest rows (no model text is trusted blindly)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from src import digest_forms as df  # noqa: E402


def od(form, names, source, what="environment"):
    return {"names": names, "what": what, "form": form, "file": "main_flat.tex", "source": source,
            "used_in_body": True}


def digest(*rows, **more):
    return {"other_definitions": list(rows), **more}


class FloatEnvs(unittest.TestCase):
    def test_declare_floating_environment_name_option(self):
        d = digest(od("DeclareFloatingEnvironment", ["suppfigure"],
                      "\\DeclareFloatingEnvironment[name={Supplementary Figure}]{suppfigure}"))
        self.assertEqual(df.float_envs(d)["suppfigure"],
                         {"label": "Supplementary Figure", "counter": "suppfigure", "within": "",
                          "form": "DeclareFloatingEnvironment", "label_from": "name option"})

    def test_within_option_and_default_name(self):
        d = digest(od("DeclareFloatingEnvironment", ["scheme"],
                      "\\DeclareFloatingEnvironment[within=section,fileext=los]{scheme}"))
        self.assertEqual(df.float_envs(d)["scheme"]["within"], "section")
        self.assertEqual(df.float_envs(d)["scheme"]["label"], "Scheme")
        self.assertEqual(df.float_envs(d)["scheme"]["label_from"], "default")
        d = digest(od("DeclareFloatingEnvironment", ["scheme"], "\\DeclareFloatingEnvironment[within=none]{scheme}"))
        self.assertEqual(df.float_envs(d)["scheme"]["within"], "")

    def test_newfloat_with_floatname_in_another_row(self):
        d = digest(od("newfloat", ["program"], "\\newfloat{program}{thp}{lop}[chapter]"),
                   od("floatname", ["program"], "\\floatname{program}{Program Listing}", what="other"))
        got = df.float_envs(d)["program"]
        self.assertEqual((got["label"], got["within"], got["label_from"]), ("Program Listing", "chapter", "floatname"))

    def test_newfloat_floatname_inside_same_source(self):
        d = digest(od("newfloat", ["code"], "\\newfloat{code}{htbp}{loc}\n\\floatname{code}{Code}"))
        self.assertEqual(df.float_envs(d)["code"]["label"], "Code")

    def test_declare_caption_type(self):
        d = digest(od("DeclareCaptionType", ["suppfig"], "\\DeclareCaptionType{suppfig}[Supplementary Figure][List]"))
        got = df.float_envs(d)["suppfig"]
        self.assertEqual((got["label"], got["counter"]), ("Supplementary Figure", "suppfig"))

    def test_macro_in_name_falls_back_to_default(self):
        d = digest(od("DeclareFloatingEnvironment", ["foo"], "\\DeclareFloatingEnvironment[name=\\foonamex]{foo}"))
        self.assertEqual(df.float_envs(d)["foo"]["label"], "Foo")

    def test_unverified_rows_are_ignored(self):
        bad = [
            # the model's form is not in the source
            od("DeclareFloatingEnvironment", ["x"], "\\newfloat{x}{h}{lox}"),
            # name the model lists is not the one the source defines
            od("DeclareFloatingEnvironment", ["other"], "\\DeclareFloatingEnvironment{suppfigure}"),
            # not a valid name
            od("DeclareFloatingEnvironment", ["a b"], "\\DeclareFloatingEnvironment{a b}"),
            # a core environment is never redefined by these forms
            od("DeclareFloatingEnvironment", ["figure"], "\\DeclareFloatingEnvironment{figure}"),
            # source missing
            {"names": ["z"], "form": "newfloat"},
        ]
        for row in bad:
            self.assertEqual(df.float_envs(digest(row)), {}, row)
        self.assertEqual(df.float_envs({}), {})
        self.assertEqual(df.float_envs({"other_definitions": ["nope", None]}), {})

    def test_form_with_leading_backslash_accepted(self):
        d = digest(od("\\newfloat", ["algo"], "\\newfloat{algo}{h}{loa}"))
        self.assertIn("algo", df.float_envs(d))


class VerbatimAndLists(unittest.TestCase):
    def test_verbatim_forms(self):
        d = digest(
            od("lstnewenvironment", ["python"], "\\lstnewenvironment{python}{\\lstset{language=Python}}{}"),
            od("DefineVerbatimEnvironment", ["Code"], "\\DefineVerbatimEnvironment{Code}{Verbatim}{fontsize=\\small}"),
            od("newtcblisting", ["tcode"], "\\newtcblisting{tcode}{listing only}"),
            od("newminted", ["cppcode"], "\\newminted{cpp}{linenos}"),
            od("newminted", ["shell"], "\\newminted[shell]{bash}{}"),
        )
        self.assertEqual(df.verbatim_env_names(d), ("python", "Code", "tcode", "cppcode", "shell"))

    def test_verbatim_unverified(self):
        d = digest(od("lstnewenvironment", ["python"], "\\newenvironment{python}{}{}"),
                   od("lstnewenvironment", ["ghost"], "\\lstnewenvironment{real}{}{}"),
                   od("lstnewenvironment", ["verbatim"], "\\lstnewenvironment{verbatim}{}{}"),
                   od("newminted", ["whatever"], "\\newminted{cpp}{}"))
        self.assertEqual(df.verbatim_env_names(d), ())

    def test_newlist(self):
        d = digest(od("newlist", ["steps"], "\\newlist{steps}{enumerate}{1}"),
                   od("newlist", ["points"], "\\newlist{points}{itemize*}{2}"),
                   od("newlist", ["terms"], "\\newlist{terms}{description}{1}"),
                   od("newlist", ["weird"], "\\newlist{weird}{somethingelse}{1}"),
                   od("newlist", ["a", "b"], "\\newlist{a}{enumerate}{1}\n\\newlist{b}{itemize}{1}"))
        self.assertEqual(df.list_envs(d), {"steps": "enumerate", "points": "itemize*", "terms": "description",
                                           "a": "enumerate", "b": "itemize"})
        self.assertEqual(df.list_env_names(d), ("steps", "points", "terms", "a", "b"))


class Conditionals(unittest.TestCase):
    def test_newif_and_newtoggle(self):
        d = digest(od("newif", ["ifsimlong"], "\\newif\\ifsimlong", what="command"),
                   od("newtoggle", ["draft"], "\\newtoggle{draft}", what="other"),
                   od("newif", ["ifghost"], "\\newif\\ifreal", what="command"))
        self.assertEqual(df.conditional_names(d), ("ifsimlong", "draft"))
        self.assertEqual([r["kind"] for r in df.conditional_rows(d)], ["newif", "toggle"])


class OtherFields(unittest.TestCase):
    def test_generated_list_commands(self):
        d = {"non_heading_commands": [
            {"name": "bibsection", "source": "\\renewcommand\\bibsection{\\section*{\\refname}}", "reason": "generated_list"},
            {"name": "other", "source": "\\newcommand\\other{}", "reason": "layout"},
            {"name": "ghost", "source": "\\newcommand\\real{}", "reason": "generated_list"},
        ]}
        self.assertEqual(df.generated_list_commands(d), ("bibsection",))

    def test_unresolved_names(self):
        d = {"unresolved": [{"file": "a.sty", "names": ["@x", "emailAdd", "bad name!"], "reason": "internal"},
                            {"file": "b.sty", "names": ["bad name!"], "reason": "x"}, "junk"]}
        self.assertEqual(df.unresolved_names(d), [{"file": "a.sty", "names": ["@x", "emailAdd"], "reason": "internal"}])

    def test_macro_meanings(self):
        d = {"macro_table": [
            {"name": "fix", "meaning": "Places a FIX\nmargin note", "source": "\\newcommand{\\fix}{\\marginpar{FIX}}"},
            {"name": "bad", "meaning": "x", "source": "\\newcommand{\\other}{}"},
            {"name": "empty", "meaning": "", "source": "\\newcommand{\\empty}{}"},
        ]}
        self.assertEqual(df.macro_meanings(d), {"fix": "Places a FIX margin note"})


class RealDigest(unittest.TestCase):
    def test_simfacts_digest(self):
        import json
        from src.common import stage_dir
        try:
            path = stage_dir("1406.2661v1_simfacts", "latex_digest", create=False) / "latex_digest.json"
        except Exception:
            self.skipTest("no stored outputs")
        if not path.exists():
            self.skipTest("no stored simfacts digest")
        d = json.loads(path.read_text(encoding="utf-8"))
        self.assertEqual(df.float_envs(d)["suppfigure"]["label"], "Supplementary Figure")
        self.assertEqual(df.verbatim_env_names(d), ("python",))
        self.assertEqual(df.list_env_names(d), ("steps",))
        self.assertIn("ifsimlong", df.conditional_names(d))


if __name__ == "__main__":
    unittest.main()


class GeneratedListWitness(unittest.TestCase):
    def test_a_label_without_a_list_generator_is_not_accepted(self):
        # REVIEW_2026-12-14 N4: a real heading macro the model labelled generated_list must not vanish
        d = {"non_heading_commands": [
            {"name": "relwork", "source": "\\newcommand\\relwork{\\section{Related Work}}", "reason": "generated_list"},
            {"name": "listofalgs", "source": "\\newcommand\\listofalgs{\\listofalgorithms}", "reason": "generated_list"},
            {"name": "thebibliography", "source": "\\newenvironment{thebibliography}[1]{\\section*{\\refname}\\list{}{}}{\\endlist}",
             "reason": "generated_list"}]}
        self.assertEqual(df.generated_list_commands(d), ("listofalgs", "thebibliography"))
