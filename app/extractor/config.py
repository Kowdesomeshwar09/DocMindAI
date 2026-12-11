"""Every Layer 3 threshold in one place. Change numbers here, not in code."""

from __future__ import annotations

from dataclasses import dataclass, field

EXTRACTOR_VERSION = "2026.12.10-2"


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
        "ocr_table": 0.90,        # cell of a table rebuilt from OCR line boxes (scans, photos); x OCR confidence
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

    # --- Tables rebuilt from OCR line boxes (scanned / photographed pages) ---
    # Header search accepts lines tilted up to this slope (0.25 ~ 14 deg);
    # beyond ocr_max_tilt (0.14 ~ 8 deg) the rebuilt table is marked unreliable.
    ocr_header_max_slope: float = 0.25
    ocr_max_tilt: float = 0.14
    # Header cells further than this (x line height) from the fitted header line -> poor fit.
    ocr_header_max_residual: float = 0.35
    # Blocks whose tilt-corrected centres are within this (x line height) form one line.
    ocr_line_tolerance: float = 0.6
    # A vertical gap larger than this (x line height) below the last row ends the table.
    ocr_end_gap: float = 4.0
    # Confidence adjustments (written to confidence_factors).
    ocr_outside_column_penalty: float = 0.05   # cell straddles a column boundary
    ocr_split_penalty: float = 0.10            # cell split out of a merged OCR line
    ocr_continuation_penalty: float = 0.10     # page without its own header row
    ocr_check_bonus: float = 0.10              # a row check using the cell passed
