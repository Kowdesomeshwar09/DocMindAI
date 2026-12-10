"""Central, local-only PaddleOCR configuration for DocMind AI.

Import this module (and call ``configure_paddle_env()``) BEFORE importing
``paddleocr`` or ``paddlex``: PaddleX reads its cache location from the
environment at import time.

Design choices for an 8 GB, CPU-only machine:
  * PP-OCRv5 *mobile* detection + recognition models only (small, fast).
  * Document orientation, UVDoc unwarping and text-line orientation models
    are disabled, so only two models are ever loaded into memory.
  * All weights live in  <project>/models/paddlex/official_models/<name>.
  * Once the weights exist locally, OCR loads them from their directories
    and the model-hoster connectivity check is skipped -> fully offline.
"""

from __future__ import annotations

import os
import warnings
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parents[2]
MODELS_DIR = PROJECT_ROOT / "models"
PADDLEX_HOME = MODELS_DIR / "paddlex"
OFFICIAL_MODELS_DIR = PADDLEX_HOME / "official_models"
OUTPUT_DIR = PROJECT_ROOT / "output"
SAMPLE_DIR = PROJECT_ROOT / "sample_documents"

DET_MODEL_NAME = "PP-OCRv5_mobile_det"
REC_MODEL_NAME = "PP-OCRv5_mobile_rec"
REQUIRED_MODELS = (DET_MODEL_NAME, REC_MODEL_NAME)

# i3-1115G4: 2 cores / 4 threads. Leave headroom for Windows.
CPU_THREADS = 4

# Files a usable Paddle inference model directory must contain.
_MODEL_CONFIG_FILE = "inference.yml"
_MODEL_WEIGHTS_FILE = "inference.pdiparams"


def model_dir(name: str) -> Path:
    return OFFICIAL_MODELS_DIR / name


def model_is_present(name: str) -> bool:
    d = model_dir(name)
    return (d / _MODEL_CONFIG_FILE).is_file() and (d / _MODEL_WEIGHTS_FILE).is_file()


def models_present() -> bool:
    return all(model_is_present(n) for n in REQUIRED_MODELS)


def configure_paddle_env(allow_download: bool = False) -> None:
    """Point PaddleX at the project-local model store.

    allow_download=False (default) also disables the network connectivity
    check, so normal runs never contact a model hoster.
    """
    PADDLEX_HOME.mkdir(parents=True, exist_ok=True)
    os.environ["PADDLE_PDX_CACHE_HOME"] = str(PADDLEX_HOME)
    if not allow_download:
        os.environ["PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK"] = "True"
    # Paddle prints a harmless warning on Windows when ccache is absent.
    warnings.filterwarnings("ignore", message=r".*No ccache found.*")


def create_ocr():
    """Build a lightweight CPU PaddleOCR pipeline from the local model dirs."""
    if not models_present():
        missing = [n for n in REQUIRED_MODELS if not model_is_present(n)]
        raise FileNotFoundError(
            f"OCR model weights missing: {missing}. "
            f"Run:  python app/utils/download_models.py"
        )
    configure_paddle_env(allow_download=False)
    from paddleocr import PaddleOCR  # imported late on purpose

    return PaddleOCR(
        text_detection_model_name=DET_MODEL_NAME,
        text_detection_model_dir=str(model_dir(DET_MODEL_NAME)),
        text_recognition_model_name=REC_MODEL_NAME,
        text_recognition_model_dir=str(model_dir(REC_MODEL_NAME)),
        use_doc_orientation_classify=False,
        use_doc_unwarping=False,
        use_textline_orientation=False,
        device="cpu",
        cpu_threads=CPU_THREADS,
    )
