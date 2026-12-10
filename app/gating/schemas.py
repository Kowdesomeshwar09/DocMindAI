"""Layer 2 output schema: ``GatingResult``.

Layer 2 reads a Layer 1 ``ParsedDocument`` and answers:
  * What kind of document is this, and how sure are we (with evidence)?
  * Is it readable and complete enough to extract from?
  * Where should it go next (an extractor, manual review, or rejection)?

It never extracts field VALUES (that is Layer 3). It only checks whether
expected content is present and points to where it was found.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal, Optional

from pydantic import BaseModel, Field

from app.parser.schemas import BBox

GATING_SCHEMA_VERSION = "1.0"

DocumentType = Literal[
    "invoice", "purchase_order", "contract", "resume", "technical_document", "unknown"
]
KNOWN_TYPES: tuple[str, ...] = (
    "invoice", "purchase_order", "contract", "resume", "technical_document"
)
ValidationStatus = Literal["valid", "valid_with_warnings", "needs_review", "rejected"]
Severity = Literal["info", "warning", "error", "critical"]
ConfidenceLabel = Literal["high", "medium", "low", "none"]


class Evidence(BaseModel):
    """A piece of text that was actually found in the parsed document.

    ``matched_text`` is always an exact substring of the text of page
    ``page_number``; nothing here is generated or paraphrased.
    """

    rule_id: str
    description: str
    page_number: int
    matched_text: str
    weight: Optional[float] = None  # classification points this hit contributed
    bbox: Optional[BBox] = None  # block location, when the match is inside one block
    source: Optional[Literal["native", "ocr"]] = None
    ocr_confidence: Optional[float] = None


class TypeScore(BaseModel):
    document_type: str
    score: float  # sum of rule points
    evidence: list[Evidence] = Field(default_factory=list)


class FieldCheck(BaseModel):
    """Presence check for one expected piece of content (not extraction)."""

    name: str
    required: bool
    found: bool
    description: str
    evidence: list[Evidence] = Field(default_factory=list)
    note: Optional[str] = None  # e.g. "heuristic" caveats


class Issue(BaseModel):
    code: str
    severity: Severity
    message: str
    pages: list[int] = Field(default_factory=list)
    deduction: int = 0  # quality points removed by this issue


class GatingResult(BaseModel):
    schema_version: str = GATING_SCHEMA_VERSION
    rules_version: str
    document_id: str  # SHA-256 of the file (from Layer 1)
    document_id_source: Literal["sha256", "file_path_hash"] = "sha256"
    file_name: str
    parse_status: str  # Layer 1 status: ok / partial / failed

    # Classification
    detected_document_type: DocumentType
    classification_confidence: float  # 0..1, formula in classifier.py
    classification_confidence_label: ConfidenceLabel
    classification_score: float  # rule points of the winning type
    is_ambiguous: bool = False
    candidate_types: list[TypeScore] = Field(default_factory=list)  # all types with score > 0, best first
    classification_evidence: list[Evidence] = Field(default_factory=list)
    classification_explanation: str = ""

    # Quality + validation
    quality_score: int  # 0..100
    validation_status: ValidationStatus
    field_checks: list[FieldCheck] = Field(default_factory=list)
    missing_fields: list[str] = Field(default_factory=list)  # required, not found
    missing_optional_fields: list[str] = Field(default_factory=list)
    warnings: list[Issue] = Field(default_factory=list)  # every issue, most severe first

    # Routing
    routing_target: str  # "extractor.<type>" | "manual_review" | "rejected"
    suggested_extractor: Optional[str] = None  # best guess even when routed to review
    requires_manual_review: bool = False
    review_reasons: list[str] = Field(default_factory=list)

    # Document titles found at the top of each page (multi-document check)
    page_titles: list[Evidence] = Field(default_factory=list)

    # Where the evidence came from
    page_references: list[int] = Field(default_factory=list)
    pages_total: int = 0

    created_at: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())
