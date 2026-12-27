"""Build simulation variants of existing papers: inject constructs, tar, compile PDF in Docker.

Usage: python3 -I scripts/sim_build.py <variant> [--compile]   (variants: the keys of VARIANTS below)
Writes <out>/<variant>.tar.gz and <out>/<variant>.pdf, where <out> is $LATEX_JATS_SIM_OUT (default /tmp/latex-jats-sim);
copy the pair into data/input/ to use it.
"""
import os
import re
import shutil
import subprocess
import sys
import tarfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from src import tex_docker  # noqa: E402  (the image the pipeline itself compiles in: no second, hard-coded name)

HERE = Path(__file__).resolve().parent
INPUT = HERE.parent / "data" / "input"
OUT = Path(os.environ.get("LATEX_JATS_SIM_OUT") or "/tmp/latex-jats-sim")


def rep(text: str, old: str, new: str, count: int = 1) -> str:
    n = text.count(old)
    if n < count:
        raise SystemExit(f"anchor not found ({n}x): {old[:60]!r}")
    return text.replace(old, new, count)


def v_simnum(t: str) -> str:
    """Numbering, panel letters, script marks, heading wrapper with an argument after the title."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: numbering probes ----\n"
            "\\usepackage{subcaption}\n"
            "\\captionsetup[sub]{labelformat=simple}\n"
            "\\renewcommand{\\thefigure}{\\thesection.\\arabic{figure}}\n"
            "\\renewcommand{\\theequation}{S\\arabic{equation}}\n"
            "\\newcommand{\\topicx}[3]{\\section{#2}\\label{#3}}\n"
            "% ------------------------------------------\n")
    t = rep(t, "\\section{Adversarial nets}", "\\topicx{adv}{Adversarial nets}{sec:advnets}")
    t = rep(t, "\\section{Introduction}\n",
            "\\section{Introduction}\n"
            "Probe marks: carbon-13 is written ${}^{13}$C, a note mark$^{12}$, joint marks$^{1,2}$,\n"
            "a dagger$^{\\dagger}$ and water H$_2$O; real math stays math: $x^2$ and $e^{-t}$.\n"
            "Section~\\ref{sec:advnets} defines the game.\n\n")
    t = rep(t, "\\section{Advantages and disadvantages}",
            "\\subsection{Note on CO$_2$ capture}\n"
            "Probe heading with a chemical subscript. See the panels of Figure~\\ref{fig:sim-panels}.\n\n"
            "\\begin{figure}[h]\n\\centering\n"
            "\\begin{subfigure}{.3\\linewidth}\\centering\\includegraphics[width=.9\\linewidth]{mnist_samples.png}\\end{subfigure}\n"
            "\\begin{subfigure}{.3\\linewidth}\\centering\\includegraphics[width=.9\\linewidth]{tfd_samples.png}"
            "\\caption{TFD panel}\\label{fig:sim-panel-tfd}\\end{subfigure}\n"
            "\\begin{subfigure}{.3\\linewidth}\\centering\\includegraphics[width=.9\\linewidth]{cifar_full_samples.png}"
            "\\caption{CIFAR panel}\\end{subfigure}\n"
            "\\caption{Probe panels: the first panel has no caption, the others print simple letters.}\n"
            "\\label{fig:sim-panels}\n\\end{figure}\n\n"
            "\\section{Advantages and disadvantages}")
    t = rep(t, "{\\small\n\\bibliography",
            "\\appendix\n"
            "\\renewcommand{\\thefigure}{A.\\arabic{figure}}\n\\setcounter{figure}{0}\n"
            "\\section{Extra samples}\n"
            "Probe appendix: figures restart as A.1, body figures keep their section numbers.\n"
            "\\begin{equation}\\label{eq:sim-app}\nE = m c^2\n\\end{equation}\n"
            "\\begin{figure}[h]\n\\centering\n\\includegraphics[width=5cm]{trans.png}\n"
            "\\caption{Probe appendix figure.}\\label{fig:sim-app}\n\\end{figure}\n"
            "See Figure~\\ref{fig:sim-app} and Equation~\\eqref{eq:sim-app}.\n\n"
            "{\\small\n\\bibliography")
    return t


SIMFRONT_STY = r"""% latex-jats sim: a journal-style package with its own front-matter commands (like JHEP's \emailAdd)
\NeedsTeXFormat{LaTeX2e}
\ProvidesPackage{simfront}[2026/12/14 sim]
\def\@simemails{}
\newcommand{\emailAdd}[1]{\g@addto@macro\@simemails{\par\texttt{#1}}}
\newcommand{\simkeywords}[1]{\gdef\@simkeywords{#1}}
\def\@simkeywords{}
\let\sim@maketitle\maketitle
\renewcommand{\maketitle}{\sim@maketitle
  \begin{center}\small E-mail:\@simemails\par\medskip\textbf{Keywords:} \@simkeywords\end{center}}
\endinput
"""


def v_simfacts(t: str) -> str:
    """Facts the digest should decide: cite command, front commands, conditionals, env kinds, printed words."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: facts probes ----\n"
            "\\usepackage{simfront}\n"
            "\\emailAdd{goodfellow@example.org}\n"
            "\\emailAdd{bengio@example.org}\n"
            "\\simkeywords{generative models, adversarial training}\n"
            "\\usepackage{newfloat}\n"
            "\\DeclareFloatingEnvironment[name={Supplementary Figure}]{suppfigure}\n"
            "\\usepackage{listings}\n"
            "\\lstnewenvironment{python}{\\lstset{language=Python,basicstyle=\\ttfamily\\small}}{}\n"
            "\\newlist{steps}{enumerate}{1}\n"
            "\\setlist[steps]{label=(\\roman*)}\n"
            "\\newif\\ifsimlong\n\\simlongfalse\n"
            "\\renewcommand{\\algorithmicrequire}{\\textbf{Input:}}\n"
            "% --------------------------------------\n")
    t = rep(t, "\\label{alg:AGF}\n", "\\label{alg:AGF}\n\\REQUIRE{the number of discriminator steps $k$}\n")
    t = rep(t, "\\section{Related work}\n",
            "\\section{Related work}\n"
            "Probe cite: as \\citefullauthor{Hinton06} showed, deep belief nets can be trained greedily.\n\n")
    t = rep(t, "\\section{Adversarial nets}",
            "\\ifsimlong\n\\subsection{Extended discussion}\nThis text is only in the long version.\n"
            "\\else\n\\subsection{Short note}\nThis text is in the short version that is typeset.\n\\fi\n\n"
            "\\section{Adversarial nets}")
    t = rep(t, "\\section{Advantages and disadvantages}",
            "\\subsection{Probe blocks}\n"
            "Supplementary Figure~\\ref{sfig:probe} is a separate float type.\n"
            "\\begin{suppfigure}[h]\n\\centering\n\\includegraphics[width=4cm]{trans.png}\n"
            "\\caption{Supplementary probe figure.}\\label{sfig:probe}\n\\end{suppfigure}\n"
            "The training loop in Python:\n"
            "\\begin{python}\ndef step(x):  # 50% of {the} time\n    return {\"d\": x}\n\\end{python}\n"
            "The steps are:\n"
            "\\begin{steps}\n\\item Sample noise.\n\\item Update the discriminator.\n\\end{steps}\n\n"
            "\\section{Advantages and disadvantages}")
    return t


def v_simalg(t: str) -> str:
    """Printed words the model should read: algorithm keyword, caption word and reference heading renamed, cite options changed."""
    t = rep(t, "\\usepackage[numbers]{natbib}", "\\usepackage[numbers,sort&compress]{natbib}")
    t = rep(t, "\\usepackage{algorithmic}\n",
            "\\usepackage{algorithmic}\n"
            "% ---- latex-jats sim: printed-word probes ----\n"
            "\\renewcommand{\\algorithmicrequire}{\\textbf{Input:}}\n"
            "\\renewcommand{\\figurename}{Fig.}\n"
            "\\renewcommand{\\refname}{Literature}\n"
            "% ---------------------------------------------\n")
    t = rep(t, "\\label{alg:AGF}\n", "\\label{alg:AGF}\n\\REQUIRE{the number of discriminator steps $k$}\n")
    return t


def v_simrefs_tex(t: str) -> str:
    """Reference probes: math and Cyrillic in .bib titles, ADS-bibcode and plus-sign keys, arXiv venue with eprint."""
    t = rep(t, "\\documentclass[12pt,a4paper]{article}\n",
            "\\documentclass[12pt,a4paper]{article}\n\\usepackage[T2A,T1]{fontenc}\n\\usepackage[russian,english]{babel}\n")
    t = t.replace("holmes2017assigning", "2017JRSSB..79.1H")
    t = t.replace("lyddon2019general", "Lyddon+2019")
    t = rep(t, "\\citep{kozumi2011gibbs}.",
            "\\citep{kozumi2011gibbs}. Related probes: \\citet{sim2020alpha}, \\citet{sim2019russian} "
            "and \\citet{sim2015adam}.")
    return t


def v_simrefs_bib(b: str) -> str:
    b = b.replace("holmes2017assigning", "2017JRSSB..79.1H").replace("lyddon2019general", "Lyddon+2019")
    b = rep(b, "title={Gibbs sampling methods for Bayesian quantile regression}",
            "title={Gibbs sampling methods for Bayesian quantile regression with $\\alpha$-stable errors}")
    b += (
        "\n@article{sim2020alpha,\n  title={Measurement of $\\sin^2\\theta_W$ in a simulated likelihood},\n"
        "  author={Smith, John and Lee, Anna},\n  journal={Physical Review Letters},\n  volume={124},\n"
        "  pages={101801},\n  year={2020}\n}\n"
        "\n@article{sim2019russian,\n  title={\\foreignlanguage{russian}{Байесовский вывод при неверно заданной модели}},\n"
        "  author={Ivanov, Ivan},\n  journal={Vestnik},\n  volume={12},\n  pages={1--20},\n  year={2019}\n}\n"
        "\n@article{sim2015adam,\n  title={Adam: A method for stochastic optimization},\n"
        "  author={Kingma, Diederik P. and Ba, Jimmy},\n  journal={arXiv preprint arXiv:1412.6980},\n"
        "  eprint={1412.6980},\n  archiveprefix={arXiv},\n  year={2015}\n}\n")
    return b


SIMFRONT2_STY = r"""% latex-jats sim: front-matter commands that are not in any static table
\def\sim@corr{}\def\sim@run{}\def\sim@fund{}
\newcommand{\corrauthor}[1]{\gdef\sim@corr{#1}}
\newcommand{\runningtitle}[1]{\gdef\sim@run{#1}}
\newcommand{\fundingnote}[1]{\gdef\sim@fund{#1}}
\newcommand{\simmakefront}{\par\noindent\textbf{Corresponding author:} \sim@corr. \textbf{Funding:} \sim@fund. \par}
\endinput
"""


def v_simcites(t: str) -> str:
    """Cite commands outside CITE_COMMANDS: \\citetalias, \\citepalias."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n\\defcitealias{Hinton06}{HOT06}\n")
    t = rep(t, "\\section{Related work}\n",
            "\\section{Related work}\n"
            "Probe cites: \\citetalias{Hinton06} proposed it; see also \\citepalias{Hinton06}, "
            "and \\citetext{a note; also \\citealp{Bengio-2009-book}}.\n\n")
    return t


def v_simfront(t: str) -> str:
    """Front commands outside FRONT_COMMANDS: \\corrauthor, \\runningtitle, \\fundingnote printed after the title."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n\\usepackage{simfront2}\n"
            "\\corrauthor{Ian Goodfellow (goodfellow@example.org)}\n"
            "\\runningtitle{Generative adversarial nets}\n"
            "\\fundingnote{Supported by the Example Science Foundation, grant 42}\n")
    t = rep(t, "\\maketitle\n", "\\maketitle\n\\simmakefront\n")
    return t


def v_simbook(t: str) -> str:
    """Chapters: a report-class document (figures, tables, equations, theorems numbered per chapter, an appendix chapter)."""
    return r"""\documentclass[11pt]{report}
\usepackage{amsmath,amsthm,graphicx}
\newtheorem{theorem}{Theorem}[chapter]
\title{A Small Report on Chapter Numbering}
\author{Ada Example\thanks{Example University.}}
\date{}
\begin{document}
\maketitle
\begin{abstract}
This report probes numbering that restarts at every chapter.
\end{abstract}
\chapter{Introduction}
\label{ch:intro}
Chapter~\ref{ch:intro} states the problem. Equation~\eqref{eq:one} is the first equation.
\begin{equation}\label{eq:one}
E = mc^2
\end{equation}
\section{Setting}
The setting is simple. See Figure~\ref{fig:a}.
\begin{figure}[h]
\centering
\includegraphics[width=3cm]{trans.png}
\caption{The first chapter figure.}\label{fig:a}
\end{figure}
\begin{theorem}\label{thm:one}
Every probe prints its chapter number.
\end{theorem}
\chapter{Method}
\section{Approach}
Equation~\eqref{eq:two} restarts after the chapter change, and Table~\ref{tab:a} lists the values.
\begin{equation}\label{eq:two}
a^2 + b^2 = c^2
\end{equation}
\begin{table}[h]
\centering
\caption{Values per chapter.}\label{tab:a}
\begin{tabular}{ll}
chapter & value \\ one & 1 \\ two & 2
\end{tabular}
\end{table}
\begin{figure}[h]
\centering
\includegraphics[width=3cm]{trans.png}
\caption{The second chapter figure.}\label{fig:b}
\end{figure}
\begin{theorem}\label{thm:two}
Theorem numbers restart in each chapter, as in Theorem~\ref{thm:one}.
\end{theorem}
\appendix
\chapter{Extra material}
\begin{equation}\label{eq:app}
x = y
\end{equation}
\begin{figure}[h]
\centering
\includegraphics[width=3cm]{trans.png}
\caption{An appendix chapter figure.}\label{fig:c}
\end{figure}
See Figure~\ref{fig:c} and Equation~\eqref{eq:app}.
\end{document}
"""


def v_simauth(t: str) -> str:
    """R15: \\citeauthor* in numeric mode prints the cited authors' names inside the citation."""
    t = rep(t, "\\section{Related work}\n",
            "\\section{Related work}\n"
            "Probe author cite: \\citeauthor*{Hinton06} showed that deep belief nets train greedily "
            "\\citep{Hinton06}, and \\citeauthor{Bengio-2009-book} wrote the book.\n\n")
    return t


def v_simgraph(t: str) -> str:
    """Roles stored but not read yet: a custom graphics command, proof environment and thanks block."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: role probes ----\n"
            "\\newcommand{\\myfig}[2]{\\includegraphics[width=#1\\linewidth]{#2}}\n"
            "\\newenvironment{proofsketch}{\\par\\noindent\\emph{Proof sketch.}\\ }{\\hfill$\\square$\\par}\n"
            "\\newenvironment{thanksblock}{\\par\\noindent\\textbf{Thanks.}\\ }{\\par}\n"
            "% --------------------------------------\n")
    t = rep(t, "\\section{Advantages and disadvantages}",
            "\\subsection{Role probes}\n"
            "\\begin{figure}[h]\n\\centering\n\\myfig{.4}{trans.png}\n"
            "\\caption{Probe figure drawn through a custom graphics command.}\\label{fig:sim-myfig}\n\\end{figure}\n"
            "\\begin{proofsketch}\nBy construction both players reach the same optimum.\n\\end{proofsketch}\n\n"
            "\\begin{thanksblock}\nWe thank the probe reviewers for their careful reading.\n\\end{thanksblock}\n\n"
            "\\section{Advantages and disadvantages}")
    return t


def v_simfloat(t: str) -> str:
    """A float type numbered within sections (name, short caption) and hand-typed mentions of it."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: custom float within sections ----\n"
            "\\usepackage{newfloat}\n"
            "\\DeclareFloatingEnvironment[within=section,name={Supplementary Figure}]{suppfigure}\n"
            "% ------------------------------------------------------\n")
    t = rep(t, "\\section{Related work}\n",
            "\\section{Related work}\n"
            "Probe mentions: Supplementary Fig. 2.1 shows an overview and Suppl. Fig. 4.1 the proof sketch;"
            " Supplementary Figures 2.1 and 4.1 name both. Not floats of this paper: Supplementary Fig. 1,"
            " Suppl. Fig. 2 (the regular Figure 2 is another float) and Suppl. Fig. 9.\n\n"
            "\\begin{suppfigure}[h]\n\\centering\n\\includegraphics[width=4cm]{trans.png}\n"
            "\\caption{Overview.}\\label{sfig:one}\n\\end{suppfigure}\n\n")
    t = rep(t, "\\section{Theoretical Results}\n",
            "\\section{Theoretical Results}\n"
            "\\begin{suppfigure}[h]\n\\centering\n\\includegraphics[width=4cm]{trans.png}\n"
            "\\caption{Supplementary probe figure for the proof sketch.}\\label{sfig:two}\n\\end{suppfigure}\n"
            "The regular Fig. 1 is in the main text and Supp. Fig. 4.1 above is typed by hand.\n\n")
    return t


def v_simcont(t: str) -> str:
    """\\ContinuedFloat: a float that repeats the previous float's number, panels (c), (d) continue the letters."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: continued float, panel letters ----\n"
            "\\usepackage{caption}\n\\usepackage{subcaption}\n"
            "% ---------------------------------------------------------\n")
    panels = ("\\begin{subfigure}{.45\\linewidth}\\centering\\includegraphics[width=.9\\linewidth]{%s}"
              "\\caption{%s}\\label{fig:sim-cont-%s}\\end{subfigure}\n")
    t = rep(t, "\\section{Advantages and disadvantages}",
            "Probe panels: Figure~\\ref{fig:sim-c1} has two panels, Figure~\\ref{fig:sim-c2} continues it with two more"
            " and Figure~\\ref{fig:sim-c3} starts again.\n\n"
            "\\begin{figure}[h]\n\\centering\n"
            + panels % ("mnist_samples.png", "MNIST panel", "m") + panels % ("tfd_samples.png", "TFD panel", "t")
            + "\\caption{Probe first float.}\\label{fig:sim-c1}\n\\end{figure}\n"
            "\\begin{figure}[h]\n\\ContinuedFloat\n\\centering\n"
            + panels % ("cifar_full_samples.png", "CIFAR panel", "c") + panels % ("cifar_conv_samples.png", "Conv panel", "v")
            + "\\caption{Probe first float, continued.}\\label{fig:sim-c2}\n\\end{figure}\n"
            "\\begin{figure}[h]\n\\centering\n"
            + panels % ("mnist_samples.png", "Again one", "x") + panels % ("tfd_samples.png", "Again two", "y")
            + "\\caption{Probe second float.}\\label{fig:sim-c3}\n\\end{figure}\n\n"
            "\\section{Advantages and disadvantages}")
    return t


def v_envs(t: str) -> str:
    """Package environments and commands no real paper has: IEEEproof, IEEEeqnarray, empheq, tasks, a list of floats, a bibliography wrapper."""
    with tarfile.open(INPUT / "1406.2661v1.tar.gz") as tf:
        bbl = tf.extractfile("adversarial.bbl").read().decode("utf-8")
    bbl = rep(rep(bbl, "\\begin{thebibliography}", "\\begin{simrefs}"), "\\end{thebibliography}", "\\end{simrefs}")
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: environment probes ----\n"
            "\\usepackage{IEEEtrantools}\n\\usepackage{mathtools}\n\\usepackage{empheq}\n\\usepackage{tasks}\n"
            "\\usepackage{hologo}\n\\usepackage{nomencl}\n\\makenomenclature\n"
            "\\usepackage{newfloat}\n"
            "\\DeclareFloatingEnvironment[name={Supplementary Figure},listname={List of Supplementary Figures}]{suppfigure}\n"
            "\\usepackage{listings}\n"
            "\\lstnewenvironment{python}{\\lstset{language=Python,basicstyle=\\ttfamily\\small}}{}\n"
            "\\newlist{checklist}{enumerate}{1}\n\\setlist[checklist]{label=(\\roman*)}\n"
            "\\newenvironment{fundingnote}{\\par\\noindent\\textbf{Funding.}\\ }{\\par}\n"
            "\\newenvironment{simrefs}[1]{\\begin{thebibliography}{#1}}{\\end{thebibliography}}\n"
            "% --------------------------------------------\n")
    t = rep(t, "\\maketitle\n",
            "\\maketitle\n\n\\listoffigures\n\\listof{suppfigure}{List of Supplementary Figures}\n")
    t = rep(t, "\\section{Advantages and disadvantages}",
            "\\subsection{Environment probes}\n"
            "Typeset with \\hologo{XeLaTeX} and set apart by a package proof environment.\n"
            "\\nomenclature{$D$}{discriminator network}\n"
            "\\begin{IEEEeqnarray}{rCl}\n a &=& b + c \\label{eq:sim-ieee-a}\\\\\n d &=& e \\label{eq:sim-ieee-d}\n\\end{IEEEeqnarray}\n"
            "\\begin{empheq}[box=\\fbox]{align}\n x &= y + 1 \\label{eq:sim-emp-x}\\\\\n z &= 2 x\n\\end{empheq}\n"
            "Equations~\\eqref{eq:sim-ieee-a} and~\\eqref{eq:sim-emp-x} are numbered by their package environments.\n"
            "\\begin{IEEEproof}\nBoth sides agree term by term, so the claim holds.\n\\end{IEEEproof}\n"
            "\\begin{tasks}(2)\n\\task First task\n\\task Second task\n\\end{tasks}\n"
            "\\begin{checklist}\n\\item Sample noise.\n\\item Update the discriminator.\n\\end{checklist}\n"
            "\\begin{python}\ndef step(x):  # 50% of {the} time\n    return {\"d\": x}\n\\end{python}\n"
            "\\begin{suppfigure}[h]\n\\centering\n\\includegraphics[width=4cm]{trans.png}\n"
            "\\caption{Supplementary probe figure.}\\label{sfig:envs}\n\\end{suppfigure}\n\n"
            "\\section{Advantages and disadvantages}")
    t = rep(t, "Learning. Finally, we would like to thank Les Trois Brasseurs for stimulating our creativity.\n",
            "Learning. Finally, we would like to thank Les Trois Brasseurs for stimulating our creativity.\n"
            "\\begin{fundingnote}\nThis probe work was funded by a grant that does not exist.\n\\end{fundingnote}\n")
    t = rep(t, "{\\small\n\\bibliography{strings,strings-shorter,ml,aigaion-shorter}\n\\bibliographystyle{natbib}}",
            "{\\small\n" + bbl + "}")
    return t


def v_subfig(t: str) -> str:
    """Sub-panels: simple-letter sub captions, an uncaptioned first panel, \\subcaption inside minipages."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: sub-panel probes ----\n"
            "\\usepackage{caption}\n\\usepackage{subcaption}\n"
            "\\captionsetup[sub]{labelformat=simple}\n"
            "% ------------------------------------------\n")
    t = rep(t, "\\section{Advantages and disadvantages}",
            "Probe panels: Figure~\\ref{fig:sim-sf1} has an uncaptioned first panel, Figure~\\ref{fig:sim-sf2}"
            " puts \\texttt{\\textbackslash subcaption} inside minipages.\n\n"
            "\\begin{figure}[h]\n\\centering\n"
            "\\begin{subfigure}{.3\\linewidth}\\centering\\includegraphics[width=.9\\linewidth]{mnist_samples.png}\\end{subfigure}\n"
            "\\begin{subfigure}{.3\\linewidth}\\centering\\includegraphics[width=.9\\linewidth]{tfd_samples.png}"
            "\\caption{TFD panel}\\label{fig:sim-sf1-b}\\end{subfigure}\n"
            "\\begin{subfigure}{.3\\linewidth}\\centering\\includegraphics[width=.9\\linewidth]{cifar_full_samples.png}"
            "\\caption{CIFAR panel}\\label{fig:sim-sf1-c}\\end{subfigure}\n"
            "\\caption{Probe panels: the first has no caption, the others print simple letters.}\\label{fig:sim-sf1}\n\\end{figure}\n"
            "\\begin{figure}[h]\n\\centering\n"
            "\\begin{minipage}{.45\\linewidth}\\centering\\includegraphics[width=.9\\linewidth]{mnist_samples.png}"
            "\\subcaption{Left panel}\\label{fig:sim-sf2-a}\\end{minipage}\n"
            "\\begin{minipage}{.45\\linewidth}\\centering\\includegraphics[width=.9\\linewidth]{tfd_samples.png}"
            "\\subcaption{Right panel}\\label{fig:sim-sf2-b}\\end{minipage}\n"
            "\\caption{Probe minipage panels.}\\label{fig:sim-sf2}\n\\end{figure}\n"
            "Panels~\\ref{fig:sim-sf2-a} and~\\ref{fig:sim-sf2-b} are the two minipage panels.\n\n"
            "\\section{Advantages and disadvantages}")
    return t


def v_simmyfig(t: str) -> str:
    """Floats the paper defines itself: a `myfig` environment and a `\\figbox` macro (called twice) that open a figure."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: paper-defined floats ----\n"
            "\\newenvironment{myfig}{\\begin{figure}[h]\\centering}{\\end{figure}}\n"
            "\\newcommand{\\figbox}[3]{\\begin{figure}[h]\\centering\\includegraphics[width=4cm]{#1}\\caption{#2}\\label{#3}\\end{figure}}\n"
            "% ----------------------------------------------\n")
    t = rep(t, "\\section{Advantages and disadvantages}",
            "Probe floats: Figure~\\ref{fig:sim-mf1} is an environment float, Figures~\\ref{fig:sim-mf2} and "
            "\\ref{fig:sim-mf3} come from one macro called twice.\n\n"
            "\\begin{myfig}\n\\includegraphics[width=4cm]{trans.png}\n"
            "\\caption{Probe figure from the myfig environment.}\\label{fig:sim-mf1}\n\\end{myfig}\n"
            "\\figbox{mnist_samples.png}{Probe figure from the figbox macro, first call.}{fig:sim-mf2}\n"
            "\\figbox{tfd_samples.png}{Probe figure from the figbox macro, second call.}{fig:sim-mf3}\n\n"
            "\\section{Advantages and disadvantages}")
    return t


def v_simsubtab(t: str) -> str:
    """Sub-tables: a table float with panels (a), (b), a `\\ContinuedFloat` float with (c), (d), and a new float."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: table panels, continued float ----\n"
            "\\usepackage{caption}\n\\usepackage{subcaption}\n"
            "% ------------------------------------------------------\n")
    panel = ("\\begin{subtable}{.45\\linewidth}\\centering\\begin{tabular}{cc}%s\\end{tabular}"
             "\\caption{%s}\\label{tab:sim-st-%s}\\end{subtable}\n")
    t = rep(t, "\\section{Advantages and disadvantages}",
            "Probe table panels: Table~\\ref{tab:sim-s1} has two panels, Table~\\ref{tab:sim-s2} continues it with two more"
            " (Table~\\ref{tab:sim-st-d} is the last) and Table~\\ref{tab:sim-s3} starts again.\n\n"
            "\\begin{table}[h]\n\\centering\n"
            + panel % ("0.1 & 0.2 \\\\ 0.3 & 0.4", "Panel on error", "a") + panel % ("1.1 & 1.2 \\\\ 1.3 & 1.4", "Panel on loss", "b")
            + "\\caption{Probe first table.}\\label{tab:sim-s1}\n\\end{table}\n"
            "\\begin{table}[h]\n\\ContinuedFloat\n\\centering\n"
            + panel % ("2.1 & 2.2 \\\\ 2.3 & 2.4", "Panel on margin", "c") + panel % ("3.1 & 3.2 \\\\ 3.3 & 3.4", "Panel on rank", "d")
            + "\\caption{Probe first table, continued.}\\label{tab:sim-s2}\n\\end{table}\n"
            "\\begin{table}[h]\n\\centering\n"
            + panel % ("4.1 & 4.2 \\\\ 4.3 & 4.4", "Again one", "e") + panel % ("5.1 & 5.2 \\\\ 5.3 & 5.4", "Again two", "f")
            + "\\caption{Probe second table.}\\label{tab:sim-s3}\n\\end{table}\n\n"
            "\\section{Advantages and disadvantages}")
    return t


def v_simxparse(t: str) -> str:
    """Floats the paper defines with arguments: an xparse environment and command, and `\\newenvironment` with an optional argument."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: floats defined with arguments ----\n"
            "\\usepackage{xparse}\n"
            "\\NewDocumentEnvironment{xfig}{O{h} m}{\\begin{figure}[#1]\\centering}{\\caption{#2}\\end{figure}}\n"
            "\\NewDocumentCommand{\\xfigbox}{s m m m}{\\begin{figure}[h]\\centering\\includegraphics[width=4cm]{#2}"
            "\\caption{#3}\\label{#4}\\end{figure}}\n"
            "\\newenvironment{argfig}[1][h]{\\begin{figure}[#1]\\centering}{\\end{figure}}\n"
            "% -------------------------------------------------------\n")
    t = rep(t, "\\section{Advantages and disadvantages}",
            "Probe floats: Figure~\\ref{fig:sim-xp1} is an xparse environment, Figures~\\ref{fig:sim-xp2} and \\ref{fig:sim-xp3}"
            " come from one xparse command, Figure~\\ref{fig:sim-xp4} is an environment with an optional argument.\n\n"
            "\\begin{xfig}{Probe figure from the xparse environment.}\n\\includegraphics[width=4cm]{trans.png}\\label{fig:sim-xp1}\n\\end{xfig}\n"
            "\\xfigbox{mnist_samples.png}{Probe figure from the xparse command, first call.}{fig:sim-xp2}\n"
            "\\xfigbox*{tfd_samples.png}{Probe figure from the xparse command, second call.}{fig:sim-xp3}\n"
            "\\begin{argfig}\n\\includegraphics[width=4cm]{cifar_full_samples.png}\n"
            "\\caption{Probe figure from an environment with an optional argument.}\\label{fig:sim-xp4}\n\\end{argfig}\n\n"
            "\\section{Advantages and disadvantages}")
    return t


def v_simsubbox(t: str) -> str:
    """Table panels written with subcaption's `\\subcaptionbox` and a minipage `\\subcaption`, typed (a)/(b) minipages, a picture-only panel."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: table panels from package commands ----\n"
            "\\usepackage{caption}\n\\usepackage{subcaption}\n"
            "% ------------------------------------------------------------\n")
    t = rep(t, "\\section{Advantages and disadvantages}",
            "Probe table panels: Table~\\ref{tab:sim-sb1} uses \\texttt{\\textbackslash subcaptionbox}, Table~\\ref{tab:sim-sb2}"
            " a \\texttt{\\textbackslash subcaption} in each minipage, Table~\\ref{tab:sim-sb3} types its panel letters and"
            " Table~\\ref{tab:sim-sb4} has a panel that is a picture.\n\n"
            "\\begin{table}[h]\n\\centering\n"
            "\\subcaptionbox{Panel on error}{\\begin{tabular}{cc}0.1 & 0.2 \\\\ 0.3 & 0.4\\end{tabular}}\\hfill\n"
            "\\subcaptionbox{Panel on loss}{\\begin{tabular}{cc}1.1 & 1.2 \\\\ 1.3 & 1.4\\end{tabular}}\n"
            "\\caption{Probe table, subcaptionbox panels.}\\label{tab:sim-sb1}\n\\end{table}\n"
            "\\begin{table}[h]\n\\centering\n"
            "\\begin{minipage}{.45\\linewidth}\\centering\\begin{tabular}{cc}2.1 & 2.2\\end{tabular}"
            "\\subcaption{Left minipage panel}\\label{tab:sim-sb2-a}\\end{minipage}\n"
            "\\begin{minipage}{.45\\linewidth}\\centering\\begin{tabular}{cc}3.1 & 3.2\\end{tabular}"
            "\\subcaption{Right minipage panel}\\label{tab:sim-sb2-b}\\end{minipage}\n"
            "\\caption{Probe table, minipage panels.}\\label{tab:sim-sb2}\n\\end{table}\n"
            "\\begin{table}[h]\n\\centering\n"
            "\\begin{minipage}{.45\\linewidth}\\centering (a)\\\\ \\begin{tabular}{cc}4.1 & 4.2\\end{tabular}\\end{minipage}\n"
            "\\begin{minipage}{.45\\linewidth}\\centering (b)\\\\ \\begin{tabular}{cc}5.1 & 5.2\\end{tabular}\\end{minipage}\n"
            "\\caption{Probe table, typed panel letters.}\\label{tab:sim-sb3}\n\\end{table}\n"
            "\\begin{table}[h]\n\\centering\n"
            "\\begin{subtable}{.45\\linewidth}\\centering\\includegraphics[width=.9\\linewidth]{mnist_samples.png}"
            "\\caption{Picture panel}\\end{subtable}\n"
            "\\begin{subtable}{.45\\linewidth}\\centering\\begin{tabular}{cc}6.1 & 6.2\\end{tabular}\\caption{Table panel}\\end{subtable}\n"
            "\\caption{Probe table, a picture panel.}\\label{tab:sim-sb4}\n\\end{table}\n\n"
            "\\section{Advantages and disadvantages}")
    return t


def v_simsubfl(t: str) -> str:
    """Table panels written with subfig's `\\subfloat`: two captioned panels and an uncaptioned one."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: table panels with subfloat ----\n"
            "\\usepackage{caption}\n\\usepackage{subfig}\n"
            "% ----------------------------------------------------\n")
    t = rep(t, "\\section{Advantages and disadvantages}",
            "Probe table panels: Table~\\ref{tab:sim-sf1} has two captioned \\texttt{\\textbackslash subfloat} panels and one with no caption.\n\n"
            "\\begin{table}[h]\n\\centering\n"
            "\\subfloat[Panel on error\\label{tab:sim-sf1-a}]{\\begin{tabular}{cc}0.1 & 0.2 \\\\ 0.3 & 0.4\\end{tabular}}\\quad\n"
            "\\subfloat[Panel on loss\\label{tab:sim-sf1-b}]{\\begin{tabular}{cc}1.1 & 1.2 \\\\ 1.3 & 1.4\\end{tabular}}\\quad\n"
            "\\subfloat{\\begin{tabular}{cc}2.1 & 2.2\\end{tabular}}\n"
            "\\caption{Probe table, subfloat panels.}\\label{tab:sim-sf1}\n\\end{table}\n\n"
            "\\section{Advantages and disadvantages}")
    return t


def v_simappend(t: str) -> str:
    """An `appendices` environment (appendix package) that renumbers its figures as S1, S2, then a body section with one more figure."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: appendices environment ----\n"
            "\\usepackage[toc,page]{appendix}\n"
            "% ------------------------------------------------\n")
    t = rep(t, "\\section{Advantages and disadvantages}",
            "\\begin{appendices}\n\\renewcommand{\\thefigure}{S\\arabic{figure}}\\setcounter{figure}{0}\n"
            "\\section{Extra samples}\n"
            "\\begin{figure}[h]\n\\centering\\includegraphics[width=4cm]{mnist_samples.png}\n"
            "\\caption{Probe first appendix figure.}\\label{fig:sim-ap1}\n\\end{figure}\n"
            "\\section{More samples}\n"
            "\\begin{figure}[h]\n\\centering\\includegraphics[width=4cm]{tfd_samples.png}\n"
            "\\caption{Probe second appendix figure.}\\label{fig:sim-ap2}\n\\end{figure}\n"
            "\\end{appendices}\n\n"
            "\\section{Advantages and disadvantages}\n"
            "Probe figures: Figures~\\ref{fig:sim-ap1} and~\\ref{fig:sim-ap2} are in the appendix, Figure~\\ref{fig:sim-ap3}"
            " comes after it and goes on with the arabic counter.\n"
            "\\begin{figure}[h]\n\\centering\\includegraphics[width=4cm]{cifar_full_samples.png}\n"
            "\\caption{Probe figure after the appendices environment.}\\label{fig:sim-ap3}\n\\end{figure}\n")
ALG_BLOCK_RE = r"\\begin\{algorithm\}\[ht\].*?\\end\{algorithm\}"
ALG_CAPTION = (r"\caption{\small Minibatch stochastic gradient descent training of generative adversarial nets. "
               r"The number of steps to apply to the discriminator, $k$, is a hyperparameter.}")


def v_simalgstar(t: str) -> str:
    """The base paper's algorithm written as a starred float: \\begin{algorithm*}[ht] ... \\end{algorithm*} (renamed algorithmic keyword as in `_alg`)."""
    t = v_simalg(t)
    t, a = re.subn(r"\\begin\{algorithm\}\[ht\]", lambda m: "\\begin{algorithm*}[ht]", t, count=1)
    t, b = re.subn(r"\\end\{algorithm\}", lambda m: "\\end{algorithm*}", t, count=1)
    if a != 1 or b != 1:
        raise SystemExit("algorithm float not found")
    return t


def v_simalg2(t: str) -> str:
    """algorithm2e keywords that print: \\KwIn / \\KwOut / \\KwRet renamed with \\SetKwInOut and \\SetKw, \\For, \\KwData, \\Return left at their defaults."""
    import re
    t = rep(t, "\\usepackage{algorithm}\n\\usepackage{algorithmic}\n",
            "% ---- latex-jats sim: algorithm2e keyword probes ----\n"
            "\\usepackage[ruled,vlined]{algorithm2e}\n"
            "\\SetKwInOut{KwIn}{Given}\n\\SetKwInOut{KwOut}{Result}\n\\SetKw{KwRet}{give back}\n"
            "% -----------------------------------------------------\n")
    block = ("\\begin{algorithm}[ht]\n" + ALG_CAPTION + "\n\\label{alg:AGF}\n"
             "\\KwIn{the number of discriminator steps $k$}\n"
             "\\KwOut{the trained generator $G$}\n"
             "\\KwData{minibatches of noise and of data}\n"
             "\\For{number of training iterations}{\n"
             "  \\For{$k$ steps}{\n"
             "    Sample a minibatch of $m$ noise samples from the noise prior\\;\n"
             "    Update the discriminator by ascending its stochastic gradient\\;\n"
             "  }\n"
             "  Update the generator by descending its stochastic gradient\\;\n"
             "}\n"
             "\\KwRet{the generator $G$}\\;\n"
             "\\Return{the trained pair}\n"
             "\\end{algorithm}")
    t, n = re.subn(ALG_BLOCK_RE, lambda m: block, t, count=1, flags=re.S)
    if n != 1:
        raise SystemExit("algorithm block not found")
    return t


def v_simalg2p(t: str) -> str:
    """algpseudocode keywords that print: \\Require, \\For, \\EndFor, \\Return with \\algorithmicend and \\algorithmicreturn renamed (an umlaut among them)."""
    import re
    t = rep(t, "\\usepackage{algorithmic}\n",
            "% ---- latex-jats sim: algpseudocode keyword probes ----\n"
            "\\usepackage{algpseudocode}\n"
            "\\algrenewcommand\\algorithmicrequire{\\textbf{Eingabe:}}\n"
            "\\algrenewcommand\\algorithmicend{\\textbf{Ende}}\n"
            "\\algrenewcommand\\algorithmicreturn{\\textbf{zur\\\"uck}}\n"
            "% ------------------------------------------------------\n")
    block = ("\\begin{algorithm}[ht]\n" + ALG_CAPTION + "\n\\label{alg:AGF}\n"   # after the caption: inside algpseudocode's algorithmic the counter is the line counter (prints "Algorithm 0")
             "\\begin{algorithmic}\n"
             "\\Require{the number of discriminator steps $k$}\n"
             "\\For{number of training iterations}\n"
             "  \\For{$k$ steps}\n"
             "    \\State Sample a minibatch of $m$ noise samples from the noise prior.\n"
             "    \\State Update the discriminator by ascending its stochastic gradient.\n"
             "  \\EndFor\n"
             "  \\State Update the generator by descending its stochastic gradient.\n"
             "\\EndFor\n"
             "\\State \\Return the trained generator\n"
             "\\end{algorithmic}\n"
             "\\end{algorithm}")
    t, n = re.subn(ALG_BLOCK_RE, lambda m: block, t, count=1, flags=re.S)
    if n != 1:
        raise SystemExit("algorithm block not found")
    return t


def v_simlang(t: str) -> str:
    """German paper: babel ngerman prints Abbildung, Tabelle, Literatur, Zusammenfassung, Beweis; \\autoref and \\cref names come out German."""
    t = rep(t, "\\documentclass{article} % For LaTeX2e\n",
            "\\documentclass{article} % For LaTeX2e\n\\usepackage[T1]{fontenc}\n\\usepackage[ngerman]{babel}\n")
    t = rep(t, "\\newcommand{\\fix}{\\marginpar{FIX}}",
            "% ---- latex-jats sim: language probes (autoref and cleveref names follow babel) ----\n"
            "\\usepackage{hyperref}\n\\usepackage[ngerman]{cleveref}\n"
            "\\makeatletter\n\\renewenvironment{abstract}{\\centerline{\\large\\bfseries\\abstractname}\\vspace{0.5ex}\\begin{quote}}{\\par\\end{quote}}\n\\makeatother\n"
            "% -------------------------------------------------------------------------------\n"
            "\\newcommand{\\fix}{\\marginpar{FIX}}")
    t = rep(t, "\\section{Conclusions and future work}",
            "\\subsection{Sprachproben}\n"
            "Wie \\autoref{fig:visuals1} und \\autoref{table:parzen} zeigen (\\autoref{sec:theory}), "
            "siehe auch \\cref{fig:visuals1}, \\cref{fig:visuals1,fig:visuals3} und \\Cref{table:parzen}; "
            "die Gleichung \\cref{eq:optimal-D} gilt.\n\n"
            "\\section{Conclusions and future work}")
    return t


def v_simmarks(t: str) -> str:
    """Script marks in the title and the authors: ${}^{13}$C and CO$_2$ in the title, $^{1,2}$, $^{12}$ and $^{1}$ on the authors and affiliations."""
    t = rep(t, "\\title{Generative Adversarial Nets}",
            "\\title{Generative Adversarial Nets for ${}^{13}$C Tracing and CO$_2$ Capture}")
    t = rep(t, "Ian J. Goodfellow,\n", "Ian J. Goodfellow$^{1,2}$,\n")
    t = rep(t, "Mehdi Mirza,", "Mehdi Mirza$^{12}$,")
    t = rep(t, "Montr\\'eal, QC H3C 3J7 \\\\\n",
            "Montr\\'eal, QC H3C 3J7 \\\\\n"
            "$^{1}$Universit\\'e de Montr\\'eal \\quad $^{2}$Probe Laboratory \\quad $^{12}$Joint Probe Institute \\\\\n")
    return t


def v_simlists(t: str) -> str:
    """Generated lists that print: contents, list of figures and list of tables (the nips style empties \\addcontentsline, restored here)."""
    t = rep(t, "\\usepackage{bm}\n", "\\usepackage{bm}\n\\makeatletter\\let\\sim@acl\\addcontentsline\\makeatother\n")
    t = rep(t, "\\usepackage{nips14submit_e,times}\n",
            "\\usepackage{nips14submit_e,times}\n\\makeatletter\\let\\addcontentsline\\sim@acl\\makeatother\n")
    t = rep(t, "\\maketitle\n", "\\maketitle\n\\tableofcontents\n\\listoffigures\n\\listoftables\n")
    return t


def v_simtitle(t: str) -> str:
    """Title and first authors written through the paper's own macros: \\title{\\papertitle} (an emphasised word and a formula) and \\author{\\leadauthors ...}."""
    t = rep(t, "\\title{Generative Adversarial Nets}",
            "% ---- latex-jats sim: front-matter macros ----\n"
            "\\newcommand{\\papertitle}{Generative \\emph{Adversarial} Nets for $\\mathcal{G}$ and $\\mathcal{D}$}\n"
            "\\newcommand{\\leadauthors}{Ian J. Goodfellow, \\ \\ Jean Pouget-Abadie\\thanks{Visiting from Ecole Polytechnique.}}\n"
            "% ---------------------------------------------\n"
            "\\title{\\papertitle}")
    t = rep(t, "\\author{\nIan J. Goodfellow,\n\\ \\  Jean Pouget-Abadie\\thanks{Jean Pouget-Abadie is visiting Universit\\'e de Montr\\'eal from Ecole Polytechnique.\n},\\ \\  Mehdi Mirza,",
            "\\author{\n\\leadauthors,\\ \\  Mehdi Mirza,")
    return t


def v_simdotless(t: str) -> str:
    """Figure numbers printed without a dot or a section: S1, S2, ... (\\renewcommand{\\thefigure}{S\\arabic{figure}}), and tables T1, T2."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: dotless numbering probes ----\n"
            "\\renewcommand{\\thefigure}{S\\arabic{figure}}\n\\renewcommand{\\thetable}{T\\arabic{table}}\n"
            "% --------------------------------------------------\n")
    return t


MYPLOT_STY = r"""% latex-jats sim: a local package whose environment wraps a tikz drawing
\NeedsTeXFormat{LaTeX2e}
\ProvidesPackage{myplot}[2026/12/22 sim]
\RequirePackage{tikz}
\newenvironment{myplot}[1][1]{\begin{tikzpicture}[scale=#1]\draw[->] (0,0) -- (3,0);\draw[->] (0,0) -- (0,2);}{\end{tikzpicture}}
"""


def v_drawing(t: str) -> str:
    """Drawings behind a wrapper: a local package environment, the paper's own environment and command that wrap tikz, and a package circuit (quantikz)."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: drawings behind wrappers ----\n"
            "\\usepackage{tikz}\n\\usepackage{quantikz}\n\\usepackage{myplot}\n"
            "\\newenvironment{plotbox}[1]{\\begingroup\\small\\begin{tikzpicture}[scale=#1]}{\\end{tikzpicture}\\endgroup}\n"
            "\\newcommand{\\dotpic}[2]{\\begin{tikzpicture}\\node[draw] at (0,0) {#1};\\draw (0,0) -- (#2,0);\\end{tikzpicture}}\n"
            "% --------------------------------------------------\n")
    t = rep(t, "\\section{Advantages and disadvantages}",
            "Probe drawings: Figure~\\ref{fig:sim-dr1} is drawn by an environment of a local package, Figure~\\ref{fig:sim-dr2} by an"
            " environment of the paper, a command draws the small picture \\dotpic{a}{1} here, and Figure~\\ref{fig:sim-dr3} is a"
            " circuit from a package.\n\n"
            "\\begin{figure}[h]\n\\centering\n\\begin{myplot}[1.2]\n\\draw (0,0) .. controls (1,1) and (2,0) .. (3,1);\n\\end{myplot}\n"
            "\\caption{Probe drawing from a local package environment.}\\label{fig:sim-dr1}\n\\end{figure}\n"
            "\\begin{figure}[h]\n\\centering\n\\begin{plotbox}{1.5}\n\\draw (0,0) rectangle (2,1);\\draw (0,0) -- (2,1);\n\\end{plotbox}\n"
            "\\caption{Probe drawing from an environment of the paper.}\\label{fig:sim-dr2}\n\\end{figure}\n"
            "\\begin{figure}[h]\n\\centering\n\\begin{quantikz}\n\\lstick{$q_0$} & \\gate{H} & \\ctrl{1} & \\qw \\\\\n"
            "\\lstick{$q_1$} & \\qw & \\targ{} & \\qw\n\\end{quantikz}\n"
            "\\caption{Probe drawing from a package environment.}\\label{fig:sim-dr3}\n\\end{figure}\n\n"
            "\\section{Advantages and disadvantages}")
    return t


def v_drawingpgf(t: str) -> str:
    """Drawings behind a LOCAL wrapper of non-static pgf code (open item e5): the paper's own environment `sketchbox` and command `\\sketchdot` wrap `pgfpicture` (no tikzpicture in their begin code, so no code reads them: only a verified model `drawing` row, proven by the compile and the witness, renders them), plus a text environment `callout` that no row may turn into a picture."""
    t = rep(t, "\\usepackage{graphicx}\n",
            "\\usepackage{graphicx}\n"
            "% ---- latex-jats sim: drawings behind local wrappers of pgf code ----\n"
            "\\usepackage{tikz}\n"
            "\\newenvironment{sketchbox}{\\begin{pgfpicture}\\pgfsetlinewidth{1pt}}{\\pgfusepath{stroke}\\end{pgfpicture}}\n"
            "\\newcommand{\\sketchdot}[1]{\\begin{pgfpicture}\\pgfpathcircle{\\pgfpoint{0cm}{0cm}}{#1}\\pgfusepath{fill}\\end{pgfpicture}}\n"
            "\\newenvironment{callout}{\\begin{quote}\\itshape}{\\end{quote}}\n"
            "% -------------------------------------------------------------------\n")
    t = rep(t, "\\section{Advantages and disadvantages}",
            "Probe drawings: Figure~\\ref{fig:sim-dp1} is drawn by an environment of the paper around pgf code, a command draws the"
            " small dot \\sketchdot{2pt} here, and the next sentence sits in a text environment.\n\n"
            "\\begin{callout}The callout holds only words and must stay text.\\end{callout}\n\n"
            "\\begin{figure}[h]\n\\centering\n\\begin{sketchbox}\n"
            "\\pgfpathmoveto{\\pgfpoint{0cm}{0cm}}\\pgfpathlineto{\\pgfpoint{3cm}{1.5cm}}\\pgfpathlineto{\\pgfpoint{4cm}{0cm}}\n"
            "\\end{sketchbox}\n"
            "\\caption{Probe drawing from a local environment around pgf code.}\\label{fig:sim-dp1}\n\\end{figure}\n\n"
            "\\section{Advantages and disadvantages}")
    return t


VARIANTS = {
    "1406.2661v1_simnum": ("1406.2661v1", "adversarial.tex", v_simnum, {}),
    "1406.2661v1_simfacts": ("1406.2661v1", "adversarial.tex", v_simfacts, {"simfront.sty": SIMFRONT_STY}),
    "2610.35187v1_simrefs": ("2610.35187v1", "draft.tex", v_simrefs_tex, {}),
    "1406.2661v1_simcites": ("1406.2661v1", "adversarial.tex", v_simcites, {}),
    "1406.2661v1_simfront": ("1406.2661v1", "adversarial.tex", v_simfront, {"simfront2.sty": SIMFRONT2_STY}),
    "1406.2661v1_simbook": ("1406.2661v1", "adversarial.tex", v_simbook, {}),
    "1406.2661v1_simauth": ("1406.2661v1", "adversarial.tex", v_simauth, {}),
    "1406.2661v1_simgraph": ("1406.2661v1", "adversarial.tex", v_simgraph, {}),
    "1406.2661v1_simfloat": ("1406.2661v1", "adversarial.tex", v_simfloat, {}),
    "1406.2661v1_alg": ("1406.2661v1", "adversarial.tex", v_simalg, {}),
    "1406.2661v1_algstar": ("1406.2661v1", "adversarial.tex", v_simalgstar, {}),
    "1406.2661v1_simcont": ("1406.2661v1", "adversarial.tex", v_simcont, {}),
    "1406.2661v1_envs": ("1406.2661v1", "adversarial.tex", v_envs, {}),
    "1406.2661v1_subfig": ("1406.2661v1", "adversarial.tex", v_subfig, {}),
    "1406.2661v1_simmyfig": ("1406.2661v1", "adversarial.tex", v_simmyfig, {}),
    "1406.2661v1_simsubtab": ("1406.2661v1", "adversarial.tex", v_simsubtab, {}),
    "1406.2661v1_simxparse": ("1406.2661v1", "adversarial.tex", v_simxparse, {}),
    "1406.2661v1_simsubbox": ("1406.2661v1", "adversarial.tex", v_simsubbox, {}),
    "1406.2661v1_simsubfl": ("1406.2661v1", "adversarial.tex", v_simsubfl, {}),
    "1406.2661v1_simappend": ("1406.2661v1", "adversarial.tex", v_simappend, {}),
    "1406.2661v1_alg2": ("1406.2661v1", "adversarial.tex", v_simalg2, {}),
    "1406.2661v1_alg2p": ("1406.2661v1", "adversarial.tex", v_simalg2p, {}),
    "1406.2661v1_lang": ("1406.2661v1", "adversarial.tex", v_simlang, {}),
    "1406.2661v1_marks": ("1406.2661v1", "adversarial.tex", v_simmarks, {}),
    "1406.2661v1_lists": ("1406.2661v1", "adversarial.tex", v_simlists, {}),
    "1406.2661v1_drawing": ("1406.2661v1", "adversarial.tex", v_drawing, {"myplot.sty": MYPLOT_STY}),
    "1406.2661v1_simtitle": ("1406.2661v1", "adversarial.tex", v_simtitle, {}),
    "1406.2661v1_simdotless": ("1406.2661v1", "adversarial.tex", v_simdotless, {}),
    "1406.2661v1_drawingpgf": ("1406.2661v1", "adversarial.tex", v_drawingpgf, {}),
}
BIB_EDITS = {"2610.35187v1_simrefs": ("ref.bib", v_simrefs_bib)}


def build(name: str, do_compile: bool) -> None:
    base, main, fn, extra = VARIANTS[name]
    work = OUT / name
    shutil.rmtree(work, ignore_errors=True)
    work.mkdir(parents=True)
    with tarfile.open(INPUT / f"{base}.tar.gz") as tf:
        tf.extractall(work, filter="data")
    src = (work / main).read_text(encoding="utf-8")
    header = (f"% latex-jats SIMULATION PAPER {name} (2026-12-14), made from arXiv {base}.\n"
              f"% Purpose: probes for REVIEW_2026-12-14.md fixes and DIGEST_V5_DESIGN.md facts. {fn.__doc__}\n")
    (work / main).write_text(header + fn(src), encoding="utf-8")
    for fname, body in extra.items():
        (work / fname).write_text(body, encoding="utf-8")
    if name in BIB_EDITS:
        bname, bfn = BIB_EDITS[name]
        (work / bname).write_text(bfn((work / bname).read_text(encoding="utf-8")), encoding="utf-8")
    files = sorted(p for p in work.iterdir() if p.is_file())
    with tarfile.open(OUT / f"{name}.tar.gz", "w:gz") as tf:
        for p in files:
            tf.add(p, arcname=p.name)
    if do_compile:
        build_dir = OUT / f"{name}.build"
        shutil.rmtree(build_dir, ignore_errors=True)
        shutil.copytree(work, build_dir)
        cmd = ["docker", "run", "--rm", "--network", "none", "-v", f"{build_dir}:/work", "-w", "/work",
               tex_docker.ensure_image(), "sh", "-c",
               f"pdflatex -interaction=nonstopmode {main} >/dev/null; "
               f"if ls *.bib >/dev/null 2>&1; then bibtex {main[:-4]} > bib.log; fi; "
               f"pdflatex -interaction=nonstopmode {main} >/dev/null; "
               f"pdflatex -interaction=nonstopmode {main} > run.log; echo exit=$?"]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
        print(r.stdout.strip(), r.stderr.strip()[-500:])
        pdf = build_dir / main.replace(".tex", ".pdf")
        if pdf.exists():
            shutil.copy(pdf, OUT / f"{name}.pdf")
            print("pdf:", OUT / f"{name}.pdf")
        log = (build_dir / main.replace(".tex", ".log")).read_text(errors="replace")
        errs = [ln for ln in log.splitlines() if ln.startswith("!") or "undefined" in ln.lower()]
        print("errors/undefined:", errs[:20])


if __name__ == "__main__":
    names = [a for a in sys.argv[1:] if not a.startswith("-")]
    if not names or "-h" in sys.argv or "--help" in sys.argv or names[0] not in VARIANTS:
        print(__doc__)
        print("variants:\n  " + "\n  ".join(sorted(VARIANTS)))
        sys.exit(0 if ("-h" in sys.argv or "--help" in sys.argv) else 2)
    build(names[0], "--compile" in sys.argv)
