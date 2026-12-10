"""Layer 1 entry point: ``parse_document(path) -> ParsedDocument``.

Never raises for document problems (missing, empty, corrupted, encrypted,
unsupported): they are reported in ``ParsedDocument.status`` / ``errors``
so a batch can keep going.
"""

from __future__ import annotations

import hashlib
import json
import time
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Optional

from app.parser.file_types import IMAGE_TYPES, detect_file_type
from app.parser.image_parser import parse_image
from app.parser.options import ParseOptions
from app.parser.pdf_parser import parse_pdf
from app.parser.schemas import ParsedDocument
from app.utils.ocr_config import DET_MODEL_NAME, OUTPUT_DIR, REC_MODEL_NAME

SUPPORTED_SUFFIXES = {".pdf", ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".webp"}


def parse_document(path: str | Path, options: Optional[ParseOptions] = None) -> ParsedDocument:
    opts = options or ParseOptions()
    path = Path(path)
    t0 = time.perf_counter()
    result = ParsedDocument(file_name=path.name, file_path=str(path.resolve()))

    try:
        _parse_into(path, result, opts)
    except Exception as exc:  # noqa: BLE001
        result.errors.append(f"{type(exc).__name__}: {exc}" if not isinstance(exc, ValueError) else str(exc))

    _finalise(result)
    result.processing_ms = round((time.perf_counter() - t0) * 1000)
    return result


def _parse_into(path: Path, result: ParsedDocument, opts: ParseOptions) -> None:
    if not path.is_file():
        raise ValueError(f"File not found: {path}")
    size = path.stat().st_size
    result.file_size_bytes = size
    if size == 0:
        raise ValueError("File is empty (0 bytes)")
    if size > opts.max_file_size_mb * 1024 * 1024:
        raise ValueError(f"File is larger than {opts.max_file_size_mb} MB")
    result.sha256 = _sha256(path)

    content_type, ext_type = detect_file_type(path)
    result.file_type = content_type
    if content_type != "unknown" and ext_type != "unknown" and content_type != ext_type:
        result.warnings.append(
            f"File extension suggests {ext_type} but content is {content_type}; using content"
        )

    if content_type == "pdf":
        parse_pdf(path, result, opts)
    elif content_type in IMAGE_TYPES:
        parse_image(path, result, opts)
    else:
        raise ValueError(f"Unsupported or unrecognised file type ({path.suffix or 'no extension'})")


def _finalise(result: ParsedDocument) -> None:
    result.pages_parsed = len(result.pages)
    usable = [p for p in result.pages if p.method in ("native", "ocr")]
    problems = [p for p in result.pages if p.method in ("error", "skipped")]

    if not result.pages or (not usable and (problems or result.errors)):
        result.status = "failed"
    elif result.errors or problems or result.pages_parsed < result.page_count:
        result.status = "partial"
    else:
        result.status = "ok"

    if result.pages and not any(p.char_count for p in result.pages):
        result.warnings.append("No readable text found in any page")

    result.engines = {"pymupdf": _ver("pymupdf"), "pdfplumber": _ver("pdfplumber"), "pillow": _ver("pillow")}
    # Based only on THIS document's pages, never on process state, so the
    # output doesn't depend on which files were parsed earlier in a batch.
    if any(p.ocr_applied for p in result.pages):
        result.engines["paddleocr"] = _ver("paddleocr")
        result.engines["paddlepaddle"] = _ver("paddlepaddle")
        result.engines["ocr_models"] = f"{DET_MODEL_NAME} + {REC_MODEL_NAME}"


def save_parsed_document(doc: ParsedDocument, out_dir: Path = OUTPUT_DIR) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{Path(doc.file_name).stem}.parsed.json"
    out.write_text(
        json.dumps(doc.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8"
    )
    return out


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def _ver(pkg: str) -> str:
    try:
        return version(pkg)
    except PackageNotFoundError:
        return "not installed"
