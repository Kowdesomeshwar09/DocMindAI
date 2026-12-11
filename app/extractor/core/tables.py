"""Read item tables that Layer 1 extracted (ruled tables on digital PDF pages).

A table is an item table when its header row names a description column
and a quantity or amount column. Each data row is then either an ITEM row
(description + quantity/price/amount) or a SUMMARY row (tax, total,
discount ... recognised by the caller's ``is_summary``).

Each cell is located in the page text inside the row's band (from the
row's exact box on digital PDFs), so evidence points at the right row
even when the same text ("Nos", "4,626.00") appears several times.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Callable, Optional

from app.extractor.core.page_index import ExactBoxes, PageIndex, make_evidence
from app.gating.schemas import Evidence
from app.parser.schemas import BBox, PageResult, TableData

# Order matters: the first role whose pattern matches a header cell wins.
ROLE_PATTERNS: list[tuple[str, re.Pattern]] = [(r, re.compile(p, re.I)) for r, p in [
    ("index", r"^(?:sl|s\.?\s*no\.?|sr\.?(?:\s*no\.?)?|#|no\.?)$"),
    ("hsn_sac", r"\b(?:hsn|sac)\b"),
    ("tax_rate", r"\b(?:gst|tax|igst|cgst|sgst)\s*(?:rate\s*)?%|%\s*(?:gst|tax)"),
    ("discount", r"\bdisc"),
    ("unit_price", r"\b(?:rate|unit\s*price|price|unit\s*cost|mrp)\b"),
    ("quantity", r"\b(?:qty|quantity|hours|hrs)\b"),
    ("unit", r"^(?:per|uom|unit)$"),
    ("amount", r"\b(?:amount|line\s*total|total|value|net\s*amt)\b"),
    ("description", r"\b(?:description|particulars|items?|products?|goods|services?|materials?|details)\b"),
]]


@dataclass
class CellRef:
    role: str
    text: str
    evidence: Evidence
    precision: Optional[str]
    order: tuple[int, int]
    # OCR tables only: the value text when it differs from ``text`` (a
    # wrapped description: lines joined with spaces), a confidence
    # adjustment and a note explaining it.
    display: Optional[str] = None
    adjust: float = 0.0
    adjust_reason: str = ""
    note: Optional[str] = None


@dataclass
class TableRow:
    page: PageResult
    table_index: Optional[int]
    table_bbox: Optional[BBox]
    row_index: int
    kind: str                      # "item" | "summary"
    label: str                     # description / first cell text
    cells: dict[str, CellRef] = field(default_factory=dict)
    raw: list[Optional[str]] = field(default_factory=list)
    # "table": Layer 1 ruled table (digital PDF); "ocr_table": rebuilt from
    # OCR line boxes (core/ocr_tables.py)
    method: str = "table"
    source: Optional[Evidence] = None   # whole row (OCR tables)
    row_text: Optional[str] = None      # cells in column order, " | " separated (OCR tables)
    notes: list[str] = field(default_factory=list)      # information (e.g. continuation page)
    problems: list[str] = field(default_factory=list)   # reasons the row needs review
    empty_columns: list[tuple[str, str]] = field(default_factory=list)  # (role, header) with no text in this row


def map_header(row: list[Optional[str]]) -> Optional[dict[str, int]]:
    roles: dict[str, int] = {}
    for col, cell in enumerate(row):
        if not cell:
            continue
        for role, pattern in ROLE_PATTERNS:
            if role not in roles and pattern.search(cell):
                roles[role] = col
                break
    if "description" in roles and ("quantity" in roles or "amount" in roles):
        return roles
    return None


def find_item_tables(page: PageResult) -> list[tuple[TableData, dict[str, int], int]]:
    found = []
    for table in page.tables:
        for i, row in enumerate(table.rows[:2]):
            roles = map_header(row)
            if roles:
                found.append((table, roles, i))
                break
    return found


def read_rows(idx: PageIndex, boxes: Optional[ExactBoxes], table: TableData, roles: dict[str, int],
              header_row: int, is_summary: Callable[[str], bool]) -> list[TableRow]:
    page = idx.page
    rows: list[TableRow] = []
    cursor = idx.find(table.rows[header_row][roles["description"]] or "", 0, table.bbox)
    cursor_pos = cursor[1] if cursor else 0
    by_col = {c: r for r, c in roles.items()}
    for r_i in range(header_row + 1, len(table.rows)):
        raw = table.rows[r_i]
        texts = {by_col[c]: (v or "").strip() for c, v in enumerate(raw) if c in by_col and v and v.strip()}
        label = texts.get("description") or next((v.strip() for v in raw if v and v.strip()), "")
        if not label:
            continue
        if is_summary(label):
            kind = "summary"
        elif texts.get("description") and any(k in texts for k in ("quantity", "unit_price", "amount")):
            kind = "item"
        else:
            continue
        row = TableRow(page, table.table_index, table.bbox, r_i, kind, label, raw=list(raw))

        # Row band: exact box of the row's label (digital PDFs), else none.
        band: Optional[BBox] = None
        span = idx.find(label, cursor_pos, table.bbox)
        if span:
            ev, _ = make_evidence(idx, span, span, "table.row", "row label", boxes)
            if ev.bbox:
                band = (table.bbox[0], ev.bbox[1] - 2, table.bbox[2], ev.bbox[3] + 2)
            cursor_pos = span[0]

        if kind == "summary":
            # every non-empty cell of a summary row may hold the amount
            texts = {f"col{c}": (v or "").strip() for c, v in enumerate(raw) if v and v.strip()}
            texts["label"] = label
        for role, text in texts.items():
            cell_span = idx.find(text, cursor_pos, band or table.bbox)
            if not cell_span:
                continue
            ev, precision = make_evidence(idx, cell_span, cell_span, f"table.{role}",
                                          f"table {table.table_index + 1}, row {r_i + 1}", boxes, clip=band)
            row.cells[role] = CellRef(role, idx.text[cell_span[0]:cell_span[1]], ev, precision,
                                      (page.page_number, cell_span[0]))
        rows.append(row)
    return rows
