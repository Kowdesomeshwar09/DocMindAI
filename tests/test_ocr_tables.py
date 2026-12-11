"""M2: invoice line items on scanned / photographed pages, rebuilt from OCR
line boxes (app/extractor/core/ocr_tables.py).

Fast tests: OCR lines are placed by hand (exact text, boxes, confidences),
rotated for tilted pages, and turned into a page with Layer 1's own
reading-order and text-joining code, so the page text is exactly what a
real OCR page would carry. Every expected value is a fixed answer key.
Real PaddleOCR runs are in tests/test_extract_invoice_ocr.py.
"""

from __future__ import annotations

import math

import pytest

from app.extractor import ExtractionConfig, extract_document
from app.extractor.core.ocr_tables import reconstruct
from app.extractor.core.page_index import PageIndex
from app.extractor.invoice import fields as L
from app.gating import gate_document
from app.parser.ocr_engine import OcrLine, lines_to_text, sort_reading_order
from app.parser.schemas import PageResult, ParsedDocument, TextBlock
from tests.ocr_samples import SAMPLES

CFG = ExtractionConfig()
CW, LH = 11.0, 22.0          # character width and line height (px)
W, HGT = 1200, 1600


def is_summary(text: str) -> bool:
    return L.summary_field(text) is not None


# ----------------------------------------------------------- page builder
def cell(x, y, text, right=False, conf=0.97):
    """A text line at (x, y); right=True: x is the RIGHT edge (right-aligned numbers)."""
    return (x, y, text, right, conf)


def ocr_page(cells, number=1, tilt_deg=0.0) -> PageResult:
    """Rotate each line around the page centre (a tilted scan or photo) and
    give it the axis-aligned box OCR would report (taller when tilted)."""
    t = math.radians(tilt_deg)
    cos, sin = math.cos(t), math.sin(t)
    lines = []
    for x, y, text, right, conf in cells:
        w = CW * len(text)
        x0 = x - w if right else x
        dx, dy = x0 + w / 2 - W / 2, y + LH / 2 - HGT / 2
        rx, ry = W / 2 + dx * cos - dy * sin, HGT / 2 + dx * sin + dy * cos
        bw, bh = w * cos + LH * abs(sin), w * abs(sin) + LH * cos
        lines.append(OcrLine(text, conf, (round(rx - bw / 2, 1), round(ry - bh / 2, 1),
                                          round(rx + bw / 2, 1), round(ry + bh / 2, 1))))
    lines = sort_reading_order(lines)
    blocks = [TextBlock(reading_order=k, text=l.text, bbox=l.bbox, source="ocr", confidence=l.confidence)
              for k, l in enumerate(lines)]
    text = lines_to_text(lines)
    return PageResult(page_number=number, width=W, height=HGT, unit="px", method="ocr", text=text,
                      char_count=len(text), blocks=blocks, ocr_applied=True,
                      ocr_mean_confidence=round(sum(l.confidence for l in lines) / len(lines), 4))


def doc(*pages: PageResult) -> ParsedDocument:
    return ParsedDocument(file_name="scan.png", file_path="C:/fake/scan.png", sha256="cd" * 32, file_type="png",
                          page_count=len(pages), pages_parsed=len(pages), pages=list(pages))


def run(d: ParsedDocument):
    """Extract as an invoice (routing forced so these tests don't depend on Layer 2's rules)."""
    g = gate_document(d).model_copy(update={"routing_target": "extractor.invoice"})
    return extract_document(d, g)


TOP = [(80, 60, "TAX INVOICE"), (80, 100, "Shree Test Traders Pvt Ltd"), (80, 140, "Invoice No: STT/26-27/0142"),
       (80, 180, "Invoice Date: 05-12-2026"), (80, 220, "Bill To: Greenleaf Clinics Ltd")]
HEADER = [(60, "Sl"), (110, "Description"), (520, "HSN"), (640, "Qty"), (760, "Rate"), (920, "Amount")]
RIGHT = {"qty": 700, "rate": 860, "amount": 1040}   # right edges of the number columns
ITEMS = [("Steel Rack 4 Shelf", "9403", "5", "2,400.00", "12,000.00"),
         ("Plastic Bin Large", "3923", "20", "150.00", "3,000.00"),
         ("Office Chair Mesh Back", "9401", "4", "3,250.00", "13,000.00")]
SUMMARY = [("CGST @ 9%", "2,520.00"), ("SGST @ 9%", "2,520.00"), ("Total", "Rs. 33,040.00")]
KEY = [{"description": "Steel Rack 4 Shelf", "hsn_sac": "9403", "quantity": 5.0, "unit_price": 2400.0, "amount": 12000.0},
       {"description": "Plastic Bin Large", "hsn_sac": "3923", "quantity": 20.0, "unit_price": 150.0, "amount": 3000.0},
       {"description": "Office Chair Mesh Back", "hsn_sac": "9401", "quantity": 4.0, "unit_price": 3250.0,
        "amount": 13000.0}]


def invoice(items=ITEMS, summary=SUMMARY, header=True, top=True, footer=True, y0=300, pitch=40, low=None,
            wrap_gap=26.0, centred=False):
    """Cells of a simple invoice. An item's description may be a list (wrapped
    lines). centred=True puts the numbers half-way down a wrapped description."""
    low = low or {}
    cells = [cell(x, y, t) for x, y, t in TOP] if top else []
    y = y0
    if header:
        cells += [cell(x, y, t) for x, t in HEADER]
        y += pitch
    for i, (desc, hsn, qty, rate, amount) in enumerate(items, 1):
        lines = desc if isinstance(desc, list) else [desc]
        ny = y + (len(lines) - 1) * wrap_gap / 2 if centred else y
        cells.append(cell(60, ny, str(i)))
        cells += [cell(110, y + k * wrap_gap, d, conf=low.get(d, 0.97)) for k, d in enumerate(lines)]
        for x, v, right in ((520, hsn, False), (RIGHT["qty"], qty, True), (RIGHT["rate"], rate, True),
                            (RIGHT["amount"], amount, True)):
            if v:
                cells.append(cell(x, ny, v, right, conf=low.get(v, 0.97)))
        y += pitch + (len(lines) - 1) * wrap_gap
    for label, amount in summary:
        cells += [cell(110, y, label), cell(RIGHT["amount"], y, amount, True)]
        y += pitch
    if footer:
        cells.append(cell(80, y + 40, "Thank you for your business. Goods once sold will not be taken back."))
    cells.append(cell(700, y + 100, "for Shree Test Traders Pvt Ltd"))
    return cells


def values(r) -> list[dict]:
    return [{k: c.value for k, c in i.cells.items()} for i in r.line_items]


def assert_evidence_is_real(r, d: ParsedDocument):
    text = {p.page_number: p.text for p in d.pages}
    for item in r.line_items:
        assert item.method == "ocr_table" and item.source and item.row_text
        x0, y0, x1, y1 = item.source.bbox
        for f in item.cells.values():
            if f.status == "missing":
                assert f.value is None and f.source is None and f.note
                continue
            ev = f.source
            assert ev.page_number == item.page_number and ev.matched_text in text[ev.page_number]
            assert ev.source == "ocr" and ev.ocr_confidence is not None and f.method == "ocr_table"
            for line in f.raw_value.split("\n"):
                assert line in text[ev.page_number], (f.name, f.raw_value)
            b = ev.bbox
            assert 0 <= b[0] < b[2] <= W + 1 and 0 <= b[1] < b[3] <= HGT + 1
            assert x0 - 0.5 <= b[0] and b[2] <= x1 + 0.5 and y0 - 0.5 <= b[1] and b[3] <= y1 + 0.5   # inside the row box
            assert any("OCR confidence" in x for x in f.confidence_factors)


# ------------------------------------------------------------- the basics
def test_simple_scanned_table():
    d = doc(ocr_page(invoice()))
    r = run(d)
    assert r.line_items_status == "extracted"
    assert values(r) == KEY
    assert all(i.status == "ok" and i.checks[0].passed for i in r.line_items), [i.note for i in r.line_items]
    v = {f.name: f.value for f in r.fields}
    assert (v["cgst_amount"], v["sgst_amount"], v["grand_total"]) == (2520.0, 2520.0, 33040.0)
    passed = {c.code for c in r.checks if c.passed}
    assert {"cgst_rate_applied", "grand_total_reconciles"} <= passed      # 28,000 + 2 x 2,520 = 33,040
    assert_evidence_is_real(r, d)


def test_cell_confidence_is_explained():
    r = run(doc(ocr_page(invoice())))
    qty = r.line_items[0].cells["quantity"]
    assert qty.confidence_factors[:2] == ["table cell rebuilt from OCR boxes: 0.90", "x OCR confidence 0.97"]
    assert "confirmed by row check" in qty.confidence_factors[-1]
    assert qty.confidence == pytest.approx(0.9 * 0.97 + 0.10)
    assert qty.bbox_precision == "line" and qty.status == "found"


@pytest.mark.parametrize("deg", [-5.0, -2.0, 2.0, 5.0])
def test_tilted_scans_give_the_same_answer(deg):
    page = ocr_page(invoice(), tilt_deg=deg)
    table = reconstruct(PageIndex(page), CFG, is_summary)
    assert math.degrees(math.atan(table.slope)) == pytest.approx(deg, abs=0.2)
    assert table.reliable
    r = run(doc(page))
    assert values(r) == KEY and all(i.status == "ok" for i in r.line_items)
    assert r.field("grand_total").value == 33040.0


def test_tilt_makes_layer1_mix_rows_but_the_table_is_still_right():
    page = ocr_page(invoice(), tilt_deg=5.0)
    # Layer 1 groups lines without tilt correction: the header row is broken up
    assert not any("Description" in l and "Amount" in l for l in page.text.splitlines())
    assert values(run(doc(page))) == KEY


def test_strong_tilt_is_marked_unreliable_not_trusted():
    r = run(doc(ocr_page(invoice(), tilt_deg=11.0)))
    assert r.line_items_status == "uncertain"
    assert all(i.status == "uncertain" and "unreliable" in i.note for i in r.line_items)
    assert any(w.code == "line_items_uncertain" for w in r.warnings)
    assert r.status != "complete"


def test_no_header_means_no_table():
    cells = [c for c in invoice() if c[2] not in dict(HEADER).values()]
    r = run(doc(ocr_page(cells)))
    assert r.line_items == [] and r.line_items_status == "not_found"


# ------------------------------------------------------- wrapped and missing
def test_wrapped_descriptions_numbers_on_first_line():
    items = [(["Stainless Steel Storage Rack", "with 4 adjustable shelves"], "9403", "5", "2,400.00", "12,000.00"),
             (["Plastic Bin Large"], "3923", "20", "150.00", "3,000.00"),
             (["Office Chair Mesh Back", "with lumbar support", "and armrests"], "9401", "4", "3,250.00", "13,000.00")]
    r = run(doc(ocr_page(invoice(items))))
    descs = [i.cells["description"] for i in r.line_items]
    assert [f.value for f in descs] == ["Stainless Steel Storage Rack with 4 adjustable shelves", "Plastic Bin Large",
                                        "Office Chair Mesh Back with lumbar support and armrests"]
    assert descs[0].raw_value == "Stainless Steel Storage Rack\nwith 4 adjustable shelves"
    assert descs[0].bbox_precision == "block" and descs[0].provenance == "normalized"
    assert [i.cells["amount"].value for i in r.line_items] == [12000.0, 3000.0, 13000.0]
    assert all(i.status == "ok" for i in r.line_items)


def test_wrapped_descriptions_numbers_centred():
    items = [(["Stainless Steel Storage Rack", "with 4 adjustable shelves"], "9403", "5", "2,400.00", "12,000.00"),
             (["Office Chair Mesh Back", "with lumbar support"], "9401", "4", "3,250.00", "13,000.00")]
    r = run(doc(ocr_page(invoice(items, summary=[("Total", "25,000.00")], pitch=46), )))
    r2 = run(doc(ocr_page(invoice(items, summary=[("Total", "25,000.00")], pitch=46, centred=True))))
    for res in (r, r2):
        assert [i.cells["description"].value for i in res.line_items] == [
            "Stainless Steel Storage Rack with 4 adjustable shelves", "Office Chair Mesh Back with lumbar support"]


def test_missing_cells_are_not_filled_in():
    items = [ITEMS[0], ("Plastic Bin Large", "", "20", "150.00", "3,000.00"), ("Office Chair Mesh Back", "9401", "", "3,250.00", "13,000.00")]
    r = run(doc(ocr_page(invoice(items))))
    one, two, three = r.line_items
    assert one.status == "ok"
    hsn = two.cells["hsn_sac"]
    assert hsn.status == "missing" and hsn.value is None and "empty" in hsn.note
    assert two.status == "ok"                                  # HSN is optional; the row still adds up
    qty = three.cells["quantity"]
    assert qty.status == "missing" and qty.value is None       # NOT 13,000 / 3,250 = 4
    assert three.status == "uncertain" and "'Qty' is empty" in three.note
    assert three.checks[0].passed is None and "quantity" in three.checks[0].message
    assert r.status in ("complete_with_warnings", "needs_review")


def test_low_confidence_cell_needs_review():
    r = run(doc(ocr_page(invoice(low={"20": 0.55}))))
    qty = r.line_items[1].cells["quantity"]
    assert qty.value == 20.0 and qty.status == "uncertain"     # 0.90 x 0.55 + 0.10 = 0.60
    assert qty.confidence == pytest.approx(0.9 * 0.55 + 0.10)
    assert r.line_items[1].status == "uncertain" and r.line_items[0].status == "ok"


def test_planted_row_error_is_reported_not_corrected():
    items = [("Steel Rack 4 Shelf", "9403", "5", "2,400.00", "12,500.00")] + ITEMS[1:]
    r = run(doc(ocr_page(invoice(items, summary=[]))))
    row = r.line_items[0]
    check = row.checks[0]
    assert check.passed is False and check.expected == 12000.0 and check.actual == 12500.0 and check.difference == 500.0
    assert row.cells["amount"].value == 12500.0 and row.status == "uncertain"


# --------------------------------------------- totals that look like items
def test_rows_that_resemble_totals():
    items = [("Total Station Survey Kit", "9015", "1", "85,000.00", "85,000.00"),
             ("Discount Coupon Book", "4911", "50", "20.00", "1,000.00")]
    r = run(doc(ocr_page(invoice(items, summary=[("Sub Total", "86,000.00"), ("Total", "86,000.00")]))))
    assert [i.cells["description"].value for i in r.line_items] == ["Total Station Survey Kit", "Discount Coupon Book"]
    assert r.field("subtotal").value == 86000.0 and r.field("grand_total").value == 86000.0
    assert r.field("discount").status == "missing"
    assert next(c for c in r.checks if c.code == "lines_sum_vs_subtotal").passed


def test_footer_and_gap_end_the_table():
    cells = invoice(summary=[], footer=True)
    cells += [cell(110, 900, "Bank: Test Bank, A/c No"), cell(RIGHT["qty"], 900, "123456", True)]   # far below
    r = run(doc(ocr_page(cells)))
    assert values(r) == KEY


# --------------------------------------------------------------- layouts
def test_other_columns_discount_and_tax_rate():
    head = [(60, "Item"), (330, "Qty"), (410, "Unit"), (490, "Rate"), (600, "Disc %"), (700, "Taxable Value"),
            (880, "GST %"), (980, "Amount")]
    rows = [("Copier Paper A4", "10", "Box", "300.00", "10", "2,700.00", "12", "3,024.00"),
            ("Toner Cartridge", "2", "Nos", "2,150.00", "0", "4,300.00", "18", "5,074.00")]
    rights = [None, 360, None, 570, 650, 850, 920, 1080]
    cells = [cell(x, y, t) for x, y, t in TOP] + [cell(x, 300, t) for x, t in head]
    for k, row in enumerate(rows):
        y = 340 + 40 * k
        for (x, _), right, v in zip(head, rights, row):
            cells.append(cell(right or x, y, v, right is not None))
    cells += [cell(60, 440, "Total"), cell(1080, 440, "8,098.00", True)]
    r = run(doc(ocr_page(cells)))
    assert values(r) == [
        {"description": "Copier Paper A4", "quantity": 10.0, "unit": "Box", "unit_price": 300.0, "discount_rate": 10.0,
         "taxable_value": 2700.0, "tax_rate": 12.0, "amount": 3024.0},
        {"description": "Toner Cartridge", "quantity": 2.0, "unit": "Nos", "unit_price": 2150.0, "discount_rate": 0.0,
         "taxable_value": 4300.0, "tax_rate": 18.0, "amount": 5074.0}]
    first = {c.code: c for c in r.line_items[0].checks}
    assert first["row_taxable"].passed and first["row_taxable"].description == \
        "quantity x unit price - 10% discount = taxable value"
    assert first["row_amount"].passed and "x (1 + 12% tax)" in first["row_amount"].description
    assert all(i.status == "ok" for i in r.line_items)
    assert next(c for c in r.checks if c.code == "grand_total_reconciles").passed is not False


def test_grouped_gst_header_two_lines():
    top = [(110, "Description"), (390, "HSN"), (470, "Qty"), (540, "Rate"), (640, "Taxable"), (790, "CGST"),
           (930, "SGST"), (1060, "Total")]
    sub = [(640, "Value"), (740, "Rate"), (820, "Amt"), (880, "Rate"), (960, "Amt")]
    cells = [cell(x, y, t) for x, y, t in TOP] + [cell(x, 300, t) for x, t in top] + [cell(x, 326, t) for x, t in sub]
    row = [(110, "LED Panel Light 36W", False), (390, "9405", False), (520, "40", True), (620, "1,150.00", True),
           (730, "46,000.00", True), (780, "9", True), (870, "4,140.00", True), (920, "9", True),
           (1010, "4,140.00", True), (1150, "54,280.00", True)]
    cells += [cell(x, 370, t, right) for x, t, right in row]
    cells += [cell(110, 410, "Total"), cell(1150, 410, "54,280.00", True)]
    r = run(doc(ocr_page(cells)))
    assert values(r) == [{"description": "LED Panel Light 36W", "hsn_sac": "9405", "quantity": 40.0,
                          "unit_price": 1150.0, "taxable_value": 46000.0, "cgst_rate": 9.0, "cgst_amount": 4140.0,
                          "sgst_rate": 9.0, "sgst_amount": 4140.0, "amount": 54280.0}]
    codes = {c.code: c.passed for c in r.line_items[0].checks}
    assert codes == {"row_taxable": True, "row_cgst": True, "row_sgst": True, "row_amount": True}
    assert "taxes" in next(c for c in r.line_items[0].checks if c.code == "row_amount").description


def test_merged_ocr_line_is_split_with_estimated_box():
    cells = [c for c in invoice() if c[2] not in ("5", "2,400.00")]
    cells.append(cell(RIGHT["rate"], 340, "5      2,400.00", True))      # OCR joined Qty and Rate of row 1
    r = run(doc(ocr_page(cells)))
    row = r.line_items[0]
    q, p = row.cells["quantity"], row.cells["unit_price"]
    assert (q.value, p.value) == (5.0, 2400.0)
    assert q.bbox_precision == p.bbox_precision == "estimated" and q.source.bbox[2] <= p.source.bbox[0] + 1
    assert "split from a merged OCR line" in " ".join(q.confidence_factors)
    assert row.status == "ok" and values(r)[1:] == KEY[1:]


def test_merged_ocr_line_that_cannot_be_split_is_flagged():
    cells = [c for c in invoice() if c[2] not in ("5", "2,400.00")]
    cells.append(cell(RIGHT["rate"], 340, "5     x 2,400.00", True))   # "5" under Qty, "x 2,400.00" under Rate
    row = run(doc(ocr_page(cells))).line_items[0]
    assert row.status == "uncertain" and "one line across columns Qty, Rate" in row.note
    assert row.cells["quantity"].value is None and row.cells["unit_price"].value is None   # nothing guessed


# ------------------------------------------------------------- multi-page
def _page2(header: bool):
    items = [("Office Chair Mesh Back", "9401", "4", "3,250.00", "13,000.00")]
    cells = [cell(80, 60, "Page 2 of 2")] + invoice(items, header=header, top=False, y0=120)[:]
    return ocr_page(cells, number=2)


def test_table_over_two_pages_with_repeated_header():
    p1 = ocr_page(invoice(ITEMS[:2], summary=[], footer=False))
    r = run(doc(p1, _page2(header=True)))
    assert values(r) == KEY and [i.page_number for i in r.line_items] == [1, 1, 2]
    assert r.field("grand_total").value == 33040.0
    assert all(i.note is None for i in r.line_items)


def test_continuation_page_without_header_uses_page_1_columns():
    p1 = ocr_page(invoice(ITEMS[:2], summary=[], footer=False))
    r = run(doc(p1, _page2(header=False)))
    assert values(r) == KEY and [i.page_number for i in r.line_items] == [1, 1, 2]
    last = r.line_items[2]
    assert "no header row; columns taken from page 1" in last.note
    assert "continuation page without header" in " ".join(last.cells["amount"].confidence_factors)
    assert last.cells["amount"].confidence < r.line_items[0].cells["amount"].confidence


def test_no_continuation_after_the_totals():
    p1 = ocr_page(invoice(ITEMS[:2], summary=[("Total", "15,000.00")]))
    p2 = ocr_page([cell(110, 120, "Terms and conditions"), cell(700, 160, "42", True)], number=2)
    assert len(run(doc(p1, p2)).line_items) == 2


# ----------------------------------------------- real PaddleOCR geometry
def _sample(name: str) -> ParsedDocument:
    s = SAMPLES[name]
    lines = [OcrLine(t, c, b) for t, b, c in s["blocks"]]
    blocks = [TextBlock(reading_order=k, text=l.text, bbox=l.bbox, source="ocr", confidence=l.confidence)
              for k, l in enumerate(lines)]
    text = lines_to_text(lines)
    page = PageResult(page_number=1, width=s["width"], height=s["height"], unit=s["unit"], method="ocr", text=text,
                      char_count=len(text), blocks=blocks, ocr_applied=True, ocr_mean_confidence=0.97)
    return ParsedDocument(file_name=f"{name}.pdf", file_path=f"C:/fake/{name}", sha256="ef" * 32, file_type="pdf",
                          page_count=1, pages_parsed=1, pages=[page])


def test_real_phone_photo_tilted_3_5_degrees():
    d = _sample("04_invoice_phone_photo")
    # Layer 1's text mixes the header with row 1 on this photo
    assert "Description  12  $85.00  $1,020.00" in d.pages[0].text
    r = run(d)
    assert values(r) == [
        {"description": "Brand identity refresh - concept round", "quantity": 12.0, "unit_price": 85.0, "amount": 1020.0},
        {"description": "Product photography retouching", "quantity": 3.0, "unit_price": 65.0, "amount": 195.0}]
    assert all(i.status == "ok" for i in r.line_items)
    assert next(c for c in r.checks if c.code == "lines_sum_vs_subtotal").passed       # 1,215.00


def test_real_pharmacy_scan_missing_quantities_stay_missing():
    r = run(_sample("03_medical_bill_scan"))
    assert [(i.cells["description"].value, i.cells["quantity"].value, i.cells["amount"].value, i.status)
            for i in r.line_items] == [
        ("Paracetamol 650mg Tab (15)", 2.0, 65.0, "ok"),
        ("Cough Syrup 100ml", None, 118.0, "uncertain"),       # OCR found no quantity: not guessed as 1
        ("Vitamin C Chewable (30)", None, 210.0, "uncertain")]
    assert r.line_items[0].cells["batch"].value == "PC2291"
    assert next(c for c in r.checks if c.code == "lines_sum_vs_subtotal").passed       # 393.00


def test_deterministic():
    d = doc(ocr_page(invoice(), tilt_deg=3.0))
    a, b = (run(d).model_dump(mode="json") for _ in range(2))
    for x in (a, b):
        x.pop("created_at"), x.pop("processing_ms")
    assert a == b
