"""Every Layer 2 threshold in one place. Change numbers here, not in code."""

from __future__ import annotations

from dataclasses import dataclass, field

RULES_VERSION = "2026.12.10-2"  # -2: bill titles, label variants, table totals, multi-document check


@dataclass(frozen=True)
class GatingConfig:
    # ---- classification ----
    classify_max_pages: int = 5      # only the first N text pages are scored
    title_lines: int = 8             # "title" rules look at the first N lines of the first text page
    min_type_score: float = 5.0      # best type below this -> "unknown"
    ambiguity_ratio: float = 0.8     # runner-up >= 80% of best (and >= min) -> ambiguous
    strong_score: float = 12.0       # score at which "strength" reaches 1.0
    high_confidence: float = 0.70
    medium_confidence: float = 0.45
    max_evidence_per_rule: int = 3

    # ---- quality ----
    min_meaningful_chars: int = 20   # below this the document is rejected as empty
    short_doc_chars: int = 100       # below this -> "suspiciously short"
    min_alnum_ratio: float = 0.5     # share of letters/digits among visible chars
    ocr_conf_warning: float = 0.80   # mean OCR confidence below -> warning
    ocr_conf_error: float = 0.60     # mean OCR confidence below -> needs review
    low_conf_line: float = 0.50      # an OCR line below this is "low confidence"
    low_conf_line_ratio: float = 0.25  # more than this share of such lines -> warning
    review_below_quality: int = 50
    review_if_missing_required: int = 2  # this many required fields missing -> review

    # Typical minimum length (visible chars) per type: shorter -> warning.
    typical_min_chars: dict[str, int] = field(default_factory=lambda: {
        "invoice": 80,
        "purchase_order": 80,
        "contract": 400,
        "resume": 250,
        "technical_document": 300,
    })

    # Quality deductions (points out of 100).
    deduct_failed_page: int = 15
    deduct_failed_page_cap: int = 45
    deduct_blank_page: int = 5
    deduct_blank_page_cap: int = 15
    deduct_ocr_warning: int = 15
    deduct_ocr_error: int = 30
    deduct_low_conf_lines: int = 10
    deduct_short_doc: int = 20
    deduct_short_for_type: int = 10
    deduct_unreadable: int = 30
    deduct_partial_parse: int = 5
    deduct_missing_required: int = 5
    deduct_missing_required_cap: int = 20
