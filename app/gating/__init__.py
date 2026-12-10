"""Layer 2 - gating and validation (rule-based, no AI models, no FastAPI).

    from app.parser import parse_document
    from app.gating import gate_document
    result = gate_document(parse_document("sample_documents/invoice.pdf"))
    result.detected_document_type, result.validation_status, result.routing_target
"""

from app.gating.config import RULES_VERSION, GatingConfig
from app.gating.gate import gate_document, gate_file, save_gating_result
from app.gating.schemas import Evidence, FieldCheck, GatingResult, Issue, TypeScore

__all__ = [
    "gate_document",
    "gate_file",
    "save_gating_result",
    "GatingConfig",
    "RULES_VERSION",
    "GatingResult",
    "Evidence",
    "FieldCheck",
    "Issue",
    "TypeScore",
]
