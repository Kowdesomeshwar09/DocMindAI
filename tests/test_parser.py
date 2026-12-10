"""Layer 1 parser tests. OCR tests use the real local PP-OCRv5 mobile models
(the engine loads once, ~6 s, then each page takes about a second)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from app.parser import ParseOptions, parse_document, save_parsed_document
from app.parser.ocr_engine import OcrLine, lines_to_text, sort_reading_order
from app.parser.pdf_parser import _garbled_ratio
from tests.conftest import SCAN_LINES, norm

SCAN_TOKENS = ["INVOICENOINV1001", "TOTAL250000"]


# ---------- native PDFs ----------

def test_native_pdf_uses_text_layer_without_ocr(native_pdf):
    doc = parse_document(native_pdf)
    assert doc.status == "ok", doc.errors
    assert doc.file_type == "pdf" and doc.page_count == 2
    assert [p.page_number for p in doc.pages] == [1, 2]
    assert all(p.method == "native" for p in doc.pages)
    assert "PO-7781" in doc.pages[0].text
    assert "14 days" in doc.pages[1].text
    block = doc.pages[0].blocks[0]
    assert block.source == "native" and block.confidence is None
    x0, y0, x1, y1 = block.bbox
    assert 0 <= x0 < x1 <= doc.pages[0].width and 0 <= y0 < y1 <= doc.pages[0].height
    assert doc.sha256 and len(doc.sha256) == 64


def test_table_extraction(table_pdf):
    doc = parse_document(table_pdf)
    tables = doc.pages[0].tables
    assert len(tables) == 1
    t = tables[0]
    assert (t.n_rows, t.n_cols) == (3, 3)
    assert t.rows[0] == ["Item", "Qty", "Price"]
    assert t.rows[2] == ["Gadget", "5", "40.00"]


def test_tables_can_be_disabled(table_pdf):
    doc = parse_document(table_pdf, ParseOptions(enable_tables=False))
    assert doc.pages[0].tables == []


def test_max_pages(native_pdf):
    doc = parse_document(native_pdf, ParseOptions(max_pages=1))
    assert doc.pages_parsed == 1 and doc.page_count == 2
    assert doc.status == "partial"


# ---------- scanned / mixed PDFs (OCR) ----------

def test_scanned_pdf_is_ocrd(scanned_pdf):
    doc = parse_document(scanned_pdf)
    page = doc.pages[0]
    assert doc.status == "ok", doc.errors
    assert page.method == "ocr"
    assert page.native_char_count == 0 and page.image_coverage > 0.2
    for token in SCAN_TOKENS:
        assert token in norm(page.text), page.text
    assert page.ocr_mean_confidence and page.ocr_mean_confidence > 0.6
    # OCR boxes are converted back to PDF points: the image occupies y 0..212 pt.
    for b in page.blocks:
        assert b.source == "ocr" and 0 <= b.bbox[1] < b.bbox[3] <= 215


def test_mixed_pdf_routes_per_page(mixed_pdf):
    doc = parse_document(mixed_pdf)
    assert [p.method for p in doc.pages] == ["native", "ocr"]
    assert "Party B" in doc.pages[0].text
    assert "INV1001" in norm(doc.pages[1].text)


def test_ocr_lines_in_reading_order(scanned_pdf):
    text = parse_document(scanned_pdf).pages[0].text
    rows = [norm(r) for r in text.splitlines()]
    expected = [norm(l) for l in SCAN_LINES]
    # each expected line appears, in order
    positions = [next(i for i, r in enumerate(rows) if e[:6] in r) for e in expected]
    assert positions == sorted(positions)


def test_scanned_pdf_with_ocr_disabled(scanned_pdf):
    doc = parse_document(scanned_pdf, ParseOptions(enable_ocr=False))
    assert doc.pages[0].method == "skipped"
    assert doc.status == "failed"


def test_blank_pdf_page_is_empty(blank_pdf):
    doc = parse_document(blank_pdf)
    assert doc.pages[0].method == "empty"
    assert doc.status == "ok"
    assert any("No readable text" in w for w in doc.warnings)


# ---------- images ----------

@pytest.mark.parametrize("fixture", ["png_image", "jpeg_image", "transparent_png"])
def test_image_ocr(fixture, request):
    doc = parse_document(request.getfixturevalue(fixture))
    page = doc.pages[0]
    assert doc.status == "ok", doc.errors
    assert page.method == "ocr" and page.unit == "px"
    for token in SCAN_TOKENS:
        assert token in norm(page.text), page.text


def test_multipage_tiff(multipage_tiff):
    doc = parse_document(multipage_tiff)
    assert doc.file_type == "tiff" and doc.page_count == 2
    assert "ALPHA" in norm(doc.pages[0].text)
    assert "BRAVO" in norm(doc.pages[1].text)


# ---------- bad input ----------

def test_missing_file(tmp_path):
    doc = parse_document(tmp_path / "nope.pdf")
    assert doc.status == "failed" and "not found" in doc.errors[0]


def test_empty_file(tmp_path):
    p = tmp_path / "empty.pdf"
    p.write_bytes(b"")
    doc = parse_document(p)
    assert doc.status == "failed" and "empty" in doc.errors[0]


def test_corrupted_pdf(tmp_path):
    p = tmp_path / "broken.pdf"
    p.write_bytes(b"%PDF-1.7\nnot really a pdf\n%%EOF")
    doc = parse_document(p)
    assert doc.status == "failed" and doc.errors


def test_truncated_pdf(native_pdf, tmp_path):
    p = tmp_path / "truncated.pdf"
    data = native_pdf.read_bytes()
    p.write_bytes(data[: len(data) // 2])
    doc = parse_document(p)  # must not raise; MuPDF may repair or fail
    assert doc.status in ("ok", "partial", "failed")
    if doc.status != "failed":
        assert any("repaired" in w or "MuPDF" in w for w in doc.warnings)


def test_corrupted_image(tmp_path):
    p = tmp_path / "broken.png"
    p.write_bytes(b"\x89PNG\r\n\x1a\n" + b"\x00" * 50)
    doc = parse_document(p)
    assert doc.status == "failed" and doc.file_type == "png"


def test_unsupported_type(tmp_path):
    p = tmp_path / "notes.txt"
    p.write_text("hello")
    doc = parse_document(p)
    assert doc.status == "failed" and "Unsupported" in doc.errors[0]


def test_encrypted_pdf(encrypted_pdf):
    doc = parse_document(encrypted_pdf)
    assert doc.status == "failed" and "password" in doc.errors[0]


def test_wrong_extension_uses_content(png_image, tmp_path):
    p = tmp_path / "actually_png.pdf"
    p.write_bytes(png_image.read_bytes())
    doc = parse_document(p)
    assert doc.file_type == "png" and doc.status == "ok"
    assert any("extension" in w for w in doc.warnings)


# ---------- determinism ----------

def test_engines_field_independent_of_batch_order(scanned_pdf, native_pdf):
    """Regression: a native PDF parsed after an OCR'd file must not list OCR engines."""
    native_first = parse_document(native_pdf).engines
    scanned = parse_document(scanned_pdf)  # loads the OCR engine in this process
    native_after = parse_document(native_pdf).engines
    assert native_after == native_first
    assert "paddleocr" not in native_after
    assert "paddleocr" in scanned.engines and scanned.pages[0].ocr_applied


def test_ocr_applied_flag(mixed_pdf, blank_pdf):
    assert [p.ocr_applied for p in parse_document(mixed_pdf).pages] == [False, True]
    blank = parse_document(blank_pdf)  # OCR ran but found nothing
    assert blank.pages[0].ocr_applied and "paddleocr" in blank.engines


def test_repeat_parse_is_identical(scanned_pdf):
    def stable(d):
        data = d.model_dump(mode="json")
        data.pop("processing_ms"), data.pop("created_at")
        for p in data["pages"]:
            p.pop("processing_ms")
        return data
    assert stable(parse_document(scanned_pdf)) == stable(parse_document(scanned_pdf))


# ---------- helpers / output ----------

def test_sort_reading_order_rows_then_columns():
    lines = [
        OcrLine("Total", 0.9, (10, 105, 80, 125)),
        OcrLine("2500", 0.9, (300, 103, 380, 127)),
        OcrLine("Invoice", 0.9, (10, 10, 120, 30)),
        OcrLine("Date", 0.9, (10, 50, 70, 70)),
    ]
    ordered = sort_reading_order(lines)
    assert [l.text for l in ordered] == ["Invoice", "Date", "Total", "2500"]
    assert lines_to_text(ordered) == "Invoice\nDate\nTotal  2500"


def test_garbled_ratio():
    assert _garbled_ratio("Normal invoice text 123") == 0
    assert _garbled_ratio("��� ab") > 0.5
    assert _garbled_ratio("(cid:12)(cid:15)(cid:3)") > 0.25


def test_json_output_roundtrip(native_pdf, tmp_path):
    doc = parse_document(native_pdf)
    out = save_parsed_document(doc, tmp_path)
    data = json.loads(Path(out).read_text(encoding="utf-8"))
    assert data["schema_version"] == "1.0"
    assert data["pages"][0]["page_number"] == 1
    assert data["pages"][0]["blocks"][0]["source"] == "native"
