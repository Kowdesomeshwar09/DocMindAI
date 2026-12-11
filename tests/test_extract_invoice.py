"""Layer 3 invoice extraction tests.

All documents are synthetic: text built with ``make_doc`` (fast) or small
PDFs / images generated on the fly and run through the real Layers 1 and 2.
"""

from __future__ import annotations

import json

import pymupdf
import pytest

from app.extractor import ExtractionResult, extract_document
from app.extractor.__main__ import main as extractor_cli
from app.extractor.core.normalize import gstin_check_char
from app.extractor.invoice.extractor import InvoiceExtractor
from app.gating import gate_document
from app.parser import parse_document
from tests.conftest import text_image
from tests.test_gating import INVOICE, make_doc

US_INVOICE = """Bluefin Creative Studio LLC
2210 Harbor Lane, Suite 4, Portland, OR 97201
INVOICE
Invoice #: 2026-0412
Date: Nov 30, 2026
Due: Dec 30, 2026
BILL TO
Marlow & Finch Outdoor Co.
88 Pine St, Bend, OR 97701
Subtotal: $1,215.00
Sales Tax (0%): $0.00
Late fee (prior inv.): $69.50
Balance Due: $1,284.50
Please make checks payable to Bluefin Creative Studio LLC. Net 30."""


def gstin(first14: str) -> str:
    return first14 + gstin_check_char(first14)


def tally_pdf(path, grand="Rs. 17,700.00", words="INR Seventeen Thousand Seven Hundred Only", igst=False):
    """A one-page GST invoice laid out like a Tally print: label/value
    blocks, a ruled item table with tax and total rows, amount in words."""
    doc = pymupdf.open()
    page = doc.new_page()

    def t(x, y, s, size=10):
        page.insert_text((x, y), s, fontsize=size)

    t(250, 45, "Tax Invoice", 14)
    t(50, 80, f"Shree Test Traders Pvt Ltd\nPlot 7, Industrial Area, Nashik 422010\nGSTIN/UIN: {gstin('27AAPFU0939F1Z')}")
    t(330, 80, "Invoice No.\nSTT/26-27/0091")
    t(450, 80, "Dated\n05-Dec-2026")
    t(330, 130, "Buyer's Order No.\nPO-4410")
    t(450, 130, "Dated\n28-Nov-2026")
    t(450, 180, "Mode/Terms of Payment\n30 Days")
    t(50, 160, f"Buyer (Bill to)\nGreenleaf Clinics Ltd\n12 MG Road, Nashik\nGSTIN/UIN: {gstin('27AABCG1234H1Z')}")
    rows = [["Sl", "Description of Goods", "HSN/SAC", "Quantity", "Rate", "Amount"],
            ["1", "Steel Rack 4 Shelf", "9403", "5 Nos", "2,400.00", "12,000.00"],
            ["2", "Plastic Bin Large", "3923", "20 Nos", "150.00", "3,000.00"]]
    rows += [["", "Output IGST @ 18%", "", "", "", "2,700.00"]] if igst else \
        [["", "Output CGST @ 9%", "", "", "", "1,350.00"], ["", "Output SGST @ 9%", "", "", "", "1,350.00"]]
    rows += [["", "Total", "", "25 Nos", "", grand]]
    xs, y0, rh = [40, 65, 215, 275, 335, 405, 500], 250, 20
    for r in range(len(rows) + 1):
        page.draw_line((xs[0], y0 + r * rh), (xs[-1], y0 + r * rh))
    for x in xs:
        page.draw_line((x, y0), (x, y0 + len(rows) * rh))
    for r, row in enumerate(rows):
        for c, val in enumerate(row):
            if val:
                page.insert_text((xs[c] + 3, y0 + r * rh + 14), val, fontsize=9)
    t(50, y0 + len(rows) * rh + 30, f"Amount Chargeable (in words)\n{words}")
    t(350, y0 + len(rows) * rh + 90, "for Shree Test Traders Pvt Ltd\nAuthorised Signatory")
    doc.save(path)
    return path


def run(doc, **kw) -> ExtractionResult:
    return extract_document(doc, gate_document(doc), **kw)


def failed_checks(r: ExtractionResult) -> dict[str, object]:
    return {c.code: c for c in r.checks if c.passed is False}


def assert_evidence_is_real(r: ExtractionResult, doc):
    """Every value points at text that is really on the stated page."""
    text = {p.page_number: p.text for p in doc.pages}
    fields = list(r.fields) + [c for i in r.line_items for c in i.cells.values()]
    for f in fields:
        for src, raw in [(f.source, f.raw_value)] + [(a.source, a.raw_value) for a in f.alternatives]:
            if src is None:
                continue
            assert src.matched_text and src.matched_text in text[src.page_number], (f.name, src.matched_text)
            if raw is not None and f.provenance != "computed":
                for line in raw.split("\n"):
                    assert line in text[src.page_number], (f.name, raw)


# -------------------------------------------------------- digital PDF (Tally)
@pytest.fixture
def tally(tmp_path):
    return parse_document(tally_pdf(tmp_path / "tally.pdf"))


def test_tally_invoice_end_to_end(tally):
    r = run(tally)
    assert r.extractor == "invoice" and r.gating_route == "extractor.invoice" and not r.forced
    assert r.missing_fields == [] and failed_checks(r) == {}
    assert r.status in ("complete", "complete_with_warnings"), r.status_reason
    v = {f.name: f.value for f in r.fields}
    assert v["invoice_number"] == "STT/26-27/0091"
    assert v["invoice_date"] == "2026-12-05"          # the "Dated" next to the invoice number ...
    assert v["po_reference"] == "PO-4410"             # ... not the one next to the order number
    assert v["supplier_name"] == "Shree Test Traders Pvt Ltd"
    assert v["supplier_gstin"] == gstin("27AAPFU0939F1Z")
    assert v["customer_name"] == "Greenleaf Clinics Ltd"
    assert v["customer_address"] == "12 MG Road, Nashik"
    assert v["customer_gstin"] == gstin("27AABCG1234H1Z")
    assert (v["cgst_rate"], v["cgst_amount"], v["sgst_amount"]) == (9.0, 1350.0, 1350.0)
    assert v["grand_total"] == 17700.0 and v["amount_in_words"] == 17700.0 and v["currency"] == "INR"
    assert {c.code for c in r.checks if c.passed} >= {
        "cgst_equals_sgst", "cgst_rate_applied", "grand_total_reconciles", "words_match_total"}

    inv_no = r.field("invoice_number")
    assert inv_no.status == "found" and inv_no.bbox_precision == "exact"
    assert inv_no.source.matched_text == "Invoice No.\nSTT/26-27/0091"
    x0, y0, x1, y1 = inv_no.source.bbox
    assert 320 <= x0 < x1 <= 420 and y1 - y0 < 15     # the value's own line, not the label+value block

    assert r.line_items_status == "extracted" and len(r.line_items) == 2
    item = r.line_items[0]
    assert {k: c.value for k, c in item.cells.items()} == {
        "description": "Steel Rack 4 Shelf", "hsn_sac": "9403", "quantity": 5.0, "unit": "Nos",
        "unit_price": 2400.0, "amount": 12000.0}
    assert item.status == "ok" and item.checks[0].passed
    assert_evidence_is_real(r, tally)


def test_due_date_is_computed_not_invented(tally):
    """No due date is printed: it is computed from the terms and says so."""
    due = run(tally).field("due_date")
    assert due.value == "2027-01-04" and due.provenance == "computed" and due.method == "computed"
    assert "30 days" in due.note.lower()


def test_planted_total_mismatch_is_reported_not_fixed(tmp_path):
    doc = parse_document(tally_pdf(tmp_path / "bad.pdf", grand="Rs. 18,700.00",
                                   words="INR Eighteen Thousand Seven Hundred Only"))
    r = run(doc)
    check = failed_checks(r)["grand_total_reconciles"]
    assert check.expected == 17700.0 and check.actual == 18700.0 and check.difference == 1000.0
    gt = r.field("grand_total")
    assert gt.value == 18700.0 and gt.status == "uncertain"        # value kept, trust lowered
    assert any("fails check" in m for m in gt.validation.messages)
    assert r.status == "needs_review" and any("Grand total" in x for x in r.review_reasons)


def test_amount_in_words_mismatch(tmp_path):
    doc = parse_document(tally_pdf(tmp_path / "words.pdf", words="INR Seventeen Thousand Only"))
    r = run(doc)
    assert "words_match_total" in failed_checks(r)
    assert r.status == "needs_review"


def test_igst_within_one_state_is_flagged(tmp_path):
    doc = parse_document(tally_pdf(tmp_path / "igst.pdf", igst=True))
    r = run(doc)
    assert r.field("igst_amount").value == 2700.0 and r.field("igst_rate").value == 18.0
    assert "grand_total_reconciles" not in failed_checks(r)
    assert failed_checks(r)["gst_type_matches_states"].severity == "warning"
    assert r.status == "complete_with_warnings"


# ------------------------------------------------------------- text documents
def test_text_invoice_fields_and_honest_uncertainty():
    doc = make_doc([INVOICE])
    r = run(doc)
    v = {f.name: f.value for f in r.fields}
    assert v["invoice_number"] == "BOS/2026/118" and v["invoice_date"] == "2026-12-02"
    assert v["customer_name"] == "Lakeview Hospitals Ltd"
    assert (v["cgst_amount"], v["sgst_amount"], v["grand_total"]) == (774.0, 774.0, 10148.0)
    # No label, signature or "payable to" names the supplier: the letterhead
    # guess is kept but marked uncertain, and the document goes to review.
    sup = r.field("supplier_name")
    assert sup.value == "Bright Office Solutions Pvt Ltd" and sup.status == "uncertain" and sup.method == "letterhead"
    assert r.status == "needs_review" and r.uncertain_fields and "supplier_name" in r.review_reasons[0]
    # No item table -> the total cannot be reconciled; that is said, not hidden.
    assert r.line_items_status == "not_found"
    assert next(c for c in r.checks if c.code == "grand_total_reconciles").passed is None
    assert_evidence_is_real(r, doc)


def test_us_invoice_text():
    doc = make_doc([US_INVOICE])
    r = run(doc)
    v = {f.name: f.value for f in r.fields}
    assert v["invoice_number"] == "2026-0412" and v["invoice_date"] == "2026-11-30" and v["due_date"] == "2026-12-30"
    assert v["supplier_name"] == "Bluefin Creative Studio LLC" and r.field("supplier_name").status == "found"
    assert v["customer_name"] == "Marlow & Finch Outdoor Co."
    assert (v["subtotal"], v["other_tax"], v["other_charges"], v["grand_total"]) == (1215.0, 0.0, 69.5, 1284.5)
    assert v["currency"] == "USD"
    assert next(c for c in r.checks if c.code == "grand_total_reconciles").passed is True
    assert r.status in ("complete", "complete_with_warnings") and r.missing_fields == []
    assert_evidence_is_real(r, doc)


def test_missing_optional_fields_do_not_block():
    r = run(make_doc([US_INVOICE]))
    for name in ("po_reference", "supplier_gstin", "amount_in_words", "round_off"):
        f = r.field(name)
        assert f.status == "missing" and f.value is None and f.source is None and not f.required
    assert r.status != "needs_review"


def test_missing_required_field():
    doc = make_doc([US_INVOICE.replace("Balance Due: $1,284.50\n", "")])
    r = run(doc, force=True)
    assert "grand_total" in r.missing_fields and r.field("grand_total").value is None
    assert r.status == "needs_review"


def test_two_different_invoice_numbers_are_a_conflict():
    doc = make_doc([INVOICE.replace("Bill To:", "Invoice No: BOS/2026/119\nBill To:")])
    r = run(doc, force=True)
    f = r.field("invoice_number")
    assert f.status == "conflict" and f.value is None
    assert {a.value for a in f.alternatives} >= {"BOS/2026/118", "BOS/2026/119"}
    assert "invoice_number" in r.uncertain_fields and r.status == "needs_review"


def test_igst_with_cgst_is_an_error():
    doc = make_doc([INVOICE.replace("SGST 9%: 774.00", "SGST 9%: 774.00\nIGST 18%: 1,548.00")])
    r = run(doc, force=True)
    assert failed_checks(r)["igst_and_cgst_both"].severity == "error"
    assert r.status == "needs_review"


# ------------------------------------------------------------------ routing
def test_skipped_when_not_routed_and_forced_extraction_is_marked():
    doc = make_doc([US_INVOICE])
    g = gate_document(doc).model_copy(update={"routing_target": "manual_review", "suggested_extractor": "extractor.invoice",
                                               "review_reasons": ["low quality"]})
    r = extract_document(doc, g)
    assert r.status == "skipped" and r.fields == [] and "manual_review" in r.status_reason
    r = extract_document(doc, g, force=True)
    assert r.forced and r.extractor == "invoice" and r.status == "needs_review"
    assert any(w.code == "forced_extraction" for w in r.warnings)


def test_rejected_is_never_extracted():
    doc = make_doc([US_INVOICE])
    g = gate_document(doc).model_copy(update={"routing_target": "rejected", "validation_status": "rejected"})
    r = extract_document(doc, g, force=True)
    assert r.status == "skipped" and not r.forced and r.fields == []


def test_no_extractor_yet():
    doc = make_doc([US_INVOICE])
    g = gate_document(doc).model_copy(update={"routing_target": "extractor.contract"})
    assert extract_document(doc, g).status == "skipped"


def test_gating_result_of_another_document_fails():
    doc = make_doc([US_INVOICE])
    g = gate_document(doc).model_copy(update={"document_id": "cd" * 32})
    r = extract_document(doc, g)
    assert r.status == "failed" and "document_id" in r.status_reason


def test_never_raises(monkeypatch):
    def boom(self, ctx):
        raise RuntimeError("synthetic failure")
    monkeypatch.setattr(InvoiceExtractor, "extract", boom)
    r = run(make_doc([US_INVOICE]))
    assert r.status == "failed" and "synthetic failure" in r.status_reason


def test_deterministic(tally):
    def dump():
        d = run(tally).model_dump(mode="json")
        d.pop("created_at"), d.pop("processing_ms")
        return json.dumps(d, sort_keys=True)
    assert dump() == dump()


# ------------------------------------------------------------- OCR / CLI
def test_ocr_image_invoice(tmp_path):
    path = tmp_path / "bill.png"
    text_image(["Supplier: Bright Office Solutions Pvt Ltd", "Invoice No: INV-2041", "Invoice Date: 15-11-2026",
                "Bill To: Lakeview Hospitals Ltd", "Grand Total: Rs. 2,500.00"], size=(1500, 560),
               font_size=44).save(path)
    doc = parse_document(path)
    r = run(doc, force=True)
    assert r.field("invoice_number").value == "INV-2041"
    assert r.field("invoice_date").value == "2026-11-15"
    assert r.field("grand_total").value == 2500.0
    f = r.field("invoice_number")
    assert f.source.source == "ocr" and f.bbox_precision == "line"
    assert any("OCR confidence" in x for x in f.confidence_factors)
    # no item table in this image: said so, nothing invented (M2 rebuilds tables only when a header exists)
    assert r.line_items_status == "not_found" and r.line_items == []
    assert_evidence_is_real(r, doc)


def test_cli_on_parsed_json(tmp_path, tally, capsys):
    src = tmp_path / "tally.parsed.json"
    src.write_text(tally.model_dump_json(), encoding="utf-8")
    out_dir = tmp_path / "out"
    code = extractor_cli([str(src), "--out-dir", str(out_dir), "--fields"])
    out = json.loads((out_dir / "tally.extraction.json").read_text(encoding="utf-8"))
    assert out["extractor"] == "invoice" and out["schema_version"] == "1.1"
    assert code == 0
    assert "STT/26-27/0091" in capsys.readouterr().out
