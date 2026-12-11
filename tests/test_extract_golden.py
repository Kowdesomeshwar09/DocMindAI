"""Regression guard: digital-PDF and text invoice extraction must not change.

tests/golden/*.json hold the extraction output recorded BEFORE M2 (scanned
line items) was built. Every key and value in a golden file must still be
produced exactly. Keys added later by additive schema changes are allowed;
version strings, ids that depend on PDF bytes and timings are ignored.

Regenerate ONLY when a change to digital output is intended and reviewed:
    python tests/test_extract_golden.py --update
"""

from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from app.extractor import extract_document  # noqa: E402
from app.gating import gate_document  # noqa: E402
from app.parser import parse_document  # noqa: E402
from tests.test_extract_invoice import US_INVOICE, tally_pdf  # noqa: E402
from tests.test_gating import INVOICE, make_doc  # noqa: E402

GOLDEN = Path(__file__).parent / "golden"
VOLATILE = {"created_at", "processing_ms", "document_id", "schema_version", "extractor_version"}

CASES = {
    "tally_cgst": lambda tmp: parse_document(tally_pdf(tmp / "tally.pdf")),
    "tally_igst": lambda tmp: parse_document(tally_pdf(tmp / "igst.pdf", igst=True)),
    "tally_bad_total": lambda tmp: parse_document(tally_pdf(tmp / "bad.pdf", grand="Rs. 18,700.00",
                                                            words="INR Eighteen Thousand Seven Hundred Only")),
    "text_invoice": lambda tmp: make_doc([INVOICE]),
    "text_us_invoice": lambda tmp: make_doc([US_INVOICE]),
}


def _clean(d):
    if isinstance(d, dict):
        return {k: _clean(v) for k, v in d.items() if k not in VOLATILE}
    if isinstance(d, list):
        return [_clean(v) for v in d]
    return d


def produce(name: str, tmp: Path) -> dict:
    doc = CASES[name](tmp)
    return _clean(extract_document(doc, gate_document(doc)).model_dump(mode="json"))


def assert_contains(golden, actual, path="$"):
    """Everything in ``golden`` is in ``actual`` with the same value."""
    if isinstance(golden, dict):
        assert isinstance(actual, dict), path
        for k, v in golden.items():
            assert k in actual, f"{path}.{k} disappeared"
            assert_contains(v, actual[k], f"{path}.{k}")
    elif isinstance(golden, list):
        assert isinstance(actual, list) and len(actual) == len(golden), f"{path}: length changed"
        for i, (g, a) in enumerate(zip(golden, actual)):
            assert_contains(g, a, f"{path}[{i}]")
    else:
        assert golden == actual, f"{path}: {golden!r} -> {actual!r}"


@pytest.mark.parametrize("name", sorted(CASES))
def test_digital_extraction_unchanged(name, tmp_path):
    golden = json.loads((GOLDEN / f"{name}.extraction.json").read_text(encoding="utf-8"))
    assert_contains(golden, produce(name, tmp_path))


if __name__ == "__main__":
    if "--update" not in sys.argv:
        sys.exit("Use --update to rewrite tests/golden (only for a reviewed, intended change).")
    import tempfile
    GOLDEN.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as tmp:
        for name in CASES:
            out = GOLDEN / f"{name}.extraction.json"
            out.write_text(json.dumps(produce(name, Path(tmp)), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            print("wrote", out)
