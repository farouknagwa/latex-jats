"""Does a converter-only rewrite of a formula keep its letters, digits and symbols?

formulas.py may ask the model to restate a formula the converters cannot read in
standard LaTeX (for MathML only). The rewrite may change markup (\\rm -> \\mathrm,
\\bm -> \\boldsymbol, align -> aligned, \\over -> \\frac, a CD diagram's @>>> -> \\longrightarrow,
an unknown command into standard ones), never what the reader sees: the multisets of
letters/digits and of known symbols must be equal, and only an unknown command of
the source may turn into new symbols (and the letters of its own name).
"""
import re
from collections import Counter

GREEK = ("alpha beta gamma delta epsilon varepsilon zeta eta theta vartheta iota kappa varkappa lambda mu nu xi pi varpi rho varrho "
         "sigma varsigma tau upsilon phi varphi chi psi omega Gamma Delta Theta Lambda Xi Pi Sigma Upsilon Phi Psi Omega digamma").split()
SYMBOLS = ("sum prod coprod int iint iiint oint bigcup bigcap bigoplus bigotimes bigvee bigwedge bigsqcup lim limsup liminf sup inf max min "
           "arg det exp log ln sin cos tan cot sec csc sinh cosh tanh arcsin arccos arctan dim ker deg gcd hom Pr mod "
           "pm mp times div cdot ast star circ bullet oplus ominus otimes oslash odot cup cap setminus wedge vee sqcup sqcap uplus "
           "leq geq neq equiv approx sim simeq cong propto ll gg subset supset subseteq supseteq in notin ni perp parallel mid nmid "
           "prec succ preceq succeq models vdash dashv triangleq doteq "
           "infty partial nabla forall exists nexists emptyset varnothing hbar ell Re Im aleph wp prime angle triangle top bot "
           "ldots cdots vdots ddots lnot neg sqrt frac binom choose hat tilde bar vec dot ddot check breve acute grave widehat widetilde "
           "overline underline overbrace underbrace overrightarrow overleftarrow").split()
ARROW = {"rightarrow": "→", "to": "→", "longrightarrow": "→", "xrightarrow": "→", "Rightarrow": "⇒", "Longrightarrow": "⇒", "implies": "⇒",
         "leftarrow": "←", "gets": "←", "longleftarrow": "←", "xleftarrow": "←", "Leftarrow": "⇐", "Longleftarrow": "⇐",
         "leftrightarrow": "↔", "longleftrightarrow": "↔", "Leftrightarrow": "⇔", "Longleftrightarrow": "⇔", "iff": "⇔",
         "mapsto": "↦", "longmapsto": "↦", "uparrow": "↑", "downarrow": "↓", "Uparrow": "⇑", "Downarrow": "⇓",
         "hookrightarrow": "↪", "hookleftarrow": "↩", "twoheadrightarrow": "↠"}
ALIAS = {"rm": "mathrm", "bm": "boldsymbol", "bf": "mathbf", "it": "mathit", "cal": "mathcal", "sf": "mathsf", "tt": "mathtt",
         "over": "frac", "dfrac": "frac", "tfrac": "frac", "cfrac": "frac", "le": "leq", "ge": "geq", "ne": "neq", "leqslant": "leq", "geqslant": "geq",
         "lbrace": "{", "rbrace": "}", "{": "{", "}": "}", "vert": "|", "lvert": "|", "rvert": "|", "Vert": "‖", "lVert": "‖", "rVert": "‖", "|": "‖",
         "lbrack": "[", "rbrack": "]", "langle": "⟨", "rangle": "⟩", "bmod": "mod", "pmod": "mod",
         "dots": "ldots", "dotsc": "ldots", "dotso": "ldots", "dotsb": "cdots", "dotsm": "cdots", "hdots": "ldots", "neg": "lnot",
         "land": "wedge", "lor": "vee", "owns": "ni", "atop": "frac", "choose": "binom", "dbinom": "binom", "tbinom": "binom",
         "textrm": "text", "mbox": "text", "hbox": "text", "textnormal": "text", "pmb": "boldsymbol", "mathbold": "mathbf",
         "_": "_", "%": "%", "#": "#", "&": "&", "$": "$", **ARROW}
KNOWN = set(GREEK) | set(SYMBOLS) | set(ARROW.values())
IGNORE = set("""left right middle big Big bigg Bigg bigl bigr Bigl Bigr biggl biggr Biggl Biggr bigm Bigm Biggm biggm
displaystyle textstyle scriptstyle scriptscriptstyle limits nolimits nonumber notag label tag
quad qquad enspace thinspace medspace thickspace negthinspace negmedspace negthickspace hspace vspace kern mkern mskip hskip
phantom hphantom vphantom smash strut mathstrut begin end nobreak allowbreak hfill hfil
mathrm mathbf mathit mathsf mathtt mathcal mathbb mathfrak mathscr boldsymbol mathnormal text textit textbf textup textsl
emph textsf texttt operatorname mathop mathrel mathbin mathord mathpunct mathopen mathclose
addtocounter setcounter stepcounter refstepcounter relax protect ensuremath color textcolor
hline cline toprule midrule bottomrule noalign intertext shortintertext
tiny scriptsize footnotesize small normalsize large Large LARGE huge Huge rmfamily bfseries itshape upshape mdseries normalfont
substack stackrel overset underset""".split())
MATRIX = {"pmatrix": "()", "bmatrix": "[]", "Bmatrix": "{}", "vmatrix": "||", "Vmatrix": "‖‖"}
CD_RE = re.compile(r"@([><AV])([^@]*?)\1([^@]*?)\1")
CD_ARROW = {">": "→", "<": "←", "A": "↑", "V": "↓"}


def _drop_display_env_args(tex: str) -> str:
    r"""The set-up arguments after `\begin{env}` of an environment the model verified as `math_display`
    (`\begin{IEEEeqnarray}{rCl}`: a column spec; `\begin{empheq}[box=\fbox]{align}`: an option and the name of the inner
    environment): settings, not what the formula shows, so their letters are not content (src/facts.py). Any other
    environment whose row declares non-printing set-up arguments (`setup_args`) loses them the same way, each only while its
    text is set-up shaped (facts.skip_setup_args). Unchanged without facts."""
    from src import facts  # noqa: PLC0415
    from src.texutil import read_arg  # noqa: PLC0415
    names = facts.names_with("math_display", "environment")
    setup = facts.setup_arg_envs()
    if not (names or setup) or "\\begin" not in tex:
        return tex
    pat = re.compile(r"\\begin\s*\{(" + "|".join(re.escape(n) for n in (*names, *setup)) + r")\*?\}")
    out, pos = [], 0
    for m in pat.finditer(tex):
        if m.start() < pos:
            continue
        j = m.end()
        if m.group(1) in names:
            for _ in range(3):
                k = j
                while k < len(tex) and tex[k] in " \t\n":
                    k += 1
                if k >= len(tex) or tex[k] not in "[{":
                    break
                arg, e = read_arg(tex, k, optional=tex[k] == "[")
                if arg is None:
                    break
                j = e
        else:
            j = facts.skip_setup_args(tex, j, m.group(1))
        out.append(tex[pos:m.end()])
        pos = j
    out.append(tex[pos:])
    return "".join(out)


def _prepare(tex: str) -> str:
    tex = CD_RE.sub(lambda m: f" \\{ {'>': 'rightarrow', '<': 'leftarrow', 'A': 'uparrow', 'V': 'downarrow'}[m.group(1)] } {m.group(2)} {m.group(3)} ", tex)
    tex = re.sub(r"@=", " = ", tex)
    tex = re.sub(r"@\|", r" \\| ", tex)
    tex = re.sub(r"@\.", " ", tex)
    for env, br in MATRIX.items():  # pmatrix prints its own parentheses
        tex = re.sub(r"\\begin\s*\{" + env + r"\}", f" \\\\left{br[0]} ", tex)
        tex = re.sub(r"\\end\s*\{" + env + r"\}", f" \\\\right{br[1]} ", tex)
    tex = re.sub(r"\\begin\s*\{(?:array|tabular|alignat\*?|alignedat|subarray)\}\s*(?:\[[^\]]*\])?\s*\{[^{}]*\}", " ", tex)
    tex = _drop_display_env_args(tex)
    tex = re.sub(r"\\(?:begin|end)\s*\{[^{}]*\}", " ", tex)
    tex = re.sub(r"\\(?:label|tag\*?|color|textcolor|hspace\*?|vspace\*?|stepcounter|refstepcounter)\s*\{[^{}]*\}", " ", tex)
    tex = re.sub(r"\\(?:addtocounter|setcounter)\s*\{[^{}]*\}\s*\{[^{}]*\}", " ", tex)
    tex = re.sub(r"\\(?:scalebox|raisebox)\s*\{[^{}]*\}(?:\s*\[[^\]]*\])?", " ", tex)  # sizes, not math
    tex = re.sub(r"\\resizebox\s*\{[^{}]*\}\s*\{[^{}]*\}", " ", tex)
    tex = re.sub(r"\\(?:mkern|kern|mskip|hskip)\s*-?[\d.]+\s*[a-z]{2}", " ", tex)
    return tex


def tokens(tex: str):
    """(letters and digits, known symbols, other marks, unknown command names)."""
    tex = _prepare(tex)
    chars, syms, marks, unknown = Counter(), Counter(), Counter(), Counter()
    for m in re.finditer(r"\\([A-Za-z]+|.)|([A-Za-z0-9])|([^\s{}&^_\\~$'])", tex):
        cmd, ch, other = m.groups()
        if cmd is not None:
            if cmd in ",;:!> \\":
                continue
            name = ALIAS.get(cmd, cmd)
            if name in IGNORE:
                continue
            if name in KNOWN:
                syms[name] += 1
            elif len(name) == 1:  # \{ \| as delimiters
                marks[name] += 1
            else:
                unknown[name] += 1
        elif ch:
            chars[ch] += 1
        else:
            marks[other] += 1
    return chars, syms, marks, unknown


# Structural commands dropped from the ordered sequence (FIX-14e).
STRUCTURAL = {"frac", "dfrac", "tfrac", "sqrt", "binom", "dbinom", "tbinom",
              "limits", "nolimits", "displaystyle", "textstyle", "scriptstyle"}


def _canonical_scripts(tex: str) -> str:
    """Canonicalise ^a_b -> _b^a (and multi-char braced forms) for order compare."""
    # repeatedly swap adjacent ^X_Y -> _Y^X where X/Y are {..} or single token
    atom = r"(?:\{[^{}]*\}|[A-Za-z0-9]|\\[A-Za-z]+)"
    pat = re.compile(rf"\^({atom})\s*_({atom})")
    prev = None
    while prev != tex:
        prev = tex
        tex = pat.sub(r"_\2^\1", tex)
    return tex


def _in_cd(tex: str) -> bool:
    return bool(re.search(r"\\begin\s*\{CD\}", tex or ""))


def _strip_structural(tex: str) -> str:
    """Remove structural commands so ^/_ can adjacent-canonicalize across \\limits."""
    return re.sub(
        r"\\(?:" + "|".join(sorted(STRUCTURAL, key=len, reverse=True)) + r")(?![A-Za-z])",
        " ",
        tex or "",
    )


def symbol_sequence(tex: str) -> list[str]:
    """Ordered sequence of letters/digits/known-symbols after _prepare + script canon.
    Structural frac/sqrt/binom/limits dropped. Used by FIX-14e order check."""
    tex = _canonical_scripts(_strip_structural(_prepare(tex or "")))
    out: list[str] = []
    for m in re.finditer(r"\\([A-Za-z]+|.)|([A-Za-z0-9])|([^\s{}&^_\\~$'])", tex):
        cmd, ch, other = m.groups()
        if cmd is not None:
            if cmd in ",;:!> \\":
                continue
            name = ALIAS.get(cmd, cmd)
            if name in IGNORE or name in STRUCTURAL:
                continue
            if name in KNOWN:
                out.append("\\" + name)
            elif len(name) == 1:
                out.append(name)
            else:
                out.append("?" + name)  # unknown kept for relative order
        elif ch:
            out.append(ch)
        else:
            out.append(other)
    return out


def symbol_problems(src: str, new: str) -> list[str]:
    """What a rewrite for the converter changed in the formula's letters, digits and symbols.
    An unknown command of the source (the reason for the rewrite) may become standard
    symbols and the letters of its own name (\\rhou -> \\rho u); nothing else may change.
    FIX-14e: also require equal ordered sequences (bag-only inside CD)."""
    a_chars, a_syms, a_marks, a_unknown = tokens(src)
    b_chars, b_syms, b_marks, _ = tokens(new)
    problems = []
    lost = (a_chars - b_chars) + (a_syms - b_syms)
    if lost:
        problems.append(f"lost {dict(lost)}")
    spare = Counter()
    for name, n in a_unknown.items():
        for c in name:
            spare[c] += n
    added_chars = b_chars - a_chars - spare
    budget = sum(a_unknown.values())
    added_syms = b_syms - a_syms
    if added_chars:
        problems.append(f"added {dict(added_chars)}")
    if sum(added_syms.values()) > budget:
        problems.append(f"added symbols {dict(added_syms)}")
    # marks (+ - = , brackets) are compared loosely: a delimiter may move into \left( ... \right)
    lost_ops = Counter({k: v for k, v in (a_marks - b_marks).items() if k in "+-=<>*/!" or k in "‖"})
    if lost_ops:
        problems.append(f"lost {dict(lost_ops)}")
    # FIX-14e order: skip inside CD (arrow-label positions are not linear)
    if not (_in_cd(src) or _in_cd(new)):
        a_seq = [t for t in symbol_sequence(src) if not t.startswith("?")]
        b_seq = [t for t in symbol_sequence(new) if not t.startswith("?")]
        # Allow unknowns in source to become letters/symbols: compare after removing
        # a budget of newly-appearing symbols equal to unknown count — for order, require
        # that the common subsequence of shared tokens is the source sequence itself
        # (no reordering of shared symbols).
        if a_seq != b_seq:
            # If bags match and the only difference is script-canonical already handled,
            # still flag real swaps like a_ij -> a_ji.
            from collections import Counter as _C
            if _C(a_seq) == _C(b_seq) and a_seq != b_seq:
                problems.append(f"symbol order changed: {a_seq[:30]} -> {b_seq[:30]}")
            elif a_seq != b_seq and not a_unknown:
                # no unknown budget to explain divergence
                if _C(a_seq) == _C(b_seq):
                    problems.append(f"symbol order changed: {a_seq[:30]} -> {b_seq[:30]}")
    return problems
