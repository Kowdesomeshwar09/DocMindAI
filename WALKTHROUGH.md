# DocMind AI: What Has Been Built So Far

This document explains, in simple terms, everything set up and built so far:
what each piece does, how it works, and why each decision was made.

- **Day 1 (09-12-2026):** environment setup (Python, PaddleOCR, models, smoke tests)
- **Day 2 (10-12-2026):** Layer 1, the document parser, plus tests and one bug fix
- **Day 2, later (10-12-2026):** Layer 2, gating and validation (section 6)

---

## 1. The big picture

DocMind AI will read business documents (invoices, purchase orders,
contracts, resumes, scans, photos) and turn them into structured JSON.
It has three layers:

```
  Your file (PDF / JPG / PNG ...)
        |
        v
+-----------------------+
| Layer 1: PARSING      |   <-- BUILT (Day 2)
| "What text is on each |
|  page, and where?"    |
+-----------------------+
        |  ParsedDocument (JSON)
        v
+-----------------------+
| Layer 2: GATING       |   <-- BUILT (section 6)
| "What kind of document|
|  is this? Is it OK?"  |
+-----------------------+
        |  GatingResult (JSON): type, evidence, quality, route
        v
+-----------------------+
| Layer 3: EXTRACTION   |   <-- not built yet
| "Invoice No = ...,    |
|  Total = ..."         |
+-----------------------+
```

Everything runs **locally on your laptop's CPU**. No document is ever sent
to the internet. The only internet use was the one-time download of
software and the OCR models on Day 1.

---

## 2. Day 1: Environment setup

### 2.1 Python

- Your PC had only Python 3.12. The project asked for **3.11**, so Python
  **3.11.9 (64-bit)** was installed for your user account with `winget`.
  No admin rights were needed, and your system PATH was not changed.
- A **virtual environment** was created at `D:\DocMindAI\.venv`. It is a
  private, project-only copy of Python, so packages installed for DocMind
  don't affect anything else on your PC.

### 2.2 Installed packages and why these versions

| Package | Version | Purpose |
|---|---|---|
| paddlepaddle | 3.2.2 (CPU) | The engine that runs the OCR neural network |
| paddleocr | 3.8.0 | OCR (reads text from images) |
| paddlex | 3.8.0 | Installed automatically; PaddleOCR runs on it |
| pymupdf | 1.28.2 | Reads PDFs (text, images, page rendering) |
| pdfplumber | 0.11.11 | Finds tables in PDFs |
| pillow | 13.0.0 | Opens and converts images |
| fastapi / uvicorn | 0.166.0 / 0.56.0 | Web API, for later |
| pydantic | 2.14.4 | Defines and validates the JSON structure |
| python-multipart | 0.0.34 | File uploads in FastAPI, for later |
| pytest | 9.2.0 | Running tests (dev only, in `requirements-dev.txt`) |

**Three decisions, with reasons:**

1. **PaddlePaddle 3.2.2, not the newest (3.4.0).** Version 3.3.x has a known
   problem running PaddleOCR on CPUs. 3.2.2 is proven to work.
2. **PyMuPDF 1.28.2, not 2.x.** The 2.x line forces extra heavy packages
   (`onnxruntime` and an AI layout model). We don't need them, so the
   lightweight 1.x line was pinned and the extras were removed.
3. **PaddleOCR without "extras".** The `[all]` and `[doc-parser]` options
   install large vision-language models. You asked to avoid those.

All exact versions (80 packages, including dependencies) are saved in
`requirements.txt`, so the environment can be rebuilt exactly.

### 2.3 OCR models

OCR needs two small AI models:

| Model | Job | Size |
|---|---|---|
| `PP-OCRv5_mobile_det` | **Detection**: finds *where* text lines are in the image | 4.7 MB |
| `PP-OCRv5_mobile_rec` | **Recognition**: reads *what* each text line says | 16.4 MB |

- Stored in: `D:\DocMindAI\models\paddlex\official_models\`
- PaddleOCR 3.8 would normally load 5 bigger models: the medium
  PP-OCRv6 detection and recognition models, plus 3 "preprocessing" models
  for page rotation, page unwarping and line rotation. The preprocessing
  models were **turned off** and the **mobile** models selected, so only
  ~21 MB of models load and RAM stays low.
- After the first download, the models load from the local folder and
  the internet check is switched off, so **OCR works fully offline**.
- A 10 MB font (`simfang.ttf`) was also downloaded once. PaddleX uses it
  only to draw pictures of OCR results.

### 2.4 Day 1 scripts

| Script | What it does |
|---|---|
| `app/utils/ocr_config.py` | One central place for model names, folders, CPU threads (4), and `create_ocr()` which builds the OCR engine correctly |
| `app/utils/download_models.py` | Downloads the 2 models into `models/` (run once) |
| `app/utils/check_environment.py` | Checks Python, Paddle, every library and the models; prints PASS/FAIL (19 checks) |
| `app/parser/pdf_smoke_test.py` | Makes a small PDF, extracts its text, tests broken/empty PDFs |
| `app/parser/ocr_smoke_test.py` | Makes an image saying "DOCMIND AI OCR TEST" and OCRs it |

---

## 3. Day 2: Layer 1, the parser

### 3.1 What it does in one sentence

You give it any PDF or image. It gives back every page's text, the
position of each piece of text, any tables, and notes on how sure it is.

```python
from app.parser import parse_document
doc = parse_document("sample_documents/sample_scanned_invoice.pdf")
print(doc.status)          # "ok"
print(doc.pages[0].text)   # the text of page 1
```

### 3.2 The files and their roles

```
app/parser/
├── __init__.py          Makes "from app.parser import parse_document" work
├── __main__.py          Command line: python -m app.parser <files/folders>
├── document_parser.py   MAIN ENTRY: checks the file, picks PDF or image path, sets status
├── file_types.py        Detects the REAL file type from its first bytes
├── pdf_parser.py        Per-page: native text or OCR? Then extracts
├── image_parser.py      For JPG/PNG/TIFF/BMP/WEBP: always OCR
├── ocr_engine.py        Wraps PaddleOCR: loads once, sorts lines into reading order
├── table_extractor.py   pdfplumber table finding
├── schemas.py           The exact JSON structure (Pydantic models)
└── options.py           All the tunable numbers (thresholds, DPI ...)
```

### 3.3 Step-by-step: what happens when you parse a file

```
parse_document("file.xyz")
   |
   |-- 1. Does the file exist? Is it 0 bytes? Is it bigger than 200 MB?
   |        -> if yes: status "failed" with a clear reason. Stop.
   |
   |-- 2. Compute SHA-256 fingerprint (identifies the exact file)
   |
   |-- 3. Detect the REAL type from the first bytes (see 3.4)
   |
   |-- 4a. PDF?   -> pdf_parser   (page by page, see 3.5)
   |-- 4b. Image? -> image_parser (OCR each frame/page)
   |-- 4c. Other? -> status "failed": "Unsupported file type"
   |
   |-- 5. Decide final status: ok / partial / failed
   |
   v
ParsedDocument  (save with save_parsed_document -> output/<name>.parsed.json)
```

### 3.4 How it knows a file is a PDF (no tricks, no aliases)

It **does not trust the file extension.** It reads the first bytes of the
file. Every format starts with a fixed "signature":

| Format | File starts with |
|---|---|
| PDF | `%PDF-` |
| PNG | `\x89PNG` |
| JPEG | bytes `FF D8 FF` |
| TIFF | `II*` or `MM*` |
| BMP | `BM` |
| WEBP | `RIFF....WEBP` |

(Try it: open any PDF in Notepad. The first line is like `%PDF-1.7`.)

If the extension and the content disagree (for example a PNG renamed to
`invoice.pdf`), the **content wins** and a warning is added.

### 3.5 How it finds the text inside a PDF: native text or OCR?

A PDF page can hold text in two ways:

- **Digital PDF** (made by Word, Tally, an ERP...): the letters are stored
  inside the file as real text. We call this the **native text layer**.
  Reading it is exact and very fast (~40 ms per page).
- **Scanned PDF**: the page is only a photo. There are no letters, only
  pixels. It needs **OCR**, which is slower (~3 s per page).

For **each page**, the parser:

1. Asks PyMuPDF for the stored text blocks (`page.get_text("blocks")`),
   already sorted top-to-bottom.
2. Measures how much of the page is covered by images.
3. Applies three rules. **If any rule is true, the page goes to OCR:**

| Rule | Meaning | Setting in `options.py` |
|---|---|---|
| Too little text | fewer than 20 visible characters (a scan or blank page) | `min_native_chars = 20` |
| Garbled text | more than 25% of characters are junk like `(cid:12)` or `?` boxes, caused by broken fonts | `garbled_ratio = 0.25` |
| Mostly a picture | images cover 50% or more of the page AND there are fewer than 200 characters | `scanned_image_coverage = 0.5`, `scanned_max_native_chars = 200` |

4. If no rule is true: use the native text. Done.
5. If OCR is needed: the page is **rendered to an image at 200 DPI**
   (A4 becomes about 1654 x 2339 pixels), sent to PaddleOCR, and the image
   is freed before the next page, so memory stays flat on long PDFs.
6. OCR positions (in pixels) are converted back to **PDF points**, so native
   and OCR text use the same coordinates.

Because the decision is **per page**, a PDF with typed page 1 and scanned
page 2 is handled correctly: page 1 native, page 2 OCR.

**Safety fallbacks:**
- If OCR crashes but the page had some native text, that text is kept with
  a warning.
- If OCR is turned off (`--no-ocr`), scanned pages are marked `skipped`.

### 3.6 How OCR works inside (`ocr_engine.py`)

1. The OCR engine is **loaded only once** per run (~6 seconds) and reused
   for every page. Only one copy is ever in memory.
2. Very large images (over 4000 px) are shrunk first to protect RAM.
3. PaddleOCR returns each text line with its box and a **confidence**
   (0 to 1, how sure it is).
4. **Reading order:** lines are grouped into rows (lines at the same height
   belong to one row), rows go top to bottom, and inside a row left to
   right. So an invoice row like `Total ........ 2500.00` stays on one line.
5. If the average confidence on a page is below 0.6, a
   "Low OCR confidence" warning is added.

### 3.7 Images (`image_parser.py`)

- Supports PNG, JPEG, TIFF (including **multi-page TIFF**, one page per
  frame), BMP and WEBP.
- Applies the phone-camera **rotation tag** (EXIF) so sideways photos are
  upright.
- **Transparent backgrounds are turned white.** Otherwise black text on a
  transparent PNG would become black text on black and be unreadable.
- Images smaller than 16 px are rejected.

### 3.8 Tables (`table_extractor.py`)

- Uses **pdfplumber** on **native-text PDF pages** only.
- Finds tables drawn with **lines** (grid/borders), which is typical
  for invoices and POs.
- Keeps only real tables (at least 2 rows and 2 columns) and cleans spaces
  inside cells.

### 3.9 Status: ok / partial / failed

| Status | Meaning |
|---|---|
| `ok` | Every page parsed without problems |
| `partial` | Some pages failed or were skipped, or only the first N pages were parsed (`--max-pages`) |
| `failed` | Nothing readable: missing, empty, corrupted, password-protected, unsupported type, or every page skipped |

**Bad files never crash the program.** They return `failed` with a reason,
so a batch of 100 files keeps going if one is broken.

---

## 4. The output JSON, explained

Real output from the synthetic scanned invoice (shortened):

```json
{
  "schema_version": "1.0",
  "file_name": "sample_scanned_invoice.pdf",
  "file_size_bytes": 291642,
  "sha256": "45d2f9f7...ce102c9",
  "file_type": "pdf",
  "status": "ok",
  "page_count": 1,
  "pages_parsed": 1,
  "pages": [
    {
      "page_number": 1,
      "width": 595.0, "height": 842.0, "unit": "pt",
      "method": "ocr",
      "text": "TAXINVOICE\nSunrise Office Supplies Pvt Ltd\nGSTIN: 29ABCDE1234F1Z5\n...",
      "blocks": [
        {
          "reading_order": 1,
          "text": "Sunrise Office Supplies Pvt Ltd",
          "bbox": [54.36, 92.52, 221.76, 111.6],
          "source": "ocr",
          "confidence": 0.9413
        }
      ],
      "tables": [],
      "ocr_applied": true,
      "ocr_mean_confidence": 0.9742,
      "native_char_count": 0,
      "image_coverage": 1.0,
      "warnings": ["OCR used: no native text layer"]
    }
  ],
  "engines": {
    "pymupdf": "1.28.2", "paddleocr": "3.8.0", "paddlepaddle": "3.2.2",
    "ocr_models": "PP-OCRv5_mobile_det + PP-OCRv5_mobile_rec"
  }
}
```

| Field | What it tells you |
|---|---|
| `sha256` | Unique fingerprint of the file. Same file, same value. Useful later to skip duplicates. |
| `page_number` | Starts at 1, as people count pages |
| `unit` | `pt` = PDF points (1/72 inch) for PDFs; `px` = pixels for images |
| `method` | `native` (stored text), `ocr`, `empty` (blank page), `skipped`, `error` |
| `blocks` | Each piece of text with its **box** `[x0, y0, x1, y1]` (left, top, right, bottom). This is the **evidence** Layer 3 will cite: "Total found on page 1 at this spot". |
| `source` | `native` or `ocr` |
| `confidence` | OCR only: how sure the model is (0 to 1) |
| `ocr_applied` | Whether OCR actually ran on this page |
| `native_char_count`, `image_coverage` | The numbers behind the native-vs-OCR decision |
| `warnings` | Why OCR was used, low confidence, repaired PDF, etc. |
| `engines` | Exact tool versions used, for this document only |

---

## 5. Is it deterministic? (Same input, same output?)

**Yes.** This was tested, not assumed:

- Each sample (digital PDF, scanned PDF, PNG) was parsed **3 times**, and
  compared with a run from a separate session. Everything matched exactly,
  including OCR confidence scores. The only differences were
  `processing_ms` (time taken) and `created_at` (timestamp), by design.
- Why: native text is just read from the file; the native-vs-OCR rules are
  fixed numbers; and the OCR model has no randomness. Unlike a chatbot it
  doesn't generate text, so it **cannot invent** an invoice number. It can
  only **misread** characters that are really there.

**The bug that was found and fixed:**
The `engines` field should list PaddleOCR only if OCR ran on *that*
document. It actually listed PaddleOCR if *any earlier file in the same
batch* had loaded OCR. So `sample.pdf` (fully digital) wrongly listed
PaddleOCR when parsed after an image. **The extracted text was never
affected.** Fix: each page now records `ocr_applied`, and `engines` is
built only from the document's own pages. A test now checks this.

**When results could change:**
- After upgrading PaddlePaddle, PaddleOCR or PyMuPDF. This is why versions
  are pinned in `requirements.txt`.
- On a different CPU, OCR confidence might differ slightly in the last
  decimals. None was seen on this machine.

**Deterministic does not mean always correct.** When it is wrong, it is
wrong the same way every time. See section 9.

---

## 6. Layer 2: gating and validation

### 6.1 What it does in one sentence

It takes Layer 1's `ParsedDocument`, decides **what kind of document it
is** (with evidence), checks **whether it's readable and complete**, and
decides **where it goes next**: an extractor, manual review, or rejection.

```python
from app.parser import parse_document
from app.gating import gate_document

result = gate_document(parse_document("sample_documents/sample_scanned_invoice.pdf"))
result.detected_document_type   # "invoice"
result.validation_status        # "valid"
result.routing_target           # "extractor.invoice"
```

Key design points:
- **No AI models, no internet, no FastAPI.** Only readable Python rules
  (regular expressions and keyword lists).
- **Layer 1 was not changed.** Layer 2 only reads `ParsedDocument`.
- **Evidence is never invented.** Every piece of evidence is text cut
  directly out of a page, with its page number, and its box location when
  the text sits inside one Layer 1 block. A test checks this for every
  piece of evidence.
- **It never extracts values.** It only checks that something like
  "Invoice No: ..." *is present* and shows where. Reading the actual
  values is Layer 3's job.

### 6.2 The files

```
app/gating/
├── __init__.py      "from app.gating import gate_document"
├── __main__.py      Command line: python -m app.gating <files/folders/.parsed.json>
├── gate.py          MAIN ENTRY: classify -> validate -> quality -> status -> route
├── rules.py         ALL classification rules, as plain data (easy to read and tune)
├── classifier.py    Adds up rule points, picks the type, handles unknown/ambiguous
├── validators.py    Required/optional content checks for each document type
├── quality.py       Readability checks and the 0-100 quality score
├── text_utils.py    Finds text in pages and turns matches into evidence
├── schemas.py       GatingResult and its parts (Pydantic)
└── config.py        Every threshold and point value in one place
```

### 6.3 Step 1: classification (`rules.py`, `classifier.py`)

There are 35 rules (invoice 7, PO 7, contract 8, resume 7, technical 6).
Each rule has a **document type**, a **pattern**, and
**points**. Examples:

| Rule | Looks for | Points |
|---|---|---|
| `invoice.title` | A title line like `TAX INVOICE`, `Sample Invoice` (first 8 lines only) | 5 |
| `invoice.number_label` | `Invoice No`, `Invoice Number`, `Inv #` | 3 |
| `po.title` | A title line `PURCHASE ORDER` | 5 |
| `contract.entered_into` | `by and between`, `entered into` | 3 |
| `resume.sections` | Headings like `Education`, `Work Experience`, `Skills` (up to 4) | 2 each |
| `tech.terms` | Technical words like `API`, `firmware`, `database` (up to 6) | 1 each |

How the score works:
- A rule counts **different** phrases it finds, up to a limit. So a long
  contract saying "party" 200 times does not win just by length.
- Points = rule points x phrases found. Each type's score is the total.
- Only the first 5 pages are scored.
- Patterns allow missing spaces, so OCR output like `TAXINVOICE` still matches.
- **Title rules must match the whole line.** That way the label
  `Invoice Number: 123` at the start of a line isn't mistaken for a
  title. This was a real bug found while building and fixed before testing.

How the type is decided:

| Situation | Result |
|---|---|
| No rule matched, or best score below 5 | `unknown` (not enough evidence) |
| Second-best is at least 80% of the best | **ambiguous**: reported as `unknown`, both candidates listed, manual review |
| Otherwise | The best-scoring type |

**Confidence** (0 to 1) is a fixed formula, not a guess:

```
confidence = strength x (0.5 + 0.5 x separation)
strength   = min(best score / 12, 1)              how much evidence there is
separation = (best - second best) / best           how clearly it beats the rest
```

Label: 0.70 or more is `high`; 0.45 or more is `medium`; below that is
`low`, which goes to manual review. Every result also includes a plain
sentence explaining the decision, for example:

> 'invoice' scored 19 points (title, number_label, date_label, bill_to,
> totals, tax_terms, payment_terms); runner-up 'purchase_order' 3 points.
> Confidence 0.92 = strength 1.00 x (0.5 + 0.5 x separation 0.84).

An invoice that mentions a PO number is still an invoice: it gets a few
PO points but the invoice score is far higher. A test checks this.

### 6.4 Step 2: content checks (`validators.py`)

For each type, required (R) and optional (O) content:

| Type | Content checked |
|---|---|
| Invoice | R: invoice number, invoice date, supplier or customer, total amount. O: tax ID (GSTIN/VAT/PAN), due date or payment terms, line items |
| Purchase order | R: PO number, PO date, supplier, items or amount. O: delivery date, ship-to, buyer/approval |
| Contract | R: parties, agreement terms (3+ different legal terms). O: effective date, signature block, governing law, term/duration |
| Resume | R: candidate name, contact (e-mail/phone/LinkedIn), education or experience. O: skills, LinkedIn |
| Technical | R: technical terms (3+ different), structure (2+ headings). O: version, measurements with units, figure/table references |

Each check tries a precise pattern first and a looser one after. When the
looser one is used, a **note** says so, for example:
- invoice date from a plain `Date:` label: "matched a generic 'Date' label"
- party from a company name with no `Bill To` label
- contract effective date from `entered into on 1st day of January, 2027`:
  "execution date; no explicit effective date found"
- resume candidate name: "heuristic: a line near the top that looks like a person's name"

**Missing optional content never changes the status.** It is listed in
`missing_optional_fields` as information only.

### 6.5 Step 3: quality checks (`quality.py`)

The quality score starts at **100**, and each problem removes fixed points:

| Check | Severity | Points |
|---|---|---|
| Layer 1 failed (corrupt, password, unsupported...) | critical | score = 0 |
| Fewer than 20 visible characters (empty) | critical | score = 0 |
| Under 50% letters/digits (garbage text) | error | -30 |
| Failed or skipped pages | error | -15 per page (max -45) |
| Blank pages | warning | -5 per page (max -15) |
| Only some pages parsed (`max_pages`) | warning | -5 |
| Average OCR confidence below 0.60 | error | -30 |
| Average OCR confidence below 0.80 | warning | -15 |
| More than 25% of OCR lines below 0.50 | warning | -10 |
| Under 100 visible characters (suspiciously short) | warning | -20 |
| Shorter than typical for its type (e.g. contract under 400) | warning | -10 |
| Required content missing (1 = warning, 2+ = error) | warning/error | -5 each (max -20) |
| Optional content missing, Layer 1 notes | info | 0 |

Average OCR confidence is weighted by text length, so a long, clearly
read line counts more than a 2-letter fragment.

### 6.6 Step 4: status and routing (`gate.py`)

The most severe issue decides:

| Status | When | `routing_target` |
|---|---|---|
| `rejected` | Any critical issue (nothing usable) | `rejected` |
| `needs_review` | Any error (unknown/ambiguous/low-confidence type, failed pages, very low OCR confidence, 2+ required missing, garbage text) or quality below 50 | `manual_review` |
| `valid_with_warnings` | Only warnings (e.g. 1 required field missing, moderate OCR confidence) | `extractor.<type>` |
| `valid` | Nothing above | `extractor.<type>` |

Even when routed to manual review, `suggested_extractor` keeps the best
guess (for example `extractor.invoice` for a badly scanned invoice), so a
reviewer can confirm it quickly. `review_reasons` lists why.

### 6.7 The GatingResult JSON

Real result for the scanned invoice (shortened):

```json
{
  "rules_version": "2026.12.10-1",
  "document_id": "45d2f9f7...ce102c9",
  "file_name": "sample_scanned_invoice.pdf",
  "parse_status": "ok",
  "detected_document_type": "invoice",
  "classification_confidence": 0.921,
  "classification_confidence_label": "high",
  "classification_score": 19.0,
  "is_ambiguous": false,
  "candidate_types": [
    {"document_type": "invoice", "score": 19.0},
    {"document_type": "purchase_order", "score": 3.0}
  ],
  "classification_evidence": [
    {"rule_id": "invoice.title", "page_number": 1, "matched_text": "TAXINVOICE",
     "weight": 5.0, "bbox": [52.92, 52.2, 183.24, 76.68], "source": "ocr", "ocr_confidence": 0.9962}
  ],
  "quality_score": 100,
  "validation_status": "valid",
  "field_checks": [
    {"name": "invoice_number", "required": true, "found": true,
     "evidence": [{"page_number": 1, "matched_text": "Invoice No: SOS/2026/0457"}]}
  ],
  "missing_fields": [],
  "missing_optional_fields": [],
  "warnings": [],
  "routing_target": "extractor.invoice",
  "suggested_extractor": "extractor.invoice",
  "requires_manual_review": false,
  "page_references": [1]
}
```

| Field | Meaning |
|---|---|
| `document_id` | The file's SHA-256 from Layer 1 (if the file couldn't be read: a hash of its path, with `document_id_source` = `file_path_hash`) |
| `rules_version` | Which version of the rules made this decision, for re-checking later |
| `candidate_types` | Every type that scored, with its own evidence |
| `classification_evidence` | The text that made the decision (for an ambiguous document: both candidates' evidence) |
| `field_checks` | Each required/optional check: found or not, evidence, notes |
| `missing_fields` | Required content not found |
| `warnings` | Every issue, most severe first, with code, severity, message, pages and points deducted |
| `page_references` | Pages where the evidence was found |

### 6.8 Results on the sample files

| File | Type | Confidence | Quality | Status | Route |
|---|---|---|---|---|---|
| `sample.pdf` | invoice | 1.00 high | 100 | valid | extractor.invoice |
| `sample_scanned_invoice.pdf` | invoice | 0.92 high | 100 | valid | extractor.invoice |
| `ocr_test.png` | unknown | 0 | 0 | **rejected** | rejected (only 16 characters: the OCR test phrase) |

`python -m app.gating sample_documents` therefore exits with code 1. That
is by design: the exit code is 1 whenever any document is rejected.

---

## 7. Testing

**62 automated tests**, all passing. That's 27 for Layer 1 in
`tests/test_parser.py` and 35 for Layer 2 in `tests/test_gating.py`.

Layer 2 tests mostly build `ParsedDocument` objects straight from text,
so they're fast and need no OCR:

| Area | What is tested |
|---|---|
| The 5 known types | Invoice, PO, contract, resume, technical document: correct type, confidence, no missing fields, correct route, evidence on page 1 |
| Unknown | A personal letter: `unknown`, manual review, no field checks |
| Ambiguous | A document that is equally an invoice and a PO: not forced into either type, both candidates and their evidence reported, manual review |
| Invoice mentioning a PO | Still an invoice |
| Empty / failed | Blank pages: rejected. Layer 1 failure: rejected with the reason. Garbage symbols: review |
| Short | Suspiciously-short warning, not a rejection |
| OCR quality | Confidence 0.45: review (route kept as suggestion). 0.72: warning. 0.97: valid with quality 100 |
| Missing fields | 1 required missing: warning. 2 missing: review, not rejection. Optional missing: still `valid`. Per-type checks for PO, resume, technical |
| Contract dates | Execution date used with a note; no date at all: fine (optional) |
| Pages and evidence | Failed page 2 reported; total on page 2 gives page refs [1, 2]; OCR text without spaces; evidence box location; **every evidence string really exists on its page** |
| Other | Same input gives same output; config thresholds work; JSON round-trip |
| End to end | Real Layer 1 on a digital invoice PDF and on an OCR'd invoice image; the CLI |

Layer 1 tests (`tests/test_parser.py`) create
their own small fake documents each time (`tests/conftest.py`), so **no
real or confidential document is needed**.

| Area | What is tested |
|---|---|
| Digital PDFs | Native text used, no OCR; page numbers; boxes inside the page |
| Tables | A 3x3 ruled table extracted exactly; tables can be turned off |
| Scanned PDFs | OCR used; text correct; boxes converted to PDF points; reading order |
| Mixed PDFs | Page 1 native, page 2 OCR |
| Images | PNG, JPEG, transparent PNG, 2-page TIFF |
| Bad input | Missing, empty, corrupted, cut-in-half PDF, broken PNG, `.txt`, password-protected PDF, wrong extension |
| Options | `max_pages`, OCR off |
| Determinism | Same output twice; `engines` not affected by batch order; `ocr_applied` flag |
| Helpers | Reading-order sorting, garbled-text detection, JSON save/load |

**Realistic check:** `tests/make_sample_scan.py` creates a fake A4 tax
invoice, **rotates it slightly and adds noise** to imitate a scanner,
and saves it with no text layer. Result: **all values read correctly**
(GSTIN, invoice and PO numbers, dates, 3 line items, CGST/SGST, grand total),
with average confidence 0.97. The only mistake: `TAX INVOICE` became
`TAXINVOICE` (a missing space).

**Speed and memory on this laptop (Intel i3-1115G4):**

| Case | Time | RAM |
|---|---|---|
| Digital PDF page | ~40 ms | small |
| Scanned A4 page | ~3.3 s (+ ~6 s once per run to load the models) | ~1.1 GB peak |

---

## 8. Commands you will use

Open PowerShell, then:

```powershell
cd D:\DocMindAI
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass   # only this window
.\.venv\Scripts\Activate.ps1
```

| Goal | Command |
|---|---|
| Check the environment | `python app/utils/check_environment.py` |
| Parse every file in a folder | `python -m app.parser sample_documents` |
| Parse one file and show the text | `python -m app.parser path\to\file.pdf --print-text` |
| Only the first 5 pages, no tables | `python -m app.parser big.pdf --max-pages 5 --no-tables` |
| Never use OCR | `python -m app.parser file.pdf --no-ocr` |
| **Parse + gate** every file in a folder | `python -m app.gating sample_documents` |
| Parse + gate one file, show the evidence | `python -m app.gating path\to\file.pdf --evidence` |
| Gate an existing Layer 1 result (no re-parsing) | `python -m app.gating output\sample.parsed.json` |
| Run all tests (62) | `python -m pytest` |
| Run only Layer 2 tests | `python -m pytest tests/test_gating.py` |
| Make the fake scanned invoice again | `python tests/make_sample_scan.py` |
| Re-download models (if `models/` is deleted) | `python app/utils/download_models.py` |

Results are saved in `output/<file name>.parsed.json` (Layer 1) and
`output/<file name>.gating.json` (Layer 2). `python -m app.gating` exits
with code 1 if any document was rejected.

To tune Layer 2, change numbers in `app/gating/config.py` (thresholds,
points) or patterns in `app/gating/rules.py`. When you change a rule,
also change `RULES_VERSION` in `config.py`, so saved results show which
rules produced them.

---

## 9. Known limitations (to improve later)

### Layer 1 (parsing)

| Limitation | Example |
|---|---|
| OCR can misread characters | `TAX INVOICE` -> `TAXINVOICE`; worse on blurry scans |
| Tables without drawn lines are not detected | Columns aligned with spaces only |
| Tables on scanned pages are not detected | Text is read in rows, but not as a table structure |
| Multi-column layouts | Read top-to-bottom, which may mix columns |
| Strongly rotated scans are not straightened | The rotation-fix model is off to save RAM |
| Threshold edge cases | A page with 19 characters goes to OCR, 21 does not |
| Scanner-made text layers are trusted | Some scanners add their own (often poor) hidden OCR text; we use it as native and don't re-OCR |
| Mixed pages use one source | A page with typed text AND a scanned image uses one or the other, not both merged |

### Layer 2 (gating)

| Limitation | Example / effect |
|---|---|
| Rules were written against synthetic documents only | Real invoices, POs and contracts will use wording the rules haven't seen. Expect to tune `rules.py` after testing real files |
| English only | Hindi or other-language documents will come out `unknown` |
| Only 5 types | A quotation, delivery challan, receipt or bank statement will be `unknown` or, if it shares wording, mis-scored (a quotation looks like an invoice). Unknown goes to manual review, never to an extractor |
| Fixed points, not learned | Weights were set by judgement, not measured. Real documents are needed to check them |
| Presence checks, not values | `invoice_number` found means "a label followed by something with a digit" was seen, not that the value is valid. Layer 3 must still read and check the values |
| Candidate name is a guess | The first top line that looks like a name. A resume starting with a company letterhead may pick the wrong line (the result says "heuristic") |
| Phone pattern is loose | Any 10 to 13 digit number counts as contact info in a resume |
| Only first 5 pages classified | A document whose type only shows up after page 5 may be `unknown` (validation still reads all pages) |
| Multi-document PDFs | One PDF holding an invoice and a PO is reported as one document (usually ambiguous); it's not split |
| `between ... and ...` evidence is cut at 160 characters | Long party definitions are shortened in the evidence text |

These limits are why anything uncertain goes to **manual review**, not to
an extractor: unknown or ambiguous type, low classification confidence,
very low OCR confidence, and several missing required fields.

---

## 10. Full project layout now

```
D:\DocMindAI\
├── .venv\                     Private Python 3.11 environment (~924 MB)
├── app\
│   ├── parser\                LAYER 1 (built)
│   │   ├── __init__.py, __main__.py
│   │   ├── document_parser.py, file_types.py, pdf_parser.py
│   │   ├── image_parser.py, ocr_engine.py, table_extractor.py
│   │   ├── schemas.py, options.py
│   │   └── pdf_smoke_test.py, ocr_smoke_test.py
│   ├── gating\                LAYER 2 (built)
│   │   ├── __init__.py, __main__.py, gate.py
│   │   ├── rules.py, classifier.py, validators.py, quality.py
│   │   └── text_utils.py, schemas.py, config.py
│   ├── extractor\             LAYER 3 (empty, next)
│   └── utils\
│       ├── ocr_config.py, download_models.py, check_environment.py
├── tests\
│   ├── conftest.py            Generates fake test documents
│   ├── test_parser.py         27 Layer 1 tests
│   ├── test_gating.py         35 Layer 2 tests
│   └── make_sample_scan.py    Makes the fake scanned invoice
├── sample_documents\          sample.pdf, ocr_test.png, sample_scanned_invoice.pdf
├── output\                    *.parsed.json and *.gating.json results
├── models\paddlex\            OCR models (~31 MB incl. font)
├── requirements.txt           Exact versions (runtime)
├── requirements-dev.txt       + pytest
├── pytest.ini                 Test settings
├── .gitignore                 Keeps venv, models, outputs, real documents out of git
├── README.md                  Short reference
└── WALKTHROUGH.md             This file
```

---

## 11. What's next

1. **Try your real documents.** Put a few non-confidential invoices, POs,
   contracts, resumes or scans in `sample_documents\` and run
   `python -m app.gating sample_documents --evidence`. This is the most
   valuable next step: it shows which rules and limits in section 9
   actually matter for you, and gives real examples to tune against.
2. **Layer 3, extraction:** for documents routed to `extractor.<type>`,
   read the actual field values (invoice number, dates, amounts...) into
   JSON, with the page number and text evidence for every value. Layer 2's
   field evidence shows where to look.
