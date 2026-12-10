"""Invoice cross-field and arithmetic checks.

A check never changes a value. It passes, fails (with expected / actual /
difference) or is skipped (passed=None) when the values it needs are not
there. Fields in a failed check get a validation warning; fields in a
passed check get a small, recorded confidence boost.
"""

from __future__ import annotations

from typing import Optional

from app.extractor.config import ExtractionConfig
from app.extractor.core.candidates import flag
from app.extractor.schemas import Check, ExtractedField, LineItem

USABLE = ("found", "uncertain")


def _num(f: Optional[ExtractedField]) -> Optional[float]:
    return f.value if f is not None and f.status in USABLE and isinstance(f.value, float) else None


def _r(x: float) -> float:
    return round(x, 2)


def run_checks(F: dict[str, ExtractedField], items: list[LineItem], cfg: ExtractionConfig) -> list[Check]:
    checks: list[Check] = []
    v = {name: _num(f) for name, f in F.items()}

    # 1. sum of line amounts vs subtotal
    item_amounts = [_num(i.cells.get("amount")) for i in items]
    items_sum = _r(sum(item_amounts)) if items and all(a is not None for a in item_amounts) else None
    if items_sum is not None and v["subtotal"] is not None:
        diff = _r(v["subtotal"] - items_sum)
        checks.append(Check(code="lines_sum_vs_subtotal", description="Sum of line amounts = subtotal",
                            passed=abs(diff) <= cfg.sum_tolerance, severity="error",
                            fields=["subtotal"], expected=items_sum, actual=v["subtotal"], difference=diff,
                            message=f"lines add up to {items_sum:,.2f}, subtotal says {v['subtotal']:,.2f}"))
    base = v["subtotal"] if v["subtotal"] is not None else items_sum
    base_name = "subtotal" if v["subtotal"] is not None else "sum of line amounts"

    # 2. CGST = SGST
    if v["cgst_amount"] is not None and v["sgst_amount"] is not None:
        diff = _r(v["cgst_amount"] - v["sgst_amount"])
        checks.append(Check(code="cgst_equals_sgst", description="CGST = SGST",
                            passed=abs(diff) <= cfg.sum_tolerance, severity="warning",
                            fields=["cgst_amount", "sgst_amount"], expected=v["cgst_amount"],
                            actual=v["sgst_amount"], difference=diff,
                            message=f"CGST {v['cgst_amount']:,.2f} vs SGST {v['sgst_amount']:,.2f}"))

    # 3. tax = base x rate
    discount = abs(v["discount"]) if v["discount"] is not None else 0.0
    for tax in ("cgst", "sgst", "igst"):
        amount, rate = v[f"{tax}_amount"], v[f"{tax}_rate"]
        if amount is None or rate is None or base is None:
            continue
        candidates = {_r(base * rate / 100), _r((base - discount) * rate / 100)}
        expected = min(candidates, key=lambda e: abs(e - amount))
        diff = _r(amount - expected)
        checks.append(Check(code=f"{tax}_rate_applied", description=f"{tax.upper()} = {base_name} x {rate:g}%",
                            passed=abs(diff) <= cfg.tax_tolerance, severity="warning",
                            fields=[f"{tax}_amount", f"{tax}_rate"], expected=expected, actual=amount, difference=diff,
                            message=f"{tax.upper()} {amount:,.2f}, expected about {expected:,.2f}"))

    # 4. IGST and CGST/SGST are exclusive
    if v["igst_amount"] and (v["cgst_amount"] or v["sgst_amount"]):
        checks.append(Check(code="igst_and_cgst_both", description="IGST is not combined with CGST/SGST",
                            passed=False, severity="error", fields=["igst_amount", "cgst_amount", "sgst_amount"],
                            message="Both IGST and CGST/SGST were found; a GST invoice uses one or the other."))

    taxes = [v[n] for n in ("cgst_amount", "sgst_amount", "igst_amount", "other_tax") if v[n] is not None]
    tax_parts = [n for n in ("cgst_amount", "sgst_amount", "igst_amount", "other_tax") if v[n] is not None]

    # 5. total tax = sum of taxes
    if v["total_tax"] is not None and taxes:
        diff = _r(v["total_tax"] - sum(taxes))
        checks.append(Check(code="total_tax_vs_parts", description="Total tax = sum of the taxes",
                            passed=abs(diff) <= cfg.sum_tolerance, severity="warning",
                            fields=["total_tax", *tax_parts], expected=_r(sum(taxes)), actual=v["total_tax"],
                            difference=diff, message=f"total tax {v['total_tax']:,.2f} vs parts {sum(taxes):,.2f}"))

    # 6. grand total reconciliation
    grand = v["grand_total"]
    if grand is not None and base is not None:
        tax_total = v["total_tax"] if v["total_tax"] is not None else sum(taxes)
        extra = (v["other_charges"] or 0.0) + (v["round_off"] or 0.0)
        options = {_r(base + tax_total + extra)}
        if discount:
            options.add(_r(base - discount + tax_total + extra))  # subtotal before discount
        expected = min(options, key=lambda e: abs(e - grand))
        tol = cfg.sum_tolerance if v["round_off"] is not None else cfg.total_tolerance
        diff = _r(grand - expected)
        used = [n for n in ("subtotal", "discount", "total_tax", *tax_parts, "other_charges", "round_off")
                if v[n] is not None]
        checks.append(Check(code="grand_total_reconciles",
                            description=f"Grand total = {base_name} - discount + taxes + charges + round off",
                            passed=abs(diff) <= tol, severity="error", fields=["grand_total", *dict.fromkeys(used)],
                            expected=expected, actual=grand, difference=diff,
                            message=f"parts add up to {expected:,.2f}, grand total says {grand:,.2f}"))
    elif grand is not None:
        checks.append(Check(code="grand_total_reconciles", description="Grand total = parts",
                            passed=None, fields=["grand_total"],
                            message="No subtotal or line amounts found, so the grand total cannot be checked."))

    # 7. amount in words
    if v["amount_in_words"] is not None and grand is not None:
        diff = _r(grand - v["amount_in_words"])
        checks.append(Check(code="words_match_total", description="Amount in words = grand total",
                            passed=abs(diff) <= 0.01, severity="error", fields=["amount_in_words", "grand_total"],
                            expected=v["amount_in_words"], actual=grand, difference=diff,
                            message=f"words say {v['amount_in_words']:,.2f}, grand total {grand:,.2f}"))

    # 8. dates
    inv, due = F["invoice_date"], F["due_date"]
    if inv.status in USABLE and due.status in USABLE and inv.value and due.value:
        checks.append(Check(code="due_after_invoice_date", description="Due date is not before the invoice date",
                            passed=str(due.value) >= str(inv.value), severity="warning",
                            fields=["invoice_date", "due_date"], message=f"invoice {inv.value}, due {due.value}"))

    # 9. GSTINs
    sup, cus = F["supplier_gstin"], F["customer_gstin"]
    if sup.status in USABLE and cus.status in USABLE and sup.value == cus.value:
        checks.append(Check(code="supplier_customer_gstin_differ", description="Supplier and customer GSTIN differ",
                            passed=False, severity="warning", fields=["supplier_gstin", "customer_gstin"],
                            message="The same GSTIN was found for supplier and customer: one is probably misassigned."))
    place = cus if cus.status in USABLE else F["shipping_gstin"]
    if sup.status in USABLE and place.status in USABLE and (v["igst_amount"] or v["cgst_amount"]):
        same_state = str(sup.value)[:2] == str(place.value)[:2]
        ok = (same_state and not v["igst_amount"]) or (not same_state and not v["cgst_amount"])
        checks.append(Check(code="gst_type_matches_states",
                            description="Same state -> CGST + SGST; different states -> IGST",
                            passed=ok, severity="warning", fields=["supplier_gstin", place.name, "igst_amount", "cgst_amount"],
                            message=f"state codes {str(sup.value)[:2]} -> {str(place.value)[:2]}, "
                                    f"{'IGST' if v['igst_amount'] else 'CGST/SGST'} charged"))

    # effect on fields
    for c in checks:
        for name in c.fields:
            f = F.get(name)
            if f is None or f.status not in USABLE:
                continue
            if c.passed is False:
                flag(f, "warning", f"fails check: {c.description}", cfg)
            elif c.passed:
                if f.status == "uncertain" or f.confidence < 0.99:
                    f.confidence = round(min(f.confidence + 0.10, 0.99), 4)
                    f.confidence_factors.append(f"+0.10 confirmed by check: {c.description}")
                    if f.confidence >= cfg.found_threshold and f.status == "uncertain":
                        f.status = "found"
                if f.validation.status == "not_checked":
                    f.validation.status = "valid"
    return checks
