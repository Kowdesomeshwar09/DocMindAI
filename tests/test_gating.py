"""Layer 2 (gating & validation) tests.

Most tests build ParsedDocument objects directly from text (fast, no OCR).
A few end-to-end tests run the real Layer 1 parser first.
All document text is synthetic.
"""

from __future__ import annotations

import json

import pymupdf
import pytest

from app.gating import GatingConfig, GatingResult, gate_document
from app.gating.__main__ import main as gating_cli
from app.parser import parse_document
from app.parser.schemas import PageResult, ParsedDocument, TableData, TextBlock
from tests.conftest import text_image

# --------------------------------------------------------------- documents
INVOICE = """TAX INVOICE
Bright Office Solutions Pvt Ltd
GSTIN: 27AABCB1234C1Z9
Invoice No: BOS/2026/118
Invoice Date: 02-12-2026
Bill To: Lakeview Hospitals Ltd
Description  Qty  Rate  Amount
Printer Toner Cartridge  4  2,150.00  8,600.00
CGST 9%: 774.00
SGST 9%: 774.00
Grand Total: INR 10,148.00
Payment terms: 30 days"""

PURCHASE_ORDER = """PURCHASE ORDER
Lakeview Hospitals Ltd
PO Number: PO-55120
PO Date: 01-12-2026
Vendor: Bright Office Solutions Pvt Ltd
Ship To: Central Stores, Lakeview Hospitals, Pune
Delivery Date: 15-12-2026
Item  Description  Qty  Unit Price  Amount
1  Printer Toner Cartridge  4  2,150.00  8,600.00
Total: 8,600.00
Approved By: Purchase Manager"""

CONTRACT = """SERVICE AGREEMENT
This Service Agreement is entered into on 1st day of January, 2027 by and between Bright Office Solutions Pvt Ltd (hereinafter referred to as the "Service Provider") and Lakeview Hospitals Ltd (hereinafter referred to as the "Client").
WHEREAS the Client wishes to engage the Service Provider for printer maintenance services;
NOW, THEREFORE, the parties agree as follows:
1. Term. This Agreement shall remain in force for a period of 2 years from the Effective Date.
2. Payment. The Client shall pay the fees within 30 days of receiving a bill.
3. Confidentiality. Each party shall keep confidential all information received.
4. Termination. Either party may terminate this Agreement with 60 days written notice.
5. Governing Law. This Agreement shall be governed by the laws of India and courts at Pune shall have jurisdiction.
IN WITNESS WHEREOF the parties have signed this Agreement.
Authorised Signatory"""

RESUME = """Priya Sharma
Pune, Maharashtra | priya.sharma@example.com | +91 98765 43210
linkedin.com/in/priya-sharma
Professional Summary
Software engineer with 4 years of experience in Python and data pipelines.
Work Experience
Data Engineer, Acme Analytics  2022 - Present
Developed ETL pipelines in Python and SQL for reporting teams.
Education
B.Tech in Computer Science, Pune University  2016 - 2020
Skills
Python, SQL, Airflow, Docker"""

TECHNICAL = """Installation Guide
DocScan Server v2.3.1
1. Introduction
This guide describes the installation and configuration of the DocScan server software.
2. System Requirements
CPU: 4 cores, 8 GB RAM, 20 GB disk. Supported on Linux and Windows.
3. Installation
Run the installer and set the database connection parameters in config.json.
4. Configuration
The REST API endpoint listens on port 8443 using HTTPS with TLS encryption.
5. Troubleshooting
Check the server logs if authentication fails or latency exceeds 200 ms."""

PERSONAL_LETTER = """Dear Ramesh,
Thank you for visiting us last weekend. The children enjoyed the garden and the mango trees very much.
We hope to see you again during the holidays, and please bring the photographs.
Warm regards,
Anita"""

INVOICE_AND_PO = """INVOICE
PURCHASE ORDER
Invoice No: 4471
PO Number: 9921
Invoice Date: 01-12-2026
PO Date: 01-12-2026
Bill To: Acme Traders Ltd
Vendor: Zen Supplies Ltd
Ship To: Warehouse 3
Amount Due: 1,200.00"""


def make_doc(pages: list[str], method: str = "native", confidence: float | None = None,
             methods: list[str] | None = None, status: str = "ok", name: str = "doc.pdf",
             tables: dict[int, list[list[list[str | None]]]] | None = None) -> ParsedDocument:
    """Build a Layer 1 ParsedDocument from text (one block per line).
    tables: {page_index: [table_rows, ...]} attached as Layer 1 TableData."""
    page_results = []
    for i, text in enumerate(pages):
        m = methods[i] if methods else method
        src = "ocr" if m == "ocr" else "native"
        conf = confidence if src == "ocr" else None
        lines = [l for l in text.splitlines() if l.strip()]
        blocks = [TextBlock(reading_order=k, text=l, bbox=(50, 20 + 20 * k, 500, 36 + 20 * k),
                            source=src, confidence=conf) for k, l in enumerate(lines)]
        usable = m in ("native", "ocr")
        page_results.append(PageResult(
            page_number=i + 1, width=595, height=842, unit="pt", method=m,
            text=text if usable else "", char_count=len(text) if usable else 0,
            blocks=blocks if usable else [], ocr_applied=src == "ocr",
            ocr_mean_confidence=conf if usable else None,
            error="boom" if m == "error" else None,
            tables=[TableData(table_index=k, bbox=(36, 300, 559, 400), n_rows=len(rows),
                              n_cols=max(len(r) for r in rows), rows=rows)
                    for k, rows in enumerate((tables or {}).get(i, []))]))
    return ParsedDocument(file_name=name, file_path=f"C:/fake/{name}", sha256="ab" * 32,
                          file_type="pdf", status=status, page_count=len(pages),
                          pages_parsed=len(pages), pages=page_results)


def all_evidence(r: GatingResult):
    yield from r.classification_evidence
    for c in r.candidate_types:
        yield from c.evidence
    for f in r.field_checks:
        yield from f.evidence


def assert_evidence_is_real(r: GatingResult, doc: ParsedDocument):
    text_by_page = {p.page_number: p.text for p in doc.pages}
    for ev in all_evidence(r):
        assert ev.matched_text, ev
        assert ev.matched_text in text_by_page[ev.page_number], (ev.rule_id, ev.matched_text)


# ------------------------------------------------------- the 6 categories
@pytest.mark.parametrize("text, expected", [
    (INVOICE, "invoice"),
    (PURCHASE_ORDER, "purchase_order"),
    (CONTRACT, "contract"),
    (RESUME, "resume"),
    (TECHNICAL, "technical_document"),
])
def test_known_categories(text, expected):
    doc = make_doc([text])
    r = gate_document(doc)
    assert r.detected_document_type == expected, r.classification_explanation
    assert r.classification_confidence_label in ("high", "medium")
    assert not r.is_ambiguous
    assert r.missing_fields == [], [f for f in r.field_checks if not f.found]
    assert r.validation_status in ("valid", "valid_with_warnings")
    assert r.routing_target == f"extractor.{expected}"
    assert r.classification_evidence
    assert all(e.rule_id.split(".")[0] in expected.replace("purchase_order", "po").replace("technical_document", "tech")
               for e in r.classification_evidence)
    assert r.page_references == [1]
    assert r.document_id == "ab" * 32
    assert_evidence_is_real(r, doc)


def test_unknown_document():
    doc = make_doc([PERSONAL_LETTER])
    r = gate_document(doc)
    assert r.detected_document_type == "unknown"
    assert r.classification_confidence == 0
    assert r.validation_status == "needs_review"
    assert r.routing_target == "manual_review"
    assert r.suggested_extractor is None
    assert r.field_checks == [] and r.missing_fields == []
    assert any(i.code == "unknown_document_type" for i in r.warnings)


def test_ambiguous_document_is_not_forced_into_a_type():
    doc = make_doc([INVOICE_AND_PO])
    r = gate_document(doc)
    assert r.is_ambiguous
    assert r.detected_document_type == "unknown"
    assert r.requires_manual_review and r.routing_target == "manual_review"
    top_two = {c.document_type for c in r.candidate_types[:2]}
    assert top_two == {"invoice", "purchase_order"}
    assert "Ambiguous" in r.classification_explanation
    # evidence for both candidates is reported, none invented
    rules = {e.rule_id.split(".")[0] for e in r.classification_evidence}
    assert rules == {"invoice", "po"}
    assert_evidence_is_real(r, doc)


def test_invoice_mentioning_a_po_is_still_an_invoice():
    doc = make_doc([INVOICE + "\nPO Number: PO-55120"])
    r = gate_document(doc)
    assert r.detected_document_type == "invoice" and not r.is_ambiguous
    assert any(c.document_type == "purchase_order" for c in r.candidate_types)


# ------------------------------------------------------------ bad documents
def test_empty_document_rejected():
    r = gate_document(make_doc(["", ""], methods=["empty", "empty"]))
    assert r.validation_status == "rejected" and r.routing_target == "rejected"
    assert r.quality_score == 0
    assert r.warnings[0].code == "empty_document" and r.warnings[0].severity == "critical"


def test_layer1_failure_rejected():
    doc = ParsedDocument(file_name="broken.pdf", file_path="C:/fake/broken.pdf", status="failed",
                         errors=["Could not open PDF (corrupted or not a PDF): Failed to open stream"])
    r = gate_document(doc)
    assert r.validation_status == "rejected"
    assert r.warnings[0].code == "parse_failed" and "corrupted" in r.warnings[0].message
    assert r.document_id_source == "file_path_hash" and len(r.document_id) == 64


def test_garbage_text_flagged_unreadable():
    r = gate_document(make_doc(["#### ~~~~ ||||| ---- ==== ;;;; @@@@ %%%% ^^^^ &&&& ****"]))
    assert any(i.code == "unreadable_text" for i in r.warnings)
    assert r.validation_status == "needs_review"


def test_suspiciously_short_document():
    r = gate_document(make_doc(["INVOICE\nInvoice No: 12\nTotal: 50.00"]))
    assert any(i.code == "suspiciously_short" for i in r.warnings)
    assert r.validation_status != "rejected"


# ------------------------------------------------------------ OCR quality
def test_poor_ocr_confidence_needs_review():
    r = gate_document(make_doc([INVOICE], method="ocr", confidence=0.45))
    codes = {i.code for i in r.warnings}
    assert "ocr_confidence_very_low" in codes
    assert "many_low_confidence_lines" in codes
    assert r.validation_status == "needs_review" and r.routing_target == "manual_review"
    assert r.detected_document_type == "invoice"          # still classified...
    assert r.suggested_extractor == "extractor.invoice"   # ...and the best route is kept
    assert r.quality_score <= 60
    assert any(e.ocr_confidence == 0.45 and e.source == "ocr" for e in r.classification_evidence)


def test_moderate_ocr_confidence_is_a_warning():
    r = gate_document(make_doc([INVOICE], method="ocr", confidence=0.72))
    assert any(i.code == "ocr_confidence_low" and i.severity == "warning" for i in r.warnings)
    assert r.validation_status == "valid_with_warnings"
    assert r.routing_target == "extractor.invoice"


def test_good_ocr_is_valid():
    r = gate_document(make_doc([INVOICE], method="ocr", confidence=0.97))
    assert r.validation_status == "valid" and r.quality_score == 100


# --------------------------------------------------------- missing fields
def _without(text: str, *prefixes: str) -> str:
    return "\n".join(l for l in text.splitlines() if not l.startswith(prefixes))


def test_one_missing_required_field_is_a_warning():
    r = gate_document(make_doc([_without(INVOICE, "Grand Total")]))
    assert r.detected_document_type == "invoice"
    assert r.missing_fields == ["total_amount"]
    assert r.validation_status == "valid_with_warnings"
    assert r.routing_target == "extractor.invoice"


def test_two_missing_required_fields_need_review_not_rejection():
    r = gate_document(make_doc([_without(INVOICE, "Grand Total", "Invoice Date")]))
    assert set(r.missing_fields) == {"total_amount", "invoice_date"}
    assert r.validation_status == "needs_review"
    assert r.validation_status != "rejected"


def test_missing_optional_fields_do_not_change_status():
    r = gate_document(make_doc([_without(INVOICE, "GSTIN", "Payment terms")]))
    assert {"tax_id", "due_date_or_payment_terms"} <= set(r.missing_optional_fields)
    assert r.missing_fields == []
    assert r.validation_status == "valid"


@pytest.mark.parametrize("text, removed, field", [
    (PURCHASE_ORDER, ("PO Number",), "po_number"),
    (RESUME, ("Pune, Maharashtra", "linkedin"), "contact_info"),
    (TECHNICAL, ("1.", "2.", "3.", "4.", "5."), "structure"),
])
def test_missing_required_field_per_type(text, removed, field):
    r = gate_document(make_doc([_without(text, *removed)]))
    assert field in r.missing_fields


def test_contract_execution_date_used_with_note():
    r = gate_document(make_doc([CONTRACT]))
    eff = next(f for f in r.field_checks if f.name == "effective_date")
    assert eff.found and "1st day of January, 2027" in eff.evidence[0].matched_text
    assert "no explicit effective date" in eff.note


def test_contract_without_effective_date_is_fine():
    text = CONTRACT.replace(" on 1st day of January, 2027", "").replace(" from the Effective Date", "")
    r = gate_document(make_doc([text]))
    assert r.detected_document_type == "contract"
    assert "effective_date" in r.missing_optional_fields
    assert r.missing_fields == []


def test_candidate_name_is_marked_heuristic():
    r = gate_document(make_doc([RESUME]))
    name = next(f for f in r.field_checks if f.name == "candidate_name")
    assert name.found and name.evidence[0].matched_text == "Priya Sharma"
    assert "heuristic" in name.note


# ------------------------------------------------- pages and evidence
def test_failed_pages_need_review():
    r = gate_document(make_doc([INVOICE, ""], methods=["native", "error"], status="partial"))
    issue = next(i for i in r.warnings if i.code == "failed_or_skipped_pages")
    assert issue.pages == [2] and issue.severity == "error"
    assert r.validation_status == "needs_review"


def test_page_references_span_pages():
    page1 = _without(INVOICE, "Grand Total", "Payment terms")
    page2 = "Summary\nGrand Total: INR 10,148.00\nPayment terms: 30 days"
    r = gate_document(make_doc([page1, page2]))
    total = next(f for f in r.field_checks if f.name == "total_amount")
    assert total.found and total.evidence[0].page_number == 2
    assert r.page_references == [1, 2]


def test_ocr_text_without_spaces():
    text = ("TAXINVOICE\nInvoiceNo:INV-77\nInvoiceDate:05-12-2026\n"
            "BillTo:Acme Traders Ltd\nGrandTotal:INR 500.00\nThank you for your business")
    r = gate_document(make_doc([text], method="ocr", confidence=0.95))
    assert r.detected_document_type == "invoice"
    assert r.missing_fields == []


def test_evidence_has_block_location():
    r = gate_document(make_doc([INVOICE]))
    title = next(e for e in r.classification_evidence if e.rule_id == "invoice.title")
    assert title.matched_text == "TAX INVOICE" and title.bbox == (50, 20, 500, 36)


def test_all_evidence_exists_in_text():
    for text in (INVOICE, PURCHASE_ORDER, CONTRACT, RESUME, TECHNICAL, INVOICE_AND_PO, PERSONAL_LETTER):
        doc = make_doc([text])
        assert_evidence_is_real(gate_document(doc), doc)


# ------------------------------------------------- determinism / config / output
def test_deterministic():
    doc = make_doc([CONTRACT])
    a = gate_document(doc).model_dump(); a.pop("created_at")
    b = gate_document(doc).model_dump(); b.pop("created_at")
    assert a == b


def test_config_thresholds_are_respected():
    doc = make_doc([INVOICE])
    assert gate_document(doc, GatingConfig(min_type_score=100)).detected_document_type == "unknown"


def test_json_roundtrip():
    r = gate_document(make_doc([RESUME]))
    again = GatingResult.model_validate_json(r.model_dump_json())
    assert again == r
    data = json.loads(r.model_dump_json())
    for key in ("document_id", "detected_document_type", "classification_confidence", "validation_status",
                "quality_score", "missing_fields", "warnings", "routing_target",
                "classification_evidence", "page_references"):
        assert key in data


# ------------------------------------- regressions from the realistic-sample evaluation
def test_two_documents_in_one_file_flagged():
    """A PO on page 1 and an invoice on page 2 must not be silently routed as a PO."""
    r = gate_document(make_doc([PURCHASE_ORDER, INVOICE]))
    issue = next(i for i in r.warnings if i.code == "multiple_documents_suspected")
    assert issue.severity == "error" and issue.pages == [1, 2]
    assert "purchase_order" in issue.message and "invoice" in issue.message
    assert r.validation_status == "needs_review" and r.routing_target == "manual_review"
    assert [e.matched_text for e in r.page_titles] == ["PURCHASE ORDER", "TAX INVOICE"]


def test_repeated_title_on_every_page_is_one_document():
    page2 = "TAX INVOICE\nInvoice No: BOS/2026/118 (continued)\nGrand Total: INR 10,148.00"
    r = gate_document(make_doc([INVOICE, page2]))
    assert not any(i.code == "multiple_documents_suspected" for i in r.warnings)


SHOP_BILL = """SAI KRUPA MEDICAL & GENERAL STORES
Shop 3, Station Road, Nashik 422001
CASH / CREDIT BILL
Bill No. : 7781
Date : 02/12/2026
Customer : Mr. Anil Deshpande
Paracetamol 650mg Tab (15)  2  32.50  65.00
Gross Amt : 393.00
Net Amount : 373.35"""


def test_cash_bill_is_an_invoice():
    r = gate_document(make_doc([SHOP_BILL]))
    assert r.detected_document_type == "invoice", r.classification_explanation
    titles = [e.matched_text for e in r.classification_evidence if e.rule_id == "invoice.title"]
    assert titles == ["CASH / CREDIT BILL"]
    number = next(f for f in r.field_checks if f.name == "invoice_number")
    assert number.evidence[0].matched_text == "Bill No. : 7781"
    # The title "...BILL" on one line + "Date :" on the next is NOT a "Bill Date" label.
    date = next(f for f in r.field_checks if f.name == "invoice_date")
    assert date.evidence[0].matched_text == "Date : 02/12/2026" and "generic" in date.note


@pytest.mark.parametrize("line", ["Bill To: Acme Ltd", "Bill of Materials", "Phone Bill payment reminder sent"])
def test_bill_title_needs_a_whole_bill_title_line(line):
    r = gate_document(make_doc([line + "\nSome other text that is long enough to be meaningful here."]))
    assert not any(e.rule_id == "invoice.title" for c in r.candidate_types for e in c.evidence)


LETTER_PO = """CITYCARE CLINICS PVT LTD
PURCHASE ORDER
P.O. No. : CC/PO/2026/77
P.O. Date : 18.11.2026
To,
M/s Shree Ganesh Electricals
Plot 14, MIDC Bhosari, Pune
Item Description  Qty  Unit Rate  Value
LED Panel Light 36W  40  1,150.00  46,000.00"""


def test_po_supplier_under_to_comma():
    r = gate_document(make_doc([LETTER_PO]))
    supplier = next(f for f in r.field_checks if f.name == "supplier")
    assert supplier.found
    assert "M/s Shree Ganesh Electricals" in supplier.evidence[0].matched_text
    assert "CITYCARE" not in supplier.evidence[0].matched_text  # not the buyer's letterhead


def test_po_supplier_not_taken_from_letterhead():
    text = LETTER_PO.replace("To,\nM/s Shree Ganesh Electricals\n", "")
    r = gate_document(make_doc([text]))
    assert "supplier" in r.missing_fields


TALLY_INVOICE = """Tax Invoice
Shree Ganesh Electricals
GSTIN/UIN: 27ABJPG4821K1Z3
Invoice No.
SGE/2026-27/0412
Dated
27-Nov-2026
Mode/Terms of Payment
30 Days
Buyer (Bill to)
Orchid Valley Hospital Pvt Ltd
Sl  Description of Goods  Quantity  Rate  Amount
1  LED Panel Light 36W  40 Nos  1,150.00  46,000.00
Total
50 Nos
Rs. 60,652.00
Amount Chargeable (in words)"""
TALLY_TABLES = {0: [
    [["Shree Ganesh Electricals", "Invoice No.", "Dated"], ["GSTIN/UIN: 27ABJPG4821K1Z3", "Delivery Note", "Mode"]],
    [["Sl", "Description of Goods", "Quantity", "Rate", "Amount"],
     ["1", "LED Panel Light 36W", "40 Nos", "1,150.00", "46,000.00"],
     ["", "Total", "50 Nos", "", "Rs. 60,652.00"]],
]}


def test_tally_invoice_fields():
    r = gate_document(make_doc([TALLY_INVOICE], tables=TALLY_TABLES))
    fields = {f.name: f for f in r.field_checks}
    assert r.missing_fields == []
    assert fields["total_amount"].evidence[0].matched_text == "Rs. 60,652.00"
    assert "table row" in fields["total_amount"].note
    assert fields["supplier_or_customer"].evidence[0].matched_text.startswith("Bill to)")
    assert fields["supplier_or_customer"].note is None  # found via the label, not the company fallback
    assert fields["tax_id"].found and fields["due_date_or_payment_terms"].found
    # the header-box grid is NOT taken as the line-item table
    assert fields["line_items"].evidence[0].matched_text == "Description of Goods"
    assert_evidence_is_real(r, make_doc([TALLY_INVOICE], tables=TALLY_TABLES))


def test_resume_profile_and_employment_headings():
    text = RESUME.replace("Professional Summary", "PROFILE").replace("Work Experience", "EMPLOYMENT")
    r = gate_document(make_doc([text]))
    headings = {e.matched_text for e in r.classification_evidence if e.rule_id == "resume.sections"}
    assert {"PROFILE", "EMPLOYMENT"} <= headings


def test_unreadable_scan_message():
    r = gate_document(make_doc(["T 色"], method="ocr", confidence=0.34))
    assert r.validation_status == "rejected"
    assert r.warnings[0].code == "unreadable_scan"
    assert "rescan" in r.warnings[0].message and "0.34" in r.warnings[0].message


QUOTE = """Shree Ganesh Electricals
GSTIN: 27ABJPG4821K1Z3
QUOTATION
Quotation No : SGE/Q/2026/233
Date : 12.11.2026
Valid Till : 12.12.2026
Description  Qty  Rate  Amount
LED Panel Light 36W  40  1,150.00  46,000.00
Grand Total (excl. GST)  51,400.00"""


def test_quotation_not_routed_to_an_extractor():
    r = gate_document(make_doc([QUOTE]))
    assert not r.routing_target.startswith("extractor.")


# ------------------------------------------------- end to end (real Layer 1)
@pytest.fixture
def native_invoice_pdf(tmp_path):
    path = tmp_path / "native_invoice.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((50, 60), INVOICE, fontsize=10)
    doc.save(path)
    return path


def test_end_to_end_native_pdf(native_invoice_pdf):
    parsed = parse_document(native_invoice_pdf)
    r = gate_document(parsed)
    assert r.detected_document_type == "invoice" and r.validation_status == "valid"
    assert r.document_id == parsed.sha256
    assert all(e.source == "native" and e.bbox for e in r.classification_evidence)
    assert_evidence_is_real(r, parsed)


def test_end_to_end_ocr_image(tmp_path):
    path = tmp_path / "scanned_invoice.png"
    text_image(["TAX INVOICE", "Invoice No: INV-2201", "Invoice Date: 03-12-2026",
                "Bill To: Acme Traders Ltd", "Grand Total: INR 4,500.00"],
               size=(1400, 700), font_size=44).save(path)
    parsed = parse_document(path)
    r = gate_document(parsed)
    assert r.detected_document_type == "invoice", r.classification_explanation
    assert r.missing_fields == []
    assert all(e.source == "ocr" and e.ocr_confidence for e in r.classification_evidence)
    assert_evidence_is_real(r, parsed)


def test_cli(native_invoice_pdf, tmp_path):
    out = tmp_path / "out"
    assert gating_cli([str(native_invoice_pdf), "--out-dir", str(out)]) == 0
    saved = json.loads((out / "native_invoice.gating.json").read_text(encoding="utf-8"))
    assert saved["routing_target"] == "extractor.invoice"
    assert (out / "native_invoice.parsed.json").exists()
