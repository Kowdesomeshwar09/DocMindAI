"""Document-specific content checks.

These check whether expected content is PRESENT and record where it was
found. They do not extract or normalise values (that is Layer 3).

Required fields that are missing produce warnings (and, if several are
missing, manual review). Optional fields never affect the status.
"""

from __future__ import annotations

import re
from typing import Callable, Optional

from app.gating.schemas import Evidence, FieldCheck
from app.gating.text_utils import find_all, find_first, head_lines, make_evidence, text_pages
from app.parser.schemas import PageResult, ParsedDocument

_F = re.IGNORECASE | re.MULTILINE
H = r"[^\S\n]"

MONTHS = (r"(?:jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?"
          r"|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)")
DATE = (
    r"(?:\d{1,2}[-/.]\d{1,2}[-/.](?:\d{4}|\d{2})"                    # 28-11-2026, 28/11/26
    r"|\d{4}[-/.]\d{1,2}[-/.]\d{1,2}"                                 # 2026-11-28
    rf"|\d{{1,2}}(?:st|nd|rd|th)?[\s,-]*(?:day\s+of\s+)?{MONTHS}\.?[\s,-]*\d{{2,4}}"  # 28 Nov 2026, 1st day of January, 2027
    rf"|{MONTHS}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?,?\s+\d{{4}})"         # November 28, 2026
)
ID = r"(?P<v>[A-Z0-9][A-Z0-9\-/_.]{1,30})"
AMOUNT = r"\d[\d,]*(?:\.\d{1,2})?"
COMPANY = (r"\b[A-Z][\w&.,'\-]*(?:" + H + r"+[\w&.,'\-]+){0,6}?" + H +
           r"+(?:pvt\.?" + H + r"*ltd\.?|private" + H + r"+limited|ltd\.?|limited|llp|inc\.?|llc|"
           r"corp(?:oration)?\.?|gmbh|plc)(?=\W|$)")


def _c(p: str) -> re.Pattern:
    return re.compile(p, _F)


def _has_digit(m: re.Match) -> bool:
    return any(ch.isdigit() for ch in m.group("v"))


Attempt = tuple[re.Pattern, Optional[str], Optional[Callable[[re.Match], bool]]]


def _check(name: str, required: bool, description: str, pages: list[PageResult],
           attempts: list[Attempt]) -> FieldCheck:
    """Try patterns in order; the first one that matches decides."""
    for pattern, note, validator in attempts:
        ev = find_first(pages, pattern, f"field.{name}", description, validator=validator)
        if ev:
            return FieldCheck(name=name, required=required, found=True,
                              description=description, evidence=[ev], note=note)
    return FieldCheck(name=name, required=required, found=False, description=description)


def _check_distinct(name: str, required: bool, description: str, pages: list[PageResult],
                    pattern: re.Pattern, minimum: int, exclude: Optional[re.Pattern] = None) -> FieldCheck:
    """Found if at least `minimum` DISTINCT phrases match."""
    seen: dict[str, Evidence] = {}
    for ev in find_all(pages, pattern, f"field.{name}", description, limit=200):
        if exclude is not None and exclude.search(ev.matched_text):
            continue
        key = re.sub(r"\s+", " ", ev.matched_text.lower())
        seen.setdefault(key, ev)
    found = len(seen) >= minimum
    note = f"{len(seen)} distinct match(es); at least {minimum} needed"
    return FieldCheck(name=name, required=required, found=found, description=description,
                      evidence=list(seen.values())[:5], note=note)


_ITEM_HEADER = re.compile(r"\b(?:description|items?|particulars|products?|goods|materials?|services?)\b", re.I)
_QTY_HEADER = re.compile(r"\b(?:qty|quantity|amount|rate|price|value|hours)\b", re.I)


def _item_table_or(name: str, required: bool, description: str, pages: list[PageResult],
                   attempts: list[Attempt]) -> FieldCheck:
    """Found if Layer 1 extracted an ITEM table (a header row naming items and
    quantities/amounts), or any pattern matches. Other grids, such as the
    boxed header of a Tally invoice, don't count."""
    for page in pages:
        for table in page.tables:
            for row in table.rows[:2]:
                joined = " ".join(c for c in row if c)
                if not (_ITEM_HEADER.search(joined) and _QTY_HEADER.search(joined)):
                    continue
                cell = next(c for c in row if c and _ITEM_HEADER.search(c))
                m = re.search(re.escape(cell), page.text)
                if m:
                    return FieldCheck(
                        name=name, required=required, found=True, description=description,
                        evidence=[make_evidence(page, m, f"field.{name}", description)],
                        note=f"item table with {table.n_rows} rows x {table.n_cols} columns on page {page.page_number}")
    return _check(name, required, description, pages, attempts)


_TOTAL_CELL = re.compile(r"^\s*(?:grand\s*total|total(?:\s*amount)?|net\s*(?:amount|total|payable)|amount\s*payable"
                         r"|invoice\s*(?:total|amount)|balance\s*due)\b", re.I)
_AMOUNT_CELL = re.compile(r"\d[\d,]*\.\d{2}\b")


def _table_total(pages: list[PageResult], description: str) -> Optional[FieldCheck]:
    """A table row whose label cell says 'Total' and which holds an amount,
    e.g. ['', 'Total', '', '50 Nos', '', '', 'Rs. 60,652.00'] (Tally layout)."""
    for page in pages:
        for table in page.tables:
            for row in table.rows:
                label = next((c for c in row if c and _TOTAL_CELL.match(c)), None)
                if not label:
                    continue
                amounts = [c for c in row if c and c != label and _AMOUNT_CELL.search(c)]
                if not amounts:
                    continue
                m = re.search(re.escape(amounts[-1]), page.text)  # amount column is usually last
                if m:
                    return FieldCheck(
                        name="total_amount", required=True, found=True, description=description,
                        evidence=[make_evidence(page, m, "field.total_amount", description)],
                        note=f"from a table row labelled '{label}'")
    return None


# ----------------------------------------------------------------- patterns
LABEL_VALUE_SEP = r"[^\S\n]*(?:[:\-#.][^\S\n]*|\n\s*)?"
PARTY_LABELS = (r"bill(?:ed)?\s*to|sold\s*to|invoice\s*to|ship\s*to|customer(?:\s*name)?|client"
                r"|buyer|supplier|vendor|seller|billed\s*by|consignee")
# label, optional ')' (as in "Buyer (Bill to)"), then ':' / '-' / ',' or a line break
LABEL_END = rf"\)?{H}*(?:[:\-,]\s*|\n\s*)"

P = {
    # Words INSIDE a label stay on one line ({H}*); the value may follow on the next line (\s*).
    "invoice_number": _c(rf"\b(?:inv(?:oice)?\.?|bill){H}*(?:no\b\.?|number|num\b|#|id\b)\s*[:\-#.]?\s*{ID}"),
    "invoice_date": _c(rf"\b(?:invoice|inv\.?|bill){H}*date\s*[:\-.]?\s*{DATE}"),
    "generic_date": _c(rf"\b(?:date|dated)\b\s*[:\-.]?\s*{DATE}"),
    "party_label": _c(rf"\b(?:{PARTY_LABELS})\b{LABEL_END}(?P<v>[^\n]{{3,80}})"),
    "ms_party": _c(r"\bM/s\.?\s*(?P<v>[A-Z][^\n]{2,80})"),
    "company": _c(COMPANY),
    "total_strong": _c(rf"\b(?:grand\s*total|total\s*amount|amount\s*due|balance\s*due|total\s*due|net\s*(?:amount|payable)"
                       rf"|invoice\s*(?:total|amount)|amount\s*payable|total\s*payable)\b[^\n\d]{{0,25}}?{AMOUNT}"),
    "total_generic": _c(rf"\btotal\b[^\n\d]{{0,25}}?{AMOUNT}"),
    "tax_id": _c(r"\b(?:gstin(?:\s*/\s*uin)?|gst\s*(?:no|number|in)|vat\s*(?:no|number|reg\w*)|tax\s*id|pan)\b\s*[:\-.]?\s*[A-Z0-9]{8,20}"),
    "due_or_terms": _c(rf"\b(?:due\s*date|payment\s*due)\b\s*[:\-.]?\s*{DATE}|\bpayment\s*terms\b|\bterms\s*of\s*payment\b"
                       rf"|\bnet\s*\d{{1,3}}\s*days\b|\bwithin\s+\d{{1,3}}\s+days\b"),
    "item_header": _c(r"^[^\n]*\b(?:description|items?|particulars|products?|materials?)\b[^\n]*\b(?:qty|quantity|units?)\b[^\n]*$"),
    "item_row": _c(rf"^{H}*(?:\d+[.)]?{H}+)?[A-Za-z][^\n]{{2,60}}?{H}+\d+(?:\.\d+)?{H}+(?:[A-Za-z]{{2,4}}{H}+)?\d[\d,]*\.\d{{2}}\b"),

    "po_number": _c(rf"\b(?:p\.?{H}?o\.?|purchase{H}*order){H}*(?:no\b\.?|number|num\b|#|id\b)\s*[:\-#.]?\s*{ID}"),
    "po_bare": _c(r"\bPO[-/]?\d{3,}\b"),
    "po_date": _c(rf"\b(?:po|p\.o\.|order|purchase{H}*order){H}*date\s*[:\-.]?\s*{DATE}"),
    # "To," + vendor on the next line is the usual Indian letter-style PO.
    "supplier_label": _c(rf"\b(?:supplier|vendor|seller|(?<!ship )(?<!deliver )(?<!bill )(?<!sold )(?<!invoice )to)\b"
                         rf"(?:\s*(?:name|details))?{LABEL_END}(?P<v>[^\n]{{3,80}})"),
    "amount_label": _c(rf"\b(?:total|amount|value|price|rate)\b[^\n\d]{{0,25}}?{AMOUNT}"),
    "delivery_date": _c(rf"\b(?:delivery\s*date|deliver(?:y)?\s*by|required\s*by|expected\s*delivery)\b\s*[:\-.]?\s*{DATE}"),
    "ship_to": _c(r"\b(?:ship\s*to|deliver\s*to|delivery\s*address|delivery\s*at)\b"),
    "approval": _c(r"\b(?:buyer|approved\s*by|authori[sz]ed\s*(?:by|signatory)|purchase\s*manager)\b"),

    "between_and": _c(r"\bbetween\b[\s\S]{3,250}?\band\b[\s\S]{3,200}?(?=[(,;.]|\n\n|$)"),
    "hereinafter": _c(r"\bhereinafter\s+(?:referred\s+to\s+as|called)\b[^\n]{0,40}"),
    "legal_terms": _c(r"\b(?:agreement|termination|confidential(?:ity)?|indemnif(?:y|ication|ied)|governing\s+law|jurisdiction"
                      r"|arbitration|obligations?|warrant(?:y|ies)|liabilit(?:y|ies)|force\s+majeure|notices?|breach"
                      r"|whereas|hereinafter|effective\s+date|consideration|assignment|severability)\b"),
    "effective_date": _c(rf"\b(?:effective\s*(?:date|from|as\s*of)|commencement\s*date)\b[^\n]{{0,20}}?{DATE}"),
    "execution_date": _c(rf"\b(?:dated|made\s+(?:on|this)|entered\s+into\s+(?:on|this|as\s+of))\b[^\n]{{0,20}}?{DATE}"),
    "signature": _c(r"\b(?:in\s+witness\s+whereof|signature|signed\s+by|authori[sz]ed\s+signatory)\b"),
    "governing_law": _c(r"\b(?:governing\s+law|jurisdiction|laws\s+of)\b"),
    "term_duration": _c(r"\b(?:term\s+of|period\s+of|for\s+a\s+(?:period|term)\s+of)\b[^\n]{0,40}?\b\d+\s*(?:years?|months?|days?)\b"),

    "name_label": _c(r"\bname\s*[:\-]\s*(?P<v>[A-Za-z][A-Za-z.'\-]+(?:[^\S\n]+[A-Za-z][A-Za-z.'\-]*){1,3})"),
    "email": _c(r"\b[\w.+-]+@[\w-]+(?:\.[\w-]+)+\b"),
    "phone": _c(r"(?<![\w+])(?P<v>\+?\d[\d\s\-()]{8,16}\d)(?![\d])"),
    "linkedin": _c(r"linkedin\.com/in/[\w\-]+|\blinkedin\b"),
    "edu_exp": _c(rf"^{H}*(?:education(?:al{H}+qualifications?)?|academic{H}+(?:background|qualifications?)|qualifications?"
                  rf"|(?:work|professional|employment){H}+(?:experience|history)|experience|employment|internships?){H}*:?{H}*$"),
    "degree_or_exp": _c(r"\b(?:b\.?\s?tech|m\.?\s?tech|b\.?\s?sc|m\.?\s?sc|bca|mca|mba|ph\.?\s?d|bachelor(?:'s)?|master(?:'s)?"
                        r"|\d+\+?\s*years?\s+of\s+experience)\b"),
    "skills": _c(rf"^{H}*(?:technical{H}+|key{H}+)?skills{H}*:?"),

    "tech_terms": _c(r"\b(?:api|sdk|https?|json|xml|database|server|protocol|algorithm|module|firmware|hardware|software"
                     r"|voltage|frequency|bandwidth|latency|throughput|cpu|configuration|parameters?|interface|deployment"
                     r"|architecture|framework|endpoint|authentication|encryption|compiler|runtime|kubernetes|docker|linux"
                     r"|python|java|sql|tcp|usb|ethernet|sensor|calibration|tolerance|torque)\b"),
    "headings": _c(rf"^{H}*\d+(?:\.\d+){{0,3}}\.?{H}+[A-Z][A-Za-z][^\n]{{1,60}}$"
                   rf"|^{H}*(?:introduction|overview|scope|purpose|requirements|architecture|system{H}+design|installation"
                   rf"|configuration|specifications?|troubleshooting|appendix|glossary|interfaces?|implementation|testing"
                   rf"|deployment|references){H}*:?{H}*$"),
    "version": _c(r"\b(?:version|revision|rev\.?|v)\s*\d+(?:\.\d+)+\b"),
    "units": _c(r"\b\d+(?:\.\d+)?\s?(?:mv|ma|kw|mhz|ghz|khz|hz|kb|mb|gb|tb|mbps|gbps|ms|ns|mm|nm|rpm|psi|dpi)\b"),
    "figures": _c(r"\b(?:figure|fig\.|table)\s*\d+"),
}
_NOT_A_HEADING = re.compile(r"\d[\d,]*\.\d{2}\b|\S\s{2,}\d")

GENERIC_DATE_NOTE = "matched a generic 'Date' label, not a document-specific one"
COMPANY_NOTE = ("matched a company name; no supplier/customer label was found, "
                "so this may be either party (often the letterhead)")
MS_NOTE = "matched an 'M/s' party name (no supplier/customer label)"


def _phone_ok(m: re.Match) -> bool:
    digits = sum(ch.isdigit() for ch in m.group("v"))
    return 10 <= digits <= 13


# ---------------------------------------------------------------- per type
def validate_invoice(pages: list[PageResult]) -> list[FieldCheck]:
    return [
        _check("invoice_number", True, "Invoice number with its label", pages,
               [(P["invoice_number"], None, _has_digit)]),
        _check("invoice_date", True, "Invoice date", pages,
               [(P["invoice_date"], None, None), (P["generic_date"], GENERIC_DATE_NOTE, None)]),
        _check("supplier_or_customer", True, "Supplier or customer (bill-to / vendor / company)", pages,
               [(P["party_label"], None, None), (P["ms_party"], MS_NOTE, None), (P["company"], COMPANY_NOTE, None)]),
        _total_amount(pages),
        _check("tax_id", False, "Tax registration (GSTIN / VAT / PAN)", pages, [(P["tax_id"], None, None)]),
        _check("due_date_or_payment_terms", False, "Due date or payment terms", pages, [(P["due_or_terms"], None, None)]),
        _item_table_or("line_items", False, "Line items (table, item header or item rows)", pages,
                       [(P["item_header"], None, None), (P["item_row"], None, None)]),
    ]


def _total_amount(pages: list[PageResult]) -> FieldCheck:
    desc = "Total / amount due with a number"
    check = _check("total_amount", True, desc, pages, [(P["total_strong"], None, None)])
    if not check.found:
        check = _table_total(pages, desc) or _check(
            "total_amount", True, desc, pages, [(P["total_generic"], "matched a generic 'Total' label", None)])
    return check


def validate_purchase_order(pages: list[PageResult]) -> list[FieldCheck]:
    return [
        _check("po_number", True, "PO number", pages,
               [(P["po_number"], None, _has_digit), (P["po_bare"], "PO-style identifier without a label", None)]),
        _check("po_date", True, "PO / order date", pages,
               [(P["po_date"], None, None), (P["generic_date"], GENERIC_DATE_NOTE, None)]),
        # No bare company-name fallback here: a PO's letterhead is the BUYER,
        # so the first company name on the page is usually the wrong party.
        _check("supplier", True, "Supplier / vendor", pages,
               [(P["supplier_label"], None, None), (P["ms_party"], MS_NOTE, None)]),
        _item_table_or("items_or_amount", True, "Ordered items or an amount", pages,
                       [(P["item_header"], None, None), (P["item_row"], None, None),
                        (P["amount_label"], "only an amount was found, no item list", None)]),
        _check("delivery_date", False, "Delivery date", pages, [(P["delivery_date"], None, None)]),
        _check("ship_to", False, "Ship-to / delivery address", pages, [(P["ship_to"], None, None)]),
        _check("buyer_or_approval", False, "Buyer or approval / signatory", pages, [(P["approval"], None, None)]),
    ]


def validate_contract(pages: list[PageResult]) -> list[FieldCheck]:
    parties = _check("parties", True, "The contracting parties", pages,
                     [(P["between_and"], "matched 'between ... and ...'", None)])
    if not parties.found:
        alt = _check_distinct("parties", True, "The contracting parties", pages, P["hereinafter"], 2)
        if alt.found:
            alt.note = "two or more 'hereinafter referred to as' party definitions"
            parties = alt
    return [
        parties,
        _check_distinct("agreement_terms", True, "Agreement / legal terms", pages, P["legal_terms"], 3),
        _check("effective_date", False, "Effective / commencement date (if stated)", pages,
               [(P["effective_date"], None, None),
                (P["execution_date"], "execution date ('entered into' / 'dated'); no explicit effective date found", None)]),
        _check("signature_block", False, "Signature block", pages, [(P["signature"], None, None)]),
        _check("governing_law", False, "Governing law / jurisdiction", pages, [(P["governing_law"], None, None)]),
        _check("term_duration", False, "Term / duration", pages, [(P["term_duration"], None, None)]),
    ]


_NAME_STOP = {"resume", "curriculum", "vitae", "cv", "profile", "summary", "objective", "contact",
              "education", "experience", "skills", "address", "email", "phone", "mobile", "page",
              "bio", "data", "career", "personal", "details", "information", "declaration"}
_NAME_LINE = re.compile(rf"^{H}*(?P<v>[A-Z][A-Za-z.'\-]+(?:{H}+[A-Z][A-Za-z.'\-]*){{1,3}}){H}*$", re.MULTILINE)


def _candidate_name(pages: list[PageResult]) -> FieldCheck:
    desc = "Candidate name"
    if pages:
        first = pages[0]
        end = len(head_lines(first, 6))
        for m in _NAME_LINE.finditer(first.text, 0, end):
            words = {w.strip(".'-").lower() for w in m.group("v").split()}
            if words & _NAME_STOP:
                continue
            return FieldCheck(name="candidate_name", required=True, found=True, description=desc,
                              evidence=[make_evidence(first, m, "field.candidate_name", desc, group="v")],
                              note="heuristic: a line near the top that looks like a person's name")
    return _check("candidate_name", True, desc, pages, [(P["name_label"], "matched a 'Name:' label", None)])


def validate_resume(pages: list[PageResult]) -> list[FieldCheck]:
    return [
        _candidate_name(pages),
        _check("contact_info", True, "E-mail, phone number or LinkedIn", pages,
               [(P["email"], None, None), (P["phone"], None, _phone_ok), (P["linkedin"], None, None)]),
        _check("education_or_experience", True, "Education or work experience", pages,
               [(P["edu_exp"], None, None), (P["degree_or_exp"], "matched a degree or experience phrase", None)]),
        _check("skills", False, "Skills section", pages, [(P["skills"], None, None)]),
        _check("linkedin", False, "LinkedIn profile", pages, [(P["linkedin"], None, None)]),
    ]


def validate_technical(pages: list[PageResult]) -> list[FieldCheck]:
    return [
        _check_distinct("technical_terms", True, "Technical terminology", pages, P["tech_terms"], 3),
        _check_distinct("structure", True, "Headings / sections", pages, P["headings"], 2, exclude=_NOT_A_HEADING),
        _check("version_info", False, "Version / revision", pages, [(P["version"], None, None)]),
        _check("measurements", False, "Measurements with units", pages, [(P["units"], None, None)]),
        _check("figures_or_tables", False, "Figure / table references", pages, [(P["figures"], None, None)]),
    ]


VALIDATORS: dict[str, Callable[[list[PageResult]], list[FieldCheck]]] = {
    "invoice": validate_invoice,
    "purchase_order": validate_purchase_order,
    "contract": validate_contract,
    "resume": validate_resume,
    "technical_document": validate_technical,
}


def validate_fields(doc: ParsedDocument, doc_type: str) -> list[FieldCheck]:
    fn = VALIDATORS.get(doc_type)
    return fn(text_pages(doc)) if fn else []
