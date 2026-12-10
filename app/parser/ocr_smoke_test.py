"""OCR smoke test: runs the real PP-OCRv5 mobile models on CPU on one image.

Usage:
    python app/parser/ocr_smoke_test.py               # uses/creates sample_documents/ocr_test.png
    python app/parser/ocr_smoke_test.py path\\to.png  # any local image

Writes output/ocr_smoke_test_result.json (+ PaddleOCR's raw JSON and a
visualisation image under output/ocr_smoke_test/).
"""

from __future__ import annotations

import json
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.utils.ocr_config import (  # noqa: E402
    CPU_THREADS,
    DET_MODEL_NAME,
    OUTPUT_DIR,
    REC_MODEL_NAME,
    SAMPLE_DIR,
    configure_paddle_env,
    create_ocr,
)

TEST_IMAGE = SAMPLE_DIR / "ocr_test.png"
EXPECTED_TEXT = "DOCMIND AI OCR TEST"
RESULT_JSON = OUTPUT_DIR / "ocr_smoke_test_result.json"
RAW_DIR = OUTPUT_DIR / "ocr_smoke_test"


def create_test_image(path: Path) -> None:
    from PIL import Image, ImageDraw, ImageFont

    path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGB", (900, 180), "white")
    draw = ImageDraw.Draw(img)
    font = None
    for candidate in ("C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf"):
        if Path(candidate).is_file():
            font = ImageFont.truetype(candidate, 64)
            break
    if font is None:
        font = ImageFont.load_default(size=64)
    draw.text((40, 50), EXPECTED_TEXT, fill="black", font=font)
    img.save(path)


def _normalise(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _rss_mb() -> float | None:
    try:
        import psutil

        return psutil.Process().memory_info().rss / 1024**2
    except Exception:  # noqa: BLE001
        return None


def main() -> int:
    configure_paddle_env(allow_download=False)
    image = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else TEST_IMAGE
    if image == TEST_IMAGE and not TEST_IMAGE.exists():
        create_test_image(TEST_IMAGE)
        print(f"Created test image: {TEST_IMAGE}")
    if not image.is_file():
        print(f"ERROR: image not found: {image}")
        return 1

    print(f"Models: {DET_MODEL_NAME} + {REC_MODEL_NAME} | device=cpu | threads={CPU_THREADS}")
    try:
        t0 = time.perf_counter()
        ocr = create_ocr()
        t_load = time.perf_counter() - t0
        t1 = time.perf_counter()
        results = ocr.predict(str(image))
        t_infer = time.perf_counter() - t1
    except FileNotFoundError as exc:
        print(f"ERROR: {exc}")
        return 1
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR during OCR: {type(exc).__name__}: {exc}")
        return 1

    lines = []
    RAW_DIR.mkdir(parents=True, exist_ok=True)
    for res in results:
        texts = list(res["rec_texts"])
        scores = [float(s) for s in res["rec_scores"]]
        boxes = [list(map(int, b)) for b in res["rec_boxes"]]
        for text, score, box in zip(texts, scores, boxes):
            lines.append({"text": text, "confidence": round(score, 4), "box_xyxy": box})
        try:
            res.save_to_json(str(RAW_DIR))
            res.save_to_img(str(RAW_DIR))
        except Exception as exc:  # noqa: BLE001
            print(f"WARN: could not save raw PaddleOCR output: {exc}")

    full_text = " ".join(l["text"] for l in lines)
    print("\nRecognised text:")
    for l in lines:
        print(f"  {l['text']!r}  (confidence {l['confidence']:.3f})")
    if not lines:
        print("  <nothing recognised>")

    rss = _rss_mb()
    print(f"\nModel load: {t_load:.1f}s | inference: {t_infer:.2f}s"
          + (f" | process RAM: {rss:.0f} MB" if rss else ""))

    is_default_image = image == TEST_IMAGE
    if is_default_image:
        passed = _normalise(EXPECTED_TEXT) in _normalise(full_text)
        check = f"expected {EXPECTED_TEXT!r}"
    else:
        passed = bool(lines)
        check = "at least one text line recognised"

    RESULT_JSON.parent.mkdir(parents=True, exist_ok=True)
    RESULT_JSON.write_text(
        json.dumps(
            {
                "generated_at": datetime.now(timezone.utc).isoformat(),
                "image": str(image),
                "device": "cpu",
                "models": {"detection": DET_MODEL_NAME, "recognition": REC_MODEL_NAME},
                "timing_seconds": {"model_load": round(t_load, 2), "inference": round(t_infer, 2)},
                "process_rss_mb": round(rss) if rss else None,
                "lines": lines,
                "full_text": full_text,
                "check": check,
                "passed": passed,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    print(f"Saved JSON: {RESULT_JSON}")
    print(f"OCR SMOKE TEST: {'PASS' if passed else 'FAIL'} ({check})")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
