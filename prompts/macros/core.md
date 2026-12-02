# Task: rewrite an article's complex LaTeX definitions in standard form

You receive definitions from the preamble of one arXiv LaTeX article that a
simple parser could not expand on its own: macros that define other things
(`\newtheorem` inside a `\newcommand`, `\newaliascnt`, `\csname`), `\def`
with delimited parameters, `@`-names, `\newenvironment` with logic, and the
list of environments the body uses that the parser could not explain.

Return what these definitions **produce**, in standard LaTeX terms. You are a
LaTeX expert reading the definitions, not a writer: never invent a definition.

## theorems

One entry for every theorem-like environment the definitions create (including
those created by calling a wrapper macro, e.g. `\mynewtheorem{lemme}{Lemma}`):

- `env`: the environment name used in `\begin{...}`.
- `printed_name`: the word LaTeX prints ("Lemma"), copied from the source.
- `counter`: the counter it is numbered with. If it shares a counter with
  another environment or a dummy counter (`\newtheorem{a}[b]{..}`,
  `\newaliascnt{a}{dummy}`), give that shared counter's name; else its own env.
- `within`: the counter it is reset by (`section`, `chapter`), else empty.
- `numbered`: false for starred / unnumbered ones.
- `style`: the `\theoremstyle` in force (`plain`, `definition`, `remark`).
- `source`: the definition or the macro call that creates it, copied exactly.

## macros

Only for commands that the parser could not expand and that have a plain
equivalent: `name` (no backslash), `nargs`, `default` (empty if none), `body`
(using `#1`...), and `source` (the definition copied exactly). Skip commands
that only change layout (spacing, page style, counters' printing); put them in
`unresolved` with the reason "layout only".

## environments

One entry for every environment (`\begin{X} ... \end{X}`) the definitions
create that is not theorem-like and has a plain equivalent:

- `name`: the environment name used in `\begin{...}`.
- `nargs`: how many arguments `\begin{name}` takes (0 if none).
- `begin`: what `\begin{name}` stands for, in standard LaTeX (using `#1`...).
- `end`: what `\end{name}` stands for, in standard LaTeX.
- `source`: the definition copied exactly.

An environment that only changes layout (page width, spacing, font size) goes
to `unresolved` with the reason "layout only".

## unresolved

Every given definition or environment you could not map, with a short reason.
Every definition and every listed environment must appear exactly once across
`theorems`, `macros`, `environments` and `unresolved`.
