"""Map text positions to Layer 1 boxes and build ``Evidence``.

Layer 1 builds ``PageResult.text`` by joining its blocks in order (native:
"\\n"; OCR: two spaces or "\\n"), so each block's span inside the text can
be recovered. Evidence is then attached by POSITION, not by searching for
the first block that contains the same words, so a label that appears
twice ("Dated" ... "Dated") points at the right box.

For digital PDFs, ``ExactBoxes`` re-opens the file read-only and asks
PyMuPDF for the exact rectangle of a value inside its block.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Optional

from app.gating.schemas import Evidence
from app.parser.schemas import BBox, PageResult, ParsedDocument, TextBlock

MAX_EVIDENCE_CHARS = 300


def union(boxes: list[BBox]) -> Optional[BBox]:
    if not boxes:
        return None
    return (round(min(b[0] for b in boxes), 2), round(min(b[1] for b in boxes), 2),
            round(max(b[2] for b in boxes), 2), round(max(b[3] for b in boxes), 2))


def overlaps(a: BBox, b: BBox) -> bool:
    return a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3]


class PageIndex:
    def __init__(self, page: PageResult):
        self.page = page
        self.text = page.text
        self.spans: list[tuple[int, int, TextBlock]] = []
        cursor = 0
        for block in page.blocks:
            i = self.text.find(block.text, cursor)
            if i < 0:
                continue
            self.spans.append((i, i + len(block.text), block))
            cursor = i + len(block.text)

    # ---------------------------------------------------------------- blocks
    def blocks_in(self, start: int, end: int) -> list[TextBlock]:
        return [b for s, e, b in self.spans if s < max(end, start + 1) and e > start]

    def block_at(self, pos: int) -> Optional[TextBlock]:
        found = self.blocks_in(pos, pos + 1)
        return found[0] if found else None

    def block_span(self, block: TextBlock) -> Optional[tuple[int, int]]:
        return next(((s, e) for s, e, b in self.spans if b is block), None)

    # ----------------------------------------------------------------- lines
    def line_bounds(self, pos: int) -> tuple[int, int]:
        start = self.text.rfind("\n", 0, pos) + 1
        end = self.text.find("\n", pos)
        return start, len(self.text) if end < 0 else end

    def next_line(self, pos: int) -> Optional[tuple[int, int]]:
        """Bounds of the next non-empty line after the line containing pos."""
        _, end = self.line_bounds(pos)
        while end < len(self.text):
            s, e = self.line_bounds(end + 1)
            if self.text[s:e].strip():
                return s, e
            end = e
        return None

    # ---------------------------------------------------------------- search
    def find(self, needle: str, start: int = 0, within: Optional[BBox] = None) -> Optional[tuple[int, int]]:
        """Find ``needle`` (whitespace-flexible) in the page text, preferring
        hits at or after ``start``; with ``within``, only hits whose block
        overlaps that box."""
        words = needle.split()
        if not words:
            return None
        # whole tokens only: "1" must not match inside "1,150.00"
        pattern = re.compile(r"(?<!\S)" + r"\s+".join(map(re.escape, words)) + r"(?!\S)")
        hits = [m.span() for m in pattern.finditer(self.text)]
        if within is not None:
            hits = [h for h in hits if any(overlaps(b.bbox, within) for b in self.blocks_in(*h))]
        after = [h for h in hits if h[0] >= start]
        return (after or hits or [None])[0]


class ExactBoxes:
    """Exact rectangles of text on native PDF pages (read-only, lazy)."""

    def __init__(self, parsed: ParsedDocument, enabled: bool):
        self._path = Path(parsed.file_path)
        self._enabled = enabled and parsed.file_type == "pdf" and self._path.is_file()
        self._native = {p.page_number for p in parsed.pages if p.method == "native"}
        self._doc = None

    def _open(self):
        if self._doc is None and self._enabled:
            try:
                import pymupdf
                self._doc = pymupdf.open(self._path)
                if self._doc.needs_pass:
                    self._doc.close()
                    self._doc, self._enabled = None, False
            except Exception:  # noqa: BLE001 - no exact boxes, block boxes are used instead
                self._doc, self._enabled = None, False
        return self._doc

    def find(self, page_number: int, text: str, clip: Optional[BBox]) -> Optional[BBox]:
        if page_number not in self._native or not text.strip():
            return None
        doc = self._open()
        if doc is None:
            return None
        import pymupdf
        page = doc[page_number - 1]
        area = pymupdf.Rect(clip) + (-2, -2, 2, 2) if clip else None
        rects = []
        for line in (ln.strip() for ln in text.splitlines()):
            if not line:
                continue
            hits = page.search_for(line, clip=area) if area else page.search_for(line)
            if not hits:
                return None
            rects.append(tuple(hits[0]))
        return union(rects)

    def close(self) -> None:
        if self._doc is not None:
            self._doc.close()
            self._doc = None


def intersect(a: BBox, b: Optional[BBox]) -> BBox:
    if b is None:
        return a
    box = (max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3]))
    return box if box[0] < box[2] and box[1] < box[3] else a


def make_evidence(idx: PageIndex, context: tuple[int, int], value: tuple[int, int], rule_id: str,
                  description: str, boxes: Optional[ExactBoxes] = None, clip: Optional[BBox] = None
                  ) -> tuple[Evidence, Optional[str]]:
    """Evidence whose matched_text is ``context`` (label + value) and whose
    box is the VALUE's box. ``clip`` narrows the exact-box search (e.g. to one
    table row). Returns (evidence, bbox precision)."""
    text = idx.text
    c0, c1 = context
    matched = text[c0:c1].strip()
    if len(matched) > MAX_EVIDENCE_CHARS:
        matched = matched[:MAX_EVIDENCE_CHARS].rstrip()
    ev = Evidence(rule_id=rule_id, description=description, page_number=idx.page.page_number,
                  matched_text=matched)
    blocks = idx.blocks_in(*value)
    if not blocks:
        return ev, None
    ev.source = blocks[0].source
    confs = [b.confidence for b in blocks if b.confidence is not None]
    ev.ocr_confidence = min(confs) if confs else None
    block_box = union([b.bbox for b in blocks])
    exact = boxes.find(idx.page.page_number, text[value[0]:value[1]], intersect(block_box, clip)) if boxes else None
    if exact:
        ev.bbox = exact
        return ev, "exact"
    ev.bbox = block_box
    return ev, ("line" if ev.source == "ocr" and len(blocks) == 1 else "block")
