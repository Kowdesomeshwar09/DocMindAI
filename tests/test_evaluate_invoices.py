"""The M2 validation tool (tests/evaluate_invoices.py) must score honestly:
missing is never correct, wrong-but-confident is counted apart, values that
are not printed are scored separately, rows are paired even when one is
missed or extra, and unverified answer keys are refused. Fast: hand-built
OCR pages from test_ocr_tables, no OCR run.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from tests import evaluate_invoices as E
from tests.test_ocr_tables import ITEMS, doc, invoice, ocr_page, run

KEY_HEADER = {"invoice_number": "STT/26-27/0142", "invoice_date": "2026-12-05", "cgst_amount": 2520.0,
              "sgst_amount": 2520.0, "igst_amount": None, "grand_total": 33040.0}
KEY_ROWS = [{"description": "Steel Rack 4 Shelf", "hsn_sac": "9403", "quantity": 5, "unit_price": 2400.0, "amount": 12000.0},
            {"description": "Plastic Bin Large", "hsn_sac": "3923", "quantity": 20, "unit_price": 150.0, "amount": 3000.0},
            {"description": "Office Chair Mesh Back", "hsn_sac": "9401", "quantity": 4, "unit_price": 3250.0,
             "amount": 13000.0}]


def key(header=None, rows=None, **kw):
    return {"file": "scan.png", "verified": True, "kind": "scan", "header": dict(KEY_HEADER if header is None else header),
            "line_items": [dict(r) for r in (KEY_ROWS if rows is None else rows)], **kw}


def evaluate(k, cells=None, items=ITEMS):
    d = doc(ocr_page(cells or invoice(items)))
    return E.evaluate_document("scan.png", d, run(d), k)


def outcomes(res, field, scope=None):
    return [r["outcome"] for r in res["records"] if r["field"] == field and (scope is None or r["scope"] == scope)]


def test_perfect_answer_key():
    res = evaluate(key())
    c = E._counts(res["records"])
    assert c["printed"] == 5 + 15 and c["correct"] == 20 and c["strict_accuracy"] == 1.0
    assert c["absent_ok"] == 1 and c["spurious"] == 0                       # IGST: not printed, not extracted
    assert [r["outcome"] for r in res["rows"]] == ["exact"] * 3
    assert all(r["evidence_problems"] == [] for r in res["records"] if r["evidence_problems"] is not None)
    assert all(r["cause"] is None for r in res["records"])


def test_missing_is_never_correct():
    items = ITEMS[:2] + [("Office Chair Mesh Back", "9401", "", "3,250.00", "13,000.00")]   # Qty blank on the page
    res = evaluate(key(), items=items)
    rec = next(r for r in res["records"] if r["row"] == 3 and r["field"] == "quantity")
    assert rec["outcome"] == "missing" and rec["extracted"] is None
    assert rec["cause_class"] == "cell_empty_in_ocr"
    c = E._counts(res["records"])
    assert c["missing"] == 1 and c["correct"] == 19 and c["strict_accuracy"] == pytest.approx(19 / 20)
    assert res["rows"][2]["outcome"] == "partial"


def test_wrong_confident_value_is_a_silent_error():
    res = evaluate(key(header=dict(KEY_HEADER, grand_total=33000.0)))
    rec = next(r for r in res["records"] if r["field"] == "grand_total")
    assert rec["outcome"] == "incorrect" and rec["extracted"] == 33040.0
    assert rec["cause_class"] == "not_in_text"                    # 33,000 is not printed anywhere
    assert E._counts(res["records"])["silent_error_rate"] == pytest.approx(1 / 20)


def test_right_value_on_page_but_other_chosen():
    res = evaluate(key(header=dict(KEY_HEADER, grand_total=2520.0)))   # pretend the key says 2,520
    rec = next(r for r in res["records"] if r["field"] == "grand_total")
    assert rec["outcome"] == "incorrect" and rec["cause_class"] == "wrong_value_chosen"


def test_flagged_values_counted_apart():
    res = evaluate(key(), cells=invoice(low={"20": 0.55}))
    rec = next(r for r in res["records"] if r["row"] == 2 and r["field"] == "quantity")
    assert rec["outcome"] == "correct_flagged" and rec["cause_class"] == "flagged_for_review"
    c = E._counts(res["records"])
    assert c["strict_accuracy"] < 1.0 and c["value_accuracy"] == 1.0
    assert res["rows"][1]["outcome"] == "exact_flagged"


def test_spurious_value_for_something_not_printed():
    res = evaluate(key(header=dict(KEY_HEADER, cgst_amount=None)))
    assert outcomes(res, "cgst_amount") == ["spurious"]
    assert E._counts(res["records"])["printed"] == 19


def test_missed_and_extra_rows_are_paired_correctly():
    extra_key_row = {"description": "Filing Cabinet 3 Drawer", "quantity": 2, "unit_price": 5000.0, "amount": 10000.0}
    rows = [KEY_ROWS[0], extra_key_row, KEY_ROWS[2]]          # key: row 2 is a row the extractor won't have
    res = evaluate(key(rows=rows))
    assert [(r["expected_row"], r["extracted_row"], r["outcome"]) for r in res["rows"]] == [
        (1, 1, "exact"), (2, None, "missed"), (None, 2, "extra"), (3, 3, "exact")]
    missed = [r for r in res["records"] if r["row"] == 2]
    assert {r["outcome"] for r in missed} == {"missing"}
    assert {r["cause_class"] for r in missed} == {"row_not_extracted"}


def test_amounts_as_text_in_the_key():
    rows = [dict(KEY_ROWS[0], amount="12,000.00", unit_price="Rs. 2,400.00")] + KEY_ROWS[1:]
    assert E._counts(evaluate(key(rows=rows))["records"])["correct"] == 20


def test_text_comparison_ignores_case_and_spacing_only():
    assert E.same_value("text", "Steel  Rack 4 shelf", "Steel Rack 4 Shelf")
    assert not E.same_value("text", "Steel Rack 4 Shelf", "Steel Rack 4 Shelt")
    assert E.same_value("id", "9403", 9403.0) and E.same_value("gstin", "27abjpg4821k1z3", "27ABJPG4821K1Z3")
    assert E.same_value("unit", "Nos", "nos.") and E.same_value("number", 5, 5.0)
    assert not E.same_value("number", 5, None)


def test_evidence_box_from_key():
    d = doc(ocr_page(invoice()))
    r = run(d)
    good = r.line_items[0].cells["amount"].source.bbox
    rows = [dict(KEY_ROWS[0], amount={"value": 12000.0, "page": 1, "bbox": list(good)}),
            dict(KEY_ROWS[1], amount={"value": 3000.0, "page": 1, "bbox": [10, 10, 60, 30]})] + KEY_ROWS[2:]
    res = E.evaluate_document("scan.png", d, r, key(rows=rows))
    located = [x["located"] for x in res["records"] if x["field"] == "amount"]
    assert located == [True, False, None]


def test_evidence_problems_are_detected():
    d = doc(ocr_page(invoice()))
    r = run(d)
    cell = r.line_items[0].cells["amount"]
    assert E.evidence_problems(cell, d, r.line_items[0]) == []
    bad = cell.model_copy(update={"source": cell.source.model_copy(update={"bbox": (5000.0, 10.0, 5100.0, 30.0),
                                                                          "matched_text": "not on page"})})
    probs = E.evidence_problems(bad, d, r.line_items[0])
    assert "evidence text is not in the page text" in probs and "box outside the page" in probs
    assert "cell box outside its row box" in probs


def test_skipped_document_counts_everything_missing():
    d = doc(ocr_page(invoice()))
    from app.extractor import extract_document
    from app.gating import gate_document
    g = gate_document(d).model_copy(update={"routing_target": "manual_review", "validation_status": "needs_review"})
    res = E.evaluate_document("scan.png", d, extract_document(d, g), key())
    c = E._counts(res["records"])
    assert res["status"] == "skipped" and c["correct"] == 0 and c["missing"] == 20
    assert {r["cause_class"] for r in res["records"] if r["outcome"] == "missing"} == {"document_skipped"}


@pytest.mark.parametrize("change, why", [
    ({"verified": False}, "not verified"),
    ({"header": {"grand_total": "TODO"}}, "TODO"),
    ({"header": {"grand_totl": 1.0}}, "unknown header field 'grand_totl'"),
    ({"line_items": [{"qty": 1}]}, "unknown cell 'qty'"),
    ({"header": {"grand_total": "about forty"}}, "is not a number"),
    ({"header": {"grand_total": {"value": 1.0, "bbox": [0, 0, 10, 10]}}}, "bbox needs page"),
])
def test_unusable_answer_keys_are_refused(change, why):
    assert any(why in e for e in E.key_errors(key(**{k: v for k, v in change.items()}) | change))


def test_run_end_to_end_without_ocr(tmp_path):
    """run(): keys loaded, Layer 1 taken from the cache, report and results written."""
    folder, out = tmp_path / "docs", tmp_path / "out"
    folder.mkdir()
    (folder / "scan.png").write_bytes(b"fake image bytes")
    (out / "cache").mkdir(parents=True)
    digest = hashlib.sha256(b"fake image bytes").hexdigest()
    page = ocr_page(invoice())
    (out / "cache" / f"{digest}.parsed.json").write_text(doc(page).model_dump_json(), encoding="utf-8")
    (folder / "scan.png.expected.json").write_text(json.dumps(key(header=dict(KEY_HEADER, grand_total=33000.0))))
    (folder / "draft.expected.json").write_text(json.dumps(E.template("scan.png", "scan")))
    r = E.run(folder, None, out, "test run", force=True)
    assert r["summary"]["overall"]["printed"] == 20 and r["summary"]["overall"]["incorrect"] == 1
    assert r["refused"] and r["refused"][0][0] == "draft.expected.json"
    report = (Path(r["out_dir"]) / "report.md").read_text(encoding="utf-8")
    assert "strict accuracy" in report and "| scan.png | header | grand_total | 33,040.00" not in report
    assert "| scan.png | header | grand_total | 33,000.00 | 33,040.00" in report
    assert "draft.expected.json" in report


def test_template_and_prefill_are_never_usable_as_is():
    assert E.key_errors(E.template("a.pdf", "scan"))
    d = doc(ocr_page(invoice()))
    t = E.template("a.pdf", "scan", prefill=run(d))
    assert t["header"]["grand_total"] == 33040.0 and t["header"]["igst_amount"] == "TODO"   # not found -> TODO, never null
    assert len(t["line_items"]) == 3 and t["verified"] is False and "_prefilled" in t
    assert any("not verified" in e for e in E.key_errors(t))
