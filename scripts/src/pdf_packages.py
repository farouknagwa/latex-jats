"""LaTeX packages for the stage-18 pandoc PDF, taken from the paper's own source preamble.

A paper that writes \\llbracket loaded stmaryrd in its preamble; pandoc's LaTeX template
does not, so the PDF failed ("Undefined control sequence"). Instead of hard-coding symbol
packages, preview.py loads the packages the paper itself loads, minus the ones that clash
with the pandoc template or only matter for the paper's own page layout.

source_packages(flat) reads `\\usepackage[opts]{a,b}` / `\\RequirePackage` before
\\begin{document}, drops (1) comments, (2) everything in SKIP_EXACT / SKIP_PATTERNS
(each with a reason), (3) packages TeX cannot find (kpsewhich: journal .sty files that ship
with the paper, uninstalled packages), and keeps the paper's order, first load wins.
Deterministic for a given source and TeX installation. preview.py retries the PDF without
these packages if the build with them fails.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from functools import lru_cache
from typing import Callable, NamedTuple

from src.texutil import split_document

PKG_RE = re.compile(r"\\(?:usepackage|RequirePackage)(?![A-Za-z])\s*(?:\[([^\]]*)\])?\s*\{([^}]*)\}", re.S)

# reason -> exact package names
_SKIP_GROUPS: dict[str, str] = {
    "loaded by the pandoc template or by preview.py (a second load clashes on options)":
        "amsmath amssymb amsfonts bm caption graphicx graphics float placeins needspace xcolor color "
        "hyperref url xurl bookmark iftex ifluatex ifxetex fontspec unicode-math microtype upquote "
        "footnotehyper footnote longtable booktabs soul fancyvrb setspace geometry",
    "fonts, encodings and languages: pandoc sets the fonts (STIX Two) and conflicts with unicode-math":
        "inputenc fontenc textcomp babel polyglossia lmodern times mathptmx helvet palatino mathpazo "
        "newtxtext newtxmath txfonts pxfonts stix stix2 fourier frcursive charter bookman avant newcent "
        "utopia libertine libertinus ccfonts concmath eulervm kpfonts lucidabr cmbright arev tgtermes "
        "tgpagella tgheros tgcursor mathdesign gfsartemisia ascmac otf pxjahyper CJK CJKutf8 xeCJK "
        "luatexja ucs utf8x cmap fontawesome fontawesome5 inconsolata beramono",
    "page layout, headers, citations and links: the PDF is a re-typeset of the JATS, not of the layout":
        "fullpage a4wide a4 anysize vmargin fancyhdr titlesec titling titlecaps parskip indentfirst "
        "lineno showframe savetrees multicol endfloat authblk abstract tocloft sectsty nopageno pdfpages "
        "everypage truncate crop natbib biblatex cite cleveref babelbib bibentry hypernat apacite "
        "chapterbib varioref nameref lastpage totcount etoolbox xparse changepage adjustbox "
        "titletoc secdot titlepic",
    "no effect on pandoc's output and slow or clash-prone: drawing, algorithm, theorem and float packages":
        "tikz pgf pgfplots pgfplotstable circuitikz tikz-cd tikz-3dplot tkz-tab tkz-euclide pstricks "
        "pst-all xy xypic algorithm algorithmic algorithm2e algpseudocode algorithmicx wrapfig "
        "subcaption subfig subfigure caption2 comment ulem enumitem aliascnt amsthm thmtools ntheorem "
        "listings minted siunitx rotating sidecap lscape pdflscape afterpage flafter flushend balance "
        "multirow makecell colortbl",
}
SKIP_EXACT: dict[str, str] = {name: reason for reason, names in _SKIP_GROUPS.items() for name in names.split()}
# journal / conference styles, version-numbered styles (nips14submit_e, iclr2015, icml2020)
SKIP_PATTERNS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"^(nips|neurips|icml|iclr|aaai|acl|emnlp|naacl|cvpr|iccv|eccv|ieee|elsarticle|svjour|"
                r"llncs|amsart|revtex|jmlr|colt|tmlr|spconf|sig-?alt|acmart|mn2e|aastex|lipics|iopart)"),
     "journal or conference style"),
    (re.compile(r"\d{4}|submit"), "journal or conference style (year/version in the name)"),
    (re.compile(r"^(tikz|pgf|tkz|pst)-?"), "drawing package"),
]


class SourcePackages(NamedTuple):
    loaded: list[tuple[str, str]]   # (name, options) in source order
    skipped: list[tuple[str, str]]  # (name, reason)

    def header(self) -> str:
        return "".join(f"\\usepackage[{o}]{{{n}}}" if o else f"\\usepackage{{{n}}}" for n, o in self.loaded)

    def names(self) -> list[str]:
        return [n for n, _ in self.loaded]


@lru_cache(maxsize=None)
def _kpse(name: str) -> bool:
    exe = shutil.which("kpsewhich")
    if not exe:
        return False
    try:
        run = subprocess.run([exe, f"{name}.sty"], capture_output=True, text=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return False
    return run.returncode == 0 and bool(run.stdout.strip())


def installed(name: str) -> bool:
    """True if `name.sty` is in the installed TeX tree (not merely next to the paper)."""
    return _kpse(name)


def skip_reason(name: str) -> str | None:
    if name in SKIP_EXACT:
        return SKIP_EXACT[name]
    low = name.lower()
    if low in SKIP_EXACT:
        return SKIP_EXACT[low]
    for pat, why in SKIP_PATTERNS:
        if pat.search(low):
            return why
    return None


def declared_packages(flat: str) -> list[tuple[str, str]]:
    """(name, options) for every package the preamble loads, in order, one entry per package."""
    pre, _body, _off = split_document(flat)
    pre = re.sub(r"(?<!\\)%[^\n]*", "", pre)
    out: list[tuple[str, str]] = []
    for m in PKG_RE.finditer(pre):
        opts = " ".join((m.group(1) or "").split())
        for name in m.group(2).split(","):
            name = name.strip()
            if name:
                out.append((name, opts))
    return out


def source_packages(flat: str, is_installed: Callable[[str], bool] = installed) -> SourcePackages:
    loaded: list[tuple[str, str]] = []
    skipped: list[tuple[str, str]] = []
    seen: set[str] = set()
    for name, opts in declared_packages(flat):
        if name in seen:
            continue
        seen.add(name)
        why = skip_reason(name)
        if why is None and not re.fullmatch(r"[A-Za-z0-9_.+-]+", name):
            why = "not a plain package name"
        if why is None and not is_installed(name):
            why = "not installed in TeX (kpsewhich finds no .sty)"
        if why is not None:
            skipped.append((name, why))
        else:
            loaded.append((name, opts))
    return SourcePackages(loaded, skipped)


# ---------------------------------------------------------------------------------------------
# Isolating a package that breaks the build
# ---------------------------------------------------------------------------------------------

def build_cap(n_packages: int) -> int:
    """Safety cap on builds for one isolation: one-by-one testing needs about N builds, plus the
    first build, the empty-list build, the rebuilds and the re-add pass."""
    return 2 * n_packages + 8


def mentions(log: str, name: str) -> str | None:
    """The LaTeX log line that blames package `name`, or None. Generic message shapes only:
    `File `x.sty' not found`, `Option clash for package x`, `Package x Error`,
    `Unknown option ... for package `x'`, and a `x.sty` path inside the error context."""
    n = re.escape(name)
    patterns = (
        rf"File [`'\u2018]{n}\.sty['\u2019] not found",
        rf"Option clash for package {n}(?![\w-])",
        rf"Package {n} Error",
        rf"for package [`'\u2018]{n}['\u2019]",
        rf"(?<![\w-]){n}\.sty(?![\w-])",
    )
    for line in log.splitlines():
        if any(re.search(p, line) for p in patterns):
            return line.strip()[:200]
    return None


class Isolation(NamedTuple):
    ok: bool                         # the last build succeeded
    loaded: list[tuple[str, str]]    # packages in the successful build ([] when not ok)
    dropped: list[tuple[str, str]]   # (name, why)
    builds: int                      # builds run, the first one included
    log: str                         # LaTeX log of the last failed build ("" when ok)
    outcome: str                     # short, human-readable
    baseline_failed: bool            # the build fails with no injected packages too


def error_signature(log: str) -> str:
    """The first TeX error of a log (`! ...` and the line after it): two builds that fail the
    same way share it. A paper that needs a package it was denied fails with one signature
    whatever else is loaded; a package that breaks the build changes it."""
    lines = [ln.strip() for ln in log.splitlines()]
    for i, ln in enumerate(lines):
        if ln.startswith("!"):
            nxt = next((x for x in lines[i + 1:i + 4] if x), "")
            return " ".join((ln + " " + nxt).split())
    return " ".join(log.split())[:200]


def isolate(packages: list[tuple[str, str]], build: Callable[[list[tuple[str, str]]], tuple[bool, str]],
            max_builds: int | None = None) -> Isolation:
    """Build with `packages`; keep every package that works and drop only the real culprits.

    build(list) -> (ok, log) is one PDF build with exactly that package list.
    1. The log names a package of the list (mentions()): drop it, rebuild. Repeated.
    2. The log names none: build with no packages. If that fails with the same first error the
       packages are not the cause (the paper may even need them): stop. Otherwise add the packages
       ONE BY ONE, in the paper's order, to a growing list; a package is a culprit when the list
       with it fails with an error the empty list does not give (error_signature).
    3. Re-add pass: every dropped package of step 2 is tried again on the kept list (a package
       wrongly blamed because it merely exposed a later, unrelated error comes back); the list
       that builds is the result. Packages dropped by step 1 stay out.
    Run time is not the concern, robustness is; `max_builds` (default build_cap(N)) is only a
    safety net: the caller then builds the old way, without injected packages."""
    cap = max_builds if max_builds is not None else build_cap(len(packages))
    order = {p: i for i, p in enumerate(packages)}
    current = list(packages)
    dropped: list[tuple[str, str]] = []
    state = {"builds": 0, "last": None}

    class Capped(Exception):
        pass

    def run(pkgs):
        if state["builds"] >= cap:
            raise Capped
        state["builds"] += 1
        state["last"] = list(pkgs)
        return build(pkgs)

    def result(ok, loaded, log, outcome, baseline_failed=False):
        return Isolation(ok, loaded if ok else [], dropped, state["builds"], "" if ok else log, outcome,
                         baseline_failed)

    log = ""
    try:
        ok, log = run(current)
        while not ok and current:  # 1. named in the log
            named = [(p, mentions(log, p[0])) for p in current]
            named = [(p, line) for p, line in named if line]
            if not named:
                break
            for p, line in named:
                dropped.append((p[0], f"named in the LaTeX error: {line}"))
            current = [p for p in current if p not in [q for q, _ in named]]
            ok, log = run(current)
        if ok:
            return result(True, current, "", "built without the injected packages" if not current else
                          "built with all packages" if not dropped else "built with the packages that work")
        if not current:
            return result(False, [], log, "fails without any injected package", True)

        base_ok, base_log = run([])  # 2. one by one
        base_sig = None if base_ok else error_signature(base_log)

        def bad(ok_: bool, log_: str) -> bool:
            return not ok_ and (base_ok or error_signature(log_) != base_sig)

        if not bad(False, log):
            return result(False, [], log, "the build fails the same way without the injected packages", True)
        kept: list[tuple[str, str]] = []
        blamed: list[tuple[tuple[str, str], str]] = []
        for p in current:
            ok_p, log_p = run(kept + [p])
            if bad(ok_p, log_p):
                blamed.append((p, error_signature(log_p)))
            else:
                kept.append(p)
        why = {p: f"fails when added to the packages that work: {sig[:160]}" for p, sig in blamed}
        pending = [p for p, _ in blamed]
        # 3. re-add pass, repeated while something comes back
        built = False
        if state["last"] != kept or not kept:
            built, log = run(kept)
        else:
            built = True
        changed = True
        while pending and changed:
            changed = False
            for p in list(pending):
                trial = sorted(kept + [p], key=order.get)
                ok_t, log_t = run(trial)
                if ok_t:
                    kept, built, changed = trial, True, True
                    pending.remove(p)
                else:
                    log = log_t if not built else log
        for p in pending:
            dropped.append((p[0], why[p]))
        if not built:
            return result(False, [], log, "no package list builds")
        if state["last"] != kept:
            built, log = run(kept)  # the PDF on disk must be the kept list's
            if not built:
                return result(False, [], log, "no package list builds")
        return result(True, kept, "", "built without the injected packages" if not kept else
                      "built with the packages that work")
    except Capped:
        return result(False, [], log, f"build cap ({cap}) reached")
