"""DocMind AI environment verification.

Usage (from the project root, with the venv active):
    python app/utils/check_environment.py

Prints PASS / FAIL / WARN per check and exits with code 1 if any
critical check fails.
"""

from __future__ import annotations

import importlib
import platform
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from app.utils.ocr_config import (  # noqa: E402
    MODELS_DIR,
    OFFICIAL_MODELS_DIR,
    REQUIRED_MODELS,
    configure_paddle_env,
    model_dir,
    model_is_present,
)

results: list[tuple[str, str, str, bool]] = []  # (status, name, detail, critical)


def record(ok: bool, name: str, detail: str = "", critical: bool = True) -> None:
    status = "PASS" if ok else ("FAIL" if critical else "WARN")
    results.append((status, name, detail, critical))
    print(f"[{status}] {name}" + (f" -> {detail}" if detail else ""))


def check_import(module: str, label: str, critical: bool = True):
    try:
        mod = importlib.import_module(module)
    except Exception as exc:  # noqa: BLE001
        record(False, f"{label} import", f"{type(exc).__name__}: {exc}", critical)
        return None
    version = getattr(mod, "__version__", None) or getattr(mod, "VersionBind", "")
    record(True, f"{label} import", str(version))
    return mod


def main() -> int:
    print("=" * 64)
    print("DocMind AI - environment check")
    print("=" * 64)

    # 1. Python version
    v = sys.version_info
    record(
        (v.major, v.minor) == (3, 11) and platform.architecture()[0] == "64bit",
        "Python version",
        f"{platform.python_version()} ({platform.architecture()[0]}) at {sys.executable}",
    )
    in_venv = sys.prefix != sys.base_prefix
    record(in_venv, "Running inside virtual environment", sys.prefix, critical=False)

    configure_paddle_env(allow_download=False)

    # 2-3. PaddlePaddle version + device
    paddle = check_import("paddle", "PaddlePaddle")
    if paddle is not None:
        try:
            device = paddle.device.get_device()
            record(device == "cpu", "PaddlePaddle device", device)
            record(
                not paddle.is_compiled_with_cuda(),
                "PaddlePaddle is CPU-only build (no CUDA)",
                f"compiled_with_cuda={paddle.is_compiled_with_cuda()}",
                critical=False,
            )
            x = paddle.to_tensor([[1.0, 2.0], [3.0, 4.0]])
            y = float(paddle.matmul(x, x).sum())
            record(y == 54.0, "PaddlePaddle CPU tensor op", f"matmul sum={y}")
        except Exception as exc:  # noqa: BLE001
            record(False, "PaddlePaddle device", f"{type(exc).__name__}: {exc}")

    # 4-9. Library imports
    check_import("paddleocr", "PaddleOCR")
    check_import("paddlex", "PaddleX (PaddleOCR engine)")
    check_import("pymupdf", "PyMuPDF")
    check_import("pdfplumber", "pdfplumber")
    check_import("PIL", "Pillow")
    check_import("fastapi", "FastAPI")
    pyd = check_import("pydantic", "Pydantic")
    if pyd is not None:
        record(pyd.VERSION.startswith("2."), "Pydantic v2", pyd.VERSION)
    check_import("uvicorn", "Uvicorn", critical=False)
    check_import("multipart", "python-multipart", critical=False)

    # 10. Models directory + OCR weights
    record(MODELS_DIR.is_dir(), "Models directory", str(MODELS_DIR))
    for name in REQUIRED_MODELS:
        record(
            model_is_present(name),
            f"OCR model weights: {name}",
            str(model_dir(name)) if model_is_present(name)
            else f"missing - run python app/utils/download_models.py",
        )

    failed = [r for r in results if r[0] == "FAIL"]
    warned = [r for r in results if r[0] == "WARN"]
    print("-" * 64)
    print(
        f"Summary: {sum(r[0] == 'PASS' for r in results)} passed, "
        f"{len(failed)} failed, {len(warned)} warnings"
    )
    print(f"Model store: {OFFICIAL_MODELS_DIR}")
    if failed:
        print("RESULT: FAIL (critical dependency missing)")
        return 1
    print("RESULT: PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
