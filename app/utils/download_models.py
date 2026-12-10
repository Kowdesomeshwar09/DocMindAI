"""One-time download of the lightweight PP-OCRv5 mobile models into ./models.

Only model *weights* are downloaded (from PaddleOCR's official model hoster).
No documents or user data are sent anywhere.

Usage:
    python app/utils/download_models.py
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.utils.ocr_config import (  # noqa: E402
    OFFICIAL_MODELS_DIR,
    REQUIRED_MODELS,
    configure_paddle_env,
    model_dir,
    model_is_present,
)


def _dir_size_mb(path: Path) -> float:
    return sum(f.stat().st_size for f in path.rglob("*") if f.is_file()) / 1024**2


def main() -> int:
    configure_paddle_env(allow_download=True)
    from paddlex.inference.utils.official_models import official_models

    failed = False
    for name in REQUIRED_MODELS:
        if model_is_present(name):
            print(f"[SKIP] {name} already present")
        else:
            print(f"[....] downloading {name}")
            try:
                official_models[name]
            except Exception as exc:  # noqa: BLE001
                print(f"[FAIL] {name}: {type(exc).__name__}: {exc}")
                failed = True
                continue
        if model_is_present(name):
            d = model_dir(name)
            print(f"[PASS] {name} -> {d} ({_dir_size_mb(d):.1f} MB)")
        else:
            print(f"[FAIL] {name}: weights not found in {model_dir(name)}")
            failed = True

    print(f"\nModel store: {OFFICIAL_MODELS_DIR}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
