"""Helpers that search parsed pages and turn matches into ``Evidence``.

Every ``Evidence.matched_text`` produced here is sliced directly out of
``PageResult.text``, so it is guaranteed to exist in the document.
"""

from __future__ import annotations

import re
from typing import Iterable, Optional

from app.gating.schemas import Evidence
from app.parser.schemas import PageResult, ParsedDocument

MAX_EVIDENCE_CHARS = 160


def text_pages(doc: ParsedDocument, max_pages: Optional[int] = None) -> list[PageResult]:
    pages = [p for p in doc.pages if p.text and p.text.strip()]
    return pages[:max_pages] if max_pages else pages


def head_lines(page: PageResult, n: int) -> str:
    """The first n non-empty lines of a page, as a contiguous prefix of page.text
    (so match offsets stay valid against the full text)."""
    count, end = 0, 0
    for m in re.finditer(r"[^\n]*\n?", page.text):
        if m.group().strip():
            count += 1
        end = m.end()
        if count >= n:
            break
    return page.text[:end]


def make_evidence(
    page: PageResult,
    match: re.Match,
    rule_id: str,
    description: str,
    weight: Optional[float] = None,
    group: int | str = 0,
) -> Evidence:
    start, end = match.span(group)
    matched = page.text[start:end].strip()
    if len(matched) > MAX_EVIDENCE_CHARS:
        matched = matched[:MAX_EVIDENCE_CHARS].rstrip()
    ev = Evidence(rule_id=rule_id, description=description, page_number=page.page_number,
                  matched_text=matched, weight=weight)
    _attach_block(page, ev)
    return ev


def _attach_block(page: PageResult, ev: Evidence) -> None:
    """Point the evidence at the Layer 1 block that contains it (first line of
    the match), if exactly identifiable."""
    first_line = ev.matched_text.splitlines()[0].strip() if ev.matched_text else ""
    if not first_line:
        return
    for block in page.blocks:
        if first_line in block.text:
            ev.bbox = block.bbox
            ev.source = block.source
            ev.ocr_confidence = block.confidence
            return


def find_first(
    pages: Iterable[PageResult],
    pattern: re.Pattern,
    rule_id: str,
    description: str,
    group: int = 0,
    validator=None,
) -> Optional[Evidence]:
    """First match across pages (in page order), optionally filtered."""
    for page in pages:
        for m in pattern.finditer(page.text):
            if validator is None or validator(m):
                return make_evidence(page, m, rule_id, description, group=group)
    return None


def find_all(
    pages: Iterable[PageResult],
    pattern: re.Pattern,
    rule_id: str,
    description: str,
    limit: int = 50,
) -> list[Evidence]:
    out: list[Evidence] = []
    for page in pages:
        for m in pattern.finditer(page.text):
            out.append(make_evidence(page, m, rule_id, description))
            if len(out) >= limit:
                return out
    return out


def visible_chars(text: str) -> int:
    return sum(1 for c in text if not c.isspace())
