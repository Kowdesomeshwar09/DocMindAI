"""Command line: parse (Layer 1) + gate (Layer 2) + extract (Layer 3).

Run from the project root (venv active):
    python -m app.extractor sample_documents
    python -m app.extractor invoice.pdf --fields
    python -m app.extractor output\\invoice.parsed.json    # reuse a Layer 1 result
    python -m app.extractor scan.png --force               # extract even if Layer 2 sent it to review

Writes output/<name>.parsed.json, .gating.json and .extraction.json.
Exit code 1 if any document failed or needs review.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.extractor.extract import extract_document, save_extraction_result
from app.gating.__main__ import _collect
from app.gating.gate import gate_document, save_gating_result
from app.parser.document_parser import parse_document, save_parsed_document
from app.parser.options import ParseOptions
from app.parser.schemas import ParsedDocument
from app.utils.ocr_config import OUTPUT_DIR


def _show(value) -> str:
    if isinstance(value, float):
        return f"{value:,.2f}"
    return str(value).replace("\n", " ")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.extractor", description="DocMind AI - Layer 3 extraction")
    ap.add_argument("paths", nargs="+", help="documents, folders, or *.parsed.json files")
    ap.add_argument("--out-dir", type=Path, default=OUTPUT_DIR)
    ap.add_argument("--no-ocr", action="store_true")
    ap.add_argument("--max-pages", type=int, default=None)
    ap.add_argument("--force", action="store_true",
                    help="extract with Layer 2's suggested extractor even if it routed the document to review")
    ap.add_argument("--fields", action="store_true", help="print every field, line item and check")
    args = ap.parse_args(argv)

    files = _collect(args.paths)
    if not files:
        print("No supported files found.")
        return 1

    opts = ParseOptions(enable_ocr=not args.no_ocr, max_pages=args.max_pages)
    bad = 0
    for f in files:
        if f.name.endswith(".parsed.json"):
            parsed = ParsedDocument.model_validate_json(f.read_text(encoding="utf-8"))
        else:
            parsed = parse_document(f, opts)
            save_parsed_document(parsed, args.out_dir)
        gating = gate_document(parsed)
        save_gating_result(gating, args.out_dir)
        r = extract_document(parsed, gating, force=args.force)
        out = save_extraction_result(r, args.out_dir)

        print(f"[{r.status.upper():22s}] {r.file_name}  ({r.document_type}, {r.processing_ms} ms)")
        print(f"    {r.status_reason}")
        for name in ("invoice_number", "invoice_date", "supplier_name", "customer_name", "grand_total"):
            fld = r.field(name)
            if fld is not None:
                val = _show(fld.value) if fld.value is not None else "-"
                print(f"    {name:15s} {fld.status:9s} {fld.confidence:.2f}  {val}")
        if r.line_items_status != "not_applicable":
            print(f"    line items: {len(r.line_items)} ({r.line_items_status})")
        failed = [c for c in r.checks if c.passed is False]
        if r.extractor:
            print(f"    checks: {sum(c.passed is True for c in r.checks)} passed, {len(failed)} failed")
        for c in failed:
            print(f"    {c.severity}: {c.description}: {c.message}")
        if args.fields:
            for fld in r.fields:
                if fld.status == "missing" and not fld.required:
                    continue
                val = _show(fld.value) if fld.value is not None else "-"
                where = f" p{fld.source.page_number} {fld.bbox_precision} {fld.source.bbox}" if fld.source else ""
                print(f"      {fld.name:17s} {fld.status:9s} {fld.confidence:.2f} {fld.method or '':16s} {val}{where}")
                if fld.note:
                    print(f"        note: {fld.note}")
            for item in r.line_items:
                cells = ", ".join(f"{k}={_show(c.value)}" for k, c in item.cells.items())
                print(f"      item {item.index} [{item.status}] {cells}")
        print(f"    -> {out}")
        bad += r.status in ("failed", "needs_review")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
