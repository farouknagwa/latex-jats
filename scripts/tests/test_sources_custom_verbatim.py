"""sources: a `%` inside a custom code environment (\\lstnewenvironment ...) is code; read the definitions first."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from src import digest_forms, texutil  # noqa: E402

TEX = "\\lstnewenvironment{python}{}{}\n\\begin{python}\nx = 5  # 50% of {the} time\n\\end{python}\ntext % a real comment\n"


def test_definitions_found_without_a_digest():
    assert digest_forms.verbatim_env_names_in_text(TEX) == ("python",)
    assert digest_forms.verbatim_env_names_in_text("\\newminted{cpp}{}") == ("cppcode",)
    assert digest_forms.verbatim_env_names_in_text("% \\lstnewenvironment{dead}{}{}") == ()
    assert digest_forms.verbatim_env_names_in_text("\\newcommand{\\lstnewenvironment}{x}") == ()


def test_percent_survives_only_inside_the_custom_env():
    try:
        texutil.set_extra_verbatim_envs(())
        assert "50%" not in texutil.strip_comments(TEX)            # the old behaviour: the code line was cut
        texutil.set_extra_verbatim_envs(digest_forms.verbatim_env_names_in_text(TEX))
        out = texutil.strip_comments(TEX)
        assert "# 50% of {the} time" in out                       # kept as code
        assert "real comment" not in out                          # a comment outside is still stripped
    finally:
        texutil.set_extra_verbatim_envs(())
