#!/usr/bin/env python3
"""Stage package: the deliverable folder for PMC (no model).

    python3 -B scripts/package.py 1706.03762v7

data/output/<id>/16_package/ gets
  <id>.xml          the final JATS, graphic hrefs pointing at the files below
  <id>.pdf          the arXiv PDF, when there is one
  <figure files>    PMC formats (Image Quality Specifications):
                      format: config.json package.figure_format, "png" (default; lossless, PMC
                      accepts it, much smaller) or "tiff" (LZW); FMT below means that format
                      vector PDF/EPS/PS/SVG -> FMT, RGB, no alpha, lossless, at the top of
                      PMC's range for its kind: line art (no embedded raster) 1200 dpi, combination
                      (line art + embedded raster) 900 dpi; the long edge is capped at MAX_EDGE_PX
                      SVG -> PNG (CairoSVG, rsvg-convert fallback, 300 s timeouts, named HTML
                      entities normalized, file-size scale tier, < 20000 px; the general method of
                      COURSE_BOOKS/.../json_tex_compile.py) at 1200/900 dpi -> FMT on white
                      PNG with transparency -> FMT flattened on white
                      PNG/JPEG/TIFF without transparency -> kept as is (PMC accepts them when
                      no TIFF/EPS exists; converting would not add resolution)
  manifest.json     every file: role, source, size, sha256, pixel size; status of the article
  checksums.sha256  `shasum -a 256 -c checksums.sha256` checks the folder
and data/output/<id>/<id>.zip holds the folder (16_package/).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from src.config import CONFIG, workers_for  # noqa: E402
from src.common import INPUT_DIR, final_xml_sha256, paper_dir, read_json, rel, stage_dir, write_json  # noqa: E402

FIGURE_FORMAT = str(CONFIG.get("package", {}).get("figure_format", "png")).lower()
if FIGURE_FORMAT not in ("png", "tiff"):
    raise SystemExit(f"config.json package.figure_format must be png or tiff, not {FIGURE_FORMAT!r}")
# Pillow refuses images above 2 x MAX_IMAGE_PIXELS as "decompression bombs". Renders
# here are capped at MAX_PIXELS (pdf_dpi lowers the dpi), so the limit is set just
# above that cap instead of being switched off: a figure that still passes it is
# not one this stage made and is reported, not decoded.
MAX_PIXELS = 160_000_000
try:
    from PIL import Image as _PILImage
    _PILImage.MAX_IMAGE_PIXELS = MAX_PIXELS
except ImportError:
    pass

LINE_ART_DPI = 1200   # PMC: line art 900-1200 dpi
COMBO_DPI = 900       # PMC: combination halftone + line art 500-900 dpi
MAX_EDGE_PX = 16000   # a poster-sized vector page would otherwise be gigapixels
XLINK_HREF = re.compile(r'(<(?:inline-)?graphic\b[^>]*?xlink:href=")([^"]+)(")')


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def flat_name(key: str, ext: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", str(Path(key).with_suffix("")).lstrip("./")).replace("/", "_")
    return f"{stem}{ext}"


def unique_name(folder: Path, name: str, taken: set[str]) -> Path:
    """folder/name, or folder/stem-2.ext ... when another figure already took that name."""
    stem, ext, n = Path(name).stem, Path(name).suffix, 1
    while name in taken or (folder / name).exists():
        n += 1
        name = f"{stem}-{n}{ext}"
    return folder / name


def page_inches(src: Path) -> tuple[float, float]:
    """Size of page 1 of a PDF, in inches (pdfinfo)."""
    info = subprocess.run(["pdfinfo", "-f", "1", "-l", "1", str(src)], capture_output=True, text=True, timeout=60).stdout
    m = re.search(r"Page\s+1 size:\s+([\d.]+) x ([\d.]+)", info) or re.search(r"Page size:\s+([\d.]+) x ([\d.]+)", info)
    return (float(m.group(1)) / 72, float(m.group(2)) / 72) if m else (8.5, 11.0)


def pdf_dpi(src: Path) -> tuple[int, str]:
    """Line art (no raster inside) -> 1200 dpi, combination -> 900, lowered to keep the long edge <= MAX_EDGE_PX and the area <= MAX_PIXELS."""
    listing = subprocess.run(["pdfimages", "-f", "1", "-l", "1", "-list", str(src)],
                             capture_output=True, text=True, timeout=60).stdout.splitlines()[2:]
    kind, dpi = ("combination", COMBO_DPI) if any(line.strip() for line in listing) else ("line art", LINE_ART_DPI)
    w, h = page_inches(src)
    return capped_dpi(w, h, dpi), kind


class author_raster:
    """Lifts Pillow's pixel limit while a figure of this paper (shipped or rendered here) is read (package runs single-threaded)."""

    def __enter__(self):
        from PIL import Image
        self.old, Image.MAX_IMAGE_PIXELS = Image.MAX_IMAGE_PIXELS, None

    def __exit__(self, *exc):
        from PIL import Image
        Image.MAX_IMAGE_PIXELS = self.old


def capped_dpi(w: float, h: float, dpi: int) -> int:
    """dpi lowered (never raised) so the render stays <= MAX_EDGE_PX on its long edge and
    <= MAX_PIXELS in area; 300 dpi is kept when the page allows it, never below 72."""
    w, h = max(w, 0.01), max(h, 0.01)
    limit = min(MAX_EDGE_PX / max(w, h), (MAX_PIXELS / (w * h)) ** 0.5)
    return int(max(72, min(dpi, limit)))


# SVG, after the owner's json_tex_compile.py (general parts only): named-HTML-entity
# normalization, CairoSVG first with an rsvg-convert fallback, 300 s timeouts, a
# file-size scale tier (3x/2x/1.5x/1x) and a zoom capped under librsvg's 20000 px.
SVG_TIMEOUT_SEC = 300
SVG_MAX_PX = 20000
SVG_SIZE_TIERS = ((15.0, 1.0), (8.0, 1.5), (3.0, 2.0))  # MB -> scale tier; smaller files 3.0


def svg_entities(text: str) -> str:
    """&nbsp; etc. are invalid in XML/SVG: replace named HTML entities by characters, keep the 5 XML ones."""
    import html.entities  # noqa: PLC0415
    safe = {"amp", "lt", "gt", "quot", "apos"}
    return re.sub(r"&([A-Za-z][A-Za-z0-9]+);",
                  lambda m: m.group(0) if m.group(1) in safe else html.entities.html5.get(m.group(1) + ";", m.group(0)), text)


def svg_size_pt(text: str) -> tuple[float, float]:
    """Width/height in CSS px (96/in) from width/height, else the viewBox."""
    head = text[: text.find(">", text.find("<svg")) + 1]
    units = {"px": 1, "pt": 96 / 72, "in": 96, "cm": 96 / 2.54, "mm": 96 / 25.4, "": 1}
    dims = []
    for k in ("width", "height"):
        m = re.search(rf'\b{k}="([\d.]+)\s*(px|pt|in|cm|mm|)"', head)
        dims.append(float(m.group(1)) * units[m.group(2)] if m else None)
    if None in dims:
        m = re.search(r'viewBox="[\d.\-]+[ ,]+[\d.\-]+[ ,]+([\d.]+)[ ,]+([\d.]+)"', head)
        dims = [float(m.group(1)), float(m.group(2))] if m else [800.0, 600.0]
    return dims[0], dims[1]


def svg_to_png(src: Path, out: Path) -> tuple[str, int, str]:
    """SVG -> white-background PNG at PMC resolution; returns (tool, dpi, kind)."""
    text = svg_entities(src.read_text(encoding="utf-8", errors="replace"))
    kind, dpi = (("combination", COMBO_DPI) if re.search(r"<(\w+:)?image\b", text) else ("line art", LINE_ART_DPI))
    mb = src.stat().st_size / 2**20
    tier = next((t for lim, t in SVG_SIZE_TIERS if mb >= lim), 3.0)
    w, h = svg_size_pt(text)
    zoom = dpi / 96 * tier / 3.0                      # big files render at a lower tier, as in the owner's tool
    zoom = min(zoom, (SVG_MAX_PX - 1) / max(w, h, 1.0))  # librsvg/PMC-safe pixel cap
    dpi = int(zoom * 96)
    clean = out.with_suffix(".svgtmp.svg")
    clean.write_text(text, encoding="utf-8")
    try:
        code = ("import cairosvg,sys; cairosvg.svg2png(url=sys.argv[1], write_to=sys.argv[2], "
                "scale=float(sys.argv[3]), background_color='white', unsafe=False)")
        try:
            r = subprocess.run([sys.executable, "-c", code, str(clean), str(out), str(zoom)],
                               capture_output=True, timeout=SVG_TIMEOUT_SEC)
            if r.returncode == 0 and out.is_file():
                return "cairosvg", dpi, kind
        except subprocess.TimeoutExpired:
            pass
        if not shutil.which("rsvg-convert"):
            raise RuntimeError(f"SVG conversion failed (cairosvg, no rsvg-convert): {src.name}")
        subprocess.run(["rsvg-convert", "-f", "png", "-z", f"{zoom:.4f}", "-b", "white", "-o", str(out), str(clean)],
                       check=True, capture_output=True, timeout=SVG_TIMEOUT_SEC)
        return "rsvg-convert", dpi, kind
    finally:
        clean.unlink(missing_ok=True)


def save_flat(im, out: Path, dpi) -> None:
    """Flatten onto white, RGB, and save losslessly as PNG or LZW TIFF (by out's suffix)."""
    from PIL import Image
    if im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        flat = Image.new("RGB", rgba.size, "white")
        flat.paste(rgba, mask=rgba.split()[-1])
    else:
        flat = im.convert("RGB")
    dpi = tuple(int(round(float(d))) for d in dpi)
    if out.suffix == ".png":
        flat.save(out, format="PNG", optimize=True, dpi=dpi)
    else:
        flat.save(out, format="TIFF", compression="tiff_lzw", dpi=dpi)


def to_pmc(src: Path, target_dir: Path, key: str, log: list[str], fmt: str | None = None) -> tuple[Path, str]:
    """Write the PMC-format file for one figure; returns (file, how). fmt: png | tiff (config default)."""
    from PIL import Image

    fmt = (fmt or FIGURE_FORMAT).lower()
    fext = ".png" if fmt == "png" else ".tif"
    ext = src.suffix.lower()
    if ext == ".svg":
        out = target_dir / flat_name(key, fext)
        png = out.with_suffix(".svgtmp.png")
        try:
            tool, dpi, kind = svg_to_png(src, png)
            with author_raster(), Image.open(png) as im:  # our own capped render
                im.load()
                save_flat(im, out, (dpi, dpi))
        finally:
            png.unlink(missing_ok=True)
        return out, f"svg -({tool})-> png -> {fmt} {dpi} dpi ({kind})"
    if ext == ".pdf":
        out = target_dir / flat_name(key, fext)
        dpi, kind = pdf_dpi(src)
        mode = ["-png"] if fmt == "png" else ["-tiff", "-tiffcompression", "lzw"]
        subprocess.run(["pdftoppm", *mode, "-r", str(dpi), "-singlefile",
                        "-f", "1", "-l", "1", str(src), str(out.with_suffix(""))],
                       check=True, capture_output=True, timeout=600)
        with author_raster(), Image.open(out) as im:  # our own capped render; pdftoppm writes RGB; make sure there is no alpha, dpi recorded
            im.load()
            if im.mode != "RGB" or fmt == "png":
                save_flat(im, out, (dpi, dpi))
        return out, f"pdf -> {fmt} {dpi} dpi ({kind})"
    if ext in (".eps", ".ps"):
        out = target_dir / flat_name(key, fext)
        text = src.read_bytes()
        kind, dpi = (("combination", COMBO_DPI) if re.search(rb"\b(colorimage|image|imagemask)\b", text)
                     else ("line art", LINE_ART_DPI))
        box = re.search(rb"%%BoundingBox:\s*(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)\s+(-?[\d.]+)", text)
        if box:
            x0, y0, x1, y1 = (float(v) for v in box.groups())
            dpi = capped_dpi(abs(x1 - x0) / 72, abs(y1 - y0) / 72, dpi)
        subprocess.run(["gs", "-q", "-dSAFER", "-dBATCH", "-dNOPAUSE", "-dEPSCrop", *(["-sDEVICE=png16m"] if fmt == "png" else ["-sDEVICE=tiff24nc", "-sCompression=lzw"]),
                        f"-r{dpi}", f"-sOutputFile={out}", str(src)],
                       check=True, capture_output=True, timeout=600)
        return out, f"eps -> {fmt} {dpi} dpi ({kind})"
    with author_raster(), Image.open(src) as im:  # the author's own image: decode it whatever its size
        alpha = im.mode in ("RGBA", "LA", "PA") or (im.mode == "P" and "transparency" in im.info)
        if alpha:
            out = target_dir / flat_name(key, fext)
            if out == src:
                out = out.with_name(out.stem + "_flat" + fext)
            save_flat(im, out, im.info.get("dpi", (300, 300)))
            return out, f"transparent raster -> {fmt} on white"
    out = target_dir / flat_name(key, ext)
    shutil.copy2(src, out)
    return out, "kept"


PMC_FORMATS = {".tif", ".tiff", ".png", ".jpg", ".jpeg", ".gif"}


def write_zip(pid: str) -> Path:
    out = stage_dir(pid, "package", create=False)
    zip_path = paper_dir(pid) / f"{pid}.zip"
    with zipfile.ZipFile(zip_path, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(out.iterdir()):
            z.write(p, f"{pid}/{p.name}")
    return zip_path


def verify(pid: str) -> list[str]:
    """Re-read the finished package: checksums, every href, formats, the zip. [] = sound."""
    out = stage_dir(pid, "package", create=False)
    problems: list[str] = []
    if not (out / "manifest.json").is_file() or not (out / "checksums.sha256").is_file():
        return ["no manifest.json / checksums.sha256"]
    manifest = read_json(out / "manifest.json")
    if manifest.get("xml_sha256") != final_xml_sha256(pid):
        problems.append("package built from a different XML than the current one")
    lines = [l.split("  ", 1) for l in (out / "checksums.sha256").read_text(encoding="utf-8").splitlines() if l.strip()]
    listed = {name for _, name in lines}
    for digest, name in lines:
        p = out / name
        if not p.is_file():
            problems.append(f"checksums list {name} but it is missing")
        elif sha256(p) != digest:
            problems.append(f"checksum mismatch: {name}")
    present = {p.name for p in out.iterdir()} - {"manifest.json", "checksums.sha256"}
    for extra in sorted(present - listed):
        problems.append(f"{extra} is in the package but not in checksums.sha256")
    if f"{pid}.xml" not in listed:
        problems.append("article XML missing from the package")
    else:
        hrefs = [m.group(2) for m in XLINK_HREF.finditer((out / f"{pid}.xml").read_text(encoding="utf-8"))]
        for href in hrefs:
            if re.match(r"[a-z]+://", href):
                continue
            if "/" in href or not (out / href).is_file():
                problems.append(f"graphic href {href} does not resolve to a file in the package")
            elif Path(href).suffix.lower() not in PMC_FORMATS:
                problems.append(f"graphic {href} is not a PMC image format")
    seen: dict[str, str] = {}
    for e in manifest.get("files", []):
        if e.get("role") == "figure" and seen.setdefault(e["file"], e.get("source")) != e.get("source"):
            problems.append(f"{e['file']} is the output of two different figures ({seen[e['file']]}, {e.get('source')})")
    for e in manifest.get("files", []):
        if e.get("role") == "figure" and e.get("how", "").startswith("copied (conversion failed)"):
            problems.append(f"{e['file']}: conversion failed, original copied")
    zip_path = paper_dir(pid) / f"{pid}.zip"
    if not zip_path.is_file():
        problems.append("zip missing")
    else:
        with zipfile.ZipFile(zip_path) as z:
            # REVIEW 2.14: exactly the folder's files under <pid>/, each byte for byte
            members = z.namelist()
            expected = {f"{pid}/{name}" for name in present | {"manifest.json", "checksums.sha256"}}
            if len(members) != len(set(members)):
                problems.append("zip holds a member twice")
            if set(members) != expected:
                problems.append("zip contents differ from the package folder"
                                + (f": extra {sorted(set(members) - expected)[:5]}" if set(members) - expected else "")
                                + (f": missing {sorted(expected - set(members))[:5]}" if expected - set(members) else ""))
            bad = z.testzip()
            if bad:
                problems.append(f"zip member corrupt: {bad}")
            else:
                for member in sorted(set(members) & expected):
                    if hashlib.sha256(z.read(member)).hexdigest() != sha256(out / member.split("/", 1)[1]):
                        problems.append(f"zip member {member} differs from the package folder's file")
    return problems


def stamp(pid: str, status: str) -> None:
    """status.py writes its decision into the manifest (and the zip) after deciding."""
    out = stage_dir(pid, "package", create=False)
    if (out / "manifest.json").is_file():
        manifest = read_json(out / "manifest.json")
        manifest["status"] = status
        write_json(out / "manifest.json", manifest)
        write_zip(pid)


def convert_one(job: tuple) -> tuple:
    """Convert one figure in its own folder (runs in a worker process, so author_raster's Pillow toggle is per-process)."""
    _, key, src, tmp = job
    src, tmp = Path(src), Path(tmp)
    tmp.mkdir(parents=True, exist_ok=True)
    log: list[str] = []
    problem = None
    try:
        f, how = to_pmc(src, tmp, key, log)
    except Exception as error:  # noqa: BLE001
        href = key
        log.append(f"could not convert {href}: {error}; original copied")
        problem = f"could not convert {href} to a PMC format: {error}"
        f, how = tmp / flat_name(key, src.suffix.lower()), "copied (conversion failed)"
        shutil.copy2(src, f)
    return str(f), how, log, problem


def convert_all(jobs: list[tuple], workers: int) -> dict[str, tuple]:
    """{key: convert_one(job)}; conversions run in parallel processes, callers consume them in document order."""
    if workers <= 1 or len(jobs) <= 1:
        return {job[1]: convert_one(job) for job in jobs}
    from concurrent.futures import ProcessPoolExecutor
    with ProcessPoolExecutor(max_workers=min(workers, len(jobs))) as pool:
        return {job[1]: r for job, r in zip(jobs, pool.map(convert_one, jobs))}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("paper_id")
    args = parser.parse_args()
    pid = args.paper_id
    from PIL import Image

    xml_path = paper_dir(pid) / f"{pid}.xml"
    if not xml_path.is_file():
        print(f"FAILED: no {rel(xml_path)}", file=sys.stderr)
        return 1
    out = stage_dir(pid, "package")
    if out.exists():
        shutil.rmtree(out)
    out.mkdir(parents=True)
    files_dir = stage_dir(pid, "sources", create=False) / "files"
    log: list[str] = []
    problems: list[str] = []
    entries: list[dict] = []
    done: dict[str, str] = {}
    xml = xml_path.read_text(encoding="utf-8")

    keys: list[str] = []  # local figure files, first-use order
    for m in XLINK_HREF.finditer(xml):
        href = m.group(2)
        key = href[2:] if href.startswith("./") else href
        if not re.match(r"[a-z]+://", href) and key not in keys:
            keys.append(key)
    jobs = [(i, key, str(files_dir / key), str(out / ".convert_tmp" / f"{i:04d}")) for i, key in enumerate(keys)
            if (files_dir / key).is_file() and ".." not in Path(key).parts]
    converted = convert_all(jobs, workers_for("package", 8))

    def swap(m: re.Match) -> str:
        href = m.group(2)
        if re.match(r"[a-z]+://", href):
            return m.group(0)
        key = href[2:] if href.startswith("./") else href
        if key not in done:
            if key not in converted:
                log.append(f"missing figure file {href}; href left as is")
                problems.append(f"missing figure file {href}")
                return m.group(0)
            f, how, lines, problem = converted[key]
            log.extend(lines)
            if problem:
                problems.append(problem)
            f = Path(f).rename(unique_name(out, Path(f).name, set(done.values())))  # a.pdf and a.png must not share a.png
            done[key] = f.name
            info = {"file": f.name, "role": "figure", "source": key, "how": how}
            try:
                with Image.open(f) as im:
                    info["pixels"] = list(im.size)
                    info["mode"] = im.mode
            except Exception as error:  # noqa: BLE001
                problems.append(f"{f.name}: not a readable image ({error})")
            entries.append(info)
        return m.group(1) + done[key] + m.group(3)

    xml = XLINK_HREF.sub(swap, xml)
    shutil.rmtree(out / ".convert_tmp", ignore_errors=True)
    (out / f"{pid}.xml").write_text(xml, encoding="utf-8")
    entries.insert(0, {"file": f"{pid}.xml", "role": "article", "source": rel(xml_path)})
    pdf = INPUT_DIR / f"{pid}.pdf"
    if pdf.is_file():
        shutil.copy2(pdf, out / pdf.name)
        entries.insert(1, {"file": pdf.name, "role": "pdf", "source": rel(pdf)})
    else:
        problems.append(f"no arXiv PDF {rel(pdf)} to include")
    for e in entries:
        p = out / e["file"]
        e["bytes"] = p.stat().st_size
        e["sha256"] = sha256(p)
    (out / "checksums.sha256").write_text("".join(f"{e['sha256']}  {e['file']}\n" for e in entries), encoding="utf-8")
    write_json(out / "manifest.json", {"paper_id": pid, "status": None, "figure_format": FIGURE_FORMAT,
                                       "files": entries, "log": log,
                                       "xml_sha256": final_xml_sha256(pid), "problems": problems})
    write_zip(pid)
    problems += verify(pid)
    if problems:
        manifest = read_json(out / "manifest.json")
        manifest["problems"] = sorted(set(problems))
        write_json(out / "manifest.json", manifest)
        write_zip(pid)
    figs = [e for e in entries if e["role"] == "figure"]
    print(f"OK: {len(figs)} figure file(s) ({sum(e['how'] != 'kept' for e in figs)} converted), "
          f"manifest + checksums -> {rel(out)}, zip {rel(paper_dir(pid) / (pid + '.zip'))}")
    for line in log:
        print(f"  {line}")
    for p in sorted(set(problems)):
        print(f"  PROBLEM: {p}")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
