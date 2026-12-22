#!/usr/bin/env python3
"""Give every formula a MathML twin. The TeX itself is never changed.

Each formula token from `normalize` keeps its exact TeX for <tex-math>. This
stage adds MathML for <alternatives>, trying in order:

1. pandoc (texmath), all formulas in one run;
2. latexmlmath (LaTeXML), one formula at a time, when installed;
3. the model: it rewrites the TeX only *for the converter* (e.g. an unknown
   package command into standard TeX); the rewrite must then convert with
   pandoc and keep the formula's letters, digits and symbols (src/formula_symbols.py).
   The original TeX still goes to tex-math.

A formula no engine converts keeps tex-math alone — valid JATS, nothing lost.

Formulas inside reference titles (`$\\alpha$-stable` in a .bib/.bbl title) are converted here too,
with steps 1-2 only (the model is never asked for a bibliography formula): a TeX already
converted as a body formula reuses that MathML, the rest go through pandoc / LaTeXML once per
distinct TeX. `assemble` places them next to their tex-math.

Output: 08_formulas/formulas.json  {token: {mathml, engine, tex_for_mathml?}}
        08_formulas/ref_formulas.json  {tex: {mathml, engine}}  (reference-title formulas)
"""

from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lxml import etree  # noqa: E402
from pydantic import BaseModel, Field  # noqa: E402

from src.common import rel, DEFAULT_MODEL, PROJECT_ROOT, THINKING_LEVELS, need, read_json, run_pandoc, stage_dir, write_json  # noqa: E402

from src.config import thinking_for, batch_size  # noqa: E402
from src.texutil import is_display_env  # noqa: E402
from src.formula_symbols import symbol_problems  # noqa: E402
STEP = "formulas"
DEFAULT_THINKING = thinking_for(STEP)  # scripts/config.json
MML = "http://www.w3.org/1998/Math/MathML"
BATCH = batch_size("formulas")  # items per model call (config.json concurrency.batch_size, default 1); all calls run concurrently under the global cap, so a rejected item is retried alone


def formula_latex(tex: str, display: bool) -> str:
    if is_display_env(tex):  # \begin{cases} alone is not math to pandoc: it needs \[ \]
        return tex
    return f"\\[{tex}\\]" if display else f"${tex}$"


def to_prefixed(el) -> etree._Element:
    """Copy a MathML element tree into the mml: prefix, dropping <semantics>/<annotation>."""
    def local(e):
        return etree.QName(e).localname

    if local(el) == "math":
        kids = list(el)
        if len(kids) == 1 and local(kids[0]) == "semantics":
            sem = [k for k in kids[0] if local(k) not in ("annotation", "annotation-xml")]
            new = etree.Element(f"{{{MML}}}math", nsmap={"mml": MML})
            for k, v in el.attrib.items():
                if "}" not in k:
                    new.set(k, v)
            if len(sem) == 1:
                new.append(_copy(sem[0]))
            else:
                row = etree.SubElement(new, f"{{{MML}}}mrow")
                for s in sem:
                    row.append(_copy(s))
            return new
    return _copy(el, root=True)


def _copy(el, root=False):
    tag = etree.QName(el).localname
    new = etree.Element(f"{{{MML}}}{tag}", nsmap={"mml": MML} if root else None)
    for k, v in el.attrib.items():
        if "}" not in k:
            new.set(k, v)
    new.text = el.text
    for child in el:
        if isinstance(child.tag, str):
            c = _copy(child)
            c.tail = child.tail
            new.append(c)
    return new


SCRIPTS = ("msup", "msub", "msubsup", "mover", "munder", "munderover")
# elements whose children are positional arguments (MathML 3: a fixed number of children)
FIXED_ARITY = set(SCRIPTS) | {"mfrac", "mroot", "mmultiscripts"}
CLOSERS = {")", "]", "}", "⟩", "〉", "|", "‖", "∥", "⌋", "⌉"}


def fix_empty_bases(math) -> int:
    """Give scripts an empty base (`x\\, ^{a}`, `{}^{14}C`) a real one; PMC warns on an empty base.

    A script after something attaches to it (`e\\,^a` -> base `e` + the space); a script
    with nothing before becomes a prescript of what follows (mmultiscripts).
    Returns how many were fixed."""
    fixed = 0
    for el in list(math.iter(*(f"{{{MML}}}{n}" for n in SCRIPTS))):
        base = el[0] if len(el) else None
        if base is None or "".join(base.itertext()).strip():
            continue
        parent = el.getparent()
        if parent is not None and etree.QName(parent).localname in FIXED_ARITY:
            # an argument of its own (`\\limits_{\\displaystyle _{g}}`, 1705.07874): taking a
            # sibling would break the parent's arity; a subscript of nothing there is its script
            if etree.QName(el).localname in ("msub", "msup") and len(el) == 2:
                script = el[1]
                script.tail = el.tail
                parent.replace(el, script)
                fixed += 1
            continue
        name = etree.QName(el).localname
        between = []  # spacing between the script and what it attaches to (`e\\,\\,^a`)
        prev = el.getprevious()
        while prev is not None and not "".join(prev.itertext()).strip():
            between.insert(0, prev)
            prev = prev.getprevious()
        nxt = el.getnext()
        # `m = {}^{14}C`: after an operator (not a closing bracket) the empty base opens a
        # prescript of what follows, like at the start; it does not script the `=`
        after_op = (prev is not None and etree.QName(prev).localname == "mo"
                    and "".join(prev.itertext()).strip() not in CLOSERS)
        if after_op and name in ("msup", "msub", "msubsup") and nxt is not None and "".join(nxt.itertext()).strip():
            prev = None
        if prev is not None:
            row = etree.Element(f"{{{MML}}}mrow")
            for k in [prev] + between:
                parent.remove(k)
                k.tail = None
                row.append(k)
            el.remove(base)
            if etree.QName(base).localname != "mrow" or len(base):
                row.append(base)  # keep the spacing element itself
            el.insert(0, row)
            fixed += 1
        elif name in ("msup", "msub", "msubsup") and nxt is not None and "".join(nxt.itertext()).strip():
            multi = etree.Element(f"{{{MML}}}mmultiscripts")
            parent.replace(el, multi)
            parent.remove(nxt)
            nxt.tail = None
            multi.append(nxt)
            etree.SubElement(multi, f"{{{MML}}}mprescripts")
            scripts = list(el)[1:]
            sub = scripts[0] if name in ("msub", "msubsup") else etree.Element(f"{{{MML}}}none")
            sup = scripts[-1] if name in ("msup", "msubsup") else etree.Element(f"{{{MML}}}none")
            multi.append(sub)
            multi.append(sup)
            fixed += 1
        elif name in ("msup", "msub") and len(el) == 2 and prev is None and nxt is None and parent is not None:
            # A standalone script marker ($^\\star$, $^\\circ$, 1409.0473v7) with nothing before or after it
            # has no base expression: unwrap to its script so PMC does not warn on an empty base
            script = el[1]
            script.tail = el.tail
            parent.replace(el, script)
            fixed += 1
    return fixed


def _empty(el) -> bool:
    """A script with nothing in it: `x^{}` (pandoc writes <mrow/>), no text, no spacing."""
    return not "".join(el.itertext()).strip() and all(
        etree.QName(d).localname in ("mrow", "mi", "mn", "mo", "none") for d in el.iter() if isinstance(d.tag, str))


def drop_empty_scripts(math) -> int:
    """A script that is empty in the source (`\\mathcal{L}^{}` from a macro, 1312.6114;
    `\\Om_1^{}`, 1005.3002) prints nothing: msup -> its base, msubsup -> msub/msup.
    PMC warns on an empty script. Returns how many were dropped."""
    fixed = 0
    for el in list(math.iter(*(f"{{{MML}}}{n}" for n in ("msup", "msub", "msubsup")))):
        name = etree.QName(el).localname
        if len(el) != (3 if name == "msubsup" else 2) or not "".join(el[0].itertext()).strip():
            continue
        parent = el.getparent()
        if name == "msubsup":
            sub_empty, sup_empty = _empty(el[1]), _empty(el[2])
            if sub_empty == sup_empty:
                continue  # both or neither: leave it
            el.remove(el[2] if sup_empty else el[1])
            el.tag = f"{{{MML}}}{'msub' if sup_empty else 'msup'}"
            fixed += 1
        elif _empty(el[1]) and parent is not None:
            base = el[0]
            base.tail = el.tail
            parent.replace(el, base)
            fixed += 1
    return fixed


MATHBF_RE = re.compile(r"\\mathbf\s*(?:\{([^{}]*)\}|([A-Za-z]))")
BM_RE = re.compile(r"\\(?:bm|boldsymbol)\s*(?:\{([^{}]*)\}|([A-Za-z]))")


def _bold_char(ch: str) -> str:
    if len(ch) == 1 and "a" <= ch <= "z":
        return chr(0x1D41A + ord(ch) - ord("a"))
    if len(ch) == 1 and "A" <= ch <= "Z":
        return chr(0x1D400 + ord(ch) - ord("A"))
    return ch


def fix_mathbf(math, tex: str = "") -> int:
    """pandoc 3.12 texmath emits mathvariant='bold-italic' for \\mathbf{x} (same as \\bm{x});
    turn \\mathbf letters into upright bold (mathvariant='bold')."""
    if not tex or "\\mathbf" not in tex:
        return 0
    import unicodedata  # noqa: PLC0415
    bf_letters = {c for m in MATHBF_RE.finditer(tex) for c in (m.group(1) or m.group(2) or "") if c.isalpha() and c.isascii()}
    bm_letters = {c for m in BM_RE.finditer(tex) for c in (m.group(1) or m.group(2) or "") if c.isalpha() and c.isascii()}
    only_bf = bf_letters - bm_letters
    if not only_bf:
        return 0
    fixed = 0
    for el in math.iter(f"{{{MML}}}mi"):
        if el.get("mathvariant") != "bold-italic" or not el.text:
            continue
        plain = unicodedata.normalize("NFKC", el.text.strip())
        if len(plain) == 1 and plain in only_bf:
            el.set("mathvariant", "bold")
            el.text = _bold_char(plain)
            fixed += 1
    return fixed


def repair(pre, tex: str = "") -> None:
    """The converters' MathML made valid and PMC-clean, the same for every engine."""
    drop_empty_scripts(pre)
    fix_empty_bases(pre)
    fix_operator_tokens(pre)
    fix_mathbf(pre, tex)


def repair_xml(xml: str, tex: str = "") -> str:
    """repair() on stored MathML (kept model rewrites written before a repair existed)."""
    try:
        el = etree.fromstring(xml)
    except etree.XMLSyntaxError:
        return xml
    before = serialize(el)
    repair(el, tex)
    after = serialize(el)
    return after if after != before else xml


MO_ONLY = ("stretchy", "minsize", "maxsize", "fence", "separator", "lspace", "rspace",
           "symmetric", "largeop", "movablelimits", "accent", "form")


def fix_operator_tokens(math) -> int:
    """pandoc writes \\big/ as <mi stretchy="true" minsize=..>/</mi>; those attributes belong
    to <mo> only (MathML 3 schema: 1910.10683 failed validation on it). Such an <mi> is an
    operator: make it an <mo>. Returns how many were changed."""
    fixed = 0
    for el in list(math.iter(f"{{{MML}}}mi")):
        if any(a in el.attrib for a in MO_ONLY):
            el.tag = f"{{{MML}}}mo"
            fixed += 1
    return fixed


def serialize(el) -> str:
    return etree.tostring(el, encoding="unicode")


def mathml_problem(xml: str) -> str | None:
    """Why a converter's MathML cannot be trusted, or None.

    Converters signal what they could not read in different ways: an <merror>,
    a token reading "missing", an ltx_ERROR class, or a TeX command left as text.
    """
    if re.search(r"<(?:mml:)?merror\b", xml):
        return "merror"
    if re.search(r"ltx_ERROR|ltx_nounicode", xml):
        return "converter error class"
    if re.search(r">\s*missing\s*<", xml):
        return "token 'missing'"
    if re.search(r">[^<]*\\[A-Za-z]+[^<]*<", xml):
        return "TeX command left as text"
    return None



# TeX reads A_13 as A_{1}3; pandoc/texmath bind the whole digit run. Brace only the
# first digit in the *converter* copy so MathML matches TeX; stored tex-math is unchanged.
SCRIPT_DIGIT = re.compile(r"(?<!\\)([_^])(\s*)(\d)")
_SCRIPT_SKIP_CMDS = ("text", "mathrm", "operatorname", "mathbf", "mathit", "mathsf",
                     "mathtt", "textrm", "textit", "textbf")


def script_args_braced(tex: str) -> str:
    """Brace the first digit of an unbraced _/^ script; skip inside \\text/\\mathrm/\\operatorname."""
    from src.texutil import read_arg, skip_ws

    out: list[str] = []
    i, n = 0, len(tex)
    while i < n:
        if tex[i] == "\\":
            m = re.match(r"\\([A-Za-z]+)\*?", tex[i:])
            if m and m.group(1) in _SCRIPT_SKIP_CMDS:
                out.append(m.group(0))
                i += len(m.group(0))
                while True:
                    opt, j = read_arg(tex, i, optional=True)
                    if opt is None:
                        break
                    out.append(tex[i:j])
                    i = j
                k = skip_ws(tex, i)
                if k < n and tex[k] == "{":
                    arg, j = read_arg(tex, i)
                    if arg is not None:
                        out.append(tex[i:j])
                        i = j
                        continue
                continue
            out.append(tex[i])
            i += 1
            continue
        m = SCRIPT_DIGIT.match(tex, i)
        if m:
            out.append(f"{m.group(1)}{{{m.group(3)}}}")
            i = m.end()
            continue
        out.append(tex[i])
        i += 1
    return "".join(out)


def pandoc_batch(items: list[tuple[str, str, bool]]) -> dict[str, str]:
    """{token: mathml} for what pandoc converts; items = (token, tex, display)."""
    parts = [f"XJATSMS{n:05d}\n\n{formula_latex(script_args_braced(tex), display)}\n\n" for n, (_, tex, display) in enumerate(items)]
    doc = "\\documentclass{article}\n\\begin{document}\n" + "".join(parts) + "\\end{document}\n"
    result = run_pandoc(["-f", "latex", "-t", "html5", "--mathml", "--wrap=none"], stdin=doc)
    if result.returncode != 0:
        # one formula pandoc cannot read (a lone "{") fails the whole document: split the batch
        # until the bad one stands alone, so every other formula still gets its MathML
        if len(items) == 1:
            return {}
        half = len(items) // 2
        return {**pandoc_batch(items[:half]), **pandoc_batch(items[half:])}
    html = result.stdout
    out = {}
    pieces = re.split(r"<p>XJATSMS(\d{5})</p>", html)
    seen = {int(pieces[i]) for i in range(1, len(pieces) - 1, 2)}
    if len(items) > 1 and len(seen) < len(items):
        # a formula swallowed the marker after it (\verb, \end{document}): those are read alone
        for n, item in enumerate(items):
            if n not in seen:
                out.update(pandoc_batch([item]))
    # pieces: [before, n0, chunk0, n1, chunk1, ...]
    for i in range(1, len(pieces) - 1, 2):
        n = int(pieces[i])
        chunk = pieces[i + 1]
        m = re.search(r"<math\b.*?</math>", chunk, re.S)
        if not m or n >= len(items):
            continue
        try:
            el = etree.fromstring(m.group(0))
        except etree.XMLSyntaxError:
            continue
        pre = to_prefixed(el)
        repair(pre, items[n][1])
        xml = serialize(pre)
        if mathml_problem(xml) is None:
            out[items[n][0]] = xml
    return out


def latexml_one(tex: str) -> str | None:
    exe = shutil.which("latexmlmath")
    if not exe:
        return None
    try:
        result = subprocess.run([exe, "--quiet", "--pmml=-", "--", tex], capture_output=True, text=True, timeout=60)
    except (subprocess.TimeoutExpired, OSError):
        return None
    if result.returncode != 0 or "<math" not in result.stdout:
        return None
    if mathml_problem(result.stdout):
        return None
    try:
        el = etree.fromstring(result.stdout.encode("utf-8"))
    except etree.XMLSyntaxError:
        return None
    el.attrib.pop("alttext", None)
    for node in el.iter():
        if isinstance(node.tag, str):
            node.attrib.pop("class", None) if node.get("class", "").startswith("ltx_font") else None
    pre = to_prefixed(el)
    repair(pre, tex)
    xml = serialize(pre)
    return None if mathml_problem(xml) else xml


# Numbering bookkeeping inside a formula is not math: \\eqnr = \\addtocounter{equation}{1}\\tag{..}
# leaves "\\addtocounter{equation}{1}" in an align*, and texmath rejects the whole formula.
# JATS carries the number in <label>, so the converter's copy goes without it.
BOOKKEEPING_RE = re.compile(
    r"\\(?:addtocounter|setcounter)\s*\{[^{}]*\}\s*\{[^{}]*\}"
    r"|\\(?:stepcounter|refstepcounter|label)\s*\{[^{}]*\}"
    r"|\\(?:nonumber|notag)(?![A-Za-z])")
REF_IN_MATH_RE = re.compile(r"\\(eqref|ref)\s*\{([^{}]*)\}")


def label_numbers(tokens: dict) -> dict[str, str]:
    """{label key: printed tag "(6)"} from normalize's tokens."""
    out = {}
    for d in tokens.values():
        for key, tag in (d.get("label_tags") or {}).items():
            out.setdefault(key, tag)
    return out


def resolve_refs(tex: str, numbers: dict[str, str]) -> str | None:
    """\\eqref{k} / \\ref{k} inside math as the number the reader sees (\\text{(6)}),
    or None when a reference cannot be resolved."""
    def ref(m):
        tag = numbers.get(m.group(2).strip())
        if tag is None:
            raise KeyError(m.group(2))
        shown = tag if m.group(1) == "eqref" else tag.strip("()")
        return f"\\text{{{shown}}}"
    try:
        return REF_IN_MATH_RE.sub(ref, tex)
    except KeyError:
        return None


def converter_tex(tex: str, numbers: dict[str, str]) -> str | None:
    """The formula as the converter should read it, or None when nothing changes or a
    reference cannot be resolved: bookkeeping dropped, a lone split/aligned block as
    align* (texmath rejects it outside equation), \\eqref{k} as the number the reader
    sees, \\text{(6)}. Only the MathML uses it; tex-math keeps the source TeX."""
    new = resolve_refs(BOOKKEEPING_RE.sub("", tex), numbers)
    if new is None:
        return None
    m = re.fullmatch(r"\s*\\begin\{(split|aligned)\}(.*)\\end\{\1\}\s*", new, re.S)
    if m:
        new = f"\\begin{{align*}}{m.group(2)}\\end{{align*}}"
    return new if new != tex else None


class Rewrite(BaseModel):
    token: str
    tex_for_mathml: str = Field(description="the same formula in standard LaTeX math that a converter understands; empty if impossible")
    reason: str = ""


class RewriteReply(BaseModel):
    formulas: list[Rewrite]


def convert_ref_math(refs: list[dict], body: dict[str, dict], tokens: dict) -> dict[str, dict]:
    """{tex: {mathml, engine}} for the formulas in reference titles (src/refmath.ref_math_texts).

    A TeX that is also an inline body formula with MathML reuses it (no second conversion); the
    others go through pandoc in one run, then LaTeXML for what pandoc could not read. No model."""
    from src.refmath import ref_math_texts  # noqa: PLC0415

    texts = ref_math_texts(refs)
    by_tex: dict[str, dict] = {}
    for token, data in tokens.items():
        done = body.get(token) or {}
        if data.get("kind") == "INL" and done.get("mathml"):
            by_tex.setdefault(data["tex"].strip(), done)
    result: dict[str, dict] = {}
    todo = []
    for tex in texts:
        if tex in by_tex:
            result[tex] = {"mathml": by_tex[tex]["mathml"], "engine": by_tex[tex]["engine"]}
        else:
            todo.append((tex, tex, False))
    for tex, mathml in pandoc_batch(todo).items():
        result[tex] = {"mathml": mathml, "engine": "pandoc"}
    for tex, _, _ in todo:
        if tex not in result and (mathml := latexml_one(tex)):
            result[tex] = {"mathml": mathml, "engine": "latexmlmath"}
    for tex in texts:
        result.setdefault(tex, {"mathml": None, "engine": None})
        if result[tex]["mathml"]:
            result[tex]["mathml"] = repair_xml(result[tex]["mathml"], tex)
    return result


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    parser.add_argument("--no-model", action="store_true", help="skip step 3")
    parser.add_argument("--model", default=DEFAULT_MODEL)
    parser.add_argument("--thinking-level", default=DEFAULT_THINKING, choices=THINKING_LEVELS)
    args = parser.parse_args()
    pid = args.paper_id
    from src import digest_forms  # noqa: PLC0415
    digest_forms.register_for_paper(pid)   # src/facts.py: the verified math_display environments (set-up arguments are not formula content)

    tokens = read_json(need(stage_dir(pid, "normalize", create=False) / "tokens.json", "normalize"))
    out_path = stage_dir(pid, "formulas") / "formulas.json"
    previous = read_json(out_path) if out_path.exists() else {}
    formulas = [(t, d["tex"], d["kind"] == "DISP") for t, d in tokens.items() if d["kind"] in ("DISP", "INL")]

    result: dict[str, dict] = {}
    converted = pandoc_batch(formulas)
    for token, mathml in converted.items():
        result[token] = {"mathml": mathml, "engine": "pandoc"}
    missing = [f for f in formulas if f[0] not in result]
    print(f"  pandoc: {len(converted)}/{len(formulas)} formulas")

    if missing and shutil.which("latexmlmath"):
        got = 0
        with ThreadPoolExecutor(max_workers=6) as pool:
            futures = {pool.submit(latexml_one, tex): token for token, tex, _ in missing}
            for future in as_completed(futures):
                mathml = future.result()
                if mathml:
                    result[futures[future]] = {"mathml": mathml, "engine": "latexmlmath"}
                    got += 1
        print(f"  latexmlmath: {got}/{len(missing)} of the rest")
        missing = [f for f in formulas if f[0] not in result]

    # rule: the converter's copy without numbering bookkeeping, \\eqref as its number,
    # a lone split/aligned as align* (converter_tex); same math, tex-math unchanged
    numbers = label_numbers(tokens)
    rule = [(token, new, disp) for token, tex, disp in missing if (new := converter_tex(tex, numbers))]
    if rule:
        got = pandoc_batch(rule)
        if len(got) < len(rule) and shutil.which("latexmlmath"):
            for token, tex, _ in rule:
                if token not in got and (x := latexml_one(tex)):
                    got[token] = x
        for token, tex, _ in rule:
            # the symbol check sees the source with its references resolved: the printed
            # number is the intended change, any other change is refused
            if token in got and not symbol_problems(resolve_refs(tokens[token]["tex"], numbers) or "", tex):
                result[token] = {"mathml": got[token], "engine": "rule", "tex_for_mathml": tex, "source_tex": tokens[token]["tex"]}
        print(f"  rule (bookkeeping, \\eqref, split/aligned): {len(got)}/{len(rule)}")
        missing = [f for f in formulas if f[0] not in result]

    # keep earlier model rewrites (no second payment)
    for token, _, _ in list(missing):
        old = previous.get(token)
        if old and old.get("engine") == "model" and old.get("source_tex") == tokens[token]["tex"]:
            if symbol_problems(old["source_tex"], old.get("tex_for_mathml", "")):
                print(f"  {token}: earlier model rewrite changes the formula's symbols; not kept")
                continue
            result[token] = old
    missing = [f for f in formulas if f[0] not in result]

    if missing and not args.no_model:
        from src.llm import Degenerate, ModelFailed, ask

        from src.config import workers_for
        from src.parallel import ordered_map

        def one(job):
            n, batch = job
            texs = {t: tex for t, tex, _ in batch}
            disp = {t: d for t, _, d in batch}
            converted: dict[str, str] = {}  # this batch only: threads never share it

            def check(reply: RewriteReply) -> list[str]:
                problems = []
                got = {f.token for f in reply.formulas}
                for t in texs:
                    if t not in got:
                        problems.append(f"formula {t} not answered")
                tries = [(f.token, f.tex_for_mathml, disp.get(f.token, False)) for f in reply.formulas if f.token in texs and f.tex_for_mathml.strip()]
                ok = pandoc_batch(tries)
                for t, tex, _ in tries:
                    changed = symbol_problems(texs[t], tex)
                    if changed:  # same formula, other markup only
                        ok.pop(t, None)
                        problems.append(f"{t}: the rewrite must keep every letter, digit and symbol of the original "
                                        f"(only the markup may change): {'; '.join(changed)}")
                    elif t not in ok:
                        problems.append(f"{t}: the rewrite {tex[:200]!r} still does not convert with pandoc/texmath")
                converted.clear()
                converted.update(ok)
                return problems

            payload = "Formulas the converter could not read (token, display?, TeX):\n" + "\n".join(
                f"[{t}] {'display' if disp[t] else 'inline'}: {texs[t]}" for t in texs
            )
            try:
                reply = ask(pid, item=f"formulas_{n:02d}", step=STEP, prompt_stage="formulas", payload=payload,
                            schema=RewriteReply, check=check, model=args.model, thinking=args.thinking_level)
            except ModelFailed as error:
                print(f"  formulas_{n:02d}: model could not help: {error}")
                return {}
            return {f.token: {"mathml": converted[f.token], "engine": "model",
                              "tex_for_mathml": f.tex_for_mathml, "source_tex": texs[f.token]}
                    for f in reply.formulas if f.token in converted}

        batches = [missing[i:i + BATCH] for i in range(0, len(missing), BATCH)]
        # batches in parallel; merged in batch order, so the result equals a sequential run
        try:
            for part in ordered_map(one, list(enumerate(batches, start=1)), workers=workers_for("formulas")):
                result.update(part)
        except Degenerate as error:
            print(f"FAILED: reply degenerated twice in {error.section}.{error.field} (call {error.call_id})", file=sys.stderr)
            return 1

    for token, tex, _ in formulas:
        result.setdefault(token, {"mathml": None, "engine": None})
        if result[token].get("mathml"):
            result[token]["mathml"] = repair_xml(result[token]["mathml"], tex)
    write_json(out_path, result)
    refs_path = stage_dir(pid, "references", create=False) / "references.json"
    if refs_path.exists():
        ref_result = convert_ref_math(read_json(refs_path).get("refs") or [], result, tokens)
        write_json(out_path.with_name("ref_formulas.json"), ref_result)
        if ref_result:
            got = sum(1 for v in ref_result.values() if v["mathml"])
            print(f"  reference titles: {got}/{len(ref_result)} formulas with MathML")
    engines = {}
    for v in result.values():
        engines[v["engine"] or "tex-math only"] = engines.get(v["engine"] or "tex-math only", 0) + 1
    print(f"OK: {len(formulas)} formulas: {', '.join(f'{v} {k}' for k, v in engines.items())} -> {rel(out_path)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
