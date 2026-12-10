"""Tunable settings for Layer 1 parsing."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional


@dataclass(frozen=True)
class ParseOptions:
    enable_ocr: bool = True
    enable_tables: bool = True
    max_pages: Optional[int] = None  # None = all pages
    max_file_size_mb: int = 200

    # PDF page rendering for OCR. 200 DPI is a good accuracy/RAM trade-off
    # for A4 (about 1654 x 2339 px).
    ocr_dpi: int = 200

    # A PDF page is sent to OCR when ANY of these holds:
    min_native_chars: int = 20          # fewer non-space native chars than this
    garbled_ratio: float = 0.25         # this share of native chars is unreadable
    scanned_image_coverage: float = 0.5  # images cover this much of the page...
    scanned_max_native_chars: int = 200  # ...and native text is below this

    # OCR pages whose mean confidence is below this get a warning.
    low_confidence: float = 0.6
