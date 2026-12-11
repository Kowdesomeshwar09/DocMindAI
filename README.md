# DocMind AI

Local, CPU-only document parsing and extraction (invoices, purchase orders,
contracts, resumes, technical documents, scanned and digital PDFs, JPG/PNG).
No paid APIs, no GPU, no documents leave this machine.

## Architecture

| Layer | Package | Responsibility |
|---|---|---|
| 1. Parsing | `app/parser` | Native PDF text (PyMuPDF) first, OCR (PaddleOCR) only for pages without a text layer; tables via pdfplumber; page numbers preserved |
| 2. Gating & validation | `app/gating` | Document type, readability, empty/corrupt detection, routing (plain Python) |
| 3. Extraction | `app/extractor` | Invoice fields, line items and arithmetic checks as JSON; every value with page, text, box, method and explainable confidence; nothing invented (other types: next) |
| Web UI | `app/web` | Local browser UI for Layers 1 + 2 (FastAPI on 127.0.0.1, plain HTML/JS) |
| Shared | `app/utils` | OCR config, model download, environment check |

## Environment (verified 2026-12-09)

| Component | Version |
|---|---|
| Python | 3.11.9 (64-bit), venv in `.venv` |
| PaddlePaddle | 3.2.2 (CPU build) |
| PaddleOCR / PaddleX | 3.8.0 / 3.8.0 |
| PyMuPDF | 1.28.2 |
| pdfplumber | 0.11.11 |
| Pillow | 13.0.0 |
| FastAPI / Uvicorn | 0.166.0 / 0.56.0 |
| Pydantic | 2.14.4 |
| python-multipart | 0.0.34 |

Full pinned list: `requirements.txt`.

### Version choices

- **PaddlePaddle 3.2.2, not 3.3.x/3.4.x.** 3.3.x has a known oneDNN problem
  with PaddleOCR pipelines on CPU. Re-run the OCR smoke test before upgrading.
- **PyMuPDF 1.x, not 2.x.** PyMuPDF 2.x requires `onnxruntime` plus a layout
  model. 1.x has no dependencies.
- **PaddleOCR without extras.** `[all]` and `[doc-parser]` pull in the
  vision-language and document-parsing stacks, which this project doesn't need yet.

## OCR models

- Detection: `PP-OCRv5_mobile_det` (~4.7 MB)
- Recognition: `PP-OCRv5_mobile_rec` (~16 MB; Chinese/English/Japanese)
- Store: `models/paddlex/official_models/<model>` (plus `models/paddlex/fonts/simfang.ttf`,
  which PaddleX uses to draw OCR visualisations)
- Doc orientation, UVDoc unwarping and text-line orientation models are
  **disabled**, so only the 2 models above are loaded (~400 MB process RAM).
- Normal runs are offline: models load from their local folders and the
  model-hoster connectivity check is disabled (`app/utils/ocr_config.py`).

Always build the OCR engine with `app.utils.ocr_config.create_ocr()`. Don't
construct `PaddleOCR()` directly: it would default to the larger
PP-OCRv6_medium models and download them to `~/.paddlex`.

## Daily use (PowerShell)

```powershell
cd D:\DocMindAI
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass   # this window only
.\.venv\Scripts\Activate.ps1

python app/utils/check_environment.py
python app/parser/pdf_smoke_test.py
python app/parser/ocr_smoke_test.py
```

Without activating:

```powershell
D:\DocMindAI\.venv\Scripts\python.exe app/utils/check_environment.py
```

You can pass your own file to either smoke test:
`python app/parser/pdf_smoke_test.py path\to\file.pdf`,
`python app/parser/ocr_smoke_test.py path\to\image.png`.

## Layer 1 - parsing (`app/parser`)

```powershell
python -m app.parser sample_documents                 # every PDF/image in the folder
python -m app.parser path\to\file.pdf --print-text    # show text per page
python -m app.parser big.pdf --max-pages 5 --no-tables
```

```python
from app.parser import parse_document, save_parsed_document
doc = parse_document("sample_documents/sample_scanned_invoice.pdf")
doc.status, doc.pages[0].method, doc.pages[0].text
save_parsed_document(doc)   # -> output/<name>.parsed.json
```

How each page is handled:

1. File type is detected from content (magic bytes), not the extension.
2. **PDF pages:** the native text layer is read with PyMuPDF. OCR runs only if
   the page has fewer than 20 native characters, the native text is garbled
   (broken font encoding), or the page is at least 50% image with under 200
   native characters. Pages are rendered at 200 DPI, one at a time.
3. **Images** (PNG, JPEG, TIFF including multi-page, BMP, WEBP): OCR. EXIF
   rotation is applied and transparency is flattened onto white.
4. **Tables:** pdfplumber, on native-text PDF pages, for tables drawn with ruling lines.
5. Every block keeps its page number, bounding box, source (`native`/`ocr`)
   and OCR confidence. This is the evidence Layer 3 will cite.
6. Bad input (missing, empty, corrupted, password-protected, unsupported)
   never raises. It returns `status="failed"` with a reason in `errors`.

Document `status`: `ok` | `partial` (some pages errored, skipped or were cut
by `max_pages`) | `failed` (nothing readable). Thresholds live in
`app/parser/options.py`. Schema: `app/parser/schemas.py`.

Measured on this laptop (i3-1115G4): native PDF page ~40 ms. Scanned A4 page
~3.3 s warm, plus ~6 s one-time model load. Peak RAM ~1.1 GB.

Known limits (for later): whitespace-only tables and tables on scanned pages
aren't detected; multi-column layouts follow PyMuPDF's top-to-bottom block
sort; rotated scans beyond a few degrees are not corrected (the
doc-orientation model is disabled to save RAM).

## Layer 2 - gating and validation (`app/gating`)

Rule-based (no AI models, no network). It reads Layer 1's `ParsedDocument` and returns a
`GatingResult`: document type (invoice, purchase_order, contract, resume,
technical_document, unknown) with evidence and confidence, quality score
0-100, required/optional content checks, a status
(`valid` / `valid_with_warnings` / `needs_review` / `rejected`) and a
`routing_target` (`extractor.<type>` / `manual_review` / `rejected`).

```powershell
python -m app.gating sample_documents --evidence      # parse + gate, writes output/*.gating.json
python -m app.gating output\sample.parsed.json        # gate an existing Layer 1 result
```

```python
from app.parser import parse_document
from app.gating import gate_document
r = gate_document(parse_document("sample_documents/sample.pdf"))
```

Rules: `app/gating/rules.py`. Thresholds: `app/gating/config.py`.
Full explanation: `WALKTHROUGH.md` section 6.

## Layer 3 - extraction (`app/extractor`)

Rule-based (no AI models, no network, no new packages). For documents
Layer 2 routed to `extractor.invoice` it returns an `ExtractionResult`:
30 invoice fields (number, dates, parties, GSTINs, taxes, totals, amount
in words ...) and line items: from ruled tables on digital PDFs, and on
scanned / photographed pages rebuilt from the OCR boxes (tilt removed,
columns found from the header and the values). Each value has a status
(`found` / `uncertain` / `conflict` / `missing` / `invalid`), the exact
source text, page and box, the method used, and a confidence with the
steps that produced it. Arithmetic and cross-field checks (lines vs
subtotal, CGST = SGST, tax = base x rate, grand total, amount in words,
GSTIN check digit ...) are reported, never used to change a value.
Result status: `complete` / `complete_with_warnings` / `needs_review` /
`skipped` / `failed`.

```powershell
python -m app.extractor sample_documents --fields        # parse + gate + extract, writes output/*.extraction.json
python -m app.extractor output\sample.parsed.json        # reuse a Layer 1 result
python -m app.extractor scan.png --force                 # extract although Layer 2 sent it to review (marked as forced)
```

```python
from app.extractor import extract_document
result = extract_document(parsed, gate_document(parsed))
result.status, result.field("grand_total").value
```

Labels: `app/extractor/invoice/fields.py`. Thresholds: `app/extractor/config.py`.
Not yet: other document types, UI display.
Full explanation: `WALKTHROUGH.md` section 8.

## Web UI (`app/web`)

```powershell
python -m app.web --open        # http://127.0.0.1:8000, Ctrl+C to stop
```

Drop PDFs or images in. For each document you see its type with the
evidence, content checks, issues, quality, route, and the page image with
text boxes and evidence highlighted. Listens on 127.0.0.1 only. Uploads
are stored in `output/web/` (git-ignored) until deleted in the UI. One
document is processed at a time to keep RAM low. No CDN or external
requests. Details: `WALKTHROUGH.md` section 7.

## Tests

```powershell
python -m pip install -r requirements-dev.txt   # once (adds pytest)
python -m pytest                                 # 211 tests, ~75-200 s, generated fixtures only
python tests/make_sample_scan.py                 # regenerate the synthetic scanned invoice
```

## Validating on real invoices (M2)

Put invoices in `sample_documents\real_invoices\` (git-ignored), write a
hand-verified answer key for each, then score every extracted value:

```powershell
python tests/evaluate_invoices.py init sample_documents/real_invoices   # answer-key templates
python tests/evaluate_invoices.py run  sample_documents/real_invoices   # output\validation\<time>\report.md
```

Missing values never count as correct. Details: `WALKTHROUGH.md` section 8.10.

## Rebuilding from scratch

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip setuptools wheel
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe app/utils/download_models.py
```

## Layout

```
DocMindAI/
├── app/
│   ├── parser/       pdf_smoke_test.py, ocr_smoke_test.py
│   ├── gating/
│   ├── web/          server.py, static/ (UI)
│   ├── extractor/    extract.py, core/ (shared), invoice/
│   └── utils/        ocr_config.py, download_models.py, check_environment.py
├── tests/
├── sample_documents/ (git-ignored except the generated test files)
├── output/           (git-ignored)
├── models/           (git-ignored; OCR weights)
├── requirements.txt
└── README.md
```
