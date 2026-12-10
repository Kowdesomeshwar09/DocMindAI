"""Every Layer 3 threshold in one place. Change numbers here, not in code."""

from __future__ import annotations

from dataclasses import dataclass, field

EXTRACTOR_VERSION = "2026.12.10-1"


@dataclass(frozen=True)
class ExtractionConfig:
    # Numeric dates such as 02/12/2026: "DMY" (India, UK) or "MDY" (US).
    # The other order is used only when this one gives an impossible date.
    date_order: str = "DMY"

    # Re-open digital PDFs (read-only) to get the exact box of each value
    # instead of the whole Layer 1 text block.
    exact_bboxes: bool = True

    # Confidence -> status. At or above `found`: "found"; below: "uncertain".
    found_threshold: float = 0.80
    # Two different values within this much confidence of each other -> "conflict".
    conflict_margin: float = 0.05

    # Base confidence per extraction method (see core/candidates.py).
    method_confidence: dict[str, float] = field(default_factory=lambda: {
        "table": 0.95,            # cell under a recognised column header / summary row in a ruled table
        "label_same_line": 0.95,  # "Invoice No: INV-1"
        "label_next_line": 0.90,  # "Invoice No.\nINV-1" (same block or directly below)
        "label_generic": 0.85,    # a generic label ("Date", "Total") picked by position
        "signature": 0.80,        # "for <Company>" signature line
        "payable_to": 0.75,       # "make checks payable to <Company>"
        "pattern": 0.60,          # a value pattern with no label
        "letterhead": 0.60,       # first name-like line at the top of page 1
        "computed": 0.70,         # derived from other fields (e.g. due date = date + terms)
    })
    format_warning_penalty: float = 0.20

    # Arithmetic tolerances (in currency units).
    row_tolerance: float = 0.05      # quantity x rate vs line amount
    sum_tolerance: float = 0.05      # sum of lines vs subtotal, CGST vs SGST
    tax_tolerance: float = 1.00      # tax vs base x rate (rates are often rounded)
    total_tolerance: float = 1.00    # grand total reconciliation without an explicit round-off line
