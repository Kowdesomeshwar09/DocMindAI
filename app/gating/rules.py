"""Transparent, keyword/pattern classification rules.

How scoring works (see classifier.py):
  * Each rule belongs to one document type and has a weight (points).
  * A rule's hits = number of DISTINCT matched phrases, capped at max_hits
    (so a long document repeating "party" 200 times doesn't win by volume).
  * points = weight x hits. A type's score is the sum of its rules' points.
  * scope="title": only the first lines of the first text page are searched
    (document titles such as "TAX INVOICE" or "PURCHASE ORDER").

Patterns use \\s* between words so OCR text with lost spaces
("TAXINVOICE") still matches. All patterns are case-insensitive.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal, Optional

_F = re.IGNORECASE | re.MULTILINE
H = r"[^\S\n]"  # horizontal whitespace (never crosses a line)

# A heading line must not look like an item/amount row.
_NOT_A_HEADING = re.compile(r"\d[\d,]*\.\d{2}\b|\S\s{2,}\d")


@dataclass(frozen=True)
class Rule:
    id: str
    doc_type: str
    description: str
    pattern: re.Pattern
    weight: float
    max_hits: int = 1
    scope: Literal["title", "body"] = "body"
    exclude: Optional[re.Pattern] = None  # a match containing this is ignored


def _r(id, doc_type, description, pattern, weight, max_hits=1, scope="body", exclude=None) -> Rule:
    return Rule(id, doc_type, description, re.compile(pattern, _F), weight, max_hits, scope, exclude)


RULES: tuple[Rule, ...] = (
    # ------------------------------------------------------------- invoice
    # Title rules must match the WHOLE line, so a label such as
    # "Invoice Number: 123" at the start of a line is not mistaken for a title.
    # "Bill" titles ("CASH / CREDIT BILL", "Bill of Supply") are invoices in
    # Indian retail/GST usage. The line must END with invoice/bill, so
    # "Bill To" and "Bill of Materials" don't match.
    _r("invoice.title", "invoice", "Document title is an invoice / bill",
       rf"^{H}*(?:[\w&.,'-]+{H}+){{0,5}}?(?:(?:tax|proforma|pro{H}*-?{H}*forma|commercial|retail|gst|sales|cash|credit){H}*/?{H}*)*"
       rf"(?:invoice|bill(?:{H}+of{H}+supply)?){H}*(?:\([^\n]{{0,40}}\))?{H}*$", 5, scope="title"),
    _r("invoice.number_label", "invoice", "Invoice / bill number label",
       rf"\b(?:inv(?:oice)?\.?|bill){H}*(?:no\b\.?|number|num\b|#)", 3),
    _r("invoice.date_label", "invoice", "Invoice date label",
       rf"\b(?:invoice|inv\.?){H}*date\b", 2),
    _r("invoice.bill_to", "invoice", "Bill-to / sold-to party label",
       r"\b(?:bill(?:ed)?\s*to|sold\s*to|invoice\s*to)\b", 2),
    _r("invoice.totals", "invoice", "Amount due / grand total wording",
       r"\b(?:grand\s*total|amount\s*due|balance\s*due|total\s*due|invoice\s*total|amount\s*payable|total\s*payable|net\s*amount)\b", 2, max_hits=2),
    _r("invoice.tax_terms", "invoice", "Tax registration or tax line terms",
       r"\b(?:gstin|cgst|sgst|igst|hsn|sac\s*code|vat\s*(?:no|number|reg\w*))\b", 1, max_hits=3),
    _r("invoice.payment_terms", "invoice", "Payment / bank wording",
       r"\b(?:payment\s*terms|due\s*date|bank\s*details|ifsc|account\s*(?:no|number))\b", 1, max_hits=2),

    # ------------------------------------------------------ purchase order
    _r("po.title", "purchase_order", "Document title is a purchase order",
       rf"^{H}*(?:[\w&.,'-]+{H}+){{0,5}}?purchase{H}*order{H}*(?:\([^\n]{{0,40}}\))?{H}*$", 5, scope="title"),
    _r("po.number_label", "purchase_order", "PO number label",
       rf"\b(?:p\.?{H}?o\.?|purchase{H}*order){H}*(?:no\b\.?|number|num\b|#)", 3),
    _r("po.date_label", "purchase_order", "PO / order date label",
       rf"\b(?:po|order|purchase{H}*order){H}*date\b", 2),
    _r("po.vendor_label", "purchase_order", "Vendor / supplier label",
       r"\b(?:vendor|supplier)\s*(?:name|details|address|code|id)?\s*:", 2),
    _r("po.delivery", "purchase_order", "Delivery / ship-to wording",
       r"\b(?:delivery\s*date|deliver\s*to|ship\s*to|required\s*by|expected\s*delivery|delivery\s*schedule|delivery\s*address)\b", 2, max_hits=2),
    _r("po.buyer_terms", "purchase_order", "Buyer / ordering wording",
       r"\b(?:buyer|purchaser|requisition(?:er)?|please\s*supply|terms\s*of\s*purchase|order\s*confirmation)\b", 1, max_hits=2),
    _r("po.approval", "purchase_order", "Purchase approval wording",
       r"\b(?:approved\s*by|purchase\s*manager|procurement)\b", 1),

    # ------------------------------------------------------------ contract
    _r("contract.title", "contract", "Document title is an agreement / contract",
       rf"^{H}*(?:[\w&,'-]+{H}+){{0,6}}(?:agreement|contract|memorandum{H}+of{H}+understanding|deed|terms{H}+of{H}+service){H}*$", 5, scope="title"),
    _r("contract.this_agreement", "contract", "Reference to 'this agreement'",
       r"\b(?:this|the\s+said)\s+(?:[\w-]+\s+){0,3}(?:agreement|contract)\b", 2),
    _r("contract.entered_into", "contract", "Agreement formation wording",
       r"\b(?:by\s+and\s+between|entered\s+into)\b", 3),
    _r("contract.recitals", "contract", "Recitals / legal drafting wording",
       r"\b(?:whereas|witnesseth|now,?\s+therefore|hereinafter\s+(?:referred|called))\b", 3, max_hits=2),
    _r("contract.parties", "contract", "References to the parties",
       r"\b(?:the\s+parties|either\s+party|each\s+party|both\s+parties|(?:first|second)\s+party|party\s+of\s+the\s+(?:first|second)\s+part)\b", 2),
    _r("contract.legal_terms", "contract", "Legal clause terms",
       r"\b(?:termination|indemnif(?:y|ication|ied)|confidentiality|governing\s+law|jurisdiction|arbitration|force\s+majeure|warrant(?:y|ies)|liabilit(?:y|ies)|breach|severability)\b", 1, max_hits=5),
    _r("contract.effective", "contract", "Effective / commencement date wording",
       r"\b(?:effective\s+date|commencement\s+date|term\s+of\s+(?:this\s+)?agreement)\b", 2),
    _r("contract.signature", "contract", "Signature block wording",
       r"\b(?:in\s+witness\s+whereof|authori[sz]ed\s+signatory|signed\s+(?:by|for\s+and\s+on\s+behalf))\b", 2),

    # -------------------------------------------------------------- resume
    _r("resume.title", "resume", "Document title is a resume / CV",
       rf"^{H}*(?:resume|résumé|curriculum{H}*vitae|c\.?v\.?|bio{H}*-?{H}*data){H}*$", 5, scope="title"),
    _r("resume.sections", "resume", "Resume section headings",
       rf"^{H}*(?:(?:work|professional|employment){H}+(?:experience|history)|experience|employment|education(?:al{H}+qualifications?)?|academic{H}+(?:background|qualifications?)|(?:technical{H}+|key{H}+)?skills|(?:career{H}+)?objective|(?:professional{H}+)?(?:summary|profile)|certifications?|projects|achievements|hobbies|languages(?:{H}+known)?|personal{H}+details|declaration){H}*:?{H}*$", 2, max_hits=4),
    _r("resume.email", "resume", "E-mail address",
       r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b", 1),
    _r("resume.linkedin", "resume", "LinkedIn profile",
       r"linkedin\.com/in/|\blinkedin\b", 2),
    _r("resume.degrees", "resume", "Academic degree terms",
       r"\b(?:b\.?\s?tech|m\.?\s?tech|b\.?\s?sc|m\.?\s?sc|bca|mca|mba|ph\.?\s?d|bachelor(?:'s)?|master(?:'s)?|cgpa|gpa)\b", 1, max_hits=3),
    _r("resume.experience", "resume", "Work experience wording",
       r"\b(?:\d+\+?\s*years?\s+of\s+experience|years?\s+of\s+experience|responsibilities|internship)\b", 2, max_hits=2),
    _r("resume.date_ranges", "resume", "Employment / study date ranges",
       r"\b(?:19|20)\d{2}\s*(?:-|–|to)\s*(?:(?:19|20)\d{2}|present|current|till\s+date)\b", 1, max_hits=2),

    # -------------------------------------------------- technical document
    _r("tech.title", "technical_document", "Document title is a technical document",
       rf"^{H}*(?:technical{H}+(?:specification|document(?:ation)?|manual|report|note)|(?:user|installation|operation|operating|service|maintenance|reference|developer|admin(?:istrator)?){H}+(?:manual|guide)|(?:software|system|functional){H}+(?:requirements?|design){H}+(?:specification|document)|design{H}+document|data{H}*sheet|white{H}*paper|api{H}+(?:reference|documentation)|release{H}+notes|architecture{H}+(?:document|overview))\b", 5, scope="title"),
    _r("tech.numbered_headings", "technical_document", "Numbered section headings (e.g. '2.1 Architecture')",
       rf"^{H}*\d+(?:\.\d+){{0,3}}\.?{H}+[A-Z][A-Za-z][^\n]{{1,60}}$", 1, max_hits=4, exclude=_NOT_A_HEADING),
    _r("tech.section_headings", "technical_document", "Technical section headings",
       rf"^{H}*(?:\d+(?:\.\d+)*\.?{H}*)?(?:introduction|overview|scope|purpose|system{H}+requirements|requirements|architecture|system{H}+design|installation|configuration|specifications?|technical{H}+specifications|troubleshooting|appendix|glossary|interfaces?|implementation|testing|deployment){H}*:?{H}*$", 2, max_hits=4),
    _r("tech.terms", "technical_document", "Technical terminology",
       r"\b(?:api|sdk|https?|json|xml|database|server|protocol|algorithm|module|firmware|hardware|software|voltage|frequency|bandwidth|latency|throughput|cpu|configuration|parameters?|interface|deployment|architecture|framework|endpoint|authentication|encryption|compiler|runtime|kubernetes|docker|linux|python|java|sql|tcp|usb|ethernet|sensor|calibration|tolerance|torque)\b", 1, max_hits=6),
    _r("tech.units", "technical_document", "Measurements with technical units",
       r"\b\d+(?:\.\d+)?\s?(?:mv|ma|kw|mhz|ghz|khz|hz|kb|mb|gb|tb|mbps|gbps|ms|ns|mm|nm|rpm|psi|dpi)\b", 1, max_hits=2),
    _r("tech.version", "technical_document", "Version / revision number",
       r"\b(?:version|revision|rev\.?|v)\s*\d+(?:\.\d+)+\b", 1),
)


def rules_for(doc_type: str) -> list[Rule]:
    return [r for r in RULES if r.doc_type == doc_type]
