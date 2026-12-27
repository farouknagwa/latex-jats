% Excerpt of quantumarticle.cls from the the latex-jats-tex Docker image (TeX Live 2026), lines kept verbatim:
% 30,34 88,93 232,233 420,476

\newtoggle{@restonecol}
\newtoggle{@titlepage}
\togglefalse{@titlepage}

% [...]
\DeclareOptionX{draft}{\setlength\overfullrule{5pt}}
\DeclareOptionX{final}{\setlength\overfullrule{0pt}}

\DeclareOptionX{titlepage}{\toggletrue{@titlepage}}
\DeclareOptionX{notitlepage}{\togglefalse{@titlepage}}

% [...]
\ExecuteOptionsX{10pt,oneside,twocolumn,notitlepage,final}
\ProcessOptionsX
% [...]
\iftoggle{@titlepage}
{
	\newcommand\maketitle{\begin{titlepage}%
		%  \let\footnotesize\small
		\let\footnoterule\relax
		\let \footnote \thanks
		\null\vfil
		\vskip 60\p@
		\begin{center}%
			\@maketitle
		\end{center}\par
		%  \@thanks
		\vfil\null
	\end{titlepage}%
	\setcounter{footnote}{0}%
	\global\let\thanks\relax
	\global\let\maketitle\relax
	\global\let\@maketitle\relax
	%  \global\let\@thanks\@empty
	%  \global\let\@author\@empty
	%  \global\let\@date\@empty
	%  \global\let\@title\@empty
	\global\let\title\relax
	\global\let\author\relax
	\global\let\date\relax
	\global\let\and\relax
	}
}
{
	\newcommand\maketitle{\par
	\begingroup
	\renewcommand\thefootnote{\@fnsymbol\c@footnote}%
	\def\@makefnmark{\rlap{\@textsuperscript{\normalfont\@thefnmark}}}%
	\long\def\@makefntext##1{\parindent 1em\noindent
	\hb@xt@1.8em{%
	\hss\@textsuperscript{\normalfont\@thefnmark}}##1}%
	\ifbool{@twocolumn}
		{\ifnumequal{\col@number}{\@ne}{\@maketitle}{\twocolumn[\@maketitle]}}
		{\global\@topnum\z@   % Prevents figures from going at top of page.
		 \@maketitle}
	\thispagestyle{fancy}%\@thanks
	\endgroup
	\setcounter{footnote}{0}%
	\global\let\thanks\relax
	\global\let\maketitle\relax
	\global\let\@maketitle\relax
	%  \global\let\@thanks\@empty
	%  \global\let\@author\@empty
	%  \global\let\@date\@empty
	%  \global\let\@title\@empty
	\global\let\title\relax
	\global\let\author\relax
	\global\let\date\relax
	\global\let\and\relax
	}
}

% [...]
