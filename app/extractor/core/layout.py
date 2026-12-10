"""Find the value that belongs to a label, using the page text AND the
Layer 1 boxes.

  same line   "Invoice No: INV-1"            -> label_same_line
  next line   "Invoice No.\\nSGE/2026/0412"   -> label_next_line, only if the
              value is in the same block or in a block directly below the
              label (so a value from another column is never taken)

Party sections ("Bill To" + name + address lines) follow lines downwards
while they stay left-aligned with the first line and close together.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Callable, Optional

from app.extractor.core.page_index import PageIndex
from app.parser.schemas import TextBlock

# label, optional ")" (as in "Buyer (Bill to)"), then ":" "#" "-" "." or nothing
SEP_RE = re.compile(r"[^\S\n]*\)?[^\S\n]*(?:[:#\-.,][^\S\n]*)?")
DOUBLE_SPACE = re.compile(r"[^\S\n]{2,}")


@dataclass
class Reading:
    """A value read by a reader from the start of a text segment."""
    value: object
    start: int  # offsets relative to the segment
    end: int
    note: Optional[str] = None


Reader = Callable[[str], Optional[Reading]]


@dataclass
class LabelHit:
    method: str            # label_same_line | label_next_line
    value: object
    context: tuple[int, int]
    span: tuple[int, int]  # the value's span in page text
    label: str
    note: Optional[str] = None


def _segment(text: str, start: int, end: int) -> tuple[int, int]:
    """From start, up to the next run of 2+ spaces (OCR column gap) or end."""
    m = DOUBLE_SPACE.search(text, start, end)
    return start, (m.start() if m else end)


def _below(label: TextBlock, value: TextBlock) -> bool:
    lh = max(label.bbox[3] - label.bbox[1], 1.0)
    x_overlap = min(label.bbox[2], value.bbox[2]) - max(label.bbox[0], value.bbox[0])
    gap = value.bbox[1] - label.bbox[3]
    return x_overlap > 0 and -0.5 * lh <= gap <= 1.5 * lh


def _right_of(label: TextBlock, value: TextBlock) -> bool:
    """Same row (vertical overlap) and to the right, e.g. a label cell and its value cell."""
    v_overlap = min(label.bbox[3], value.bbox[3]) - max(label.bbox[1], value.bbox[1])
    return v_overlap > 0.5 * min(label.bbox[3] - label.bbox[1], value.bbox[3] - value.bbox[1]) \
        and value.bbox[0] >= label.bbox[2] - 2


def near(label: TextBlock, value: TextBlock) -> bool:
    return value is label or _below(label, value) or _right_of(label, value)


def labeled_values(idx: PageIndex, label_re: re.Pattern, reader: Reader) -> list[LabelHit]:
    text = idx.text
    hits: list[LabelHit] = []
    for m in label_re.finditer(text):
        line_start, line_end = idx.line_bounds(m.start())
        sep = SEP_RE.match(text, m.end(), line_end)
        seg_start, seg_end = _segment(text, sep.end(), line_end)
        if text[seg_start:seg_end].strip():
            r = reader(text[seg_start:seg_end])
            if r:
                span = (seg_start + r.start, seg_start + r.end)
                hits.append(LabelHit("label_same_line", r.value, (m.start(), span[1]), span, m.group(0), r.note))
            continue
        nxt = idx.next_line(m.end())
        if not nxt:
            continue
        label_block, value_block = idx.block_at(m.start()), idx.block_at(nxt[0])
        if not label_block or not value_block:
            continue
        if not near(label_block, value_block):
            continue
        s, e = _segment(text, nxt[0], nxt[1])
        r = reader(text[s:e])
        if r:
            span = (s + r.start, s + r.end)
            hits.append(LabelHit("label_next_line", r.value, (m.start(), span[1]), span, m.group(0), r.note))
    return hits


# ------------------------------------------------------------------ sections
def _line_h(block: TextBlock) -> float:
    n = block.text.count("\n") + 1
    return max((block.bbox[3] - block.bbox[1]) / n, 1.0)


def follow_lines(idx: PageIndex, first: tuple[int, int], stop: re.Pattern, max_lines: int = 6
                 ) -> list[tuple[int, int]]:
    """Lines of a section: ``first`` plus following lines (or column segments
    on OCR rows) that stay in the same block, or start left-aligned with the
    first line and directly below the previous one."""
    text = idx.text
    lines = [first]
    anchor = idx.block_at(first[0])
    if anchor is None:
        return lines
    prev = anchor
    tol = 0.03 * idx.page.width
    pos = first[1]
    skipped = 0
    while len(lines) < max_lines:
        nxt = idx.next_line(pos)
        if not nxt:
            break
        chosen = None
        for seg in _segments(text, *nxt):
            b = idx.block_at(seg[0])
            if b is None:
                continue
            same_block = b is prev and idx.block_span(b) and idx.block_span(b)[0] <= seg[0]
            aligned = abs(b.bbox[0] - anchor.bbox[0]) <= tol and \
                0 <= b.bbox[1] - prev.bbox[3] + 0.5 * _line_h(prev) <= 1.6 * _line_h(prev)
            if same_block or aligned:
                chosen = (seg, b)
                break
        if chosen is None:
            # a line from another column (e.g. the "INVOICE" title beside a
            # letterhead): skip it, the box checks above keep the section tight
            skipped += 1
            if skipped > 2:
                break
            pos = nxt[1]
            continue
        seg, b = chosen
        if stop.search(text[seg[0]:seg[1]]):
            break
        lines.append(seg)
        prev, pos = b, nxt[1]
    return lines


def _segments(text: str, start: int, end: int) -> list[tuple[int, int]]:
    out, pos = [], start
    for m in DOUBLE_SPACE.finditer(text, start, end):
        if text[pos:m.start()].strip():
            out.append((pos, m.start()))
        pos = m.end()
    if text[pos:end].strip():
        out.append((pos, end))
    return out


# ------------------------------------------------------------------- readers
def first_line_segment(text: str) -> Optional[Reading]:
    s = text.strip()
    if not s:
        return None
    lead = len(text) - len(text.lstrip())
    return Reading(s, lead, lead + len(s))
