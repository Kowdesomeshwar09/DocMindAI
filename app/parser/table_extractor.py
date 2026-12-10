"""Basic table extraction with pdfplumber (native-text PDF pages only).

pdfplumber's default strategy finds tables drawn with ruling lines. Tables
laid out with whitespace only, and tables on scanned pages, are not
detected yet.
"""

from __future__ import annotations

from pathlib import Path
from typing import Optional

import pdfplumber

from app.parser.schemas import PageResult, ParsedDocument, TableData


def open_plumber(path: Path, result: ParsedDocument):
    try:
        return pdfplumber.open(path)
    except Exception as exc:  # noqa: BLE001
        result.warnings.append(f"Table extraction disabled, pdfplumber could not open file: {exc}")
        return None


def extract_tables(plumber, page_index: int, page_result: PageResult) -> list[TableData]:
    tables: list[TableData] = []
    try:
        page = plumber.pages[page_index]
        try:
            for t in page.find_tables():
                rows = [[_clean(c) for c in row] for row in t.extract()]
                rows = [r for r in rows if any(c for c in r)]
                n_cols = max((len(r) for r in rows), default=0)
                if len(rows) < 2 or n_cols < 2:
                    continue
                tables.append(
                    TableData(
                        table_index=len(tables),
                        bbox=tuple(round(v, 2) for v in t.bbox),
                        n_rows=len(rows), n_cols=n_cols, rows=rows,
                    )
                )
        finally:
            page.close()  # drop pdfplumber's per-page caches
    except Exception as exc:  # noqa: BLE001
        page_result.warnings.append(f"Table extraction failed: {type(exc).__name__}: {exc}")
    return tables


def _clean(cell: Optional[str]) -> Optional[str]:
    if cell is None:
        return None
    cell = " ".join(cell.split())
    return cell or None
