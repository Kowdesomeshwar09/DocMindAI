"""Layer 3 core helpers: normalisation, page index, candidate resolution."""

from __future__ import annotations

import pytest

from app.extractor.config import ExtractionConfig
from app.extractor.core.candidates import FieldSpec, new_cand, resolve
from app.extractor.core.normalize import (
    find_amounts, gstin_check_char, gstin_checksum_ok, parse_amount, parse_date, parse_percent, parse_quantity,
    words_to_number,
)
from app.extractor.core.page_index import PageIndex, make_evidence
from app.gating.schemas import Evidence
from app.parser.schemas import PageResult, TextBlock

CFG = ExtractionConfig()


# ------------------------------------------------------------- normalize
@pytest.mark.parametrize("text, value, currency", [
    ("Rs. 60,652.00", 60652.0, "INR"),
    ("₹ 1,23,456.50", 123456.5, "INR"),
    ("$1,284.50", 1284.5, "USD"),
    ("INR 10,148.00", 10148.0, "INR"),
    ("(500.00)", -500.0, None),
    ("4,626.00", 4626.0, None),
])
def test_parse_amount(text, value, currency):
    a = parse_amount(text)
    assert a is not None and a.value == value and a.currency == currency


def test_find_amounts_ignores_plain_numbers_by_default():
    assert [a.value for a in find_amounts("Qty 40 at 1,150.00 = 46,000.00")] == [1150.0, 46000.0]


@pytest.mark.parametrize("text, order, iso, note", [
    ("27-Nov-2026", "DMY", "2026-11-27", False),
    ("Nov 30, 2026", "DMY", "2026-11-30", False),
    ("02/12/2026", "DMY", "2026-12-02", True),    # ambiguous: note says DMY was assumed
    ("02/12/2026", "MDY", "2026-02-12", True),
    ("25/12/2026", "MDY", "2026-12-25", True),    # impossible as MDY -> DMY, with a note
    ("2026-12-10", "DMY", "2026-12-10", False),
    ("1st day of January, 2027", "DMY", "2027-01-01", False),
])
def test_parse_date(text, order, iso, note):
    d = parse_date(text, order)
    assert d is not None and d.iso == iso
    assert bool(d.note) == note


def test_parse_date_rejects_impossible():
    assert parse_date("31/02/2026") is None


@pytest.mark.parametrize("text, value", [
    ("INR Sixty Thousand Six Hundred Fifty Two Only", 60652.0),
    ("Rupees One Lakh Twenty Three Thousand Only", 123000.0),
    ("One Thousand Two Hundred Eighty Four Dollars and Fifty Cents Only", 1284.5),
    ("not a number at all", None),
])
def test_words_to_number(text, value):
    assert words_to_number(text) == value


def test_quantity_and_percent():
    assert parse_quantity("40 Nos") == (40.0, "Nos")
    assert parse_quantity("12") == (12.0, None)
    assert parse_percent("@ 9%") == 9.0


def test_gstin_checksum():
    assert gstin_checksum_ok("27AAPFU0939F1ZV")          # a published example GSTIN
    assert not gstin_checksum_ok("27AAPFU0939F1ZA")      # one character changed
    assert gstin_check_char("27AAPFU0939F1Z") == "V"


# ------------------------------------------------------------ page index
def _page(lines: list[tuple[str, tuple[float, float, float, float]]]) -> PageResult:
    blocks = [TextBlock(reading_order=i, text=t, bbox=b, source="native") for i, (t, b) in enumerate(lines)]
    text = "\n".join(t for t, _ in lines)
    return PageResult(page_number=1, width=595, height=842, unit="pt", method="native", text=text,
                      char_count=len(text), blocks=blocks)


def test_evidence_box_follows_position_not_first_match():
    """The same label twice ("Dated" ... "Dated") must point at its own box."""
    page = _page([("Dated\n27-Nov-2026", (434, 63, 483, 87)), ("Dated\n18-Nov-2026", (434, 145, 483, 169))])
    idx = PageIndex(page)
    second = idx.text.index("18-Nov-2026")
    ev, precision = make_evidence(idx, (second - 6, second + 11), (second, second + 11), "t", "t")
    assert ev.bbox == (434, 145, 483, 169) and precision == "block"
    assert ev.matched_text == "Dated\n18-Nov-2026"


def test_find_matches_whole_tokens_only():
    idx = PageIndex(_page([("1\n1,150.00", (0, 0, 10, 10))]))
    assert idx.find("1") == (0, 1)
    assert idx.find("1,150.00") == (2, 10)


# ------------------------------------------------------------- candidates
def _ev(text="x") -> Evidence:
    return Evidence(rule_id="t", description="t", page_number=1, matched_text=text)


def test_resolve_combines_agreeing_methods_and_explains_it():
    spec = FieldSpec("supplier_name", "Supplier", True)
    a = new_cand(CFG, "letterhead", "Acme Ltd", "Acme Ltd", _ev(), None, (1, 0))
    b = new_cand(CFG, "signature", "ACME LTD", "ACME LTD", _ev(), None, (1, 50))
    f = resolve(spec, [a, b], CFG)
    assert f.status == "found" and f.method == "signature"
    assert f.confidence == pytest.approx(1 - (1 - 0.80) * (1 - 0.60))
    assert any("also read by" in x for x in f.confidence_factors)


def test_resolve_reports_conflict_instead_of_guessing():
    spec = FieldSpec("invoice_number", "Invoice number", True, "id")
    a = new_cand(CFG, "label_same_line", "INV-1", "INV-1", _ev(), None, (1, 0))
    b = new_cand(CFG, "label_same_line", "INV-2", "INV-2", _ev(), None, (1, 90))
    f = resolve(spec, [a, b], CFG)
    assert f.status == "conflict" and f.value is None
    assert {c.value for c in f.alternatives} == {"INV-1", "INV-2"}


def test_resolve_low_confidence_is_uncertain_and_ocr_lowers_it():
    spec = FieldSpec("payment_terms", "Terms")
    ev = _ev().model_copy(update={"source": "ocr", "ocr_confidence": 0.9})
    f = resolve(spec, [new_cand(CFG, "pattern", "Net 30", "Net 30", ev, "line", (1, 0))], CFG)
    assert f.status == "uncertain" and f.confidence == pytest.approx(0.54)
    assert f.confidence_factors == ["value pattern without a label: 0.60", "x OCR confidence 0.90"]


def test_resolve_nothing_is_missing():
    f = resolve(FieldSpec("due_date", "Due", False, "date"), [], CFG)
    assert f.status == "missing" and f.value is None and f.source is None
