#!/usr/bin/env python3
"""Check the final article against PMC style with PMC's own Style Checker.

Runs PMC's official downloadable Style Checker (vendor/nlm-style/, fetched by
scripts/setup.py from https://pmc.ncbi.nlm.nih.gov/pub/stylechecker-info/)
locally with lxml (it is XSLT 1.0). The article is parsed with its JATS DTD
loaded, because several PMC tests use id(). Same rules as the web checker
at https://pmc.ncbi.nlm.nih.gov/tools/stylechecker/ for the same version.

Exit 1 if PMC reports any <error> not in ACCEPTED_ERRORS (below); accepted
errors and warnings are listed but do not fail.
No model is called and the article is not changed.

Output: 15_pmc_style/pmc_style.json, 15_pmc_style/pmc_style_report.html
"""

from __future__ import annotations

import argparse
import re
import sys
from collections import Counter
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from lxml import etree  # noqa: E402

from src.common import final_xml_sha256, VENDOR_DIR, need, paper_dir, rel, stage_dir, write_json, write_text  # noqa: E402

STYLE_DIR = VENDOR_DIR / "nlm-style"
# PMC errors accepted on purpose (counted as "accepted", do not fail the check).
# Match on the start of PMC's message. Edit this list to accept or un-accept one.
ACCEPTED_ERRORS = {
    # empty: the ISSN now comes from scripts/config.json (placeholder 0000-0000 until the real one exists)
}


def checker_version(style_dir: Path = STYLE_DIR) -> str:
    """The Style Checker version, e.g. "5.49", from the "NLM STYLECHECKER / Version 5.49" header
    of nlm-stylechecker.xsl (scripts/setup.py unpacks the archive into vendor/nlm-style/, so no
    file or folder name carries the version). Falls back to "nlm-style-<v>" in a file name; "" if neither."""
    xsl = style_dir / "nlm-stylechecker.xsl"
    if xsl.is_file():
        head = xsl.read_text(encoding="utf-8", errors="replace")[:20000]
        m = re.search(r"NLM\s+STYLECHECKER\s+Version\s+(\d+(?:\.\d+)+)", head, re.I)
        if m:
            return m.group(1)
    if style_dir.is_dir():
        m = re.search(r"nlm-style-(\d+(?:\.\d+)+)", " ".join(p.name for p in style_dir.iterdir()))
        if m:
            return m.group(1)
    return ""


def dtd_resolver(xml_text: str) -> etree.Resolver:
    """Point the article's DOCTYPE system id at the vendored JATS DTD."""
    m = re.search(r'<!DOCTYPE\s+article\s+PUBLIC\s+"[^"]*"\s+"([^"]+)"', xml_text)
    system = Path(m.group(1)).name if m else ""
    hits = list(VENDOR_DIR.rglob(system)) if system else []

    class R(etree.Resolver):
        def resolve(self, url, pubid, context):
            if hits and url and Path(url).name == system:
                return self.resolve_filename(str(hits[0]), context)
            return None
    if not hits:
        raise SystemExit(f"ERROR: DTD {system or '(no DOCTYPE)'} not in vendor/; run scripts/setup.py")
    return R()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("paper_id")
    ap.add_argument("--style", default="article", choices=("article", "manuscript", "book"))
    args = ap.parse_args()

    checker = STYLE_DIR / "nlm-stylechecker.xsl"
    if not checker.exists():
        raise SystemExit("ERROR: PMC Style Checker missing; run scripts/setup.py")
    article = need(paper_dir(args.paper_id) / f"{args.paper_id}.xml", "validate").resolve()
    # resolve_entities=True: lxml 6 defaults to "internal", which stops the DTD's own
    # parameter-entity modules loading ("Entity 'journalpubcustom-modules.ent' not defined");
    # only the vendored DTD is read (no_network)
    parser = etree.XMLParser(load_dtd=True, no_network=True, resolve_entities=True, huge_tree=True)
    parser.resolvers.add(dtd_resolver(article.read_text(encoding="utf-8")))
    doc = etree.parse(str(article), parser)

    result = etree.XSLT(etree.parse(str(checker)))(doc, style=etree.XSLT.strparam(args.style))
    root = result.getroot()
    if root is None:  # the checker produced nothing: never read that as "0 errors"
        raise SystemExit(f"ERROR: PMC Style Checker returned no result: {result.error_log}")
    version = checker_version()

    def items(kind):
        out = []
        for e in root.iter(kind):
            parent = e.getparent()
            out.append({"message": " ".join((e.text or "").split()),
                        "element": parent.tag if parent is not None else "",
                        "id": parent.get("id", "") if parent is not None else ""})
        return out
    errors, warnings = items("error"), items("warning")
    accepted = [dict(e, why=why) for e in errors for k, why in ACCEPTED_ERRORS.items() if e["message"].startswith(k)]
    errors = [e for e in errors if not any(e["message"].startswith(k) for k in ACCEPTED_ERRORS)]

    out = stage_dir(args.paper_id, "pmc_style")
    write_json(out / "pmc_style.json", {"style": args.style, "checker_version": version, "checker_ran": True,
                                       "xml_sha256": final_xml_sha256(args.paper_id),
                                       "errors": errors, "accepted_errors": accepted, "warnings": warnings})
    reporter = STYLE_DIR / "style-reporter.xsl"
    if reporter.exists():
        try:
            write_text(out / "pmc_style_report.html", str(etree.XSLT(etree.parse(str(reporter)))(result)))
        except Exception as error:  # noqa: BLE001
            print(f"note: HTML report not made: {error}")

    for kind, rows in (("ERROR", errors), ("accepted error", accepted), ("warning", warnings)):
        for msg, n in Counter(r["message"] for r in rows).most_common():
            print(f"  {kind} x{n}: {msg}")
    status = "FAILED" if errors else "OK"
    print(f"{status}: PMC style ({args.style}): {len(errors)} errors, {len(accepted)} accepted, {len(warnings)} warnings -> {rel(out / 'pmc_style.json')}")
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
