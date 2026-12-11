"""Layer 3 entry point: ``extract_document(parsed, gating) -> ExtractionResult``.

Never raises. Uses Layer 2's routing: only documents routed to
``extractor.<type>`` are extracted, unless ``force=True`` (then Layer 2's
suggested extractor is used and the result says it was forced).
"""

from __future__ import annotations

import hashlib
import json
import time
import traceback
from pathlib import Path
from typing import Optional

from app.extractor.config import EXTRACTOR_VERSION, ExtractionConfig
from app.extractor.core.page_index import ExactBoxes, PageIndex
from app.extractor.invoice.extractor import Ctx, InvoiceExtractor
from app.extractor.schemas import ExtractionResult
from app.gating.schemas import GatingResult, Issue
from app.parser.schemas import ParsedDocument

EXTRACTORS = {"invoice": InvoiceExtractor}


def document_id(parsed: ParsedDocument) -> str:
    """Same id Layer 2 uses: the file's SHA-256, else a hash of its path."""
    return parsed.sha256 or hashlib.sha256(parsed.file_path.encode("utf-8")).hexdigest()


def _result(parsed: ParsedDocument, gating: GatingResult, status: str, reason: str, **kw) -> ExtractionResult:
    return ExtractionResult(
        extractor_version=EXTRACTOR_VERSION, rules_version=gating.rules_version,
        document_id=document_id(parsed), file_name=parsed.file_name,
        document_type=gating.detected_document_type, status=status, status_reason=reason,
        gating_status=gating.validation_status, gating_route=gating.routing_target, **kw)


def extract_document(parsed: ParsedDocument, gating: GatingResult, config: Optional[ExtractionConfig] = None,
                     force: bool = False) -> ExtractionResult:
    cfg = config or ExtractionConfig()
    started = time.perf_counter()
    try:
        result = _extract(parsed, gating, cfg, force)
    except Exception as exc:  # noqa: BLE001 - never raise: report the failure in the result
        tb = traceback.extract_tb(exc.__traceback__)[-1]
        try:
            result = _result(parsed, gating, "failed",
                             f"extractor error: {type(exc).__name__}: {exc} ({Path(tb.filename).name}:{tb.lineno})")
        except Exception:  # noqa: BLE001 - even the inputs are unusable
            result = ExtractionResult(extractor_version=EXTRACTOR_VERSION, rules_version="unknown",
                                      document_id=str(getattr(parsed, "sha256", "") or ""),
                                      file_name=str(getattr(parsed, "file_name", "")), document_type="unknown",
                                      status="failed", status_reason=f"invalid input: {type(exc).__name__}: {exc}",
                                      gating_status="unknown", gating_route="unknown")
    result.processing_ms = int((time.perf_counter() - started) * 1000)
    return result


def _extract(parsed: ParsedDocument, gating: GatingResult, cfg: ExtractionConfig, force: bool) -> ExtractionResult:
    if document_id(parsed) != gating.document_id:
        return _result(parsed, gating, "failed",
                       "the gating result belongs to a different document (document_id mismatch)")
    route = gating.routing_target
    warnings: list[Issue] = []
    forced = False
    if route.startswith("extractor."):
        name = route.split(".", 1)[1]
    elif route == "rejected":
        return _result(parsed, gating, "skipped", "Layer 2 rejected the document: " +
                       ("; ".join(gating.review_reasons) or gating.validation_status))
    elif force and gating.suggested_extractor:
        name = gating.suggested_extractor.split(".", 1)[-1]
        forced = True
        warnings.append(Issue(code="forced_extraction", severity="warning",
                              message=f"Layer 2 routed this document to '{route}'; extraction was forced with "
                                      f"the '{name}' extractor. Review every value."))
    else:
        reasons = "; ".join(gating.review_reasons) or route
        return _result(parsed, gating, "skipped", f"Layer 2 routed the document to {route} ({reasons}). "
                                                  "Use force=True to extract anyway.")
    if name not in EXTRACTORS:
        return _result(parsed, gating, "skipped", f"no extractor for '{name}' yet", forced=forced, warnings=warnings)

    pages = [PageIndex(p) for p in parsed.pages if p.text.strip()]
    boxes = ExactBoxes(parsed, cfg.exact_bboxes)
    try:
        fields, items, items_status, checks, issues = EXTRACTORS[name]().extract(Ctx(pages, boxes, cfg))
    finally:
        boxes.close()

    warnings += issues
    missing = [f.name for f in fields if f.required and f.status == "missing"]
    uncertain = [f.name for f in fields if f.status in ("uncertain", "conflict", "invalid")]
    reasons: list[str] = []
    if forced:
        reasons.append("extraction was forced although Layer 2 did not route the document to an extractor")
    if missing:
        reasons.append(f"required fields not found: {', '.join(missing)}")
    req_unsure = [n for n in uncertain if any(f.name == n and f.required for f in fields)]
    if req_unsure:
        reasons.append(f"required fields need review: {', '.join(req_unsure)}")
    for c in checks:
        if c.passed is False and c.severity == "error":
            reasons.append(f"check failed: {c.description} ({c.message})")
    bad_rows = [i.index for i in items if i.status != "ok"]
    soft = [n for n in uncertain if n not in req_unsure]
    soft += [f"check '{c.description}'" for c in checks if c.passed is False and c.severity != "error"]
    if bad_rows:
        soft.append(f"line items {bad_rows}")
    if items_status == "uncertain":
        soft.append("line-item table (could not be rebuilt reliably)")
    for c in checks:
        if c.passed is False and c.severity != "error":
            warnings.append(Issue(code=c.code, severity="warning", message=c.message))

    if reasons:
        status, reason = "needs_review", "; ".join(reasons)
    elif soft or any(w.severity == "warning" for w in warnings):
        status = "complete_with_warnings"
        reason = "all required fields found; review: " + ", ".join(soft) if soft else "see warnings"
    else:
        status, reason = "complete", "all required fields found and every check that could run passed"

    pages_used = sorted({f.source.page_number for f in fields if f.source} | {i.page_number for i in items})
    return _result(parsed, gating, status, reason, extractor=name, forced=forced, fields=fields,
                   line_items=items, line_items_status=items_status, checks=checks, missing_fields=missing,
                   uncertain_fields=uncertain, warnings=warnings, review_reasons=reasons, page_references=pages_used)


def save_extraction_result(result: ExtractionResult, out_dir: Path) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{Path(result.file_name).stem}.extraction.json"
    out.write_text(json.dumps(result.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    return out
