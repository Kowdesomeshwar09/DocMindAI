"""Command line: parse local documents and write JSON to output/.

Run from the project root (venv active):
    python -m app.parser sample_documents\\invoice.pdf
    python -m app.parser sample_documents              # every supported file in the folder
    python -m app.parser scan.jpg --print-text
    python -m app.parser big.pdf --max-pages 5 --no-tables
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

from app.parser.document_parser import SUPPORTED_SUFFIXES, parse_document, save_parsed_document
from app.parser.options import ParseOptions
from app.utils.ocr_config import OUTPUT_DIR


def _collect(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            files += sorted(f for f in p.iterdir() if f.is_file() and f.suffix.lower() in SUPPORTED_SUFFIXES)
        else:
            files.append(p)
    return files


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.parser", description="DocMind AI - Layer 1 parser")
    ap.add_argument("paths", nargs="+", help="files and/or folders")
    ap.add_argument("--out-dir", type=Path, default=OUTPUT_DIR)
    ap.add_argument("--no-ocr", action="store_true", help="never run OCR")
    ap.add_argument("--no-tables", action="store_true", help="skip pdfplumber tables")
    ap.add_argument("--max-pages", type=int, default=None)
    ap.add_argument("--dpi", type=int, default=200, help="render DPI for OCR of PDF pages")
    ap.add_argument("--print-text", action="store_true", help="print extracted text per page")
    args = ap.parse_args(argv)

    opts = ParseOptions(enable_ocr=not args.no_ocr, enable_tables=not args.no_tables,
                        max_pages=args.max_pages, ocr_dpi=args.dpi)
    files = _collect(args.paths)
    if not files:
        print("No supported files found.")
        return 1

    failed = 0
    for f in files:
        doc = parse_document(f, opts)
        out = save_parsed_document(doc, args.out_dir)
        methods = Counter(p.method for p in doc.pages)
        n_tables = sum(len(p.tables) for p in doc.pages)
        print(f"[{doc.status.upper():7s}] {f.name}  type={doc.file_type}  "
              f"pages={doc.pages_parsed}/{doc.page_count}  "
              f"methods={dict(methods)}  tables={n_tables}  {doc.processing_ms} ms")
        for e in doc.errors:
            print(f"    error: {e}")
        for w in doc.warnings:
            print(f"    warning: {w}")
        for p in doc.pages:
            for w in p.warnings:
                print(f"    p{p.page_number}: {w}")
            if p.error:
                print(f"    p{p.page_number} error: {p.error}")
            if args.print_text:
                print(f"\n----- page {p.page_number} [{p.method}] -----\n{p.text or '<no text>'}\n")
        print(f"    -> {out}")
        failed += doc.status == "failed"
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
