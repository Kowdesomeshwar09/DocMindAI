"""Detect file type from content (magic bytes), not from the extension."""

from __future__ import annotations

from pathlib import Path

from app.parser.schemas import FileType

IMAGE_TYPES: frozenset[str] = frozenset({"png", "jpeg", "tiff", "bmp", "webp"})

_EXTENSIONS: dict[str, FileType] = {
    ".pdf": "pdf",
    ".png": "png",
    ".jpg": "jpeg",
    ".jpeg": "jpeg",
    ".tif": "tiff",
    ".tiff": "tiff",
    ".bmp": "bmp",
    ".webp": "webp",
}


def sniff_bytes(head: bytes) -> FileType:
    if b"%PDF-" in head[:1024]:  # spec allows junk before the header
        return "pdf"
    if head.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if head.startswith(b"\xff\xd8\xff"):
        return "jpeg"
    if head[:4] in (b"II*\x00", b"MM\x00*"):
        return "tiff"
    if head.startswith(b"BM"):
        return "bmp"
    if head[:4] == b"RIFF" and head[8:12] == b"WEBP":
        return "webp"
    return "unknown"


def detect_file_type(path: Path) -> tuple[FileType, FileType]:
    """Return (type from content, type implied by extension)."""
    with path.open("rb") as fh:
        head = fh.read(1024)
    return sniff_bytes(head), _EXTENSIONS.get(path.suffix.lower(), "unknown")
