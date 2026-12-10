"""Layer 3 - field extraction (rule-based, explainable, no AI models).

    from app.parser import parse_document
    from app.gating import gate_document
    from app.extractor import extract_document
    parsed = parse_document("invoice.pdf")
    result = extract_document(parsed, gate_document(parsed))
    result.status, result.field("grand_total").value
"""

from app.extractor.config import EXTRACTOR_VERSION, ExtractionConfig
from app.extractor.extract import extract_document, save_extraction_result
from app.extractor.schemas import Check, ExtractedField, ExtractionResult, LineItem

__all__ = [
    "extract_document",
    "save_extraction_result",
    "ExtractionConfig",
    "EXTRACTOR_VERSION",
    "ExtractionResult",
    "ExtractedField",
    "LineItem",
    "Check",
]
