#!/usr/bin/env python3
"""One-time setup: fetch the official JATS 1.4 schemas (tag set from config.json) and check tools.

Downloads, from NLM's public server, the JATS 1.4 DTD and XSD (Publishing by default) with
MathML 3 into vendor/, then reports whether pandoc 3, LaTeXML, the Python
packages and an API key are present. The SVG converter for `package`
(rsvg-convert from librsvg, and the cairo library cairosvg needs) is
installed with Homebrew only when missing. Running it again re-checks and
only downloads/installs what is missing. Python, Homebrew itself and the
requirements.txt packages are NOT installed here.

    python3 -B scripts/setup.py           # fetch/install what is missing, then check
    python3 -B scripts/setup.py --check   # only report; downloads/installs nothing
"""

from __future__ import annotations

import hashlib
import os
import shutil
import subprocess
import sys
import urllib.request
import zipfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from src.common import VENDOR_DIR, pandoc_version  # noqa: E402

from src.config import SCHEMA, SCHEMA_SETS  # noqa: E402  tag set chosen in scripts/config.json

SCHEMAS = {
    "dtd": {"url": SCHEMA["dtd_zip"], "sha256": SCHEMA.get("dtd_zip_sha256") or ""},
    "xsd": {"url": SCHEMA["xsd_zip"], "sha256": SCHEMA.get("xsd_zip_sha256") or ""},
}
JATS_DIR = VENDOR_DIR / SCHEMA["dir"]
# Offline viewer libraries for `preview` (pinned + checksummed; fetched from the npm registry)
WEB_VENDOR = [
    {"dir": "mathjax-3.2.2", "url": "https://registry.npmjs.org/mathjax/-/mathjax-3.2.2.tgz",
     "sha256": "1b9c0a1c44df864e915690558e72adb9cc5203360daefd385084ced3b6c64c09",
     "files": {"package/es5/mml-svg.js": ("mml-svg.js", "f6db1c8582ca54695c5f2c8d9f0f99d33102c2f20b1c80a49ab1ac605e030cdc"),
               "package/LICENSE": ("LICENSE", None)}},
    {"dir": "pdfjs-6.5.438", "url": "https://registry.npmjs.org/pdfjs-dist/-/pdfjs-dist-6.5.438.tgz",
     "sha256": "7461aefcd27c4ef0dd76f9ca5760f09466eb6b3f934432670c12132e7b3d6faa",
     "files": {"package/legacy/build/pdf.min.mjs": ("pdf.min.mjs", "522ad2c83bc8a0010e7f0cc60d0892b77c8d2bf2c9702dc12288311d94270f42"),
               "package/legacy/build/pdf.worker.min.mjs": ("pdf.worker.min.mjs", "b4c8353ded0d88d2e2009574a29eb4e0c3ff7e942ecdf51ef5f71566a9667f31"),
               "package/LICENSE": ("LICENSE", None)}},
]
# PMC's official downloadable Style Checker (XSLT 1.0), from
# https://pmc.ncbi.nlm.nih.gov/pub/stylechecker-info/ ; bump the version when PMC releases a new one
PMC_STYLE_URL = "https://cdn.ncbi.nlm.nih.gov/pmc/cms/files/nlm-style-5.49.tar.gz"
PMC_STYLE_DIR = VENDOR_DIR / "nlm-style"


def check_args(argv: list[str]) -> None:
    """Early argv gate for -h/--help and unknown flags. Does not run on import."""
    if "-h" in argv or "--help" in argv:
        print(__doc__)
        sys.exit(0)
    extra = [a for a in argv if a != "--check"]
    if extra:
        print("usage: python3 -B scripts/setup.py [--check | -h]")
        print(__doc__)
        sys.exit(2)


CHECK = "--check" in sys.argv[1:]  # report only: download/install nothing


def missing(what: str) -> bool:
    print(f"FAILED: {what} missing (run python3 -B scripts/setup.py)")
    return False


def svg_converter() -> bool:
    """rsvg-convert (librsvg) and cairo (for cairosvg): `package` turns SVG figures into PNG (or TIFF) with them."""
    def have_cairo() -> bool:
        if shutil.which("brew") and subprocess.run(["brew", "list", "--versions", "cairo"],
                                                   capture_output=True).returncode == 0:
            return True
        return subprocess.run([sys.executable, "-c", "import cairocffi"], capture_output=True).returncode == 0

    need = [f for f, ok in (("librsvg", bool(shutil.which("rsvg-convert"))), ("cairo", have_cairo())) if not ok]
    if need and not CHECK:
        if not shutil.which("brew"):
            print(f"FAILED: {', '.join(need)} missing and no Homebrew to install it")
            return False
        print(f"installing {' '.join(need)} (brew install)")
        if subprocess.run(["brew", "install", *need]).returncode != 0:
            print(f"FAILED: brew install {' '.join(need)}")
            return False
        need = [f for f, ok in (("librsvg", bool(shutil.which("rsvg-convert"))), ("cairo", have_cairo())) if not ok]
    if need:
        return missing(f"SVG converter ({', '.join(need)}; brew install {' '.join(need)})")
    print("OK: rsvg-convert (librsvg) and cairo for SVG figures")
    return True


def fetch_pmc_style() -> bool:
    """PMC Style Checker stylesheets, used by `pmc_style`."""
    import tarfile
    if (PMC_STYLE_DIR / "nlm-stylechecker.xsl").exists():
        print(f"OK: PMC Style Checker already in {PMC_STYLE_DIR.relative_to(VENDOR_DIR.parent)}")
        return True
    if CHECK:
        return missing("PMC Style Checker")
    PMC_STYLE_DIR.mkdir(parents=True, exist_ok=True)
    archive = PMC_STYLE_DIR / Path(PMC_STYLE_URL).name
    print(f"downloading {PMC_STYLE_URL}")
    try:
        with urllib.request.urlopen(PMC_STYLE_URL, timeout=120) as response, open(archive, "wb") as out:
            shutil.copyfileobj(response, out)
        with tarfile.open(archive) as tf:
            for member in tf.getmembers():
                if not member.isfile() or not member.name.endswith(".xsl"):
                    continue
                name = Path(member.name).name
                (PMC_STYLE_DIR / name).write_bytes(tf.extractfile(member).read())
        archive.unlink()
    except Exception as error:  # noqa: BLE001
        print(f"FAILED: PMC Style Checker download: {error}")
        return False
    if not (PMC_STYLE_DIR / "nlm-stylechecker.xsl").exists():
        print("FAILED: nlm-stylechecker.xsl not in the PMC archive")
        return False
    print(f"OK: PMC Style Checker unpacked into {PMC_STYLE_DIR.relative_to(VENDOR_DIR.parent)}")
    return True


def _sha256(path: Path) -> str:
    import hashlib
    return hashlib.sha256(path.read_bytes()).hexdigest()


def fetch_web_vendor() -> bool:
    """MathJax 3 (MathML -> SVG) and pdf.js (legacy ESM build) for the offline `preview` page."""
    import hashlib
    import tarfile
    import tempfile
    ok = True
    for lib in WEB_VENDOR:
        target = VENDOR_DIR / lib["dir"]
        if all((target / dest).exists() and (sha is None or _sha256(target / dest) == sha)
               for dest, sha in lib["files"].values()):
            print(f"OK: {lib['dir']} already in vendor/{lib['dir']}")
            continue
        if CHECK:
            ok = missing(f"vendor/{lib['dir']}")
            continue
        target.mkdir(parents=True, exist_ok=True)
        print(f"downloading {lib['url']}")
        with tempfile.TemporaryDirectory() as tmp:
            archive = Path(tmp) / "lib.tgz"
            try:
                with urllib.request.urlopen(lib["url"], timeout=120) as response, open(archive, "wb") as out:
                    shutil.copyfileobj(response, out)
            except Exception as error:  # noqa: BLE001
                print(f"FAILED: {lib['dir']} download: {error}")
                ok = False
                continue
            if hashlib.sha256(archive.read_bytes()).hexdigest() != lib["sha256"]:
                print(f"FAILED: checksum mismatch for {lib['url']}")
                ok = False
                continue
            with tarfile.open(archive) as tf:
                for member, (dest, sha) in lib["files"].items():
                    if ".." in member or member.startswith("/"):
                        print(f"FAILED: unsafe path {member}")
                        return False
                    data = tf.extractfile(member).read()
                    if sha and hashlib.sha256(data).hexdigest() != sha:
                        print(f"FAILED: checksum mismatch for {member}")
                        ok = False
                        continue
                    (target / dest).write_bytes(data)
        (target / "VERSION.txt").write_text(f"{lib['url']}\nsha256 {lib['sha256']}\n", encoding="utf-8")
        print(f"OK: {lib['dir']} unpacked into vendor/{lib['dir']}")
    return ok


def unpack_schema_zip(kind: str, archive: Path, target: Path, expected_sha: str = "") -> bool:
    """Checksum and unzip a JATS DTD/XSD archive. A non-zip body is a FAILED line, not BadZipFile."""
    data = archive.read_bytes()
    if expected_sha and hashlib.sha256(data).hexdigest() != expected_sha:
        print(f"FAILED: checksum mismatch for {kind} zip")
        return False
    try:
        zf = zipfile.ZipFile(archive)
    except zipfile.BadZipFile:
        print(f"FAILED: {kind.upper()} download is not a zip")
        return False
    with zf:
        for member in zf.namelist():
            resolved = (target / member).resolve()
            if not str(resolved).startswith(str(target.resolve())):
                print(f"FAILED: unsafe path in archive: {member}")
                return False
        zf.extractall(target)
    return True


def fetch(kind: str, spec: dict | str) -> bool:
    url = spec["url"] if isinstance(spec, dict) else spec
    expected_sha = spec.get("sha256", "") if isinstance(spec, dict) else ""
    target = JATS_DIR / kind
    if target.is_dir() and any(target.rglob("*.dtd" if kind == "dtd" else "*.xsd")):
        print(f"OK: {kind.upper()} already in {target.relative_to(VENDOR_DIR.parent)}")
        return True
    if CHECK:
        return missing(f"JATS {kind.upper()}")
    target.mkdir(parents=True, exist_ok=True)
    archive = target / Path(url).name
    print(f"downloading {url}")
    try:
        with urllib.request.urlopen(url, timeout=120) as response, open(archive, "wb") as out:
            shutil.copyfileobj(response, out)
    except Exception as error:  # noqa: BLE001
        print(f"FAILED: {kind.upper()} download: {error}")
        return False
    if not unpack_schema_zip(kind, archive, target, expected_sha):
        archive.unlink(missing_ok=True)
        return False
    archive.unlink()
    print(f"OK: {kind.upper()} unpacked into {target.relative_to(VENDOR_DIR.parent)}")
    return True


def main() -> int:
    ok = True
    for kind, url in SCHEMAS.items():
        ok &= fetch(kind, url)
    ok &= fetch_web_vendor()
    ok &= fetch_pmc_style()
    ok &= svg_converter()
    for tool, why in (("pdftoppm", "PDF figures -> PNG"), ("pdftotext", "printed-number check and preview PDF sync")):
        print(f"OK: {tool}" if shutil.which(tool) else f"note: {tool} not found ({why} is skipped)")
    from src.tex_docker import DockerRequired, ensure_daemon, image_name  # noqa: PLC0415
    try:
        ensure_daemon()
        print(f"OK: docker (TeX compiles use image {image_name()}; article.pdf; --no-pdf skips it)")
    except DockerRequired as err:
        print(f"FAILED: {err}")
        ok = False

    try:
        version = pandoc_version()
        if version >= (3,):
            print(f"OK: pandoc {'.'.join(map(str, version))}")
        else:
            print(f"FAILED: pandoc {'.'.join(map(str, version))} is too old; need 3.x (brew upgrade pandoc)")
            ok = False
    except SystemExit as error:
        print(error)
        ok = False

    if shutil.which("latexmlmath"):
        out = subprocess.run(["latexmlmath", "--VERSION"], capture_output=True, text=True)
        print(f"OK: latexmlmath ({(out.stdout or out.stderr).strip().splitlines()[0] if (out.stdout or out.stderr) else 'found'})")
    else:
        print("note: latexmlmath not found (optional fallback for formulas pandoc cannot convert)")

    for module, package in (("google.genai", "google-genai"), ("pydantic", "pydantic"), ("lxml", "lxml"),
                            ("PIL", "pillow"), ("cairosvg", "cairosvg")):
        try:
            __import__(module)
            print(f"OK: python package {package}")
        except ImportError:
            print(f"FAILED: python package {package} missing: pip install -r requirements.txt")
            ok = False

    if any(os.environ.get(k) for k in ("GEMINI_API_KEY", "GOOGLE_API_KEY")):
        print("OK: Gemini API key present (value not shown)")
    else:
        print("FAILED: no GEMINI_API_KEY / GOOGLE_API_KEY in the environment (export it in ~/.zshrc)")
        ok = False

    print(("check complete" if CHECK else "setup complete") if ok else "setup finished with problems (see FAILED lines)")
    return 0 if ok else 1


if __name__ == "__main__":
    check_args(sys.argv[1:])
    sys.exit(main())
