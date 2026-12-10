"""Thin wrapper around the local PaddleOCR pipeline.

* The pipeline is created lazily, once per process, and reused: only one
  OCR model set is ever in memory.
* Input is an RGB numpy image; output is OCR lines in reading order with
  boxes in the image's pixel space.
"""

from __future__ import annotations

import threading
from dataclasses import dataclass

import numpy as np

from app.utils.ocr_config import create_ocr

# Anything larger is downscaled before OCR to bound memory and time.
MAX_OCR_SIDE_PX = 4000

_engine = None
_engine_lock = threading.Lock()


@dataclass
class OcrLine:
    text: str
    confidence: float
    bbox: tuple[float, float, float, float]  # x0, y0, x1, y1 in pixels


def get_engine():
    global _engine
    if _engine is None:
        with _engine_lock:
            if _engine is None:
                _engine = create_ocr()
    return _engine


def engine_loaded() -> bool:
    return _engine is not None


def ocr_rgb_image(rgb: np.ndarray) -> list[OcrLine]:
    """OCR one RGB (H, W, 3) uint8 image. Returns lines in reading order."""
    if rgb.ndim != 3 or rgb.shape[2] != 3:
        raise ValueError(f"expected an RGB image (H, W, 3), got shape {rgb.shape}")
    h, w = rgb.shape[:2]
    scale = 1.0
    if max(h, w) > MAX_OCR_SIDE_PX:
        from PIL import Image

        scale = MAX_OCR_SIDE_PX / max(h, w)
        rgb = np.asarray(
            Image.fromarray(rgb).resize((round(w * scale), round(h * scale)), Image.LANCZOS)
        )

    bgr = np.ascontiguousarray(rgb[:, :, ::-1])  # PaddleOCR expects OpenCV BGR order
    lines: list[OcrLine] = []
    for res in get_engine().predict(bgr):
        for text, score, box in zip(res["rec_texts"], res["rec_scores"], res["rec_boxes"]):
            text = str(text).strip()
            if not text:
                continue
            x0, y0, x1, y1 = (float(v) / scale for v in box)
            lines.append(OcrLine(text, float(score), (x0, y0, x1, y1)))
    return sort_reading_order(lines)


def sort_reading_order(lines: list[OcrLine]) -> list[OcrLine]:
    """Top-to-bottom rows, left-to-right inside a row.

    Lines whose vertical centres are within half a line-height of the
    current row's centre are treated as the same row (handles slightly
    skewed scans and label/value pairs on one line).
    """
    if not lines:
        return []
    ordered = sorted(lines, key=lambda l: ((l.bbox[1] + l.bbox[3]) / 2, l.bbox[0]))
    rows: list[list[OcrLine]] = []
    row_centre = row_height = 0.0
    for line in ordered:
        centre = (line.bbox[1] + line.bbox[3]) / 2
        height = max(line.bbox[3] - line.bbox[1], 1.0)
        if rows and abs(centre - row_centre) <= 0.5 * min(height, row_height):
            rows[-1].append(line)
            n = len(rows[-1])
            row_centre = (row_centre * (n - 1) + centre) / n
            row_height = max(row_height, height)
        else:
            rows.append([line])
            row_centre, row_height = centre, height
    return [l for row in rows for l in sorted(row, key=lambda l: l.bbox[0])]


def lines_to_text(lines: list[OcrLine]) -> str:
    """Join OCR lines: same row -> spaces, new row -> newline."""
    out: list[str] = []
    prev = None
    for line in lines:
        if prev is not None:
            same_row = line.bbox[0] >= prev.bbox[2] - 1 and _v_overlap(prev, line)
            out.append("  " if same_row else "\n")
        out.append(line.text)
        prev = line
    return "".join(out)


def _v_overlap(a: OcrLine, b: OcrLine) -> bool:
    top, bottom = max(a.bbox[1], b.bbox[1]), min(a.bbox[3], b.bbox[3])
    return bottom - top > 0.5 * min(a.bbox[3] - a.bbox[1], b.bbox[3] - b.bbox[1])
