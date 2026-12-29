#!/usr/bin/env python3
"""Unpack a paper's LaTeX source and flatten it into one file.

Input is an arXiv source archive: given with --tar, already in
data/input/<paper_id>.tar.gz, or downloaded from arxiv.org/src/<paper_id>.
The arXiv PDF is fetched beside it (best effort) for the preview page.

* Extraction refuses absolute paths, '..' and links.
* The main file comes from arXiv's 00README.json ("toplevel"), else the one
  file with \\documentclass and \\begin{document}.
* \\input / \\include are inlined recursively; comments are removed per file.
* \\bibliography{...} is replaced by the compiled .bbl when the archive has one
  (arXiv needs the .bbl; many archives carry no .bib at all).

Output: 01_sources/files/ (the archive), 01_sources/main_flat.tex, sources.json
"""

from __future__ import annotations

import argparse
import gzip
import io
import json
import re
import shutil
import subprocess
import sys
import tarfile
import urllib.request
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from src.config import CONFIG  # noqa: E402
from src.common import rel, INPUT_DIR, is_arxiv_id, stage_dir, write_json, write_text
from src.pubdate import local_publication_dates, placeholder_message  # noqa: E402
from src.texutil import drop_dead_code, read_arg, resolve_toggles, strip_comments  # noqa: E402
from src.drawings import PRE_FLAT, render_drawings  # noqa: E402
from src.tex_docker import DOCKER_EXIT, DockerRequired, clear_pending  # noqa: E402

IMAGE_EXT = {".png", ".jpg", ".jpeg", ".gif", ".pdf", ".eps", ".svg", ".tif", ".tiff", ".ps"}
USER_AGENT = "latex-jats PoC (research; contact via arXiv API terms)"


def download(url: str, target: Path) -> bool:
    try:
        request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        with urllib.request.urlopen(request, timeout=120) as response, open(target, "wb") as out:
            shutil.copyfileobj(response, out)
        return True
    except Exception as error:  # noqa: BLE001
        print(f"note: could not download {url}: {error}")
        if target.exists():
            target.unlink()
        return False


def is_macos_metadata(name: str) -> bool:
    """AppleDouble `._*`, `.DS_Store`, and `__MACOSX` directory members are not LaTeX inputs."""
    parts = Path(name).parts
    if Path(name).name == ".DS_Store":
        return True
    return any(part.startswith("._") or part == "__MACOSX" for part in parts)


MAX_UNPACKED_BYTES = int(CONFIG.get("max_unpacked_mb", 2048)) << 20  # config.json max_unpacked_mb (default 2 GiB)


def _gunzip_capped(data: bytes, limit: int) -> bytes:
    """A single gzipped file, refused when it unpacks to more than `limit` bytes (a gzip bomb)."""
    with gzip.GzipFile(fileobj=io.BytesIO(data)) as gz:
        out = gz.read(limit + 1)
    if len(out) > limit:
        sys.exit(f"FAILED: the archive unpacks to more than {limit >> 20} MB; refused")
    return out


def safe_extract(archive: Path, target: Path, limit: int = MAX_UNPACKED_BYTES) -> list[str]:
    data = archive.read_bytes()
    try:
        tar = tarfile.open(fileobj=io.BytesIO(data), mode="r:*")
    except tarfile.ReadError:
        # arXiv serves a single-file submission as a gzipped .tex
        try:
            text = _gunzip_capped(data, limit)
        except OSError:
            text = data
        (target / "main.tex").write_bytes(text)
        return ["main.tex"]
    names = []
    skipped_macos = 0
    root = target.resolve()
    with tar:
        members = tar.getmembers()
        total = sum(m.size for m in members if m.isfile())
        if total > limit:
            sys.exit(f"FAILED: the archive unpacks to {total >> 20} MB, more than {limit >> 20} MB; refused")
        for member in members:
            if member.issym() or member.islnk() or member.isdev():
                print(f"note: skipped link/device in archive: {member.name}")
                continue
            if is_macos_metadata(member.name):
                skipped_macos += 1
                continue
            dest = (target / member.name).resolve()
            # is_relative_to, not a string prefix: "../files_evil/x" starts with ".../files" too
            if member.name.startswith("/") or not dest.is_relative_to(root):
                sys.exit(f"FAILED: unsafe path in archive: {member.name}")
            if member.isdir():
                dest.mkdir(parents=True, exist_ok=True)
                continue
            dest.parent.mkdir(parents=True, exist_ok=True)
            with tar.extractfile(member) as src, open(dest, "wb") as out:
                shutil.copyfileobj(src, out)
            names.append(member.name)
    if skipped_macos:
        print(f"note: skipped {skipped_macos} macOS metadata file(s) (._*, .DS_Store, __MACOSX)")
    return names


def inside(path: Path, root: Path) -> bool:
    """True when `path` (links resolved) lies inside the folder `root`."""
    try:
        return path.resolve().is_relative_to(root.resolve())
    except (OSError, RuntimeError):
        return False


STANDALONE_CLASS_RE = re.compile(r"\\documentclass\s*(?:\[[^\]]*\])?\s*\{\s*(?:subfiles|standalone)\s*\}")


def _pick(candidates: list[Path]) -> Path:
    preferred = [p for p in candidates if p.stem.lower() in ("main", "ms", "paper", "article")]
    return (preferred or sorted(candidates, key=lambda p: -p.stat().st_size))[0]


def find_main(folder: Path, names: list[str]) -> Path:
    readme = folder / "00README.json"
    if readme.is_file():
        tops = []
        try:
            for source in json.loads(readme.read_text(encoding="utf-8")).get("sources", []):
                if source.get("usage") == "toplevel":
                    path = folder / source["filename"]
                    if inside(path, folder) and path.is_file():
                        tops.append(path)
                    else:
                        print(f"note: 00README toplevel {source['filename']!r} is not a file in the archive; ignored")
        except (ValueError, KeyError, TypeError, AttributeError):
            pass
        if len(tops) > 1:
            pick = _pick(tops)
            print(f"note: 00README lists {len(tops)} toplevel files; using {pick.relative_to(folder)}")
            return pick
        if tops:
            return tops[0]
    candidates = []
    for name in names:
        path = folder / name
        if path.suffix.lower() != ".tex":
            continue
        text = strip_comments(read_tex(path))  # a commented-out \documentclass does not make a main file
        if re.search(r"\\documentclass", text) and re.search(r"\\begin\s*\{document\}", text):
            candidates.append(path)
    if not candidates:
        sys.exit("FAILED: no .tex file with \\documentclass and \\begin{document}")
    # a \subfile (\documentclass[../main.tex]{subfiles}) or standalone figure compiles alone but is not the paper
    whole = [p for p in candidates if not STANDALONE_CLASS_RE.search(strip_comments(read_tex(p)))]
    return _pick(whole or candidates)


# inputenc option -> Python codec
INPUTENC = {"utf8": "utf-8", "utf8x": "utf-8", "latin1": "latin-1", "latin9": "iso8859-15", "latin2": "iso8859-2",
            "cp1252": "cp1252", "ansinew": "cp1252", "cp1250": "cp1250", "cp1251": "cp1251", "koi8-r": "koi8_r",
            "applemac": "mac_roman", "cp850": "cp850", "cp437": "cp437", "decmulti": "latin-1"}
INPUTENC_RE = re.compile(rb"^[^%\n]*\\usepackage\s*\[([^\]]*)\]\s*\{inputenc\}", re.M)
CYRILLIC_HINT_RE = re.compile(rb"\{T2A\}|russian|ukrainian|bulgarian|serbianc", re.I)


def declared_encoding(raw: bytes) -> str | None:
    """The codec \\usepackage[...]{inputenc} names (the last known option), else None."""
    m = INPUTENC_RE.search(raw)
    if not m:
        return None
    opts = [o.strip().decode("ascii", "replace").lower() for o in m.group(1).split(b",")]
    known = [INPUTENC[o] for o in opts if o in INPUTENC]
    return known[-1] if known else None


def read_tex(path: Path, log: list[str] | None = None, hint: str | None = None) -> str:
    """Decode a source file: the encoding its own inputenc names (else `hint`, the main file's),
    then UTF-8, then cp1252 / latin-1. cp1251 only for a file that asks for Cyrillic (T2A, babel
    russian ...) and is not UTF-8. A guess is reported in `log`."""
    raw = path.read_bytes()
    declared = declared_encoding(raw) or hint
    tries = [declared] if declared else []
    tries.append("utf-8")
    if CYRILLIC_HINT_RE.search(raw):
        tries.append("cp1251")
    tries += ["cp1252", "latin-1"]
    for encoding in dict.fromkeys(tries):
        try:
            text = raw.decode(encoding)
        except (UnicodeDecodeError, LookupError):
            continue
        if encoding not in (declared, "utf-8") and log is not None:
            log.append(f"warning: {path.name} is not UTF-8 and names no inputenc: read as {encoding} "
                       "(check accented letters)")
        return text
    return raw.decode("utf-8", errors="replace")


INPUT_RE = re.compile(r"\\(input|include|subfile)\s*\{([^}]+)\}|\\input\s+([^\s{}\\]+)"
                      r"|\\(import|subimport|inputfrom|subinputfrom|includefrom|subincludefrom)\*?\s*\{([^}]*)\}\s*\{([^}]+)\}")
IFFILEEXISTS_RE = re.compile(r"\\IfFileExists(?![A-Za-z@])")
DOC_BODY_RE = re.compile(r"\\begin\s*\{document\}(.*?)\\end\s*\{document\}", re.S)


def _in_dead_code(text: str, pos: int) -> bool:
    mark = "XJATSDEADINPUTPROBEX"
    return mark not in drop_dead_code(text[:pos] + mark + text[pos:])


def iffileexists_spans(text: str) -> list[tuple[int, int]]:
    """Spans of each \\IfFileExists{file}{yes}{no}: only one branch is read, so a missing file
    named inside one is not an error."""
    spans = []
    for m in IFFILEEXISTS_RE.finditer(text):
        i = m.end()
        for _ in range(3):
            arg, j = read_arg(text, i)
            if arg is None:
                break
            i = j
        spans.append((m.start(), i))
    return spans


def standalone_body(text: str) -> str | None:
    """The document body of an inlined file that is a whole document itself (\\subfile, a standalone
    section), else None: its preamble and \\end{document} must not reach the paper."""
    if not re.search(r"\\documentclass", text):
        return None
    m = DOC_BODY_RE.search(text)
    return m.group(1) if m else None


def flatten(path: Path, root: Path, seen: set[Path], log: list[str],
            stack: tuple[Path, ...] | None = None, encoding: str | None = None) -> str:
    """Inline \\input / \\include / \\subfile / \\import / \\subimport recursively. `seen` collects every
    file inlined; a cycle is found on the include `stack`, so a file input twice is kept twice."""
    if stack is None:  # the main file: its inputenc decides for the files it inputs
        stack = (path.resolve(),)
        encoding = encoding or declared_encoding(path.read_bytes())
    text = strip_comments(read_tex(path, log, encoding))
    if len(stack) > 1:
        body = standalone_body(text)
        if body is not None:
            log.append(f"{path.resolve().relative_to(root.resolve())} is a whole document: only its body inlined")
            text = body
    optional = iffileexists_spans(text)

    def replace(m: re.Match) -> str:
        if m.group(4):  # \import{dir}{file} (from the main folder) / \subimport{dir}{file} (from this file's)
            folder = m.group(5).strip()
            name = (folder.rstrip("/") + "/" if folder else "") + m.group(6).strip()
            bases = [path.parent] if m.group(4).startswith("sub") else [root]
            kind = "include" if "include" in m.group(4) else "input"
        else:
            name = (m.group(2) or m.group(3)).strip()
            bases = [path.parent, root]
            kind = m.group(1) or "input"
        if "#" in name or "\\" in name or _in_dead_code(text, m.start()):
            return m.group(0)
        for candidate in (c for base in bases for c in (base / name, base / f"{name}.tex")):
            if not inside(candidate, root):  # an absolute or ../ path: never read outside the archive
                log.append(f"input outside the archive refused, kept as is: {name}")
                return m.group(0)
            if candidate.is_file() and candidate.suffix.lower() not in IMAGE_EXT:
                resolved = candidate.resolve()
                if resolved in stack:
                    log.append(f"cyclic input skipped: {name}")
                    return ""
                if candidate.suffix in (".sty", ".cls"):
                    return m.group(0)
                seen.add(resolved)
                log.append(f"inlined {resolved.relative_to(root.resolve())}")
                inner = flatten(candidate, root, seen, log, stack + (resolved,), encoding)
                return ("\\clearpage\n" if kind == "include" else "") + inner
        if any(a <= m.start() < b for a, b in optional):
            log.append(f"optional input not found (\\IfFileExists), kept as is: {name}")
        else:
            log.append(f"input not found, kept as is: {name}")
        return m.group(0)

    return INPUT_RE.sub(replace, text)


def inline_bbl(text: str, main: Path, log: list[str]) -> tuple[str, str | None]:
    bbl = main.with_suffix(".bbl")
    m = re.search(r"\\bibliography\s*\{[^}]*\}", text)
    if not m:
        return text, None
    if not bbl.is_file():
        others = sorted(main.parent.glob("*.bbl"))
        bbl = others[0] if len(others) == 1 else bbl
    if bbl.is_file():
        content = strip_comments(read_tex(bbl))
        if "\\entry{" in content or "\\refsection" in content:
            log.append(f"{bbl.name} is a biblatex .bbl: read by `references`, not inlined")
            return text, None
        log.append(f"\\bibliography replaced by {bbl.name}")
        return text[:m.start()] + content + text[m.end():], bbl.name
    log.append("\\bibliography found but no .bbl in the archive")
    return text, None


def fetch_text(url: str, tries: int = 4) -> bytes:
    """GET with arXiv's etiquette: on 429/503 wait and try again (3 s, 9 s, 27 s).
    Timeouts and URLError use the same backoff. HTTPError is caught first (it is a URLError)."""
    import socket
    import time
    import urllib.error

    for attempt in range(tries):
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with urllib.request.urlopen(request, timeout=60) as response:
                return response.read()
        except urllib.error.HTTPError as error:
            if error.code not in (429, 503) or attempt == tries - 1:
                raise
            time.sleep(3 ** (attempt + 1))
        except (TimeoutError, socket.timeout, urllib.error.URLError):
            if attempt == tries - 1:
                raise
            time.sleep(3 ** (attempt + 1))
    raise RuntimeError("unreachable")


def _atom_meta(pid: str) -> dict:
    """Atom query for posting dates, categories, DOI. Errors go to meta['error']."""
    paper_id = pid.split("_")[0]
    atom = {"a": "http://www.w3.org/2005/Atom", "x": "http://arxiv.org/schemas/atom"}
    meta: dict = {}
    try:
        from lxml import etree

        root = etree.fromstring(fetch_text(f"https://export.arxiv.org/api/query?id_list={paper_id}"))
        entry = root.find("a:entry", atom)
        if entry is not None and entry.findtext("a:id", namespaces=atom):
            meta["published"] = entry.findtext("a:published", namespaces=atom)
            meta["updated"] = entry.findtext("a:updated", namespaces=atom)
            meta["title"] = " ".join((entry.findtext("a:title", namespaces=atom) or "").split())
            meta["authors"] = [a.findtext("a:name", namespaces=atom) for a in entry.findall("a:author", atom)]
            prim = entry.find("x:primary_category", atom)
            meta["primary_category"] = prim.get("term") if prim is not None else None
            meta["categories"] = [c.get("term") for c in entry.findall("a:category", atom)]
            meta["journal_ref"] = entry.findtext("x:journal_ref", namespaces=atom)
            meta["published_doi"] = entry.findtext("x:doi", namespaces=atom)
    except Exception as error:  # noqa: BLE001
        meta["error"] = f"{type(error).__name__}: {error}"
    return meta


def _oai_license(pid: str) -> dict:
    """OAI GetRecord for <license>. Always sets license (string or None)."""
    paper_id = pid.split("_")[0]
    base = re.sub(r"v\d+$", "", paper_id)
    try:
        text = fetch_text(
            f"https://export.arxiv.org/oai2?verb=GetRecord&identifier=oai:arXiv.org:{base}&metadataPrefix=arXiv"
        ).decode("utf-8", errors="replace")
        lic = re.search(r"<license>([^<]+)</license>", text)
        if lic and lic.group(1).strip():
            return {"license": lic.group(1).strip()}
        return {"license": None}
    except Exception as error:  # noqa: BLE001
        return {"license": None, "license_error": f"{type(error).__name__}: {error}"}


def arxiv_metadata(paper_id: str) -> dict:
    """Posting dates, categories, DOI, license from arXiv's public APIs (best effort)."""
    meta = _atom_meta(paper_id)
    meta.update(_oai_license(paper_id))
    meta.setdefault("license", None)
    return meta


def _license_ok(meta: dict) -> bool:
    lic = meta.get("license")
    return isinstance(lic, str) and bool(lic.strip()) and not meta.get("license_error")


def refresh_arxiv_meta(pid: str, old_meta: dict) -> dict:
    """Reuse an arXiv file only when published and a non-empty license are both present."""
    old_meta = old_meta or {}
    if old_meta.get("published") and _license_ok(old_meta):
        return old_meta
    if old_meta.get("published"):
        lic = _oai_license(pid)
        meta = dict(old_meta)
        meta.pop("error", None)
        if _license_ok(lic):
            meta["license"] = lic["license"]
            meta.pop("license_error", None)
        else:
            meta["license"] = None
            if lic.get("license_error"):
                meta["license_error"] = lic["license_error"]
            else:
                meta.pop("license_error", None)
        return meta
    return arxiv_metadata(pid)


def load_paper_meta(pid: str, old_meta: dict | None = None) -> dict:
    """ArXiv: S7 reuse/fetch. Local: placeholder run date, reused when source==local."""
    old_meta = old_meta or {}
    if is_arxiv_id(pid):
        return refresh_arxiv_meta(pid, old_meta)
    if old_meta.get("source") == "local" and old_meta.get("published"):
        return old_meta
    return {"source": "local", **local_publication_dates(pid)}


def convert_figures(files_dir: Path, assets: list[str], log: list[str]) -> dict[str, str]:
    """PDF/EPS figures -> PNG beside them (the original stays and is kept in the JATS too)."""
    converted = {}
    taken = {(files_dir / a).resolve() for a in assets}  # the author's files: never written over
    for name in assets:
        src = files_dir / name
        ext = src.suffix.lower()
        if ext not in (".pdf", ".eps", ".ps"):
            continue
        png = src.with_suffix(".png")
        if png.resolve() in taken:  # fig.pdf beside the author's own fig.png (or fig.eps -> fig.png already made)
            png = src.with_name(f"{src.stem}-{ext[1:]}.png")
            n = 2
            while png.resolve() in taken or png.exists():
                png = src.with_name(f"{src.stem}-{ext[1:]}-{n}.png")
                n += 1
        elif png.exists():
            converted[name] = str(png.relative_to(files_dir))
            continue
        taken.add(png.resolve())
        try:
            if ext == ".pdf" and shutil.which("pdftoppm"):
                from package import capped_dpi, page_inches  # same pixel cap as the package renders
                dpi = str(capped_dpi(*page_inches(src), 300))
                subprocess.run(["pdftoppm", "-png", "-r", dpi, "-singlefile", "-f", "1", "-l", "1",
                                str(src), str(png.with_suffix(""))], check=True, capture_output=True, timeout=120)
            elif ext in (".eps", ".ps") and shutil.which("gs"):
                subprocess.run(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dEPSCrop", "-sDEVICE=png16m",
                                "-r300", f"-sOutputFile={png}", str(src)], check=True, capture_output=True, timeout=120)
            else:
                log.append(f"no converter for {name} (needs pdftoppm or gs); kept as {ext}")
                continue
        except (subprocess.SubprocessError, OSError) as error:
            log.append(f"could not convert {name}: {error}")
            continue
        if png.exists():
            converted[name] = str(png.relative_to(files_dir))
            log.append(f"converted {name} -> {png.name}")
    return converted


def copy_archive(src: Path, archive: Path) -> bool:
    """Copy the --tar archive to data/input/<id>.tar.gz; False (nothing copied) when it already is that file
    (`--tar data/input/<id>.tar.gz` made shutil.copyfile raise SameFileError and stop the run)."""
    src = Path(src).expanduser()
    if archive.exists() and src.exists() and src.resolve() == archive.resolve():
        return False
    shutil.copyfile(src, archive)
    return True


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id", help="arXiv id with version, e.g. 2609.38199v1")
    parser.add_argument("--tar", help="local source archive (copied to data/input/)")
    args = parser.parse_args()

    INPUT_DIR.mkdir(parents=True, exist_ok=True)
    archive = INPUT_DIR / f"{args.paper_id}.tar.gz"
    if args.tar:
        if not copy_archive(Path(args.tar), archive):
            print(f"note: --tar is already {rel(archive)}: not copied")
    elif not archive.is_file():
        fetched = False
        if is_arxiv_id(args.paper_id):
            fetched = download(f"https://arxiv.org/src/{args.paper_id}", archive)
        if not fetched:
            print("FAILED: no source archive (pass --tar PATH)", file=sys.stderr)
            return 1
    pdf = INPUT_DIR / f"{args.paper_id}.pdf"
    if not pdf.is_file():
        if is_arxiv_id(args.paper_id):
            download(f"https://arxiv.org/pdf/{args.paper_id}", pdf)
        else:
            print(f"note: no PDF for a local paper: put it at data/input/{args.paper_id}.pdf")

    out = stage_dir(args.paper_id, "sources")
    files_dir = out / "files"
    if files_dir.exists():
        shutil.rmtree(files_dir)
    files_dir.mkdir(parents=True)
    names = safe_extract(archive, files_dir)
    main_tex = find_main(files_dir, names)

    log: list[str] = []
    # custom code environments defined in the archive: their `%` is code, not a comment (read before flattening)
    from src import digest_forms  # noqa: PLC0415
    from src.texutil import set_extra_verbatim_envs  # noqa: PLC0415
    defs: list[str] = []
    for f in sorted(files_dir.rglob("*")):
        if f.is_file() and f.suffix.lower() in (".tex", ".sty", ".cls") and f.stat().st_size < 4_000_000:
            try:
                defs.extend(digest_forms.verbatim_env_names_in_text(f.read_text(encoding="utf-8", errors="replace")))
            except Exception:  # noqa: BLE001  (an unreadable file is the flattener's to report)
                continue
    if set_extra_verbatim_envs(defs):
        log.append("custom code environment(s) kept verbatim while flattening: " + ", ".join(set_extra_verbatim_envs(defs)))
    flat = flatten(main_tex, files_dir, {main_tex.resolve()}, log)
    flat, bbl = inline_bbl(flat, main_tex, log)
    flat = resolve_toggles(flat)  # \iftoggle{hq}{a.pdf}{b.jpg} in graphic paths and text
    clear_pending(out)  # a record of an earlier run must not outlive it (rewritten if Docker is still down)
    try:
        flat, drawn, drawings = render_drawings(flat, files_dir, log, pending_dir=out)
    except DockerRequired as err:
        print(f"FAILED: {err}")
        return DOCKER_EXIT
    names += drawn
    write_text(out / "main_flat.tex", flat)
    (out / PRE_FLAT).unlink(missing_ok=True)  # a copy left by the second drawings pass (digest_drawings.py) is of an older flat file

    readme = files_dir / "00README.json"
    compiler = None
    if readme.is_file():
        try:
            compiler = json.loads(readme.read_text(encoding="utf-8")).get("process", {}).get("compiler")
        except ValueError:
            pass
    assets = sorted(n for n in names if Path(n).suffix.lower() in IMAGE_EXT)
    converted = convert_figures(files_dir, assets, log)
    bbl_files = sorted(n for n in names if n.endswith(".bbl"))
    biblatex = [n for n in bbl_files if "\\entry{" in read_tex(files_dir / n)]
    meta_path = out / "arxiv_meta.json"
    old_meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    meta = load_paper_meta(args.paper_id, old_meta)
    write_json(meta_path, meta)
    if is_arxiv_id(args.paper_id) and not _license_ok(meta):
        err = meta.get("license_error") or "no <license> in the OAI record"
        print("WARNING: arXiv license not fetched: "
              f"{err}; the XML will have no <license>. Rerun sources when arXiv is reachable.")
    elif not is_arxiv_id(args.paper_id):
        print("WARNING: " + placeholder_message(args.paper_id, meta.get("published", "")))
    if meta.get("error"):
        log.append(f"arXiv metadata not fetched: {meta['error']}")
    write_json(out / "sources.json", {
        "converted_figures": converted,
        "drawings": drawings,
        "biblatex_bbl": biblatex,
        "paper_id": args.paper_id,
        "main": str(main_tex.relative_to(files_dir)),
        "files": sorted(names),
        "assets": assets,
        "bbl": bbl,
        "bib_files": sorted(n for n in names if n.endswith(".bib")),
        "compiler": compiler,
        "pdf": pdf.name if pdf.is_file() else None,
        "log": log,
    })
    print(f"OK: {len(names)} files, main {main_tex.name}, {len(flat.splitlines())} lines flat, "
          f"{len(assets)} images -> {rel(out)}")
    for line in log:
        print(f"  {line}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
