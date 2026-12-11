"""M2 real-world validation: run Layers 1-3 on invoices and compare every
extracted value with a MANUALLY VERIFIED answer key.

    python tests/evaluate_invoices.py init sample_documents/real_invoices            # write answer-key templates
    python tests/evaluate_invoices.py init sample_documents/real_invoices --prefill  # ... pre-filled, still unverified
    python tests/evaluate_invoices.py run  sample_documents/real_invoices            # evaluate, write the report

Answer keys are ``*.expected.json`` files next to the documents (or in
``--keys DIR``). One per document:

    {"file": "acme_0042.pdf", "verified": true, "verified_by": "RK", "kind": "scan",
     "header": {"invoice_number": "AC/0042", "invoice_date": "2026-11-27", "grand_total": 33040.0,
                "igst_amount": null},
     "line_items": [{"description": "Steel Rack 4 Shelf", "hsn_sac": "9403", "quantity": 5,
                     "unit_price": 2400.0, "amount": {"value": 12000.0, "page": 1, "bbox": [500, 340, 560, 352]}}]}

  * a value      = what is PRINTED on the document (amounts / rates as numbers, dates YYYY-MM-DD)
  * null         = NOT printed on the document: extracting nothing is right, extracting a value is
                   "spurious" (or "computed" when the extractor marks it as worked out, not read)
  * key left out = not evaluated
  * {"value": v, "page": n, "bbox": [x0, y0, x1, y1]} = also check the evidence location
    (page units of Layer 1: PDF points for PDFs, pixels for images)
  * "kind" must be digital, scan or photo (chosen by the person, never guessed)
  * files with "verified": false or any "TODO" left are refused

Scoring. Every printed value is one of:
  correct            right value, status found
  correct_flagged    right value, but marked uncertain / invalid (sent to review)
  incorrect          WRONG value with status found (a silent error: the worst case)
  incorrect_flagged  wrong value, marked uncertain / invalid
  missing            nothing extracted (status missing or conflict, row not found, document skipped)
Missing values are never counted as correct. Values that are not printed
are scored separately: absent_ok (left empty), computed (worked out by the
extractor and marked provenance "computed", e.g. a due date from "Net 30")
or spurious (a value read for something that is not printed).

Nothing here changes extraction: the production code is only called. Output
(it contains document values and page images, so it stays local and
git-ignored): output/validation/<run>/report.md, results.json, boxes/*.png.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import time
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any, Optional

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.extractor import extract_document  # noqa: E402
from app.extractor.config import EXTRACTOR_VERSION  # noqa: E402
from app.extractor.core.normalize import parse_amount  # noqa: E402
from app.extractor.invoice.fields import SPEC  # noqa: E402
from app.extractor.schemas import ExtractedField, ExtractionResult, LineItem  # noqa: E402
from app.gating import gate_document  # noqa: E402
from app.gating.__main__ import _collect  # noqa: E402
from app.parser import parse_document  # noqa: E402
from app.parser.schemas import ParsedDocument  # noqa: E402
from app.utils.ocr_config import OUTPUT_DIR  # noqa: E402

NUMBER_TOL = 0.005

# ------------------------------------------------------------ vocabulary
TEMPLATE_HEADER = ["invoice_number", "invoice_date", "due_date", "po_reference", "supplier_name", "supplier_gstin",
                   "customer_name", "customer_gstin", "place_of_supply", "subtotal", "discount", "cgst_rate",
                   "cgst_amount", "sgst_rate", "sgst_amount", "igst_rate", "igst_amount", "total_tax", "round_off",
                   "grand_total", "amount_in_words"]
TEMPLATE_CELLS = ["description", "hsn_sac", "quantity", "unit", "unit_price", "discount", "discount_rate",
                  "taxable_value", "cgst_rate", "cgst_amount", "sgst_rate", "sgst_amount", "igst_rate", "igst_amount",
                  "amount"]
CELL_TYPES = {"description": "text", "unit": "unit", "batch": "id", "expiry": "text", "hsn_sac": "id", "index": "id"}
NUMERIC_CELLS = {"quantity", "unit_price", "discount", "discount_rate", "taxable_value", "tax_rate", "tax_amount",
                 "cgst_rate", "cgst_amount", "sgst_rate", "sgst_amount", "igst_rate", "igst_amount", "amount",
                 "gross_amount"}
KNOWN_CELLS = set(CELL_TYPES) | NUMERIC_CELLS

HEADER_CATEGORY = {"subtotal": "header totals", "discount": "header totals", "total_tax": "header totals",
                   "round_off": "header totals", "other_charges": "header totals", "other_tax": "header taxes",
                   "amount_in_words": "header totals", "grand_total": "grand total"}
for _t in ("cgst", "sgst", "igst"):
    HEADER_CATEGORY[f"{_t}_rate"] = HEADER_CATEGORY[f"{_t}_amount"] = "header taxes"
CELL_CATEGORY = {"description": "item description", "quantity": "item quantity", "unit": "item unit",
                 "hsn_sac": "item HSN/SAC", "unit_price": "item rate", "discount": "item discount",
                 "discount_rate": "item discount", "taxable_value": "item taxable value",
                 "amount": "item line total", "gross_amount": "item line total"}
for _t in ("cgst", "sgst", "igst", "tax"):
    CELL_CATEGORY[f"{_t}_rate"] = CELL_CATEGORY[f"{_t}_amount"] = f"item {_t.upper() if _t != 'tax' else 'GST'}"

PRINTED = ("correct", "correct_flagged", "incorrect", "incorrect_flagged", "missing")
NOT_PRINTED = ("absent_ok", "computed", "spurious")
# digital: PDF with a text layer (M1 path); scan: scanned PDF or scanner image;
# photo: camera / phone picture. Chosen by the person who checks the document.
KINDS = ("digital", "scan", "photo")
OUTCOME_COLOR = {"correct": (0, 150, 60), "correct_flagged": (230, 140, 0), "incorrect": (220, 0, 0),
                 "incorrect_flagged": (220, 0, 160), "spurious": (120, 0, 220)}


def header_category(name: str) -> str:
    return HEADER_CATEGORY.get(name, "header fields")


def value_type(scope: str, name: str) -> str:
    if scope == "header":
        return SPEC[name].value_type if name in SPEC else "text"
    return "number" if name in NUMERIC_CELLS else CELL_TYPES.get(name, "text")


# --------------------------------------------------------------- keys
def key_parts(v: Any) -> tuple[Any, Optional[int], Optional[list[float]]]:
    """(value, page, bbox) of an answer-key entry."""
    if isinstance(v, dict):
        return v.get("value"), v.get("page"), v.get("bbox")
    return v, None, None


def key_errors(key: dict) -> list[str]:
    """Why an answer key cannot be used (empty list: usable)."""
    errs = []
    if key.get("verified") is not True:
        errs.append('not verified ("verified": true missing)')
    if "TODO" in json.dumps(key):
        errs.append('"TODO" values left')
    if not key.get("file"):
        errs.append('"file" missing')
    if key.get("kind") not in KINDS and key.get("kind") != "TODO":   # TODO is reported above
        errs.append(f'"kind" must be one of {", ".join(KINDS)} (got {key.get("kind")!r})')
    for name in key.get("header", {}):
        if name not in SPEC:
            errs.append(f"unknown header field '{name}'")
    for i, row in enumerate(key.get("line_items", []), 1):
        for name in row:
            if name not in KNOWN_CELLS:
                errs.append(f"row {i}: unknown cell '{name}'")
    for scope, entries in [("header", key.get("header", {}).items())] + \
            [(f"row {i}", r.items()) for i, r in enumerate(key.get("line_items", []), 1)]:
        for name, v in entries:
            val, page, bbox = key_parts(v)
            if bbox is not None and (len(bbox) != 4 or bbox[0] >= bbox[2] or bbox[1] >= bbox[3] or page is None):
                errs.append(f"{scope} {name}: bbox needs page and [x0, y0, x1, y1]")
            vt = value_type("header" if scope == "header" else "item", name)
            if val is not None and vt in ("amount", "number", "percent") and _num(val) is None:
                errs.append(f"{scope} {name}: '{val}' is not a number")
    return errs


def load_keys(folder: Path, keys_dir: Optional[Path]) -> tuple[list[tuple[Path, dict]], list[tuple[str, str]]]:
    usable, refused = [], []
    for kf in sorted((keys_dir or folder).glob("*.expected.json")):
        try:
            key = json.loads(kf.read_text(encoding="utf-8"))
        except ValueError as e:
            refused.append((kf.name, f"not valid JSON: {e}"))
            continue
        errs = key_errors(key)
        doc = folder / key.get("file", "")
        if not errs and not doc.is_file():
            errs.append(f"document '{key.get('file')}' not found in {folder}")
        if errs:
            refused.append((kf.name, "; ".join(errs)))
        else:
            usable.append((doc, key))
    return usable, refused


# ---------------------------------------------------------- comparing
def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        a = parse_amount(v)
        return float(a.value) if a is not None else None
    return None


def norm_text(s: Any) -> str:
    s = str(s).casefold().replace("–", "-").replace("—", "-").replace("’", "'")
    s = re.sub(r"[\s,]+", " ", s)
    return s.strip(" .;:")


def norm_id(s: Any) -> str:
    if isinstance(s, float) and s.is_integer():
        s = int(s)
    return re.sub(r"\s+", "", str(s)).upper().strip(".")


def same_value(vtype: str, expected: Any, got: Any) -> bool:
    if got is None:
        return False
    if vtype in ("amount", "number", "percent"):
        e, g = _num(expected), _num(got)
        return e is not None and g is not None and abs(e - g) <= NUMBER_TOL
    if vtype in ("id", "gstin", "currency"):
        return norm_id(expected) == norm_id(got)
    if vtype == "unit":
        return norm_text(expected).rstrip("s.") == norm_text(got).rstrip("s.")
    if vtype == "date":
        return str(expected).strip() == str(got).strip()
    return norm_text(expected) == norm_text(got)


def similarity(a: Any, b: Any) -> float:
    return round(SequenceMatcher(None, norm_text(a), norm_text(b)).ratio(), 2)


def classify(expected: Any, field: Optional[ExtractedField], vtype: str) -> str:
    got = field.value if field is not None else None
    if expected is None:
        if got is None:
            return "absent_ok"
        # Not printed, but worked out and marked as such by the extractor (a due
        # date from "Net 30", a sum of charges): not a false reading.
        return "computed" if field.provenance == "computed" else "spurious"
    if got is None:
        return "missing"
    flagged = field.status != "found"
    if same_value(vtype, expected, got):
        return "correct_flagged" if flagged else "correct"
    return "incorrect_flagged" if flagged else "incorrect"


def _indian(v: float) -> str:
    whole, frac = f"{abs(v):.2f}".split(".")
    head, tail = whole[:-3], whole[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    if head:
        groups.insert(0, head)
    return ",".join(groups + [tail]) + "." + frac


def printed_in_text(vtype: str, expected: Any, text: str) -> Optional[bool]:
    """Is the expected value visible in the page text (Layer 1 output)?
    None: can't tell (dates and words can be printed in many forms)."""
    if expected is None or vtype in ("date",):
        return None
    if vtype in ("amount", "number", "percent"):
        v = _num(expected)
        if v is None or (v.is_integer() and abs(v) < 100):
            return None     # "4" or "18" appears all over a page: can't tell
        forms = {f"{v:,.2f}", f"{v:.2f}", _indian(v), f"{v:,.1f}", f"{v:.1f}"}
        if v.is_integer():
            forms |= {f"{int(v):,}", str(int(v))}
        return any(re.search(rf"(?<![\d.,]){re.escape(f)}(?![\d]|[.,]\d)", text) for f in forms)
    if vtype in ("id", "gstin", "currency"):
        return norm_id(expected) in norm_id(text)
    return norm_text(expected) in norm_text(text)


# ------------------------------------------------------------ evidence
def _inside(inner, outer, tol: float) -> bool:
    return (inner[0] >= outer[0] - tol and inner[1] >= outer[1] - tol and inner[2] <= outer[2] + tol
            and inner[3] <= outer[3] + tol)


def evidence_problems(field: ExtractedField, doc: ParsedDocument, item: Optional[LineItem] = None) -> list[str]:
    """Automatic evidence checks for an extracted value."""
    ev = field.source
    if ev is None:
        return ["no evidence"]
    pages = {p.page_number: p for p in doc.pages}
    page = pages.get(ev.page_number)
    if page is None:
        return [f"evidence on page {ev.page_number}, which the document does not have"]
    probs = []
    if ev.matched_text not in page.text:
        probs.append("evidence text is not in the page text")
    b = ev.bbox
    if b is None:
        probs.append("no bounding box")
    else:
        tol = 0.01 * max(page.width, page.height)
        if b[0] >= b[2] or b[1] >= b[3]:
            probs.append("empty bounding box")
        if not _inside(b, (0, 0, page.width, page.height), tol):
            probs.append("box outside the page")
        if item is not None and item.source is not None and item.source.bbox is not None:
            if ev.page_number != item.page_number:
                probs.append("cell evidence on another page than its row")
            elif not _inside(b, item.source.bbox, 1.0):
                probs.append("cell box outside its row box")
    return probs


def box_located(field: Optional[ExtractedField], page: Optional[int], bbox) -> Optional[bool]:
    """Against a box from the answer key: right page, and the centre of one box inside the other."""
    if bbox is None or field is None or field.source is None or field.source.bbox is None:
        return None
    if page is not None and field.source.page_number != page:
        return False
    g, e = field.source.bbox, bbox

    def centre_in(a, b):
        cx, cy = (a[0] + a[2]) / 2, (a[1] + a[3]) / 2
        return b[0] - 2 <= cx <= b[2] + 2 and b[1] - 2 <= cy <= b[3] + 2

    return centre_in(g, e) or centre_in(e, g)


# --------------------------------------------------------- likely cause
def likely_cause(rec: dict, ctx: dict) -> tuple[str, str]:
    """(class, explanation) for a value that is not plainly correct. A
    guess from the evidence available, for a person to confirm."""
    r: ExtractionResult = ctx["result"]
    o, scope, vt = rec["outcome"], rec["scope"], rec["vtype"]
    field: Optional[ExtractedField] = rec.pop("_field", None)
    if r.status in ("skipped", "failed"):
        return f"document_{r.status}", f"extraction {r.status}: {r.status_reason}"
    in_text = printed_in_text(vt, rec["expected"], ctx["text"])
    if o == "spurious":
        return "wrong_label_or_cell", "a value was extracted for something the document does not print"
    if o == "correct_flagged":
        why = field.note or "; ".join(field.confidence_factors)
        return "flagged_for_review", f"right value, marked {field.status} (confidence {field.confidence:.2f}): {why}"
    if scope == "item" and rec["row_match"] is None:
        st = r.line_items_status
        if st in ("not_found", "not_supported"):
            return "no_item_table", f"no item table found (line_items_status '{st}'): header row not recognised"
        return "row_not_extracted", "this row was not extracted (merged into another row, or the table ended early)"
    if o == "missing":
        if field is not None and field.status == "conflict":
            alts = ", ".join(a.raw_value for a in field.alternatives[:3])
            return "conflict", f"several readings with similar confidence, none chosen ({alts})"
        empty = bool(field is not None and field.note and "empty" in field.note)
        if empty and in_text is not True:
            return "cell_empty_in_ocr", "the cell was read as empty: OCR returned no text there (faint, small or missed)"
        if in_text is True:
            if scope == "item":
                return "cell_not_assigned", ("the value is in the OCR text but was not placed in this row / column"
                                             + (" (cell read as empty)" if empty else ""))
            return "label_not_recognised", "the value is in the page text, but no label rule picked it up"
        if in_text is False:
            return "not_in_text", "the value is not in the page text: OCR missed or misread it, or it is printed in another form"
        return "not_found", "not found (this value type is not searched in the page text)"
    # incorrect / incorrect_flagged
    got = rec["extracted"]
    if vt in ("text", "id", "gstin", "unit") and similarity(rec["expected"], got) >= 0.75 and in_text is False:
        return "ocr_misread", f"close to the expected value (similarity {similarity(rec['expected'], got)}): likely OCR misread"
    if in_text is True:
        return "wrong_value_chosen", "the right value is on the page, but another text was chosen (label, column or row)"
    if in_text is False:
        return "not_in_text", "the expected value is not in the page text: OCR misread it, or it is printed in another form"
    return "wrong_value", "wrong value"


# ----------------------------------------------------------- row matching
def align_rows(expected: list[dict], items: list[LineItem]) -> list[tuple[Optional[int], Optional[int]]]:
    """Pair expected rows with extracted rows, keeping order (rows can be
    missed or extra). Score: description similarity + equal line total."""
    def score(e: dict, it: LineItem) -> float:
        ed, _, _ = key_parts(e.get("description"))
        xd = it.cells.get("description").value if "description" in it.cells else None
        ea, _, _ = key_parts(e.get("amount"))
        xa = it.cells.get("amount").value if "amount" in it.cells else None
        amount_eq = 1.0 if ea is not None and same_value("number", ea, xa) else 0.0
        if ed is None or xd is None:
            return amount_eq
        return 0.7 * similarity(ed, xd) + 0.3 * amount_eq

    n, m = len(expected), len(items)
    best = [[0.0] * (m + 1) for _ in range(n + 1)]
    move = [[""] * (m + 1) for _ in range(n + 1)]
    for i in range(n + 1):
        for j in range(m + 1):
            opts = []
            if i:
                opts.append((best[i - 1][j], "e"))
            if j:
                opts.append((best[i][j - 1], "x"))
            if i and j:
                s = score(expected[i - 1], items[j - 1])
                if s >= 0.45:
                    opts.append((best[i - 1][j - 1] + s, "p"))
            if opts:
                best[i][j], move[i][j] = max(opts)
    pairs, i, j = [], n, m
    while i or j:
        mv = move[i][j]
        if mv == "p":
            pairs.append((i - 1, j - 1)); i, j = i - 1, j - 1
        elif mv == "e":
            pairs.append((i - 1, None)); i -= 1
        else:
            pairs.append((None, j - 1)); j -= 1
    return pairs[::-1]


# -------------------------------------------------------- one document
def _record(doc_name, kind, scope, row, row_match, name, expected_entry, field, doc, item=None) -> dict:
    exp, page, bbox = key_parts(expected_entry)
    vt = value_type(scope, name)
    outcome = classify(exp, field, vt)
    rec = {"document": doc_name, "kind": kind, "scope": scope, "row": row, "row_match": row_match, "field": name,
           "category": header_category(name) if scope == "header" else CELL_CATEGORY.get(name, f"item {name}"),
           "vtype": vt, "expected": exp, "outcome": outcome,
           "extracted": field.value if field is not None else None,
           "raw": field.raw_value if field is not None else None,
           "status": field.status if field is not None else None,
           "confidence": round(field.confidence, 4) if field is not None else None,
           "method": field.method if field is not None else None,
           "page": field.source.page_number if field is not None and field.source else None,
           "bbox": list(field.source.bbox) if field is not None and field.source and field.source.bbox else None,
           "bbox_precision": field.bbox_precision if field is not None else None,
           "evidence_problems": None, "located": box_located(field, page, bbox), "_field": field}
    if field is not None and field.value is not None:
        rec["evidence_problems"] = evidence_problems(field, doc, item)
    return rec


def evaluate_document(doc_name: str, parsed: ParsedDocument, result: ExtractionResult, key: dict) -> dict:
    kind = key.get("kind") or ("digital" if all(p.method == "native" for p in parsed.pages) else "scan")
    ctx = {"result": result, "text": "\n".join(p.text for p in parsed.pages)}
    records, rows = [], []
    for name, entry in key.get("header", {}).items():
        records.append(_record(doc_name, kind, "header", None, None, name, entry, result.field(name), parsed))
    exp_rows = key.get("line_items", [])
    for e_i, x_i in align_rows(exp_rows, result.line_items):
        item = result.line_items[x_i] if x_i is not None else None
        if e_i is None:
            rows.append({"document": doc_name, "expected_row": None, "extracted_row": item.index, "outcome": "extra",
                         "item_status": item.status, "row_text": item.row_text})
            continue
        row_recs = [_record(doc_name, kind, "item", e_i + 1, item.index if item else None, name, entry,
                            item.cells.get(name) if item else None, parsed, item)
                    for name, entry in exp_rows[e_i].items()]
        records += row_recs
        outs = {r["outcome"] for r in row_recs}
        if item is None:
            ro = "missed"
        elif outs <= {"correct", "absent_ok", "computed"}:
            ro = "exact"
        elif outs <= {"correct", "correct_flagged", "absent_ok", "computed"}:
            ro = "exact_flagged"
        else:
            ro = "partial"
        rows.append({"document": doc_name, "expected_row": e_i + 1, "extracted_row": item.index if item else None,
                     "outcome": ro, "item_status": item.status if item else None,
                     "row_text": item.row_text if item else None,
                     "cells_correct": sum(r["outcome"] == "correct" for r in row_recs),
                     "cells_printed": sum(r["outcome"] in PRINTED for r in row_recs)})
    for rec in records:
        if rec["outcome"] in ("correct", "absent_ok", "computed"):
            rec.pop("_field", None)
            rec["cause_class"], rec["cause"] = None, None
        else:
            rec["cause_class"], rec["cause"] = likely_cause(rec, ctx)
    return {"document": doc_name, "kind": kind, "note": key.get("note", ""), "status": result.status,
            "status_reason": result.status_reason, "gating_status": result.gating_status,
            "gating_route": result.gating_route, "line_items_status": result.line_items_status,
            "page_methods": [p.method for p in parsed.pages],
            "ocr_confidence": [p.ocr_mean_confidence for p in parsed.pages if p.ocr_mean_confidence is not None],
            "rows_expected": len(exp_rows), "rows_extracted": len(result.line_items),
            "records": records, "rows": rows}


# ------------------------------------------------------------ summary
def _counts(records: list[dict]) -> dict:
    c = {k: 0 for k in PRINTED + NOT_PRINTED}
    for r in records:
        c[r["outcome"]] += 1
    printed = sum(c[k] for k in PRINTED)
    c["printed"] = printed
    c["strict_accuracy"] = round(c["correct"] / printed, 4) if printed else None
    c["value_accuracy"] = round((c["correct"] + c["correct_flagged"]) / printed, 4) if printed else None
    c["silent_error_rate"] = round(c["incorrect"] / printed, 4) if printed else None
    return c


def summarize(docs: list[dict]) -> dict:
    recs = [r for d in docs for r in d["records"]]
    rows = [r for d in docs for r in d["rows"]]
    by = lambda key: {k: _counts([r for r in recs if r[key] == k]) for k in sorted({r[key] for r in recs})}
    ev = [r for r in recs if r["evidence_problems"] is not None]
    problems: dict[str, int] = {}
    for r in ev:
        for p in r["evidence_problems"]:
            problems[p] = problems.get(p, 0) + 1
    located = [r["located"] for r in recs if r["located"] is not None]
    causes: dict[str, int] = {}
    for r in recs:
        if r.get("cause_class"):
            causes[r["cause_class"]] = causes.get(r["cause_class"], 0) + 1
    row_counts = {k: sum(r["outcome"] == k for r in rows) for k in ("exact", "exact_flagged", "partial", "missed", "extra")}
    expected_rows = sum(d["rows_expected"] for d in docs)
    return {"overall": _counts(recs),
            "header": _counts([r for r in recs if r["scope"] == "header"]),
            "items": _counts([r for r in recs if r["scope"] == "item"]),
            "by_category": by("category"),
            "by_field": {k: _counts([r for r in recs if f"{r['scope']}:{r['field']}" == k])
                         for k in sorted({f"{r['scope']}:{r['field']}" for r in recs})},
            "by_kind": by("kind"),
            "rows": dict(row_counts, expected=expected_rows, extracted=sum(d["rows_extracted"] for d in docs),
                         strict_row_accuracy=round(row_counts["exact"] / expected_rows, 4) if expected_rows else None,
                         value_row_accuracy=round((row_counts["exact"] + row_counts["exact_flagged"]) / expected_rows, 4)
                         if expected_rows else None),
            "evidence": {"checked": len(ev), "ok": sum(not r["evidence_problems"] for r in ev), "problems": problems,
                         "located_checked": len(located), "located_ok": sum(located)},
            "causes": dict(sorted(causes.items(), key=lambda e: -e[1]))}


# ------------------------------------------------------------- report
def _pct(x: Optional[float]) -> str:
    return "-" if x is None else f"{100 * x:.1f}%"


def _show(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:,.2f}" if not v.is_integer() or abs(v) >= 1000 else f"{v:g}"
    return str(v).replace("\n", " / ").replace("|", "\\|")


def _count_table(title: str, groups: dict[str, dict]) -> list[str]:
    out = [f"| {title} | printed | correct | correct, flagged | incorrect (silent) | incorrect, flagged | missing "
           "| strict acc. | value acc. | not printed: empty / computed / spurious |", "|---|---|---|---|---|---|---|---|---|---|"]
    for k, c in groups.items():
        out.append(f"| {k} | {c['printed']} | {c['correct']} | {c['correct_flagged']} | {c['incorrect']} | "
                   f"{c['incorrect_flagged']} | {c['missing']} | {_pct(c['strict_accuracy'])} | "
                   f"{_pct(c['value_accuracy'])} | {c['absent_ok']} / {c['computed']} / {c['spurious']} |")
    return out


CAUSE_TEXT = {
    "document_skipped": "Layer 2 did not send the document to the invoice extractor",
    "document_failed": "extraction failed with an error",
    "no_item_table": "no item table found on the page",
    "row_not_extracted": "item row not extracted",
    "cell_not_assigned": "value in the OCR text, not placed in its row / column",
    "cell_empty_in_ocr": "cell read as empty (OCR returned no text there)",
    "label_not_recognised": "value in the page text, label not recognised",
    "not_in_text": "value not in the page text (OCR missed / misread, or another print form)",
    "not_found": "not found (type not searchable in text)",
    "conflict": "competing readings, none chosen",
    "ocr_misread": "OCR misread (close to the right value)",
    "wrong_value_chosen": "right value on the page, another text chosen",
    "wrong_value": "wrong value",
    "wrong_label_or_cell": "value extracted for something not printed",
    "flagged_for_review": "right value, but flagged for review",
}


def write_report(run: dict, out: Path) -> str:
    s, docs = run["summary"], run["documents"]
    o, rows, ev = s["overall"], s["rows"], s["evidence"]
    L = [f"# M2 validation report: {run['title']}", "",
         f"- Run: {run['created']}, extractor `{run['extractor_version']}`, documents folder `{run['folder']}`",
         f"- Documents evaluated: {len(docs)}; answer keys refused: {len(run['refused'])}",
         f"- Extraction mode: {'forced (Layer 2 review ignored)' if run['force'] else 'as in production (Layer 2 decides)'}",
         "", "Scores count only values printed on the documents. Missing values are never counted as correct.",
         "**strict** = right value AND status found. **value** = right value, including values flagged for review. "
         "**incorrect (silent)** = wrong value with status found: the errors a reviewer would not be pointed to.", "",
         "## 1. Overall", "",
         f"| | printed values | strict accuracy | value accuracy | missing | incorrect (silent) | incorrect, flagged | correct, flagged |",
         "|---|---|---|---|---|---|---|---|"]
    for name in ("overall", "header", "items"):
        c = s[name]
        L.append(f"| {name} | {c['printed']} | {_pct(c['strict_accuracy'])} | {_pct(c['value_accuracy'])} | "
                 f"{c['missing']} | {c['incorrect']} | {c['incorrect_flagged']} | {c['correct_flagged']} |")
    L += ["", f"Not printed on the documents: {o['absent_ok']} correctly left empty, {o['computed']} computed by the "
              f"extractor and marked `computed` (e.g. a due date from 'Net 30'; not scored), {o['spurious']} spurious values.", "",
          "**Line items (row level)**", "",
          "| expected rows | extracted rows | exact | exact, some cells flagged | partly wrong / missing | missed | extra | strict row acc. | value row acc. |",
          "|---|---|---|---|---|---|---|---|---|",
          f"| {rows['expected']} | {rows['extracted']} | {rows['exact']} | {rows['exact_flagged']} | {rows['partial']} | "
          f"{rows['missed']} | {rows['extra']} | {_pct(rows['strict_row_accuracy'])} | {_pct(rows['value_row_accuracy'])} |",
          "", "## 2. By category", ""]
    L += _count_table("category", s["by_category"])
    L += ["", "## 3. By document kind", ""] + _count_table("kind", s["by_kind"])
    L += ["", "## 4. By document", "",
          "| document | kind | Layer 2 | result | line items | rows exp. / got | strict acc. | value acc. | missing | incorrect |",
          "|---|---|---|---|---|---|---|---|---|---|"]
    for d in docs:
        c = _counts(d["records"])
        L.append(f"| {d['document']} | {d['kind']} | {d['gating_status']} -> {d['gating_route']} | {d['status']} | "
                 f"{d['line_items_status']} | {d['rows_expected']} / {d['rows_extracted']} | {_pct(c['strict_accuracy'])} | "
                 f"{_pct(c['value_accuracy'])} | {c['missing']} | {c['incorrect'] + c['incorrect_flagged']} |")
    L += ["", "## 5. Evidence and bounding boxes", "",
          f"- Extracted values with evidence checked: {ev['checked']}; all checks passed: {ev['ok']}",
          "  (text really on the page, box present, inside the page, cell box inside its row box and on the row's page)"]
    for p, n in ev["problems"].items():
        L.append(f"  - {p}: {n}")
    L.append(f"- Boxes compared with a box in the answer key: {ev['located_checked']}; at the right place: {ev['located_ok']}"
             if ev["located_checked"] else "- No answer key gives boxes, so locations were not compared with a manual box.")
    L.append("- Page images with the extracted boxes (green correct, orange flagged, red wrong, purple spurious): "
             "`boxes/`")
    L += ["", "## 6. Failures by likely cause", "",
          "Causes are worked out from the evidence (is the expected value in Layer 1's text? what did the extractor "
          "note?). They are pointers for a person to confirm, not proof.", "", "| likely cause | values |", "|---|---|"]
    for k, n in s["causes"].items():
        L.append(f"| {CAUSE_TEXT.get(k, k)} (`{k}`) | {n} |")
    L += ["", "## 7. Every value that is not plainly correct", "",
          "| document | where | field | expected | extracted (raw) | status / conf. | outcome | likely cause |",
          "|---|---|---|---|---|---|---|---|"]
    whole_doc = {}
    for d in docs:
        if d["status"] in ("skipped", "failed"):
            c = _counts(d["records"])
            whole_doc[d["document"]] = (c["printed"], d["status_reason"])
            continue
        for r in d["records"]:
            if r["outcome"] in ("correct", "absent_ok", "computed"):
                continue
            where = "header" if r["scope"] == "header" else f"row {r['row']}" + (
                f" (got row {r['row_match']})" if r["row_match"] not in (None, r["row"]) else "")
            raw = f"{_show(r['extracted'])} ({_show(r['raw'])})" if r["raw"] not in (None, _show(r["extracted"])) \
                else _show(r["extracted"])
            st = f"{r['status']} {r['confidence']:.2f}" if r["status"] else "-"
            L.append(f"| {d['document']} | {where} | {r['field']} | {_show(r['expected'])} | {raw} | {st} | "
                     f"{r['outcome']} | {_show(r['cause'])} |")
    if whole_doc:
        L += ["", "**Documents not extracted (all their printed values count as missing):**", ""]
        L += [f"- {name}: {n} values. {_show(why)}" for name, (n, why) in whole_doc.items()]
    extra = [r for d in docs for r in d["rows"] if r["outcome"] == "extra"]
    if extra:
        L += ["", "**Extracted rows with no matching expected row:**", ""]
        L += [f"- {r['document']} row {r['extracted_row']} ({r['item_status']}): {_show(r['row_text'])}" for r in extra]
    if run["refused"]:
        L += ["", "## Answer keys not used", ""] + [f"- `{n}`: {why}" for n, why in run["refused"]]
    text = "\n".join(L) + "\n"
    (out / "report.md").write_text(text, encoding="utf-8")
    return text


def draw_boxes(path: Path, parsed: ParsedDocument, d: dict, out: Path) -> list[str]:
    """Page images with the extracted boxes coloured by outcome (for checking evidence by eye)."""
    from PIL import Image, ImageDraw
    import io
    from app.web.server import _render_page

    written = []
    for page in parsed.pages:
        recs = [r for r in d["records"] if r["bbox"] and r["page"] == page.page_number and r["outcome"] in OUTCOME_COLOR]
        if not recs:
            continue
        png = _render_page(path, page.page_number, parsed.file_type)
        if png is None:
            continue
        img = Image.open(io.BytesIO(png)).convert("RGB")
        k = img.width / page.width
        draw = ImageDraw.Draw(img)
        for r in recs:
            x0, y0, x1, y1 = (v * k for v in r["bbox"])
            draw.rectangle((x0, y0, x1, y1), outline=OUTCOME_COLOR[r["outcome"]], width=2)
            tag = r["field"] if r["scope"] == "header" else f"{r['row']}.{r['field']}"
            draw.text((x0, max(0, y0 - 11)), tag, fill=OUTCOME_COLOR[r["outcome"]])
        name = f"{Path(d['document']).stem}_p{page.page_number}.png"
        img.save(out / "boxes" / name)
        written.append(name)
    return written


# ---------------------------------------------------------------- run
def process(path: Path, cache: Path, reparse: bool, force: bool) -> tuple[ParsedDocument, ExtractionResult]:
    """Layers 1-3, one document at a time (one OCR model in memory). Layer 1
    results are cached by file hash, so a re-run skips OCR."""
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    cached = cache / f"{digest}.parsed.json"
    if cached.exists() and not reparse:
        parsed = ParsedDocument.model_validate_json(cached.read_text(encoding="utf-8"))
    else:
        parsed = parse_document(path)
        cached.write_text(parsed.model_dump_json(), encoding="utf-8")
    return parsed, extract_document(parsed, gate_document(parsed), force=force)


def run(folder: Path, keys_dir: Optional[Path], out_root: Path, title: str, force: bool = False,
        reparse: bool = False, images: bool = True) -> dict:
    keys, refused = load_keys(folder, keys_dir)
    out = out_root / datetime.now().strftime("%Y%m%d_%H%M%S")
    (out / "boxes").mkdir(parents=True, exist_ok=True)
    cache = out_root / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    docs = []
    for path, key in keys:
        t0 = time.perf_counter()
        parsed, result = process(path, cache, reparse, force)
        d = evaluate_document(path.name, parsed, result, key)
        d["seconds"] = round(time.perf_counter() - t0, 1)
        if images:
            d["box_images"] = draw_boxes(path, parsed, d, out)
        docs.append(d)
        print(f"  {path.name}: {d['status']}, line items {d['line_items_status']} ({d['seconds']} s)")
    result = {"title": title, "created": datetime.now().isoformat(timespec="seconds"), "folder": str(folder),
              "extractor_version": EXTRACTOR_VERSION, "force": force, "refused": refused,
              "summary": summarize(docs), "documents": docs}
    (out / "results.json").write_text(json.dumps(result, indent=1, default=str), encoding="utf-8")
    write_report(result, out)
    result["out_dir"] = str(out)
    return result


# --------------------------------------------------------------- init
def template(name: str, kind: str, prefill: Optional[ExtractionResult] = None) -> dict:
    t = {"file": name, "verified": False, "verified_by": "", "kind": kind, "note": "",
         "_help": ["Replace every TODO with the value PRINTED on the document (amounts and rates as numbers, "
                   "dates as YYYY-MM-DD).",
                   "null = not printed on the document. Delete a key to leave it out of the evaluation.",
                   "Optional: {\"value\": v, \"page\": 1, \"bbox\": [x0, y0, x1, y1]} to also check the evidence box.",
                   "kind: \"digital\" (PDF with a text layer), \"scan\" (scanned PDF or scanner image) or "
                   "\"photo\" (camera / phone picture).",
                   "Set \"verified\": true only after checking every value against the document itself."],
         "header": {f: "TODO" for f in TEMPLATE_HEADER},
         "line_items": [{c: "TODO" for c in TEMPLATE_CELLS}]}
    if prefill is not None:
        t["_prefilled"] = ("Values were COPIED FROM THE EXTRACTOR as a starting point. They may be wrong. "
                           "Check every one against the document; TODO marks values it did not find.")
        for f in TEMPLATE_HEADER:
            fld = prefill.field(f)
            if fld is not None and fld.value is not None:
                t["header"][f] = fld.value
        if prefill.line_items:
            t["line_items"] = [{c: (it.cells[c].value if c in it.cells and it.cells[c].value is not None else "TODO")
                                for c in TEMPLATE_CELLS} for it in prefill.line_items]
    return t


def init(folder: Path, keys_dir: Optional[Path], out_root: Path, prefill: bool) -> int:
    kdir = keys_dir or folder
    have = {json.loads(k.read_text(encoding="utf-8")).get("file") for k in kdir.glob("*.expected.json")}
    cache = out_root / "cache"
    cache.mkdir(parents=True, exist_ok=True)
    n = 0
    for path in _collect([str(folder)]):
        if path.suffix.lower() == ".json" or path.name in have:
            continue
        # The kind is NOT guessed: a PNG may be a scan or a photo, a PDF may hold
        # a photo. The person checking the document chooses it.
        result = process(path, cache, False, True)[1] if prefill else None
        (kdir / f"{path.name}.expected.json").write_text(json.dumps(template(path.name, "TODO", result), indent=2,
                                                                     ensure_ascii=False), encoding="utf-8")
        n += 1
        print(f"  wrote {path.name}.expected.json")
    print(f"{n} answer-key template(s) written to {kdir}. Fill them in from the documents, then set \"verified\": true.")
    return 0


def main(argv: Optional[list[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="M2 validation of invoice extraction against verified answer keys")
    ap.add_argument("command", choices=("run", "init"))
    ap.add_argument("folder", type=Path, nargs="?", default=ROOT / "sample_documents" / "real_invoices")
    ap.add_argument("--keys", type=Path, default=None, help="folder with the *.expected.json files (default: folder)")
    ap.add_argument("--out", type=Path, default=OUTPUT_DIR / "validation")
    ap.add_argument("--title", default=None)
    ap.add_argument("--force", action="store_true", help="extract even when Layer 2 sent a document to review")
    ap.add_argument("--reparse", action="store_true", help="run Layer 1 (OCR) again instead of using the cache")
    ap.add_argument("--no-images", action="store_true")
    ap.add_argument("--prefill", action="store_true", help="init: pre-fill templates from the extractor (unverified)")
    a = ap.parse_args(argv)
    if not a.folder.is_dir():
        print(f"Folder not found: {a.folder}")
        return 1
    if a.command == "init":
        return init(a.folder, a.keys, a.out, a.prefill)
    r = run(a.folder, a.keys, a.out, a.title or a.folder.name, a.force, a.reparse, not a.no_images)
    o = r["summary"]["overall"]
    print(f"\n{len(r['documents'])} document(s), {o['printed']} printed values: strict {_pct(o['strict_accuracy'])}, "
          f"value {_pct(o['value_accuracy'])}, missing {o['missing']}, silent errors {o['incorrect']}")
    for name, why in r["refused"]:
        print(f"  key not used: {name}: {why}")
    print(f"Report: {r['out_dir']}\\report.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
