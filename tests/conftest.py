"""Fixtures that generate small test documents on the fly (nothing real or
confidential is ever needed to run the tests)."""

from __future__ import annotations

import io
import re
import sys
from pathlib import Path

import pymupdf
import pytest
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def norm(text: str) -> str:
    return re.sub(r"[^A-Z0-9]", "", text.upper())


def _font(size: int):
    for f in ("C:/Windows/Fonts/arial.ttf", "C:/Windows/Fonts/arialbd.ttf"):
        if Path(f).is_file():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default(size=size)


def text_image(lines: list[str], size=(1400, 500), font_size=48, bg="white", mode="RGB") -> Image.Image:
    img = Image.new(mode, size, bg)
    draw = ImageDraw.Draw(img)
    font = _font(font_size)
    for i, line in enumerate(lines):
        draw.text((60, 50 + i * int(font_size * 1.8)), line, fill="black", font=font)
    return img


SCAN_LINES = ["INVOICE NO: INV-1001", "DATE: 15-11-2026", "TOTAL: 2500.00"]


@pytest.fixture
def native_pdf(tmp_path) -> Path:
    path = tmp_path / "native.pdf"
    doc = pymupdf.open()
    for text in ("Purchase Order PO-7781\nVendor: Acme Supplies\nAmount: 4,200.00",
                 "Page two\nDelivery within 14 days."):
        doc.new_page().insert_text((72, 90), text, fontsize=12)
    doc.save(path)
    return path


@pytest.fixture
def table_pdf(tmp_path) -> Path:
    """One page with a 3x3 ruled table (lines drawn, as in a typical invoice)."""
    path = tmp_path / "table.pdf"
    doc = pymupdf.open()
    page = doc.new_page()
    page.insert_text((72, 60), "Invoice line items for table test", fontsize=12)
    cells = [["Item", "Qty", "Price"], ["Widget", "2", "100.00"], ["Gadget", "5", "40.00"]]
    x0, y0, cw, rh = 72, 100, 150, 30
    for r in range(4):
        page.draw_line((x0, y0 + r * rh), (x0 + 3 * cw, y0 + r * rh))
    for c in range(4):
        page.draw_line((x0 + c * cw, y0), (x0 + c * cw, y0 + 3 * rh))
    for r, row in enumerate(cells):
        for c, val in enumerate(row):
            page.insert_text((x0 + c * cw + 8, y0 + r * rh + 20), val, fontsize=11)
    doc.save(path)
    return path


def _png_bytes(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return buf.getvalue()


@pytest.fixture
def scanned_pdf(tmp_path) -> Path:
    """A page that is only an image (no text layer), like a scanner output."""
    path = tmp_path / "scanned.pdf"
    doc = pymupdf.open()
    page = doc.new_page()  # A4-ish 595x842 pt
    page.insert_image(pymupdf.Rect(0, 0, 595, 212), stream=_png_bytes(text_image(SCAN_LINES)))
    doc.save(path)
    return path


@pytest.fixture
def mixed_pdf(tmp_path) -> Path:
    path = tmp_path / "mixed.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 90), "Agreement between Party A and Party B\nEffective date 01-01-2027", fontsize=12)
    doc.new_page().insert_image(pymupdf.Rect(0, 0, 595, 212), stream=_png_bytes(text_image(SCAN_LINES)))
    doc.save(path)
    return path


@pytest.fixture
def blank_pdf(tmp_path) -> Path:
    path = tmp_path / "blank.pdf"
    doc = pymupdf.open()
    doc.new_page()
    doc.save(path)
    return path


@pytest.fixture
def encrypted_pdf(tmp_path) -> Path:
    path = tmp_path / "locked.pdf"
    doc = pymupdf.open()
    doc.new_page().insert_text((72, 90), "secret", fontsize=12)
    doc.save(path, encryption=pymupdf.PDF_ENCRYPT_AES_256, user_pw="userpw", owner_pw="ownerpw")
    return path


@pytest.fixture
def png_image(tmp_path) -> Path:
    path = tmp_path / "scan.png"
    text_image(SCAN_LINES).save(path)
    return path


@pytest.fixture
def jpeg_image(tmp_path) -> Path:
    path = tmp_path / "photo.jpg"
    text_image(SCAN_LINES).save(path, quality=85)
    return path


@pytest.fixture
def transparent_png(tmp_path) -> Path:
    """Black text on a fully transparent background."""
    path = tmp_path / "transparent.png"
    text_image(SCAN_LINES, bg=(0, 0, 0, 0), mode="RGBA").save(path)
    return path


@pytest.fixture
def multipage_tiff(tmp_path) -> Path:
    path = tmp_path / "pages.tiff"
    a = text_image(["FIRST PAGE ALPHA"], size=(900, 200))
    b = text_image(["SECOND PAGE BRAVO"], size=(900, 200))
    a.save(path, save_all=True, append_images=[b])
    return path
