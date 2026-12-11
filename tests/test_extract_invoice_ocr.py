"""M2 end to end with REAL PaddleOCR: fictional invoices drawn by
tests/scan_invoices.py, run through Layers 1, 2 and 3, compared with a fixed
answer key. Each case OCRs one or two pages (a few seconds each on CPU).
"""

from __future__ import annotations

import pytest

from app.extractor import extract_document
from app.gating import gate_document
from app.parser import parse_document
from tests.scan_invoices import ITEMS, KEY, SUMMARY, invoice_image, phone_photo, scanned_pdf, tilted


def run(path):
    doc = parse_document(path)
    assert all(p.method == "ocr" for p in doc.pages)
    g = gate_document(doc)
    return doc, extract_document(doc, g, force=g.routing_target != "extractor.invoice")


def values(r):
    return [{k: c.value for k, c in i.cells.items()} for i in r.line_items]


def assert_full_answer(r):
    assert r.line_items_status == "extracted", r.warnings
    assert values(r) == KEY
    assert all(i.status == "ok" and i.checks[0].passed for i in r.line_items), [i.note for i in r.line_items]
    v = {f.name: f.value for f in r.fields}
    assert (v["invoice_number"], v["cgst_amount"], v["sgst_amount"], v["grand_total"]) == \
        ("STT/26-27/0142", 2520.0, 2520.0, 33040.0)
    assert next(c for c in r.checks if c.code == "grand_total_reconciles").passed


@pytest.mark.parametrize("name, make", [
    ("straight.png", lambda: invoice_image()),
    ("tilt_plus2.png", lambda: tilted(invoice_image(), 2.0)),
    ("tilt_minus4.png", lambda: tilted(invoice_image(), -4.0)),
    ("photo.jpg", lambda: phone_photo(invoice_image())),
])
def test_scanned_and_photographed_invoices(tmp_path, name, make):
    path = tmp_path / name
    img = make()
    img.save(path, quality=70) if name.endswith(".jpg") else img.save(path)
    doc, r = run(path)
    assert_full_answer(r)
    item = r.line_items[0]
    assert item.method == "ocr_table" and item.source.source == "ocr" and item.source.bbox
    amount = item.cells["amount"]
    assert amount.source.matched_text in doc.pages[0].text and amount.source.ocr_confidence > 0.5


def test_scanned_pdf_two_pages_repeated_header(tmp_path):
    path = tmp_path / "two_pages.pdf"
    scanned_pdf(path, [invoice_image(items=ITEMS[:2], summary=[]),
                       invoice_image(items=ITEMS[2:], summary=SUMMARY, top=["Page 2 of 2"])])
    doc, r = run(path)
    assert_full_answer(r)
    assert [i.page_number for i in r.line_items] == [1, 1, 2]
    assert doc.pages[0].unit == "pt"                           # boxes converted back to PDF points
    x0, y0, x1, y1 = r.line_items[2].cells["amount"].source.bbox
    assert 0 < x0 < x1 <= 595 and 0 < y0 < y1 <= 842


def test_wrapped_description_and_empty_cell(tmp_path):
    items = [("1", ["Stainless Steel Storage Rack", "with 4 adjustable shelves"], "9403", "5", "2,400.00", "12,000.00"),
             ("2", ["Plastic Bin Large"], "", "20", "150.00", "3,000.00"),
             ("3", ["Office Chair Mesh Back"], "9401", "4", "3,250.00", "13,000.00")]
    path = tmp_path / "wrapped.png"
    invoice_image(items=items).save(path)
    _, r = run(path)
    assert r.line_items[0].cells["description"].value == "Stainless Steel Storage Rack with 4 adjustable shelves"
    hsn = r.line_items[1].cells["hsn_sac"]
    assert hsn.status == "missing" and hsn.value is None
    assert [i.cells["amount"].value for i in r.line_items] == [12000.0, 3000.0, 13000.0]
    assert all(i.status == "ok" for i in r.line_items)
