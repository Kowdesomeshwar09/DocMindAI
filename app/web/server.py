"""Local web UI for DocMind AI (Layer 1 parsing + Layer 2 gating).

Privacy and resource rules:
  * Binds to 127.0.0.1 by default: only this computer can open it.
  * Uploaded files stay on disk under output/web/<id>/ (git-ignored) and
    are only processed here. The page loads no CDN fonts or scripts.
  * One document is processed at a time (a lock), so at most one OCR
    model is in memory and RAM stays around 1 GB even with many uploads.

Endpoints (JSON unless noted):
  GET    /                                  the UI
  GET    /api/status                        models present, OCR loaded, busy, rules version
  POST   /api/documents                     upload + parse + gate (multipart: file, ocr, max_pages)
  GET    /api/documents                     summaries, newest first
  GET    /api/documents/{id}                {meta, parsed, gating}
  POST   /api/documents/{id}/regate         re-run Layer 2 on the saved Layer 1 result (no OCR)
  GET    /api/documents/{id}/file           the original file
  GET    /api/documents/{id}/pages/{n}.png  page image (rendered locally, cached)
  GET    /api/documents/{id}/{parsed|gating}.json
  DELETE /api/documents/{id}                delete the file and all results
"""

from __future__ import annotations

import hashlib
import io
import json
import re
import shutil
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.gating import gate_document
from app.gating.config import RULES_VERSION
from app.parser import ParseOptions, parse_document
from app.parser import ocr_engine
from app.parser.schemas import ParsedDocument
from app.utils.ocr_config import OUTPUT_DIR, models_present

STATIC_DIR = Path(__file__).parent / "static"
DEFAULT_STORE = OUTPUT_DIR / "web"
DEFAULT_MAX_UPLOAD_MB = 50
PAGE_IMAGE_WIDTH = 1100  # px; enough to read, small enough to load fast
_ID = re.compile(r"^[0-9a-f]{16}$")
_JSON_KINDS = {"parsed", "gating"}


def _safe_name(name: str) -> str:
    """Keep only the file's own name, with characters that are safe on Windows."""
    base = Path(name.replace("\\", "/")).name.strip() or "document"
    base = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", base)
    return base[:120].lstrip(".") or "document"


def _write_json(path: Path, data) -> None:
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def create_app(store_dir: Path = DEFAULT_STORE, max_upload_mb: int = DEFAULT_MAX_UPLOAD_MB) -> FastAPI:
    store = Path(store_dir)
    store.mkdir(parents=True, exist_ok=True)
    work_lock = threading.Lock()
    busy = {"file": None, "since": None}

    app = FastAPI(title="DocMind AI", docs_url=None, redoc_url=None, openapi_url=None)

    # ------------------------------------------------------------ helpers
    def doc_dir(doc_id: str) -> Path:
        if not _ID.match(doc_id):
            raise HTTPException(404, "Unknown document")
        d = store / doc_id
        if not (d / "meta.json").exists():
            raise HTTPException(404, "Unknown document")
        return d

    def summary(d: Path) -> dict:
        meta = _read_json(d / "meta.json")
        g = _read_json(d / "gating.json") if (d / "gating.json").exists() else {}
        return {
            **meta,
            "detected_document_type": g.get("detected_document_type"),
            "classification_confidence": g.get("classification_confidence"),
            "classification_confidence_label": g.get("classification_confidence_label"),
            "validation_status": g.get("validation_status"),
            "quality_score": g.get("quality_score"),
            "routing_target": g.get("routing_target"),
            "is_ambiguous": g.get("is_ambiguous"),
        }

    def process(d: Path, src: Path, opts: ParseOptions, meta: dict) -> None:
        with work_lock:
            busy.update(file=meta["file_name"], since=time.time())
            try:
                t0 = time.perf_counter()
                parsed = parse_document(src, opts)
                gating = gate_document(parsed)
                meta["seconds"] = round(time.perf_counter() - t0, 2)
            finally:
                busy.update(file=None, since=None)
        meta["page_count"] = parsed.page_count
        meta["file_type"] = parsed.file_type  # detected from the bytes, not the extension
        meta["parse_status"] = parsed.status
        _write_json(d / "parsed.json", parsed.model_dump(mode="json"))
        _write_json(d / "gating.json", gating.model_dump(mode="json"))
        for old in d.glob("page-*.png"):  # page images may differ if the file changed
            old.unlink()
        _write_json(d / "meta.json", meta)

    # ------------------------------------------------------------ routes
    @app.get("/api/status")
    def status():
        return {
            "models_present": models_present(),
            "ocr_loaded": ocr_engine.engine_loaded(),
            "busy": busy["file"] is not None,
            "busy_file": busy["file"],
            "busy_seconds": round(time.time() - busy["since"], 1) if busy["since"] else None,
            "rules_version": RULES_VERSION,
            "max_upload_mb": max_upload_mb,
            "documents": sum(1 for p in store.glob("*/meta.json")),
        }

    @app.post("/api/documents")
    async def upload(file: UploadFile = File(...), ocr: bool = Form(True),
                     max_pages: Optional[int] = Form(None)):
        if max_pages is not None and max_pages < 1:
            raise HTTPException(422, "max_pages must be 1 or more")
        name = _safe_name(file.filename or "document")
        incoming = store / "_incoming"
        incoming.mkdir(exist_ok=True)
        tmp = incoming / f"{time.time_ns()}.part"
        sha, size, limit = hashlib.sha256(), 0, max_upload_mb * 1024 * 1024
        try:
            with tmp.open("wb") as out:
                while chunk := await file.read(1024 * 1024):
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(413, f"File is larger than {max_upload_mb} MB")
                    sha.update(chunk)
                    out.write(chunk)
            doc_id = sha.hexdigest()[:16]
            d = store / doc_id
            if d.exists():  # same bytes uploaded again: replace the old results
                if not (d / "gating.json").exists():
                    raise HTTPException(409, "This file is already being processed")
                shutil.rmtree(d)
            d.mkdir()
            src = d / name
            tmp.replace(src)
        finally:
            tmp.unlink(missing_ok=True)

        opts = ParseOptions(enable_ocr=ocr, max_pages=max_pages)
        meta = {"id": doc_id, "file_name": name, "file_size_bytes": size,
                "uploaded_at": datetime.now(timezone.utc).isoformat(),
                "options": {"ocr": ocr, "max_pages": max_pages}}
        _write_json(d / "meta.json", meta)
        try:
            await run_in_threadpool(process, d, src, opts, meta)
        except Exception as exc:  # noqa: BLE001 - Layer 1/2 should not raise, but never leave half a record
            shutil.rmtree(d, ignore_errors=True)
            raise HTTPException(500, f"Processing failed: {type(exc).__name__}: {exc}") from exc
        return summary(d)

    @app.get("/api/documents")
    def list_documents():
        items = [summary(p.parent) for p in store.glob("*/meta.json") if _ID.match(p.parent.name)]
        return sorted(items, key=lambda m: m["uploaded_at"], reverse=True)

    @app.get("/api/documents/{doc_id}")
    def get_document(doc_id: str):
        d = doc_dir(doc_id)
        if not (d / "gating.json").exists():
            raise HTTPException(409, "Document is still being processed")
        return {"meta": _read_json(d / "meta.json"), "parsed": _read_json(d / "parsed.json"),
                "gating": _read_json(d / "gating.json")}

    @app.post("/api/documents/{doc_id}/regate")
    def regate(doc_id: str):
        """Re-run only Layer 2 (fast, no OCR): use after changing rules or thresholds."""
        d = doc_dir(doc_id)
        parsed = ParsedDocument.model_validate(_read_json(d / "parsed.json"))
        _write_json(d / "gating.json", gate_document(parsed).model_dump(mode="json"))
        return summary(d)

    @app.delete("/api/documents/{doc_id}")
    def delete_document(doc_id: str):
        shutil.rmtree(doc_dir(doc_id))
        return {"deleted": doc_id}

    @app.get("/api/documents/{doc_id}/file")
    def original_file(doc_id: str):
        d = doc_dir(doc_id)
        name = _read_json(d / "meta.json")["file_name"]
        return FileResponse(d / name, filename=name)

    @app.get("/api/documents/{doc_id}/{kind}.json")
    def result_json(doc_id: str, kind: str):
        if kind not in _JSON_KINDS:
            raise HTTPException(404, "Unknown result")
        d = doc_dir(doc_id)
        stem = Path(_read_json(d / "meta.json")["file_name"]).stem
        return FileResponse(d / f"{kind}.json", media_type="application/json",
                            filename=f"{stem}.{kind}.json")

    @app.get("/api/documents/{doc_id}/pages/{page}.png")
    def page_image(doc_id: str, page: int):
        d = doc_dir(doc_id)
        cached = d / f"page-{page}.png"
        if not cached.exists():
            meta = _read_json(d / "meta.json")
            png = _render_page(d / meta["file_name"], page, meta.get("file_type"))
            if png is None:
                raise HTTPException(404, "Page cannot be shown")
            cached.write_bytes(png)
        return FileResponse(cached, media_type="image/png")

    app.mount("/", StaticFiles(directory=STATIC_DIR, html=True), name="static")
    return app


def _render_page(path: Path, page: int, file_type: Optional[str]) -> Optional[bytes]:
    """Render one page to PNG, the same way Layer 1 saw it (EXIF rotation
    applied for photos), so text boxes can be drawn on top in percent."""
    if file_type in (None, "unknown"):
        return None
    try:
        if file_type == "pdf":
            import pymupdf
            with pymupdf.open(path) as doc:
                if doc.needs_pass or not 1 <= page <= doc.page_count:
                    return None
                p = doc[page - 1]
                zoom = PAGE_IMAGE_WIDTH / p.rect.width
                return p.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")

        from PIL import Image, ImageOps
        with Image.open(path) as img:
            n = getattr(img, "n_frames", 1)
            if not 1 <= page <= n:
                return None
            img.seek(page - 1)
            frame = ImageOps.exif_transpose(img)
            if frame.mode in ("RGBA", "LA") or (frame.mode == "P" and "transparency" in frame.info):
                rgba = frame.convert("RGBA")
                frame = Image.new("RGB", rgba.size, "white")
                frame.paste(rgba, mask=rgba.getchannel("A"))
            else:
                frame = frame.convert("RGB")
            if frame.width > PAGE_IMAGE_WIDTH:
                frame = frame.resize((PAGE_IMAGE_WIDTH, round(frame.height * PAGE_IMAGE_WIDTH / frame.width)))
            buf = io.BytesIO()
            frame.save(buf, "PNG", optimize=True)
            return buf.getvalue()
    except Exception:  # noqa: BLE001 - corrupt or unsupported file: no preview
        return None
