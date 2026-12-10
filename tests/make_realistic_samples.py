"""Generate a varied set of realistic, FICTIONAL business documents for
testing Layers 1 and 2 beyond the unit-test fixtures.

    python tests/make_realistic_samples.py        # -> sample_documents/generated/

All companies, people, numbers and addresses are invented. The wording
deliberately varies from what the gating rules were written against
(e.g. "Bill No.", "Dated", "Buyer (Bill to)", "P.O. No.", two-column
layouts, damaged scans) so the evaluation is not a self-fulfilling test.

Also writes expected.json, the answer key used by tests/evaluate_samples.py.
"""

from __future__ import annotations

import io
import json
from pathlib import Path

import numpy as np
import pymupdf
from PIL import Image, ImageFilter

OUT = Path(__file__).resolve().parents[1] / "sample_documents" / "generated"
A4 = (595, 842)
RNG = np.random.default_rng(2026)


# ------------------------------------------------------------------ drawing
class Page:
    def __init__(self, doc: pymupdf.Document, size=A4):
        self.p = doc.new_page(width=size[0], height=size[1])

    def text(self, x, y, s, size=10, bold=False, color=(0, 0, 0)):
        self.p.insert_text((x, y), s, fontsize=size, fontname="hebo" if bold else "helv", color=color)

    def lines(self, x, y, rows, size=10, gap=None, bold_first=False):
        gap = gap or size + 4
        for i, r in enumerate(rows):
            self.text(x, y + i * gap, r, size, bold=bold_first and i == 0)
        return y + len(rows) * gap

    def box(self, x0, y0, x1, y1, s, size=10, align=0):
        self.p.insert_textbox(pymupdf.Rect(x0, y0, x1, y1), s, fontsize=size, fontname="helv", align=align)

    def hline(self, x0, x1, y, w=0.8):
        self.p.draw_line((x0, y), (x1, y), width=w)

    def rect(self, x0, y0, x1, y1, fill=None, w=0.8):
        self.p.draw_rect(pymupdf.Rect(x0, y0, x1, y1), color=(0, 0, 0) if fill is None else None,
                         fill=fill, width=w)

    def table(self, x, y, widths, rows, row_h=18, size=8.5, header_bold=True):
        total = sum(widths)
        for r, row in enumerate(rows):
            yy = y + r * row_h
            self.hline(x, x + total, yy)
            cx = x
            for c, val in enumerate(row):
                self.text(cx + 3, yy + row_h - 5.5, str(val), size, bold=header_bold and r == 0)
                cx += widths[c]
        bottom = y + len(rows) * row_h
        self.hline(x, x + total, bottom)
        cx = x
        for w in [0] + list(widths):
            cx += w
            self.p.draw_line((cx, y), (cx, bottom), width=0.8)
        return bottom


# ------------------------------------------------------------- degradation
def rasterize(page: pymupdf.Page, dpi: int) -> Image.Image:
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY)
    return Image.frombytes("L", (pix.width, pix.height), pix.samples)


def degrade(img: Image.Image, rotate=0.0, noise=0.0, blur=0.0, contrast=1.0, gradient=False) -> Image.Image:
    if rotate:
        img = img.rotate(rotate, resample=Image.BICUBIC, expand=False, fillcolor=255)
    if blur:
        img = img.filter(ImageFilter.GaussianBlur(blur))
    arr = np.asarray(img).astype(np.float32)
    if contrast != 1.0:
        arr = 128 + (arr - 128) * contrast
    if gradient:  # uneven lighting, darker towards the right
        arr = arr * np.linspace(1.02, 0.72, arr.shape[1])[None, :]
    if noise:
        arr = arr + RNG.normal(0, noise, arr.shape)
    return Image.fromarray(np.clip(arr, 0, 255).astype(np.uint8))


def jpeg_bytes(img: Image.Image, quality=70) -> bytes:
    buf = io.BytesIO()
    img.convert("L").save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def scan_pdf(src: pymupdf.Document, path: Path, dpi=150, quality=65, rotate90=False, **degrade_kw) -> None:
    """Turn each page of a native PDF into an image-only 'scanned' PDF."""
    out = pymupdf.open()
    for page in src:
        img = degrade(rasterize(page, dpi), **degrade_kw)
        if rotate90:
            img = img.rotate(90, expand=True)
        w, h = (A4[1], A4[0]) if rotate90 else A4
        out.new_page(width=w, height=h).insert_image(pymupdf.Rect(0, 0, w, h), stream=jpeg_bytes(img, quality))
    out.save(path)


def phone_photo(src_page: pymupdf.Page, path: Path) -> None:
    """Document photographed on a desk: tilted, uneven light, background around it."""
    doc_img = degrade(rasterize(src_page, 110), blur=0.6, gradient=True, noise=6).convert("RGB")
    doc_img = doc_img.rotate(3.5, resample=Image.BICUBIC, expand=True, fillcolor=(92, 74, 58))
    pad = 70
    canvas = Image.new("RGB", (doc_img.width + 2 * pad, doc_img.height + 2 * pad), (92, 74, 58))
    canvas.paste(doc_img, (pad, pad))
    canvas.save(path, quality=78)


# --------------------------------------------------------------- documents
def gst_tax_invoice() -> pymupdf.Document:
    """Tally-style Indian GST invoice: 'Invoice No.' and 'Dated' as separate
    boxes, buyer/consignee blocks, HSN table, amount in words."""
    doc = pymupdf.open()
    pg = Page(doc)
    pg.text(250, 50, "Tax Invoice", 14, bold=True)
    pg.text(470, 50, "(ORIGINAL FOR RECIPIENT)", 6.5)
    pg.rect(36, 60, 559, 300)
    pg.lines(42, 76, ["Shree Ganesh Electricals", "Plot 14, MIDC Bhosari, Pune 411026",
                      "GSTIN/UIN: 27ABJPG4821K1Z3", "State Name : Maharashtra, Code : 27"], 9, bold_first=True)
    pg.p.draw_line((300, 60), (300, 300))
    pg.hline(300, 559, 100); pg.hline(300, 559, 140)
    pg.p.draw_line((430, 60), (430, 140))
    pg.lines(304, 72, ["Invoice No.", "SGE/2026-27/0412"], 8.5)
    pg.lines(434, 72, ["Dated", "27-Nov-2026"], 8.5)
    pg.lines(304, 112, ["Delivery Note", "DN-0398"], 8.5)
    pg.lines(434, 112, ["Mode/Terms of Payment", "30 Days"], 8.5)
    pg.hline(36, 300, 140)
    pg.lines(42, 154, ["Consignee (Ship to)", "Orchid Valley Hospital Pvt Ltd", "Survey No. 88, Baner Road, Pune 411045",
                       "GSTIN/UIN: 27AACCO5521M1Z8"], 8.5, bold_first=True)
    pg.hline(36, 300, 220)
    pg.lines(42, 234, ["Buyer (Bill to)", "Orchid Valley Hospital Pvt Ltd", "Accounts Department, Baner Road, Pune",
                       "GSTIN/UIN: 27AACCO5521M1Z8"], 8.5, bold_first=True)
    pg.lines(304, 154, ["Buyer's Order No.", "OVH/PO/2026/1187"], 8.5)
    pg.lines(434, 154, ["Dated", "18-Nov-2026"], 8.5)
    bottom = pg.table(36, 310, [24, 200, 56, 52, 70, 40, 81], [
        ["Sl", "Description of Goods", "HSN/SAC", "Quantity", "Rate", "per", "Amount"],
        ["1", "LED Panel Light 36W", "9405", "40 Nos", "1,150.00", "Nos", "46,000.00"],
        ["2", "MCB 32A Double Pole", "8536", "10 Nos", "540.00", "Nos", "5,400.00"],
        ["", "Output CGST @ 9%", "", "", "", "", "4,626.00"],
        ["", "Output SGST @ 9%", "", "", "", "", "4,626.00"],
        ["", "Total", "", "50 Nos", "", "", "Rs. 60,652.00"],
    ])
    pg.text(42, bottom + 18, "Amount Chargeable (in words)", 8)
    pg.text(42, bottom + 32, "INR Sixty Thousand Six Hundred Fifty Two Only", 9, bold=True)
    pg.lines(42, bottom + 60, ["Company's Bank Details", "Bank Name : Deccan Co-operative Bank",
                               "A/c No. : 004512000187", "Branch & IFS Code : Bhosari & DCCB0000045"], 8)
    pg.text(380, bottom + 110, "for Shree Ganesh Electricals", 8.5, bold=True)
    pg.text(420, bottom + 150, "Authorised Signatory", 8)
    pg.text(200, 815, "This is a Computer Generated Invoice", 7)
    return doc


def us_invoice() -> pymupdf.Document:
    doc = pymupdf.open()
    pg = Page(doc)
    pg.text(36, 60, "Bluefin Creative Studio LLC", 15, bold=True)
    pg.lines(36, 78, ["2210 Harbor Lane, Suite 4", "Portland, OR 97209", "billing@bluefin-studio.example"], 9)
    pg.text(430, 60, "INVOICE", 22, bold=True)
    pg.lines(400, 90, ["Invoice #:  2026-0412", "Date:  Nov 30, 2026", "Due:  Dec 30, 2026"], 9.5)
    pg.text(36, 150, "BILL TO", 9, bold=True)
    pg.lines(36, 164, ["Marlow & Finch Outdoor Co.", "Attn: Accounts Payable", "88 Pine St, Bend, OR 97701"], 9.5)
    bottom = pg.table(36, 230, [290, 60, 85, 88], [
        ["Description", "Hours", "Rate", "Line Total"],
        ["Brand identity refresh - concept round", "12", "$85.00", "$1,020.00"],
        ["Product photography retouching", "3", "$65.00", "$195.00"],
    ], row_h=20, size=9)
    pg.lines(380, bottom + 22, ["Subtotal:   $1,215.00", "Sales Tax (0%):   $0.00", "Late fee (prior inv.):   $69.50"], 9.5)
    pg.text(380, bottom + 80, "Balance Due:  $1,284.50", 11, bold=True)
    pg.box(36, bottom + 120, 559, bottom + 170,
           "Thank you for your business! Please make checks payable to Bluefin Creative Studio LLC "
           "or pay online. Net 30.", 8.5)
    return doc


def handwritten_style_bill() -> pymupdf.Document:
    """Small shop bill: 'Bill No.', 'Customer:' - wording the invoice rules don't list."""
    doc = pymupdf.open()
    pg = Page(doc)
    pg.text(200, 60, "SAI KRUPA MEDICAL & GENERAL STORES", 12, bold=True)
    pg.text(220, 76, "Shop 3, Station Road, Nashik 422001  Ph: 0253-2451188", 8)
    pg.text(260, 100, "CASH / CREDIT BILL", 11, bold=True)
    pg.lines(40, 130, ["Bill No. : 7781", "Customer : Mr. Anil Deshpande"], 10)
    pg.lines(380, 130, ["Date : 02/12/2026", "Dr. : Dr. S. Kulkarni"], 10)
    bottom = pg.table(40, 165, [30, 230, 60, 60, 70, 65], [
        ["No", "Particulars", "Batch", "Qty", "MRP", "Amount"],
        ["1", "Paracetamol 650mg Tab (15)", "PC2291", "2", "32.50", "65.00"],
        ["2", "Cough Syrup 100ml", "CS0811", "1", "118.00", "118.00"],
        ["3", "Vitamin C Chewable (30)", "VC1104", "1", "210.00", "210.00"],
    ], row_h=20, size=9)
    pg.lines(380, bottom + 24, ["Gross Amt : 393.00", "Discount : 19.65", "Net Amount : 373.35"], 10)
    pg.text(40, bottom + 90, "Goods once sold will not be taken back.  Get well soon!", 8)
    return doc


def purchase_order() -> pymupdf.Document:
    """PO where the vendor appears under 'To,' (comma, no colon) as in Indian letters."""
    doc = pymupdf.open()
    pg = Page(doc)
    pg.text(36, 50, "ORCHID VALLEY HOSPITAL PVT LTD", 14, bold=True)
    pg.text(36, 66, "Survey No. 88, Baner Road, Pune 411045  |  GSTIN: 27AACCO5521M1Z8", 8)
    pg.hline(36, 559, 76, 1.2)
    pg.text(230, 98, "PURCHASE ORDER", 14, bold=True)
    pg.lines(380, 122, ["P.O. No. : OVH/PO/2026/1187", "P.O. Date : 18.11.2026", "Indent Ref : STORES-IND-552"], 9.5)
    pg.lines(36, 122, ["To,", "M/s Shree Ganesh Electricals", "Plot 14, MIDC Bhosari", "Pune 411026"], 9.5)
    pg.box(36, 190, 559, 225, "Dear Sir, With reference to your quotation no. SGE/Q/2026/233 dated 12.11.2026, "
           "we are pleased to place an order for the following items subject to the terms and conditions below.", 9)
    bottom = pg.table(36, 235, [28, 230, 55, 50, 70, 90], [
        ["Sr.", "Item Description", "HSN", "Qty", "Unit Rate", "Value (Rs.)"],
        ["1", "LED Panel Light 36W, 6500K", "9405", "40", "1,150.00", "46,000.00"],
        ["2", "MCB 32A Double Pole", "8536", "10", "540.00", "5,400.00"],
        ["", "GST @ 18% extra as applicable", "", "", "", ""],
        ["", "Total (excl. GST)", "", "", "", "51,400.00"],
    ], row_h=19, size=9)
    pg.text(36, bottom + 24, "Terms & Conditions:", 9.5, bold=True)
    pg.lines(46, bottom + 40, [
        "1. Delivery Schedule : within 7 days from the date of this order.",
        "2. Delivery At : Central Stores, Orchid Valley Hospital, Baner Road, Pune.",
        "3. Payment : 30 days from receipt of material and tax invoice.",
        "4. Warranty : 2 years from date of installation.",
        "5. Please quote our P.O. number on all invoices and delivery challans."], 9)
    pg.text(380, bottom + 170, "For Orchid Valley Hospital Pvt Ltd", 9, bold=True)
    pg.text(400, bottom + 215, "Purchase Manager", 9)
    return doc


def nda_contract() -> pymupdf.Document:
    doc = pymupdf.open()
    clauses = [
        ("1. Definition of Confidential Information",
         "\"Confidential Information\" means all non-public business, technical and financial information "
         "disclosed by either Party to the other, whether orally, in writing or electronically, including "
         "source code, designs, customer lists and pricing."),
        ("2. Obligations of the Receiving Party",
         "The Receiving Party shall hold the Confidential Information in strict confidence, shall use it solely "
         "for the Purpose, and shall not disclose it to any third party without the prior written consent of "
         "the Disclosing Party."),
        ("3. Exclusions",
         "The obligations above do not apply to information that is or becomes publicly available through no "
         "fault of the Receiving Party, or that is independently developed without use of the Confidential Information."),
        ("4. Term and Termination",
         "This Agreement shall remain in force for a period of three (3) years from the date first written above. "
         "Either Party may terminate it by giving thirty (30) days written notice; obligations of confidentiality "
         "shall survive termination for a further two (2) years."),
        ("5. Remedies",
         "Each Party acknowledges that breach of this Agreement may cause irreparable harm, and the non-breaching "
         "Party shall be entitled to seek injunctive relief in addition to any other remedy available at law."),
        ("6. Governing Law and Jurisdiction",
         "This Agreement shall be governed by the laws of India. The courts at Bengaluru shall have exclusive "
         "jurisdiction over any dispute arising out of this Agreement."),
        ("7. Entire Agreement",
         "This Agreement constitutes the entire understanding between the Parties regarding its subject matter "
         "and supersedes all prior discussions."),
    ]
    pg = Page(doc)
    pg.text(150, 70, "MUTUAL NON-DISCLOSURE AGREEMENT", 15, bold=True)
    pg.box(60, 95, 535, 330,
           "This Mutual Non-Disclosure Agreement (the \"Agreement\") is made on this 5th day of December 2026\n\n"
           "BETWEEN\n\n"
           "Nimbus Infotech Private Limited, a company incorporated under the Companies Act, 2013, having its "
           "registered office at 4th Floor, Indiranagar, Bengaluru 560038 (hereinafter referred to as \"Nimbus\");\n\n"
           "AND\n\n"
           "Kestrel Analytics LLP, a limited liability partnership having its office at 22 MG Road, Bengaluru "
           "560001 (hereinafter referred to as \"Kestrel\").\n\n"
           "Nimbus and Kestrel are each a \"Party\" and together the \"Parties\".", 10.5)
    pg.box(60, 340, 535, 430,
           "WHEREAS the Parties wish to explore a possible collaboration on a document analytics product (the "
           "\"Purpose\") and in connection with it may disclose Confidential Information to each other;\n"
           "NOW, THEREFORE, the Parties agree as follows:", 10.5)
    y = 450
    for i, (head, body) in enumerate(clauses):
        if i in (3,):  # continue on a new page
            pg = Page(doc)
            y = 70
        pg.text(60, y, head, 10.5, bold=True)
        pg.box(60, y + 8, 535, y + 90, body, 10)
        y += 100
    pg = Page(doc)
    pg.box(60, 70, 535, 110, "IN WITNESS WHEREOF, the Parties have executed this Agreement on the date first "
           "written above.", 10.5)
    pg.lines(60, 160, ["For Nimbus Infotech Private Limited", "", "Name: Ritu Menon", "Designation: Director",
                       "Authorised Signatory"], 10)
    pg.lines(320, 160, ["For Kestrel Analytics LLP", "", "Name: Farhan Qureshi", "Designation: Partner",
                        "Authorised Signatory"], 10)
    return doc


def two_column_resume() -> pymupdf.Document:
    doc = pymupdf.open()
    pg = Page(doc)
    pg.rect(0, 0, 190, 842, fill=(0.92, 0.93, 0.96))
    pg.text(210, 70, "Kavya Raghunathan", 22, bold=True)
    pg.text(210, 92, "Senior QA Automation Engineer", 12)
    pg.text(20, 140, "CONTACT", 10, bold=True)
    pg.lines(20, 158, ["+91 99001 23456", "kavya.r@mailbox.example", "Chennai, Tamil Nadu",
                       "linkedin.com/in/kavya-r-qa"], 8.5)
    pg.text(20, 240, "SKILLS", 10, bold=True)
    pg.lines(20, 258, ["Selenium, Playwright", "Python, Java", "REST API testing", "Jenkins, GitHub Actions",
                       "JIRA, TestRail"], 8.5)
    pg.text(20, 350, "LANGUAGES", 10, bold=True)
    pg.lines(20, 368, ["English, Tamil, Hindi"], 8.5)
    pg.text(210, 140, "PROFILE", 11, bold=True)
    pg.box(210, 148, 570, 200, "QA engineer with 7 years of experience building test automation frameworks for "
           "banking and e-commerce platforms. Reduced regression cycle time from 3 days to 6 hours.", 9.5)
    pg.text(210, 220, "EMPLOYMENT", 11, bold=True)
    pg.lines(210, 238, ["Lead QA Engineer - Tidewater Payments, Chennai", "Mar 2022 - Present"], 9.5, bold_first=True)
    pg.box(220, 262, 570, 320, "- Designed a Playwright framework covering 1,200 UI and API tests\n"
           "- Mentored a team of 5 testers; introduced contract testing", 9)
    pg.lines(210, 335, ["QA Automation Engineer - Brightcart Retail Tech, Bengaluru", "Jul 2018 - Feb 2022"], 9.5, bold_first=True)
    pg.box(220, 359, 570, 410, "- Automated checkout regression with Selenium and TestNG\n"
           "- Integrated test runs into Jenkins nightly builds", 9)
    pg.text(210, 440, "EDUCATION", 11, bold=True)
    pg.lines(210, 458, ["B.E. Computer Science - Anna University, 2018", "First Class with Distinction"], 9.5)
    return doc


def scanned_resume() -> pymupdf.Document:
    """Old-style Indian resume / biodata; will be scanned."""
    doc = pymupdf.open()
    pg = Page(doc)
    pg.text(250, 60, "RESUME", 16, bold=True)
    pg.lines(40, 100, ["RAHUL VERMA", "Mobile No: 9876543210", "E-mail: rahul.verma.mech@mailbox.example",
                       "Address: 12/B, Shanti Nagar, Indore (M.P.) 452001"], 10, bold_first=True)
    pg.text(40, 175, "CAREER OBJECTIVE", 11, bold=True)
    pg.box(40, 182, 555, 220, "To work in a challenging environment where I can use my mechanical engineering "
           "skills for the growth of the organisation.", 10)
    pg.text(40, 240, "EDUCATIONAL QUALIFICATION", 11, bold=True)
    pg.table(40, 248, [150, 200, 70, 95], [
        ["Qualification", "Board / University", "Year", "Percentage"],
        ["B.Tech (Mechanical)", "RGPV Bhopal", "2023", "74.2%"],
        ["12th", "MP Board", "2019", "81.0%"],
        ["10th", "MP Board", "2017", "86.4%"],
    ], row_h=19, size=9)
    pg.text(40, 350, "WORK EXPERIENCE", 11, bold=True)
    pg.box(40, 357, 555, 410, "Graduate Engineer Trainee, Malwa Auto Components Pvt Ltd, Pithampur "
           "(Aug 2023 - till date). Responsible for CNC line quality inspection and 5S audits.", 10)
    pg.text(40, 430, "PERSONAL DETAILS", 11, bold=True)
    pg.lines(40, 448, ["Father's Name : Shri Mahesh Verma", "Date of Birth : 14-03-2001",
                       "Languages Known : Hindi, English"], 10)
    pg.text(40, 520, "DECLARATION", 11, bold=True)
    pg.box(40, 527, 555, 560, "I hereby declare that the above information is true to the best of my knowledge.", 10)
    pg.lines(40, 590, ["Place: Indore", "Date: 01/12/2026"], 10)
    pg.text(430, 600, "(RAHUL VERMA)", 10)
    return doc


def datasheet() -> pymupdf.Document:
    doc = pymupdf.open()
    pg = Page(doc)
    pg.text(36, 55, "PRODUCT DATASHEET", 9, bold=True, color=(0.3, 0.3, 0.3))
    pg.text(36, 80, "XR-200 Industrial Temperature Transmitter", 17, bold=True)
    pg.text(36, 98, "Document No. DS-XR200-EN  |  Rev. 3.1  |  November 2026", 8.5)
    pg.text(36, 128, "1. Overview", 12, bold=True)
    pg.box(36, 135, 559, 190, "The XR-200 converts RTD (Pt100) and thermocouple inputs into a 4-20 mA loop "
           "signal with HART protocol support. It is designed for DIN-rail mounting in process plants and "
           "offers galvanic isolation between input and output.", 9.5)
    pg.text(36, 210, "2. Electrical Specifications", 12, bold=True)
    bottom = pg.table(36, 220, [200, 160, 163], [
        ["Parameter", "Value", "Notes"],
        ["Supply voltage", "12 - 35 V DC", "Loop powered"],
        ["Output", "4 - 20 mA, HART 7", "Two-wire"],
        ["Accuracy", "+/- 0.1 % of span", "At 25 C ambient"],
        ["Response time", "< 250 ms", "Damping off"],
        ["Isolation", "1500 V AC", "Input to output"],
    ], row_h=19, size=9)
    pg.text(36, bottom + 30, "3. Installation", 12, bold=True)
    pg.box(36, bottom + 37, 559, bottom + 90, "Mount on a 35 mm DIN rail. Connect the sensor to terminals 1-4 and "
           "the loop to terminals 5-6. Configure range and sensor type with the XR-Config software over USB "
           "or with a HART handheld communicator.", 9.5)
    pg.text(36, bottom + 110, "4. Environmental", 12, bold=True)
    pg.lines(46, bottom + 128, ["Operating temperature: -40 to +85 C", "Humidity: 5 - 95 % RH, non-condensing",
                                "Enclosure: IP20 (DIN-rail housing)"], 9.5)
    pg.text(36, bottom + 190, "5. Ordering Information", 12, bold=True)
    pg.lines(46, bottom + 208, ["XR-200-P  : Pt100 input", "XR-200-T  : Thermocouple input (J, K, T, E)"], 9.5)
    pg.text(36, 815, "Specifications are subject to change without notice. Fig. 1 and Table 2 in the user manual.", 7)
    return doc


def quotation() -> pymupdf.Document:
    """NOT one of the 5 target types; shares a lot of invoice wording."""
    doc = pymupdf.open()
    pg = Page(doc)
    pg.text(36, 55, "Shree Ganesh Electricals", 14, bold=True)
    pg.text(36, 70, "Plot 14, MIDC Bhosari, Pune 411026  |  GSTIN: 27ABJPG4821K1Z3", 8)
    pg.text(250, 100, "QUOTATION", 14, bold=True)
    pg.lines(36, 128, ["To,", "The Purchase Manager", "Orchid Valley Hospital Pvt Ltd", "Baner Road, Pune"], 9.5)
    pg.lines(400, 128, ["Quotation No : SGE/Q/2026/233", "Date : 12.11.2026", "Valid Till : 12.12.2026"], 9.5)
    bottom = pg.table(36, 200, [28, 250, 60, 80, 105], [
        ["Sr", "Description", "Qty", "Rate", "Amount"],
        ["1", "LED Panel Light 36W, 6500K", "40", "1,150.00", "46,000.00"],
        ["2", "MCB 32A Double Pole", "10", "540.00", "5,400.00"],
        ["", "Grand Total (excl. GST)", "", "", "51,400.00"],
    ], row_h=19, size=9)
    pg.lines(36, bottom + 28, ["Terms:", "GST 18% extra.  Delivery: 7 days from PO.",
                               "Payment: 30 days.  This quotation is valid for 30 days."], 9)
    pg.text(380, bottom + 110, "For Shree Ganesh Electricals", 9, bold=True)
    return doc


def delivery_challan() -> pymupdf.Document:
    """NOT one of the 5 target types; looks like an invoice/PO without prices."""
    doc = pymupdf.open()
    pg = Page(doc)
    pg.text(36, 55, "Shree Ganesh Electricals", 14, bold=True)
    pg.text(230, 90, "DELIVERY CHALLAN", 14, bold=True)
    pg.lines(36, 120, ["Challan No. : DN-0398", "Date : 26-11-2026", "Vehicle No. : MH-14-GU-4471"], 9.5)
    pg.lines(330, 120, ["Consignee :", "Orchid Valley Hospital Pvt Ltd", "Central Stores, Baner Road, Pune",
                        "Your Order Ref : OVH/PO/2026/1187"], 9.5)
    bottom = pg.table(36, 200, [30, 330, 80, 83], [
        ["Sr", "Description", "Quantity", "Remarks"],
        ["1", "LED Panel Light 36W, 6500K", "40 Nos", "4 cartons"],
        ["2", "MCB 32A Double Pole", "10 Nos", "1 box"],
    ], row_h=19, size=9)
    pg.text(36, bottom + 30, "Received the above goods in good order and condition.", 9.5)
    pg.lines(36, bottom + 80, ["Receiver's Signature & Stamp"], 9)
    pg.lines(380, bottom + 80, ["For Shree Ganesh Electricals"], 9)
    return doc


def invoice_then_po() -> pymupdf.Document:
    """Two different documents scanned into one PDF (common in practice)."""
    doc = pymupdf.open()
    doc.insert_pdf(purchase_order())
    doc.insert_pdf(gst_tax_invoice())
    return doc


def blank_page() -> pymupdf.Document:
    doc = pymupdf.open()
    doc.new_page()
    return doc


# -------------------------------------------------------------------- main
EXPECTED = {}


def save_native(name, doc, expected, note):
    doc.save(OUT / name)
    EXPECTED[name] = {"expected_type": expected, "format": "digital PDF", "note": note}


def save_scan(name, doc, expected, note, **kw):
    scan_pdf(doc, OUT / name, **kw)
    EXPECTED[name] = {"expected_type": expected, "format": "scanned PDF", "note": note}


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.iterdir():
        if old.is_file():
            old.unlink()

    save_native("01_gst_tax_invoice.pdf", gst_tax_invoice(), "invoice",
                "Tally-style GST invoice; 'Invoice No.' and 'Dated' in separate boxes")
    save_native("02_us_invoice.pdf", us_invoice(), "invoice", "US style; 'Invoice #', 'Balance Due', month-name date")
    save_scan("03_medical_bill_scan.pdf", handwritten_style_bill(), "invoice",
              "Shop bill with 'Bill No.', 'Customer :', 'Net Amount' (wording not in the rules); skewed scan",
              dpi=130, quality=55, rotate=1.8, noise=14)
    photo_src = us_invoice()  # keep a reference so the page stays valid
    phone_photo(photo_src[0], OUT / "04_invoice_phone_photo.jpg")
    EXPECTED["04_invoice_phone_photo.jpg"] = {"expected_type": "invoice", "format": "phone photo (JPG)",
                                              "note": "Tilted 3.5 deg, uneven light, slight blur, desk background"}
    save_native("05_purchase_order.pdf", purchase_order(), "purchase_order",
                "Vendor under 'To,' (comma, not colon); 'P.O. No.'; dates like 18.11.2026")
    save_scan("06_purchase_order_scan.pdf", purchase_order(), "purchase_order",
              "Same PO as 05, scanned with noise", dpi=150, quality=60, rotate=-1.2, noise=10)
    save_native("07_nda_contract_3pages.pdf", nda_contract(), "contract",
                "3-page mutual NDA; 'BETWEEN' / 'AND' on separate lines; signatures on page 3")
    save_scan("08_nda_contract_scan.pdf", nda_contract(), "contract", "Same NDA as 07, scanned (3 pages)",
              dpi=150, quality=60, noise=8)
    save_native("09_resume_two_column.pdf", two_column_resume(), "resume",
                "Two-column layout with sidebar; headings PROFILE / EMPLOYMENT (not in rules)")
    save_scan("10_resume_scan.pdf", scanned_resume(), "resume", "Old-style Indian resume, scanned",
              dpi=140, quality=60, rotate=0.7, noise=10)
    save_native("11_datasheet.pdf", datasheet(), "technical_document",
                "Title 'PRODUCT DATASHEET' above product name; spec table")
    save_native("12_quotation.pdf", quotation(), "unknown",
                "NOT a target type: quotation with invoice-like wording (Grand Total, GSTIN, Rate)")
    save_native("13_delivery_challan.pdf", delivery_challan(), "unknown",
                "NOT a target type: delivery challan (Consignee, Order Ref, quantities, no prices)")
    save_scan("14_blurry_invoice_scan.pdf", gst_tax_invoice(), "invoice",
              "Heavily blurred low-res scan of 01: OCR quality should be flagged",
              dpi=90, quality=35, blur=1.6, noise=18, contrast=0.6)
    save_scan("15_sideways_invoice_scan.pdf", us_invoice(), "invoice",
              "Scanned rotated 90 deg (page orientation fix is disabled in Layer 1)", rotate90=True, dpi=150, noise=6)
    save_native("16_po_and_invoice_combined.pdf", invoice_then_po(), "ambiguous",
                "Two documents in one PDF: PO (page 1) + invoice (page 2)")
    save_scan("17_blank_scan.pdf", blank_page(), "rejected", "Blank page scanned with noise", noise=8)

    (OUT / "expected.json").write_text(json.dumps(EXPECTED, indent=2), encoding="utf-8")
    print(f"wrote {len(EXPECTED)} documents + expected.json to {OUT}")


if __name__ == "__main__":
    main()
