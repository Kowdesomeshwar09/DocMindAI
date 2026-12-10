"""PDF parsing: native text layer first, OCR only for pages that need it.

Pages are processed one at a time and every rendered page image is
released before the next page, so memory stays flat on long PDFs.
"""

from __future__ import annotations

import time
import unicodedata
from pathlib import Path

import numpy as np
import pymupdf

from app.parser import ocr_engine
from app.parser.options import ParseOptions
from app.parser.schemas import PageResult, ParsedDocument, TextBlock
from app.parser.table_extractor import open_plumber, extract_tables

pymupdf.TOOLS.mupdf_display_errors(False)  # collected into warnings instead


def parse_pdf(path: Path, result: ParsedDocument, opts: ParseOptions) -> None:
    pymupdf.TOOLS.mupdf_warnings(reset=True)
    try:
        doc = pymupdf.open(path)
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Could not open PDF (corrupted or not a PDF): {exc}") from exc

    with doc:
        if doc.needs_pass and not doc.authenticate(""):
            raise ValueError("PDF is password-protected")
        if doc.is_repaired:
            result.warnings.append("PDF structure was damaged and repaired by MuPDF")
        result.page_count = doc.page_count
        result.metadata = {k: str(v) for k, v in (doc.metadata or {}).items() if v}
        if doc.page_count == 0:
            raise ValueError("PDF has no pages")

        n = doc.page_count if opts.max_pages is None else min(doc.page_count, opts.max_pages)
        if n < doc.page_count:
            result.warnings.append(f"Only the first {n} of {doc.page_count} pages were parsed (max_pages)")

        plumber = open_plumber(path, result) if opts.enable_tables else None
        try:
            for i in range(n):
                t0 = time.perf_counter()
                try:
                    page_result = _parse_page(doc[i], i + 1, opts)
                except Exception as exc:  # noqa: BLE001
                    rect = doc[i].rect
                    page_result = PageResult(
                        page_number=i + 1, width=rect.width, height=rect.height, unit="pt",
                        method="error", error=f"{type(exc).__name__}: {exc}",
                    )
                if plumber is not None and page_result.method == "native":
                    page_result.tables = extract_tables(plumber, i, page_result)
                page_result.processing_ms = round((time.perf_counter() - t0) * 1000)
                result.pages.append(page_result)
        finally:
            if plumber is not None:
                plumber.close()

    mupdf_msgs = pymupdf.TOOLS.mupdf_warnings(reset=True)
    if mupdf_msgs:
        lines = mupdf_msgs.splitlines()
        result.warnings.append("MuPDF: " + "; ".join(lines[:5]) + (" ..." if len(lines) > 5 else ""))


def _parse_page(page: pymupdf.Page, page_number: int, opts: ParseOptions) -> PageResult:
    rect = page.rect
    pr = PageResult(page_number=page_number, width=round(rect.width, 2),
                    height=round(rect.height, 2), unit="pt", method="native")

    raw = page.get_text("blocks", sort=True)
    native = [b for b in raw if b[6] == 0 and b[4].strip()]
    native_text = "\n".join(b[4].strip() for b in native)
    pr.native_char_count = _visible_chars(native_text)
    pr.image_coverage = _image_coverage(page)

    reason = _ocr_reason(native_text, pr.native_char_count, pr.image_coverage, opts)

    if reason is None:
        _fill_native(pr, native)
        return pr

    if not opts.enable_ocr:
        if native:
            _fill_native(pr, native)
            pr.warnings.append(f"Needs OCR ({reason}) but OCR is disabled; native text kept")
        else:
            pr.method = "skipped"
            pr.warnings.append(f"Needs OCR ({reason}) but OCR is disabled")
        return pr

    try:
        lines, zoom = _ocr_page(page, opts)
        pr.ocr_applied = True
    except Exception as exc:  # noqa: BLE001
        if native:
            _fill_native(pr, native)
            pr.warnings.append(f"OCR failed, native text kept: {type(exc).__name__}: {exc}")
            return pr
        raise

    if not lines:
        if native:
            _fill_native(pr, native)
            pr.warnings.append(f"OCR found no text ({reason}); native text kept")
        else:
            pr.method = "empty"
        return pr

    pr.method = "ocr"
    pr.warnings.append(f"OCR used: {reason}")
    pr.blocks = [
        TextBlock(
            reading_order=k, text=l.text, source="ocr", confidence=round(l.confidence, 4),
            bbox=tuple(round(v / zoom, 2) for v in l.bbox),
        )
        for k, l in enumerate(lines)
    ]
    pr.text = ocr_engine.lines_to_text(lines)
    pr.char_count = len(pr.text)
    pr.ocr_mean_confidence = round(sum(l.confidence for l in lines) / len(lines), 4)
    if pr.ocr_mean_confidence < opts.low_confidence:
        pr.warnings.append(f"Low OCR confidence ({pr.ocr_mean_confidence:.2f})")
    return pr


def _fill_native(pr: PageResult, native: list) -> None:
    pr.method = "native" if native else "empty"
    pr.blocks = [
        TextBlock(reading_order=k, text=b[4].strip(), source="native",
                  bbox=(round(b[0], 2), round(b[1], 2), round(b[2], 2), round(b[3], 2)))
        for k, b in enumerate(native)
    ]
    pr.text = "\n".join(b.text for b in pr.blocks)
    pr.char_count = len(pr.text)


def _ocr_reason(text: str, visible: int, coverage: float, opts: ParseOptions) -> str | None:
    if visible < opts.min_native_chars:
        return "no native text layer" if visible == 0 else f"only {visible} native characters"
    garbled = _garbled_ratio(text)
    if garbled > opts.garbled_ratio:
        return f"native text looks garbled ({garbled:.0%} unreadable characters)"
    if coverage >= opts.scanned_image_coverage and visible < opts.scanned_max_native_chars:
        return f"page is mostly an image ({coverage:.0%} coverage) with little native text"
    return None


def _ocr_page(page: pymupdf.Page, opts: ParseOptions):
    rect = page.rect
    zoom = opts.ocr_dpi / 72
    zoom = min(zoom, ocr_engine.MAX_OCR_SIDE_PX / max(rect.width, rect.height, 1))
    pix = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), colorspace=pymupdf.csRGB, alpha=False)
    try:
        arr = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.stride)
        rgb = arr[:, : pix.width * 3].reshape(pix.height, pix.width, 3)
        return ocr_engine.ocr_rgb_image(rgb), zoom
    finally:
        del pix


def _visible_chars(text: str) -> int:
    return sum(1 for c in text if not c.isspace())


def _garbled_ratio(text: str) -> float:
    visible = [c for c in text if not c.isspace()]
    if not visible:
        return 0.0
    bad = sum(1 for c in visible if c == "�" or unicodedata.category(c) in ("Co", "Cc", "Cn"))
    bad += 5 * text.count("(cid:")  # unmapped glyph ids leaked as text
    return min(bad / len(visible), 1.0)


def _image_coverage(page: pymupdf.Page) -> float:
    page_rect = page.rect
    area = page_rect.width * page_rect.height
    if area <= 0:
        return 0.0
    covered = 0.0
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) & page_rect
        if not r.is_empty:
            covered += r.width * r.height
    return round(min(covered / area, 1.0), 3)
