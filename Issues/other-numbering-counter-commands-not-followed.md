# Some counter commands for equations, footnotes, figures and sections are not followed

**Closed 2026-12-07** for preamble `\setcounter{equation}`, `\counterwithout{equation}`, counter-only macros (`\skipeq`), and `\footnote[n]` (except `[0]`, which stays the 1404 MSC skip).

**Closed 2026-12-10** for the same small `\thefigure` / `\thetable` family as equations (`\arabic{figure}`, `\thesection.\arabic{figure}`, `\arabic{section}.\arabic{figure}` when the section label is already digits, and a fixed `B.\arabic{figure}` prefix). Unknown shapes and section numbers themselves still go to the model.

**Summary.** Equations, figures, tables and footnotes follow most of the source's counter commands, so their numbers match the PDF. A few commands and places are still not covered. A paper that uses one of them can get numbers in the XML that differ from the PDF, or numbers decided by the model instead of computed by code.

## What happens

- **Equations.** `normalize` follows `\setcounter`/`\addtocounter`/`\stepcounter`/`\refstepcounter{equation}` in the body, `\numberwithin`/`\counterwithin{equation}{...}` and a few `\renewcommand{\theequation}` formats. Formats other than those few known shapes are ignored silently.
- **Figures and tables.** Integer `\setcounter` and `\numberwithin{…}{section}` were already tracked. Simple `\thefigure` / `\thetable` formats are now applied in code (`src/float_counters.thefloat_plan`, `links.py`). Anything else (for example `\Alph{figure}`, `\thechapter.\arabic{figure}`, `S\arabic{table}` without a dot) still goes to the model.
- **Sections.** Section numbers come from the structure model, which is shown the counter lines (see `heading-number-settings-shown-to-structure-model-are-incomplete.md`); they are not computed by code. `\arabic{section}.\arabic{figure}` therefore only runs when the printed section label is already digits.

## When it happens

A paper whose `\thefigure` / `\thetable` is not in the small family above, or whose section numbers the structure model supplies in a form the float code cannot reuse.

## Sample papers affected

None of the 6 sample papers uses these leftover commands.

## Found

2026-11-23; simple `\thefigure`/`\thetable` closed 2026-12-10.
