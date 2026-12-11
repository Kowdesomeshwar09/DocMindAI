# DocMind AI: What Has Been Built So Far

This document explains, in simple terms, everything set up and built so far:
what each piece does, how it works, and why each decision was made.

- **Day 1 (09-12-2026):** environment setup (Python, PaddleOCR, models, smoke tests)
- **Day 2 (10-12-2026):** Layer 1, the document parser, plus tests and one bug fix
- **Day 2, later (10-12-2026):** Layer 2, gating and validation (section 6)
- **Day 2, evening (10-12-2026):** a test on 17 realistic documents, Layer 2
  fixes from it (section 6.9), and a local web UI for Layers 1 + 2 (section 7)
- **Day 2, night (10-12-2026):** Layer 3 started: shared extraction core and
  the invoice extractor, with arithmetic checks (section 8)
- **Day 3 (11-12-2026):** Layer 3 M2: invoice line items on scanned and
  photographed pages, rebuilt from OCR boxes (section 8.9)
- **Day 3, later (11-12-2026):** M2 validation tool for real invoices against
  hand-verified answer keys (section 8.10)

### Where things stand now

| Piece | State | Tests |
|---|---|---|
| Environment (Python 3.11, PaddleOCR CPU, 2 small OCR models) | Done, works offline | `check_environment.py`: 19/19 |
| Layer 1: parsing | Done | 27 |
| Layer 2: gating and validation (rules `2026.12.10-2`) | Done, tuned once on realistic documents | 47 |
| Web UI (`python -m app.web --open`) | Done | 18 |
| Layer 3: extraction, invoices (extractor `2026.12.10-2`) | Invoices done, line items from digital tables and from scanned / photographed pages. Validation on real invoices waiting for documents. Other types not started | 119 |

**211 tests, all passing.** All work is on the single branch `main`;
`git log` shows which changes are committed.

### Change log

| # | Change | Where |
|---|---|---|
| 1 | Environment set up: venv, PaddlePaddle 3.2.2 CPU, PaddleOCR 3.8, PP-OCRv5 mobile models in `models/`, check and smoke-test scripts | Section 2 |
| 2 | Layer 1 parser: file type from bytes, native text or OCR per page, boxes, tables, ok/partial/failed | Section 3 |
| 3 | Fix: the `engines` field depended on what was parsed earlier in the same run; now it only reflects this document (`ocr_applied` flag) | Section 5 |
| 4 | Layer 2: rule-based type with evidence, content checks, quality score, status and route | Section 6 |
| 5 | Fixes while building Layer 2: `Invoice Number:` was taken as a title; contract "entered into on ..." dates were missed | Section 6.3, 6.4 |
| 6 | 17 realistic fictional test documents + answer key + scoring script (`tests/make_realistic_samples.py`, `tests/evaluate_samples.py`) | Section 6.9 |
| 7 | Layer 2 fixes from that test: two documents in one PDF flagged; `CASH / CREDIT BILL` = invoice; PO supplier never taken from the letterhead; totals from table rows; item table vs header grid; label variants; clearer message for unreadable scans. Score 13/17 -> 15/17 | Section 6.9 |
| 8 | Local web UI: upload, type + evidence, checks, issues, page viewer with highlighted boxes, re-run, delete | Section 7 |
| 9 | Layer 3 (M0 + M1): shared core (normalising amounts / dates / words, evidence boxes, candidate choice) and the invoice extractor: 30 fields, line items from ruled tables, 10 arithmetic / cross-field checks, explainable confidence, command line | Section 8 |
| 10 | Layer 3 M2: line items on scanned / photographed invoices, rebuilt from Layer 1's OCR boxes (header found, tilt removed, columns from header and value positions, wrapped lines, multi-page). Row checks for discount / taxable / CGST / SGST / IGST; empty cells stay `missing`; unreliable tables marked `uncertain`. Schema 1.1 (additive). Snapshot tests prove digital output unchanged | Section 8.9 |
| 11 | M2 validation: git-ignored `sample_documents/real_invoices/`, answer-key templates, `tests/evaluate_invoices.py` (field, category, row and evidence scores; missing never counted correct; likely cause per failure; page images with boxes). Dry run on the fictional invoices. No extraction rule changed | Section 8.10 |
| 12 | Validation tool fixes, found in a review before the real run (no extraction change). G1: an answer key's `kind` (digital / scan / photo) is now chosen by the person and checked; before, `init` guessed it from the file extension (every PDF `"digital or scan"`, every PNG `"photo"`), which could silently mix M1 and M2 results in the by-kind table. G2: a value the extractor marks `computed` (due date from `Net 30`, a sum of charges) for something not printed is now its own outcome `computed`, not `spurious`. 16 regression tests | Section 8.10 |

Git history: `5ad39b8` Layer 2, `22a4387` test-document scripts,
`33d7989` Layer 2 fixes, `033f4a3` web UI.

---

## 1. The big picture

DocMind AI will read business documents (invoices, purchase orders,
contracts, resumes, scans, photos) and turn them into structured JSON.
It has three layers, and a web UI in front of the first two:

```
  Your file (PDF / JPG / PNG ...)
        |
        |   dropped into the WEB UI (section 7)  <-- BUILT
        |   or given to the command line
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
| Layer 3: EXTRACTION   |   <-- invoices BUILT (section 8)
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
wrong the same way every time. See section 11.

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
| `invoice.title` | A title line like `TAX INVOICE`, `Sample Invoice`, `CASH / CREDIT BILL`, `Bill of Supply` (first 8 lines only) | 5 |
| `invoice.number_label` | `Invoice No`, `Invoice Number`, `Inv #`, `Bill No.` | 3 |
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

**More than one document in one file.** Separately from scoring, the
title rules are run on the top of **every page** (`page_titles` in the
result). If different pages carry titles of different types (for example
`PURCHASE ORDER` on page 1 and `Tax Invoice` on page 2), an error
`multiple_documents_suspected` is raised and the file goes to manual
review. The same title repeated on every page is fine (one long invoice).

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
- invoice total from a table row labelled `Total` (Tally-style invoices,
  where the amount sits in the table, not next to a text label)
- party from `M/s <name>` with no label

Some details that came from the realistic-document test (section 6.9):
- Labels may end with `)`, `:`, `-`, `,` or a line break, so
  `Buyer (Bill to)` and the letter-style PO `To,` + `M/s Vendor` both work.
- Words inside a label must be on one line: a title ending in `BILL`
  followed by `Date :` on the next line is **not** a "Bill Date" label.
- A PO's supplier is **never** taken from a bare company name, because the
  company at the top of a PO is the buyer's letterhead. No `To,` /
  `Supplier` / `Vendor` / `M/s` means "supplier missing".
- Line items only count a table whose header names items and
  quantities/amounts (`Description ... Amount`), not any grid on the page.

**Missing optional content never changes the status.** It is listed in
`missing_optional_fields` as information only.

### 6.5 Step 3: quality checks (`quality.py`)

The quality score starts at **100**, and each problem removes fixed points:

| Check | Severity | Points |
|---|---|---|
| Layer 1 failed (corrupt, password, unsupported...) | critical | score = 0 |
| Fewer than 20 visible characters (empty). If the pages were OCR'd, the code is `unreadable_scan` and the message says to rescan | critical | score = 0 |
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
| `needs_review` | Any error (unknown/ambiguous/low-confidence type, more than one document in the file, failed pages, very low OCR confidence, 2+ required missing, garbage text) or quality below 50 | `manual_review` |
| `valid_with_warnings` | Only warnings (e.g. 1 required field missing, moderate OCR confidence) | `extractor.<type>` |
| `valid` | Nothing above | `extractor.<type>` |

Even when routed to manual review, `suggested_extractor` keeps the best
guess (for example `extractor.invoice` for a badly scanned invoice), so a
reviewer can confirm it quickly. `review_reasons` lists why.

### 6.7 The GatingResult JSON

Real result for the scanned invoice (shortened):

```json
{
  "rules_version": "2026.12.10-2",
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
| `page_titles` | The document title found at the top of each page (used for the multi-document check) |
| `page_references` | Pages where the evidence was found |

### 6.8 Results on the sample files

| File | Type | Confidence | Quality | Status | Route |
|---|---|---|---|---|---|
| `sample.pdf` | invoice | 1.00 high | 100 | valid | extractor.invoice |
| `sample_scanned_invoice.pdf` | invoice | 0.92 high | 100 | valid | extractor.invoice |
| `ocr_test.png` | unknown | 0 | 0 | **rejected** | rejected (only 16 characters: the OCR test phrase) |

`python -m app.gating sample_documents` therefore exits with code 1. That
is by design: the exit code is 1 whenever any document is rejected.

### 6.9 Realistic-document test (fictional documents)

There were no real documents yet, so `tests/make_realistic_samples.py`
creates **17 realistic but fictional** documents in
`sample_documents/generated/` (git-ignored), with an answer key
`expected.json`. They use layouts and wording the rules were **not**
written for: a Tally-style GST invoice, a US invoice, a skewed scan of a
pharmacy bill, a phone photo of an invoice on a desk, a letter-style PO
(digital and scanned), a 3-page NDA (digital and scanned), a two-column
resume, a scanned resume, a datasheet, and traps: a quotation, a delivery
challan, a PO + invoice in one PDF, a blurry scan, a sideways scan, a
blank scan.

`tests/evaluate_samples.py` runs Layer 1 + 2 on every file and compares
with the answer key (`unknown` = must not go to an extractor; `ambiguous`
= must go to review; `rejected` = must be rejected):

| Run | Result | Main problems |
|---|---|---|
| First (rules `-1`) | 13/17 | Pharmacy bill `unknown`; PO + invoice PDF silently routed as a **valid PO**; PO supplier taken from the buyer's letterhead; Tally total and labels missed; Tally header grid taken as the item table; blurry scan rejected with "nothing to process" |
| After fixes (rules `-2`) | **15/17** | Blurry and sideways scans (below) |

The answer key was **not** changed between runs. Every fix got a test
built from synthetic text in `tests/test_gating.py`, not from these files.

The 2 remaining "failures" are handled safely but not read:
- **Blurry scan:** OCR read 2 characters, so it's rejected with "rescan
  in focus at 300 DPI". Correct behaviour; nothing more can be done
  without a better scan.
- **Sideways scan (rotated 90°):** OCR gives garbage (confidence 0.42),
  so it goes to manual review. Fixing this needs a Layer 1 change
  (retry poor pages at 90/180/270°), not done yet.

Honest caveat: the same author wrote these documents and the rules. A
good score here is necessary, not sufficient. Real documents are the
real test: put them in `sample_documents/real/` with an `expected.json`
and run `python tests/evaluate_samples.py sample_documents\real`.

---

## 7. The web UI

A browser page for Layers 1 + 2: drop a document in, see what was read,
what type it is and why, what's missing, and where it goes next.

### 7.1 Start it

In a PowerShell terminal (in VS Code: **Terminal → New Terminal**):

```powershell
cd D:\DocMindAI
.\.venv\Scripts\python.exe -m app.web --open      # opens http://127.0.0.1:8000
```

Keep the terminal open while you use it; stop it with **Ctrl+C**. If the
browser doesn't open, go to http://127.0.0.1:8000 yourself.

Options: `--port 8080` (if 8000 is already in use), `--max-upload-mb 100`.

### 7.2 Privacy and memory

- The server listens on **127.0.0.1 only**, so other computers on your
  network can't open it. (`--host 0.0.0.0` would allow that; it prints a
  warning.)
- Uploaded files and their results are stored in `output\web\<id>\`,
  which git ignores. **Delete** in the UI removes the file and all its
  results. Nothing is sent anywhere: the page loads no internet fonts,
  scripts or analytics (a test checks this).
- **One document is processed at a time.** Several uploads wait in a
  queue, so at most one OCR model is in memory (about 1 GB once OCR has
  loaded, as before).
- Uploads over 50 MB are refused. File names are cleaned, so a name like
  `..\..\x.pdf` cannot write outside the store.
- The `<id>` is the first 16 characters of the file's SHA-256, so uploading
  the same file again replaces its old results instead of making a copy.

### 7.3 What you see

| Part | Shows |
|---|---|
| Left side | Drop zone (or click to choose files), options (OCR on/off, first N pages), upload queue with progress, the list of documents with their status, and a filter box |
| Top cards | Document type and confidence, status, next step (route, plus the best-guess extractor when sent to review), quality score |
| Red/orange banner | Why it was rejected or why it needs review |
| **Overview** tab | *Why this type*: the explanation, a score bar per type, and every piece of evidence with its points. *Content checks*: found ✓, required missing ✕, optional missing –, with the text found and any note. *Issues*: severity, message, pages and points deducted |
| **Pages** tab | The page image with every text box drawn on it, and evidence highlighted (blue: type, green: content, purple: page title). Clicking `p1` next to any evidence in the overview jumps here and flashes that box. Click a box to see the text read there. *Colour OCR lines by confidence* marks lines read with low (red) or medium (orange) confidence |
| **Text** tab | The text of each page and any tables found |
| **JSON** tab | The full Layer 2 and Layer 1 results, with download links |
| Buttons | **Re-run checks** runs Layer 2 again on the saved text (no OCR, under a second): use it after editing `rules.py` or `config.py`. **Original file** downloads the upload. **Delete** removes it |

Light or dark colours follow your Windows setting.

### 7.4 The files

```
app\web\
├── __main__.py      python -m app.web (starts uvicorn on 127.0.0.1)
├── server.py        FastAPI: upload, list, details, page images, re-run, delete
└── static\          index.html, styles.css, app.js (plain HTML/CSS/JS, no build step)
```

API, for scripts (all JSON):

| Request | Does |
|---|---|
| `POST /api/documents` (form: `file`, `ocr`, `max_pages`) | Parse + gate one file, return its summary |
| `GET /api/documents` | All documents, newest first |
| `GET /api/documents/<id>` | `meta`, `parsed` (Layer 1) and `gating` (Layer 2) |
| `POST /api/documents/<id>/regate` | Re-run Layer 2 only |
| `GET /api/documents/<id>/pages/<n>.png` | Page image (rendered locally, cached) |
| `GET /api/documents/<id>/file`, `.../gating.json`, `.../parsed.json` | Downloads |
| `DELETE /api/documents/<id>` | Delete everything for that document |
| `GET /api/status` | Models present, OCR loaded, busy, rules version |

The page images are drawn the same way Layer 1 saw the page (photo
rotation applied), and boxes are placed in **percent of the page size**,
so they line up whether the coordinates were PDF points or image pixels.

### 7.5 Checked

- 18 automated tests (`tests/test_web.py`): the full upload → view →
  re-run → delete flow; OCR image; same file twice; broken PDF and `.txt`
  (rejected, not crashed); size limit (partial upload removed);
  `max_pages=0` refused; bad and path-traversal IDs; file-name cleaning;
  no external URLs in the page; page image has the same shape as the page.
- In the browser: the GST invoice, the PO + invoice PDF (review banner),
  the two-column resume, the phone photo (OCR boxes line up on the tilted
  page), and the blurry scan (rejection reason). A browser upload went
  through the queue and opened automatically. No console errors, in
  light and dark mode.

Not covered by tests: drag-and-drop itself and the Delete confirmation
dialog (both use the same API calls that are tested).

---

## 8. Layer 3: extraction (invoices)

### 8.1 What it does in one sentence

For a document that Layer 2 sent to `extractor.invoice`, Layer 3 reads the
actual values into JSON: invoice number, dates, parties, GSTINs, taxes,
totals and line items. Each value comes with:

- its page and the exact text it came from
- its box on the page
- how it was found
- how far to trust it, and why

It does not guess. A value that isn't printed stays empty and is marked
`missing`. When two different values compete, the field is marked
`conflict` and left for a person to choose.

Like Layer 2, it is plain Python rules: no AI model, no internet, no new
packages. Layers 1 and 2 were not changed. Model inference was not
needed: every test case could be explained by labels, positions and
arithmetic.

### 8.2 Run it

```powershell
python -m app.extractor sample_documents --fields
```

This parses, gates and extracts each file. It writes
`output\<name>.extraction.json` and prints a summary, for example:

```
[COMPLETE_WITH_WARNINGS] 01_gst_tax_invoice.pdf  (invoice, 121 ms)
    all required fields found; review: supplier_address, supplier_gstin, shipping_gstin
    invoice_number  found     0.90  SGE/2026-27/0412
    invoice_date    found     0.95  2026-11-27
    supplier_name   found     0.92  Shree Ganesh Electricals
    customer_name   found     0.90  Orchid Valley Hospital Pvt Ltd
    grand_total     found     0.99  60,652.00
    line items: 2 (extracted)
    checks: 7 passed, 0 failed
```

Documents that Layer 2 sent to manual review are **skipped**, with Layer
2's reason. `--force` extracts them anyway. The result is then marked
`forced`, always needs review, and carries a warning.

### 8.3 The files

| File | Role |
|---|---|
| `extract.py` | Entry point `extract_document(parsed, gating)`. Follows Layer 2's route, picks the extractor, works out the final status, never raises |
| `schemas.py` | The output: `ExtractionResult`, `ExtractedField`, `LineItem`, `Check`. Evidence reuses Layer 2's `Evidence` unchanged |
| `config.py` | Every number: base confidence per method, thresholds, tolerances, date order |
| `core/normalize.py` | Text to values: amounts (`Rs. 1,23,456.50`, `$1,284.50`, `(500.00)`), dates, amounts in words, quantities, GSTIN check digit |
| `core/page_index.py` | Maps a position in the page text to Layer 1's boxes. On digital PDFs it reopens the file (read-only) to get the **exact** box of the value |
| `core/layout.py` | Label-to-value: same line (`Invoice No: X`), next line (`Invoice No.` above `X`, checked with boxes), and party sections (`Bill To` + name + address) |
| `core/candidates.py` | Collects every reading of a field and chooses one, or reports a conflict. Builds the confidence explanation |
| `core/tables.py` | Item tables: maps headers to columns (description, HSN, qty, rate, amount ...), separates item rows from tax / total rows |
| `core/ocr_tables.py` | Item tables on scanned / photographed pages, rebuilt from OCR line boxes (section 8.9) |
| `invoice/fields.py` | The 30 fields and all label wordings (data, not logic: add new wordings here) |
| `invoice/extractor.py` | The invoice strategies |
| `invoice/checks.py` | Arithmetic and cross-field checks |

### 8.4 How a value is found

Several methods look for each field, and each reading is a **candidate**.
Every method has a base confidence:

| Method | Example | Base |
|---|---|---|
| Table cell | `Output CGST @ 9%` row, amount column | 0.95 |
| Table cell rebuilt from OCR boxes (scans, section 8.9) | `12` under `Hours` on a phone photo | 0.90 |
| Label, value on the same line | `Invoice #: 2026-0412` | 0.95 |
| Label, value on the next line | `Invoice No.` with `SGE/2026-27/0412` below it (same box, or directly below) | 0.90 |
| Generic label chosen by position | a plain `Dated`: the one **nearest the invoice number** wins, others get -0.25 | 0.85 |
| Signature line | `for Shree Ganesh Electricals` | 0.80 |
| "payable to" | `make checks payable to Bluefin Creative Studio LLC` | 0.75 |
| Pattern, no label | `Net 30`, a GSTIN outside any customer section | 0.60 |
| Top of page 1 (letterhead) | first name-like line before any party label (+0.10 with `Ltd`, `LLC` ...) | 0.60 |
| Computed | due date = invoice date + `30 Days` | 0.70 |

The Tally invoice shows why position matters. It has two `Dated` labels:
one next to the invoice number, one next to the buyer's order number.
Layer 3 takes the first for the invoice date because it is nearest the
invoice number, and the second is kept as a lower-ranked alternative.
(Layer 2 points both `Dated` evidences at the first box. That Layer 2
issue was not changed, because Layer 3 finds boxes by position itself.)

### 8.5 How confidence works

1. Start from the method's base confidence.
2. On scans and photos, multiply by the OCR confidence of that line.
3. If another method reads the **same** value, combine them:
   `1 - (1 - a) x (1 - b)`, at most 0.99.
4. If a format check fails (for example the GSTIN check digit), subtract 0.20.
   If a cross-field check fails, also subtract 0.20.
5. If a check that uses the value passes, add 0.10.

Every step is written into `confidence_factors`, so the number can be
explained:

```json
"value": "Shree Ganesh Electricals",
"method": "signature",
"confidence": 0.92,
"confidence_factors": [
  "'for <name>' signature line: 0.80",
  "also read by top of page 1 (letterhead) (0.60): 1-(1-0.80)x(1-0.60) = 0.92"
],
"source": {"page_number": 1, "matched_text": "for Shree Ganesh Electricals",
           "bbox": [393.69, 518.91, 495.74, 530.61], "source": "native"},
"bbox_precision": "exact"
```

The confidence decides the field's **status**:

| Status | Meaning |
|---|---|
| `found` | confidence 0.80 or more |
| `uncertain` | a value was read, but confidence is below 0.80. The value is kept, so check it |
| `conflict` | two different values with confidence within 0.05 of each other. The value is left empty and both are listed in `alternatives` |
| `missing` | nothing was found. The value is empty, and nothing was made up |
| `invalid` | the value fails a hard format rule |

Each value also records its **provenance**:

- `extracted`: copied as printed
- `normalized`: `27-Nov-2026` became `2026-11-27`, `Rs. 60,652.00` became `60652.0`
- `computed`: worked out from other values, never printed; the note says how

### 8.6 Checks

Checks **never change a value**. Each check reports one of three outcomes:

- **passed**
- **failed**, with `expected`, `actual` and `difference`
- **could not run** (`passed: null`), because a value it needs is missing

| Check | Severity if it fails |
|---|---|
| Each line: quantity x rate = amount (on scans also: discount, taxable value, CGST / SGST / IGST of the row) | warning (row marked `uncertain`) |
| Sum of line amounts = subtotal (taxable values when every row has one) | error |
| Row CGST / SGST / IGST add up to the tax total (scans with tax columns) | warning |
| CGST = SGST | warning |
| Tax = base x rate (e.g. 9% of 51,400 = 4,626) | warning |
| IGST is not charged together with CGST/SGST | error |
| Total tax = sum of the taxes | warning |
| Grand total = subtotal - discount + taxes + charges + round off (within 1.00, or 0.05 when a round-off line is printed) | error |
| Amount in words = grand total | error |
| Due date is not before the invoice date | warning |
| Supplier and customer GSTIN differ; same state uses CGST+SGST, different states use IGST | warning |

The GSTIN **check digit** (the last character is a checksum) is checked
on every GSTIN. The made-up GSTINs in the generated test invoices fail
it, as they should, so those fields come out `uncertain`.

### 8.7 Status of the whole result

| Status | When |
|---|---|
| `complete` | All required fields `found` (invoice number, invoice date, supplier, customer, grand total), every check that could run passed, no warnings |
| `complete_with_warnings` | Required fields found, but optional fields are uncertain or a warning-level check failed. `status_reason` lists them |
| `needs_review` | A required field is missing, uncertain or in conflict, an error-level check failed, or extraction was forced. Reasons are in `review_reasons` |
| `skipped` | Layer 2 rejected the document or sent it to review, or there is no extractor for its type yet |
| `failed` | Something went wrong inside. The error is in `status_reason`; the program does not crash |

A missing **optional** field (PO number, due date, GSTIN ...) never blocks
a document.

### 8.8 Results on the generated documents

These were run on the fictional documents from section 6.9, using their
saved Layer 1 results. Every value below was compared by hand with the
document text.

| File | Result | Notes |
|---|---|---|
| 01 GST invoice (Tally, digital) | complete_with_warnings | All 20 fields found are correct, both line items, 7/7 checks pass (46,000 + 5,400 + 2 x 4,626 = 60,652; words = total). Due date computed from `30 Days`. Uncertain: supplier address (letterhead only) and the made-up GSTINs (check digit) |
| 02 US invoice (digital) | complete_with_warnings | All correct incl. sales tax 0.00 and late fee 69.50; 1,215 + 0 + 69.50 = 1,284.50 passes. `Net 30` uncertain (no label) |
| 03 pharmacy bill (scan) | needs_review | Bill no., date (2 Dec, DMY noted), customer, gross 393.00 - discount 19.65 = net 373.35 passes. Supplier only from the letterhead (0.57), so review. Line items: 3 since M2 (section 8.9) |
| 04 US invoice (phone photo) | complete_with_warnings | Same values as 02, read through OCR. Line items: 2, both correct, since M2 (section 8.9) |
| 14 blurry scan | skipped | Layer 2 rejected it |
| 15 sideways scan, 16 PO + invoice in one file, 12 quotation | skipped | Layer 2 sent them to review; its reason is repeated |
| 05 purchase order | skipped | No PO extractor yet |

This is a check on 6 self-made documents, **not** a measure of accuracy
on real invoices.

### 8.9 Line items on scanned and photographed pages (M2)

Layer 1 does not see tables on OCR pages: it gives one box per text line
(text, box, OCR confidence). Layer 3 now rebuilds the item table from those
boxes in `core/ocr_tables.py`. There is no new model, no new package, and
OCR is not run again. Digital PDFs still use the ruled-table path. That
path's output is unchanged, and the snapshot tests in `tests/golden/`
check this.

**How a table is rebuilt (each page):**

1. **Find the header.** Look for OCR lines that name a column (`Sl`,
   `Description`, `HSN`, `Qty` / `Hours`, `Rate`, `Disc %`, `Taxable Value`,
   `GST %`, `CGST`, `Amount` / `Line Total` ...) and lie on one straight
   line, possibly sloping. It needs at least a description column and a
   quantity, rate or amount column; the line naming the most columns wins. A header line that OCR read as one block
   (`Description  Qty  Rate`) is split by its words.
2. **Straighten the page.** The slope of the header line is the tilt.
   Every box is turned back by that tilt, x and y, around the header. Row
   and column work then happens on level boxes. The original boxes are kept
   and are the ones used as evidence. On sample 04 (phone photo) the tilt
   is 3.5°; on the 03 bill scan it is 1.8°.
3. **Columns.**
   - Each header cell gives a column. Two-line headers are joined:
     `Taxable` over `Value` is one column. `CGST` over `Rate | Amt` gives
     `cgst_rate` and `cgst_amount`.
   - Headers are often left-aligned while the numbers below are
     right-aligned. So number columns are widened to where their **values**
     actually are: values in one column overlap from row to row (a "lane"),
     and lanes are matched to the number headers left to right.
   - Column borders are half-way between columns.
4. **Rows.**
   - Boxes below the header are grouped into lines by their straightened
     height.
   - A line with a number or an Sl. no. starts an item.
   - A line with only text (a wrapped description) joins the nearer item,
     above or below. If it is equally near both, it joins the one above and
     a note says so.
   - A line whose label is a total (`Total`, `CGST @ 9%`, `Sub Total` ...)
     and which has no quantity *and* rate is a summary line. An item called
     `Total Station Survey Kit` has both, so it stays an item.
   - The table ends at the first non-summary line after the totals, at a
     text-only line wider than half the table (a footer), or at a gap of
     4 line heights.
5. **Merged OCR lines.** When OCR read two cells as one line
   (`5      2,400.00`), the line is split by the estimated position of each
   word, but only if every part that lands in a number column reads as a
   number. Each part's box is estimated (`bbox_precision: "estimated"`,
   -0.10). Otherwise the row is marked `uncertain` with the reason ("OCR
   read ... as one line across columns Qty, Rate") and nothing is guessed.
6. **Next pages.**
   - A page that repeats the header is read the same way.
   - A page with no header, after a table that did not reach its totals, is
     read with page 1's columns (scaled to the page width). Those rows get
     -0.10 and a note.
7. **When the table is not trusted.** The table is unreliable when:
   - the tilt is over 8°,
   - the header cells are not on one line,
   - more than half of the rows had problems.

   Its rows are kept but marked `uncertain`, `line_items_status` becomes
   `uncertain`, and the result needs review.

**Cell values and confidence.** Each cell is read with the same rules as
digital cells (amounts, percentages, quantities). Confidence is built like
this:

| Step | Effect |
|---|---|
| Method base: table cell rebuilt from OCR boxes | 0.90 |
| x OCR confidence of the line (the lowest, if the cell spans several lines) | e.g. x 0.97 |
| Cell crosses a column border | -0.05 |
| Split from a merged OCR line | -0.10 |
| Continuation page without a header | -0.10 |
| A row check that uses the cell passes / fails | +0.10 / -0.20 |

A cell below 0.80 is `uncertain`. So OCR confidence 0.55 gives
0.90 x 0.55 + 0.10 = 0.60, and the cell and its row need review.

**Row checks.** These only run when every input is printed:

- quantity x rate = gross
- gross - discount (amount or %) = taxable value
- tax = base x rate (for CGST, SGST, IGST and GST)
- the amount equals the base, base + taxes, or base x (1 + rate)

A failed check marks the row `uncertain` with expected / actual /
difference. It never changes a value.

At the document level:

- The sum of the taxable values is compared with the subtotal, when every
  row has one.
- The row CGST / SGST / IGST amounts are added up and compared with the
  tax totals.
- When rows show a taxable value and a tax-inclusive amount and no tax
  lines are printed, the grand total check counts the row taxes
  (amount - taxable value).

**Empty cells stay empty.** A blank cell in a number, HSN or unit column
becomes `missing` with the note "'Qty' is empty in this row". It is never
worked out from the other cells (13,000 / 3,250 is not written in as 4).
A missing quantity or rate marks the row `uncertain`. A missing HSN does
not.

**Totals on tilted pages.** Layer 1 joins text without straightening it,
so on a tilted page it can put `Total` next to the line above's amount.
The straightened table reads the totals too.

- If the page-text reading of a label's line gives a **different** amount
  from the table, the page-text reading is dropped, and the kept value
  says why in its confidence factors.
- If an item row's description starts with a total word
  (`Total Station ...`), any total read from that line is dropped, with an
  `item_row_not_a_total` info issue.

**Line-item status** (`line_items_status`):

| Value | When |
|---|---|
| `extracted` | Table(s) rebuilt and trusted |
| `uncertain` (new) | A table was found but could not be rebuilt reliably; rows kept, all marked `uncertain`, warning `line_items_uncertain` |
| `not_found` | No item-table header on the scanned pages (before M2 this was `not_supported`) |

**Output changes (schema 1.1, additive).** Existing fields are unchanged.
New fields:

- `LineItem.method`: `table` (digital) or `ocr_table`.
- `LineItem.source`: the row's evidence, a union box of all its cells.
- `LineItem.row_text`: the row as read, for example
  `Qty: 12 | Rate: $85.00`.
- `LineItem.note`: why a row is uncertain.
- `bbox_precision: "estimated"` for split cells.

A real result (sample 04, the phone photo, in pixels):

```json
"method": "ocr_table", "status": "ok",
"row_text": "Description: Brand identity refresh - concept round | Hours: 12 | Rate: $85.00 | Line Total: $1,020.00",
"source": {"matched_text": "Brand identity refresh - concept round", "bbox": [148.0, 462.0, 885.0, 533.0],
           "source": "ocr", "ocr_confidence": 0.9432, "rule_id": "invoice.line_item.ocr_table"},
"cells": {"quantity": {"value": 12.0, "raw_value": "12", "status": "found", "confidence": 0.9899,
            "confidence_factors": ["table cell rebuilt from OCR boxes: 0.90", "x OCR confidence 0.99",
                                   "+0.10 confirmed by row check: amount = quantity x unit price"],
            "bbox_precision": "line",
            "source": {"matched_text": "12", "bbox": [589.0, 479.0, 617.0, 505.0], "ocr_confidence": 0.9888}}, ...},
"checks": [{"code": "row_amount", "passed": true, "message": "quantity x unit price = 1,020.00, row says 1,020.00"}]
```

**Results on the samples:**

| Sample | Before M2 | Now |
|---|---|---|
| 04 US invoice (phone photo, 3.5° tilt) | no items | 2 items, both correct and `ok`; 12 x 85 = 1,020 and 3 x 65 = 195 pass; sum 1,215 = subtotal passes |
| 03 pharmacy bill (scan, 1.8° tilt) | no items | 3 items, descriptions, batch, rate and amount all correct; sum 393 = gross passes. Item 1 `ok` (2 x 32.50 = 65). Items 2 and 3: OCR found no quantity (the printed `1` was missed), so quantity stays empty and the rows are `uncertain` |
| Generated scans (straight, +2°, -4°, phone photo, 2-page scanned PDF, wrapped description) | no items | all items, CGST, SGST and total match the answer key (tests) |
| All 9 digital samples | | output identical to the committed M1 code |
| 06, 08, 10, 14, 15, 17 (other scans) | | unchanged (not invoices, or rejected by Layer 2) |

**Cost.** No extra OCR and no model. Rebuilding a table takes a few
milliseconds; OCR still takes about 3.5 s per page.

### 8.10 Validating M2 on real invoices

Before M3, M2 is checked on real invoices. A person verifies the right
answers by hand, and a script compares every extracted value with them.
The script only measures. It does not change any extraction rule.

**Where things go (all git-ignored, never uploaded):**

| What | Where |
|---|---|
| Real invoices (PDF, JPG, PNG ...) | `sample_documents\real_invoices\` (its own `.gitignore` line) |
| Their answer keys | the same folder, `<document>.expected.json` |
| Reports, page images with boxes, OCR cache | `output\validation\<date_time>\`, `output\validation\cache\` |

**Steps:**

```powershell
python tests/evaluate_invoices.py init sample_documents/real_invoices            # one empty answer key per document
python tests/evaluate_invoices.py init sample_documents/real_invoices --prefill  # or: pre-filled from the extractor, NOT verified
# fill in each *.expected.json from the paper, set "verified": true
python tests/evaluate_invoices.py run sample_documents/real_invoices             # report in output\validation\<date_time>\report.md
```

**The answer key.** One JSON file per document.

- A value is what is **printed**: amounts and rates as numbers, dates as
  `YYYY-MM-DD`.
- `null` means "not printed on this document". Extracting nothing is then
  right, and extracting something is `spurious`.
- A key left out is not evaluated.
- A value can carry its location, `{"value": 12000, "page": 1, "bbox": [...]}`.
  Then the evidence box is also checked.
- `kind` must be `digital` (PDF with a text layer), `scan` (scanned PDF or
  scanner image) or `photo` (camera / phone picture). `init` writes
  `"kind": "TODO"`: the tool does not guess, because a PNG may be a scan or
  a photo and a PDF may hold a photo. The by-kind table, which separates the
  digital (M1) results from the scanned / photographed (M2) ones, depends on
  it.
- Keys with `"verified": false` or any `TODO` left are refused. So a
  pre-filled key cannot be used until someone has checked it.

**How each printed value is scored:**

| Outcome | Meaning |
|---|---|
| `correct` | right value, status `found` |
| `correct_flagged` | right value, but marked uncertain / invalid (a reviewer looks at it) |
| `incorrect` | **wrong value marked `found`: a silent error**, the worst case |
| `incorrect_flagged` | wrong value, but marked for review |
| `missing` | nothing extracted: status missing or conflict, row not found, or document skipped. **Never counted as correct** |

- **Strict accuracy** = correct / printed values.
- **Value accuracy** also counts `correct_flagged`.
- Values that are not printed are counted apart, outside the accuracy:
  - `absent_ok`: left empty, as it should be.
  - `computed`: the extractor worked the value out and marked it
    `provenance: "computed"`. Examples: a due date from `Net 30`, or the
    sum of several charges. It is not a false reading, so it is not
    `spurious`. If the document does print the value, the key gives it and
    the computed value is scored like any other.
  - `spurious`: a value read from the page for something that is not printed.

**Rows.** Expected and extracted rows are paired in order, by description
similarity and line total, so a missed or extra row does not shift every
row after it. Each row is:

- `exact`: every cell correct
- `exact_flagged`: correct, but some cells flagged
- `partial`
- `missed`
- `extra`

**Comparing values:**

- Numbers must agree within 0.005.
- Text ignores case, spacing and commas, treats long dashes as `-` and
  curly quotes as `'`, and ignores trailing `.`, `;` and `:`. Nothing else
  is forgiven: a one-letter OCR error is `incorrect`, and the report shows
  how close it was.
- IDs (invoice number, GSTIN, HSN) ignore spaces and case.

**Evidence and boxes.** Every extracted value is checked:

- its text is on its page,
- it has a box inside the page,
- a cell's box lies inside its row's box, on the row's page.

When the answer key gives a box, the extracted box must be on the same page
with one box's centre inside the other. Page images with the boxes drawn
(green correct, orange flagged, red wrong, purple spurious) are saved for
checking by eye.

**Likely causes.** For each failure the report gives a likely cause,
worked out from the evidence:

- the document was not sent to the extractor (Layer 2)
- no item table was found
- the row was not extracted
- the cell was read as empty by OCR
- the value is in the OCR text but was not placed in its row / column
- the label was not recognised
- the value is not in the page text (OCR missed it)
- OCR misread it (close to the right value)
- the right value is on the page but another was chosen
- a conflict

These are pointers for a person to confirm, not proof.

**Dry run** (the folder of real invoices is still empty). The 6 fictional
invoices were scored with answer keys written from the generator's source,
not from the extractor (`tests/validation_keys/`):

```powershell
python tests/evaluate_invoices.py run sample_documents/generated --keys tests/validation_keys --title "dry run"
```

| | Printed values | Strict | Value | Missing | Silent errors |
|---|---|---|---|---|---|
| Digital (01, 02) | 43 | 95.3% | 100% | 0 | 0 |
| Phone photo (04) | 18 | 94.4% | 100% | 0 | 0 |
| Scans (03, 14, 15) | 65 | 29.2% | 29.2% | 45 | 0 |

- 43 of the 45 missing values come from 14 (blurry) and 15 (sideways).
  Layer 2 does not send them to the extractor.
- On 03, the two quantities are printed `1`s that OCR did not read.
- The supplier name on 03 is an OCR misread (`SAIKRUPA` for `SAI KRUPA`);
  it is flagged, not silent.
- All 81 extracted values passed the evidence checks.

These are self-made documents: the dry run tests the tool, **not** the
accuracy on real invoices.

---

## 9. Testing

**211 automated tests**, all passing (about 75 to 200 s, depending on the load on the laptop): 27 for Layer 1 in
`tests/test_parser.py`, 47 for Layer 2 in `tests/test_gating.py`, 18
for the web UI in `tests/test_web.py` (section 7.5), and 119 for Layer 3:
`tests/test_extract_core.py` (27), `tests/test_extract_invoice.py` (19),
`tests/test_extract_golden.py` (5), `tests/test_ocr_tables.py` (26),
`tests/test_extract_invoice_ocr.py` (6) and `tests/test_evaluate_invoices.py` (36).

Layer 3 tests:

| Area | What is tested |
|---|---|
| Normalising | Indian and Western amounts, `Rs.` / `$` / `INR`, `(500.00)` as negative; dates in 7 formats, ambiguous `02/12/2026` noted, impossible dates refused; amounts in words (lakh, cents); quantities `40 Nos`; GSTIN check digit |
| Evidence | The second `Dated` points at its own box; `1` is not found inside `1,150.00`; **every value, raw text and alternative really exists on its page** |
| Choosing | Two methods agreeing raise confidence (and say how); two different values -> `conflict`, value left empty; OCR confidence lowers confidence |
| Tally-style PDF (real Layers 1 + 2) | Every printed field, 2 line items with row checks, exact boxes, every check passes; due date computed from `30 Days` and marked `computed` |
| Planted mistakes | Grand total 1,000 off: check fails with expected / actual / difference, value kept, status `needs_review`. Words disagree with total. IGST inside one state. IGST together with CGST |
| Text invoices | US invoice (sales tax, late fee, `payable to`); supplier only from letterhead -> `uncertain`, review; missing optional fields don't block; missing grand total -> `needs_review`; two invoice numbers -> conflict |
| Routing | Not extracted when sent to review, unless forced (then marked); rejected never extracted; no extractor yet -> skipped; another document's gating result -> failed; an internal error -> `failed`, never a crash |
| Other | Same output twice; an OCR'd image end to end (line-level boxes, OCR factor); the command line |
| Digital output unchanged (M2) | `tests/golden/*.json` were saved from the M1 code **before** any M2 change. Three Tally invoices and two text invoices must still give every saved value; only new keys may be added. `python tests/test_extract_golden.py --update` rewrites them (only after a deliberate change) |
| Scanned tables, fast (M2) | `tests/test_ocr_tables.py` places OCR lines by hand (text, box, confidence) and builds the page with Layer 1's own reading-order code. Covers: a plain table; tilt -5° to +5° (slope measured within 0.2°), with Layer 1's text mixed up but the table right; 11° marked unreliable; no header; wrapped descriptions (numbers on the first line or centred); empty HSN / Qty left `missing`; OCR confidence 0.55 -> `uncertain`; a planted row error reported, not corrected; `Total Station Survey Kit` / `Discount Coupon Book` kept as items; footer and gap end the table; Disc % / Taxable Value / GST % columns; a two-line `CGST` / `SGST` over `Rate | Amt` header; a merged OCR line split (estimated box) or, if it can't be split, flagged; two pages with a repeated header, a continuation page without one, no continuation after the totals; the real OCR boxes of samples 03 and 04 (`tests/ocr_samples.py`); same output twice; every value's text and box really on its page and inside its row box |
| The validation tool (M2) | `tests/test_evaluate_invoices.py`: a perfect key scores 100%; a missing value is never correct; a wrong confident value is a silent error with the right cause; flagged values counted apart; spurious values; a missed and an extra row paired correctly; amounts written as text in a key; boxes from a key; broken evidence detected; a skipped document counts everything missing; unverified / TODO / misspelt keys refused; a full run without OCR; templates never usable as they are. G1: `init` writes `kind: TODO` for PDFs and images; `digital or scan`, `Photo `, `scanned`, empty and missing kinds refused; the 6 committed dry-run keys still valid. G2: a real computed due date (from `Payment Terms: 30 Days`) with a `null` key is `computed`, not spurious, and outside the accuracy; a read value is still spurious; with a printed value in the key, a computed value is scored normally; the report shows the count |
| Scanned tables, real OCR (M2) | `tests/test_extract_invoice_ocr.py` draws invoices (`tests/scan_invoices.py`: left-aligned headers, right-aligned numbers, ruled) and runs real PaddleOCR + Layers 2 and 3: straight, +2°, -4°, a phone photo (perspective, tilt, shading, blur, JPEG), a 2-page scanned PDF, and a wrapped description with an empty HSN. Each must give the answer key: 3 items, CGST / SGST 2,520.00, total 33,040.00 |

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
| Realistic-test regressions | PO + invoice in one file flagged; same title on every page is fine; `CASH / CREDIT BILL` is an invoice; `Bill To` / `Bill of Materials` are not titles; PO supplier under `To,` / `M/s`, never the letterhead; Tally invoice (table total, `Buyer (Bill to)`, `GSTIN/UIN`, item table vs header grid); `PROFILE` / `EMPLOYMENT` headings; unreadable-scan message; quotation not routed |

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

## 10. Commands you will use

Open PowerShell, then:

```powershell
cd D:\DocMindAI
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass   # only this window
.\.venv\Scripts\Activate.ps1
```

| Goal | Command |
|---|---|
| **Open the web UI** | `python -m app.web --open` |
| Check the environment | `python app/utils/check_environment.py` |
| Parse every file in a folder | `python -m app.parser sample_documents` |
| Parse one file and show the text | `python -m app.parser path\to\file.pdf --print-text` |
| Only the first 5 pages, no tables | `python -m app.parser big.pdf --max-pages 5 --no-tables` |
| Never use OCR | `python -m app.parser file.pdf --no-ocr` |
| **Parse + gate** every file in a folder | `python -m app.gating sample_documents` |
| Parse + gate one file, show the evidence | `python -m app.gating path\to\file.pdf --evidence` |
| Gate an existing Layer 1 result (no re-parsing) | `python -m app.gating output\sample.parsed.json` |
| **Parse + gate + extract** every file in a folder | `python -m app.extractor sample_documents` |
| Same, showing every field, line item and check | `python -m app.extractor path\to\invoice.pdf --fields` |
| Extract from an existing Layer 1 result | `python -m app.extractor output\sample.parsed.json` |
| Extract although Layer 2 sent it to review | `python -m app.extractor file.pdf --force` |
| Run all tests (211) | `python -m pytest` |
| Answer-key templates for real invoices | `python tests/evaluate_invoices.py init sample_documents/real_invoices` |
| **Validate extraction against verified keys** | `python tests/evaluate_invoices.py run sample_documents/real_invoices` |
| Run only the scanned-table tests (fast) | `python -m pytest tests/test_ocr_tables.py` |
| Make the 17 fictional test documents | `python tests/make_realistic_samples.py` |
| Score Layer 1 + 2 against an answer key | `python tests/evaluate_samples.py [folder]` |
| Run only Layer 2 tests | `python -m pytest tests/test_gating.py` |
| Make the fake scanned invoice again | `python tests/make_sample_scan.py` |
| Re-download models (if `models/` is deleted) | `python app/utils/download_models.py` |

Results are saved in `output/<file name>.parsed.json` (Layer 1),
`output/<file name>.gating.json` (Layer 2) and
`output/<file name>.extraction.json` (Layer 3). `python -m app.gating`
exits with code 1 if any document was rejected; `python -m app.extractor`
if any extraction failed or needs review.

To tune Layer 2, change numbers in `app/gating/config.py` (thresholds,
points) or patterns in `app/gating/rules.py`. When you change a rule,
also change `RULES_VERSION` in `config.py`, so saved results show which
rules produced them.

---

## 11. Known limitations (to improve later)

### Layer 1 (parsing)

| Limitation | Example |
|---|---|
| OCR can misread characters | `TAX INVOICE` -> `TAXINVOICE`; worse on blurry scans |
| Tables without drawn lines are not detected | Columns aligned with spaces only |
| Tables on scanned pages are not detected | Text is read in rows, but not as a table structure. Since M2, Layer 3 rebuilds **invoice item tables** from the OCR boxes itself (section 8.9) |
| Multi-column layouts | Read top-to-bottom, which may mix columns |
| Strongly rotated scans are not straightened | The rotation-fix model is off to save RAM. A page scanned sideways (90°) gives garbage text (seen in the realistic test) |
| Tilted scans can mix table rows | On a skewed bill, an amount was read on the line before its item. Layer 3 straightens item tables itself (section 8.9); the page text is unchanged |
| Threshold edge cases | A page with 19 characters goes to OCR, 21 does not |
| Scanner-made text layers are trusted | Some scanners add their own (often poor) hidden OCR text; we use it as native and don't re-OCR |
| Mixed pages use one source | A page with typed text AND a scanned image uses one or the other, not both merged |

### Layer 2 (gating)

| Limitation | Example / effect |
|---|---|
| Rules were tested on self-made documents only | 15/17 on realistic fictional documents (section 6.9), but those were written by the same author as the rules. Real files will use wording not seen yet. Expect to tune `rules.py` after testing them |
| English only | Hindi or other-language documents will come out `unknown` |
| Only 5 types | A quotation, delivery challan, receipt or bank statement will be `unknown` or, if it shares wording, mis-scored (a quotation looks like an invoice). Unknown goes to manual review, never to an extractor |
| Fixed points, not learned | Weights were set by judgement, not measured. Real documents are needed to check them |
| Presence checks, not values | `invoice_number` found means "a label followed by something with a digit" was seen, not that the value is valid. Layer 3 must still read and check the values |
| Candidate name is a guess | The first top line that looks like a name. A resume starting with a company letterhead may pick the wrong line (the result says "heuristic") |
| Phone pattern is loose | Any 10 to 13 digit number counts as contact info in a resume |
| Only first 5 pages classified | A document whose type only shows up after page 5 may be `unknown` (validation still reads all pages) |
| Multi-document PDFs | Detected only when pages carry **different titles**; then sent to review, not split. Two invoices in one PDF, or a second document with no title, are not detected |
| A party found without a label may be either party | An invoice with no `Bill To` / `Supplier` label falls back to the first company name, which may be the seller's letterhead (the note says so) |
| `between ... and ...` evidence is cut at 160 characters | Long party definitions are shortened in the evidence text |

These limits are why anything uncertain goes to **manual review**, not to
an extractor: unknown or ambiguous type, low classification confidence,
very low OCR confidence, and several missing required fields.

### Layer 3 (extraction)

| Limitation | Effect |
|---|---|
| Tested on self-made documents only | 6 generated invoices, generated scans and 83 tests, written by the same author as the rules. This says nothing about accuracy on real invoices yet |
| Line items on digital PDFs need ruled tables | A digital invoice whose table has no drawn lines gives no items (scans don't need lines, see below) |
| Scanned tables need a recognisable header row | No header words (`Description`, `Qty`, `Rate`, `Amount` ...) on the page: no items (`not_found`). English header words only; new wording goes in `OCR_ROLES` in `core/ocr_tables.py` |
| Scanned tables: tilt up to about 8° | More tilt, or a page turned 90° / upside down, is marked `uncertain` or not read. Layer 1's rotation fix is off (RAM), so sideways scans are rejected by Layer 2 anyway |
| Scanned tables: one straight tilt per table | Strong curl or a page photographed at a steep angle (perspective) can still mix rows; the row grouping re-fits the slope as it goes, which handles mild perspective only |
| Cells OCR did not read stay empty | A faint `1` that OCR missed gives an empty, `missing` quantity and an `uncertain` row (sample 03). Empty cells are not OCR'd again |
| Merged OCR lines | Split only when every part that lands in a number column reads as a number; the split boxes are estimates (`estimated`) |
| Wrapped text exactly between two rows | Joined to the row above, with a note |
| Several item tables on one scanned page | Only the first header on each page is used |
| Box precision on scans | Cells have line boxes (or estimated boxes when split), not word boxes. Layer 1 keeps only axis-aligned boxes, so on a tilted page a box is a little larger than the text |
| Only invoices | POs, contracts, resumes, technical documents are `skipped` ("no extractor yet") |
| Supplier without a label is a guess | From the `for <Company>` signature, `payable to ...`, or the top of page 1. The top-of-page guess alone stays `uncertain` (review) |
| Numeric dates assume day-month-year | `02/12/2026` = 2 December (a note says so). US invoices with numeric dates need `date_order="MDY"` in `config.py` |
| English labels only | Labels are listed in `app/extractor/invoice/fields.py`; new wording needs a new entry there |
| Boxes on scans are line boxes | On OCR pages a value's box is its whole text line, not the exact word |
| Not shown in the web UI yet | Use the command line or the JSON files for now |

### Web UI

| Limitation | Effect |
|---|---|
| No login | Anyone using this Windows account can open it. Fine on a personal laptop; don't run it with `--host 0.0.0.0` on a shared network |
| One document at a time | A 20-page scan blocks the queue for about a minute; the status bar shows what is running |
| No manual-review actions yet | You can see why a document needs review, but can't yet correct the type or mark it approved |
| Evidence spanning several text boxes isn't highlighted | The page opens, and a note says the location covers several boxes |
| Stored files stay until deleted | `output\web` keeps every upload; delete in the UI, or remove the folder |

---

## 12. Full project layout now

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
│   ├── web\                   WEB UI (python -m app.web)
│   │   ├── __main__.py, server.py
│   │   └── static\            index.html, styles.css, app.js
│   ├── extractor\             LAYER 3 (invoices built; python -m app.extractor)
│   │   ├── __init__.py, __main__.py, extract.py, schemas.py, config.py
│   │   ├── core\              normalize.py, page_index.py, layout.py, candidates.py, tables.py, ocr_tables.py
│   │   └── invoice\           fields.py (labels), extractor.py, checks.py
│   └── utils\
│       ├── ocr_config.py, download_models.py, check_environment.py
├── tests\
│   ├── conftest.py            Generates fake test documents
│   ├── test_parser.py         27 Layer 1 tests
│   ├── test_gating.py         47 Layer 2 tests
│   ├── test_web.py            18 web UI tests
│   ├── test_extract_core.py   27 Layer 3 core tests
│   ├── test_extract_invoice.py 19 invoice extraction tests
│   ├── test_extract_golden.py  5 snapshot tests: digital output unchanged (golden\*.json)
│   ├── test_ocr_tables.py      26 scanned-table tests (hand-placed OCR boxes)
│   ├── test_extract_invoice_ocr.py 6 scanned-table tests with real OCR
│   ├── evaluate_invoices.py   M2 validation against verified answer keys
│   ├── test_evaluate_invoices.py 36 tests of the validation tool
│   ├── validation_keys\       Answer keys of the fictional invoices (dry run)
│   ├── scan_invoices.py       Draws fictional scanned / photographed invoices
│   ├── ocr_samples.py         Real OCR boxes of the fictional samples 03 and 04
│   ├── golden\                Saved M1 results of the digital test invoices
│   ├── make_sample_scan.py    Makes the fake scanned invoice
│   ├── make_realistic_samples.py  Makes the 17 fictional test documents
│   └── evaluate_samples.py    Scores Layer 1 + 2 against an answer key
├── sample_documents\          sample.pdf, ocr_test.png, sample_scanned_invoice.pdf; real_invoices\ (git-ignored)
├── output\                    *.parsed.json, *.gating.json, *.extraction.json; web\ = UI uploads
├── models\paddlex\            OCR models (~31 MB incl. font)
├── requirements.txt           Exact versions (runtime)
├── requirements-dev.txt       + pytest
├── pytest.ini                 Test settings
├── .gitignore                 Keeps venv, models, outputs, real documents out of git
├── README.md                  Short reference
└── WALKTHROUGH.md             This file
```

---

## 13. What's next

1. **Try your real documents.** Drop a few non-confidential invoices, POs,
   contracts, resumes or scans into the web UI (`python -m app.web --open`),
   or run `python -m app.gating sample_documents --evidence`. This is the most
   valuable next step: it shows which rules and limits in section 11
   actually matter for you, and gives real examples to tune against.
2. **Try Layer 3 on real invoices:** `python -m app.extractor <folder> --fields`.
   Compare a few results with the paper. Wrong or missing values show
   which labels to add to `app/extractor/invoice/fields.py`.
3. **Layer 3, next milestones:** (M2, line items on scanned / photographed
   invoices, is done: section 8.9.) M3 purchase orders; M4 show extracted fields in the web UI;
   M5 corrections by a reviewer, saved in a small local SQLite file;
   M6 contracts, resumes, technical documents.
