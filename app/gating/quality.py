"""Document quality checks and the 0-100 quality score.

The score starts at 100 and each issue removes a fixed number of points
(see the deduct_* values in config.py). A "critical" issue means there is
nothing usable to extract from, and the score becomes 0.

Severity meaning (used by gate.py):
  critical -> rejected
  error    -> needs_review
  warning  -> valid_with_warnings
  info     -> no effect on status
"""

from __future__ import annotations

from app.gating.config import GatingConfig
from app.gating.schemas import FieldCheck, Issue
from app.gating.text_utils import visible_chars
from app.parser.schemas import ParsedDocument


def assess_quality(doc: ParsedDocument, doc_type: str, fields: list[FieldCheck],
                   cfg: GatingConfig) -> tuple[int, list[Issue]]:
    issues: list[Issue] = []
    add = issues.append

    # ---- Layer 1 failed / nothing usable -------------------------------
    if doc.status == "failed":
        reason = "; ".join(doc.errors) or "no page could be read"
        add(Issue(code="parse_failed", severity="critical",
                  message=f"Layer 1 could not parse the document: {reason}"))
        return 0, issues

    all_text = "\n".join(p.text for p in doc.pages)
    total_visible = visible_chars(all_text)
    if total_visible < cfg.min_meaningful_chars:
        pages = [p.page_number for p in doc.pages]
        if any(p.ocr_applied for p in doc.pages):
            confs = [p.ocr_mean_confidence for p in doc.pages if p.ocr_mean_confidence is not None]
            conf_txt = f" (mean confidence {sum(confs) / len(confs):.2f})" if confs else ""
            add(Issue(code="unreadable_scan", severity="critical", pages=pages,
                      message=f"The pages are images, but OCR read only {total_visible} characters{conf_txt}. "
                              f"The scan is blank or too poor to read: rescan in focus at 300 DPI."))
        else:
            add(Issue(code="empty_document", severity="critical", pages=pages,
                      message=f"Document has only {total_visible} visible characters; nothing to process."))
        return 0, issues

    alnum = sum(1 for c in all_text if c.isalnum())
    alnum_ratio = alnum / total_visible
    if alnum_ratio < cfg.min_alnum_ratio:
        add(Issue(code="unreadable_text", severity="error", deduction=cfg.deduct_unreadable,
                  message=f"Only {alnum_ratio:.0%} of characters are letters or digits; text may be garbage."))

    # ---- page-level problems -------------------------------------------
    bad = [p.page_number for p in doc.pages if p.method in ("error", "skipped")]
    if bad:
        add(Issue(code="failed_or_skipped_pages", severity="error",
                  deduction=min(cfg.deduct_failed_page * len(bad), cfg.deduct_failed_page_cap),
                  message=f"{len(bad)} page(s) could not be read (error or skipped).", pages=bad))

    blank = [p.page_number for p in doc.pages if p.method == "empty" or (p.method in ("native", "ocr") and not p.text.strip())]
    if blank:
        add(Issue(code="blank_pages", severity="warning",
                  deduction=min(cfg.deduct_blank_page * len(blank), cfg.deduct_blank_page_cap),
                  message=f"{len(blank)} page(s) contain no text.", pages=blank))

    if doc.pages_parsed < doc.page_count:
        add(Issue(code="partially_parsed", severity="warning", deduction=cfg.deduct_partial_parse,
                  message=f"Only {doc.pages_parsed} of {doc.page_count} pages were parsed."))

    # ---- OCR confidence -------------------------------------------------
    ocr_pages = [p for p in doc.pages if p.method == "ocr" and p.blocks]
    if ocr_pages:
        lines = [b for p in ocr_pages for b in p.blocks if b.confidence is not None]
        weights = [max(len(b.text), 1) for b in lines]
        mean = (sum(b.confidence * w for b, w in zip(lines, weights)) / sum(weights)) if lines else None
        low_pages = [p.page_number for p in ocr_pages
                     if p.ocr_mean_confidence is not None and p.ocr_mean_confidence < cfg.ocr_conf_warning]
        if mean is not None and mean < cfg.ocr_conf_error:
            add(Issue(code="ocr_confidence_very_low", severity="error", deduction=cfg.deduct_ocr_error,
                      message=f"Mean OCR confidence {mean:.2f} is below {cfg.ocr_conf_error}; text is unreliable.",
                      pages=low_pages))
        elif mean is not None and mean < cfg.ocr_conf_warning:
            add(Issue(code="ocr_confidence_low", severity="warning", deduction=cfg.deduct_ocr_warning,
                      message=f"Mean OCR confidence {mean:.2f} is below {cfg.ocr_conf_warning}.",
                      pages=low_pages))
        elif low_pages:
            add(Issue(code="ocr_confidence_low_on_some_pages", severity="warning",
                      message=f"OCR confidence is below {cfg.ocr_conf_warning} on some pages.", pages=low_pages))

        weak = [b for b in lines if b.confidence < cfg.low_conf_line]
        if lines and len(weak) / len(lines) > cfg.low_conf_line_ratio:
            weak_pages = sorted({p.page_number for p in ocr_pages
                                 for b in p.blocks if b.confidence is not None and b.confidence < cfg.low_conf_line})
            add(Issue(code="many_low_confidence_lines", severity="warning", deduction=cfg.deduct_low_conf_lines,
                      message=f"{len(weak)} of {len(lines)} OCR lines have confidence below {cfg.low_conf_line}.",
                      pages=weak_pages))

    # ---- length ---------------------------------------------------------
    if total_visible < cfg.short_doc_chars:
        add(Issue(code="suspiciously_short", severity="warning", deduction=cfg.deduct_short_doc,
                  message=f"Document has only {total_visible} visible characters."))
    elif doc_type in cfg.typical_min_chars and total_visible < cfg.typical_min_chars[doc_type]:
        add(Issue(code="short_for_type", severity="warning", deduction=cfg.deduct_short_for_type,
                  message=f"{total_visible} visible characters is shorter than typical for a "
                          f"{doc_type.replace('_', ' ')} ({cfg.typical_min_chars[doc_type]}+)."))

    # ---- expected content (from validators) -----------------------------
    missing_req = [f.name for f in fields if f.required and not f.found]
    if missing_req:
        sev = "error" if len(missing_req) >= cfg.review_if_missing_required else "warning"
        add(Issue(code="missing_required_content", severity=sev,
                  deduction=min(cfg.deduct_missing_required * len(missing_req), cfg.deduct_missing_required_cap),
                  message=f"Expected content not found: {', '.join(missing_req)}."))
    missing_opt = [f.name for f in fields if not f.required and not f.found]
    if missing_opt:
        add(Issue(code="missing_optional_content", severity="info",
                  message=f"Optional content not found: {', '.join(missing_opt)}."))

    # ---- Layer 1 notes ----------------------------------------------------
    for w in doc.warnings:
        if "No readable text" in w:
            continue  # already covered above
        add(Issue(code="parser_warning", severity="info", message=f"Layer 1: {w}"))

    score = max(0, 100 - sum(i.deduction for i in issues))
    return score, issues
