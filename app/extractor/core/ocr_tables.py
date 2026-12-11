"""Rebuild item tables from OCR line boxes (scanned PDFs, photos).

Layer 1 gives OCR pages as text LINES with axis-aligned boxes and a
confidence each, but no table structure. This module rebuilds the table
from geometry only (no image, no extra OCR, no model):

  1. header   find the cells that name columns ("Description", "Qty",
              "Rate", "Amount" ...) and lie on ONE straight line; the
              line's slope is the page tilt (skewed scan, phone photo)
  2. deskew   y' = y - slope * x, so tilted rows become level
  3. columns  one column per header cell (two-line and grouped headers
              such as "CGST" over "Rate | Amt" included); boundaries
              halfway between neighbouring header cells
  4. rows     blocks below the header are grouped into lines by y';
              a line with a number in a number column is an item row,
              a line with only description text is a wrapped
              description and joins the nearest item row
  5. end      at a gap, a wide footer line, or after the summary rows
              (Total, CGST, Subtotal ...)

Nothing is invented: an empty cell stays empty and the row is marked for
review. Every cell keeps its OCR block as evidence.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from statistics import median
from typing import Callable, Optional

from app.extractor.config import ExtractionConfig
from app.extractor.core.normalize import find_amounts, parse_amount, parse_number, parse_percent, parse_quantity
from app.extractor.core.page_index import PageIndex, make_evidence, union
from app.extractor.core.tables import CellRef, TableRow
from app.gating.schemas import Evidence
from app.parser.schemas import BBox, TextBlock

H = r"[^\S\n]"
# Column vocabulary for OCR tables (the digital path keeps its own list in
# core/tables.py unchanged). First match wins; patterns swallow their
# qualifier words ("Taxable Value", "Disc Amt") so a header is not split.
OCR_ROLES: list[tuple[str, re.Pattern]] = [(r, re.compile(p, re.I)) for r, p in [
    ("index", r"^\W*(?:s[l1i]|s\.?\s*no|sr\.?\s*no|sr|#|no)\b\.?"),   # "SI": OCR misreading of "Sl"
    ("hsn_sac", r"\b(?:hsn|sac)(?:\s*/\s*(?:hsn|sac))?(?:\s*code)?\b"),
    ("cgst_rate", r"\bcgst\b\s*(?:%|rate)"),
    ("cgst_amount", r"\bcgst\b(?:\s*(?:amt|amount|value))?"),
    ("sgst_rate", r"\b(?:sgst|utgst)\b\s*(?:%|rate)"),
    ("sgst_amount", r"\b(?:sgst|utgst)\b(?:\s*(?:amt|amount|value))?"),
    ("igst_rate", r"\bigst\b\s*(?:%|rate)"),
    ("igst_amount", r"\bigst\b(?:\s*(?:amt|amount|value))?"),
    ("discount_rate", r"\bdisc\w*\.?\s*%|%\s*disc\w*"),
    ("discount", r"\bdisc\w*\.?(?:\s*(?:amt|amount|value|rs\.?))?"),
    ("taxable_value", r"\btaxable(?:\s*(?:value|amount|amt|val))?\b"),
    ("tax_rate", r"\b(?:gst|tax|vat)\s*(?:rate\s*)?(?:%|rate)|%\s*(?:gst|tax)"),
    ("tax_amount", r"\b(?:gst|tax|vat)\s*(?:amt|amount)\b"),
    ("unit_price", r"\b(?:unit\s*price|unit\s*cost|rate|price|mrp)\b"),
    ("quantity", r"\b(?:qty|quantity|hours|hrs)\b"),
    ("unit", r"(?:^|\s)(?:per|uom|units?)(?=\s|$)(?!\s*(?:price|cost|rate))"),
    ("batch", r"\bbatch(?:\s*no\.?)?\b"),
    ("expiry", r"\bexp(?:iry)?\.?(?:\s*date)?\b"),
    ("amount", r"\b(?:line\s*total|net\s*amt|amount|amt|total|value)\b"),
    ("description", r"\b(?:description|particulars|items?|products?|goods|services?|materials?|details)\b"),
]]
PERCENT_ROLES = {"discount_rate", "tax_rate", "cgst_rate", "sgst_rate", "igst_rate"}
AMOUNT_ROLES = {"unit_price", "amount", "gross_amount", "taxable_value", "discount", "tax_amount",
                "cgst_amount", "sgst_amount", "igst_amount"}
NUMBER_ROLES = PERCENT_ROLES | AMOUNT_ROLES | {"quantity"}
GROUPS = {"cgst": "cgst", "sgst": "sgst", "utgst": "sgst", "igst": "igst", "gst": "tax", "tax": "tax",
          "vat": "tax", "disc": "discount", "discount": "discount"}


# ----------------------------------------------------------------- pieces
@dataclass(eq=False)
class Piece:
    """An OCR block, or part of one (a merged header / merged cells).
    x0..y1 is the WORKING box (tilt-corrected once the header is found);
    ``obox`` is the original box on the page, used for evidence."""
    block: TextBlock
    start: int          # span in page text
    end: int
    x0: float
    y0: float
    x1: float
    y1: float
    obox: BBox = (0.0, 0.0, 0.0, 0.0)
    estimated: bool = False   # box computed from character positions
    _text: str = ""

    @property
    def text(self) -> str:
        return self._text if self.estimated else self.block.text

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def cy(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def h(self) -> float:
        return max(self.y1 - self.y0, 1.0)

    def sub(self, a: int, b: int) -> "Piece":
        """Characters a..b of this piece, box estimated from character positions."""
        n = max(len(self.text), 1)
        w, ow = self.x1 - self.x0, self.obox[2] - self.obox[0]
        o = self.obox
        return Piece(self.block, self.start + a, self.start + b, self.x0 + w * a / n, self.y0,
                     self.x0 + w * b / n, self.y1,
                     (round(o[0] + ow * a / n, 2), o[1], round(o[0] + ow * b / n, 2), o[3]),
                     True, self.text[a:b])

    def deskewed(self, s: float, yref: float) -> "Piece":
        """Rotate the working box so a line of slope ``s`` becomes level
        (small-angle rotation around the header line)."""
        corners = [(x, y) for x in (self.x0, self.x1) for y in (self.y0, self.y1)]
        xs = [x + s * (y - yref) for x, y in corners]
        ys = [y - s * x for x, y in corners]
        # keep the line height: the rotated corners of a long line spread vertically
        cy, half = (min(ys) + max(ys)) / 2, (self.y1 - self.y0) / 2
        return Piece(self.block, self.start, self.end, min(xs), cy - half, max(xs), cy + half,
                     self.obox, self.estimated, self._text)


def _pieces(idx: PageIndex) -> list[Piece]:
    return [Piece(b, s, e, *b.bbox, obox=b.bbox) for s, e, b in idx.spans if b.source == "ocr" and b.text.strip()]


NUMBER_LIKE = re.compile(r"(?:rs\.?|₹|\$|inr|usd)?\s*\(?\d[\d,]*(?:\.\d+)?\)?\s*%?(?:\s*[a-z]{1,5}\.?)?", re.I)


def _fit_lanes(cols: list["Column"], body: list[Piece], h: float) -> None:
    """Widen number columns to where their VALUES are. Headers are often
    left-aligned or centred while numbers are right-aligned, so a value can
    sit nearer the next header than its own. Values of one column overlap
    each other from row to row (a "lane"); lanes are matched to the number
    headers in left-to-right order."""
    nums = sorted((p for p in body if NUMBER_LIKE.fullmatch(p.text.strip())), key=lambda p: p.cx)
    lanes: list[list[float]] = []   # [x0, x1, count]
    for p in nums:
        for ln in lanes:
            if min(p.x1, ln[1]) - max(p.x0, ln[0]) >= 0.5 * min(p.x1 - p.x0, ln[1] - ln[0]):
                ln[0], ln[1], ln[2] = min(ln[0], p.x0), max(ln[1], p.x1), ln[2] + 1
                break
        else:
            lanes.append([p.x0, p.x1, 1])
    if not lanes:
        return
    # a lane may hold one value (a one-row table); stray numbers far from
    # every number header are skipped by the alignment below
    lanes = sorted(lanes, key=lambda ln: ln[0] + ln[1])
    eligible = [c for c in cols if c.numeric or c.role in ("index", "hsn_sac")]
    # monotone alignment (lanes and headers keep their left-to-right order)
    n, m, skip = len(lanes), len(eligible), 6 * h
    cost = [[0.0] * (m + 1) for _ in range(n + 1)]
    move = [[""] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        for j in range(m + 1):
            if i == j == 0:
                continue
            options = []
            if i and j:
                d = abs((lanes[i - 1][0] + lanes[i - 1][1]) / 2 - eligible[j - 1].cx)
                if d <= skip * 2:
                    options.append((cost[i - 1][j - 1] + d, "match"))
            if i:
                options.append((cost[i - 1][j] + skip, "lane"))
            if j:
                options.append((cost[i][j - 1] + skip, "col"))
            cost[i][j], move[i][j] = min(options)
    i, j = n, m
    while i or j:
        mv = move[i][j]
        if mv == "match":
            ln, col = lanes[i - 1], eligible[j - 1]
            col.x0, col.x1 = min(col.x0, ln[0]), max(col.x1, ln[1])
            i, j = i - 1, j - 1
        elif mv == "lane":
            i -= 1
        else:
            j -= 1
    _set_bounds(cols, h)


def _role(text: str) -> Optional[str]:
    for role, pattern in OCR_ROLES:
        if pattern.search(text):
            return role
    return None


def _role_spans(text: str) -> list[tuple[str, int, int]]:
    """Non-overlapping role matches, one per role, in text order."""
    kept: list[tuple[str, int, int]] = []
    for role, pattern in OCR_ROLES:
        m = pattern.search(text)
        if m and m.end() > m.start() and not any(m.start() < e and s < m.end() for _, s, e in kept):
            kept.append((role, m.start(), m.end()))
    return sorted(kept, key=lambda k: k[1])


def _headerish(text: str) -> bool:
    t = text.strip()
    return 0 < len(t) <= 40 and not find_amounts(t) and not re.search(r":\s*\S", t)


def _slug(text: str) -> str:
    return "col_" + (re.sub(r"[^a-z0-9]+", "_", text.lower()).strip("_") or "x")[:24]


def _fit(points: list[tuple[float, float]]) -> Optional[float]:
    if len(points) < 2:
        return None
    mx = sum(x for x, _ in points) / len(points)
    my = sum(y for _, y in points) / len(points)
    den = sum((x - mx) ** 2 for x, _ in points)
    return None if den == 0 else sum((x - mx) * (y - my) for x, y in points) / den


# ---------------------------------------------------------------- columns
@dataclass
class Column:
    role: str
    header: str
    x0: float
    x1: float
    left: float = 0.0    # assignment boundaries
    right: float = 0.0

    @property
    def cx(self) -> float:
        return (self.x0 + self.x1) / 2

    @property
    def numeric(self) -> bool:
        return self.role in NUMBER_ROLES


@dataclass
class Geometry:
    """Column layout carried to the next page (normalised by page width)."""
    columns: list[tuple[str, str, float, float]]
    page_number: int


@dataclass
class SummaryLine:
    label: str
    label_span: tuple[int, int]
    amount_span: tuple[int, int]
    value: float
    piece: Piece


@dataclass
class OcrTable:
    page_number: int
    header_text: str
    slope: float
    columns: list[Column]
    rows: list[TableRow] = field(default_factory=list)
    summaries: list[SummaryLine] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)   # table-level: tilt, poor header fit ...
    continued_from: Optional[int] = None                # page whose header was reused
    reached_summary: bool = False

    @property
    def reliable(self) -> bool:
        return not self.problems

    def geometry(self, width: float) -> Geometry:
        return Geometry([(c.role, c.header, c.x0 / width, c.x1 / width) for c in self.columns], self.page_number)


# ----------------------------------------------------------------- header
def _header_cells(pieces: list[Piece]) -> list[tuple[str, Piece]]:
    cells = []
    for p in pieces:
        if not _headerish(p.text):
            continue
        spans = _role_spans(p.text)
        if len(spans) >= 2:      # OCR merged neighbouring header cells: "Qty Rate Amount"
            bounds = [0] + [(spans[i][2] + spans[i + 1][1]) // 2 for i in range(len(spans) - 1)] + [len(p.text)]
            for i, (role, _, _) in enumerate(spans):
                cells.append((role, p.sub(bounds[i], bounds[i + 1])))
        elif spans:
            cells.append((spans[0][0], p))
    return cells


def _find_header(cells: list[tuple[str, Piece]], h: float, cfg: ExtractionConfig):
    """Largest set of header cells on one straight line with a description
    column and a number column. Returns (cells, slope, residual) or None."""
    best, best_key = None, None
    for i, (_, a) in enumerate(cells):
        slopes = {0.0}
        for _, b in cells:
            if abs(b.cx - a.cx) > 2 * h:
                s = (b.cy - a.cy) / (b.cx - a.cx)
                if abs(s) <= cfg.ocr_header_max_slope:
                    slopes.add(round(s, 4))
        for s in slopes:
            inl = [(r, c) for r, c in cells if abs((c.cy - a.cy) - s * (c.cx - a.cx)) <= 0.6 * h]
            roles = {r for r, _ in inl}
            if "description" not in roles or not roles & (NUMBER_ROLES - PERCENT_ROLES):
                continue
            key = (len(roles), len(inl), -abs(s))
            if best_key is None or key > best_key:
                best, best_key = inl, key
    if not best:
        return None
    pts = [(c.cx, c.cy) for _, c in best]
    s = _fit(pts) if len({round(x) for x, _ in pts}) > 1 else 0.0
    s = 0.0 if s is None else s
    y0 = median(c.cy - s * c.cx for _, c in best)
    inl = [(r, c) for r, c in cells if abs(c.cy - s * c.cx - y0) <= 0.6 * h]
    residual = max(abs(c.cy - s * c.cx - y0) for _, c in inl) if inl else 0.0
    return inl, s, residual


def _yp(p: Piece, s: float) -> float:
    return p.cy - s * p.cx


def _build_columns(main: list[tuple[str, Piece]], pieces: list[Piece], s: float, h: float) -> tuple[list[Column], set[int], float, float]:
    """Columns from the header line plus header-only lines directly above or
    below it (two-line and grouped headers). Returns columns, ids of the
    blocks used as header, and the header band's top / bottom (tilt-corrected)."""
    y_main = median(_yp(c, s) for _, c in main)
    main_blocks = {id(c.block) for _, c in main}
    used: list[tuple[Optional[str], Piece]] = list(main)
    # other blocks on the main header line (columns the vocabulary doesn't know, e.g. "Batch")
    for p in pieces:
        if id(p.block) not in main_blocks and abs(_yp(p, s) - y_main) <= 0.6 * h and _headerish(p.text):
            used.append((None, p))
    top = bottom = y_main
    for direction in (1, -1):
        edge = y_main
        while True:
            line = [p for p in pieces if id(p.block) not in {id(q.block) for _, q in used}
                    and 0.6 * h < (_yp(p, s) - edge) * direction <= 1.6 * h]
            if not line or not all(_headerish(p.text) and len(p.text.split()) <= 3 and not re.search(r"\d{2,}", p.text)
                                   for p in line):
                break
            ys = [_yp(p, s) for p in line]
            if max(ys) - min(ys) > 0.6 * h:
                line = [p for p, y in zip(line, ys) if abs(y - min(ys, key=lambda v: abs(v - edge))) <= 0.6 * h]
            used += [(_role(p.text), p) for p in line]
            edge = median(_yp(p, s) for p in line)
            if direction == 1:
                bottom = edge
            else:
                top = edge
            if abs(edge - y_main) > 2.5 * h:
                break

    # group headers: a cell spanning two or more cells on a lower header line
    children: dict[int, str] = {}
    parents: set[int] = set()
    sub_kind = re.compile(r"%|rate|amt|amount|value|rs", re.I)
    for i, (_, p) in enumerate(used):
        g = next((GROUPS[w] for w in re.findall(r"[a-z]+", p.text.lower()) if w in GROUPS), None)
        if not g:
            continue
        lower = sorted((j for j, (_, q) in enumerate(used)
                        if j != i and j not in children and 0.6 * h < _yp(q, s) - _yp(p, s) <= 2.2 * h
                        and sub_kind.search(q.text)), key=lambda j: used[j][1].cx)
        # sub-headers under the group word: inside its box, or the pair of
        # neighbouring sub-headers centred under it (the word "CGST" is
        # narrower than its "Rate | Amt" sub-columns)
        under = [j for j in lower if p.x0 - 0.3 * h <= used[j][1].cx <= p.x1 + 0.3 * h]
        if len(under) < 2:
            for a, b in zip(lower, lower[1:]):
                ca, cb = used[a][1].cx, used[b][1].cx
                if abs(p.cx - (ca + cb) / 2) <= 0.25 * (cb - ca):
                    under = [a, b]
                    break
        if len(under) >= 2:
            parents.add(i)
            for j in under:
                t = used[j][1].text.lower()
                if "%" in t or "rate" in t:
                    children[j] = "discount_rate" if g == "discount" else f"{g}_rate"
                elif re.search(r"amt|amount|value|rs", t):
                    children[j] = "discount" if g == "discount" else f"{g}_amount"

    # stacks: cells above each other ("Taxable" over "Value") form one column
    stacks: list[list[int]] = []
    for i, (_, p) in sorted(enumerate(used), key=lambda e: e[1][1].x0):
        if i in parents:
            continue
        for st in stacks:
            q = used[st[0]][1]
            ov = min(p.x1, q.x1) - max(p.x0, q.x0)
            if ov >= 0.5 * min(p.x1 - p.x0, q.x1 - q.x0) and i not in children and st[0] not in children:
                st.append(i)
                break
        else:
            stacks.append([i])
    cols: list[Column] = []
    for st in stacks:
        members = sorted((used[i] for i in st), key=lambda e: _yp(e[1], s))
        text = " ".join(p.text.strip() for _, p in members)
        role = children.get(st[0]) or _role(text) or next((r for r, _ in members if r), None) or _slug(text)
        cols.append(Column(role, text, min(p.x0 for _, p in members), max(p.x1 for _, p in members)))
    cols.sort(key=lambda c: c.cx)
    # duplicate roles: the left "amount" is the gross amount; others keep their header text
    seen: dict[str, int] = {}
    for c in cols:
        seen[c.role] = seen.get(c.role, 0) + 1
    for role, n in seen.items():
        if n > 1:
            same = [c for c in cols if c.role == role]
            keep = same[-1] if role == "amount" else same[0]
            for c in same:
                if c is not keep:
                    c.role = "gross_amount" if role == "amount" and c is same[0] else _slug(c.header)
    _set_bounds(cols, h)
    return cols, {id(p.block) for _, p in used}, top, bottom


def _set_bounds(cols: list[Column], h: float) -> None:
    for i, c in enumerate(cols):
        c.left = cols[i - 1].right if i else c.x0 - 3 * h
        if i + 1 < len(cols):
            n = cols[i + 1]
            c.right = (c.x1 + n.x0) / 2 if c.x1 < n.x0 else (c.cx + n.cx) / 2
        else:
            c.right = c.x1 + 3 * h


# ------------------------------------------------------------------- body
def _overlaps(p: Piece, cols: list[Column]) -> list[tuple[Column, float]]:
    out = []
    for c in cols:
        ov = min(p.x1, c.right) - max(p.x0, c.left)
        if ov > 0:
            out.append((c, ov))
    return out


def _parses(role: str, text: str) -> bool:
    t = text.strip()
    if role == "quantity":
        return parse_quantity(t) is not None
    if role in PERCENT_ROLES:
        return parse_percent(t) is not None or parse_number(t) is not None
    if role in AMOUNT_ROLES:
        return parse_amount(t) is not None or (role == "discount" and parse_percent(t) is not None)
    return True


@dataclass
class Placed:
    col: Column
    piece: Piece
    adjust: float = 0.0
    reason: str = ""
    note: Optional[str] = None


def _place(p: Piece, cols: list[Column], cfg: ExtractionConfig) -> tuple[list[Placed], Optional[str]]:
    """Put a block in its column. A block whose words fall in different
    columns (OCR joined neighbouring cells, e.g. "5   2,400.00") is split by
    the estimated position of each word, but only when every part that lands
    in a number column reads as a number. A long description running into
    the next column is not split (no digits there) and only loses a little
    confidence."""
    ovs = _overlaps(p, cols)
    if not ovs:
        return [], None
    width = max(p.x1 - p.x0, 1.0)
    best, best_ov = max(ovs, key=lambda e: e[1])
    whole = [Placed(best, p, -cfg.ocr_outside_column_penalty, "cell crosses a column boundary")] \
        if best_ov < 0.6 * width else [Placed(best, p)]
    words = list(re.finditer(r"\S+", p.text))
    if len(words) < 2:
        return whole, None
    n = max(len(p.text), 1)
    groups: list[list] = []   # [column, first char, last char]
    for m in words:
        wx0, wx1 = p.x0 + width * m.start() / n, p.x0 + width * m.end() / n
        col = max(cols, key=lambda c: min(wx1, c.right) - max(wx0, c.left))
        if groups and groups[-1][0] is col:
            groups[-1][2] = m.end()
        else:
            groups.append([col, m.start(), m.end()])
    if len(groups) < 2 or len({id(g[0]) for g in groups}) < len(groups):
        return whole, None
    numeric = [(c, p.text[a:b]) for c, a, b in groups if c.numeric]
    if not numeric or not any(re.search(r"\d", t) for _, t in numeric):
        return whole, None                      # text running into the next column
    if all(_parses(c.role, t) for c, t in numeric):
        note = "split from one OCR line that covered several columns; box estimated"
        return [Placed(c, p.sub(a, b), -cfg.ocr_split_penalty, "split from a merged OCR line", note)
                for c, a, b in groups], None
    return whole, f"OCR read '{p.text}' as one line across columns {', '.join(g[0].header for g in groups)}"


def _lines(pieces: list[Piece], s: float, h: float, cfg: ExtractionConfig) -> list[tuple[list[Piece], float]]:
    """Group pieces into lines by tilt-corrected centre. The slope is
    re-fitted on wide lines, so a perspective-distorted photo whose tilt
    changes down the page is still followed. Returns (pieces, slope)."""
    rest = list(pieces)
    out = []
    while rest:
        first = min(rest, key=lambda p: _yp(p, s))
        y = _yp(first, s)
        line = [p for p in rest if abs(_yp(p, s) - y) <= cfg.ocr_line_tolerance * h]
        y = median(_yp(p, s) for p in line)
        line = [p for p in rest if abs(_yp(p, s) - y) <= cfg.ocr_line_tolerance * h]
        rest = [p for p in rest if all(p is not q for q in line)]
        out.append((sorted(line, key=lambda p: p.x0), s))
        if len(line) >= 3 and max(p.cx for p in line) - min(p.cx for p in line) > 10 * h:
            fitted = _fit([(p.cx, p.cy) for p in line])
            if fitted is not None and abs(fitted - s) < 0.05:
                s = (s + fitted) / 2
    return out


@dataclass
class _Row:
    placed: list[Placed] = field(default_factory=list)
    top: float = 0.0
    bottom: float = 0.0
    problems: list[str] = field(default_factory=list)


def reconstruct(idx: PageIndex, cfg: ExtractionConfig, is_summary: Callable[[str], bool],
                carry: Optional[Geometry] = None) -> Optional[OcrTable]:
    """Rebuild the item table on one OCR page, or None if there is none.
    ``carry``: the previous page's columns, used when this page has no
    header row (a table continued from the previous page)."""
    pieces = _pieces(idx)
    if len(pieces) < 3:
        return None
    h = median(p.h for p in pieces)
    found = _find_header(_header_cells(pieces), h, cfg)
    continued = None
    if found:
        tilt = found[1]
        yref = median(c.cy for _, c in found[0])
        pieces = [p.deskewed(tilt, yref) for p in pieces]          # straighten the whole page
        found = _find_header(_header_cells(pieces), h, cfg) or found
        main, s, residual = found                                   # s: what is left (about 0)
        cols, header_ids, _, band_bottom = _build_columns(main, pieces, s, h)
        body = [p for p in pieces if id(p.block) not in header_ids and _yp(p, s) > band_bottom + 0.5 * h]
        _fit_lanes(cols, [p for p in body if cols[0].left < p.cx < cols[-1].right], h)
        header_text = " | ".join(c.header for c in cols)
        table = OcrTable(idx.page.page_number, header_text, tilt + s, cols)
        if abs(tilt + s) > cfg.ocr_max_tilt:
            table.problems.append(f"page is tilted about {abs(tilt + s) * 57.3:.0f} degrees; rows may be mixed up")
        if residual > cfg.ocr_header_max_residual * h:
            table.problems.append("header cells are not on one straight line (curved or distorted page)")
    elif carry is not None:
        w = idx.page.width
        cols = [Column(r, t, a * w, b * w) for r, t, a, b in carry.columns]
        _set_bounds(cols, h)
        _fit_lanes(cols, pieces, h)
        s, body = 0.0, pieces
        table = OcrTable(idx.page.page_number, " | ".join(c.header for c in cols), 0.0, cols,
                         continued_from=carry.page_number)
        continued = carry.page_number
    else:
        return None

    left, right = cols[0].left, cols[-1].right
    body = [p for p in body if p.x1 > left and p.x0 < right]
    table_width = right - left
    rows: list[_Row] = []
    orphans: list[tuple[list[Placed], float, float, Optional[int]]] = []  # text-only lines
    last_bottom = None
    for line, ls in _lines(body, s, h, cfg):
        top = min(p.y0 - ls * p.cx for p in line)
        bottom = max(p.y1 - ls * p.cx for p in line)
        if last_bottom is not None and top - last_bottom > cfg.ocr_end_gap * h and (rows or table.summaries):
            break
        if last_bottom is None and continued is None and top - (band_bottom if found else top) > cfg.ocr_end_gap * h * 1.5:
            break
        # summary row: Total, CGST @ 9%, Subtotal: ... (unless it also has quantity AND rate)
        label_piece = next((p for p in line if re.match(r"\W*[A-Za-z]", p.text) and is_summary(p.text.strip())), None)
        placed, problems = [], []
        for p in line:
            pl, problem = _place(p, cols, cfg)
            placed += pl
            if problem:
                problems.append(problem)
        has = {pl.col.role for pl in placed if pl.col.numeric and _parses(pl.col.role, pl.piece.text)}
        if label_piece is not None and not ({"quantity", "unit_price"} <= has):
            hit = _summary(idx, line, label_piece, cols)
            if hit:
                table.summaries.append(hit)
            table.reached_summary = True
            last_bottom = bottom
            continue
        if table.reached_summary:
            break
        numeric_cells = [pl for pl in placed if pl.col.numeric]
        index_digits = [pl for pl in placed if pl.col.role == "index" and re.fullmatch(r"\d{1,3}\.?", pl.piece.text.strip())]
        wide = [p for p in line if p.x1 - p.x0 > 0.55 * table_width]
        if wide and not numeric_cells:
            break                                    # footer text across the table
        if numeric_cells or index_digits:
            rows.append(_Row(placed, top, bottom, problems))
        else:
            orphans.append((placed, top, bottom, len(rows) - 1 if rows else None))
        last_bottom = bottom

    _attach_orphans(rows, orphans, h, continued is not None)
    for n, r in enumerate(rows, 1):
        table.rows.append(_to_table_row(idx, table, r, n, cfg))
    if continued is not None:
        if not table.rows or not any(sum(1 for c in r.cells.values() if c.role in NUMBER_ROLES) >= 2 for r in table.rows):
            return None                              # no clear continuation rows: don't guess
        for r in table.rows:
            r.notes.append(f"page {idx.page.page_number} has no header row; columns taken from page {continued}")
            for c in r.cells.values():
                c.adjust -= cfg.ocr_continuation_penalty
                c.adjust_reason = (c.adjust_reason + "; " if c.adjust_reason else "") + "continuation page without header"
    doubtful = [r for r in table.rows if r.problems]
    if table.rows and len(doubtful) > len(table.rows) / 2:
        table.problems.append(f"{len(doubtful)} of {len(table.rows)} rows could not be rebuilt cleanly")
    if not table.reliable:
        for r in table.rows:
            r.problems.append("table layout is unreliable: " + "; ".join(table.problems))
    return table


def _attach_orphans(rows: list[_Row], orphans, h: float, continued: bool) -> None:
    """Text-only lines are wrapped descriptions: join the item row above or
    below, whichever is closer; too close to call -> above, marked doubtful."""
    for placed, top, bottom, above_i in orphans:
        text_only = [pl for pl in placed if not pl.col.numeric]
        if not text_only:
            continue
        below_i = (above_i + 1) if above_i is not None else 0
        above = rows[above_i] if above_i is not None else None
        below = rows[below_i] if below_i < len(rows) else None
        if above is None and (below is None or continued):
            continue                    # text before the first row (or on a continuation page): not a cell
        gap_up = top - above.bottom if above else None
        gap_down = below.top - bottom if below else None
        if above is not None and (gap_down is None or gap_up + 0.3 * h < gap_down):
            target = above
        elif below is not None and (gap_up is None or gap_down + 0.3 * h < gap_up):
            target = below
        else:
            target = above
            target.problems.append(f"'{' '.join(pl.piece.text for pl in text_only)}' is as close to the next row; "
                                   "joined to this one")
        if gap_up is not None and target is above and gap_up > 1.5 * h:
            continue                    # too far: not part of the table
        target.placed += text_only
        target.top, target.bottom = min(target.top, top), max(target.bottom, bottom)


def _summary(idx: PageIndex, line: list[Piece], label: Piece, cols: list[Column]) -> Optional[SummaryLine]:
    """The amount of a Total / tax / subtotal line: inside the label's own
    block ("Subtotal: $1,215.00") or the rightmost money value on the line."""
    for p in sorted(line, key=lambda q: -q.x1):
        text = p.text
        amounts = [a for a in find_amounts(text)]
        if p is label:
            amounts = [a for a in amounts if a.start > 0]
        if amounts:
            a = amounts[-1]
            lab_end = label.start + (len(label.text) if p is not label else a.start)
            return SummaryLine(label.text.strip(), (label.start, lab_end), (p.start + a.start, p.start + a.end),
                               a.value, p)
    return None


def _to_table_row(idx: PageIndex, table: OcrTable, r: _Row, n: int, cfg: ExtractionConfig) -> TableRow:
    by_col: dict[int, list[Placed]] = {}
    for pl in r.placed:
        by_col.setdefault(id(pl.col), []).append(pl)
    row = TableRow(idx.page, None, None, n, "item", "", method="ocr_table", problems=list(r.problems))
    texts, boxes, confs = [], [], []
    for col in table.columns:
        group = sorted(by_col.get(id(col), []), key=lambda pl: (pl.piece.y0, pl.piece.x0))
        if not group:
            if col.role not in ("index", "description") and not col.role.startswith("col_"):
                row.empty_columns.append((col.role, col.header))
            continue
        lines = [pl.piece.text.strip() for pl in group]
        first = group[0].piece
        ev, precision = make_evidence(idx, (first.start, first.end), (first.start, first.end),
                                      f"invoice.line_item.{col.role}.ocr_table",
                                      f"'{col.header}' column, row {n} (table rebuilt from OCR boxes)")
        box = union([pl.piece.obox for pl in group])
        ocr = [pl.piece.block.confidence for pl in group if pl.piece.block.confidence is not None]
        ev.bbox = box
        ev.ocr_confidence = min(ocr) if ocr else None
        if any(pl.piece.estimated for pl in group):
            precision = "estimated"
        elif len(group) > 1:
            precision = "block"
        adjust = min(pl.adjust for pl in group)
        reasons = "; ".join(dict.fromkeys(pl.reason for pl in group if pl.reason))
        notes = [pl.note for pl in group if pl.note]
        if col.numeric and len(group) > 1:
            row.problems.append(f"several values in the '{col.header}' column: {' / '.join(lines)}")
        cell = CellRef(col.role, "\n".join(lines), ev, precision, (idx.page.page_number, first.start),
                       display=" ".join(lines) if len(lines) > 1 else None, adjust=adjust,
                       adjust_reason=reasons, note="; ".join(notes) or None)
        if col.role != "index":
            row.cells[col.role] = cell
        texts.append(f"{col.header}: {' '.join(lines)}")
        boxes.append(box)
        confs += ocr
    desc = row.cells.get("description")
    row.label = (desc.display or desc.text) if desc else ""
    if desc is None:
        row.problems.append("no description text in this row")
    row.row_text = " | ".join(texts)
    row.table_bbox = union(boxes)
    anchor = desc or next(iter(row.cells.values()), None)
    row.source = Evidence(rule_id="invoice.line_item.ocr_table",
                          description=f"line item {n} of the table rebuilt from OCR boxes on page {idx.page.page_number}",
                          page_number=idx.page.page_number,
                          matched_text=anchor.text.split("\n")[0] if anchor else "",
                          bbox=union(boxes), source="ocr", ocr_confidence=min(confs) if confs else None)
    return row
