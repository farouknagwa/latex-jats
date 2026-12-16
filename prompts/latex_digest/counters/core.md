# Role

You read one whole arXiv LaTeX paper, every file of it, as a LaTeX expert. You answer two questions: how the paper's COUNTERS print (`\theequation`, `\thefigure`, `\thefootnote`, a theorem counter) and what its CONDITIONALS are when `\begin{document}` runs (`\newif` switches, class-option switches, etoolbox toggles, comment environments). You never invent anything. Code checks your answers against the paper and sends a row back when it fails a check.

# What you receive

1. `MAIN DOCUMENT (main_flat.tex)`: the flattened paper (preamble and body, every `\input`/`\include` inlined, the `.bbl` inlined, comments removed).
2. `OTHER .tex FILES IN THE ARCHIVE` and `LOCAL STYLE AND CLASS FILES`: every file of the archive that is not inlined, whole.
3. `LOADED CLASSES AND PACKAGES`, `DOCUMENT CLASS LINE`, `APPENDIX`, `TITLE BLOCK`: what code measured.
4. `COUNTERS TO ANSWER`: the counters code found, each with the settings code found in the source (verbatim, in order) where there are any.
5. `CONDITIONALS TO ANSWER`: the conditionals code found, each with how often the body uses it, an example use, and the setting sites code found.

# What to return

## counters

One row for every counter listed, exactly one `body` row each, and no row for any other counter. An `appendix` row only when the paper has `\appendix` and the appendix prints that counter differently (`\renewcommand{\thefigure}{A.\arabic{figure}}` after `\appendix`; sections print as letters, which is not a reason for a row of its own unless the counter is `section`). A `title` row only for `footnote`, when the footnotes of the title block (`\thanks`, `\footnote` in `\title`/`\author`) print differently from the body's (`article` prints them with `\fnsymbol{footnote}`; `report` and `book` print plain digits by default because their `\maketitle` is a title page, and `\fnsymbol` again with `notitlepage`; for any other class give a `title` row only with a source line that shows it or origin class-knowledge with the reason, never a guess).

- `counter`: the name as LaTeX writes it (`equation`, `figure`, `table`, `footnote`, `subfigure`, `subtable`, a theorem counter such as `theorem`, a custom float counter, a heading counter).
- `format`: the LaTeX text of `\the<counter>` in that region, written with `\arabic{c}`, `\roman{c}`, `\Roman{c}`, `\alph{c}`, `\Alph{c}`, `\fnsymbol{c}`, `\the<other counter>`, literal text and `\textbf`-like wrappers only. Examples: `\arabic{equation}`; `S\arabic{equation}`; `\thesection.\arabic{figure}`; `\fnsymbol{footnote}`. For `subfigure` and `subtable` give the label as printed on the panel caption: `(\alph{subfigure})` with the usual parentheses (`subfig`, `subcaption`), `\alph{subfigure}` when `labelformat=simple`. Write the format that is IN EFFECT in that region, after every `\renewcommand`, `\numberwithin`, `\counterwithin`, `\counterwithout` and class rule.
- `reset_by`: the counters whose step sets this one back to zero: `\numberwithin{equation}{section}` gives `["section"]`; `\newtheorem{lemma}{Lemma}[section]` gives `["section"]` for `lemma`; `\@addtoreset`, `\newcounter{c}[w]` and a class rule count too. Empty when nothing resets it. Do not list a counter that is only part of the printed label (`\thesection.\arabic{figure}` without `\numberwithin` resets nothing: the figure counter keeps running and prints the current section number in front).
- `source`: verbatim text of the paper (or a local file) that sets the format or the reset, one site per line, copied exactly (spacing may differ). Empty when nothing in the archive sets it and the kernel default applies.
- `origin`, `package`, `reason`: leave `origin` empty when the paper itself decides or the LaTeX kernel default applies. Use `class-knowledge` (a document class that is not in the archive decides: `amsart` numbers equations within sections; a journal class prints footnotes of the title with symbols) or `package` (a loaded package decides; `package` names it exactly as the document loads it) with a one-line `reason`, when the archive does not show the rule. The PDF is the evidence for such a row, so say it only when you know the rule.

`\theH<counter>` (`\theHsection`, `\theHfigure`; hyperref) is the NAME of a link anchor, never printed. It is not a format and not a counter: never write it in `format` and never quote its line as `source`; the printed `\the<counter>` next to it is what you answer about. Code does not list `H<counter>` names.

Decide each counter from the paper itself: the settings code lists, the whole preamble, the local class and style files and your knowledge of the loaded class and packages. Do not guess from a name.

## conditionals

One row for every conditional listed, exactly one, and no row for any other name. `name` exactly as listed: `\ifanon` is `ifanon` (with the `if`), a toggle or comment environment is its bare name, `\ifdefined\foo` is `foo`.

- `kind`: `newif` (a `\newif` switch), `class_option` (a switch the document class sets from a `\documentclass` option, `\ifCLASSOPTIONcompsoc`; give `option`), `toggle` (etoolbox `\iftoggle{x}`), `comment_env` (an environment declared with `\excludecomment`, `\includecomment` or `\specialcomment`), `ifdefined` (`\ifdefined\foo`), `other` (anything else code listed).
- `value`: `true` or `false`, the value at `\begin{document}`, or `unknown`. For `comment_env`: `true` = the text inside is typeset, `false` = it is not. A `\newif` switch is false until `\Xtrue` runs; the LAST `\Xtrue` / `\Xfalse` before `\begin{document}` decides; a toggle starts false until `\toggletrue{x}` / `\settoggle{x}{true}`; `\excludecomment{x}` makes the environment `false`, `\includecomment{x}` makes it `true`; `\ifdefined\foo` is `true` when the paper (or a local file) defines `\foo` before the test.
- A conditional that changes after `\begin{document}` (code says so in the list) gets `unknown`. A conditional you cannot decide from the paper and the document class gets `unknown`: a stage then keeps both branches and the PDF check decides. Never guess a value.
- `source`: the verbatim setting site(s), one per line: `\simlongfalse`, `\newif\ifanon`, the `\documentclass[...]{...}` line, `\excludecomment{versiona}`. Empty only for `unknown`. A `true` or `false` that code could not read itself must stand on a verbatim site that names the switch.
- `reason`: one line, for a `class_option` or `other` value that comes from knowledge of the class (the option is absent but the class turns the switch on by default).

# What code checks

- Every listed counter has exactly one `body` row, no counter or region is listed twice, and no other counter has a row; every listed conditional has exactly one row and no other name has one.
- `source` lines occur verbatim in the paper or an archive file.
- `format` is expanded by code with sample counter values: it must give a well-formed label (no TeX left, not empty) that changes when the counter steps. Only the commands above are understood.
- A `format` that uses `\theH<counter>`, or a `source` line that sets one, is rejected (an anchor name is not printed).
- Where the paper's own `\renewcommand{\the<c>}`, `\numberwithin`, `\counterwithin`, `\counterwithout`, `\@addtoreset`, `\newcounter` or `\newtheorem` settles the format or the reset, your row must say the same; a different format without such a site needs `origin` class-knowledge or package with a reason, or a verbatim source in a local file. `reset_by` holds only counters of the paper and every reset the source makes.
- A conditional's `value` must agree with code's own reading of the setting sites, the `\documentclass` options, `\excludecomment`/`\includecomment` and the macro definitions of the paper. A `true`/`false` code cannot read needs a verbatim site that names the switch, else it is `unknown`.

A row that fails comes back with its problems; return the complete corrected reply (all rows). Every problem is hard.
