"""Command line: parse (Layer 1) + gate (Layer 2) local documents.

Run from the project root (venv active):
    python -m app.gating sample_documents
    python -m app.gating invoice.pdf --evidence
    python -m app.gating output\\invoice.parsed.json     # gate an existing Layer 1 result

Writes output/<name>.parsed.json and output/<name>.gating.json.
Exit code 1 if any document is rejected.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

from app.gating.gate import gate_document, save_gating_result
from app.parser.document_parser import SUPPORTED_SUFFIXES, parse_document, save_parsed_document
from app.parser.options import ParseOptions
from app.parser.schemas import ParsedDocument
from app.utils.ocr_config import OUTPUT_DIR


def _collect(paths: list[str]) -> list[Path]:
    files: list[Path] = []
    for p in map(Path, paths):
        if p.is_dir():
            files += sorted(f for f in p.iterdir()
                            if f.is_file() and f.suffix.lower() in SUPPORTED_SUFFIXES)
        else:
            files.append(p)
    return files


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m app.gating", description="DocMind AI - Layer 2 gating")
    ap.add_argument("paths", nargs="+", help="documents, folders, or *.parsed.json files")
    ap.add_argument("--out-dir", type=Path, default=OUTPUT_DIR)
    ap.add_argument("--no-ocr", action="store_true")
    ap.add_argument("--max-pages", type=int, default=None)
    ap.add_argument("--evidence", action="store_true", help="print classification and field evidence")
    args = ap.parse_args(argv)

    files = _collect(args.paths)
    if not files:
        print("No supported files found.")
        return 1

    opts = ParseOptions(enable_ocr=not args.no_ocr, max_pages=args.max_pages)
    rejected = 0
    for f in files:
        if f.name.endswith(".parsed.json"):
            parsed = ParsedDocument.model_validate_json(f.read_text(encoding="utf-8"))
        else:
            parsed = parse_document(f, opts)
            save_parsed_document(parsed, args.out_dir)
        r = gate_document(parsed)
        out = save_gating_result(r, args.out_dir)

        print(f"[{r.validation_status.upper():19s}] {r.file_name}")
        print(f"    type={r.detected_document_type} confidence={r.classification_confidence:.2f} "
              f"({r.classification_confidence_label}) quality={r.quality_score} route={r.routing_target}")
        print(f"    why: {r.classification_explanation}")
        if r.missing_fields:
            print(f"    missing required: {', '.join(r.missing_fields)}")
        if r.missing_optional_fields:
            print(f"    missing optional: {', '.join(r.missing_optional_fields)}")
        for i in r.warnings:
            if i.severity != "info":
                pages = f" (pages {i.pages})" if i.pages else ""
                print(f"    {i.severity}: {i.message}{pages}")
        if args.evidence:
            for e in r.classification_evidence:
                print(f"    evidence p{e.page_number} [{e.rule_id} +{e.weight:g}]: {e.matched_text!r}")
            for fc in r.field_checks:
                mark = "found" if fc.found else "MISSING"
                ev = f" p{fc.evidence[0].page_number}: {fc.evidence[0].matched_text!r}" if fc.evidence else ""
                print(f"    field {fc.name} ({'required' if fc.required else 'optional'}) {mark}{ev}")
        print(f"    -> {out}")
        rejected += r.validation_status == "rejected"
    return 1 if rejected else 0


if __name__ == "__main__":
    sys.exit(main())
