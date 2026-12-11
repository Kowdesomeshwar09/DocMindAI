"""Generate fictional scanned / photographed invoices for the M2 OCR tests.

Everything is drawn with Pillow: a ruled item table with left-aligned
headers and right-aligned numbers (as most billing software prints), then
optionally tilted (a skewed scan) or turned into a "phone photo"
(perspective, tilt, uneven light, blur, JPEG). No real document is used.
"""

from __future__ import annotations

import io

import numpy as np
import pymupdf
from PIL import Image, ImageDraw, ImageFilter

from tests.conftest import _font

ITEMS = [("1", ["Steel Rack 4 Shelf"], "9403", "5", "2,400.00", "12,000.00"),
         ("2", ["Plastic Bin Large"], "3923", "20", "150.00", "3,000.00"),
         ("3", ["Office Chair Mesh Back"], "9401", "4", "3,250.00", "13,000.00")]
SUMMARY = [("CGST @ 9%", "2,520.00"), ("SGST @ 9%", "2,520.00"), ("Total", "Rs. 33,040.00")]
TOP = ["TAX INVOICE", "Shree Test Traders Pvt Ltd", "Plot 7, Industrial Area, Nashik 422010",
       "Invoice No: STT/26-27/0142", "Invoice Date: 05-12-2026", "Bill To: Greenleaf Clinics Ltd"]
# answer key for ITEMS
KEY = [{"description": "Steel Rack 4 Shelf", "hsn_sac": "9403", "quantity": 5.0, "unit_price": 2400.0, "amount": 12000.0},
       {"description": "Plastic Bin Large", "hsn_sac": "3923", "quantity": 20.0, "unit_price": 150.0, "amount": 3000.0},
       {"description": "Office Chair Mesh Back", "hsn_sac": "9401", "quantity": 4.0, "unit_price": 3250.0,
        "amount": 13000.0}]


def invoice_image(items=ITEMS, summary=SUMMARY, top=TOP, size=(1240, 1754)) -> Image.Image:
    """An A4 page at 150 dpi. An item's description is a list of lines
    (wrapped); an empty string leaves the cell blank."""
    img = Image.new("RGB", size, "white")
    d = ImageDraw.Draw(img)
    f, fb = _font(26), _font(30)
    y = 70
    for k, line in enumerate(top):
        d.text((80, y), line, fill="black", font=fb if k == 0 else f)
        y += 52
    xs = [60, 130, 620, 740, 860, 1010, 1180]            # column edges
    rows = [["Sl", ["Description"], "HSN", "Qty", "Rate", "Amount"]] + [list(r) for r in items] + \
        [["", [label], "", "", "", amount] for label, amount in summary]
    y0 = yy = y + 40
    edges = [yy]
    for r_i, row in enumerate(rows):
        lines = row[1]
        for c, val in enumerate(row):
            for k, v in enumerate(val if isinstance(val, list) else [val]):
                if not v:
                    continue
                right = c >= 3 and r_i > 0                  # numbers right-aligned, headers left-aligned
                x = xs[c + 1] - 14 - d.textlength(v, font=f) if right else xs[c] + 12
                d.text((x, yy + 14 + 34 * k), v, fill="black", font=f)
        yy += 56 + (len(lines) - 1) * 34
        edges.append(yy)
    for ly in edges:
        d.line((xs[0], ly, xs[-1], ly), fill="black", width=2)
    for x in xs:
        d.line((x, y0, x, yy), fill="black", width=2)
    d.text((80, yy + 60), "Thank you for your business. Goods once sold will not be taken back.", fill="black", font=f)
    d.text((760, yy + 140), "for Shree Test Traders Pvt Ltd", fill="black", font=f)
    return img


def tilted(img: Image.Image, degrees: float) -> Image.Image:
    return img.rotate(degrees, expand=True, fillcolor="white", resample=Image.BICUBIC)


def _perspective(src, dst):
    a, b = [], []
    for (x, y), (u, v) in zip(dst, src):
        a += [[x, y, 1, 0, 0, 0, -u * x, -u * y], [0, 0, 0, x, y, 1, -v * x, -v * y]]
        b += [u, v]
    return np.linalg.solve(np.array(a, float), np.array(b, float)).tolist()


def phone_photo(img: Image.Image, degrees: float = 3.0) -> Image.Image:
    """Paper on a table: keystone perspective, tilt, darker on one side, slight blur."""
    w, h = img.size
    bg = (95, 90, 85)
    canvas = Image.new("RGB", (w + 160, h + 160), bg)
    canvas.paste(img, (80, 80))
    cw, ch = canvas.size
    dst = [(40, 30), (cw - 10, 0), (cw - 60, ch), (0, ch - 40)]
    out = canvas.transform((cw, ch), Image.PERSPECTIVE, _perspective([(0, 0), (cw, 0), (cw, ch), (0, ch)], dst),
                           Image.BICUBIC, fillcolor=bg)
    out = out.rotate(degrees, fillcolor=bg, resample=Image.BICUBIC)
    arr = np.asarray(out).astype(float)
    shade = np.linspace(1.0, 0.72, arr.shape[1])[None, :, None] * np.linspace(1.0, 0.85, arr.shape[0])[:, None, None]
    return Image.fromarray(np.clip(arr * shade, 0, 255).astype("uint8")).filter(ImageFilter.GaussianBlur(1.0))


def scanned_pdf(path, images: list[Image.Image]) -> None:
    """A PDF whose pages are only images (no text layer), like scanner output."""
    doc = pymupdf.open()
    for img in images:
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        doc.new_page(width=595, height=842).insert_image(pymupdf.Rect(0, 0, 595, 842), stream=buf.getvalue())
    doc.save(path)
