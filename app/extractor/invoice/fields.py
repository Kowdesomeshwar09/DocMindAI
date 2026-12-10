"""Invoice fields and the label vocabulary used to find them.

This file is data: add label variants here (and a test), not in the
extractor logic. Labels are regexes matched case-insensitively.
"""

from __future__ import annotations

import re

from app.extractor.core.candidates import FieldSpec

H = r"[^\S\n]"


def _c(p: str) -> re.Pattern:
    return re.compile(p, re.IGNORECASE | re.MULTILINE)


SPECS: list[FieldSpec] = [
    FieldSpec("invoice_number", "Invoice / bill number", True, "id"),
    FieldSpec("invoice_date", "Invoice date", True, "date"),
    FieldSpec("due_date", "Payment due date", False, "date"),
    FieldSpec("po_reference", "Buyer's order / PO number", False, "id"),
    FieldSpec("payment_terms", "Payment terms", False, "text"),
    FieldSpec("place_of_supply", "Place of supply", False, "text"),
    FieldSpec("currency", "Currency", False, "currency"),
    FieldSpec("supplier_name", "Supplier (seller) name", True, "text"),
    FieldSpec("supplier_address", "Supplier address", False, "text"),
    FieldSpec("supplier_gstin", "Supplier GSTIN", False, "gstin"),
    FieldSpec("customer_name", "Customer (bill-to) name", True, "text"),
    FieldSpec("customer_address", "Billing address", False, "text"),
    FieldSpec("customer_gstin", "Customer GSTIN", False, "gstin"),
    FieldSpec("shipping_name", "Ship-to / consignee name", False, "text"),
    FieldSpec("shipping_address", "Shipping address", False, "text"),
    FieldSpec("shipping_gstin", "Consignee GSTIN", False, "gstin"),
    FieldSpec("subtotal", "Subtotal / taxable value", False, "amount"),
    FieldSpec("discount", "Discount", False, "amount"),
    FieldSpec("cgst_rate", "CGST rate (%)", False, "percent"),
    FieldSpec("cgst_amount", "CGST amount", False, "amount"),
    FieldSpec("sgst_rate", "SGST / UTGST rate (%)", False, "percent"),
    FieldSpec("sgst_amount", "SGST / UTGST amount", False, "amount"),
    FieldSpec("igst_rate", "IGST rate (%)", False, "percent"),
    FieldSpec("igst_amount", "IGST amount", False, "amount"),
    FieldSpec("other_tax", "Other tax (sales tax / VAT)", False, "amount"),
    FieldSpec("total_tax", "Total tax", False, "amount"),
    FieldSpec("other_charges", "Other charges (freight, late fee ...)", False, "amount"),
    FieldSpec("round_off", "Round off", False, "amount"),
    FieldSpec("grand_total", "Grand total / amount due", True, "amount"),
    FieldSpec("amount_in_words", "Amount in words", False, "amount"),
]
SPEC = {s.name: s for s in SPECS}

# ------------------------------------------------------------- header labels
LABELS = {
    "invoice_number": _c(rf"\b(?:invoice|inv\.?|bill){H}*(?:no\b\.?|number|num\b|#)"),
    "invoice_date": _c(rf"\b(?:invoice|inv\.?|bill){H}*date\b|\bdate{H}+of{H}+invoice\b"),
    "generic_date": _c(r"(?<![\w'])(?:dated|date)\b"),
    "due_date": _c(rf"\b(?:due{H}*date|payment{H}+due(?:{H}+date)?|due{H}+by|pay{H}+by|due)\b"),
    "payment_terms": _c(rf"\b(?:mode{H}*/{H}*terms{H}+of{H}+payment|terms{H}+of{H}+payment|payment{H}+terms|credit{H}+terms)\b"),
    "po_reference": _c(rf"\b(?:buyer'?s{H}+order{H}*(?:no\b\.?|number|#)|p\.?{H}?o\.?{H}*(?:no\b\.?|number|#)"
                       rf"|purchase{H}+order{H}*(?:no\b\.?|number|#)|order{H}*(?:no\b\.?|number|#))"),
    "place_of_supply": _c(rf"\bplace{H}+of{H}+supply\b"),
}
# A generic "Date" preceded by one of these on the same line is another date.
OTHER_DATE_PREFIX = re.compile(r"(?:invoice|inv\.?|bill|due|delivery|order|p\.?o\.?|expiry|valid|ship\w*|payment|challan|dispatch)\W*$",
                               re.IGNORECASE)
TERMS_PATTERN = _c(rf"\bnet{H}*\d{{1,3}}\b(?:{H}*days)?|\bwithin{H}+\d{{1,3}}{H}+days\b|\b\d{{1,3}}{H}+days{H}+credit\b")

# -------------------------------------------------------------- party labels
_END = rf"(?=\)?{H}*(?:[:\-,]|$))"
SUPPLIER_LABEL = _c(rf"(?<![\w'])(?:supplier|seller|vendor|billed{H}+by|sold{H}+by|from)(?:{H}+(?:name|details))?\b{_END}")
CUSTOMER_LABEL = _c(rf"(?<![\w'])(?:bill(?:ed)?{H}*to(?:{H}+party)?|buyer(?:{H}*\(bill(?:ed)?{H}*to\))?"
                    rf"|customer(?:{H}+(?:name|details))?|sold{H}*to|invoice{H}*to|client(?:{H}+name)?"
                    rf"|(?<!for{H})recipient|details{H}+of{H}+receiver)\b{_END}")
SHIP_LABEL = _c(rf"(?<![\w'])(?:ship(?:ped)?{H}*to|consignee(?:{H}*\(ship(?:ped)?{H}*to\))?"
                rf"|deliver(?:y)?{H}*(?:to|address|at)|details{H}+of{H}+consignee)\b{_END}")
# Stops a party section: another label, the item table header, invoice header labels.
SECTION_STOP = _c(
    SUPPLIER_LABEL.pattern + "|" + CUSTOMER_LABEL.pattern + "|" + SHIP_LABEL.pattern +
    rf"|^{H}*(?:sl|s\.?{H}*no|sr\.?|description|particulars|hsn)\b"
    rf"|\b(?:invoice|inv\.?|bill){H}*(?:no\b|number|#|date)|^{H}*(?:date|dated)\b")
NOT_ADDRESS = re.compile(
    rf"^{H}*(?:gstin|gst{H}*no|pan|state{H}*(?:name|code)|place{H}+of{H}+supply|attn|attention|ph(?:one)?\b|tel\b"
    rf"|mob(?:ile)?\b|e-?mail|contact|cin\b|website)|@|www\.", re.IGNORECASE)
TITLE_LINE = re.compile(
    rf"^{H}*\(?(?:(?:tax|proforma|retail|commercial|gst|sales|cash|credit){H}*/?{H}*)*(?:invoice|bill(?:{H}+of{H}+supply)?|receipt)\b"
    rf"|^{H}*\(?(?:original|duplicate|triplicate)\b", re.IGNORECASE)
SIGNATURE = re.compile(rf"^{H}*[Ff][Oo][Rr]{H}+(?:M/s\.?{H}*)?(?P<v>[A-Z][^\n]{{2,60}}?)\.?{H}*$", re.MULTILINE)
PAYABLE_TO = re.compile(rf"payable{H}+to{H}+(?P<v>[A-Z][\w&.,'\-]*(?:{H}+[A-Z][\w&.,'\-]*){{0,6}})", re.MULTILINE)

# ----------------------------------------------------------- summary labels
# (field, regex). The FIRST match wins, so specific labels come first. A
# summary label must START the label text ("Output CGST @ 9%", "Total").
SUMMARY: list[tuple[str, re.Pattern]] = [(f, re.compile(rf"^\W*(?:{p})(?![\w])", re.IGNORECASE)) for f, p in [
    ("subtotal", rf"sub{H}*-?{H}*total|taxable{H}+(?:value|amount)|total{H}+before{H}+tax|amount{H}+before{H}+tax"
                 rf"|gross{H}+(?:amount|amt\.?|total)"),
    ("total_tax", rf"total{H}+(?:tax|gst)(?:{H}+amount)?|tax{H}+amount|total{H}+gst"),
    ("cgst_amount", rf"(?:output{H}+|add{H}*:?{H}*)?cgst"),
    ("sgst_amount", rf"(?:output{H}+|add{H}*:?{H}*)?(?:sgst|utgst)"),
    ("igst_amount", rf"(?:output{H}+|add{H}*:?{H}*)?igst"),
    ("discount", rf"(?:less{H}*:?{H}*)?(?:trade{H}+|cash{H}+)?discount|disc\.?"),
    ("round_off", rf"round(?:ing|ed)?{H}*-?{H}*off|rounding"),
    ("other_charges", rf"freight|shipping(?:{H}+charges)?|late{H}+fee|handling(?:{H}+charges)?|packing(?:{H}+charges)?"
                      rf"|delivery{H}+charges|other{H}+charges|courier(?:{H}+charges)?"),
    ("grand_total", rf"grand{H}+total|total{H}+amount(?:{H}+(?:due|payable))?|amount{H}+due|balance{H}+due|total{H}+due"
                    rf"|amount{H}+payable|total{H}+payable|invoice{H}+(?:total|amount)|net{H}+(?:amount|payable|amt\.?)"
                    rf"|total{H}+invoice{H}+value"),
    ("other_tax", rf"sales{H}+tax|vat|tax"),
    ("grand_total_generic", r"total"),
]]
WORDS_LABEL = _c(rf"amount{H}+chargeable{H}*\(?in{H}+words\)?|amount{H}+in{H}+words|\(?in{H}+words\)?")


def summary_field(label: str) -> str | None:
    for name, pattern in SUMMARY:
        if pattern.match(label):
            return name
    return None
