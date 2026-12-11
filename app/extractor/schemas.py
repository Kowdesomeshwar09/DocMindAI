"""Layer 3 output schema: ``ExtractionResult``.

Rules every value follows:
  * ``value`` is None unless something was actually read from the document
    (or computed from read values, with provenance "computed").
  * ``raw_value`` and ``source.matched_text`` are exact substrings of the
    page text (a multi-line value such as an address: its lines, each an
    exact substring, joined with "\\n"); ``source`` reuses Layer 2's
    ``Evidence`` model unchanged.
  * ``status`` says how far to trust it: found / uncertain / conflict /
    missing / invalid. Uncertain and conflicting values are never hidden.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional, Union

from pydantic import BaseModel, Field

from app.gating.schemas import Evidence, Issue, Severity

EXTRACTION_SCHEMA_VERSION = "1.1"  # 1.1: line-item source/method/row_text/note, "estimated" boxes, line_items_status "uncertain"

FieldStatus = Literal["found", "uncertain", "conflict", "missing", "invalid"]
Provenance = Literal["extracted", "normalized", "computed", "user_corrected"]
ValueType = Literal["text", "id", "date", "amount", "number", "percent", "gstin", "currency"]
BBoxPrecision = Literal["exact", "line", "block", "estimated"]  # estimated: part of an OCR line, box from character positions
Value = Union[float, str, None]


class Candidate(BaseModel):
    """Another reading of the same field that was not chosen."""

    value: Value
    raw_value: str
    method: str
    confidence: float
    source: Evidence


class FieldValidation(BaseModel):
    status: Literal["valid", "warning", "invalid", "not_checked"] = "not_checked"
    messages: list[str] = Field(default_factory=list)


class ExtractedField(BaseModel):
    name: str
    description: str
    required: bool = False
    value_type: ValueType = "text"
    status: FieldStatus = "missing"
    value: Value = None
    raw_value: Optional[str] = None
    provenance: Optional[Provenance] = None
    method: Optional[str] = None
    confidence: float = 0.0
    confidence_factors: list[str] = Field(default_factory=list)  # how the confidence was reached
    source: Optional[Evidence] = None
    bbox_precision: Optional[BBoxPrecision] = None
    alternatives: list[Candidate] = Field(default_factory=list)
    validation: FieldValidation = Field(default_factory=FieldValidation)
    note: Optional[str] = None


class Check(BaseModel):
    """A cross-field or arithmetic check. passed=None: not enough data to check."""

    code: str
    description: str
    passed: Optional[bool]
    severity: Severity = "warning"  # used when passed is False
    message: str = ""
    fields: list[str] = Field(default_factory=list)
    expected: Optional[float] = None
    actual: Optional[float] = None
    difference: Optional[float] = None


class LineItem(BaseModel):
    index: int  # 1-based, in document order
    page_number: int
    table_index: Optional[int] = None
    row_index: Optional[int] = None  # row inside Layer 1's TableData.rows
    status: Literal["ok", "uncertain"] = "ok"
    cells: dict[str, ExtractedField] = Field(default_factory=dict)  # description, quantity, unit, unit_price, amount, ...
    checks: list[Check] = Field(default_factory=list)
    # How the row was read: "table" = Layer 1 ruled table (digital PDF),
    # "ocr_table" = rebuilt from OCR line boxes on a scanned / photographed page.
    method: Literal["table", "ocr_table"] = "table"
    source: Optional[Evidence] = None   # whole row: union box, lowest OCR confidence (OCR tables)
    row_text: Optional[str] = None      # rebuilt row "Header: text | ..." (NOT a substring of the page text)
    note: Optional[str] = None          # why the row is uncertain, merged lines, continuation page ...


ExtractionStatus = Literal["complete", "complete_with_warnings", "needs_review", "skipped", "failed"]


class ExtractionResult(BaseModel):
    schema_version: str = EXTRACTION_SCHEMA_VERSION
    extractor_version: str
    rules_version: str  # Layer 2 rules that routed the document
    document_id: str
    file_name: str
    document_type: str
    extractor: Optional[str] = None  # e.g. "invoice"; None when skipped
    status: ExtractionStatus
    status_reason: str = ""
    forced: bool = False  # extracted although Layer 2 did not route it to an extractor

    gating_status: str
    gating_route: str

    fields: list[ExtractedField] = Field(default_factory=list)
    line_items: list[LineItem] = Field(default_factory=list)
    # uncertain: an item table was found on a scanned page but could not be
    # rebuilt reliably; whatever rows were read are kept, marked for review.
    line_items_status: Literal["extracted", "uncertain", "not_found", "not_supported", "not_applicable"] = "not_applicable"
    checks: list[Check] = Field(default_factory=list)

    missing_fields: list[str] = Field(default_factory=list)    # required, not found
    uncertain_fields: list[str] = Field(default_factory=list)  # uncertain / conflict / invalid
    warnings: list[Issue] = Field(default_factory=list)
    review_reasons: list[str] = Field(default_factory=list)
    page_references: list[int] = Field(default_factory=list)

    processing_ms: int = 0
    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())

    def field(self, name: str) -> Optional[ExtractedField]:
        return next((f for f in self.fields if f.name == name), None)
