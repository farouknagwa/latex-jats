"""Parse \\includegraphics options from flattened TeX for the preview PDF sidecar."""

from __future__ import annotations

import re
from pathlib import Path

_INCLUDE = re.compile(
    r"\\includegraphics\s*(\*?)\s*(?:\[(?P<opts>[^\]]*)\])?\s*\{(?P<name>[^}]+)\}"
)
_IFFALSE = re.compile(r"\\iffalse\b.*?\\fi\b", re.S)
_COMMENT = re.compile(r"(?<!\\)%[^\n]*")


def _strip(tex: str) -> str:
    tex = _IFFALSE.sub(" ", tex or "")
    tex = _COMMENT.sub(" ", tex)
    return tex


def _opt_map(opts: str) -> dict[str, str]:
    out: dict[str, str] = {}
    if not opts:
        return out
    for part in opts.split(","):
        part = part.strip()
        if not part:
            continue
        if "=" in part:
            k, v = part.split("=", 1)
            k, v = k.strip(), v.strip()
        else:
            k, v = part, "true"
        if k in ("width", "height", "scale", "keepaspectratio"):
            out[k] = v
    return out


def _as_pandoc_len(value: str) -> str | None:
    value = (value or "").strip()
    if not value:
        return None
    m = re.fullmatch(
        r"([0-9]*\.?[0-9]+)\s*(\\(?:linewidth|textwidth|columnwidth|hsize))",
        value.replace(" ", ""),
    )
    if m:
        frac = float(m.group(1))
        return f"{max(1, min(100, int(round(frac * 100))))}%"
    if re.fullmatch(r"[0-9]*\.?[0-9]+\s*(cm|mm|in|pt|bp|px|em|ex)", value.replace(" ", "")):
        return value.replace(" ", "")
    if value == "keepaspectratio" or value == "true":
        return value
    return value


def parse_includegraphics(tex: str) -> dict[str, dict]:
    """stem -> last options dict {width,height,scale,keepaspectratio} (document order for dups)."""
    out: dict[str, dict] = {}
    order: list[str] = []
    for m in _INCLUDE.finditer(_strip(tex)):
        name = m.group("name").strip()
        stem = Path(name).name
        if stem.lower().endswith((".pdf", ".png", ".jpg", ".jpeg", ".eps", ".ps", ".svg")):
            stem = Path(stem).stem
        else:
            stem = Path(stem).stem
        opts = _opt_map(m.group("opts") or "")
        converted = {}
        if "width" in opts:
            converted["width"] = _as_pandoc_len(opts["width"]) or opts["width"]
        if "height" in opts:
            converted["height"] = _as_pandoc_len(opts["height"]) or opts["height"]
        if "scale" in opts:
            converted["scale"] = opts["scale"]
        if opts.get("keepaspectratio"):
            converted["keepaspectratio"] = True
        out[stem] = converted
        order.append(stem)
    out["_order"] = order
    return out


def match_stem(href: str, table: dict) -> dict | None:
    name = Path((href or "").split("/")[-1]).name
    stem = Path(name).stem
    if stem in table and stem != "_order":
        return table[stem]
    return None


def row_fit_percents(widths: list[float]) -> list[float]:
    """Scale a row of percent widths so they sum to at most 100."""
    total = sum(widths)
    if total <= 100 or total <= 0:
        return list(widths)
    return [w * 100.0 / total for w in widths]
