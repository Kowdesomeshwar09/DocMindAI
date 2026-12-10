"""PDF text-extraction smoke test (PyMuPDF, native text layer, no OCR).

Usage:
    python app/parser/pdf_smoke_test.py               # uses/creates sample_documents/sample.pdf
    python app/parser/pdf_smoke_test.py path\\to.pdf  # any local PDF

Writes output/pdf_smoke_test_result.json. Also self-tests that empty and
corrupted PDFs are reported as errors instead of crashing.
"""

from __future__ import annotations

import json
import sys
from datetime import datetime, timezone
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
SAMPLE_PDF = PROJECT_ROOT / "sample_documents" / "sample.pdf"
OUTPUT_JSON = PROJECT_ROOT / "output" / "pdf_smoke_test_result.json"

import pymupdf  # noqa: E402  (PyMuPDF; `fitz` is the deprecated alias)

SAMPLE_PAGES = [
    "DocMind AI - Sample Invoice\n"
    "Invoice Number: INV-2026-0001\n"
    "Invoice Date: 09-12-2026\n"
    "Bill To: Example Traders Pvt Ltd\n"
    "Total Amount: INR 12,500.00",
    "Page two - Terms and Conditions\n"
    "Payment due within 30 days of the invoice date.",
]


def create_sample_pdf(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = pymupdf.open()
    for text in SAMPLE_PAGES:
        page = doc.new_page(width=595, height=842)  # A4 in points
        page.insert_text((72, 90), text, fontsize=12, fontname="helv")
    doc.save(path)
    doc.close()


def extract_pdf(source: Path | bytes, name: str | None = None) -> dict:
    """Extract native text per page. Never raises; errors go into the result."""
    label = name or str(source)
    result: dict = {
        "file": label,
        "status": "ok",
        "page_count": 0,
        "pages": [],
        "pages_needing_ocr": [],
        "error": None,
    }
    try:
        if isinstance(source, Path):
            if not source.is_file():
                raise FileNotFoundError(f"No such file: {source}")
            if source.stat().st_size == 0:
                raise ValueError("File is empty (0 bytes)")
            doc = pymupdf.open(source)
        else:
            if not source:
                raise ValueError("File is empty (0 bytes)")
            doc = pymupdf.open(stream=source, filetype="pdf")
    except Exception as exc:  # noqa: BLE001
        result.update(status="error", error=f"{type(exc).__name__}: {exc}")
        return result

    with doc:
        if doc.needs_pass:
            result.update(status="error", error="PDF is password-protected")
            return result
        if doc.page_count == 0:
            result.update(status="error", error="PDF has no pages (empty or corrupted)")
            return result
        result["page_count"] = doc.page_count
        for index, page in enumerate(doc):
            try:
                text = page.get_text("text", sort=True).strip()
            except Exception as exc:  # noqa: BLE001
                text = ""
                result.setdefault("page_errors", []).append(
                    {"page_number": index + 1, "error": f"{type(exc).__name__}: {exc}"}
                )
            result["pages"].append(
                {
                    "page_number": index + 1,  # 1-based, as humans count pages
                    "char_count": len(text),
                    "has_native_text": bool(text),
                    "text": text,
                }
            )
            if not text:
                result["pages_needing_ocr"].append(index + 1)
    if result["pages"] and not any(p["has_native_text"] for p in result["pages"]):
        result["status"] = "no_native_text"  # likely scanned -> route to OCR
    return result


def _blank_pdf_bytes() -> bytes:
    doc = pymupdf.open()
    doc.new_page()
    data = doc.tobytes()
    doc.close()
    return data


def main() -> int:
    target = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else SAMPLE_PDF
    if target == SAMPLE_PDF and not SAMPLE_PDF.exists():
        create_sample_pdf(SAMPLE_PDF)
        print(f"Created sample PDF: {SAMPLE_PDF}")

    print(f"PyMuPDF {pymupdf.VersionBind} | extracting: {target}")
    main_result = extract_pdf(target)
    for page in main_result["pages"]:
        print(f"\n--- Page {page['page_number']} ({page['char_count']} chars) ---")
        print(page["text"] or "<no native text: needs OCR>")
    if main_result["error"]:
        print(f"\nERROR: {main_result['error']}")

    # Robustness self-tests (in memory, nothing written to sample_documents).
    edge_cases = {
        "empty_bytes.pdf": b"",
        "corrupted.pdf": b"%PDF-1.7\nthis is not a real pdf body\n%%EOF",
        "random_bytes.pdf": bytes(range(256)) * 4,
        "blank_page.pdf": _blank_pdf_bytes(),
    }
    edge_results = {}
    print("\nEdge-case handling:")
    for name, data in edge_cases.items():
        r = extract_pdf(data, name=name)
        edge_results[name] = {"status": r["status"], "error": r["error"],
                              "page_count": r["page_count"],
                              "pages_needing_ocr": r["pages_needing_ocr"]}
        print(f"  {name:18s} -> status={r['status']}"
              + (f", error={r['error']}" if r["error"] else "")
              + (f", pages_needing_ocr={r['pages_needing_ocr']}" if r["pages_needing_ocr"] else ""))

    edge_ok = (
        edge_results["empty_bytes.pdf"]["status"] == "error"
        and edge_results["corrupted.pdf"]["status"] == "error"
        and edge_results["random_bytes.pdf"]["status"] == "error"
        and edge_results["blank_page.pdf"]["status"] == "no_native_text"
    )
    main_ok = main_result["status"] == "ok" and main_result["page_count"] > 0
    if target == SAMPLE_PDF:
        main_ok = main_ok and "INV-2026-0001" in main_result["pages"][0]["text"]

    OUTPUT_JSON.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT_JSON.write_text(
        json.dumps(
            {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "engine": f"PyMuPDF {pymupdf.VersionBind}",
                "result": main_result,
                "edge_cases": edge_results,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"\nSaved JSON: {OUTPUT_JSON}")
    passed = main_ok and edge_ok
    print(f"PDF SMOKE TEST: {'PASS' if passed else 'FAIL'}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
