"""Layer 1 output schema.

Every downstream layer (gating, extraction) consumes ``ParsedDocument``.
Coordinates:
  * PDF pages  -> PDF points (1/72 inch), origin top-left  (unit = "pt")
  * Image files -> pixels, origin top-left                  (unit = "px")
OCR boxes on PDF pages are converted back to points, so native and OCR
blocks on the same document share one coordinate system.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, Field

SCHEMA_VERSION = "1.0"

BBox = tuple[float, float, float, float]  # x0, y0, x1, y1

FileType = Literal["pdf", "png", "jpeg", "tiff", "bmp", "webp", "unknown"]
PageMethod = Literal["native", "ocr", "empty", "skipped", "error"]
DocStatus = Literal["ok", "partial", "failed"]


class TextBlock(BaseModel):
    """A block (native PDF) or line (OCR) of text with its location: the
    evidence later layers cite when they extract a field."""

    reading_order: int
    text: str
    bbox: BBox
    source: Literal["native", "ocr"]
    confidence: Optional[float] = None  # OCR only, 0..1


class TableData(BaseModel):
    table_index: int
    bbox: BBox
    n_rows: int
    n_cols: int
    rows: list[list[Optional[str]]]
    source: Literal["pdfplumber"] = "pdfplumber"


class PageResult(BaseModel):
    page_number: int  # 1-based
    width: float
    height: float
    unit: Literal["pt", "px"]
    method: PageMethod
    text: str = ""
    char_count: int = 0
    blocks: list[TextBlock] = Field(default_factory=list)
    tables: list[TableData] = Field(default_factory=list)
    ocr_applied: bool = False  # True if OCR actually ran on this page
    ocr_mean_confidence: Optional[float] = None
    native_char_count: int = 0
    image_coverage: float = 0.0  # share of page area covered by embedded images
    warnings: list[str] = Field(default_factory=list)
    error: Optional[str] = None
    processing_ms: int = 0


class ParsedDocument(BaseModel):
    schema_version: str = SCHEMA_VERSION
    file_name: str
    file_path: str
    file_size_bytes: int = 0
    sha256: Optional[str] = None
    file_type: FileType = "unknown"
    status: DocStatus = "ok"
    page_count: int = 0  # pages in the file
    pages_parsed: int = 0
    pages: list[PageResult] = Field(default_factory=list)
    errors: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    metadata: dict[str, str] = Field(default_factory=dict)  # PDF info dict
    engines: dict[str, str] = Field(default_factory=dict)
    processing_ms: int = 0
    created_at: str = Field(
        default_factory=lambda: datetime.now(timezone.utc).isoformat()
    )

    @property
    def full_text(self) -> str:
        return "\n\n".join(p.text for p in self.pages if p.text)
