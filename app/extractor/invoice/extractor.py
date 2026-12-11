"""Invoice extraction (Layer 3, M1).

Strategies, strongest first: ruled-table cells -> label + value (same line /
next line, checked with boxes) -> generic labels chosen by position ->
signature / letterhead heuristics. Every candidate keeps its evidence;
``core.candidates.resolve`` chooses, or reports a conflict.

Line items: digital PDF pages -> Layer 1's ruled tables (unchanged since
M1). Scanned / photographed pages -> tables rebuilt from OCR line boxes
(core/ocr_tables.py, M2). A table that cannot be rebuilt reliably is kept,
marked "uncertain", never silently dropped or guessed.
"""

from __future__ import annotations

import re
from collections import defaultdict
from dataclasses import dataclass
from typing import Optional

from app.extractor.config import ExtractionConfig
from app.extractor.core.candidates import Cand, FieldSpec, flag, missing, new_cand, resolve
from app.extractor.core.layout import DOUBLE_SPACE, SEP_RE, Reading, follow_lines, labeled_values, near
from app.extractor.core.normalize import (
    GSTIN_RE, find_amounts, gstin_checksum_ok, is_money_like, parse_amount, parse_date, parse_number,
    parse_percent, parse_quantity, words_to_number,
)
from app.extractor.core.ocr_tables import AMOUNT_ROLES, PERCENT_ROLES, OcrTable, SummaryLine, reconstruct
from app.extractor.core.page_index import ExactBoxes, PageIndex, make_evidence, union
from app.extractor.core.tables import TableRow, find_item_tables, read_rows
from app.extractor.invoice import fields as L
from app.extractor.invoice.checks import apply_row_checks, ocr_row_checks, run_checks
from app.extractor.schemas import Check, ExtractedField, LineItem
from app.gating.schemas import Issue
from app.gating.validators import COMPANY

H = r"[^\S\n]"
COMPANY_RE = re.compile(COMPANY, re.IGNORECASE)
ID_RE = re.compile(r"[A-Z0-9][A-Z0-9\-/_.]{0,30}[A-Z0-9]|[0-9]", re.IGNORECASE)
WORDS_LINE = re.compile(rf"^{H}*(?:(?:inr|rupees|rs\.?|us{H}+dollars|dollars){H}+)?[A-Za-z][A-Za-z\s,\-]*\bonly\.?{H}*$",
                        re.IGNORECASE | re.MULTILINE)


@dataclass
class Ctx:
    pages: list[PageIndex]
    boxes: Optional[ExactBoxes]
    cfg: ExtractionConfig


# ------------------------------------------------------------------ readers
def read_id(seg: str) -> Optional[Reading]:
    lead = len(seg) - len(seg.lstrip())
    m = ID_RE.match(seg.strip())
    if not m or not any(ch.isdigit() for ch in m.group(0)):
        return None
    return Reading(m.group(0), lead + m.start(), lead + m.end())


def date_reader(order: str):
    def read(seg: str) -> Optional[Reading]:
        d = parse_date(seg, order)
        return Reading(d.iso, d.start, d.end, d.note) if d else None
    return read


def read_text(seg: str) -> Optional[Reading]:
    s = seg.strip().rstrip(",;")
    if len(s) < 2:
        return None
    lead = len(seg) - len(seg.lstrip())
    return Reading(s, lead, lead + len(s))


def read_words(seg: str) -> Optional[Reading]:
    value = words_to_number(seg)
    if value is None:
        return None
    s = seg.strip()
    lead = len(seg) - len(seg.lstrip())
    return Reading(value, lead, lead + len(s))


def trim_name(s: str) -> str:
    """End a name found inside a sentence: after a company suffix, else
    before the next sentence ("... Studio LLC. Net 30" -> "... Studio LLC")."""
    m = COMPANY_RE.search(s)
    if m:
        return s[:m.end()].rstrip(" ,")
    return re.split(r"[.,;](?:\s|$)", s, maxsplit=1)[0].strip()


def looks_like_name(s: str) -> bool:
    s = s.strip()
    if not 3 <= len(s) <= 70 or L.NOT_ADDRESS.search(s) or L.TITLE_LINE.search(s) or ":" in s:
        return False
    if COMPANY_RE.search(s):
        return True
    words = [w for w in s.replace("&", " ").split() if w[:1].isalpha()]
    if not 1 <= len(words) <= 8 or any(ch.isdigit() for ch in s):
        return False
    return sum(w[0].isupper() for w in words) >= max(1, len(words) - 1)


# --------------------------------------------------------------- extractor
class InvoiceExtractor:
    name = "invoice"

    def extract(self, ctx: Ctx) -> tuple[list[ExtractedField], list[LineItem], str, list[Check], list[Issue]]:
        cfg = ctx.cfg
        C: dict[str, list[Cand]] = defaultdict(list)
        issues: list[Issue] = []
        charges: dict[str, Cand] = {}

        generic_dates: list[tuple[PageIndex, object]] = []
        for idx in ctx.pages:
            self._header(ctx, idx, C, generic_dates)
            self._summary_text(ctx, idx, C, charges)
        self._parties(ctx, C)
        items, items_status = self._items(ctx, C, charges, issues)
        self._generic_dates(ctx, C, generic_dates)
        if len(charges) == 1:
            C["other_charges"].append(next(iter(charges.values())))
        elif charges:
            total = round(sum(c.value for c in charges.values()), 2)
            first = min(charges.values(), key=lambda c: c.order)
            labels = ", ".join(f"{k} {c.value:,.2f}" for k, c in charges.items())
            C["other_charges"].append(Cand(total, first.raw, "computed", cfg.method_confidence["computed"],
                                           first.evidence, first.precision, first.order,
                                           [f"sum of {len(charges)} charges: {labels}"], "computed",
                                           f"sum of {labels}"))

        F: dict[str, ExtractedField] = {s.name: resolve(s, C.get(s.name, []), cfg) for s in L.SPECS}
        self._currency(ctx, C, F)
        self._computed_due_date(ctx, F)
        self._validate_fields(F, cfg)
        checks = run_checks(F, items, cfg)
        return [F[s.name] for s in L.SPECS], items, items_status, checks, issues

    # ------------------------------------------------------------- helpers
    def _add(self, ctx: Ctx, C, name: str, idx: PageIndex, method: str, value, context, span, rule: str,
             adjust: float = 0.0, reason: str = "", note: Optional[str] = None) -> Cand:
        ev, precision = make_evidence(idx, context, span, f"invoice.{name}.{rule}", L.SPEC[name].description
                                      if name in L.SPEC else name, ctx.boxes)
        cand = new_cand(ctx.cfg, method, value, idx.text[span[0]:span[1]], ev, precision,
                        (idx.page.page_number, span[0]), adjust=adjust, adjust_reason=reason, note=note)
        C[name].append(cand)
        return cand

    def _labeled(self, ctx, C, name, idx, label_re, reader):
        for hit in labeled_values(idx, label_re, reader):
            self._add(ctx, C, name, idx, hit.method, hit.value, hit.context, hit.span, hit.method, note=hit.note)

    # --------------------------------------------------------- header fields
    def _header(self, ctx: Ctx, idx: PageIndex, C, generic_dates) -> None:
        order = ctx.cfg.date_order
        self._labeled(ctx, C, "invoice_number", idx, L.LABELS["invoice_number"], read_id)
        self._labeled(ctx, C, "invoice_date", idx, L.LABELS["invoice_date"], date_reader(order))
        self._labeled(ctx, C, "due_date", idx, L.LABELS["due_date"], date_reader(order))
        self._labeled(ctx, C, "po_reference", idx, L.LABELS["po_reference"], read_id)
        self._labeled(ctx, C, "payment_terms", idx, L.LABELS["payment_terms"], read_text)
        self._labeled(ctx, C, "place_of_supply", idx, L.LABELS["place_of_supply"], read_text)
        for m in L.TERMS_PATTERN.finditer(idx.text):
            self._add(ctx, C, "payment_terms", idx, "pattern", m.group(0).strip(), m.span(), m.span(), "pattern")
        for hit in labeled_values(idx, L.LABELS["generic_date"], date_reader(order)):
            line_start, _ = idx.line_bounds(hit.context[0])
            if L.OTHER_DATE_PREFIX.search(idx.text[line_start:hit.context[0]]):
                continue
            generic_dates.append((idx, hit))
        self._labeled(ctx, C, "amount_in_words", idx, L.WORDS_LABEL, read_words)
        for m in WORDS_LINE.finditer(idx.text):
            value = words_to_number(m.group(0))
            if value is not None:
                s = m.start() + len(m.group(0)) - len(m.group(0).lstrip())
                self._add(ctx, C, "amount_in_words", idx, "pattern", value, (s, m.end()), (s, m.end()), "pattern")

    def _generic_dates(self, ctx: Ctx, C, generic_dates) -> None:
        """A plain "Date"/"Dated" label: take the one nearest the invoice number."""
        if not generic_dates:
            return
        anchor = max(C.get("invoice_number", []), key=lambda c: c.confidence, default=None)

        def distance(item):
            idx, hit = item
            if anchor is None or anchor.evidence.bbox is None or anchor.evidence.page_number != idx.page.page_number:
                return (idx.page.page_number * 1e6 + hit.context[0], )
            b = idx.block_at(hit.span[0])
            if b is None:
                return (1e9, )
            a = anchor.evidence.bbox
            ax, ay = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
            bx, by = (b.bbox[0] + b.bbox[2]) / 2, (b.bbox[1] + b.bbox[3]) / 2
            return (((ax - bx) ** 2 + (ay - by) ** 2) ** 0.5, )

        ranked = sorted(generic_dates, key=distance)
        for rank, (idx, hit) in enumerate(ranked):
            adjust, reason = (0.0, "") if rank == 0 else (-0.25, "another 'Date' label is nearer the invoice number")
            self._add(ctx, C, "invoice_date", idx, "label_generic", hit.value, hit.context, hit.span,
                      "generic", adjust, reason, note=hit.note)

    # -------------------------------------------------------- summary (text)
    def _summary_text(self, ctx: Ctx, idx: PageIndex, C, charges) -> None:
        text = idx.text
        pos = 0
        while pos < len(text):
            line_start, line_end = idx.line_bounds(pos)
            starts = [line_start] + [m.end() for m in DOUBLE_SPACE.finditer(text, line_start, line_end)]
            for s in starts:
                label_text = text[s:line_end]
                name = L.summary_field(label_text)
                if not name:
                    continue
                label_end = s + next(p for f, p in L.SUMMARY if f == name).match(label_text).end()
                seg_end = DOUBLE_SPACE.search(text, label_end, line_end)
                seg_end = line_end if seg_end is None else seg_end.start()
                amounts = [a for a in find_amounts(text[label_end:line_end]) if a.start < 40]
                method = "label_same_line"
                if amounts:
                    a = amounts[0]
                    span = (label_end + a.start, label_end + a.end)
                else:
                    nxt = idx.next_line(line_end - 1 if line_end > line_start else line_end)
                    if not nxt:
                        continue
                    a = parse_amount(text[nxt[0]:nxt[1]])
                    lb, vb = idx.block_at(s), idx.block_at(nxt[0])
                    if not a or not is_money_like(a) or not lb or not vb or not near(lb, vb):
                        continue
                    lead = len(text[nxt[0]:nxt[1]]) - len(text[nxt[0]:nxt[1]].lstrip())
                    span = (nxt[0] + lead, nxt[0] + lead + len(a.text))
                    method = "label_next_line"
                self._summary_cand(ctx, idx, C, charges, name, method, s, span, a.value, text[s:seg_end])
            pos = line_end + 1

    def _summary_cand(self, ctx: Ctx, idx: PageIndex, C, charges, name: str, method: str, label_start: int,
                      span: tuple[int, int], value: float, label_text: str) -> None:
        context = (label_start, span[1])
        anchor = (idx.page.page_number, label_start)
        if name == "grand_total_generic":
            self._add(ctx, C, "grand_total", idx, method, value, context, span, "generic_total",
                      -0.10, "generic 'Total' label").anchor = anchor
            return
        if name == "other_charges":
            key = re.sub(r"\W+", " ", label_text.split(":")[0]).strip().lower()
            ev, precision = make_evidence(idx, context, span, "invoice.other_charges", "Other charge", ctx.boxes)
            cand = new_cand(ctx.cfg, method, value, idx.text[span[0]:span[1]], ev, precision,
                            (idx.page.page_number, span[0]))
            cand.anchor = anchor
            if key not in charges or cand.confidence > charges[key].confidence:
                charges[key] = cand
            return
        self._add(ctx, C, name, idx, method, value, context, span, method).anchor = anchor
        if name in ("cgst_amount", "sgst_amount", "igst_amount"):
            m = re.search(r"(\d{1,2}(?:\.\d{1,2})?)\s*%", idx.text[label_start:span[0]])
            if m:
                pspan = (label_start + m.start(), label_start + m.end())
                self._add(ctx, C, name.replace("_amount", "_rate"), idx, method, float(m.group(1)),
                          context, pspan, method)

    # ---------------------------------------------------------------- parties
    def _parties(self, ctx: Ctx, C) -> None:
        sections: list[tuple[int, int, int]] = []  # (page, start, end) of labelled sections
        for idx in ctx.pages[:2]:
            for kind, label_re in (("supplier", L.SUPPLIER_LABEL), ("customer", L.CUSTOMER_LABEL),
                                   ("shipping", L.SHIP_LABEL)):
                for m in label_re.finditer(idx.text):
                    first, method = self._section_start(idx, m)
                    if not first:
                        continue
                    lines = follow_lines(idx, first, L.SECTION_STOP)
                    sections.append((idx.page.page_number, m.start(), lines[-1][1]))
                    self._party_fields(ctx, C, idx, kind, lines, method, m.start())
        first_idx = ctx.pages[0] if ctx.pages else None
        if first_idx is not None:
            self._letterhead(ctx, C, first_idx)
            for m in GSTIN_RE.finditer(first_idx.text):
                inside = any(p == first_idx.page.page_number and s <= m.start() <= e for p, s, e in sections)
                if not inside:
                    self._add(ctx, C, "supplier_gstin", first_idx, "pattern", m.group(1), m.span(), m.span(),
                              "unassigned", note="GSTIN outside any customer / consignee section, "
                                                 "taken as the supplier's")
                    break
        for idx in ctx.pages:
            for m in L.SIGNATURE.finditer(idx.text):
                if looks_like_name(m.group("v")):
                    self._add(ctx, C, "supplier_name", idx, "signature", m.group("v").strip(), m.span(),
                              m.span("v"), "signature")
            for m in L.PAYABLE_TO.finditer(idx.text):
                name = trim_name(m.group("v"))
                if looks_like_name(name):
                    span = (m.start("v"), m.start("v") + len(name))
                    self._add(ctx, C, "supplier_name", idx, "payable_to", name, (m.start(), span[1]), span,
                              "payable_to")

    def _section_start(self, idx: PageIndex, m: re.Match) -> tuple[Optional[tuple[int, int]], str]:
        text = idx.text
        _, line_end = idx.line_bounds(m.start())
        sep = SEP_RE.match(text, m.end(), line_end)
        seg = DOUBLE_SPACE.search(text, sep.end(), line_end)
        seg_end = seg.start() if seg else line_end
        if text[sep.end():seg_end].strip():
            return (sep.end(), seg_end), "label_same_line"
        nxt = idx.next_line(m.end())
        if not nxt:
            return None, ""
        lb, vb = idx.block_at(m.start()), idx.block_at(nxt[0])
        if not lb or not vb or not (vb is lb or near(lb, vb)):
            return None, ""
        seg = DOUBLE_SPACE.search(text, nxt[0], nxt[1])
        return (nxt[0], seg.start() if seg else nxt[1]), "label_next_line"

    def _party_fields(self, ctx: Ctx, C, idx: PageIndex, kind: str, lines, method: str, label_start: int,
                      adjust: float = 0.0, reason: str = "") -> None:
        text = idx.text
        rule = method
        name_line = lines[0]
        raw = text[name_line[0]:name_line[1]]
        lead = len(raw) - len(raw.lstrip())
        ms = re.match(r"M/s\.?\s*", raw.strip(), re.IGNORECASE)
        start = name_line[0] + lead + (ms.end() if ms else 0)
        end = name_line[0] + len(raw.rstrip().rstrip(",;"))
        name_text = text[start:end]
        if L.SECTION_STOP.search(name_text) or L.TITLE_LINE.search(name_text):
            return  # the "section" runs straight into another label: not a party section
        if name_text.strip() and not L.NOT_ADDRESS.search(name_text) and not GSTIN_RE.search(name_text) \
                and len(name_text) >= 2:
            self._add(ctx, C, f"{kind}_name", idx, method, name_text.strip(), (label_start, end), (start, end),
                      rule, adjust, reason)
        for s, e in lines:
            g = GSTIN_RE.search(text, s, e)
            if g:
                self._add(ctx, C, f"{kind}_gstin", idx, method, g.group(1), (label_start, g.end()), g.span(),
                          rule, adjust, reason)
                break
        run: list[tuple[int, int]] = []
        for s, e in lines[1:]:
            line = text[s:e]
            if L.NOT_ADDRESS.search(line) or GSTIN_RE.search(line):
                if run:
                    break
                continue
            run.append((s, e))
        if run:
            value = ", ".join(text[s:e].strip().rstrip(",") for s, e in run)
            span = (run[0][0], run[-1][1])
            ev, precision = make_evidence(idx, (label_start, span[1]), span, f"invoice.{kind}_address.{rule}",
                                          L.SPEC[f"{kind}_address"].description, ctx.boxes)
            # Box only the address lines: on OCR rows the text between them
            # also holds the other column ("Invoice #: ...").
            parts = [make_evidence(idx, seg, seg, "", "", ctx.boxes) for seg in run]
            boxes = [e.bbox for e, _ in parts if e.bbox]
            if boxes:
                ev.bbox = union(boxes)
                precision = parts[0][1] if len(parts) == 1 else "block"
            raw = "\n".join(text[s:e].strip() for s, e in run)  # its lines, joined
            C[f"{kind}_address"].append(new_cand(ctx.cfg, method, value, raw, ev, precision,
                                                 (idx.page.page_number, span[0]), adjust=adjust,
                                                 adjust_reason=reason, provenance="normalized"))

    def _letterhead(self, ctx: Ctx, C, idx: PageIndex) -> None:
        """First name-like line at the top of page 1, before any party label."""
        text = idx.text
        first_label = min([m.start() for r in (L.SUPPLIER_LABEL, L.CUSTOMER_LABEL, L.SHIP_LABEL)
                           for m in r.finditer(text)] + [len(text)])
        pos, seen = 0, 0
        while pos < first_label and seen < 12:
            ls, le = idx.line_bounds(pos)
            for s, e in self._line_segments(text, ls, le):
                seg = text[s:e].strip()
                if looks_like_name(seg) and not L.SECTION_STOP.search(seg) and \
                        not any(p.search(seg) for p in L.LABELS.values()):
                    lines = follow_lines(idx, (s, e), L.SECTION_STOP)
                    company = bool(COMPANY_RE.search(seg))
                    self._party_fields(ctx, C, idx, "supplier", lines, "letterhead", s,
                                       0.10 if company else 0.0, "name has a company suffix (Ltd, LLC ...)")
                    return
            seen += 1
            pos = le + 1

    @staticmethod
    def _line_segments(text: str, s: int, e: int) -> list[tuple[int, int]]:
        out, pos = [], s
        for m in DOUBLE_SPACE.finditer(text, s, e):
            if text[pos:m.start()].strip():
                out.append((pos, m.start()))
            pos = m.end()
        if text[pos:e].strip():
            out.append((pos, e))
        return out

    # ------------------------------------------------------------ line items
    def _items(self, ctx: Ctx, C, charges, issues: list[Issue]) -> tuple[list[LineItem], str]:
        cfg = ctx.cfg
        items: list[LineItem] = []
        saw_table = False
        ocr_tables: list[OcrTable] = []
        carry = None
        for idx in ctx.pages:
            if idx.page.method == "ocr":
                # scanned / photographed page: rebuild the table from OCR boxes
                table = reconstruct(idx, cfg, lambda t: L.summary_field(t) is not None, carry)
                carry = None
                if table is None:
                    continue
                ocr_tables.append(table)
                for line in table.summaries:
                    self._ocr_summary(ctx, idx, C, charges, line)
                for row in table.rows:
                    items.append(self._ocr_item(ctx, row, len(items) + 1))
                self._drop_item_row_totals(idx, table, C, charges, issues)
                if table.rows and not table.reached_summary:
                    carry = table.geometry(idx.page.width)   # may continue on the next page
                continue
            carry = None
            # digital page: Layer 1 ruled tables (M1 path, unchanged)
            for table, roles, header in find_item_tables(idx.page):
                saw_table = True
                for row in read_rows(idx, ctx.boxes, table, roles, header, lambda t: L.summary_field(t) is not None):
                    if row.kind == "summary":
                        self._summary_row(ctx, idx, C, charges, row)
                    else:
                        items.append(self._item(ctx, row, len(items) + 1))
        unreliable = [t for t in ocr_tables if not t.reliable]
        empty = [t for t in ocr_tables if not t.rows and not t.summaries]
        if unreliable or (empty and not items):
            bad = unreliable or empty
            pages = sorted({t.page_number for t in bad})
            why = "; ".join(dict.fromkeys(p for t in unreliable for p in t.problems)) or \
                "an item-table header was found but no item rows could be rebuilt under it"
            issues.append(Issue(code="line_items_uncertain", severity="warning", pages=pages,
                                message=f"Item table on scanned page(s) {', '.join(map(str, pages))} could not be "
                                        f"rebuilt reliably: {why}. Rows that were read are kept and marked for review."))
            return items, "uncertain"
        if items:
            return items, "extracted"
        ocr_pages = [i.page.page_number for i in ctx.pages if i.page.method == "ocr"]
        if ocr_pages and not saw_table:
            issues.append(Issue(code="line_items_not_found", severity="info", pages=ocr_pages,
                                message="No item-table header (a description column and a quantity / amount "
                                        "column) was found on the scanned pages. Totals and header fields were "
                                        "still read."))
            return items, "not_found"
        issues.append(Issue(code="line_items_not_found", severity="info",
                            message="No item table with a description and quantity/amount header was found."))
        return items, "not_found"

    def _summary_row(self, ctx: Ctx, idx: PageIndex, C, charges, row: TableRow) -> None:
        name = L.summary_field(row.label)
        label = row.cells.get("label")
        cols = sorted((int(k[3:]), c) for k, c in row.cells.items() if k.startswith("col"))
        amounts = [(c, parse_amount(c.text)) for _, c in cols if label is None or c.text != label.text]
        amounts = [(c, a) for c, a in amounts if a and is_money_like(a)]
        if not name or not amounts:
            return
        cell, a = amounts[-1]  # the amount column is the last one with money in it
        span = (cell.order[1], cell.order[1] + len(cell.text))
        label_span = idx.find(label.text, 0, row.table_bbox) if label else None
        context = (min(label_span[0], span[0]), max(label_span[1], span[1])) if label_span else span
        cand = new_cand(ctx.cfg, "table", a.value, cell.text, cell.evidence, cell.precision, cell.order,
                        adjust=-0.10 if name == "grand_total_generic" else 0.0,
                        adjust_reason="generic 'Total' row")
        cand.evidence = cand.evidence.model_copy(update={
            "matched_text": idx.text[context[0]:context[1]].strip()[:300],
            "rule_id": f"invoice.{name}.table", "description": f"{row.label} (table row)"})
        if name == "grand_total_generic":
            C["grand_total"].append(cand)
        elif name == "other_charges":
            key = re.sub(r"\W+", " ", row.label).strip().lower()
            if key not in charges or cand.confidence > charges[key].confidence:
                charges[key] = cand
        else:
            C[name].append(cand)
            if name in ("cgst_amount", "sgst_amount", "igst_amount") and label_span:
                m = re.search(r"(\d{1,2}(?:\.\d{1,2})?)\s*%", idx.text[label_span[0]:label_span[1]])
                if m:
                    pspan = (label_span[0] + m.start(), label_span[0] + m.end())
                    self._add(ctx, C, name.replace("_amount", "_rate"), idx, "table", float(m.group(1)),
                              label_span, pspan, "table")

    def _item(self, ctx: Ctx, row: TableRow, index: int) -> LineItem:
        cfg = ctx.cfg
        item = LineItem(index=index, page_number=row.page.page_number, table_index=row.table_index,
                        row_index=row.row_index)
        readers = {
            "description": lambda t: t, "hsn_sac": lambda t: t, "unit": lambda t: t,
            "quantity": lambda t: (parse_quantity(t) or (None,))[0],
            "unit_price": lambda t: (a.value if (a := parse_amount(t)) else None),
            "amount": lambda t: (a.value if (a := parse_amount(t)) else None),
            "discount": lambda t: (a.value if (a := parse_amount(t)) else parse_percent(t)),
            "tax_rate": parse_percent,
        }
        types = {"quantity": "number", "unit_price": "amount", "amount": "amount", "discount": "amount",
                 "tax_rate": "percent"}
        for role, cell in row.cells.items():
            if role not in readers:
                continue
            spec = FieldSpec(role, role.replace("_", " "), role in ("description", "amount"), types.get(role, "text"))
            value = readers[role](cell.text)
            if value is None:
                f = resolve(spec, [], cfg)
                f.status, f.raw_value, f.source, f.bbox_precision = "uncertain", cell.text, cell.evidence, cell.precision
                f.note = f"could not read a {types.get(role, 'value')} from '{cell.text}'"
            else:
                f = resolve(spec, [new_cand(cfg, "table", value, cell.text, cell.evidence, cell.precision,
                                            cell.order)], cfg)
            item.cells[role] = f
            if role == "quantity" and "unit" not in row.cells and (q := parse_quantity(cell.text)) and q[1]:
                unit = FieldSpec("unit", "unit", False, "text")
                uf = resolve(unit, [new_cand(cfg, "table", q[1], cell.text, cell.evidence, cell.precision,
                                             cell.order, provenance="normalized")], cfg)
                item.cells["unit"] = uf

        q, p, amt = (item.cells.get(k) for k in ("quantity", "unit_price", "amount"))
        if all(f is not None and isinstance(f.value, float) for f in (q, p, amt)) and "discount" not in item.cells:
            expected = round(q.value * p.value, 2)
            diff = round(amt.value - expected, 2)
            ok = abs(diff) <= cfg.row_tolerance
            item.checks.append(Check(code="row_amount", description="quantity x unit price = amount",
                                     passed=ok, severity="warning", fields=["quantity", "unit_price", "amount"],
                                     expected=expected, actual=amt.value, difference=diff,
                                     message=f"{q.value:g} x {p.value:,.2f} = {expected:,.2f}, row says {amt.value:,.2f}"))
            if not ok:
                item.status = "uncertain"
                for f in (q, p, amt):
                    flag(f, "warning", "row does not add up (quantity x unit price != amount)", cfg)
        if any(f.status != "found" for f in item.cells.values()):
            item.status = "uncertain"
        return item

    # ------------------------------------------- OCR tables (scans, photos)
    def _ocr_summary(self, ctx: Ctx, idx: PageIndex, C, charges, line: SummaryLine) -> None:
        """A Total / tax / subtotal line inside a table rebuilt from OCR boxes."""
        name = L.summary_field(line.label)
        if not name:
            return
        target = "grand_total" if name == "grand_total_generic" else name
        a0, a1 = line.amount_span
        l0, l1 = line.label_span
        page = idx.page.page_number
        pool = list(charges.values()) if target == "other_charges" else C.get(target, [])
        # The same printed line already read from the page text with the same
        # value: one reading, not two.
        if any(c.order == (page, a0) or (c.anchor == (page, l0) and abs(float(c.value) - line.value) < 0.005)
               for c in pool):
            return
        # The page text put a DIFFERENT amount on this label's line: on a tilted
        # scan Layer 1 can join a label with the next row's amount. The
        # tilt-corrected table is the better reading of this line; the text
        # reading is dropped and the reason recorded.
        dropped = [c for c in pool if c.anchor == (page, l0)]
        if target == "other_charges":
            for k in [k for k, c in charges.items() if c in dropped]:
                del charges[k]
        elif dropped:
            C[target] = [c for c in C[target] if c not in dropped]
        between = idx.text[l1:a0] if l1 <= a0 else "\n"
        context = (l0, a1) if "\n" not in between and len(between) < 80 else (a0, a1)
        ev, precision = make_evidence(idx, context, (a0, a1), f"invoice.{name}.ocr_table",
                                      f"{line.label} (table row rebuilt from OCR boxes)", None)
        cand = new_cand(ctx.cfg, "ocr_table", line.value, idx.text[a0:a1], ev, precision, (idx.page.page_number, a0),
                        adjust=-0.10 if name == "grand_total_generic" else 0.0, adjust_reason="generic 'Total' row")
        cand.anchor = (page, l0)
        for c in dropped:
            cand.factors.append(f"page-text reading {c.raw!r} for '{line.label}' dropped: the tilt-corrected "
                                f"table puts {line.value:,.2f} on that line")
        if name == "other_charges":
            key = re.sub(r"\W+", " ", line.label.split(":")[0]).strip().lower()
            if key not in charges or cand.confidence > charges[key].confidence:
                charges[key] = cand
            return
        C[target].append(cand)
        if name in ("cgst_amount", "sgst_amount", "igst_amount"):
            m = re.search(r"(\d{1,2}(?:\.\d{1,2})?)\s*%", idx.text[l0:l1])
            if m:
                self._add(ctx, C, name.replace("_amount", "_rate"), idx, "ocr_table", float(m.group(1)),
                          (l0, l1), (l0 + m.start(), l0 + m.end()), "ocr_table")

    @staticmethod
    def _drop_item_row_totals(idx: PageIndex, table: OcrTable, C, charges, issues: list[Issue]) -> None:
        """An item described "Total Station Survey Kit" or "Discount Coupon
        Book" has a quantity and a rate, so the table keeps it as an item; the
        page-text reader saw a "Total" / "Discount" label on that line. Such
        readings are dropped, and the result says so."""
        page = idx.page.page_number
        rows = {(page, r.cells["description"].order[1]): r.label for r in table.rows if "description" in r.cells}
        for name in list(C):
            for c in [c for c in C[name] if c.anchor in rows]:
                C[name].remove(c)
                issues.append(Issue(code="item_row_not_a_total", severity="info", pages=[page],
                                    message=f"'{rows[c.anchor]}' is an item row (it has a quantity and a rate), so "
                                            f"its amount {c.raw} was not used as {name.replace('_', ' ')}."))
        for key in [k for k, c in charges.items() if c.anchor in rows]:
            del charges[key]

    @staticmethod
    def _read_ocr_cell(role: str, text: str) -> tuple[str, str, object]:
        """(cell name, value type, value or None) for one OCR table cell."""
        t = text.strip()
        if role == "quantity":
            q = parse_quantity(t)
            return role, "number", q[0] if q else None
        if role in PERCENT_ROLES:
            v = parse_percent(t)
            return role, "percent", v if v is not None else parse_number(t)
        if role == "discount":
            a = parse_amount(t)
            if a is None and (pct := parse_percent(t)) is not None:
                return "discount_rate", "percent", pct
            return role, "amount", a.value if a else None
        if role in AMOUNT_ROLES:
            a = parse_amount(t)
            return role, "amount", a.value if a else None
        return role, "id" if role == "hsn_sac" else "text", t or None

    def _ocr_item(self, ctx: Ctx, row: TableRow, index: int) -> LineItem:
        cfg = ctx.cfg
        item = LineItem(index=index, page_number=row.page.page_number, table_index=None, row_index=row.row_index,
                        method="ocr_table", source=row.source, row_text=row.row_text)
        for role, cell in row.cells.items():
            name, vtype, value = self._read_ocr_cell(role, cell.display or cell.text)
            spec = FieldSpec(name, name.replace("_", " "), name in ("description", "amount"), vtype)
            if value is None:
                f = resolve(spec, [], cfg)
                f.status, f.raw_value, f.source, f.bbox_precision = "uncertain", cell.text, cell.evidence, cell.precision
                f.method = "ocr_table"
                f.note = f"could not read a {vtype} from '{cell.text}'"
                article = "an" if vtype[0] in "aeiou" else "a"
                row.problems.append(f"'{cell.text}' in the {role.replace('_', ' ')} column is not {article} {vtype}")
            else:
                f = resolve(spec, [new_cand(cfg, "ocr_table", value, cell.text, cell.evidence, cell.precision,
                                            cell.order, adjust=cell.adjust, adjust_reason=cell.adjust_reason,
                                            note=cell.note)], cfg)
            item.cells[name] = f
            if role == "quantity" and "unit" not in row.cells and (q := parse_quantity(cell.text)) and q[1]:
                unit = FieldSpec("unit", "unit", False, "text")
                item.cells["unit"] = resolve(unit, [new_cand(cfg, "ocr_table", q[1], cell.text, cell.evidence,
                                                             cell.precision, cell.order, adjust=cell.adjust,
                                                             adjust_reason=cell.adjust_reason,
                                                             provenance="normalized")], cfg)
        for role, header in row.empty_columns:
            name, vtype, _ = self._read_ocr_cell(role, "")
            if name in item.cells:
                continue
            item.cells[name] = missing(FieldSpec(name, name.replace("_", " "), name == "amount", vtype),
                                       note=f"the '{header}' column is empty in this row (OCR found no text "
                                            f"there); not filled in")
            if name in ("quantity", "unit_price", "amount", "taxable_value", "gross_amount"):
                row.problems.append(f"'{header}' is empty in this row")

        item.checks = ocr_row_checks(item.cells, cfg)
        apply_row_checks(item.cells, item.checks, cfg)
        if row.problems or any(c.passed is False for c in item.checks) or \
                any(f.status in ("uncertain", "conflict", "invalid") for f in item.cells.values()):
            item.status = "uncertain"
        item.note = "; ".join(dict.fromkeys(row.problems + row.notes)) or None
        return item

    # --------------------------------------------------- derived / validated
    def _currency(self, ctx: Ctx, C, F: dict[str, ExtractedField]) -> None:
        gt = F["grand_total"]
        cands = []
        if gt.status in ("found", "uncertain") and gt.raw_value and (a := parse_amount(gt.raw_value)) and a.currency:
            cands.append(Cand(a.currency, gt.raw_value, gt.method or "pattern", gt.confidence, gt.source,
                              gt.bbox_precision, (gt.source.page_number, 0),
                              [f"currency of the grand total ({gt.raw_value!r}): {gt.confidence:.2f}"], "normalized"))
        tokens = re.compile(r"₹|\brs\.?(?=\s*\d)|\binr\b|\brupees\b|\$|\busd\b|€|\beur\b|£|\bgbp\b", re.IGNORECASE)
        codes = {"₹": "INR", "rs": "INR", "rs.": "INR", "inr": "INR", "rupees": "INR", "$": "USD", "usd": "USD",
                 "€": "EUR", "eur": "EUR", "£": "GBP", "gbp": "GBP"}
        found: dict[str, tuple[PageIndex, re.Match]] = {}
        for idx in ctx.pages:
            for m in tokens.finditer(idx.text):
                found.setdefault(codes[m.group(0).lower()], (idx, m))
        if len(found) == 1:
            code, (idx, m) = next(iter(found.items()))
            ev, precision = make_evidence(idx, m.span(), m.span(), "invoice.currency.pattern", "Currency", ctx.boxes)
            cands.append(new_cand(ctx.cfg, "pattern", code, m.group(0), ev, precision,
                                  (idx.page.page_number, m.start()), provenance="normalized"))
        F["currency"] = resolve(L.SPEC["currency"], cands, ctx.cfg)

    def _computed_due_date(self, ctx: Ctx, F: dict[str, ExtractedField]) -> None:
        due, inv, terms = F["due_date"], F["invoice_date"], F["payment_terms"]
        if due.status != "missing" or inv.status not in ("found", "uncertain") or terms.status not in ("found", "uncertain"):
            return
        m = re.search(r"(\d{1,3})\s*days|net\s*(\d{1,3})", str(terms.value), re.IGNORECASE)
        if not m:
            return
        from datetime import date, timedelta
        days = int(m.group(1) or m.group(2))
        value = (date.fromisoformat(str(inv.value)) + timedelta(days=days)).isoformat()
        conf = ctx.cfg.method_confidence["computed"]
        F["due_date"] = due.model_copy(update={
            "status": "found" if conf >= ctx.cfg.found_threshold else "uncertain",
            "value": value, "raw_value": terms.raw_value, "provenance": "computed", "method": "computed",
            "confidence": conf, "source": terms.source, "bbox_precision": terms.bbox_precision,
            "confidence_factors": [f"computed from other fields: {conf:.2f}"],
            "note": f"computed: invoice date {inv.value} + {days} days from payment terms '{terms.value}'; "
                    f"no due date is printed"})

    def _validate_fields(self, F: dict[str, ExtractedField], cfg: ExtractionConfig) -> None:
        for name in ("supplier_gstin", "customer_gstin", "shipping_gstin"):
            f = F[name]
            if f.status in ("found", "uncertain"):
                if gstin_checksum_ok(str(f.value)):
                    flag(f, "valid", "GSTIN check digit is correct", cfg)
                else:
                    flag(f, "warning", "GSTIN check digit does not match (misread, typo or not a real GSTIN)", cfg)
        for name in ("invoice_date", "due_date"):
            f = F[name]
            if f.status in ("found", "uncertain") and f.value:
                year = int(str(f.value)[:4])
                if not 2000 <= year <= 2100:
                    flag(f, "warning", f"unusual year {year}", cfg)
                else:
                    flag(f, "valid", "valid calendar date", cfg)
