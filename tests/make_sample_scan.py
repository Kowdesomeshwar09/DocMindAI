"""Generate sample_documents/sample_scanned_invoice.pdf: a full A4 invoice
rendered to an image, slightly rotated and noised, with NO text layer, so
it exercises the OCR path like a real scanner output. Synthetic data only.

    python tests/make_sample_scan.py
"""

from __future__ import annotations

import io
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image

OUT = Path(__file__).resolve().parents[1] / "sample_documents" / "sample_scanned_invoice.pdf"

LINES = [
    ("TAX INVOICE", 20),
    ("Sunrise Office Supplies Pvt Ltd", 12),
    ("GSTIN: 29ABCDE1234F1Z5", 11),
    ("Invoice No: SOS/2026/0457          Invoice Date: 28-11-2026", 11),
    ("PO Number: PO-88213                Due Date: 28-12-2026", 11),
    ("Bill To: Example Traders Pvt Ltd, Bengaluru 560001", 11),
]
ITEMS = [["#", "Description", "Qty", "Rate", "Amount"],
         ["1", "A4 Copier Paper (500 sheets)", "10", "320.00", "3,200.00"],
         ["2", "Ball Pens Blue (box of 50)", "4", "250.00", "1,000.00"],
         ["3", "Stapler Heavy Duty", "2", "650.00", "1,300.00"]]
TOTALS = ["Subtotal: 5,500.00", "CGST 9%: 495.00", "SGST 9%: 495.00", "Grand Total: INR 6,490.00"]


def main() -> None:
    src = pymupdf.open()
    page = src.new_page()  # 595 x 842 pt
    y = 70
    for text, size in LINES:
        page.insert_text((60, y), text, fontsize=size, fontname="helv")
        y += size + 14
    y += 10
    cols = [60, 90, 330, 380, 450, 535]
    for r, row in enumerate(ITEMS):
        page.draw_line((60, y), (535, y))
        for c, val in enumerate(row):
            page.insert_text((cols[c] + 4, y + 16), val, fontsize=10, fontname="helv")
        y += 24
    page.draw_line((60, y), (535, y))
    for x in cols:
        page.draw_line((x, y - 24 * len(ITEMS)), (x, y))
    y += 30
    for t in TOTALS:
        page.insert_text((360, y), t, fontsize=11, fontname="helv")
        y += 20
    page.insert_text((60, 780), "Payment terms: 30 days. Thank you for your business.", fontsize=10)

    pix = page.get_pixmap(dpi=150, colorspace=pymupdf.csGRAY)
    img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
    img = img.rotate(0.8, resample=Image.BICUBIC, expand=False, fillcolor=255)
    arr = np.asarray(img).astype(np.int16)
    rng = np.random.default_rng(7)
    arr = np.clip(arr + rng.normal(0, 12, arr.shape), 0, 255).astype(np.uint8)
    buf = io.BytesIO()
    Image.fromarray(arr).save(buf, format="JPEG", quality=70)

    out = pymupdf.open()
    out.new_page(width=595, height=842).insert_image(pymupdf.Rect(0, 0, 595, 842), stream=buf.getvalue())
    OUT.parent.mkdir(parents=True, exist_ok=True)
    out.save(OUT)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
