"""Collect candidate readings for a field and choose between them.

Confidence is a formula, and every step is written to
``confidence_factors``:
  1. base value for the extraction method (ExtractionConfig.method_confidence)
  2. x the OCR confidence of the source line (OCR pages only)
  3. independent methods that read the SAME value are combined:
     1 - (1 - a) x (1 - b)   (capped at 0.99)
Two DIFFERENT values whose confidence is within ``conflict_margin`` ->
status "conflict" and value None: the reviewer picks, we don't guess.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional

from app.extractor.config import ExtractionConfig
from app.extractor.schemas import Candidate, ExtractedField, Value, ValueType
from app.gating.schemas import Evidence

METHOD_LABEL = {
    "table": "table cell",
    "ocr_table": "table cell rebuilt from OCR boxes",
    "label_same_line": "label with value on the same line",
    "label_next_line": "label with value on the next line",
    "label_generic": "generic label chosen by position",
    "signature": "'for <name>' signature line",
    "payable_to": "'payable to <name>' line",
    "pattern": "value pattern without a label",
    "letterhead": "top of page 1 (letterhead)",
    "computed": "computed from other fields",
}


@dataclass(frozen=True)
class FieldSpec:
    name: str
    description: str
    required: bool = False
    value_type: ValueType = "text"


@dataclass
class Cand:
    value: Value
    raw: str
    method: str
    confidence: float
    evidence: Evidence
    precision: Optional[str]
    order: tuple[int, int]  # (page, offset): earlier wins ties
    factors: list[str] = field(default_factory=list)
    provenance: str = "extracted"
    note: Optional[str] = None
    anchor: Optional[tuple[int, int]] = None  # (page, label position) of a summary line, e.g. "Total"


def new_cand(cfg: ExtractionConfig, method: str, value: Value, raw: str, evidence: Evidence,
             precision: Optional[str], order: tuple[int, int], *, adjust: float = 0.0,
             adjust_reason: str = "", provenance: Optional[str] = None, note: Optional[str] = None) -> Cand:
    base = cfg.method_confidence[method]
    factors = [f"{METHOD_LABEL[method]}: {base:.2f}"]
    conf = base
    if adjust:
        conf = max(0.0, min(conf + adjust, 0.99))
        factors.append(f"{adjust:+.2f} {adjust_reason}")
    if evidence.source == "ocr" and evidence.ocr_confidence is not None:
        conf *= evidence.ocr_confidence
        factors.append(f"x OCR confidence {evidence.ocr_confidence:.2f}")
    if provenance is None:
        provenance = "extracted" if str(value) == raw.strip() else "normalized"
    return Cand(value, raw.strip(), method, round(conf, 4), evidence, precision, order, factors, provenance, note)


def _key(v: Value) -> str:
    if isinstance(v, float):
        return f"{v:.2f}"
    return " ".join(str(v).casefold().replace(",", " ").split())


def missing(spec: FieldSpec, note: Optional[str] = None) -> ExtractedField:
    return ExtractedField(name=spec.name, description=spec.description, required=spec.required,
                          value_type=spec.value_type, status="missing", note=note)


def _as_candidate(c: Cand) -> Candidate:
    return Candidate(value=c.value, raw_value=c.raw, method=c.method, confidence=c.confidence, source=c.evidence)


def resolve(spec: FieldSpec, cands: list[Cand], cfg: ExtractionConfig) -> ExtractedField:
    if not cands:
        return missing(spec)

    groups: dict[str, list[Cand]] = {}
    for c in cands:
        groups.setdefault(_key(c.value), []).append(c)

    scored = []
    for key, group in groups.items():
        group.sort(key=lambda c: (-c.confidence, c.order))
        best_per_method: dict[str, Cand] = {}
        for c in group:
            best_per_method.setdefault(c.method, c)
        lead = group[0]
        conf, factors = lead.confidence, list(lead.factors)
        for other in list(best_per_method.values())[1:]:
            combined = min(1 - (1 - conf) * (1 - other.confidence), 0.99)
            factors.append(f"also read by {METHOD_LABEL[other.method]} ({other.confidence:.2f}): "
                           f"1-(1-{conf:.2f})x(1-{other.confidence:.2f}) = {combined:.2f}")
            conf = combined
        scored.append((round(conf, 4), lead.order, lead, factors))
    scored.sort(key=lambda s: (-s[0], s[1]))

    conf, _, best, factors = scored[0]
    rivals = [s for s in scored[1:] if s[0] >= conf - cfg.conflict_margin]
    alternatives = [_as_candidate(s[2]) for s in scored[1:4]]

    if rivals:
        values = ", ".join(repr(s[2].raw) for s in [scored[0], *rivals])
        return ExtractedField(
            name=spec.name, description=spec.description, required=spec.required, value_type=spec.value_type,
            status="conflict", confidence=conf, confidence_factors=factors,
            alternatives=[_as_candidate(best), *alternatives],
            note=f"Different values with similar confidence: {values}. Not choosing one.")

    return ExtractedField(
        name=spec.name, description=spec.description, required=spec.required, value_type=spec.value_type,
        status="found" if conf >= cfg.found_threshold else "uncertain",
        value=best.value, raw_value=best.raw, provenance=best.provenance, method=best.method,
        confidence=conf, confidence_factors=factors, source=best.evidence, bbox_precision=best.precision,
        alternatives=alternatives, note=best.note)


def flag(f: ExtractedField, level: str, message: str, cfg: ExtractionConfig) -> None:
    """Attach a validation message. 'warning' lowers confidence (and may make
    the field uncertain); 'invalid' marks the value as wrong."""
    f.validation.messages.append(message)
    if level == "invalid":
        f.validation.status = "invalid"
        f.status = "invalid"
    elif level == "warning":
        if f.validation.status != "invalid":
            f.validation.status = "warning"
        if f.status == "found":
            f.confidence = round(max(f.confidence - cfg.format_warning_penalty, 0.0), 4)
            f.confidence_factors.append(f"-{cfg.format_warning_penalty:.2f} {message}")
            if f.confidence < cfg.found_threshold:
                f.status = "uncertain"
    elif f.validation.status == "not_checked":
        f.validation.status = "valid"
