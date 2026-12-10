"""Layer 2 entry point: ``gate_document(ParsedDocument) -> GatingResult``.

Status decision (most severe issue wins):
  critical issue                       -> rejected      -> route "rejected"
  error issue, or quality < threshold  -> needs_review  -> route "manual_review"
  warning issue                        -> valid_with_warnings -> "extractor.<type>"
  nothing above                        -> valid         -> "extractor.<type>"
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Optional

from app.gating.classifier import classify, detect_page_titles
from app.gating.config import RULES_VERSION, GatingConfig
from app.gating.quality import assess_quality
from app.gating.schemas import GatingResult, Issue
from app.gating.validators import validate_fields
from app.parser.schemas import ParsedDocument

_SEVERITY_ORDER = {"critical": 0, "error": 1, "warning": 2, "info": 3}


def gate_document(parsed: ParsedDocument, config: Optional[GatingConfig] = None) -> GatingResult:
    cfg = config or GatingConfig()

    cls = classify(parsed, cfg)
    doc_type = cls.document_type
    fields = validate_fields(parsed, doc_type)
    quality, issues = assess_quality(parsed, doc_type, fields, cfg)
    rejected = any(i.severity == "critical" for i in issues)

    page_titles = detect_page_titles(parsed, cfg)
    title_types = {t for t, _ in page_titles}
    if not rejected and len(title_types) > 1:
        listing = "; ".join(f"page {e.page_number}: {t} ('{e.matched_text}')" for t, e in page_titles)
        issues.append(Issue(
            code="multiple_documents_suspected", severity="error",
            pages=sorted({e.page_number for _, e in page_titles}),
            message=f"Different document titles on different pages ({listing}). The file may contain "
                    f"more than one document; split it before extraction."))

    if not rejected:
        if cls.is_ambiguous:
            issues.append(Issue(code="ambiguous_document_type", severity="error", message=cls.explanation))
        elif doc_type == "unknown":
            issues.append(Issue(code="unknown_document_type", severity="error", message=cls.explanation))
        elif cls.label == "low":
            issues.append(Issue(code="low_classification_confidence", severity="error",
                                message=f"Classified as {doc_type} with low confidence "
                                        f"({cls.confidence:.2f}). {cls.explanation}"))

    issues.sort(key=lambda i: _SEVERITY_ORDER[i.severity])
    review_reasons = [i.message for i in issues if i.severity == "error"]

    if rejected:
        status = "rejected"
    elif review_reasons or quality < cfg.review_below_quality:
        status = "needs_review"
        if quality < cfg.review_below_quality:
            review_reasons.append(f"Quality score {quality} is below {cfg.review_below_quality}.")
    elif any(i.severity == "warning" for i in issues):
        status = "valid_with_warnings"
    else:
        status = "valid"

    extractor = f"extractor.{doc_type}" if doc_type != "unknown" else None
    routing = {"rejected": "rejected", "needs_review": "manual_review"}.get(status, extractor)

    if parsed.sha256:
        doc_id, id_source = parsed.sha256, "sha256"
    else:
        doc_id = hashlib.sha256(parsed.file_path.encode("utf-8")).hexdigest()
        id_source = "file_path_hash"

    evidence_pages = {e.page_number for e in cls.evidence}
    evidence_pages |= {e.page_number for f in fields for e in f.evidence}

    return GatingResult(
        rules_version=RULES_VERSION,
        document_id=doc_id,
        document_id_source=id_source,
        file_name=parsed.file_name,
        parse_status=parsed.status,
        detected_document_type=doc_type,
        classification_confidence=cls.confidence,
        classification_confidence_label=cls.label,
        classification_score=cls.best_score,
        is_ambiguous=cls.is_ambiguous,
        candidate_types=cls.candidates,
        classification_evidence=cls.evidence,
        classification_explanation=cls.explanation,
        quality_score=quality,
        validation_status=status,
        field_checks=fields,
        missing_fields=[f.name for f in fields if f.required and not f.found],
        missing_optional_fields=[f.name for f in fields if not f.required and not f.found],
        warnings=issues,
        routing_target=routing,
        suggested_extractor=extractor,
        requires_manual_review=status == "needs_review",
        review_reasons=review_reasons,
        page_titles=[e for _, e in page_titles],
        page_references=sorted(evidence_pages),
        pages_total=parsed.page_count,
    )


def gate_file(path: str | Path, parse_options=None, config: Optional[GatingConfig] = None):
    """Convenience: run Layer 1 then Layer 2. Returns (ParsedDocument, GatingResult)."""
    from app.parser import parse_document

    parsed = parse_document(path, parse_options)
    return parsed, gate_document(parsed, config)


def save_gating_result(result: GatingResult, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{Path(result.file_name).stem}.gating.json"
    out.write_text(json.dumps(result.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    return out
