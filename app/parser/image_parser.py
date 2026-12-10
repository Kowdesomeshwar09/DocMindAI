"""Image parsing (PNG, JPEG, TIFF incl. multi-page, BMP, WEBP) via OCR."""

from __future__ import annotations

import time
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps, ImageSequence

from app.parser import ocr_engine
from app.parser.options import ParseOptions
from app.parser.schemas import PageResult, ParsedDocument, TextBlock

MIN_SIDE_PX = 16


def parse_image(path: Path, result: ParsedDocument, opts: ParseOptions) -> None:
    try:
        img = Image.open(path)
        img.load()
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"Could not open image (corrupted or unsupported): {exc}") from exc

    with img:
        n_frames = getattr(img, "n_frames", 1)
        result.page_count = n_frames
        n = n_frames if opts.max_pages is None else min(n_frames, opts.max_pages)
        if n < n_frames:
            result.warnings.append(f"Only the first {n} of {n_frames} frames were parsed (max_pages)")

        for i, frame in enumerate(ImageSequence.Iterator(img)):
            if i >= n:
                break
            t0 = time.perf_counter()
            try:
                pr = _parse_frame(frame, i + 1, opts)
            except Exception as exc:  # noqa: BLE001
                pr = PageResult(page_number=i + 1, width=frame.width, height=frame.height,
                                unit="px", method="error", error=f"{type(exc).__name__}: {exc}")
            pr.processing_ms = round((time.perf_counter() - t0) * 1000)
            result.pages.append(pr)


def _parse_frame(frame: Image.Image, page_number: int, opts: ParseOptions) -> PageResult:
    rgb = _to_rgb(ImageOps.exif_transpose(frame))
    w, h = rgb.size
    pr = PageResult(page_number=page_number, width=w, height=h, unit="px",
                    method="ocr", image_coverage=1.0)
    if min(w, h) < MIN_SIDE_PX:
        pr.method = "error"
        pr.error = f"Image too small to OCR ({w}x{h} px)"
        return pr
    if not opts.enable_ocr:
        pr.method = "skipped"
        pr.warnings.append("Image needs OCR but OCR is disabled")
        return pr

    lines = ocr_engine.ocr_rgb_image(np.asarray(rgb))
    pr.ocr_applied = True
    if not lines:
        pr.method = "empty"
        return pr
    pr.blocks = [
        TextBlock(reading_order=k, text=l.text, source="ocr", confidence=round(l.confidence, 4),
                  bbox=tuple(round(v, 1) for v in l.bbox))
        for k, l in enumerate(lines)
    ]
    pr.text = ocr_engine.lines_to_text(lines)
    pr.char_count = len(pr.text)
    pr.ocr_mean_confidence = round(sum(l.confidence for l in lines) / len(lines), 4)
    if pr.ocr_mean_confidence < opts.low_confidence:
        pr.warnings.append(f"Low OCR confidence ({pr.ocr_mean_confidence:.2f})")
    return pr


def _to_rgb(img: Image.Image) -> Image.Image:
    """Convert to RGB, flattening any transparency onto white (so dark text
    on a transparent background doesn't become dark-on-black)."""
    if img.mode in ("RGBA", "LA") or (img.mode == "P" and "transparency" in img.info):
        rgba = img.convert("RGBA")
        bg = Image.new("RGB", rgba.size, "white")
        bg.paste(rgba, mask=rgba.getchannel("A"))
        return bg
    return img.convert("RGB")
