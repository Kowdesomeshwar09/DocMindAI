"""Run Layer 1 + Layer 2 on a folder of documents and compare with an
answer key (expected.json), printing a scorecard.

    python tests/evaluate_samples.py                                  # sample_documents/generated
    python tests/evaluate_samples.py sample_documents\\real            # your own folder + expected.json

expected.json format:
    {"file.pdf": {"expected_type": "invoice" | "purchase_order" | "contract" | "resume"
                  | "technical_document" | "unknown" | "ambiguous" | "rejected", "note": "..."}}

"unknown"   = should NOT be routed to any extractor (manual review or rejected)
"ambiguous" = should be flagged ambiguous / sent to manual review
"rejected"  = should be rejected
Writes output/evaluation_<folder>.json with full per-document results.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.gating import gate_document  # noqa: E402
from app.parser import parse_document, save_parsed_document  # noqa: E402
from app.utils.ocr_config import OUTPUT_DIR  # noqa: E402


def verdict(expected: str, r) -> tuple[bool, str]:
    got, status = r.detected_document_type, r.validation_status
    if expected == "rejected":
        return status == "rejected", f"status={status}"
    if expected == "ambiguous":
        return r.is_ambiguous or status in ("needs_review", "rejected"), \
            f"ambiguous={r.is_ambiguous} status={status}"
    if expected == "unknown":
        ok = not r.routing_target.startswith("extractor.")
        return ok, f"route={r.routing_target}"
    return got == expected, f"type={got}"


def main() -> int:
    folder = Path(sys.argv[1]) if len(sys.argv) > 1 else ROOT / "sample_documents" / "generated"
    key_file = folder / "expected.json"
    if not key_file.exists():
        print(f"No answer key: {key_file}")
        return 1
    key = json.loads(key_file.read_text(encoding="utf-8"))

    rows, results = [], []
    for name, exp in key.items():
        path = folder / name
        t0 = time.perf_counter()
        parsed = parse_document(path)
        save_parsed_document(parsed, OUTPUT_DIR / "evaluation")
        r = gate_document(parsed)
        secs = time.perf_counter() - t0
        ok, detail = verdict(exp["expected_type"], r)
        methods = "/".join(sorted({p.method for p in parsed.pages})) or "-"
        confs = [p.ocr_mean_confidence for p in parsed.pages if p.ocr_mean_confidence is not None]
        ocr = f"{sum(confs) / len(confs):.2f}" if confs else "-"
        rows.append((name, exp["expected_type"], r.detected_document_type, f"{r.classification_confidence:.2f}",
                     r.validation_status, r.quality_score, methods, ocr, ",".join(r.missing_fields) or "-",
                     f"{secs:.1f}s", "PASS" if ok else "FAIL"))
        results.append({"file": name, "expected": exp, "passed": ok, "detail": detail, "seconds": round(secs, 1),
                        "parse_status": parsed.status, "page_methods": [p.method for p in parsed.pages],
                        "ocr_confidence": ocr, "gating": r.model_dump(mode="json")})

    headers = ("file", "expected", "detected", "conf", "status", "qual", "L1 method", "ocr", "missing req", "time", "")
    widths = [max(len(str(x)) for x in col) for col in zip(headers, *rows)]
    fmt = "  ".join(f"{{:{w}}}" for w in widths)
    print(fmt.format(*headers))
    print(fmt.format(*("-" * w for w in widths)))
    for row in rows:
        print(fmt.format(*map(str, row)))
    passed = sum(r["passed"] for r in results)
    print(f"\n{passed}/{len(results)} documents handled as expected")

    out = OUTPUT_DIR / f"evaluation_{folder.name}.json"
    out.write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"details: {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
